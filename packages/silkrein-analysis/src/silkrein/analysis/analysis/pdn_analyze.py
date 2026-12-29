"""Entry points: ``analyze_pdn``, ``analyze_all_power_rails``, ``segment_currents``.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Optional

import networkx as nx
from silkrein.core.analysis.board_stackup import reads_board_copper
from silkrein.core.analysis.net_lookup import roll_up
from silkrein.core.analysis.pdn_constants import (
    _DEFAULT_ZONE_RESOLUTION_MM,
    _PAD_SNAP_TOL_MM,
    DEFAULT_VIA_RESISTANCE_OHM,
)
from silkrein.core.analysis.pdn_parse import (
    _parse_pcb,
)
from silkrein.core.inputs import a_dict
from silkrein.core.kicad_files import project_error

from . import pdn_inputs as inputs
from .pdn_build import (
    RailGraph,
    build_refined_rail,
    mesh_report,
    track_current,
)
from .pdn_graph import _drop_floating_islands, _track_mm
from .pdn_pour import pour_necks
from .pdn_return import add_return
from .pdn_solver import (
    _effective_resistances,
    _nodal_analysis,
    _node_voltages,
)
from .pdn_types import (
    PDNLoad,
    drop_pct,
)
from .regulator_outputs import own_inductor_pads


@reads_board_copper
def segment_currents(
    pcb_path: Path | str,
    load: dict | PDNLoad,
    *,
    copper_thickness_m: float | dict[str, float] | None = None,
    via_resistance_ohm: float = DEFAULT_VIA_RESISTANCE_OHM,
    include_zones: bool = True,
    zone_resolution_mm: float = _DEFAULT_ZONE_RESOLUTION_MM,
) -> dict:
    """Per-track-segment current (A) for a net, from a coupled nodal solve.

    Solves the net's conductor graph with every sink drawing its real current
    (source grounded) and back-computes each track segment's current from the
    node-voltage drop across it (``I = Δv / R_segment``) — so a shared trunk
    correctly carries the sum of the leaf currents while a leaf carries only its
    own. Parallel traces between the same nodes split current by conductance, as
    physics dictates. The actionable input to a topology-aware ampacity check
    (vs. ``check_ampacity``'s conservative full-net-current bound).

    The graph is the one :func:`analyze_pdn` solves, refined the same way when a
    fill neck cuts a terminal off (#272), so the two agree on what is reachable.
    ``mesh`` is the same block it returns, ``None`` without a pour. Over its own
    pour a track is part of the sheet (#347): its current there is the sheet's
    current inside the track's width, and ``current_a`` is the highest along the
    segment.

    Requires an explicit ``source`` (no regulator-tree auto-resolution here).
    Returns ``{ok, net, total_current_a, segments: [{at_mm, layer, width_mm,
    length_mm, current_a}], pour_necks, mesh, excluded_sinks, warnings}`` or a structured
    ``{ok: False, error}``. ``excluded_sinks`` says which declared sinks the
    solve left out, so their current is in no segment.
    """
    inputs.check_solver(via_resistance_ohm, zone_resolution_mm)
    if isinstance(load, dict):
        load = PDNLoad.from_dict(load)
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    name_to_id = {name: nid for nid, name in net_names.items()}

    net_id = name_to_id.get(load.net)
    if net_id is None:
        for alt in (f"/{load.net}", load.net.lstrip("/")):
            if alt in name_to_id:
                net_id = name_to_id[alt]
                break
    if net_id is None:
        return {"ok": False, "net": load.net,
                "error": f"net {load.net!r} not found in pcb"}
    if not load.source_ref:
        return {"ok": False, "net": load.net,
                "error": "segment_currents needs an explicit source {ref, pad}"}

    pads = pcb["pads"]
    source_pad = pads.get((load.source_ref, load.source_pad))
    sink_pads = [pads.get((s.ref, s.pad)) for s in load.sinks]
    rail = build_refined_rail(
        pcb, net_id, source=source_pad, sinks=[p for p in sink_pads if p is not None],
        zone_resolution_mm=zone_resolution_mm, include_zones=include_zones,
        copper_thickness_m=copper_thickness_m, via_resistance_ohm=via_resistance_ohm)
    source_node = rail.node(source_pad)
    if source_node is None:
        return {"ok": False, "net": load.net,
                "error": f"source pad {load.source_ref}.{load.source_pad} "
                         f"not found or unrouted"}

    current_by_node, excluded = sink_currents(rail, source_node, load, sink_pads)
    voltages = _node_voltages(rail.graph, source_node, current_by_node)

    segments: list[dict] = []
    grids: dict = {}
    for tr, pieces in rail.tracks:
        current = track_current(rail, pieces, voltages, grids)
        if current is None:
            continue  # on an unsolved (unrouted) branch
        segments.append({
            "layer": tr.layer,
            "width_mm": round(tr.width_mm, 4),
            "length_mm": round(_track_mm(tr), 3),
            "current_a": current,
            "at_mm": [round((tr.start[0] + tr.end[0]) / 2.0, 3),
                      round((tr.start[1] + tr.end[1]) / 2.0, 3)],
        })

    return {
        "ok": True,
        "net": load.net,
        "total_current_a": sum(s.current_a for s in load.sinks),
        "segments": segments,
        # the most loaded straight cut across each pour island (#860)
        "pour_necks": pour_necks(rail, voltages),
        "mesh": mesh_report(rail),
        "excluded_sinks": excluded,
        "warnings": excluded + rail.warnings,
    }


def sink_currents(rail: RailGraph, source_node, load: PDNLoad,
                  sink_pads: list) -> tuple[dict, list[str]]:
    """``(current drawn at each node, warnings)``. A sink nothing reaches from
    the source is left out, and said so: its current is in no conductor here."""
    reached = nx.node_connected_component(rail.graph, source_node)
    currents: dict[tuple[int, int, str], float] = {}
    warnings: list[str] = []
    for sink, pad in zip(load.sinks, sink_pads, strict=True):
        node = rail.node(pad)
        if (sink.ref, sink.pad) == (load.source_ref, load.source_pad):
            warnings.append(f"sink {_self_sink_reason(load)} — its current is excluded")
        elif node is None:
            warnings.append(f"sink {sink.ref}.{sink.pad} unrouted — excluded")
        elif node not in reached:
            warnings.append(f"sink {sink.ref}.{sink.pad} has no connected path from "
                            f"the source — its current is excluded")
        else:
            currents[node] = currents.get(node, 0.0) + sink.current_a
    return currents, warnings


# --- source auto-resolution ------------------------------------------------


def _project_companion_path(pcb_path: Path) -> Optional[Path]:
    """Given a ``.kicad_pcb`` path, find the sibling ``.kicad_pro`` for
    describe_project to read. Returns ``None`` if no project file exists —
    the analyzer can still run, just without auto-source resolution. One that is there
    and cannot be read raises (#1046): the callers would work on without its nets' voltages.
    """
    pro = pcb_path.with_suffix(".kicad_pro")
    if why := project_error(pro):
        raise why
    return pro if pro.is_file() else None


def _auto_resolve_source(
    pro_path: Path, rail_name: str, sinks: Iterable[tuple[str, str]] = (),
) -> Optional[tuple[str, str]]:
    """Pick a canonical source pad for ``rail_name`` from 12a's power-tree.

    Resolution ladder:

    1. Regulator output: if any regulator's power_out_pins include
       ``rail_name``, return ``(regulator_ref, pin_number)``.
    2. Switching rail: the rail's pad of an inductor on a regulator's switching
       pin (#851). No regulator pin is on such a rail.
    3. External source: first connector-prefix (``J*``) pad on the rail.
    4. Battery source: first ``BT*`` pad on the rail.

    ``sinks`` are the ``(ref, pad)`` the caller named as loads: such a pad is never
    the source, nor is another pad of a connector or battery named there.

    Returns ``None`` when none of the above match — caller must fall back
    to the explicit ``source_ref``/``source_pad`` in the ``PDNLoad``, or
    surface an error.

    Deliberately avoids pads on other passives (R, C, L) and ICs marked as
    consumers (power_in pins) — those are sinks, not sources.
    """
    # Lazy import to keep the pdn module standalone-importable.
    from silkrein.core.schematic import describe_project

    from .annotate import annotate
    from .graph import NetGraph
    from .power_tree import build_power_tree

    try:
        describe = describe_project(pro_path)
    except Exception:
        return None
    graph = NetGraph.from_describe(describe)
    annotate(graph)
    tree = build_power_tree(graph)

    # Match rail name both with and without the hierarchical "/" prefix.
    loads = set(sinks)
    load_refs = {ref for ref, _pad in loads}
    candidates = {rail_name, rail_name.lstrip("/"), f"/{rail_name.lstrip('/')}"}

    for reg in tree["regulators"]:
        for out in reg.get("power_out_pins", []):
            pad = (reg["ref"], str(out["pin"]))
            if out.get("net_name") in candidates and pad not in loads:
                return pad

    for reg in tree["regulators"]:
        if reg["kind_guess"] == "boost":
            continue        # its inductor is on its input
        for coil, pad, net in own_inductor_pads(graph, reg["ref"]):
            if net in candidates and (coil, pad) not in loads:
                return (coil, pad)

    # External / top-level rail — look for connector or battery pads.
    for prefix in ("J", "BT"):
        for node in graph.nodes_on(rail_name):
            if node["ref"].startswith(prefix) and node["ref"] not in load_refs:
                return (node["ref"], str(node["pin"]))
    return None


def _no_source_error(load: PDNLoad) -> str:
    """Why no source was found for ``load``, and what to pass."""
    named = [f"{s.ref}.{s.pad}" for s in load.sinks if s.ref.startswith(("J", "BT"))]
    if named:
        return (f"rail {load.net!r}: no source given, and the only connector or battery "
                f"found on it ({', '.join(named)}) is the load you named, so nothing was "
                f"measured. Pass source: {{ref, pad}}, the pad the rail starts at (for a "
                f"converter, its inductor's output pad).")
    return (f"source omitted and auto-resolution failed — no regulator "
            f"output, connector pad, or battery pad found on net "
            f"{load.net!r}. Either provide {{source: {{ref, pad}}}} "
            f"explicitly, or check that a sibling .kicad_pro / "
            f".kicad_sch exists so 12a can walk the power tree.")


def _self_sink_reason(load: PDNLoad) -> str:
    return (f"{load.source_ref}.{load.source_pad} is the source of {load.net!r} too: from a "
            f"pad to itself no copper is measured")


def _without_self_sinks(report: dict, load: PDNLoad) -> dict:
    """``report`` with each sink that is the source pad itself taken out of the verdict
    (#851): its 0.0 mV says nothing about the rail. ``within_budget`` is then null, the
    sink is in ``not_checked`` and it is never ``worst``."""
    source = (load.source_ref, load.source_pad)
    own = [p for p in report["paths"]
           if p.get("reachable") and (p["sink"]["ref"], p["sink"]["pad"]) == source]
    if not own:
        return report
    why = _self_sink_reason(load)
    for path in own:
        path.update(within_budget=None, warning=why)
    report["not_checked"] = [
        *report.get("not_checked", []), {"net": load.net, "why": why}]
    report["warnings"].append(why)
    judged = [p for p in report["paths"] if p.get("reachable") and p not in own]
    worst = max(judged, key=lambda p: p["voltage_drop_mv"], default=None)
    report["worst"] = worst and {**worst["sink"], **{
        k: worst[k] for k in ("voltage_drop_mv", "within_budget")}}
    report["all_within_budget"] = roll_up((report["all_within_budget"], None))
    return report


# --- main entry point ------------------------------------------------------


def _discover_kwargs(
    copper_thickness_m: float, via_resistance_ohm: float,
    include_zones: bool, zone_resolution_mm: float, temp_c: float,
) -> dict:
    """The subset of solver settings the discovery probe must inherit.

    ``worst_case_pad`` picks the remotest pad from a real solve, so it has to
    see the same copper the caller's analysis will see — otherwise the probe
    could rank pads on a different board than the one being graded.
    """
    return {
        "copper_thickness_m": copper_thickness_m,
        "via_resistance_ohm": via_resistance_ohm,
        "include_zones": include_zones,
        "zone_resolution_mm": zone_resolution_mm,
        "temp_c": temp_c,
        # Ranking pads does not need a second, finer solve.
        "check_convergence": False,
    }


@reads_board_copper
def analyze_pdn(
    pcb_path: Path | str,
    load: dict | PDNLoad | None = None,
    *,
    discover: dict | None = None,
    copper_thickness_m: float | dict[str, float] | None = None,
    via_resistance_ohm: float = DEFAULT_VIA_RESISTANCE_OHM,
    include_zones: bool = True,
    zone_resolution_mm: float = _DEFAULT_ZONE_RESOLUTION_MM,
    coupled: bool = False,
    check_convergence: bool | None = None,
    temp_c: float = 20.0,
    solve_self_heating: bool = False,
    ambient_c: float = 20.0,
    thermal_resistance_c_per_w: float = 50.0,
    max_self_heating_iters: int = 25,
    self_heating_tol_c: float = 0.05,
) -> dict:
    """DC voltage-drop analysis for one power net's source→sinks path.

    ``temp_c`` (default 20 °C) scales copper resistivity via
    :func:`copper_rho_at` (0.393 %/°C) so track, via, and pour resistance all
    rise with operating temperature; at the 20 °C default the result is
    byte-identical to the temperature-agnostic computation.

    Returns a structured report with per-sink resistance, current, voltage
    drop, power dissipation, and a budget flag. Also reports the worst-case
    sink and any warnings (unrouted, pad not found, multiple paths collapsed).

    When ``include_zones`` is set (default), copper pours on the net are
    discretized into a resistor mesh at ``zone_resolution_mm`` spacing (finer,
    automatically, when a filled pour's neck would cut a terminal off — see
    ``mesh.refined_from_mm``) and spliced into the conductor graph — so a
    sink reachable only through a plane (the common case for GND /
    high-current rails) resolves instead of reporting "no path". For any net
    that ends up with a pour in its graph the source→sink resistance is
    computed as the **effective resistance** (2-D current spreading through
    the sheet), not a single shortest path. Track-and-via-only nets keep the
    exact shortest-path result.

    ``mesh.convergence`` says how far the answer still moves with the grid
    (#270). The rail is solved again at half the step; when no sink's
    resistance moves by more than ``threshold_pct`` the asked step stands, else
    the finer mesh replaces it and is tested in turn. ``max_change_pct`` is the
    largest change over the last halving, with a warning when it is still above
    the threshold. By default (``check_convergence=None``) this stops at
    25,000 mesh nodes; past that the block says ``checked: False`` and why, or
    reports the last change found. ``True`` goes on up to the node cap,
    ``False`` solves once at the asked step.

    A terminal pad on a thermal relief carries ``thermal_relief`` (its spokes'
    widths and their parallel resistance, #271), on its sink entry or on
    ``source``.

    With ``coupled`` (opt-in), every sink's drop is computed from a *single
    simultaneous nodal solve* with all sinks drawing their real current at
    once, rather than each sink in isolation. This captures the IR that one
    sink's current induces at another through shared copper (a shared plane or
    a shared supply trunk) — the per-sink model undercounts it. Each sink entry
    then carries ``self_voltage_drop_mv`` (its isolated I·R) and ``coupling_mv``
    (the extra from neighbours); the headline ``voltage_drop_mv`` and the budget
    verdict use the coupled value. For a single-sink net the coupled result is
    identical to the default, so ``coupled=True`` is always safe to pass.

    With ``solve_self_heating`` (opt-in, default ``False`` ⇒ ``temp_c`` is the
    caller input exactly as before) the analyzer solves the **IR-drop ⇄
    self-heating fixed point**: copper resistance rises with temperature
    (``copper_rho_at``), which raises the I²R dissipation, which raises the
    temperature, … We iterate this loop to convergence:

      1. Solve the net at the current temperature estimate ``T_k``.
      2. Sum the total copper power ``P`` dissipated on the net.
      3. Lumped thermal model: ``ΔT = P · thermal_resistance_c_per_w`` and the
         next estimate is ``T_{k+1} = ambient_c + ΔT`` (a single
         conductor-to-ambient thermal resistance θ — default 50 °C/W, a
         representative still-air value for a short power trace; the caller
         should pass a board-specific θ for a real sign-off).
      4. Repeat until ``|T_{k+1} − T_k| ≤ self_heating_tol_c`` or
         ``max_self_heating_iters`` is hit.

    Because ρ(T) is linear and θ·P is monotone, this is a contraction for any
    physical θ and converges in a handful of iterations. The result then carries
    a ``self_heating`` block ``{solved, converged, iterations, ambient_c,
    converged_temp_c, total_power_w, thermal_resistance_c_per_w}`` and the
    per-sink resistances/drops reflect the converged temperature. Higher total
    current ⇒ higher converged temperature.

    **The return (#860).** One net is solved, so the drop in the ground return is
    not in the figure: ``not_included`` says so. ``load["return_net"]`` (or the same
    key of ``discover``) solves it too, each sink's current going back from its own
    pad on that net to the source's (``return_pad`` on a sink or on ``source``
    names the pad; else the part's largest). Each sink then has ``return_drop_mv``
    and ``loop_drop_mv``, the budget is judged on the loop, and ``return_path`` has
    the return's own report. Current other rails send through the same ground is
    not in it.

    ``discover`` (opt-in, SR-653) replaces the explicit ``load`` with rail-sink
    **auto-discovery**: give it a net pattern and a current and it finds the
    rail's load pads itself. Use it when the caller does not know the board —
    an eval rubric cannot name pads on a design the agent laid out. The dict is
    forwarded to :func:`kicad_mcp.analysis.pdn_sinks.discover_rail_sinks`
    (``net_pattern`` required; ``total_current_a`` / ``per_load_current_a`` /
    ``current_hints`` / ``strategy`` / ``distribution`` / ``rail_voltage_v`` /
    ``max_drop_pct`` …), which documents the load-pad definition. The result
    carries a ``discovery`` block with the full per-pad classification. Because
    this entry point analyzes exactly one rail, a pattern matching more than
    one net is an error naming the matches — batch that through
    :func:`analyze_all_power_rails`. A ``net_pattern`` that is a net's own
    name is that net alone (``VOUT`` beside ``VOUT_FB`` is not ambiguous)
    unless ``pattern_mode="regex"`` is passed. Passing ``load`` behaves exactly as
    before, byte for byte.
    """
    if discover is not None:
        return _pdn_discover(
            load=load, discover=discover, pcb_path=pcb_path, copper_thickness_m=copper_thickness_m,
            via_resistance_ohm=via_resistance_ohm, include_zones=include_zones,
            zone_resolution_mm=zone_resolution_mm, temp_c=temp_c, coupled=coupled,
            solve_self_heating=solve_self_heating, ambient_c=ambient_c,
            thermal_resistance_c_per_w=thermal_resistance_c_per_w,
            max_self_heating_iters=max_self_heating_iters, self_heating_tol_c=self_heating_tol_c,
            check_convergence=check_convergence
        )


    if load is None:
        return {"ok": False, "error": (
            "analyze_pdn needs either load= (explicit {net, source, sinks}) or "
            "discover= (auto-discovery from a net pattern + a current)")}
    inputs.check_solver(via_resistance_ohm, zone_resolution_mm)
    if isinstance(load, dict):
        load = PDNLoad.from_dict(load)

    # --- self-heating fixed point (opt-in) ---------------------------------
    # Re-run the analysis at successively hotter copper until the temperature
    # implied by the dissipation stops moving. Each inner call uses the default
    # solve_self_heating=False path, so this is a clean outer loop with no
    # recursion hazard.
    if solve_self_heating:
        return _pdn_self_heating(
            temp_c=temp_c, max_self_heating_iters=max_self_heating_iters, pcb_path=pcb_path,
            load=load, copper_thickness_m=copper_thickness_m,
            via_resistance_ohm=via_resistance_ohm, include_zones=include_zones,
            zone_resolution_mm=zone_resolution_mm, coupled=coupled, ambient_c=ambient_c,
            thermal_resistance_c_per_w=thermal_resistance_c_per_w,
            self_heating_tol_c=self_heating_tol_c, check_convergence=check_convergence
        )


    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    name_to_id = {name: nid for nid, name in net_names.items()}

    net_id = name_to_id.get(load.net)
    if net_id is None:
        # KiCad often prefixes hierarchical nets with "/"; try both.
        for alt in (f"/{load.net}", load.net.lstrip("/")):
            if alt in name_to_id:
                net_id = name_to_id[alt]
                break
    if net_id is None:
        return {
            "ok": False,
            "net": load.net,
            "error": f"net {load.net!r} not found in pcb "
                     f"(available: {sorted(name_to_id)[:10]}…)",
        }

    auto_resolved = False
    if not load.source_ref:
        pro = _project_companion_path(Path(pcb_path))
        resolved = _auto_resolve_source(
            pro, load.net, [(s.ref, s.pad) for s in load.sinks]) if pro else None
        if resolved is None:
            return {"ok": False, "net": load.net, "error": _no_source_error(load)}
        load.source_ref, load.source_pad = resolved
        auto_resolved = True

    voltage_source = inputs.STATED
    if load.rail_voltage_v is None:
        volts, voltage_source = inputs.rail_voltage(pcb_path, load.net, board_nets=name_to_id)
        load = replace(load, rail_voltage_v=volts)

    # Resolve source + sinks to graph nodes.
    pads = pcb["pads"]
    source_pad = pads.get((load.source_ref, load.source_pad))
    if source_pad is None:
        return {
            "ok": False,
            "net": load.net,
            "error": (
                f"source pad {load.source_ref}.{load.source_pad} not found "
                f"in PCB footprints"
                + (" (auto-resolved from regulator tree)" if auto_resolved else "")
            ),
        }
    rail = _pdn_build_refined(
        pcb=pcb, net_id=net_id, copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm, temp_c=temp_c, include_zones=include_zones,
        zone_resolution_mm=zone_resolution_mm, check_convergence=check_convergence,
        load=load, source_pad=source_pad)
    warnings, graph, has_zone = rail.warnings, rail.graph, rail.has_zone
    source_node = rail.node(source_pad)
    if source_node is None:
        return {
            "ok": False,
            "net": load.net,
            "error": (
                f"source pad {load.source_ref}.{load.source_pad} at "
                f"{source_pad.world_at} has no conductor within "
                f"{_PAD_SNAP_TOL_MM} mm and isn't on a pour — net is unrouted"
                + ("" if include_zones else " (zone analysis disabled)")
            ),
        }

    (paths_report, total_current, budget_drop_v, sink_nodes, eff, nodal) = _pdn_sink_setup(
        load=load, pads=pads, rail=rail, coupled=coupled, source_node=source_node
    )

    total_current = _pdn_sink_paths(
        load=load, pads=pads, warnings=warnings, sink_nodes=sink_nodes, paths_report=paths_report,
        coupled=coupled, nodal=nodal, graph=graph, source_node=source_node, has_zone=has_zone,
        eff=eff, budget_drop_v=budget_drop_v, total_current=total_current
    )
    for entry in paths_report:
        relief = rail.relief(pads.get((entry["sink"]["ref"], entry["sink"]["pad"])))
        if relief:
            entry["thermal_relief"] = relief

    report = _without_self_sinks(_pdn_report(
        paths_report=paths_report, load=load, auto_resolved=auto_resolved,
        budget_drop_v=budget_drop_v, copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm, total_current=total_current, rail=rail,
        source_pad=source_pad, coupled=coupled, warnings=warnings,
        voltage_source=voltage_source
    ), load)
    return add_return(report, load, pcb, lambda back: analyze_pdn(
        pcb_path, back, copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm, include_zones=include_zones,
        zone_resolution_mm=zone_resolution_mm, coupled=coupled,
        check_convergence=check_convergence, temp_c=temp_c))


def _pdn_discover(
    *,
    load,
    discover,
    pcb_path,
    copper_thickness_m,
    via_resistance_ohm,
    include_zones,
    zone_resolution_mm,
    temp_c,
    coupled,
    solve_self_heating,
    ambient_c,
    thermal_resistance_c_per_w,
    max_self_heating_iters,
    self_heating_tol_c,
    check_convergence=None,
):
    """Discovery mode: refuse an explicit load alongside it, run rail discovery on the board, pick
    the requested (or only) rail, and re-enter analyze_pdn with the discovered load; every path
    returns the report or a structured error.

    Extracted verbatim from ``analyze_pdn`` (SR-1828).
    """
    if load is not None:
        return {"ok": False, "error": (
            "pass either load= (explicit sinks) or discover= "
            "(auto-discovery), not both")}
    from .pdn_sinks import discover_rail_sinks
    inputs.check_discover(discover, extra=("return_net",))
    spec = dict(discover)
    pattern = spec.pop("net_pattern", None)
    return_net = spec.pop("return_net", None)
    if not pattern:
        return {"ok": False, "error": (
            "discover= needs a 'net_pattern' — the rail to find sinks on")}
    spec.setdefault("max_drop_pct", 5.0)
    found = discover_rail_sinks(
        pcb_path, pattern,
        probe_kwargs=_discover_kwargs(
            copper_thickness_m, via_resistance_ohm, include_zones,
            zone_resolution_mm, temp_c),
        **spec)
    if len(found["matched_nets"]) > 1:
        return {"ok": False, "discovery": found, "error": (
            f"net_pattern {pattern!r} matched {found['matched_nets']} — "
            f"analyze_pdn analyzes one rail. Narrow the pattern, or use "
            f"analyze_all_power_rails, which batches every match.")}
    if not found["ok"]:
        return {"ok": False, "discovery": found, "error": found["error"]}
    rail = found["rails"][0]
    result = analyze_pdn(
        pcb_path, {**rail["load"], "return_net": return_net} if return_net else rail["load"],
        copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm,
        include_zones=include_zones,
        zone_resolution_mm=zone_resolution_mm,
        coupled=coupled, temp_c=temp_c,
        solve_self_heating=solve_self_heating, ambient_c=ambient_c,
        thermal_resistance_c_per_w=thermal_resistance_c_per_w,
        max_self_heating_iters=max_self_heating_iters,
        self_heating_tol_c=self_heating_tol_c,
        check_convergence=check_convergence,
    )
    result["discovery"] = found
    if result.get("rail_voltage_source"):
        result["rail_voltage_source"] = rail["rail_voltage_source"]
    result.setdefault("warnings", []).extend(rail.get("warnings", []))
    return result


def _pdn_self_heating(
    *,
    temp_c,
    max_self_heating_iters,
    pcb_path,
    load,
    copper_thickness_m,
    via_resistance_ohm,
    include_zones,
    zone_resolution_mm,
    coupled,
    ambient_c,
    thermal_resistance_c_per_w,
    self_heating_tol_c,
    check_convergence=None,
):
    """Self-heating: iterate analyze_pdn at the copper temperature the dissipated power implies
    (ambient plus theta times power) until it moves less than the tolerance or the iteration cap
    is hit, and report the converged (or last) result with the temperature trace.

    Extracted verbatim from ``analyze_pdn`` (SR-1828).
    """
    t_est = float(temp_c)
    history: list[float] = []
    converged = False
    settled_mm = zone_resolution_mm
    last_result: Optional[dict] = None
    iters = 0
    for iters in range(1, max_self_heating_iters + 1):
        last_result = analyze_pdn(
            pcb_path, load,
            copper_thickness_m=copper_thickness_m,
            via_resistance_ohm=via_resistance_ohm,
            include_zones=include_zones,
            zone_resolution_mm=settled_mm,
            coupled=coupled,
            temp_c=t_est,
            solve_self_heating=False,
            check_convergence=check_convergence if iters == 1 else False,
        )
        if not last_result.get("ok"):
            return last_result
        # Temperature scales every resistance alike, so the mesh that settled
        # the first pass serves the others.
        settled_mm = (last_result.get("mesh") or {}).get("step_mm") or settled_mm
        # Total copper power dissipated on the net (mW → W).
        total_power_w = sum(
            p.get("power_dissipated_mw", 0.0)
            for p in last_result.get("paths", [])
            if p.get("reachable")
        ) / 1000.0
        t_next = ambient_c + total_power_w * thermal_resistance_c_per_w
        history.append(t_next)
        if abs(t_next - t_est) <= self_heating_tol_c:
            t_est = t_next
            converged = True
            break
        t_est = t_next
    # One final solve at the converged temperature so the reported
    # resistances/drops are self-consistent with the converged ρ(T).
    last_result = analyze_pdn(
        pcb_path, load,
        copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm,
        include_zones=include_zones,
        zone_resolution_mm=zone_resolution_mm,
        coupled=coupled,
        temp_c=t_est,
        solve_self_heating=False,
        check_convergence=check_convergence,
    )
    if not last_result.get("ok"):
        return last_result
    final_power_w = sum(
        p.get("power_dissipated_mw", 0.0)
        for p in last_result.get("paths", [])
        if p.get("reachable")
    ) / 1000.0
    last_result["temp_c"] = t_est
    last_result["self_heating"] = {
        "solved": True,
        "converged": converged,
        "iterations": iters,
        "ambient_c": ambient_c,
        "converged_temp_c": t_est,
        "temp_rise_c": t_est - ambient_c,
        "total_power_w": final_power_w,
        "thermal_resistance_c_per_w": thermal_resistance_c_per_w,
        "temp_history_c": [round(t, 4) for t in history],
    }
    if not converged:
        last_result.setdefault("warnings", []).append(
            f"self-heating did not converge within {max_self_heating_iters} "
            f"iterations (tol {self_heating_tol_c} °C); reporting the last "
            f"estimate {t_est:.2f} °C — increase max_self_heating_iters or "
            f"check for a runaway θ·dP/dT > 1."
        )
    return last_result


def _pdn_build_refined(*, pcb, net_id, load, source_pad, **build) -> RailGraph:
    """The rail's conductor graph from the shared builder
    (:func:`.pdn_build.build_refined_rail`), refined until it reaches every
    terminal it can, with a warning when the net has no copper at all."""
    sinks = [pcb["pads"].get((s.ref, s.pad)) for s in load.sinks]
    rail = build_refined_rail(pcb, net_id, source=source_pad,
                              sinks=[p for p in sinks if p is not None], **build)
    if rail.graph.number_of_edges() == 0:
        rail.warnings.append(
            f"net {load.net!r} has no tracks, vias, or pours — did you run "
            f"autoroute / pour fill first?"
        )
    return rail


def _pdn_sink_setup(
    *,
    load,
    pads,
    rail,
    coupled,
    source_node,
) -> tuple:
    """Per-sink setup: the drop budget from the rail voltage, each sink pad snapped to a graph
    node, and (per mode) the zone-aware effective resistances or the coupled nodal solve that
    the per-sink report reads.

    Extracted verbatim from ``analyze_pdn`` (SR-1828).
    """
    graph, has_zone = rail.graph, rail.has_zone
    paths_report: list[dict] = []
    total_current = 0.0
    budget_drop_v = (None if load.rail_voltage_v is None
                     else load.rail_voltage_v * (load.max_drop_pct / 100.0))

    # Resolve every sink to a graph node up front so a single effective-
    # resistance solve covers all of them when a pour is in play.
    sink_nodes: dict[int, Optional[tuple[int, int, str]]] = {}
    for sink in load.sinks:
        sink_nodes[id(sink)] = rail.node(pads.get((sink.ref, sink.pad)))

    # A pour island no terminal reaches carries no current: drop it (#238).
    if has_zone:
        rail.mesh_info["islands_dropped"] = _drop_floating_islands(
            graph, [source_node, *sink_nodes.values()])

    # Effective resistance (true 2-D spreading) for pour-bearing nets; the
    # shortest-path branch below stays exact for track-only nets.
    eff: dict[tuple[int, int, str], Optional[float]] = {}
    if has_zone and not coupled:
        targets = [n for n in sink_nodes.values() if n is not None]
        if targets:
            eff = _effective_resistances(graph, source_node, targets)

    # Coupled mode: one simultaneous solve with every sink's real current
    # injected at once. Sinks that snap to the same node share that node's
    # current (and therefore its drop), so pre-sum by node.
    nodal: dict[tuple[int, int, str], Optional[dict]] = {}
    if coupled:
        current_by_node: dict[tuple[int, int, str], float] = {}
        for sink in load.sinks:
            node = sink_nodes[id(sink)]
            if node is not None:
                current_by_node[node] = (
                    current_by_node.get(node, 0.0) + sink.current_a
                )
        if current_by_node:
            nodal = _nodal_analysis(graph, source_node, current_by_node)
    return (
        paths_report,
        total_current,
        budget_drop_v,
        sink_nodes,
        eff,
        nodal,
    )


def _pdn_sink_paths(
    *,
    load,
    pads,
    warnings,
    sink_nodes,
    paths_report,
    coupled,
    nodal,
    graph,
    source_node,
    has_zone,
    eff,
    budget_drop_v,
    total_current,
):
    """The per-sink path report: resistance, current, drop, dissipation and the budget flag for
    each sink, with the unreachable and pad-not-found cases reported rather than raised, and the
    total current.

    Extracted verbatim from ``analyze_pdn`` (SR-1828).
    """
    for sink in load.sinks:
        total_current = _pdn_sink_report(
            pads=pads, sink=sink, warnings=warnings, sink_nodes=sink_nodes,
            paths_report=paths_report, coupled=coupled, nodal=nodal, graph=graph,
            source_node=source_node, has_zone=has_zone, eff=eff, budget_drop_v=budget_drop_v,
            load=load, total_current=total_current
        )
    return total_current


def _pdn_sink_report(
    *,
    pads,
    sink,
    warnings,
    sink_nodes,
    paths_report,
    coupled,
    nodal,
    graph,
    source_node,
    has_zone,
    eff,
    budget_drop_v,
    load,
    total_current,
) -> object:
    """Report one sink: its path resistance (zone-aware, coupled or graph shortest-path), current,
    drop, dissipation and budget flag, or why it is unreachable or its pad is missing; adds the
    sink's current to the running total.

    The body of a loop in ``analyze_pdn``'s sink loop (SR-1828), extracted verbatim; called once
    per item. A ``continue`` of the loop became ``return``. The loop-carried ``total_current``
    comes in and goes back out.
    """
    sink_pad = pads.get((sink.ref, sink.pad))
    if sink_pad is None:
        warnings.append(
            f"sink pad {sink.ref}.{sink.pad} not found in footprints"
        )
        return total_current
    sink_node = sink_nodes[id(sink)]
    if sink_node is None:
        paths_report.append({
            "sink": {"ref": sink.ref, "pad": sink.pad},
            "current_a": sink.current_a,
            "reachable": False,
            "warning": (
                f"no track within {_PAD_SNAP_TOL_MM} mm of "
                f"{sink.ref}.{sink.pad} and not on a pour — unrouted?"
            ),
        })
        return total_current

    path_nodes = None
    coupled_drop: Optional[float] = None
    if coupled:
        info = nodal.get(sink_node)
        if info is None:
            paths_report.append({
                "sink": {"ref": sink.ref, "pad": sink.pad},
                "current_a": sink.current_a,
                "reachable": False,
                "warning": "no connected path (copper doesn't bridge)",
            })
            return total_current
        res_ohm = info["self_r_ohm"]
        coupled_drop = info["drop_v"]
        # Representative least-resistance path for the breakdown display.
        try:
            path_nodes = nx.shortest_path(
                graph, source_node, sink_node, weight="resistance",
            )
        except nx.NetworkXNoPath:
            path_nodes = None
    elif has_zone:
        res_ohm = eff.get(sink_node)
        if res_ohm is None:
            paths_report.append({
                "sink": {"ref": sink.ref, "pad": sink.pad},
                "current_a": sink.current_a,
                "reachable": False,
                "warning": "no connected path (copper doesn't bridge)",
            })
            return total_current
        # Representative least-resistance path for the breakdown display.
        try:
            path_nodes = nx.shortest_path(
                graph, source_node, sink_node, weight="resistance",
            )
        except nx.NetworkXNoPath:
            path_nodes = None
    else:
        try:
            res_ohm = nx.shortest_path_length(
                graph, source_node, sink_node, weight="resistance",
            )
            path_nodes = nx.shortest_path(
                graph, source_node, sink_node, weight="resistance",
            )
        except nx.NetworkXNoPath:
            paths_report.append({
                "sink": {"ref": sink.ref, "pad": sink.pad},
                "current_a": sink.current_a,
                "reachable": False,
                "warning": "no connected path (tracks/vias don't bridge)",
            })
            return total_current

    # Isolated (self) I·R; in coupled mode the headline drop is the
    # simultaneous-solve potential, which folds in neighbour-induced IR.
    self_v_drop = sink.current_a * res_ohm
    v_drop = coupled_drop if coupled_drop is not None else self_v_drop
    power_mw = (sink.current_a ** 2) * res_ohm * 1000.0
    within_budget = None if budget_drop_v is None else abs(v_drop) <= budget_drop_v
    breakdown = _explain_path(graph, path_nodes) if path_nodes else {
        "segments": [], "via_count": 0, "length_mm": 0.0,
        "plane_edges": 0,
    }
    entry = {
        "sink": {"ref": sink.ref, "pad": sink.pad},
        "current_a": sink.current_a,
        "reachable": True,
        "resistance_mohm": res_ohm * 1000.0,
        "voltage_drop_mv": v_drop * 1000.0,
        "voltage_drop_pct": (None if budget_drop_v is None
                             else (v_drop / load.rail_voltage_v) * 100.0),
        "power_dissipated_mw": power_mw,
        "within_budget": within_budget,
        "path_segments": breakdown["segments"],
        "path_vias": breakdown["via_count"],
        "path_length_mm": breakdown["length_mm"],
    }
    if coupled:
        entry["self_voltage_drop_mv"] = self_v_drop * 1000.0
        entry["coupling_mv"] = (v_drop - self_v_drop) * 1000.0
        entry["resistance_method"] = "coupled_nodal"
    if breakdown.get("plane_edges"):
        entry["through_plane"] = True
        entry.setdefault("resistance_method", "effective_resistance")
    paths_report.append(entry)
    total_current += sink.current_a
    return total_current


def _pdn_report(
    *,
    paths_report,
    load,
    auto_resolved,
    budget_drop_v,
    copper_thickness_m,
    via_resistance_ohm,
    total_current,
    rail,
    source_pad,
    coupled,
    warnings,
    voltage_source,
):
    """Assemble the report: the worst reachable sink, totals, the budget verdict, the mesh and
    auto-source notes and the warnings.

    Extracted verbatim from ``analyze_pdn`` (SR-1828).
    """
    reachable = [p for p in paths_report if p.get("reachable")]
    worst: Optional[dict] = None
    mesh = mesh_report(rail)
    relief = rail.relief(source_pad)
    if reachable:
        worst = max(reachable, key=lambda p: p["voltage_drop_mv"])
    # Nothing drawn, or no budget: a drop with no verdict, never a pass (#845).
    not_checked = [{"net": load.net, "why": why} for why in (
        *([] if load.sinks else [inputs.no_sink(load.net)]),
        *([inputs.unknown_voltage(load.net)] if budget_drop_v is None else []))]
    warnings.extend(n["why"] for n in not_checked)
    verdicts = [p["within_budget"] for p in reachable]
    if len(reachable) != len(load.sinks):
        verdicts.append(False)
    return {
        "ok": True,
        "net": load.net,
        "source": {
            "ref": load.source_ref, "pad": load.source_pad,
            "auto_resolved": auto_resolved,
            **({"thermal_relief": relief} if relief else {}),
        },
        "rail_voltage_v": load.rail_voltage_v,
        "rail_voltage_source": voltage_source,
        "budget_drop_v": budget_drop_v,
        "budget_drop_mv": None if budget_drop_v is None else budget_drop_v * 1000.0,
        "copper_thickness_m": copper_thickness_m,
        "via_resistance_ohm": via_resistance_ohm,
        "total_current_a": total_current,
        "plane_aware": rail.has_zone,
        "coupled": coupled,
        "mesh": mesh,
        "paths": paths_report,
        "worst": {
            "ref": worst["sink"]["ref"], "pad": worst["sink"]["pad"],
            "voltage_drop_mv": worst["voltage_drop_mv"],
            "within_budget": worst["within_budget"],
        } if worst else None,
        "all_within_budget": roll_up(verdicts, complete=not not_checked),
        "not_checked": not_checked,
        "warnings": warnings,
    }



def _discover_specs(
    discover: dict, rail_voltages: dict, max_drop_pct: float,
) -> list[dict]:
    """``discover`` → one spec dict per rail pattern.

    Accepts a single spec or ``{"rails": [spec, …]}`` with the outer keys as
    shared defaults, so a batch of rails states the current model once.
    """
    base = dict(discover)
    specs = base.pop("rails", None)
    specs = [dict(base, **s) for s in specs] if specs else [base]
    for i, spec in enumerate(specs):
        spec.setdefault("rail_voltages", rail_voltages)
        spec.setdefault("max_drop_pct", max_drop_pct)
        inputs.check_discover(spec, f"discover.rails[{i}]" if discover.get("rails")
                              else "discover")
    return specs


def _discovered_rails(
    pcb_path: Path | str, spec: dict, explicit_nets: set, solver: dict,
) -> tuple[dict, list[dict]]:
    """Run one discovery spec and analyze what it found.

    Returns ``(discovery_report, per_rail_results)``. Every way discovery can
    find nothing produces an ``ok: False`` rail entry rather than an absent
    one, so the batch roll-up cannot come out clean on a rail that was never
    measured.
    """
    from .pdn_sinks import discover_rail_sinks
    spec = dict(spec)
    pattern = spec.pop("net_pattern", None)
    if not pattern:
        msg = "discover spec needs a 'net_pattern'"
        return ({"ok": False, "error": msg, "rails": []},
                [{"ok": False, "net": None, "error": msg}])

    probe = _discover_kwargs(
        solver["copper_thickness_m"], solver["via_resistance_ohm"],
        solver["include_zones"], solver["zone_resolution_mm"], 20.0)
    found = discover_rail_sinks(pcb_path, pattern, probe_kwargs=probe, **spec)
    if not found["rails"]:
        return found, [{"ok": False, "net": None, "error": found["error"],
                        "discovery": {"net_pattern": pattern,
                                      "board_nets": found["board_nets"]}}]

    out: list[dict] = []
    for rail in found["rails"]:
        if rail.get("error"):
            out.append({"ok": False, "net": rail["net"],
                        "error": rail["error"], "discovery": rail})
            continue
        if rail["net"] in explicit_nets:
            rail.setdefault("warnings", []).append(
                f"net {rail['net']!r} is also declared in currents= — the "
                f"explicit sinks win and the discovered ones are dropped")
            continue
        result = analyze_pdn(pcb_path, rail["load"], **solver)
        result["discovery"] = rail
        if result.get("rail_voltage_source"):
            result["rail_voltage_source"] = rail["rail_voltage_source"]
        result.setdefault("warnings", []).extend(rail.get("warnings", []))
        out.append(result)
    return found, out


@reads_board_copper
def analyze_all_power_rails(
    pcb_path: Path | str,
    currents: dict[str, list[dict]] | None = None,
    *,
    discover: dict | None = None,
    rail_voltages: Optional[dict[str, float]] = None,
    max_drop_pct: float = 5.0,
    copper_thickness_m: float | dict[str, float] | None = None,
    via_resistance_ohm: float = DEFAULT_VIA_RESISTANCE_OHM,
    include_zones: bool = True,
    zone_resolution_mm: float = _DEFAULT_ZONE_RESOLUTION_MM,
    coupled: bool = False,
    check_convergence: bool | None = None,
) -> dict:
    """Batch DC voltage-drop analysis across every rail in ``currents``.

    ``currents`` maps rail name → list of ``{ref, pad, current_a}`` sink
    dicts. The source pad for each rail is auto-resolved from Phase 12a's
    regulator tree — callers just declare "who draws what" without having
    to know where the rail originates.

    Rail nominal voltage is inferred from the net name via 12a's
    ``infer_rail_voltage`` (e.g. ``+3V3`` → 3.3 V, ``VBUS`` → 5.0 V) unless
    the spec declared the net's ``voltage_v`` (#702) or the optional
    ``rail_voltages`` dict gives it, which wins. ``rail_voltage_source`` on each
    rail says which (``stated`` | ``name`` | ``unknown``). A rail nothing gives a
    voltage has a drop and no verdict (``None``, #845); it is in ``not_checked``,
    as is a ``rail_voltages`` name that is no net and a rail with no sink.

    Returns::

      {
        "ok": True,
        "pcb": <path>,
        "rails": [<analyze_pdn result>, ...],
        "all_within_budget": bool,
        "worst": {"net", "ref", "pad", "voltage_drop_mv"} | None,
        "not_included": ["ground return"],
      }

    ``not_included`` (#860): each rail is judged on its own copper, not on the drop
    of its current on the way back. ``analyze_pdn`` solves that for one rail.

    Failing rails appear with ``ok: False`` in the list; the top-level
    ``ok`` stays True as long as the batch call itself ran — individual
    rail failures are reported per-rail, not as a fatal error.

    ``discover`` (opt-in, SR-653) adds **auto-discovered** rails, for callers who
    know a net pattern and a current but not the board's refdes/pad names. It
    is either one spec dict (``{net_pattern, total_current_a, …}``) or
    ``{"rails": [spec, …]}`` with per-spec overrides; every key is forwarded to
    :func:`kicad_mcp.analysis.pdn_sinks.discover_rail_sinks`, which documents
    the load-pad definition. Unlike ``currents``, one spec can expand to
    several rails — the pattern resolves against the board. Discovery failures
    (pattern matched nothing, rail has no load pad, no current stated) land as
    ``ok: False`` rail entries, so ``all_within_budget`` goes False rather than
    a rail silently vanishing from the batch. ``currents`` wins on any net both
    reach, and ``discovery`` on the result records what was found.
    """
    currents = a_dict(currents or {}, "currents", "{'VOUT': [{'ref': …, 'pad': …, "
                      "'current_a': 0.5}]}")
    given = inputs.check_rail_voltages(rail_voltages)
    drop_pct(max_drop_pct)
    for rail_name, sinks in currents.items():
        PDNLoad.from_dict({"net": rail_name, "sinks": sinks}, f"currents[{rail_name!r}]")
    if not currents and discover is None:
        return {"ok": False, "pcb": str(pcb_path), "rails": [],
                "all_within_budget": False, "worst": None,
                "error": ("analyze_all_power_rails needs either currents= "
                          "({net: [sinks]}) or discover= (auto-discovery from "
                          "net patterns + currents)")}
    board_nets = [n for n in _parse_pcb(pcb_path)["net_names"].values() if n]
    rail_voltages, not_checked = inputs.voltages_by_net(given, board_nets)
    warnings = [n["why"] for n in not_checked]
    per_rail: list[dict] = []
    for rail_name, sinks in currents.items():
        voltage, voltage_source = inputs.rail_voltage(
            pcb_path, rail_name, rail_voltages, board_nets)
        per_rail.append(analyze_pdn(
            pcb_path,
            {
                "net": rail_name,
                "sinks": sinks,
                "rail_voltage_v": voltage,
                "max_drop_pct": max_drop_pct,
            },
            copper_thickness_m=copper_thickness_m,
            via_resistance_ohm=via_resistance_ohm,
            include_zones=include_zones,
            zone_resolution_mm=zone_resolution_mm,
            coupled=coupled,
            check_convergence=check_convergence,
        ))
        if per_rail[-1].get("rail_voltage_source"):
            per_rail[-1]["rail_voltage_source"] = voltage_source

    discovery: list[dict] = []
    if discover is not None:
        solver = {
            "copper_thickness_m": copper_thickness_m,
            "via_resistance_ohm": via_resistance_ohm,
            "include_zones": include_zones,
            "zone_resolution_mm": zone_resolution_mm,
            "coupled": coupled,
            "check_convergence": check_convergence,
        }
        for spec in _discover_specs(discover, rail_voltages, max_drop_pct):
            found, rails = _discovered_rails(
                pcb_path, spec, set(currents), solver)
            discovery.append(found)
            per_rail.extend(rails)

    # Global worst-case across all rails (by V_drop mV). Ignore rails that
    # bailed before producing a worst-case entry.
    worst_overall: Optional[dict] = None
    worst_drop = -1.0
    for result in per_rail:
        w = result.get("worst")
        if not w:
            continue
        drop = w.get("voltage_drop_mv", 0)
        if drop > worst_drop:
            worst_drop = drop
            worst_overall = {"net": result["net"], **w}

    not_checked += [n for r in per_rail for n in r.get("not_checked", ())]
    all_ok = roll_up((r.get("all_within_budget", False) if r.get("ok") else False
                      for r in per_rail), complete=not not_checked)

    out = {
        "ok": True,
        "pcb": str(pcb_path),
        "rails": per_rail,
        "all_within_budget": all_ok,
        "not_checked": not_checked,
        "worst": worst_overall,
        "warnings": warnings,
        "not_included": sorted({x for r in per_rail for x in r.get("not_included", ())}),
    }
    if discovery:
        out["discovery"] = discovery
    return out


def _explain_path(graph: nx.Graph, nodes: list) -> dict:
    """Summarize a path's segments + vias for the report's per-sink breakdown.

    Pour-mesh edges (``kind="plane"``) are collapsed into a single
    ``plane_edges`` count rather than emitting one zero-information segment per
    grid hop; ``stitch`` edges (the ~0 Ω pad/via→copper links), ``spoke`` edges
    (reported as ``thermal_relief``) and ``pad_barrel`` edges (a THT pad's
    layer-to-layer join, #245) are skipped.
    """
    segments = []
    via_count = 0
    plane_edges = 0
    total_length = 0.0
    for u, v in zip(nodes[:-1], nodes[1:]):
        data = graph.get_edge_data(u, v)
        if data is None:
            continue
        kind = data.get("kind")
        if kind == "via":
            via_count += 1
        elif kind == "plane":
            plane_edges += 1
        elif kind in ("stitch", "spoke", "pad_barrel"):
            continue
        else:
            total_length += data.get("length_mm", 0.0)
            segments.append({
                "length_mm": round(data.get("length_mm", 0.0), 3),
                "width_mm": data.get("width_mm"),
                "layer": data.get("layer"),
                "resistance_mohm": round(data["resistance"] * 1000.0, 4),
            })
    return {
        "segments": segments,
        "via_count": via_count,
        "plane_edges": plane_edges,
        "length_mm": round(total_length, 3),
    }
