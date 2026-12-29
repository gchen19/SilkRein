"""Phase 17 T2: wide-net inner-layer via arrays.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.analysis.analysis.pdn import _parse_pads
from silkrein.core import sexpr
from silkrein.route.autorouter.dsn_si import FixedVia

from .hot_loop_drc import (
    _drc_filter_return_vias,
    _guard_candidate_vias,
)

# --- Phase 17 T2: wide-net inner-layer via array ---------------------------


def _net_pad_positions(
    circuit, pads, net: str, exclude_ref_prefixes: "tuple" = (),
) -> "list[tuple[float, float]]":
    """World ``(x, y)`` of every placed pad on ``net`` (IC pin + companions).

    ``exclude_ref_prefixes`` drops pads whose ref starts with any of the given
    prefixes — e.g. ``("R",)`` to exclude high-impedance resistor taps (feedback
    dividers, enable pull-ups) from a *power* island hull, so the island stays
    on the power cluster (IC pin + caps + inductor) instead of stretching across
    the IC to a divider tap. Default ``()`` = every pad (unchanged)."""
    out: list[tuple[float, float]] = []
    for n in circuit.nets:
        if n.name != net:
            continue
        for (ref, pad) in n.nodes:
            if exclude_ref_prefixes and ref[:1] in exclude_ref_prefixes:
                continue
            p = pads.get((ref, str(pad)))
            if p is not None:
                out.append(p.world_at)
    return out


def _via_array_positions(pts, n: int) -> "list[tuple[float, float]]":
    """``n`` via positions stitching a net's F.Cu↔inner islands.

    One via lands **on each net pad** first — the SMD pad is on the net, so the
    via is same-net (no clearance violation against its own pad) and ties that
    pad's F.Cu island fragment straight down to the inner island, so every pad of
    the net reaches the inner copper (foreign pads can pinch the F.Cu fill into
    per-pad fragments — a midpoint via would strand the others). If ``n`` exceeds
    the pad count, extra vias are spaced along the longest pad-to-pad span."""
    if not pts or n <= 0:
        return []
    out = list(pts[:n])
    if len(out) < n and len(pts) >= 2:
        a, b = max(((p, q) for i, p in enumerate(pts) for q in pts[i + 1:]),
                   key=lambda pq: math.dist(*pq))
        k = n - len(out)
        out += [(a[0] + (b[0] - a[0]) * (i + 1) / (k + 1),
                 a[1] + (b[1] - a[1]) * (i + 1) / (k + 1)) for i in range(k)]
    return out[:n]


def generate_wide_net_vias(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    cli=None,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    wire_type: str = "fix",
    declined: list | None = None,
) -> "list[FixedVia]":
    """Phase 17 T2 — a via array stitching each ``inner_layer`` wide-net's F.Cu
    island to its inner-layer island (the datasheet's "wide trace + multiple vias
    to a second inner layer").

    For each ``bound.wide_nets`` entry with ``inner_layer`` set, drops ``min_vias``
    through vias spaced along the net's pad span — *inside* the poured island (not
    on a fine-pitch SMD pad, which would be via-in-pad), so each via ties the F.Cu
    and inner copper together and gives the net a parallel low-resistance path.
    Returns a :class:`FixedVia` list for ``stamp_fixed_wiring`` /
    ``autoroute(fixed_vias=…, stamp_fixed=True)``.

    **WQFN-HR robustness (2026-06-17, the R3 SW-stamping gap).** With ``cli`` the
    candidate pool is **every** net pad (not just the first ``min_vias``), then
    DRC-filtered, keeping all survivors. The earlier ``_via_array_positions(.., n)``
    capped the pool at the first ``n`` net pads — so when the net's IC pad is the
    one a via can't sit beside (the bq25622 WQFN-HR SW pad 16: a 0.4 mm-pitch
    inner-row pad whose every via candidate shorts the neighbouring GND copper),
    that blocked pad consumed a ``min_vias`` slot and the array degraded to a
    single via even though OTHER same-net pads (the inductor L1.1 + boot cap C8.1)
    take a via cleanly. Offering every pad lets the filter route around the dead IC
    pad and still land ``>= min_vias`` clean barrels — exactly the datasheet move
    (via the SW node down AT the inductor/boot pads, wide trace back to the SW pin).
    Without ``cli`` the array stays ``min_vias``-capped, and where every via
    fits it is byte-identical to the unguarded result.

    **No oracle is not no guard (SR-3419).** A via on its OWN net's pad is not
    clean by construction: the 0.6 mm ring on that 0.2 mm-wide SW pad reaches
    both neighbours (PMID and GND) at exactly 0 mm, and the unfiltered no-``cli``
    path emitted it. The geometric pad guard needs only the board file, so it now
    runs either way: without ``cli`` the first ``min_vias`` candidates that clear
    every other net's pad by the board clearance are kept, in pad order. The via
    is never shrunk to fit. ``declined`` receives one record per via refused
    (net, position, reason, and the pads it would have touched or crowded)."""
    from ..pcb.board_net_names import followed_names
    pads = _parse_pads(sexpr.load(pcb_path))
    on_board = followed_names(circuit, pcb_path)     # #366: the board may call the net otherwise
    vias: list[FixedVia] = []
    for w, net in bound.wide_nets:
        if not w.inner_layer:
            continue
        pts = _net_pad_positions(circuit, pads, net)
        want = w.min_vias or 2
        # Over-generate from ALL net pads so a blocked IC pad doesn't starve the
        # array (see the WQFN-HR note); the guard keeps the clean survivors.
        pool = [FixedVia(net=on_board.get(net, net), at_mm=at, wire_type=wire_type)
                for at in _via_array_positions(pts, max(want, len(pts)))]
        if cli:
            vias += pool
        else:
            vias += _first_clear(pool, want, pcb_path, via_size_mm=via_size_mm,
                                 via_drill_mm=via_drill_mm, declined=declined)
    if cli and vias:
        vias = _drc_filter_return_vias(
            pcb_path, vias, cli, via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
            declined=declined)
    return vias


def _first_clear(pool, want: int, pcb_path, *, via_size_mm, via_drill_mm,
                 declined=None) -> list[FixedVia]:
    """The first ``want`` of ``pool`` that pass the geometric pad guard, in order.

    Only a candidate refused BEFORE the array filled is reported as declined: one
    past the cap was never going to be placed, so it was not turned down."""
    refused: list[dict] = []
    clear = {id(v) for v in _guard_candidate_vias(
        pcb_path, pool, None, via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
        declined=refused)}
    records = iter(refused)           # one per refused via, in pool order
    out: list[FixedVia] = []
    for v in pool:
        if len(out) >= want:
            break
        if id(v) in clear:
            out.append(v)
        elif declined is not None:
            declined.append(next(records))
    return out
