"""SR-2555 — solve single-ended trace WIDTH on a stackup that does not move.

``board.impedance_solve: "width"``, the default (#831). ``"height"``, the default
before, back-solves dielectric heights at a fixed width
(:func:`.board_spec_impedance.solve_impedance_stackup`), which hits the target
on a laminate no fab lists. Here the stackup is held as published — the fab's
default entry, the one ``board.fab_stackup`` names, or the spec's own list —
and each single-ended ``impedance_targets`` entry gets the width that hits it,
bounded by the fab's track-width floor. The report has the height solve's
shape, so the net class, the ``.kicad_dru`` rule and the build result read it
through the path they already use; differential targets keep theirs
(:mod:`.diff_pair_impedance`), on the same held stackup.

A target that cannot be met is a record with ``feasible: False``, a ``status``
and no ``width_mm``: no net class and no DRU rule is written for it, and the
width is never clamped to the floor and called a match.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from .fab_capabilities import fab_floor, sourced_floor

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .board_spec_model import BoardSpec, DesignRules

SOLVE_MODES = ("height", "width")
#: What a spec that states no ``impedance_solve`` gets (#831).
DEFAULT_SOLVE_MODE = "width"

#: The layer an impedance ``.kicad_dru`` rule with no ``(layer …)`` clause was
#: solved for — every rule written before SR-3162, and every F.Cu target since.
DEFAULT_RULE_LAYER = "F.Cu"
#: The optional ``(layer "…")`` clause after a rule's condition, as a regex
#: fragment with a ``layer`` group (SR-3162).
DRU_LAYER_CLAUSE_RE = r'(?:\(layer\s+"(?P<layer>[^"]+)"\)\s*)?'


def dru_layer_clause(layer: str | None) -> str:
    """``\\t(layer "<layer>")\\n`` for an impedance rule solved off
    :data:`DEFAULT_RULE_LAYER`, ``""`` for one on it (SR-3162).

    The clause is the project's record of the layer a target's width was
    solved for — the impedance table reads it back on a board that is not
    routed yet — and it scopes KiCad's width check to that layer: the width
    that makes the target on In1 is not the width that makes it on F.Cu. An
    F.Cu target writes no clause, so its rule is unchanged."""
    if not layer or layer == DEFAULT_RULE_LAYER:
        return ""
    return f'\t(layer "{layer}")\n'


def holds_stackup(board) -> bool:
    """True when ``board``'s widths are solved on a fixed stackup (the default)."""
    return getattr(board, "impedance_solve", DEFAULT_SOLVE_MODE) == "width"


def back_solves_heights(board) -> bool:
    """True when the emitted dielectric heights are solved from the targets."""
    return bool(board.controlled_impedance and board.impedance_targets
                and not holds_stackup(board))


def parse_impedance_solve(raw: dict) -> str:
    """``board.impedance_solve`` from a spec dict. A stated ``"width"`` without
    ``controlled_impedance`` is refused: nothing would be solved."""
    mode = raw.get("impedance_solve")
    if mode is None:
        return DEFAULT_SOLVE_MODE
    if mode not in SOLVE_MODES:
        msg = f"board.impedance_solve must be one of {list(SOLVE_MODES)}, got {mode!r}"
        raise ValueError(msg)
    if mode == "width" and not raw.get("controlled_impedance"):
        msg = "board.impedance_solve 'width' needs board.controlled_impedance: true"
        raise ValueError(msg)
    return str(mode)


def width_floor(board: BoardSpec, dr: DesignRules) -> tuple[float, str]:
    """``(mm, where it comes from)`` — the stricter of the fab profile's minimum
    track and the board's own rule, as :func:`.net_settings._netclass_floors`."""
    from .board_spec_fabs import get_fab_profile
    profile = get_fab_profile(board.fab_profile)
    return sourced_floor(profile, "min_track_width_mm", dr.min_track_width_mm)


def _no(record: dict, status: str, reason: str, **extra) -> dict:
    return {**record, "feasible": False, "ok": False, "applied": False, "status": status,
            "width_mm": None, "achieved_z0_ohm": None, "reason": reason, **extra}


