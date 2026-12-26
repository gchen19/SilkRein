"""SR-116: pour fragmentation and post-route stitching of floating local-power islands. Holds
``_point_in_poly`` — hot_loop.py defined it TWICE at top level, and the SR-1685 split kept both
here in their original order so the stitch callers stayed on the second, the one every caller
had always run (the first, with its inert ``+ 1e-12``, was rebound before anything could call
it). SR-1737 deleted the dead first one; the survivor is byte-for-byte the live definition.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.drc import stage_design_rules
from silkrein.route.autorouter.dsn_si import FixedVia, FixedWire

from .hot_loop_wide_vias import (
    _net_pad_positions,
)

# --- SR-116: post-route stitch of floating local-power F.Cu islands ------------
#
# After the post-route local power pours refill, a net's F.Cu copper can end up
# FRAGMENTED — the merged-bbox pour voids around the routed traces + foreign
# pads and splits into a main island (carrying the net's inner-plane stitch via)
# plus smaller islands that hold a pad but NO via. Each such floating pad-island
# is an unconnected zone<->zone pair (adp5052 SR-116: PVIN4 + SW1). Two shapes of
# fix, chosen by the DRC oracle: (a) a via inside the island ties it to the
# net's inner-layer copper (works when the net has an inner plane — SW1); (b) an
# F.Cu bridge wire from the stranded pad to a pad on another same-net island
# (when there is no inner plane to drop to — PVIN4's two adjacent islands). We
# only KEEP a stitch that the board's own DRC says reduces unconnected without
# adding a clearance — never a blind stamp.


def _net_filled_islands(board, net: str, layer: str = "F.Cu") -> "list[list]":
    """Every filled_polygon island (outline pt list) for ``net`` on ``layer``."""
    out: list[list] = []
    for zone in sexpr.find_all(board, "zone"):
        nn = sexpr.value_of(zone, "net_name")
        if nn is None:
            nn = sexpr.value_of(zone, "net")
        if str(nn) != net:
            continue
        for fp in zone:
            if sexpr.tag_of(fp) != "filled_polygon":
                continue
            if str(sexpr.value_of(fp, "layer")) != layer:
                continue
            pts = sexpr.first(fp, "pts")
            if pts is None:
                continue
            poly = [(float(xy[1]), float(xy[2])) for xy in pts[1:]
                    if sexpr.tag_of(xy) == "xy" and len(xy) >= 3]
            if poly:
                out.append(poly)
    return out


def pour_fragmentation(
    pcb_path: str | Path, nets: list[str], layer: str = "F.Cu",
) -> dict[str, int]:
    """Per-net filled-island count for the given pour ``nets`` — the phase-18
    fragmentation signal on its own channel (SR-612).

    ``local_power_pour_specs`` pours emit at ``island_removal_mode 0`` so orphan
    fill slivers (no pad/via/track) never ship, but a pour that genuinely can't
    form ONE connected island (PMID's corridor split) still fragments into
    kept, item-bearing islands. That state used to be readable only through
    ``unconnected_items`` — the same number the routing work uses as its
    residual metric. This reads it directly from the refilled board instead:
    ``{net: island_count}`` for every net that has ≥1 filled island on
    ``layer``; ``island_count > 1`` = fragmented. Call AFTER ``refill_zones``
    (an unfilled zone has no ``filled_polygon`` and reports nothing)."""
    board = sexpr.load(Path(pcb_path))
    out: dict[str, int] = {}
    for net in nets:
        n = len(_net_filled_islands(board, net, layer))
        if n:
            out[net] = n
    return out


def _net_via_positions(board, net: str) -> "list[tuple[float, float]]":
    """World ``(x, y)`` of every via on ``net``. Via net refs come in TWO
    forms — name (``(net "GND")``, our stamped copper) and id (``(net 4)``,
    SES-imported router copper; pcbnew canonicalises) — so the id is resolved
    from the board's net table too (SR-549: an island whose only tie-down is a
    router-added via was read as via-less and re-stitched)."""
    ids = {net}
    for n in sexpr.find_all(board, "net"):
        if len(n) == 3 and isinstance(n[1], (int, float)) and str(n[2]) == net:
            ids.add(str(int(n[1])))
    out: list[tuple] = []
    for via in sexpr.find_all(board, "via"):
        if str(sexpr.value_of(via, "net")) not in ids:
            continue
        at = sexpr.first(via, "at")
        if at is not None and len(at) >= 3:
            out.append((float(at[1]), float(at[2])))
    return out


def _poly_interior_point(poly) -> tuple[float, float]:
    """A point inside ``poly`` — the vertex centroid when it lands inside (the
    convex/typical case), else the first centroid↔vertex midpoint that does (a
    concave island). Falls back to the first vertex rather than raising."""
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    if _point_in_poly((cx, cy), poly):
        return (round(cx, 3), round(cy, 3))
    for (vx, vy) in poly:
        mid = (round((cx + vx) / 2, 3), round((cy + vy) / 2, 3))
        if _point_in_poly(mid, poly):
            return mid
    return poly[0]


def _measure_stitch(pcb_path, cli) -> "tuple[float, float, set]":
    """One refill+DRC → ``(unconnected_items, error_count, zone_nets)``.

    ``zone_nets`` = nets in a ``Zone[X] <-> Zone[X]`` unconnected pair — the only
    nets a floating-island stitch can help. Returning all three from a single
    DRC pass lets the stitcher refresh its work-list for free after each accept.

    SR-549: the error count covers EVERY error-severity violation, not just
    ``clearance`` — the clearance-only count was short-blind, and the accept
    gate happily kept a bridge wire that crossed and SHORTED foreign nets
    (measured on the asset-tag board: an accepted GND bridge added 3
    ``shorting_items`` + 2 ``tracks_crossing`` while "lowering" the count).

    A board DRC gave no report for measures infinitely bad, with no net to help: a
    candidate is then never accepted, and a baseline has nothing to do."""
    import math
    import re

    from silkrein.core.run_report import read_report
    try:
        cli.refill_zones(pcb_path, rules_from=pcb_path)
    except Exception:
        pass
    rep = read_report(cli.drc(pcb_path, schematic_parity=False, rules_from=pcb_path))
    if rep is None:
        return math.inf, math.inf, set()
    ui = rep.get("unconnected_items", []) or []
    u = len(ui)
    c = sum(1 for v in rep.get("violations", []) if v.get("severity") == "error")
    znets: set = set()
    for v in ui:
        descs = [it.get("description", "") for it in v.get("items", [])]
        if descs and all(d.lstrip().startswith("Zone [") for d in descs):
            for d in descs:
                m = re.search(r"Zone \[([^\]]+)\]", d)
                if m:
                    znets.add(m.group(1))
    return u, c, znets


def _stitch_candidates(poly, pad, others, net, *, layer, bridge_width_mm,
                       bridges=True):
    """Ordered (wires, vias) candidates to reconnect a floating island.

    Vias first (offset around the stranded ``pad``/anchor, kept inside ``poly``
    — these tie down to the net's plane on another layer if it has one), then
    island-INTERIOR vias (SR-549: the anchor can sit in congested copper while
    the island's middle is open — and a padless island's anchor IS its
    interior), then F.Cu bridge wires to the nearest pad on another same-net
    island (``others`` = [(poly, pads)]). ``bridges=False`` (padless islands)
    keeps it via-only — a bridge leg must terminate at a pad (the fixed-copper
    rule), which a padless island cannot offer."""
    cands: list[tuple] = []
    px, py = pad
    # via offsets: small first (the island can be tiny), 4 cardinal + 4 diagonal
    for r in (0.13, 0.22):
        for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0),
                       (-0.7, -0.7), (0.7, -0.7), (-0.7, 0.7), (0.7, 0.7)):
            vp = (round(px + dx * r, 3), round(py + dy * r, 3))
            if _point_in_poly(vp, poly):
                cands.append(([], [(net, vp)]))
    # island-interior vias (SR-549)
    ip = _poly_interior_point(poly)
    for vp in [ip] + [(round(ip[0] + dx * r, 3), round(ip[1] + dy * r, 3))
                      for r in (0.6, 1.2)
                      for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0))]:
        if _point_in_poly(vp, poly) and ([], [(net, vp)]) not in cands:
            cands.append(([], [(net, vp)]))
    if not bridges:
        return cands
    # bridge wires: to the nearest pad on another same-net island
    targets = []
    for (opoly, opads) in others:
        for op in opads:
            targets.append((math.dist(pad, op), op))
    targets.sort(key=lambda t: t[0])
    for _d, tgt in targets[:2]:
        # full pad-to-pad, then a slightly inset variant (clears the congested mid)
        cands.append(([(net, layer, bridge_width_mm, [pad, tgt])], []))
        midx, midy = (px + tgt[0]) / 2, (py + tgt[1]) / 2
        p1 = (round(px + (midx - px) * 0.25, 3), round(py + (midy - py) * 0.25, 3))
        p2 = (round(tgt[0] + (midx - tgt[0]) * 0.25, 3),
              round(tgt[1] + (midy - tgt[1]) * 0.25, 3))
        cands.append(([(net, layer, bridge_width_mm, [p1, p2])], []))
    return cands


def _floating_islands(board, pads, circuit, net: str, layer: str) -> list:
    """Islands needing a stitch: ``(poly, anchor, others, padless)`` for every
    filled island of ``net`` on ``layer`` with no same-net via — pad-bearing
    ones anchored at the stranded pad (SR-116, bridge-capable), padless ones
    anchored at an interior point (SR-549, via-only)."""
    islands = _net_filled_islands(board, net, layer)
    if len(islands) < 2:
        return []
    pad_pts = _net_pad_positions(circuit, pads, net)
    via_pts = _net_via_positions(board, net)
    classed = [(poly,
                [pp for pp in pad_pts if _point_in_poly(pp, poly)],
                any(_point_in_poly(v, poly) for v in via_pts))
               for poly in islands]
    out = []
    for (poly, pin, hv) in classed:
        if hv:
            continue
        others = [(p, pp) for (p, pp, _h) in classed if p is not poly and pp]
        if pin:
            out.append((poly, pin[0], others, False))
        else:
            out.append((poly, _poly_interior_point(poly), others, True))
    return out


def stitch_floating_power_islands(
    pcb_path: "str | Path", circuit, cli, nets: "list[str] | None" = None, *,
    via_size_mm: float = 0.6, via_drill_mm: float = 0.3,
    bridge_width_mm: float = 0.2, layer: str = "F.Cu",
) -> "list[dict]":
    """SR-116 — reconnect floating local-power F.Cu islands, DRC-gated (in place).

    For each net in ``nets`` with a fragmented F.Cu pour, find islands with no
    same-net via and try to reconnect each: a via to the net's plane on
    another layer, else an F.Cu bridge to another same-net island. Every
    candidate is stamped on a throwaway copy and refilled — a stitch is KEPT
    only if the board's DRC says it lowered ``unconnected_items`` without
    raising the **error** count (SR-549: ALL error severities, not just
    clearance — the old gate was short-blind and accepted a bridge that
    crossed foreign tracks). SR-549 also widens the candidate set: PADLESS
    islands (a routed-GND fill pocket holding only tracks — the asset-tag
    ``generate_stitching`` residue) are stitched with island-interior vias
    (via-only; a bridge needs a pad terminus). No-op (byte-identical) when no
    net fragments or no clean stitch exists. Returns one dict per accepted
    stitch."""
    import shutil
    import tempfile

    from silkrein.analysis.analysis.pdn import _parse_pads
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file

    pcb_path = Path(pcb_path)
    cur_u, cur_c, znets = _measure_stitch(pcb_path, cli)
    # Only nets KiCad reports as a floating zone<->zone pair can be helped;
    # nets=None means "every such net" (the caller need not know which fragmented).
    todo = list(znets) if nets is None else [n for n in nets if n in znets]
    if not todo:
        return []
    accepted: list[dict] = []

    def _stamp(dst, wires_t, vias_t):
        wires = [FixedWire(net=n, layer=ly, width_mm=w, points=pts, wire_type="fix")
                 for (n, ly, w, pts) in wires_t]
        vias = [FixedVia(net=n, at_mm=at, wire_type="fix") for (n, at) in vias_t]
        stamp_fixed_wiring_file(dst, wires, vias,
                                via_size_mm=via_size_mm, via_drill_mm=via_drill_mm)

    def _floating(board, pads, net):
        return _floating_islands(board, pads, circuit, net, layer)

    # Work-loop: re-derive state after every accept so a bridge that reconnects
    # two islands (PVIN4) retires the net instead of being re-attempted.
    guard = 0
    while todo and guard < 12:
        guard += 1
        board = sexpr.load(pcb_path)
        pads = _parse_pads(board)
        net = todo[0]
        made = False
        for (poly, anchor, others, padless) in _floating(board, pads, net):
            cands = _stitch_candidates(poly, anchor, others, net,
                                       layer=layer, bridge_width_mm=bridge_width_mm,
                                       bridges=not padless)
            for (wires_t, vias_t) in cands:
                with tempfile.TemporaryDirectory(prefix="kicad_mcp_stitch_") as td:
                    probe = Path(td) / "probe.kicad_pcb"
                    shutil.copy(pcb_path, probe)
                    # SR-1202: the rules travel with the probe.
                    stage_design_rules(probe, rules_from=pcb_path)
                    _stamp(probe, wires_t, vias_t)
                    u, c, zn = _measure_stitch(probe, cli)
                if u < cur_u and c <= cur_c:
                    _stamp(pcb_path, wires_t, vias_t)
                    cur_u, cur_c, znets = _measure_stitch(pcb_path, cli)
                    accepted.append({"net": net, "kind": "via" if vias_t else "bridge",
                                     "at": (vias_t or wires_t)[0][-1]})
                    made = True
                    break
            if made:
                break
        if not made or net not in znets:
            todo = [n for n in todo if n != net and n in znets]
    return accepted


def _point_in_poly(pt, poly):
    x, y = pt
    c = False
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c
