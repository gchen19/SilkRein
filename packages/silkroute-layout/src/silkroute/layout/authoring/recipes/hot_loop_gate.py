"""Redirect #2 lever B: external-FET gate-net inner escape vias.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

from pathlib import Path

from silkroute.analysis.analysis.pdn import _parse_pads
from silkroute.core import sexpr
from silkroute.route.autorouter.dsn_si import FixedVia

from .hot_loop_drc import (
    _drc_filter_return_vias,
)

# --- Redirect #2 lever B: external-FET gate-net inner escape ----------------
#
# On an external-FET synchronous-buck controller the commutation cluster (FET
# pair + input cap + inductor) is frozen at a STANDOFF past the analog companion
# ring (_HB_COMPANION_STANDOFF, board_placer), so the loop doesn't collide with
# the FB/TRIP/EN/boot companions. The cost: every 2-node gate / PGND-return net
# (controller DRVH/DRVL/PGND ↔ FET) must then cross that dense F.Cu companion
# ring to reach its controller pin — the structural residual Freerouting leaves
# unrouted (design/powerstage_routability_scoping_2026-06-27.md, population #1).
#
# Lever B drops a small via-IN-PAD at BOTH terminals of each such net so the
# router can dive the connection onto a free inner/back layer instead of fighting
# the top-side ring. NO stamped inner track: the switcher quiet-zone keep-out
# spans every copper layer over the FET/inductor cluster, so a deterministic
# inner track there is dropped by the keep-out DRC (measured — every gate track
# probed items_not_allowed); the via-in-pad lets FR route AROUND the keep-out on
# an inner layer, which it does. Measured tps59124 (real Freerouting, gallery
# 4-layer stack): 13 → 11 unrouted. Companion nets (VFB/VBST/EN/TRIP) were tried
# too and made it WORSE (13 → 14 — the extra via-in-pad field displaced FR; the
# "stamp-clean copper can lose post-route" lesson), so the escape is gate/PGND
# only.


def _half_bridge_gate_nets(circuit, bridges):
    """The 2-node gate / PGND-return nets of each recognized half-bridge:
    ``[(net, ctrl_ref, ctrl_pad, fet_ref, fet_pad)]``.

    A gate/PGND net is a short (≤3-node) net carrying both the controller and one
    of the rail's FETs, excluding the switch (``sw_net``) and input (``in_net``)
    nets (those are multi-node power nodes, handled by the wide-net machinery).
    Deduped by net name, deterministic order."""
    nodes_by_net = {n.name: list(n.nodes) for n in circuit.nets}
    out, seen = [], set()
    for b in bridges:
        fets = {b.hs_fet, b.ls_fet}
        skip = {b.sw_net, b.in_net}
        for name, nodes in nodes_by_net.items():
            if name in skip or name in seen:
                continue
            refs = {r for r, _ in nodes}
            if b.ctrl_ref not in refs or not (refs & fets) or len(nodes) > 3:
                continue
            ctrl_pad = next(p for r, p in nodes if r == b.ctrl_ref)
            fr = next(r for r, _ in nodes if r in fets)
            fp = next(p for r, p in nodes if r == fr)
            out.append((name, b.ctrl_ref, str(ctrl_pad), fr, str(fp)))
            seen.add(name)
    return out


def generate_gate_escape_vias(
    circuit,
    pcb_path: "str | Path",
    *,
    bridges=None,
    cli=None,
    via_od_mm: float = 0.3,
    via_drill_mm: float = 0.15,
    wire_type: str = "fix",
) -> "list[FixedVia]":
    """Via-in-pad inner escape for every recognized half-bridge gate / PGND net.

    For each 2-node controller↔FET gate (DRVH/DRVL) or PGND-return net, drop a
    small via centred in BOTH terminal pads (sized to the fab floor so the annulus
    clears 0.5 mm-pitch QFN neighbours, like :func:`generate_via_in_pad_fanout`),
    so the autorouter can route the connection on a free inner/back layer instead
    of crossing the F.Cu companion ring the FET cluster sits beyond. See the module
    note above for why there is no stamped inner track (the all-layer switcher
    keep-out drops one).

    DRC-oracle filtered, refill-aware (:func:`_drc_filter_return_vias`): a terminal
    via whose annulus shorts a neighbour is dropped (the net then keeps the
    router's own connection — degrades, never regresses). **The 0.3 mm via size is
    load-bearing, not a default to shrink** — at 0.25 mm the filter KEEPS a marginal
    QFN-pin via that the router can only HALF-connect (a dangling F.Cu→B.Cu via that
    displaces neighbouring nets), regressing the board 13→14; at 0.3 mm that via is
    correctly filtered out and the kept set routes 13→11 (measured, full build→route).
    **Empty without ``cli``**
    (an unvetted via-in-pad on a fine-pitch pad would short) and empty when no
    discrete half-bridge is recognized (the integrated-converter / no-FET case ⇒
    the caller no-ops, every non-external-FET board byte-identical). Returns a
    :class:`FixedVia` list for :func:`...autorouter.fixed_wiring.stamp_fixed_wiring_file`
    — stamp BEFORE routing."""
    if cli is None:
        return []
    if bridges is None:
        from ..pcb import footprint_geom as _g
        from ..pcb.half_bridge import recognize_half_bridges
        ic_refs = {p.ref for p in circuit.parts
                   if len(_g.pad_world_positions(
                       p, at=(0.0, 0.0), rot_deg=p.rotation_deg)) >= 8}
        bridges = recognize_half_bridges(circuit.nets, ic_refs)
    if not bridges:
        return []
    pads = _parse_pads(sexpr.load(pcb_path))
    vias: list[FixedVia] = []
    for name, cr, cp, fr, fp in _half_bridge_gate_nets(circuit, bridges):
        for r, p in ((cr, cp), (fr, fp)):
            pad = pads.get((r, p))
            if pad is not None:
                vias.append(FixedVia(net=name, at_mm=pad.world_at,
                                     wire_type=wire_type))
    if not vias:
        return []
    return _drc_filter_return_vias(
        pcb_path, vias, cli, via_size_mm=via_od_mm, via_drill_mm=via_drill_mm)
