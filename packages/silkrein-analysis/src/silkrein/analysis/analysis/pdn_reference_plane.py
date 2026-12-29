"""Reference-plane checks: stale fills, return-path continuity, SR-516 slot crossings.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

import math
from itertools import pairwise
from pathlib import Path

import numpy as np
from silkrein.core.analysis.net_lookup import net_not_found, resolve_net, roll_up
from silkrein.core.analysis.parsed_copper import (
    pad_copper,
    track_copper,
    via_copper,
    via_span,
)
from silkrein.core.analysis.pdn_parse import (
    _parse_pcb,
    copper_layers_on,
)
from silkrein.core.copper_overlap import Blob, lies_in_fill, outside_outline, to_segments

from .pdn_graph import (
    _point_in_poly,
)
from .pdn_inputs import check_sample_step
from .plane_cover import GAP_FLOOR_MM, PourCopper, layers_beside
from .plane_splits import split_crossings


def detect_stale_fills(pcb: dict, *, max_report: int = 8) -> list[dict]:
    """Fills that disagree with the board's own copper — i.e. a stale fill.

    A ``filled_polygon`` is only as good as the last refill, and the format
    carries no dirty marker (issue SR-712). Trusting a stale fill would be a new
    instance of the SR-651 / SR-662 / SR-664 failure class: clean, plausible output
    about geometry that is not the board.

    The check is what the filler guarantees and an edit breaks, by the rule
    :mod:`silkrein.core.copper_overlap` has for it (#1049): **a fill holds no copper of
    another net**, whether a pad, a via or any part of a track, and **it stays inside its
    zone's outline**. Same-net copper is exempt: thermal-relief spokes legitimately sit
    inside the fill. A pour or a drawing in the fill is not looked for, and an edit that
    leaves neither sign (a track taken away, a wider clearance) cannot be seen.

    Calibration (2026-12-29, KiCad 10.0.9): of the 200 boards in-tree one has hits
    (``via_transition``, whose fill no filler made), and a refill changes it.

    Returns a list of ``{kind, net_id, zone_net_id, layer, at}`` rows, capped
    at ``max_report`` (this is a warning surface, not a census). ``kind`` is ``track``,
    ``pad`` or ``via``, or ``outline`` for a fill that leaves its outline, whose two net
    ids are both the zone's. :func:`stale_fill_text` puts a row in words.
    """
    zones = pcb.get("zones", [])
    fills = [(z, layer, Blob(poly, solid=True))
             for z in zones for layer, polys in z.fills.items() for poly in polys if poly]
    rows: list[dict] = []
    if not fills:
        return rows
    for kind, item, copper in _copper_items(pcb, sorted({ly for _z, ly, _f in fills})):
        if len(rows) >= max_report:
            return rows
        found = next(((z, layer, fill) for z, layer, fill in fills
                      if item.net_id not in (None, z.net_id)
                      and any(lies_in_fill(fill, b) for b in copper.get(layer, ()))), None)
        if found is not None:
            zone, layer, fill = found
            at = _point_in_fill(item, fill) if kind == "track" else (
                item.world_at if kind == "pad" else item.at)
            rows.append(_stale_row(kind, item.net_id, zone, layer, at))
    outlines = {id(z): Blob(z.outline, solid=True) for z in zones if len(z.outline) >= 3}
    for zone, layer, fill in fills:
        if len(rows) >= max_report:
            break
        if id(zone) in outlines and (at := outside_outline(
                outlines[id(zone)], fill, zone.smoothing_mm)) is not None:
            rows.append(_stale_row("outline", zone.net_id, zone, layer, at))
    return rows


def _stale_row(kind: str, net_id: int, zone, layer: str, at) -> dict:
    return {"kind": kind, "net_id": net_id, "zone_net_id": zone.net_id, "layer": layer,
            "at": (round(float(at[0]), 3), round(float(at[1]), 3))}


def stale_fill_text(row: dict) -> str:
    """One row of :func:`detect_stale_fills` in words."""
    pour = f"the net-{row['zone_net_id']} pour on {row['layer']}"
    if row["kind"] == "outline":
        return f"{pour} reaches out of its zone's outline at {row['at']}"
    return f"{row['kind']} of net {row['net_id']} at {row['at']} inside {pour}"


def _copper_items(pcb: dict, filled: list[str]):
    """``(kind, item, {layer: its copper there})`` of every track, pad and via."""
    order = pcb.get("copper_layers") or filled
    for t in pcb.get("tracks", []):
        yield "track", t, {t.layer: track_copper(t)}
    # A through-hole pad names ``*.Cu``, and a repeated number is a pad each time (#659):
    # read as they stand, a pin through a fill with no hole for it went unseen.
    for p in pcb.get("all_pads") or pcb.get("pads", {}).values():
        yield "pad", p, {ly: pad_copper(p, ly, order) for ly in copper_layers_on(p.layers, filled)}
    # Vias too (SR-712 exporter half). A foreign-net via through a plane sits
    # in an anti-pad hole in any REAL fill; a fill that contains the via has no
    # hole there and would short the via to the plane in any model that trusts
    # it. MEASURED: every ``examples/phase_7c_openems`` board carries a
    # synthetic ``filled_polygon`` equal to its outline (the authoring emitters
    # write one), so ``via_transition``'s signal via is "inside" the In1/In2
    # fills — tracks and pads alone never saw it.
    for v in pcb.get("vias", []):
        yield "via", v, {ly: via_copper(v, ly, order) for ly in via_span(v, order) or v.layers}


def _point_in_fill(track, fill: Blob) -> tuple[float, float]:
    """Where to look for the track in the fill: an end of it, else the middle of what is
    inside, else (only its edge is) the point of its centreline nearest to the fill."""
    ends = np.array([track.start, track.end])
    if (held := fill.holds(ends)).any():
        return tuple(ends[held][0])
    path = np.array(track.path())
    steps = max(2, min(2000, int(np.hypot(*np.diff(path, axis=0).T).sum() / 0.02)))
    where = np.linspace(0, len(path) - 1, steps)
    pts = np.stack([np.interp(where, range(len(path)), path[:, k]) for k in (0, 1)], axis=1)
    if (held := fill.holds(pts)).any():
        inside = pts[held]
        return tuple(inside[len(inside) // 2])
    off = [to_segments(p[None], fill.p, fill.q).min() for p in pts]
    return tuple(pts[int(np.argmin(off))])


def _reference_ids(reference_nets, name_to_id: dict[str, int]
                   ) -> tuple[set[int], list[dict]]:
    """``(ids, not_checked rows)`` of the reference nets. Callers warn about a
    name that is not on the board (#636): with it dropped in silence, continuity
    reports breaks and crossings reports none, both without a cause."""
    found = {name: resolve_net(name, name_to_id) for name in reference_nets}
    missing = [{"net": name, "why": net_not_found(name, name_to_id, "reference net")}
               for name, net in found.items() if net is None]
    return {name_to_id[net] for net in found.values() if net is not None}, missing


def _named_signals(signal_nets, name_to_id: dict[str, int]
                   ) -> tuple[list[tuple[str, int]], list[dict]]:
    """``([(name as asked, net id)], not_checked rows)`` of the signal nets."""
    asked = [(sig, resolve_net(sig, name_to_id)) for sig in signal_nets]
    unknown = [{"net": sig, "why": net_not_found(sig, name_to_id)}
               for sig, net in asked if net is None]
    if not asked:
        unknown = [{"net": None, "why": "no signal net requested"}]
    return [(sig, name_to_id[net]) for sig, net in asked if net is not None], unknown


def analyze_reference_plane_continuity(
    pcb_path: Path | str,
    signal_nets,
    *,
    reference_nets=("GND",),
    sample_step_mm: float = 0.5,
) -> dict:
    """Reference-plane continuity for high-speed signal traces (Phase 16 C).

    A high-speed trace needs a continuous return directly under it — a
    ``reference_nets`` (default GND) copper pour on a *physically adjacent* layer.
    Where the plane is absent (off the pour edge, across a split/slot, or routed
    on a layer with no adjacent reference) the return current has to detour: an
    impedance discontinuity + an EMI antenna. For each net in ``signal_nets`` this
    walks its routed centre line, arcs as arcs, and cuts it exactly at every edge
    of the adjacent-layer reference pours (:mod:`.plane_cover`, #862): ``coverage``
    is the share of the LENGTH over one, and a gap is found whatever its width
    down to ``gap_floor_mm``. A rule area that bars copper there is no plane (issue
    SR-664: a pour's outline is not its copper).

    ``sample_step_mm`` decides nothing since #862. It is the spacing of the points
    ``sampled`` / ``referenced`` count, and must be a finite length above 0.

    Coverage is measured on the **filled** polygons when the board carries them
    (issue SR-712) — thermal reliefs, clearance carve-outs and unfilled islands
    are then real holes in the answer, not invisible ones. ``geometry_source``
    reports which it was: ``"fill"`` (exact), ``"outline"`` (the board was never
    filled — an upper bound, the pre-SR-712 behaviour), or ``"mixed"``. On
    solar_charger the planes fill to 63-76 % of their outline area, so this is
    not a rounding-order correction.

    A stale fill is the one way this can be confidently wrong, so it is checked
    (:func:`detect_stale_fills`) and warned about, never silently trusted.

    Layer adjacency is the previous/next copper layer in the board's physical
    stack (the layer-table order). Returns ``{ok, reference_nets, nets:[{net,
    segments, sampled, referenced, coverage, gap_runs, continuous}], worst,
    all_continuous, not_checked, geometry_source, gap_floor_mm, stale_fill,
    warnings}`` — a post-route *grader* (no field solve; pair it with the routed
    board, like ``analyze_length_match``). A ``gap_runs`` row is ``{layer, start,
    end, length_mm, points}``: the gap's two ends, on the track. KiCad has no native
    plane-continuity DRC, so this is the realization for that SI rule; the
    routing fix is to keep the trace over the pour (+ a return-path stitch via at
    layer changes — the B′.3 flavour). Unrouted nets report ``coverage=None``.

    ``all_continuous`` is ``None`` when no sampled net has a gap but a requested
    one was not sampled (not on the board, or unrouted), or none was requested;
    ``not_checked`` lists each as ``{net, why}`` (#636)."""
    check_sample_step(sample_step_mm)
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    name_to_id = {name: nid for nid, name in net_names.items()}
    signals, not_checked = _named_signals(signal_nets, name_to_id)
    # A missing reference name can only lower the coverage, never raise it.
    ref_ids, no_ref = _reference_ids(reference_nets, name_to_id)
    pours = PourCopper(pcb, lambda z: z.net_id in ref_ids)
    beside = layers_beside(pcb["copper_layers"])

    results: list[dict] = []
    for sig, sid in signals:
        segs = [t for t in pcb["tracks"] if t.net_id == sid]
        cov = pours.cover(segs, beside, step_mm=sample_step_mm)
        if cov.fraction is None:                 # no track, or none with a length
            results.append({"net": sig, "segments": 0, "sampled": 0,
                            "referenced": 0, "coverage": None, "gap_runs": [],
                            "continuous": None, "note": "unrouted"})
            not_checked.append({"net": sig, "why": f"net {sig!r} is unrouted"})
            continue
        results.append({
            "net": sig, "segments": len(segs), "sampled": cov.sampled,
            "referenced": cov.referenced,
            "coverage": _coverage(cov),
            "gap_runs": [_gap_run(g, sample_step_mm) for g in cov.gaps],
            "continuous": not cov.gaps})

    warnings = [n["why"] for n in (*no_ref, *not_checked)]
    warnings += _fill_warnings(pcb, pours.source)
    routed = [r for r in results if r["coverage"] is not None]
    worst = min(routed, key=lambda r: r["coverage"], default=None)
    return {
        "ok": True, "reference_nets": list(reference_nets), "nets": results,
        "worst": worst,
        "geometry_source": pours.source,
        "gap_floor_mm": GAP_FLOOR_MM,
        "stale_fill": any(w.startswith("STALE FILL") for w in warnings),
        "all_continuous": roll_up((r["continuous"] for r in routed),
                                  complete=not not_checked),
        "not_checked": not_checked,
        "warnings": warnings}


def _coverage(cov) -> float:
    """The covered share, rounded; never up to 1.0 over a gap."""
    return min(round(cov.fraction, 4), 0.9999) if cov.gaps else 1.0


def _gap_run(gap, step_mm: float) -> dict:
    ends = [[round(v, 3) for v in p] for p, _key in gap.ends]
    return {"layer": gap.layer, "start": ends[0], "end": ends[-1],
            "length_mm": round(gap.length_mm, 3),
            "points": int(gap.length_mm / step_mm) + 1}


def _fill_warnings(pcb: dict, source: str) -> list[str]:
    """What a reader must know about the pour geometry an answer was read from."""
    out = []
    if source == "outline":
        out.append(
            "reference pours have no filled_polygon geometry — coverage is "
            "computed from the zone OUTLINE and is an UPPER BOUND: thermal "
            "reliefs, clearance carve-outs and unfilled islands are invisible. "
            "Re-fill the board (Edit > Fill All Zones) for an exact answer")
    stale = detect_stale_fills(pcb)
    if stale:
        where = "; ".join(map(stale_fill_text, stale[:3]))
        out.append(
            f"STALE FILL: {len(stale)}+ place(s) where a stored fill "
            f"(filled_polygon) is not this board's ({where}) — the fill "
            f"predates the layout, so this coverage describes a board that "
            f"no longer exists. Re-fill before trusting it")
    return out


# --- SR-516: reference-plane slot-crossing detector ---------------------------
#
# The missing middle between the SR-91 field oracle (openems/return_path.py) and
# the shipped fixer (authoring/return_path.py::add_return_path_vias): nothing
# scanned a board and said "net X crosses a slot in its reference plane at
# (x, y)". The defect class is foreign copper ROUTED ON the reference layer:
# KiCad's filler voids the reference pour around it with clearance, so a
# signal trace crossing over that copper has a slot across its return path —
# frequency-growing insertion loss (measured 0.0 dB @1 GHz → 14.5 dB @10 GHz
# on the SR-91 coupon; the 24 dB this used to cite was a divergent solve, see
# SR-727). Found the hard way in SR-477: solar_charger MCU_LPUART_TX's
# +14 % τ excess was +5V routed on the In2.Cu reference directly under it —
# invisible to every shipped check (the continuity grader samples the pour
# OUTLINE, which contains the void).
#
# Severity model (measured, SR-477 phase H slot-coupon ladder): slot delay
# scales ~w^0.61 in slot WIDTH but ~linearly in DETOUR (crossing → nearest
# slot end), so findings are ranked by detour length; a hairline slot is
# nearly as damaging as a wide one, so every crossing is flagged.

_SLOT_DELAY_COEFF_PS = 12.8      # measured @ 0.5 mm slot / 0.5 mm detour
_SLOT_DELAY_WIDTH_EXP = 0.61     # w-scaling exponent (fits 3 pts to 1.5 %)
_SLOT_DELAY_DETOUR_REF_MM = 0.5  # detour reference length (linear axis)


def _seg_crossing(
    a0: tuple[float, float], a1: tuple[float, float],
    b0: tuple[float, float], b1: tuple[float, float],
) -> tuple[float, float] | None:
    """XY intersection point of segments ``a`` and ``b``, or ``None``.

    Transversal crossings only — parallel/collinear overlap returns ``None``
    (an offender running *along* under the trace is a different, worse defect
    the width-based severity model doesn't cover; see the caller docstring)."""
    ax, ay = a1[0] - a0[0], a1[1] - a0[1]
    bx, by = b1[0] - b0[0], b1[1] - b0[1]
    den = ax * by - ay * bx
    if abs(den) < 1e-12:
        return None
    s = ((b0[0] - a0[0]) * by - (b0[1] - a0[1]) * bx) / den
    t = ((b0[0] - a0[0]) * ay - (b0[1] - a0[1]) * ax) / den
    if -1e-9 <= s <= 1 + 1e-9 and -1e-9 <= t <= 1 + 1e-9:
        return (a0[0] + s * ax, a0[1] + s * ay)
    return None


def _track_crossing(s, f) -> tuple[float, float] | None:
    """Where track ``s`` crosses track ``f``, arcs flattened (#862)."""
    sig, off = s.path(), f.path()
    return next((at for a, b in pairwise(sig)
                 for p, q in pairwise(off)
                 if (at := _seg_crossing(a, b, p, q)) is not None), None)


def _slot_estimate(slot_mm: float, detour_mm: float | None) -> tuple[float | None, str]:
    """``(est_delay_ps, severity)`` of a slot; no way round it is the worst case."""
    if detour_mm is None:
        return None, "high"
    est = round(_SLOT_DELAY_COEFF_PS * slot_mm ** _SLOT_DELAY_WIDTH_EXP
                * (detour_mm / _SLOT_DELAY_DETOUR_REF_MM), 2)
    return est, "high" if est >= 10.0 else "medium" if est >= 3.0 else "low"


def _chain_detour_mm(tracks: list, f, at: tuple[float, float]) -> float | None:
    """Distance from ``at`` (a point on track ``f``) along ``f``'s connected
    same-net same-layer run to the NEAREST chain end — the shortest way the
    return current can get around the slot the run carves. ``None`` when the
    run has no free end (a loop / ring: the worst case — no short way around)."""
    import heapq

    def _q(p):
        return (round(p[0], 3), round(p[1], 3))

    adj: dict[tuple, list] = {}
    for t in tracks:
        a, b = _q(t.start), _q(t.end)
        w = math.dist(t.start, t.end)
        adj.setdefault(a, []).append((b, w))
        adj.setdefault(b, []).append((a, w))
    # Dijkstra seeded with the partial distances from ``at`` to f's endpoints.
    dist: dict[tuple, float] = {}
    heap = [(math.dist(at, f.start), _q(f.start)),
            (math.dist(at, f.end), _q(f.end))]
    best = None
    while heap:
        d, node = heapq.heappop(heap)
        if node in dist and dist[node] <= d:
            continue
        dist[node] = d
        if len(adj.get(node, ())) <= 1:              # a free end of the run
            best = d if best is None else min(best, d)
            continue                                 # ends terminate the walk
        for (nxt, w) in adj[node]:
            nd = d + w
            if nxt not in dist or nd < dist[nxt]:
                heapq.heappush(heap, (nd, nxt))
    return round(best, 3) if best is not None else None


def _resolve_signal_ids(pcb, net_names, signal_nets, ref_ids,
                        not_checked: list[dict]) -> set:
    """Signal net ids to scan: every routed non-reference net when
    ``signal_nets`` is ``None``, else the named nets (bare names match
    hierarchical ``/sheet/NAME`` suffixes). A name with no net, of a reference
    net or with no routed track goes into ``not_checked``, and so does having
    none to scan."""
    routed = {t.net_id for t in pcb["tracks"]}
    by_name = {nm: nid for nid, nm in net_names.items()}
    sig_ids: set = set(routed) if signal_nets is None else set()
    for want in signal_nets or ():
        hits = {nid for nid, nm in net_names.items()
                if nm == want or nm.rsplit("/", 1)[-1] == want}
        if not hits and (board_net := resolve_net(want, by_name)) is not None:
            hits = {by_name[board_net]}
        if not hits:
            not_checked.append({"net": want, "why": net_not_found(want, by_name)})
        elif hits <= ref_ids:
            not_checked.append({"net": want, "why": f"net {want!r} is a reference "
                                "net, which is not scanned against itself"})
        elif not hits & routed:
            not_checked.append({"net": want, "why": f"net {want!r} is unrouted"})
        sig_ids |= hits
    sig_ids -= ref_ids
    if not sig_ids and not not_checked:
        not_checked.append({"net": None, "why": "no routed signal net to scan"})
    return sig_ids


def _scan_scope(pcb, sig_ids: set, ref_pours: dict[str, list],
                not_checked: list[dict]) -> tuple[set, list[str]]:
    """``(net ids the scan can compare with a plane, warnings)``. Tracks on a
    layer with no reference pour next to it are compared with nothing, so their
    net goes into ``not_checked``, also when its other tracks are scanned (#636)."""
    warnings = [n["why"] for n in not_checked]
    if not ref_pours:
        return set(), warnings
    copper = pcb["copper_layers"]
    beside = {ly for i, ly in enumerate(copper)
              if ref_pours.keys() & {*copper[max(i - 1, 0):i], *copper[i + 1:i + 2]}}
    used = {(t.net_id, t.layer) for t in pcb["tracks"] if t.net_id in sig_ids}
    bare: dict[str, list[str]] = {}
    for nid, ly in sorted(used):
        if ly not in beside:
            bare.setdefault(pcb["net_names"].get(nid, str(nid)), []).append(ly)
    if bare:
        why = "not scanned: no reference pour on a layer next to them"
        not_checked += [{"net": n, "why": f"net {n!r}: its tracks on {', '.join(lys)} "
                         f"were {why}"} for n, lys in bare.items()]
        layers = sorted({ly for lys in bare.values() for ly in lys})
        warnings.append(f"tracks of {len(bare)} net(s) on {', '.join(layers)} were {why}")
    return {nid for nid, ly in used if ly in beside}, warnings


def find_reference_plane_crossings(
    pcb_path: Path | str,
    signal_nets=None,
    *,
    reference_nets=("GND",),
    clearance_mm: float | None = None,
) -> dict:
    """SR-516 — detect signal nets crossing a slot/split in their reference plane.

    Geometry-only (no field solve): for every routed signal segment, the
    reference layers are the physically adjacent copper layers carrying a
    ``reference_nets`` pour; any FOREIGN-net track routed on such a layer
    crossing under/over the segment (inside the pour outline) carves a
    clearance slot through the return plane there — the SR-477 defect class.
    Same-net offenders are skipped (that is the layer-change case
    ``add_return_path_vias`` already covers). Parallel under-runs are not
    crossings and are not reported (an honest scope bound, not a claim of
    innocence).

    A break in the plane that no track cut is a crossing too (#862,
    :mod:`.plane_splits`): another net's pour under the signal (``kind: "pour"``),
    or a split between two pieces of the plane or a slot in one (``kind: "gap"``,
    ``offender_net: None``). Those rows carry the break's two ends on the track,
    ``start`` / ``end``, and ``slot_width_mm`` is the distance along it. The
    clearance hole of a pad or a via is not one, and is not reported: a net that
    changes layer always has one (``analyze_reference_plane_continuity`` lists
    them). ``kind`` is ``"track"`` on the rows of a foreign track.

    ``signal_nets`` (names; bare names match hierarchical ``/sheet/NAME``
    suffixes) restricts the scan; default = every non-reference net with
    tracks. ``clearance_mm`` overrides the carve clearance used for
    ``slot_width_mm`` (default: the pour's own zone clearance, else 0.5).

    ``no_crossings`` is the verdict (#636): ``False`` when any was found, ``None`` when
    none was but part of the request was not scanned — a signal or reference net not on
    the board, a signal net that is unrouted or itself a reference net, no reference
    pour at all or none on a layer next to some of a net's tracks, a track that runs on
    past the plane's edge — and ``True`` only for a clean full scan. ``not_checked``
    lists what was left out as ``{net, why}``; ``checked_nets`` counts the nets with a
    track that was compared with a plane.

    Returns ``{ok, crossings, no_crossings, not_checked, checked_nets, reference_nets,
    geometry_source, warnings, fix}``; each crossing is ``{net, at, layer, ref_layer,
    kind, offender_net, slot_width_mm, detour_mm, est_delay_ps, severity}`` sorted
    worst-first. ``detour_mm`` = crossing → nearest end of the offender's connected run
    (the severity driver — measured ~linear; width only enters as ~w^0.61), or half the
    way round a pour or a slot along the plane's edge; ``None`` = the run has no free
    end, or the split parts the plane: the worst case. ``est_delay_ps`` is calibrated on
    ONE coupon geometry (SR-477 phase H) — ranking guidance, not a physical prediction.
    Severity: ``high`` ≥ 10 ps or unbounded detour, ``medium`` ≥ 3 ps, else ``low``."""
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    copper = pcb["copper_layers"]
    name_to_id = {name: nid for nid, name in net_names.items()}
    ref_ids, not_checked = _reference_ids(reference_nets, name_to_id)

    ref_pours: dict[str, list] = {}          # layer -> [zone]
    for z in pcb["zones"]:
        if z.net_id in ref_ids:
            for ly in z.layers:
                ref_pours.setdefault(ly, []).append(z)
    if not ref_pours and not not_checked:
        not_checked.append({"net": None, "why": "no copper pour on the reference "
                            f"nets {tuple(reference_nets)}, so no plane to cross"})
    layer_idx = {ly: i for i, ly in enumerate(copper)}
    by_layer: dict[str, list] = {}
    for t in pcb["tracks"]:
        by_layer.setdefault(t.layer, []).append(t)

    sig_ids = _resolve_signal_ids(pcb, net_names, signal_nets, ref_ids, not_checked)
    sig_ids, warnings = _scan_scope(pcb, sig_ids, ref_pours, not_checked)

    crossings: list[dict] = []
    hits: dict[tuple[int, str], list] = {}
    seen: set = set()
    for sid in sorted(sig_ids):
        for s in [t for lys in by_layer.values() for t in lys if t.net_id == sid]:
            i = layer_idx.get(s.layer)
            if i is None:
                continue
            for j in (i - 1, i + 1):
                if not (0 <= j < len(copper)):
                    continue
                rly = copper[j]
                zones = ref_pours.get(rly)
                if not zones:
                    continue
                for f in by_layer.get(rly, ()):
                    if f.net_id in ref_ids or f.net_id == sid:
                        continue
                    at = _track_crossing(s, f)
                    if at is None:
                        continue
                    zone = next((z for z in zones
                                 if _point_in_poly(at[0], at[1], z.outline)), None)
                    if zone is None:
                        continue                     # off the pour: no slot carved
                    key = (sid, f.net_id, rly, round(at[0], 1), round(at[1], 1))
                    if key in seen:
                        continue
                    seen.add(key)
                    carve = clearance_mm if clearance_mm is not None else \
                        (zone.clearance_mm or 0.5)
                    slot_w = round(f.width_mm + 2.0 * carve, 3)
                    run = [t for t in by_layer.get(rly, ())
                           if t.net_id == f.net_id]
                    detour = _chain_detour_mm(run, f, at)
                    est, sev = _slot_estimate(slot_w, detour)
                    hits.setdefault((sid, rly), []).append(at)
                    crossings.append({
                        "net": net_names.get(sid, str(sid)),
                        "at": [round(at[0], 3), round(at[1], 3)],
                        "layer": s.layer, "ref_layer": rly, "kind": "track",
                        "offender_net": net_names.get(f.net_id, str(f.net_id)),
                        "slot_width_mm": slot_w, "detour_mm": detour,
                        "est_delay_ps": est, "severity": sev})
    splits, past_edge, source = split_crossings(pcb, sig_ids, ref_ids, hits, _slot_estimate)
    crossings += splits
    not_checked += past_edge
    warnings += [n["why"] for n in past_edge] + _fill_warnings(pcb, source)
    crossings.sort(key=lambda c: (c["est_delay_ps"] is not None,
                                  -(c["est_delay_ps"] or 0.0)))
    return {
        "ok": True, "crossings": crossings,
        "no_crossings": roll_up((not crossings,), complete=not not_checked),
        "not_checked": not_checked,
        "checked_nets": len(sig_ids),
        "reference_nets": list(reference_nets),
        "geometry_source": source,
        "warnings": warnings,
        "fix": ("reroute the offender off the reference plane (for a split: the signal "
                "round it, or one unbroken pour under it), or bridge the "
                "slot with a GND stitch (a bridge recovers ~20 dB @10 GHz — "
                "design/openems_return_path_2026-07-13.md); "
                "authoring.return_path.add_return_path_vias covers the "
                "layer-change-via flavour of this defect")}