def _model_block(geo, width: float | None) -> dict:
    from ..analysis.single_ended_line import (
        ACCURACY_PCT,
        LIMITS,
        NOT_MODELLED,
        model_ratios,
    )
    out = {"name": geo.model,
           "valid_for": {k: list(v) for k, v in LIMITS[geo.model].items()},
           "here": {k: round(v, 4) for k, v in model_ratios(geo, width).items()},
           "accuracy_vs_2d_solver_pct": ACCURACY_PCT[geo.model],
           "not_modelled": list(NOT_MODELLED)}
    if getattr(geo, "masked", False):
        from ..analysis.line_models import (
            MASK_LIMITS,
            MASK_MODEL,
            MASK_RATIO_ACCURACY_PCT,
        )
        out["mask_model"] = {
            "name": MASK_MODEL,
            "valid_for": {k: list(v) for k, v in MASK_LIMITS.items()},
            "ratio_accuracy_vs_2d_solver_pct": MASK_RATIO_ACCURACY_PCT}
    return out


def _solved_for(geo, width: float) -> dict:
    """SR-3120: which figure ``achieved_z0_ohm`` is. On an outer layer
    ``solved_for`` is ``"masked"`` when the stackup declares a solder mask and
    ``"bare_copper"`` when it does not; a declared mask adds itself and both
    figures. Nothing on an inner layer."""
    if geo.kind != "microstrip":
        return {}
    if geo.mask is None:
        return {"solved_for": "bare_copper"}
    bare = geo.z0(width)
    out = {"solved_for": "masked" if geo.masked else "bare_copper",
           "mask": geo.mask.to_dict(), "achieved_bare_ohm": round(bare, 2),
           "achieved_masked_ohm": round(geo.line_z0(width), 2) if geo.masked else None}
    if not geo.masked:
        from ..analysis.line_models import mask_out_of_range
        out["mask_reason"] = "; ".join(mask_out_of_range(
            geo.copper_mm, geo.mask.thickness_mm, geo.mask.eps_r, geo.mask.base_mm))
    return out


def _analysis_z0(stack, layer: str, width: float) -> float | None:
    """What ``analyze_impedance`` and the coupon / order-note tables will read
    for this trace as the line's impedance (the masked figure where the stackup
    declares a mask, SR-3120). Since SR-3037 that is the model the solve itself
    used, so the two agree; the figure stays on the record as the check that
    they do."""
    from ..analysis.tline import layer_geometry, line_z0_for
    geo = layer_geometry(stack, layer)
    try:
        return None if geo is None else round(line_z0_for(geo, width), 2)
    except ValueError:      # OutsideModelRange: the readers refuse it too
        return None


def solve_target(stack, record: dict, floor_mm: float, floor_source: str) -> dict:
    """One target: ``record`` (``net``, ``z0_ohm``, ``layer``) plus its verdict."""
    from ..analysis.single_ended_line import line_geometry, out_of_range, solve_width
    z0, layer = record["z0_ohm"], record["layer"]
    geo = line_geometry(stack, layer)
    if geo is None:
        return _no(record, "no_geometry", (
            f"layer {layer!r} is not a copper layer of the stackup, or a dielectric "
            f"beside it has no height or dielectric constant"))
    record = {**record, "kind": geo.kind, "geometry": geo.to_dict(),
              "width_floor_mm": floor_mm, "width_floor_source": floor_source}
    bad = out_of_range(geo, None)
    if bad:
        return _no(record, "outside_model_range", (
            f"the {geo.kind} on {layer} cannot be solved here: {'; '.join(bad)}"),
            model=_model_block(geo, None))
    exact = solve_width(geo, z0)
    if exact is None:
        return _no(record, "unreachable", f"no trace width on {layer} gives {z0:g} ohm",
                   model=_model_block(geo, None))
    # 1 um, as the differential widths: the DSN Freerouting reads is no finer.
    width = round(exact, 3)
    bad = out_of_range(geo, width)
    if width < floor_mm - 1e-9:
        # The Z0 a floor-wide trace has is the highest this layer can be built at.
        at_floor = None if out_of_range(geo, floor_mm) else round(geo.line_z0(floor_mm), 2)
        reason = (f"{z0:g} ohm on {layer} needs a {width:g} mm trace, below the "
                  f"{floor_mm:g} mm floor ({floor_source})")
        if at_floor is not None:
            reason += (f"; the nearest that can be made is the floor width, {floor_mm:g} mm, "
                       f"which is {at_floor:g} ohm, the highest this layer reaches")
        if bad:
            reason += f" ({'; '.join(bad)}, so the needed width is an estimate)"
        return _no(record, "below_width_floor", reason, required_width_mm=width,
                   z0_at_floor_ohm=at_floor, model=_model_block(geo, width))
    if bad:
        return _no(record, "outside_model_range", (
            f"{z0:g} ohm on {layer} would be about {width:g} mm, but {'; '.join(bad)} "
            f"for {geo.model}"), model=_model_block(geo, width))
    achieved = geo.line_z0(width)
    return {**record, "feasible": True, "ok": True, "applied": True, "status": "solved",
            "width_mm": width, "achieved_z0_ohm": round(achieved, 2),
            **_solved_for(geo, width),
            "error_pct": round(100.0 * (achieved / z0 - 1.0), 3),
            "analysis_z0_ohm": _analysis_z0(stack, layer, width),
            "model": _model_block(geo, width)}


