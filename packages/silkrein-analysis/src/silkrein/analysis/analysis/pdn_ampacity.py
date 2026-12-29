"""IPC-2221 / IPC-2152 trace ampacity and via-barrel ampacity.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from silkrein.core.analysis.board_stackup import (
    copper_thickness_map_m,
    outer_value_m,
    reads_board_copper,
)
from silkrein.core.analysis.net_lookup import net_not_found, resolve_net, roll_up
from silkrein.core.analysis.pdn_constants import (
    _DEFAULT_BOARD_THICKNESS_MM,
    _DEFAULT_ZONE_RESOLUTION_MM,
    _IPC2152_AREA_EXP,
    _IPC2152_DT_EXP,
    _IPC2152_F_EXTERNAL,
    _IPC2152_F_INTERNAL,
    _IPC2152_K,
    _IPC2152_K_BOARD_REF_W_MK,
    _IPC2152_KBOARD_EXP,
    _IPC2221_AREA_EXP,
    _IPC2221_DT_EXP,
    _IPC2221_K_EXTERNAL,
    _IPC2221_K_INTERNAL,
    _MM_PER_MIL,
    DEFAULT_ALLOWED_TEMP_RISE_C,
    DEFAULT_COPPER_THICKNESS_M,
    DEFAULT_VIA_PLATING_UM,
    DEFAULT_VIA_RESISTANCE_OHM,
    copper_rho_at,
)
from silkrein.core.analysis.pdn_parse import (
    _parse_pcb,
    _Via,
)
from silkrein.core.inputs import InputError

from .pdn_analyze import (
    segment_currents,
    sink_currents,
)
from .pdn_build import (
    build_refined_rail,
    mesh_report,
)
from .pdn_graph import (
    _via_barrel_area_m2,
    _via_barrel_resistance_ohm,
)
from .pdn_inputs import (
    check_heating,
    check_loads,
    check_net_currents,
    check_solver,
)
from .pdn_mesh import (
    _qkey,
)
from .pdn_pour import pour_layers
from .pdn_solver import (
    _node_voltages,
)
from .pdn_types import (
    PDNLoad,
)

# --- IPC-2221 trace ampacity -----------------------------------------------


def _is_external_layer(layer: str) -> bool:
    """Outer copper (free to radiate/convect) vs buried inner copper."""
    return layer in ("F.Cu", "B.Cu")


def _ipc2221_temp_rise(
    current_a: float, width_mm: float, thickness_m: float, *, external: bool,
) -> float:
    """Conductor temperature rise (°C) for ``current_a`` through a trace of the
    given width + copper thickness, per the IPC-2221 curve fit inverted for ΔT.
    """
    width_mils = width_mm / _MM_PER_MIL
    thickness_mils = thickness_m / (_MM_PER_MIL * 1e-3)
    area_mils2 = width_mils * thickness_mils
    if current_a <= 0:
        return 0.0
    if area_mils2 <= 0:
        return math.inf         # no copper is not cool copper (#845)
    k = _IPC2221_K_EXTERNAL if external else _IPC2221_K_INTERNAL
    # I = k · ΔT^0.44 · A^0.725  →  ΔT = (I / (k · A^0.725))^(1/0.44)
    return (current_a / (k * area_mils2 ** _IPC2221_AREA_EXP)) ** (1.0 / _IPC2221_DT_EXP)


def _ipc2221_min_width_mm(
    current_a: float, thickness_m: float, *, external: bool, dt_budget_c: float,
) -> float:
    """Minimum trace width (mm) to keep ΔT at/below ``dt_budget_c`` for
    ``current_a``, given the copper thickness. Inverts the IPC-2221 fit for A."""
    if current_a <= 0 or dt_budget_c <= 0:
        return 0.0
    k = _IPC2221_K_EXTERNAL if external else _IPC2221_K_INTERNAL
    thickness_mils = thickness_m / (_MM_PER_MIL * 1e-3)
    if thickness_mils <= 0:
        return math.inf
    # A = (I / (k · ΔT^0.44))^(1/0.725)
    area_mils2 = (current_a / (k * dt_budget_c ** _IPC2221_DT_EXP)) ** (1.0 / _IPC2221_AREA_EXP)
    width_mils = area_mils2 / thickness_mils
    return width_mils * _MM_PER_MIL


def _ipc2152_kboard_factor(board_thermal_conductivity_w_mk: Optional[float]) -> float:
    """Board-thermal-conductivity correction factor for the IPC-2152 fit.

    ``f_kboard = (k_board / k_ref)^0.5`` (the standard's nomograph is ~square-root
    in this regime). ``None`` ⇒ the reference board (factor 1.0). A higher-k
    board sinks heat better → a trace carries MORE current for the same ΔT, so
    the factor multiplies the allowed current upward (and reduces ΔT for a fixed
    current)."""
    if not board_thermal_conductivity_w_mk or board_thermal_conductivity_w_mk <= 0:
        return 1.0
    return (board_thermal_conductivity_w_mk / _IPC2152_K_BOARD_REF_W_MK) ** _IPC2152_KBOARD_EXP


def _ipc2152_allowed_current(
    area_mils2: float, dt_c: float, *, external: bool, kboard_factor: float,
) -> float:
    """IPC-2152 current (A) a conductor of cross-section ``area_mils2`` carries
    at temperature rise ``dt_c``: ``I = K·ΔT^b·A^c·f_loc·f_kboard``."""
    if area_mils2 <= 0 or dt_c <= 0:
        return 0.0
    f_loc = _IPC2152_F_EXTERNAL if external else _IPC2152_F_INTERNAL
    return (_IPC2152_K * dt_c ** _IPC2152_DT_EXP * area_mils2 ** _IPC2152_AREA_EXP
            * f_loc * kboard_factor)


def _ipc2152_temp_rise(
    current_a: float, width_mm: float, thickness_m: float, *, external: bool,
    kboard_factor: float = 1.0,
) -> float:
    """Conductor temperature rise (°C) per the IPC-2152 universal-chart fit,
    inverted for ΔT. See the constants block for the citation + accuracy bound.

    ``ΔT = (I / (K · A^c · f_loc · f_kboard))^(1/b)``."""
    width_mils = width_mm / _MM_PER_MIL
    thickness_mils = thickness_m / (_MM_PER_MIL * 1e-3)
    area_mils2 = width_mils * thickness_mils
    if current_a <= 0:
        return 0.0
    if area_mils2 <= 0:
        return math.inf         # no copper is not cool copper (#845)
    f_loc = _IPC2152_F_EXTERNAL if external else _IPC2152_F_INTERNAL
    denom = _IPC2152_K * area_mils2 ** _IPC2152_AREA_EXP * f_loc * kboard_factor
    if denom <= 0:
        return math.inf
    return (current_a / denom) ** (1.0 / _IPC2152_DT_EXP)


def _ipc2152_min_width_mm(
    current_a: float, thickness_m: float, *, external: bool, dt_budget_c: float,
    kboard_factor: float = 1.0,
) -> float:
    """Minimum trace width (mm) to hold ΔT ≤ ``dt_budget_c`` at ``current_a``
    under the IPC-2152 fit. Inverts the universal-chart form for A then width."""
    if current_a <= 0 or dt_budget_c <= 0:
        return 0.0
    f_loc = _IPC2152_F_EXTERNAL if external else _IPC2152_F_INTERNAL
    thickness_mils = thickness_m / (_MM_PER_MIL * 1e-3)
    base = _IPC2152_K * dt_budget_c ** _IPC2152_DT_EXP * f_loc * kboard_factor
    if base <= 0 or thickness_mils <= 0:
        return math.inf
    # A = (I / base)^(1/c)
    area_mils2 = (current_a / base) ** (1.0 / _IPC2152_AREA_EXP)
    width_mils = area_mils2 / thickness_mils
    return width_mils * _MM_PER_MIL


def _trace_temp_rise(
    current_a: float, width_mm: float, thickness_m: float, *, external: bool,
    model: str, kboard_factor: float,
) -> float:
    """Dispatch trace ΔT to the selected ampacity model."""
    if model == "ipc2152":
        return _ipc2152_temp_rise(current_a, width_mm, thickness_m,
                                  external=external, kboard_factor=kboard_factor)
    return _ipc2221_temp_rise(current_a, width_mm, thickness_m, external=external)


def _trace_min_width_mm(
    current_a: float, thickness_m: float, *, external: bool, dt_budget_c: float,
    model: str, kboard_factor: float,
) -> float:
    """Dispatch min-width to the selected ampacity model."""
    if model == "ipc2152":
        return _ipc2152_min_width_mm(current_a, thickness_m, external=external,
                                     dt_budget_c=dt_budget_c,
                                     kboard_factor=kboard_factor)
    return _ipc2221_min_width_mm(current_a, thickness_m, external=external,
                                 dt_budget_c=dt_budget_c)


def trace_min_width_mm(
    current_a: float,
    *,
    copper_thickness_m: float = DEFAULT_COPPER_THICKNESS_M,
    external: bool = True,
    allowed_temp_rise_c: float = DEFAULT_ALLOWED_TEMP_RISE_C,
    ampacity_model: str = "ipc2221",
    board_thermal_conductivity_w_mk: Optional[float] = None,
) -> float:
    """Minimum trace width (mm) to carry ``current_a`` within the ΔT budget.

    Public inverse of the ampacity curve (the ``check_ampacity`` math, run
    forward to *size* a trace rather than check one). Phase 16 B′.1 uses this to
    derive a net's track width from its current; ``check_ampacity`` then verifies
    the routed board clears the very budget the width was sized to. ``external``
    selects the outer-layer (default, better-cooled) vs inner-layer curve."""
    kboard = (_ipc2152_kboard_factor(board_thermal_conductivity_w_mk)
              if ampacity_model == "ipc2152" else 1.0)
    return _trace_min_width_mm(
        current_a, copper_thickness_m, external=external,
        dt_budget_c=allowed_temp_rise_c, model=ampacity_model,
        kboard_factor=kboard)


def trace_temp_rise_c(
    current_a: float,
    width_mm: float,
    *,
    copper_thickness_m: float = DEFAULT_COPPER_THICKNESS_M,
    external: bool = True,
    ampacity_model: str = "ipc2221",
    board_thermal_conductivity_w_mk: Optional[float] = None,
) -> float:
    """Conductor temperature rise (°C) for ``current_a`` through ``width_mm``.

    Public forward of the ampacity curve — the B′.1 gate: a current-derived
    width must keep ΔT ≤ the budget it was sized to."""
    kboard = (_ipc2152_kboard_factor(board_thermal_conductivity_w_mk)
              if ampacity_model == "ipc2152" else 1.0)
    return _trace_temp_rise(
        current_a, width_mm, copper_thickness_m, external=external,
        model=ampacity_model, kboard_factor=kboard)


def _find_net(name: str, name_to_id: dict[str, int], not_checked: list[dict],
              warnings: list[str]) -> int | None:
    """The net id ``name`` finds (:func:`resolve_net`). A name that finds none
    is recorded in ``not_checked`` and ``warnings`` (#636)."""
    board_net = resolve_net(name, name_to_id)
    if board_net is not None:
        return name_to_id[board_net]
    _record_skip(name, f"{net_not_found(name, name_to_id)} — skipped",
                 not_checked, warnings)
    return None


def _record_skip(name: str | None, why: str, not_checked: list[dict],
                 warnings: list[str]) -> None:
    """Something asked for was not checked: say it as a row and as a warning."""
    not_checked.append({"net": name, "why": why})
    warnings.append(why)


def _short_load(name: str, load_spec: dict, excluded: list[str]) -> list[dict]:
    """``not_checked`` rows for a ``loads`` entry whose solve carried less than
    the current it declares: a sink the solve left out, or no sink at all."""
    if not load_spec.get("sinks"):
        return [{"net": name, "why": f"net {name!r}: no sink declared, so no current"}]
    return [{"net": name, "why": f"net {name!r}: {why}"} for why in excluded]


def check_ampacity(
    pcb_path: Path | str,
    net_currents: Optional[dict[str, float]] = None,
    *,
    loads: Optional[dict[str, dict]] = None,
    copper_thickness_m: float | None = None,
    inner_copper_thickness_m: Optional[float] = None,
    allowed_temp_rise_c: float = DEFAULT_ALLOWED_TEMP_RISE_C,
    ampacity_model: str = "ipc2221",
    board_thermal_conductivity_w_mk: Optional[float] = None,
    include_vias: bool = True,
    via_plating_um: float = DEFAULT_VIA_PLATING_UM,
) -> dict:
    """IPC-2221 (default) / IPC-2152 current-carrying-capacity check for traces
    AND the vias on the same nets.

    ``ampacity_model`` selects the curve fit (opt-in; the default ``"ipc2221"``
    path is byte-identical to before):

    * ``"ipc2221"`` — the classic ``I = k·ΔT^0.44·A^0.725`` fit (k=0.048 outer /
      0.024 inner). Conservative, board-material-agnostic.
    * ``"ipc2152"`` — the 2009 successor, a digitization of the universal chart
      (see the ``_IPC2152_*`` constants block for the Brooks/Adam citation +
      accuracy bound). Accounts for conductor location and, via
      ``board_thermal_conductivity_w_mk`` (W/m·K; ``None`` ⇒ the chart's
      reference board), the board's heat-sinking. IPC-2152 generally permits
      MORE current than IPC-2221 for the same ΔT on external traces (2221 is
      deliberately conservative). ``board_thermal_conductivity_w_mk`` is ignored
      under ``"ipc2221"``.

    Two current models, mixable in one call:

    * ``net_currents`` (``{net: current_a}``) — **conservative**: the full net
      current is assumed through *every* segment. An upper bound needing no
      topology; never under-reports. Segments group by ``(layer, width)`` (ΔT
      is constant within a group) into rows with a ``count`` + example location;
      over-budget rows report the minimum width that would meet the budget.
    * ``loads`` (``{net: {source, sinks}}`` in :func:`analyze_pdn` shape) —
      **topology-aware**: per-segment current comes from a coupled nodal solve
      (:func:`segment_currents`), so a shared trunk is checked at the summed
      current while a leaf is checked at its own. These nets report a
      per-segment ``hot_segments`` list (over budget) instead of width groups.
      A net appearing in both ``loads`` and ``net_currents`` uses ``loads``.

    **Pours (#860).** A track has a width, a pour does not, so ``net_currents`` does
    not grade one. Under ``loads`` the solved sheet is searched for necks: the
    hardest-worked straight cut across each island is graded like a trace of its
    length, and one over the budget fails the net (``pour.hot_necks``). No hot cut is
    not a pass: a neck between two grid lines or at an angle to them reads wider than
    it is. So a net whose tracks and vias pass but which also runs in a pour is
    ``None``, with a ``not_checked`` row naming the pour's layers. Its tracks'
    verdict is ``traces_within_budget``. A teardrop is no pour.

    Each layer's copper is read off the board's stackup (SR-2554; a board with no
    ``(stackup)`` reads the emitter's default, ``stackup_source:
    "assumed_default"``). ``copper_thickness_m`` overrides the outer layers
    (F.Cu / B.Cu) and ``inner_copper_thickness_m`` the inner ones; an outer
    override with no inner one applies to the inner layers too. Returns a per-net
    report with the worst (hottest) entry, an ``all_within_budget`` roll-up, and
    structured warnings for missing / pour-only / unrouted nets.

    **Vias (SR-3225).** A 2 A path is only as good as its narrowest copper, and a
    via barrel is usually it. With ``include_vias`` (the default) every via on
    the checked nets goes through :func:`check_via_ampacity` — the very function
    the eval grader's ``via_ampacity`` check calls, with the same current model
    (full net current per via under ``net_currents``; the nodal solve under
    ``loads``), the same barrel fit and ``via_plating_um`` — and is folded in:
    each net gains a ``vias`` verdict, the report a ``vias`` block listing every
    ``hot_vias`` / ``unchecked_vias`` entry with its net plus ``worst_via``, and
    ``all_within_budget`` covers traces AND vias (``traces_within_budget`` keeps
    the trace-only roll-up). A via whose drill or current cannot be determined is
    *unchecked*, never passed: a roll-up with nothing failing but something
    unchecked is ``None``, not ``True``. ``include_vias=False`` restores the
    trace-only check and says so in ``vias.checked``.

    **Not checked (#636).** A request this check could not grade is listed in
    ``not_checked`` (``{net, why}``) and makes a roll-up with nothing failing
    ``None``: a net not on the board, a ``loads`` source or sink the solve could
    not use, a net with no track segments (its current is in a pour, or
    nowhere), a net that is partly in a pour, or no net requested at all.
    """
    net_currents, loads = check_net_currents(net_currents), check_loads(loads)
    check_heating(via_plating_um, allowed_temp_rise_c, board_thermal_conductivity_w_mk)
    cu_by_layer, cu_prov = copper_thickness_map_m(
        pcb_path, outer_m=copper_thickness_m, inner_m=inner_copper_thickness_m,
        inner_follows_outer=True)
    outer_t = outer_value_m(cu_by_layer)
    inner_t = next((t for ly, t in cu_by_layer.items()
                    if not _is_external_layer(ly)), outer_t)
    if ampacity_model not in ("ipc2221", "ipc2152"):
        return {"ok": False, "error": f"unknown ampacity_model {ampacity_model!r} "
                f"(expected 'ipc2221' or 'ipc2152')"}
    kboard_factor = _ipc2152_kboard_factor(board_thermal_conductivity_w_mk)
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    name_to_id = {name: nid for nid, name in net_names.items()}
    tracks = pcb["tracks"]

    nets_report: list[dict] = []
    warnings: list[str] = []
    not_checked: list[dict] = []
    necks: dict[str, list[dict]] = {}
    if not (net_currents or loads):
        _record_skip(None, "no net requested — nothing checked", not_checked, warnings)

    def _row(layer: str, width_mm: float, current_a: float) -> dict:
        external = _is_external_layer(layer)
        t = cu_by_layer.get(layer, outer_t if external else inner_t)
        dt = _trace_temp_rise(current_a, width_mm, t, external=external,
                              model=ampacity_model, kboard_factor=kboard_factor)
        within = bool(dt <= allowed_temp_rise_c)   # numpy's bool is no JSON type (#1038)
        row = {
            "layer": layer, "external": external, "width_mm": round(width_mm, 4),
            "current_a": round(current_a, 4),
            "cross_section_mm2": round(width_mm * t * 1e3, 6),
            "temp_rise_c": round(dt, 2), "within_budget": within,
        }
        if not within:
            row["min_width_mm"] = round(_trace_min_width_mm(
                current_a, t, external=external,
                dt_budget_c=allowed_temp_rise_c,
                model=ampacity_model, kboard_factor=kboard_factor), 3)
        return row

    # Topology-aware nets first (they take precedence over net_currents).
    for net_name, load_spec in loads.items():
        if _find_net(net_name, name_to_id, not_checked, warnings) is None:
            continue
        sc = segment_currents(
            pcb_path, {"net": net_name, **load_spec},
            copper_thickness_m=cu_by_layer,
        )
        if not sc["ok"]:
            _record_skip(net_name, f"net {net_name!r}: {sc['error']}",
                         not_checked, warnings)
            continue
        warnings.extend(sc.get("warnings", []))
        necks[net_name] = [
            {**_row(n["layer"], n["width_mm"], n["current_a"]), "at_mm": n["at_mm"]}
            for n in sc["pour_necks"]]
        seg_rows = []
        for seg in sc["segments"]:
            row = _row(seg["layer"], seg["width_mm"], seg["current_a"])
            row["example_at_mm"] = seg["at_mm"]
            seg_rows.append(row)
        if not seg_rows:
            _record_skip(net_name, f"net {net_name!r}: no solved track segments",
                         not_checked, warnings)
            continue
        short = _short_load(net_name, load_spec, sc["excluded_sinks"])
        not_checked.extend(short)
        seg_rows.sort(key=lambda r: r["temp_rise_c"], reverse=True)
        worst = seg_rows[0]
        nets_report.append({
            "net": net_name,
            "current_model": "per_segment",
            "total_current_a": sc["total_current_a"],
            "segment_count": len(seg_rows),
            "mesh": sc["mesh"],
            "hot_segments": [r for r in seg_rows if not r["within_budget"]],
            "worst": {
                "layer": worst["layer"], "width_mm": worst["width_mm"],
                "current_a": worst["current_a"], "temp_rise_c": worst["temp_rise_c"],
                "within_budget": worst["within_budget"],
                "min_width_mm": worst.get("min_width_mm"),
            },
            "all_within_budget": roll_up((r["within_budget"] for r in seg_rows),
                                         complete=not short),
        })

    for net_name, current_a in net_currents.items():
        if net_name in loads:
            continue  # handled by the topology-aware path above
        net_id = _find_net(net_name, name_to_id, not_checked, warnings)
        if net_id is None:
            continue

        net_tracks = [t for t in tracks if t.net_id == net_id and t.width_mm > 0]
        if not net_tracks:
            # Its current is in a pour this check does not grade, or in no
            # copper at all: either way nothing here says it is carried (#636).
            _record_skip(
                net_name, f"net {net_name!r} has no track segments (pour-only or "
                f"unrouted) — ampacity is a trace-width metric; skipped",
                not_checked, warnings)
            continue

        # Group identical (layer, width) segments; ΔT is constant within a group.
        groups: dict[tuple[str, float], dict] = {}
        for tr in net_tracks:
            key = (tr.layer, round(tr.width_mm, 4))
            grp = groups.get(key)
            if grp is None:
                mid = ((tr.start[0] + tr.end[0]) / 2.0,
                       (tr.start[1] + tr.end[1]) / 2.0)
                grp = groups[key] = {
                    "layer": tr.layer, "width_mm": round(tr.width_mm, 4),
                    "count": 0, "example_at_mm": [round(mid[0], 3), round(mid[1], 3)],
                }
            grp["count"] += 1

        widths_out: list[dict] = []
        for (layer, width_mm), grp in groups.items():
            external = _is_external_layer(layer)
            t = cu_by_layer.get(layer, outer_t if external else inner_t)
            dt = _trace_temp_rise(current_a, width_mm, t, external=external,
                                  model=ampacity_model, kboard_factor=kboard_factor)
            within = bool(dt <= allowed_temp_rise_c)
            row = {
                "layer": layer,
                "external": external,
                "width_mm": width_mm,
                "count": grp["count"],
                "cross_section_mm2": round(width_mm * t * 1e3, 6),
                "temp_rise_c": round(dt, 2),
                "within_budget": within,
                "example_at_mm": grp["example_at_mm"],
            }
            if not within:
                row["min_width_mm"] = round(
                    _trace_min_width_mm(
                        current_a, t, external=external,
                        dt_budget_c=allowed_temp_rise_c,
                        model=ampacity_model, kboard_factor=kboard_factor,
                    ), 3,
                )
            widths_out.append(row)

        widths_out.sort(key=lambda r: r["temp_rise_c"], reverse=True)
        worst = widths_out[0]
        nets_report.append({
            "net": net_name,
            "current_a": current_a,
            "segment_count": sum(r["count"] for r in widths_out),
            "widths": widths_out,
            "worst": {
                "layer": worst["layer"], "width_mm": worst["width_mm"],
                "temp_rise_c": worst["temp_rise_c"],
                "within_budget": worst["within_budget"],
                "min_width_mm": worst.get("min_width_mm"),
            },
            "all_within_budget": all(r["within_budget"] for r in widths_out),
        })

    worst_overall: Optional[dict] = None
    worst_dt = -1.0
    for rep in nets_report:
        w = rep["worst"]
        if w["temp_rise_c"] > worst_dt:
            worst_dt = w["temp_rise_c"]
            worst_overall = {"net": rep["net"], **w}

    traces_ok = roll_up((r["all_within_budget"] for r in nets_report),
                        complete=not not_checked)
    for rep in nets_report:
        rep["traces_within_budget"] = rep["all_within_budget"]
    report = {
        "ok": True,
        "pcb": str(pcb_path),
        "model": "IPC-2152" if ampacity_model == "ipc2152" else "IPC-2221",
        "ampacity_model": ampacity_model,
        "board_thermal_conductivity_w_mk": board_thermal_conductivity_w_mk,
        "allowed_temp_rise_c": allowed_temp_rise_c,
        "copper_thickness_m": outer_t,
        "inner_copper_thickness_m": inner_t,
        "nets": nets_report,
        "all_within_budget": traces_ok,
        "traces_within_budget": traces_ok,
        "not_checked": not_checked,
        "worst": worst_overall,
        "vias": {"checked": False, "reason": "include_vias=False"},
        "warnings": warnings + ([cu_prov["stackup_note"]]
                                if "stackup_note" in cu_prov else []),
        **cu_prov,
    }
    if include_vias:
        _fold_vias(report, check_via_ampacity(
            pcb_path, net_currents, loads=loads,
            copper_thickness_m=cu_by_layer, via_plating_um=via_plating_um,
            allowed_temp_rise_c=allowed_temp_rise_c,
            ampacity_model=ampacity_model,
            board_thermal_conductivity_w_mk=board_thermal_conductivity_w_mk))
    asked = {n: resolve_net(n, name_to_id) for n in (*loads, *net_currents)}
    _fold_pours(report, {n: pour_layers(pcb, name_to_id[net])
                         for n, net in asked.items() if net is not None}, necks)
    return report


# --- the pours of the checked nets (#860) ------------------------------------


def _fold_pours(report: dict, layers: dict[str, list[str]],
                necks: dict[str, list[dict]]) -> None:
    """Fold what is known of each net's pour into a :func:`check_ampacity` report, in
    place: ``pour`` on the net and at the top, and the verdicts. A pour over the budget
    fails; any other leaves its net unjudged. Never a pass (see :mod:`.pdn_pour`)."""
    by_net = {rep["net"]: rep for rep in report["nets"]}
    pours = []
    for net, on in layers.items():
        rep = by_net.get(net)
        if not on:
            if rep is not None:
                rep["pour"] = None
            continue
        cuts = sorted(necks.get(net, ()), key=lambda n: -n["temp_rise_c"])
        hot = [n for n in cuts if not n["within_budget"]]
        pour = {"net": net, "layers": on, "worst_neck": cuts[0] if cuts else None,
                "hot_necks": hot, "all_within_budget": False if hot else None}
        pours.append(pour)
        where = ", ".join(on)
        if hot:
            report["warnings"].append(
                f"net {net!r}: its pour on {hot[0]['layer']} narrows to {hot[0]['width_mm']:g} mm "
                f"at {tuple(hot[0]['at_mm'])} with {hot[0]['current_a']:g} A: "
                f"+{hot[0]['temp_rise_c']:g} C; widen it to {hot[0]['min_width_mm']:g} mm")
        if rep is None:         # no graded track: recorded as not checked already
            continue
        rep["pour"] = pour
        rep["all_within_budget"] = roll_up((rep["all_within_budget"],
                                            pour["all_within_budget"]))
        if not hot:
            tracks = "within budget" if rep["traces_within_budget"] else "graded"
            _record_skip(net, f"net {net!r}: its tracks are {tracks}, but it also runs in a pour "
                         f"on {where} that this check does not pass; look for necks there",
                         report["not_checked"], report["warnings"])
    report["pour"] = {"nets": pours,
                      "hot_necks": [{"net": p["net"], **n} for p in pours for n in p["hot_necks"]]}
    if pours:
        report["all_within_budget"] = roll_up(
            (report["all_within_budget"], *(p["all_within_budget"] for p in pours)))


# --- folding the via check into check_ampacity (SR-3225) ---------------------


def _net_via_verdict(entry: dict | None) -> dict:
    """One net's via verdict from a :func:`check_via_ampacity` net entry
    (``None``: the net has no vias, which is nothing to fail)."""
    if entry is None:
        return {"via_count": 0, "vias_checked": 0, "hot_via_count": 0,
                "unchecked_via_count": 0, "worst": None,
                "all_within_budget": True}
    hot, unchecked = entry["hot_vias"], entry["unchecked_vias"]
    return {
        "via_count": entry["via_count"],
        "vias_checked": entry["vias_checked"],
        "hot_via_count": len(hot),
        "unchecked_via_count": len(unchecked),
        "worst": entry["worst"],
        # The net's own verdict leaves its unchecked vias out; here they count.
        "all_within_budget": roll_up((not hot, None if unchecked
                                      else entry["all_within_budget"])),
    }


def _fold_vias(report: dict, vrep: dict) -> None:
    """Fold a :func:`check_via_ampacity` result into a :func:`check_ampacity`
    report, in place: a per-net ``vias`` verdict, a top-level ``vias`` block
    (every hot and every unchecked via, with its net), ``worst_via``, and
    ``all_within_budget`` re-rolled over traces AND vias (SR-3225 — the tool
    used to pass a net whose via the grader then failed)."""
    if not vrep.get("ok"):
        report["vias"] = {"checked": False, "error": vrep.get("error")}
        report["all_within_budget"] = roll_up((report["traces_within_budget"], None))
        report["warnings"].append(f"vias not checked: {vrep.get('error')}")
        return
    by_net = {e["net"]: e for e in vrep["nets"]}
    for rep in report["nets"]:
        rep["vias"] = _net_via_verdict(by_net.get(rep["net"]))
        rep["all_within_budget"] = roll_up((rep["traces_within_budget"],
                                            rep["vias"]["all_within_budget"]))
    via_nets = [{"net": e["net"], "current_model": e["current_model"],
                 **_net_via_verdict(e)} for e in vrep["nets"]]
    vias_ok = vrep["all_within_budget"]
    report["vias"] = {
        "checked": True,
        "model": vrep["model"],
        "via_plating_um": vrep["via_plating_um"],
        "board_thickness_mm": vrep["board_thickness_mm"],
        "via_count": sum(n["via_count"] for n in via_nets),
        "vias_checked": sum(n["vias_checked"] for n in via_nets),
        "nets": via_nets,
        "hot_vias": [{"net": e["net"], **v} for e in vrep["nets"]
                     for v in e["hot_vias"]],
        "unchecked_vias": [{"net": e["net"], **v} for e in vrep["nets"]
                           for v in e["unchecked_vias"]],
        "all_within_budget": vias_ok,
    }
    report["worst_via"] = vrep["worst"]
    report["all_within_budget"] = roll_up((report["traces_within_budget"], vias_ok))
    report["not_checked"] += [n for n in vrep["not_checked"]
                              if n not in report["not_checked"]]
    seen = set(report["warnings"])
    for w in vrep["warnings"]:
        if w not in seen:
            seen.add(w)
            report["warnings"].append(w)


# --- via ampacity (barrel current-carrying capacity) -----------------------


def _via_barrel_temp_rise(
    current_a: float, barrel_area_m2: float, *, external: bool = False,
    model: str = "ipc2221", kboard_factor: float = 1.0,
) -> float:
    """Temperature rise (°C) of a plated via barrel carrying ``current_a``.

    ``model`` selects the curve fit applied to the barrel-annulus copper area:
    ``"ipc2221"`` (default, unchanged) or ``"ipc2152"`` (the universal-chart fit
    with the same caveats as the trace path; ``kboard_factor`` applies the
    board-thermal-conductivity correction). A via is buried → internal derating
    in both models unless ``external=True``.

    Model: the IPC-2221 conductor ampacity curve fit ``I = k·ΔT^0.44·A^0.725``
    (the same closed form :func:`_ipc2221_temp_rise` uses for traces) applied to
    the via barrel, with ``A`` = the barrel's copper cross-section (the plated
    annulus) instead of a trace's w·t rectangle. Inverted for ΔT:
    ``ΔT = (I / (k·A^0.725))^(1/0.44)``.

    Rationale + citation: treating a plated through-hole as a short conductor and
    sizing it with the IPC-2221 trace equation on the barrel cross-section is the
    standard hand-calc shortcut (Saturn PCB Toolkit's "Via Current" tab and
    common app notes, e.g. PCBLibraries / Mentor app notes, do exactly this). A
    via is buried in the board, so we default to the **internal** derating
    (``k=0.024``); pass ``external=True`` for a barrel on an outer-cooled edge.

    Accuracy bound: this is a deliberately conservative, geometry-only estimate.
    It ignores the conductive heat-sinking into the connected planes/pads (which
    in practice lets a real via carry meaningfully more current than this model
    predicts) and the via's short length (the equation was fit for long traces).
    Treat it as an order-of-magnitude / relative-ranking screen — good for
    "this 0.2 mm drill via is hot at 5 A vs. a 0.5 mm one," not a thermal sign-off.
    Pairs with the DC barrel-resistance I²R in :func:`_via_barrel_resistance_ohm`.
    """
    if current_a <= 0:
        return 0.0
    if barrel_area_m2 <= 0:
        return math.inf         # no copper is not cool copper (#845)
    # Convert the barrel copper area (m²) to mils² for the fit.
    area_mils2 = barrel_area_m2 / (_MM_PER_MIL * 1e-3) ** 2
    if model == "ipc2152":
        f_loc = _IPC2152_F_EXTERNAL if external else _IPC2152_F_INTERNAL
        denom = (_IPC2152_K * area_mils2 ** _IPC2152_AREA_EXP * f_loc
                 * kboard_factor)
        if denom <= 0:
            return math.inf
        return (current_a / denom) ** (1.0 / _IPC2152_DT_EXP)
    k = _IPC2221_K_EXTERNAL if external else _IPC2221_K_INTERNAL
    return (current_a / (k * area_mils2 ** _IPC2221_AREA_EXP)) ** (1.0 / _IPC2221_DT_EXP)


def _via_currents_topology(
    pcb: dict, net_id: int, load: PDNLoad, copper_layers: list[str],
    *, copper_thickness_m: float, via_resistance_ohm: float,
    include_zones: bool, zone_resolution_mm: float,
) -> tuple[dict[tuple[float, float], float | None], list[str], dict | None, list[str]]:
    """Per-via current (A) from a coupled nodal solve, keyed by via ``at`` (mm).

    Mirrors :func:`segment_currents` but reads current through each via's
    layer-pair edges (``I = Δv / R_edge``) and takes the **max** over a via's
    edges as its barrel current (the hottest cross-section). Returns
    ``({at: current_a}, warnings, mesh block, excluded sinks)``; an empty dict means
    no source/sinks resolved (caller then falls back to the conservative model). A via none of
    whose edges the solve reached (copper not connected to the source) maps to
    ``None`` — its current is undetermined, not zero (SR-3225).
    """
    pads = pcb["pads"]
    source_pad = pads.get((load.source_ref, load.source_pad))
    sink_pads = [pads.get((s.ref, s.pad)) for s in load.sinks]
    rail = build_refined_rail(
        pcb, net_id, source=source_pad, sinks=[p for p in sink_pads if p is not None],
        zone_resolution_mm=zone_resolution_mm, include_zones=include_zones,
        copper_thickness_m=copper_thickness_m, via_resistance_ohm=via_resistance_ohm)
    graph, mesh = rail.graph, mesh_report(rail)
    source_node = rail.node(source_pad)
    if source_node is None:
        return {}, [f"source pad {load.source_ref}.{load.source_pad} not found "
                    f"or unrouted — fell back to conservative current"], mesh, []
    current_by_node, excluded = sink_currents(rail, source_node, load, sink_pads)
    warnings = excluded + rail.warnings
    voltages = _node_voltages(graph, source_node, current_by_node)

    via_current: dict[tuple[float, float], float | None] = {}
    for via in pcb["vias"]:
        if via.net_id != net_id:
            continue
        layers = [ly for ly in via.layers
                  if ly in copper_layers or ly in ("F.Cu", "B.Cu")]
        edge_max: float | None = None
        for top, bot in zip(layers[:-1], layers[1:]):
            a = _qkey(via.at[0], via.at[1], top)
            b = _qkey(via.at[0], via.at[1], bot)
            data = graph.get_edge_data(a, b)
            if data is None or a not in voltages or b not in voltages:
                continue
            r = data.get("resistance", 0.0)
            if r > 0:
                edge_max = max(edge_max or 0.0, abs(voltages[a] - voltages[b]) / r)
        via_current[(via.at[0], via.at[1])] = edge_max
    return via_current, warnings, mesh, excluded


@reads_board_copper
def check_via_ampacity(
    pcb_path: Path | str,
    net_currents: Optional[dict[str, float]] = None,
    *,
    loads: Optional[dict[str, dict]] = None,
    copper_thickness_m: float | dict[str, float] | None = None,
    via_resistance_ohm: float = DEFAULT_VIA_RESISTANCE_OHM,
    via_plating_um: float = DEFAULT_VIA_PLATING_UM,
    temp_c: float = 20.0,
    allowed_temp_rise_c: float = DEFAULT_ALLOWED_TEMP_RISE_C,
    ampacity_model: str = "ipc2221",
    board_thermal_conductivity_w_mk: Optional[float] = None,
    include_zones: bool = True,
    zone_resolution_mm: float = _DEFAULT_ZONE_RESOLUTION_MM,
) -> dict:
    """Via current-carrying-capacity check — the via half of
    :func:`check_ampacity`, which folds this in for its nets since SR-3225; call
    it directly for the full per-via records or a via-only verdict.

    ``ampacity_model`` (``"ipc2221"`` default / ``"ipc2152"``) and
    ``board_thermal_conductivity_w_mk`` mirror :func:`check_ampacity` and apply
    the same fit to the via barrel-annulus copper area. The default path is
    byte-identical to before; ``board_thermal_conductivity_w_mk`` is ignored
    under ``"ipc2221"``.

    Two current models, mixable in one call (same convention as
    ``check_ampacity``):

    * ``net_currents`` (``{net: current_a}``) — **conservative**: the full net
      current is assumed through *every* via on the net (an upper bound needing
      no topology; never under-reports).
    * ``loads`` (``{net: {source, sinks}}`` in :func:`analyze_pdn` shape) —
      **topology-aware**: per-via current comes from a coupled nodal solve
      (current through the via's layer-pair edges), so a via on a shared trunk
      is checked at the summed current and a leaf via at its own. A net in both
      ``loads`` and ``net_currents`` uses ``loads``. Falls back to the
      conservative current (with a warning) if the source/sinks don't resolve.

    For each via with drill geometry it reports the barrel copper cross-section
    (plated annulus), the current density (A/mm²), the I²R DC barrel power, and
    the estimated barrel temperature rise (see :func:`_via_barrel_temp_rise` for
    the model + its accuracy caveats — it is a conservative geometry-only screen,
    *not* a thermal sign-off). ``within_budget`` is ``temp_rise_c <=
    allowed_temp_rise_c``. A via that cannot be checked — no drill geometry
    (``geometry_missing``) or, under ``loads``, no current the solve could
    determine (``current_unknown``) — has ``within_budget: None``, an
    ``unchecked_reason``, a place in its net's ``unchecked_vias`` list and a
    structured warning, and is excluded from its net's verdict.

    The top-level ``all_within_budget`` is ``None`` when nothing failed but a
    via was unchecked, or something requested was not checked (#636): a net not
    on the board, a ``loads`` sink the solve left out, or no net requested.
    ``not_checked`` lists each as ``{net, why}``. A net routed in tracks with no
    vias has nothing to fail here and does not count as unchecked; one with no
    vias and no tracks (pour-only or unrouted) does.

    Returns ``{ok, pcb, model, allowed_temp_rise_c, temp_c, nets: [...], worst,
    all_within_budget, not_checked, warnings}`` or a structured ``{ok: False, error}`` — never
    a bare exception.
    """
    try:
        net_currents, loads = check_net_currents(net_currents), check_loads(loads)
        check_heating(via_plating_um, allowed_temp_rise_c, board_thermal_conductivity_w_mk)
        check_solver(via_resistance_ohm, zone_resolution_mm)
        if ampacity_model not in ("ipc2221", "ipc2152"):
            return {"ok": False, "error": f"unknown ampacity_model {ampacity_model!r} "
                    f"(expected 'ipc2221' or 'ipc2152')"}
        kboard_factor = _ipc2152_kboard_factor(board_thermal_conductivity_w_mk)
        pcb = _parse_pcb(pcb_path)
        net_names = pcb["net_names"]
        name_to_id = {name: nid for nid, name in net_names.items()}
        all_vias = pcb["vias"]
        tracked = {t.net_id for t in pcb["tracks"] if t.width_mm > 0}
        board_thickness_mm = pcb.get("board_thickness_mm", _DEFAULT_BOARD_THICKNESS_MM)
        copper_layers = pcb["copper_layers"]
        n_total_gaps = max(1, len(copper_layers) - 1)
        rho = copper_rho_at(temp_c)
    except InputError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # parse / IO failure → structured error
        return {"ok": False, "error": f"failed to parse {pcb_path!r}: {exc}"}

    nets_report: list[dict] = []
    warnings: list[str] = []
    not_checked: list[dict] = []
    without_vias: list[str] = []
    if not (net_currents or loads):
        _record_skip(None, "no net requested — nothing checked", not_checked, warnings)

    def _via_record(via: _Via, current_a: float | None) -> dict:
        rec: dict = {
            "at_mm": [round(via.at[0], 3), round(via.at[1], 3)],
            "layers": list(via.layers),
            "drill_mm": round(via.drill_mm, 4),
            "size_mm": round(via.size_mm, 4),
            "current_a": None if current_a is None else round(current_a, 4),
        }
        area_m2 = _via_barrel_area_m2(via.drill_mm, via_plating_um)
        if area_m2 <= 0:
            rec["geometry_missing"] = True
            rec["within_budget"] = None
            rec["unchecked_reason"] = "no drill geometry"
            return rec
        if current_a is None:
            rec["geometry_missing"] = False
            rec["current_unknown"] = True
            rec["within_budget"] = None
            rec["unchecked_reason"] = ("current undetermined (via not reached "
                                       "by the nodal solve from the source)")
            return rec
        # Spanned barrel length (full board thickness for a through via).
        n_pairs = max(1, len([ly for ly in via.layers
                              if ly in copper_layers or ly in ("F.Cu", "B.Cu")]) - 1)
        length_mm = board_thickness_mm * (n_pairs / n_total_gaps)
        r_ohm = _via_barrel_resistance_ohm(via.drill_mm, length_mm, via_plating_um,
                                           rho_ohm_m=rho)
        dt = _via_barrel_temp_rise(current_a, area_m2, model=ampacity_model,
                                   kboard_factor=kboard_factor)
        area_mm2 = area_m2 * 1e6
        rec.update({
            "barrel_area_mm2": round(area_mm2, 6),
            "current_density_a_per_mm2": round(current_a / area_mm2, 3) if area_mm2 else None,
            "barrel_resistance_mohm": round(r_ohm * 1000.0, 4),
            "power_dissipated_mw": round(current_a ** 2 * r_ohm * 1000.0, 4),
            "temp_rise_c": round(dt, 2),
            "within_budget": bool(dt <= allowed_temp_rise_c),
            "geometry_missing": False,
        })
        return rec

    def _emit_net(net_name: str, vias: list[_Via], via_current: dict, model: str,
                  *, complete: bool = True) -> None:
        if not vias:
            if name_to_id[resolve_net(net_name, name_to_id)] in tracked:
                without_vias.append(net_name)
                warnings.append(
                    f"net {net_name!r} has no vias — via ampacity is a barrel metric; skipped"
                )
            else:            # nothing shows the current is carried at all (#636)
                _record_skip(net_name, f"net {net_name!r} has no vias and no track segments "
                             f"(pour-only or unrouted) — skipped", not_checked, warnings)
            return
        records = []
        for via in vias:
            # A via the current map does not name is one the model never
            # reached: undetermined (``None``), never silently 0 A (SR-3225).
            cur = via_current.get((via.at[0], via.at[1]))
            records.append(_via_record(via, cur))
        n_missing = sum(1 for r in records if r.get("geometry_missing"))
        n_unknown = sum(1 for r in records if r.get("current_unknown"))
        for n, what in ((n_missing, "lack drill geometry"),
                        (n_unknown, "have no determinable current")):
            if n:
                _record_skip(net_name, f"net {net_name!r}: {n}/{len(records)} via(s) "
                             f"{what} — unchecked, listed in unchecked_vias",
                             not_checked, warnings)
        sized = [r for r in records if r.get("within_budget") is not None]
        records.sort(key=lambda r: (r.get("temp_rise_c") or -1.0), reverse=True)
        worst = max(sized, key=lambda r: r["temp_rise_c"]) if sized else None
        nets_report.append({
            "net": net_name,
            "current_model": model,
            "via_count": len(records),
            "vias_with_geometry": len(records) - n_missing,
            "vias_checked": len(sized),
            "vias": records,
            "hot_vias": [r for r in sized if not r["within_budget"]],
            "unchecked_vias": [r for r in records if r.get("within_budget") is None],
            "worst": {
                "at_mm": worst["at_mm"], "drill_mm": worst["drill_mm"],
                "current_a": worst["current_a"], "temp_rise_c": worst["temp_rise_c"],
                "current_density_a_per_mm2": worst["current_density_a_per_mm2"],
                "within_budget": worst["within_budget"],
            } if worst else None,
            "all_within_budget": (roll_up((r["within_budget"] for r in sized),
                                          complete=complete) if sized else True),
        })

    # Topology-aware nets first (they take precedence over net_currents).
    for net_name, load_spec in loads.items():
        net_id = _find_net(net_name, name_to_id, not_checked, warnings)
        if net_id is None:
            continue
        load = PDNLoad.from_dict({"net": net_name, **load_spec})
        net_vias = [v for v in all_vias if v.net_id == net_id]
        via_current, w, mesh, excluded = _via_currents_topology(
            pcb, net_id, load, copper_layers,
            copper_thickness_m=copper_thickness_m,
            via_resistance_ohm=via_resistance_ohm,
            include_zones=include_zones, zone_resolution_mm=zone_resolution_mm,
        )
        warnings.extend(w)
        short = _short_load(net_name, load_spec, excluded)
        not_checked.extend(short)
        if not via_current:
            # Fallback: conservative full-net current (sum of declared sinks).
            full = sum(abs(s.current_a) for s in load.sinks)
            via_current = {(v.at[0], v.at[1]): full for v in net_vias}
            _emit_net(net_name, net_vias, via_current, "conservative_fallback",
                      complete=not short)
        else:
            _emit_net(net_name, net_vias, via_current, "per_via",
                      complete=not short)
        if net_vias:
            nets_report[-1]["mesh"] = mesh

    for net_name, current_a in net_currents.items():
        if net_name in loads:
            continue
        net_id = _find_net(net_name, name_to_id, not_checked, warnings)
        if net_id is None:
            continue
        net_vias = [v for v in all_vias if v.net_id == net_id]
        via_current = {(v.at[0], v.at[1]): current_a for v in net_vias}
        _emit_net(net_name, net_vias, via_current, "conservative")

    worst_overall: Optional[dict] = None
    worst_dt = -1.0
    for rep in nets_report:
        w = rep.get("worst")
        if w and w["temp_rise_c"] > worst_dt:
            worst_dt = w["temp_rise_c"]
            worst_overall = {"net": rep["net"], **w}

    return {
        "ok": True,
        "pcb": str(pcb_path),
        "model": ("IPC-2152-via-barrel" if ampacity_model == "ipc2152"
                  else "IPC-2221-via-barrel"),
        "ampacity_model": ampacity_model,
        "board_thermal_conductivity_w_mk": board_thermal_conductivity_w_mk,
        "allowed_temp_rise_c": allowed_temp_rise_c,
        "temp_c": temp_c,
        "copper_thickness_m": copper_thickness_m,
        "via_plating_um": via_plating_um,
        "board_thickness_mm": board_thickness_mm,
        "nets": nets_report,
        "all_within_budget": roll_up(
            [*(r["all_within_budget"] for r in nets_report), *(True for _ in without_vias)],
            complete=not not_checked),
        "not_checked": not_checked,
        "worst": worst_overall,
        "warnings": warnings,
    }