def _ways_out(board: BoardSpec, rec: dict) -> dict:
    """``rec``, and for a width under the floor what would meet the target: the
    board's own track rule where the fab makes a finer one, a stackup with more
    dielectric under the layer, or the height solve."""
    if rec["status"] != "below_width_floor":
        return rec
    from .board_spec_fabs import get_fab_profile
    profile = get_fab_profile(board.fab_profile)
    fab_min, need, ways = fab_floor(profile, "min_track_width_mm"), rec["required_width_mm"], []
    if fab_min <= need + 1e-9:
        ways.append(f"board.design_rules.min_track_width_mm: {need:g} ({profile.key}'s fab "
                    f"makes {fab_min:g} mm; the floor is this board's own rule)")
    ways += ["a board.fab_stackup with more dielectric under this layer",
             "impedance_solve: 'height' with a width_mm (a custom stackup)"]
    return {**rec, "fab_min_track_width_mm": fab_min,
            "reason": f"{rec['reason']}. What would meet it: {'; or '.join(ways)}"}


def _held_stackup(board: BoardSpec) -> dict:
    """The name of what is held, and whether a fab publishes it."""
    from .board_spec_rules import stackup_provenance
    p = stackup_provenance(board)
    match = p.get("catalog_match") or {}
    exact = match.get("status") == "exact"
    out = {"source": p["source"], "entry": match["entry"] if exact else p["entry"],
           "fab_profile": p["fab_profile"], "published": exact}
    if p.get("order_note"):
        out["order_note"] = p["order_note"]
    return out


def _records(board: BoardSpec) -> Iterable[dict]:
    from .board_spec_impedance import _target_field
    from .diff_pair_impedance import is_differential_target
    for t in board.impedance_targets:
        if is_differential_target(t):
            continue
        yield {"net": str(_target_field(t, "net", "name", default="?")),
               "z0_ohm": _target_field(t, "z0", "z0_ohm", "impedance_ohm"),
               "layer": str(_target_field(t, "layer", default="F.Cu")),
               "requested_width_mm": _target_field(t, "width_mm", "width")}


def _warnings_for(rec: dict, tolerance_pct: float) -> list[str]:
    net = rec["net"]
    if not rec["feasible"]:
        return [(f"impedance target {net!r} is NOT met: {rec['reason']}. No width rule "
                 f"was written for this net")]
    out = []
    asked = rec["requested_width_mm"]
    if asked is not None and abs(float(asked) - rec["width_mm"]) > 5e-4:
        out.append(
            f"impedance target {net!r}: width_mm {float(asked):g} is not used "
            f"(impedance_solve 'width', the default, keeps the stackup and solves the "
            f"width); {rec['width_mm']:g} mm gives {rec['achieved_z0_ohm']:g} ohm on "
            f"{rec['layer']}. impedance_solve: 'height' keeps {float(asked):g} mm and "
            f"changes the dielectric heights, which is a custom stackup")
    read = rec["analysis_z0_ohm"]
    if read is None or abs(read / rec["z0_ohm"] - 1.0) * 100.0 > tolerance_pct:
        out.append(
            f"impedance target {net!r}: the reading tools (analyze_impedance, "
            f"coupons, the stackup order note) will read "
            f"{'nothing' if read is None else f'{read:g} ohm'} for this trace; the "
            f"solve used {rec['model']['name']} ({rec['achieved_z0_ohm']:g} ohm)")
    return out


def solve_impedance_widths(board: BoardSpec, *,
                           design_rules: DesignRules | None = None) -> dict:
    """Solve each single-ended target's width on the held stackup.

    Returns the height solve's keys (``stackup``, ``base_thickness_mm``,
    ``thickness_mm``, ``targets``, ``warnings``, …) plus ``solve: "width"``,
    ``feasible`` (every target met) and ``held_stackup``. Each target carries
    ``status`` (``solved`` | ``below_width_floor`` | ``outside_model_range`` |
    ``unreachable`` | ``no_geometry`` | ``invalid_target`` | ``duplicate_net``),
    ``feasible``, ``width_mm`` (``None`` unless solved), ``achieved_z0_ohm``,
    the ``model`` with its validity range, and ``analysis_z0_ohm``.
    """
    from .board_spec_fabs import get_fab_profile
    from .board_spec_impedance import _CI_TOLERANCE_PCT
    from .board_spec_mask import analysis_stack
    from .board_spec_rules import _base_stackup, resolve_design_rules
    from .wide_track import wide_target_warnings

    stackup = [replace(layer) for layer in _base_stackup(board)]
    stack = analysis_stack(board, stackup)
    rules = design_rules or resolve_design_rules(board)
    floor, source = width_floor(board, rules)
    targets: list[dict] = []
    seen: set[str] = set()
    for rec in _records(board):
        try:
            rec["z0_ohm"] = float(rec["z0_ohm"])
        except (TypeError, ValueError):
            rec["z0_ohm"] = None
        if rec["z0_ohm"] is None or not 0.0 < rec["z0_ohm"] < float("inf"):
            targets.append(_no(rec, "invalid_target", "it has no positive 'z0'"))
        elif rec["net"] in seen:    # one net class per net: one width
            targets.append(_no(rec, "duplicate_net", (
                "the net already has a target, and a net class holds one width")))
        else:
            seen.add(rec["net"])
            targets.append(_ways_out(board, solve_target(stack, rec, floor, source)))

    held = _held_stackup(board)
    warnings = [w for rec in targets for w in _warnings_for(rec, _CI_TOLERANCE_PCT)]
    warnings += wide_target_warnings(targets, rules.default_track_width_mm, board.layers)
    if targets and not held["published"]:
        warnings.append(
            f"impedance widths were solved on a stackup that is not one "
            f"{held['fab_profile']} publishes (source: {held['source']}); name one "
            f"with board.fab_stackup")
    total = sum(ly.thickness_mm for ly in stackup)
    thinnest = fab_floor(get_fab_profile(board.fab_profile), "min_board_thickness_mm")
    return {
        "solve": "width",
        "feasible": all(t["feasible"] for t in targets),
        "held_stackup": held,
        "stackup": stackup,
        "base_thickness_mm": round(total, 4),
        "thickness_mm": round(total, 4),
        "manufacturable_thickness": total >= thinnest - 1e-9,
        "min_board_thickness_mm": thinnest,
        "targets": targets,
        "warnings": warnings,
    }


def solved_targets(targets: list, ci_report: dict | None) -> list:
    """The ``impedance_targets`` entries a width rule may be written for: all of
    them for the height solve, and on a width solve only each solved net's first
    single-ended entry — an unmet target's declared ``width_mm`` is not a match."""
    if (ci_report or {}).get("solve") != "width":
        return targets
    from .diff_pair_impedance import is_differential_target
    left = {t["net"] for t in ci_report["targets"] if t["feasible"]}
    out = []
    for t in targets:
        net = str(t.get("net") or t.get("name"))
        if net in left and not is_differential_target(t):
            left.discard(net)
            out.append(t)
    return out


def fab_warnings(board: BoardSpec) -> list[dict]:
    """``validate_against_fab`` items: one per target the held stackup cannot meet."""
    if not (board.controlled_impedance and holds_stackup(board)):
        return []
    return [{"rule": "impedance width", "severity": "warning", "net": t["net"],
             "requested": t["z0_ohm"], "minimum": None, "status": t["status"],
             "message": f"impedance target {t['net']!r} is NOT met: {t['reason']}"}
            for t in solve_impedance_widths(board)["targets"] if not t["feasible"]]
