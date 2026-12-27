"""Reference-plane checks: stale fills, return-path continuity, SR-516 slot crossings.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from silkrein.core.analysis.net_lookup import net_not_found, resolve_net, roll_up
from silkrein.core.analysis.pdn_parse import (
    _parse_pcb,
    copper_layers_on,
    zone_copper_polygons,
)

from .pdn_graph import (
    _point_in_poly,
)
from .pdn_inputs import check_sample_step


def detect_stale_fills(pcb: dict, *, max_report: int = 8) -> list[dict]:
    """Fills that disagree with the board's own copper — i.e. a stale fill.

    A ``filled_polygon`` is only as good as the last refill, and the format
    carries no dirty marker (issue SR-712). Trusting a stale fill would be a new
    instance of the SR-651 / SR-662 / SR-664 failure class: clean, plausible output
    about geometry that is not the board.

    The check is what the filler guarantees and an edit breaks: **a fill never
    contains foreign-net copper.** KiCad carves clearance around every other
    net, so a foreign track endpoint or pad centre strictly inside a fill means
    that copper arrived after the fill did.

    Calibration (2026-08-01, measured, not assumed): **zero** hits across the
    five filled real boards in-tree — solar_charger (43 fills / 1181 tracks /
    401 pads), both asset-tag antenna boards, and two hand-authored references
    — and it fires on a single injected foreign segment. Same-net copper is
    exempt: thermal-relief spokes legitimately sit inside the fill.

    Returns a list of ``{kind, net_id, zone_net_id, layer, at}`` rows, capped
    at ``max_report`` (this is a warning surface, not a census).
    """
    rows: list[dict] = []
    fills = [(z.net_id, layer, poly)
             for z in pcb.get("zones", [])
             for layer, polys in z.fills.items()
             for poly in polys]
    if not fills:
        return rows

    def _hit(kind, net_id, at, layers) -> bool:
        for znet, layer, poly in fills:
            if net_id is None or net_id == znet or layer not in layers:
                continue
            if _point_in_poly(at[0], at[1], poly):
                rows.append({"kind": kind, "net_id": net_id,
                             "zone_net_id": znet, "layer": layer,
                             "at": (round(at[0], 3), round(at[1], 3))})
                return True
        return False

    for t in pcb.get("tracks", []):
        if len(rows) >= max_report:
            break
        for pt in (t.start, t.end):
            if _hit("track", t.net_id, pt, (t.layer,)):
                break
    # A through-hole pad names ``*.Cu``, and a repeated number is a pad each time (#659):
    # read as they stand, a pin through a fill with no hole for it went unseen.
    copper = sorted({layer for _net, layer, _poly in fills})
    for pad in pcb.get("all_pads") or pcb.get("pads", {}).values():
        if len(rows) >= max_report:
            break
        _hit("pad", pad.net_id, pad.world_at, copper_layers_on(pad.layers, copper))
    # Vias too (SR-712 exporter half). A foreign-net via through a plane sits
    # in an anti-pad hole in any REAL fill; a fill that contains the via's
    # centre has no hole there and would short the via to the plane in any
    # model that trusts it. MEASURED: every ``examples/phase_7c_openems``
    # board carries a synthetic ``filled_polygon`` equal to its outline
    # (the authoring emitters write one), so ``via_transition``'s signal via
    # is "inside" the In1/In2 fills — tracks and pads alone never saw it.
    for v in pcb.get("vias", []):
        if len(rows) >= max_report:
            break
        _hit("via", v.net_id, v.at, tuple(v.layers))
    return rows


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
    walks its routed segments, samples points along them, and marks each *covered*
    when an adjacent-layer reference pour contains it — **and no rule area bars
    copper there** (issue SR-664: a pour's outline is not its copper, so a keepout
    used to read as continuous plane).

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
    all_continuous, not_checked, geometry_source, stale_fill, warnings}`` — a
    post-route *grader* (no field solve; pair it
    with the routed board, like ``analyze_length_match``). KiCad has no native
    plane-continuity DRC, so this is the realization for that SI rule; the
    routing fix is to keep the trace over the pour (+ a return-path stitch via at
    layer changes — the B′.3 flavour). Unrouted nets report ``coverage=None``.

    ``all_continuous`` is ``None`` when no sampled net has a gap but a requested
    one was not sampled (not on the board, or unrouted), or none was requested;
    ``not_checked`` lists each as ``{net, why}`` (#636)."""
    check_sample_step(sample_step_mm)
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    copper = pcb["copper_layers"]
    name_to_id = {name: nid for nid, name in net_names.items()}
    signals, not_checked = _named_signals(signal_nets, name_to_id)
    # A missing reference name can only lower the coverage, never raise it.
    ref_ids, no_ref = _reference_ids(reference_nets, name_to_id)
    layer_idx = {ly: i for i, ly in enumerate(copper)}

    ref_by_layer: dict[str, list] = {}
    sources: set[str] = set()
    fill_layers: set[str] = set()
    for z in pcb["zones"]:
        if z.net_id in ref_ids:
            for ly in z.layers:
                polys, src = zone_copper_polygons(z, ly)
                sources.add(src)
                if src == "fill":
                    fill_layers.add(ly)
                ref_by_layer.setdefault(ly, []).extend(polys)
    geometry_source = ("mixed" if len(sources) > 1
                       else (sources.pop() if sources else "none"))

    # Issue SR-664: a pour's OUTLINE is not its copper. A rule area barring
    # `copperpour` leaves the outline untouched, so without this the rule
    # reported a continuous reference plane over a region where the board
    # explicitly bars copper — the most deliberate way there is to make a
    # return path absent, and exactly what this rule exists to detect.
    #
    # SR-712: on a fill-sourced layer this is already handled — the filler
    # stopped at the rule area, so the hole is in the geometry. Applying it
    # again would be harmless but redundant, so it is scoped to the layers
    # still answering from an outline. Kept, not deleted: boards that were
    # never filled are 5 of the 26 zone-bearing boards in-tree.
    barred_by_layer: dict[str, list] = {}
    for k in pcb.get("keepouts", []):
        if not k.blocks_copperpour:
            continue
        for ly in k.layers:
            if ly in fill_layers:
                continue
            barred_by_layer.setdefault(ly, []).append(k.outline)

    def _adjacent(layer: str) -> list[str]:
        i = layer_idx.get(layer)
        if i is None:
            return []
        return [copper[j] for j in (i - 1, i + 1) if 0 <= j < len(copper)]

    def _referenced(px: float, py: float, layer: str) -> bool:
        for ly in _adjacent(layer):
            if any(_point_in_poly(px, py, poly)
                   for poly in barred_by_layer.get(ly, ())):
                continue                      # no pour can exist here
            for poly in ref_by_layer.get(ly, ()):
                if _point_in_poly(px, py, poly):
                    return True
        return False

    results: list[dict] = []
    for sig, sid in signals:
        segs = [t for t in pcb["tracks"] if t.net_id == sid]
        if not segs:
            results.append({"net": sig, "segments": 0, "sampled": 0,
                            "referenced": 0, "coverage": None, "gap_runs": [],
                            "continuous": None, "note": "unrouted"})
            not_checked.append({"net": sig, "why": f"net {sig!r} is unrouted"})
            continue
        sampled = referenced = 0
        gaps: list[dict] = []
        run: Optional[dict] = None
        for t in segs:
            (x0, y0), (x1, y1) = t.start, t.end
            length = math.hypot(x1 - x0, y1 - y0)
            n = max(1, int(length / sample_step_mm))
            for k in range(n + 1):
                f = k / n
                px, py = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
                sampled += 1
                if _referenced(px, py, t.layer):
                    referenced += 1
                    if run is not None:
                        gaps.append(run)
                        run = None
                else:
                    pt = [round(px, 3), round(py, 3)]
                    if run is None:
                        run = {"layer": t.layer, "start": pt, "end": pt, "points": 0}
                    run["end"] = pt
                    run["points"] += 1
        if run is not None:
            gaps.append(run)
        cov = referenced / sampled if sampled else None
        results.append({
            "net": sig, "segments": len(segs), "sampled": sampled,
            "referenced": referenced,
            "coverage": round(cov, 4) if cov is not None else None,
            "gap_runs": gaps,
            "continuous": bool(cov is not None and cov >= 1.0)})

    warnings = [n["why"] for n in (*no_ref, *not_checked)]
    if geometry_source == "outline":
        warnings.append(
            "reference pours have no filled_polygon geometry — coverage is "
            "computed from the zone OUTLINE and is an UPPER BOUND: thermal "
            "reliefs, clearance carve-outs and unfilled islands are invisible. "
            "Re-fill the board (Edit > Fill All Zones) for an exact answer")
    stale = detect_stale_fills(pcb)
    if stale:
        where = ", ".join(f"net {s['net_id']} on {s['layer']} at {s['at']}"
                          for s in stale[:3])
        warnings.append(
            f"STALE FILL: {len(stale)}+ piece(s) of foreign-net copper lie "
            f"inside a reference pour's filled_polygon ({where}) — the fill "
            f"predates the routing, so this coverage describes a board that "
            f"no longer exists. Re-fill before trusting it")

    routed = [r for r in results if r["coverage"] is not None]
    worst = min(routed, key=lambda r: r["coverage"], default=None)
    return {
        "ok": True, "reference_nets": list(reference_nets), "nets": results,
        "worst": worst,
        "geometry_source": geometry_source,
        "stale_fill": bool(stale),
        "all_continuous": roll_up((r["continuous"] for r in routed),
                                  complete=not not_checked),
        "not_checked": not_checked,
        "warnings": warnings}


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

    ``signal_nets`` (names; bare names match hierarchical ``/sheet/NAME``
    suffixes) restricts the scan; default = every non-reference net with
    tracks. ``clearance_mm`` overrides the carve clearance used for
    ``slot_width_mm`` (default: the pour's own zone clearance, else 0.5).

    ``no_crossings`` is the verdict (#636): ``False`` when any was found,
    ``None`` when none was but part of the request was not scanned — a signal or
    reference net not on the board, a signal net that is unrouted or itself a
    reference net, no reference pour at all or none on a layer next to some of a
    net's tracks — and ``True`` only for a clean full scan. ``not_checked`` lists
    what was left out as ``{net, why}``; ``checked_nets`` counts the nets with a
    track that was compared with a plane.

    Returns ``{ok, crossings, no_crossings, not_checked, checked_nets,
    reference_nets, warnings, fix}``; each crossing is ``{net, at, layer,
    ref_layer, offender_net, slot_width_mm, detour_mm, est_delay_ps,
    severity}`` sorted worst-first.
    ``detour_mm`` = crossing → nearest end of the offender's connected run
    (the severity driver — measured ~linear; width only enters as ~w^0.61);
    ``None`` = the run has no free end, the worst case. ``est_delay_ps`` is
    calibrated on ONE coupon geometry (SR-477 phase H) — ranking guidance, not
    a physical prediction. Severity: ``high`` ≥ 10 ps or unbounded detour,
    ``medium`` ≥ 3 ps, else ``low``."""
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
                    at = _seg_crossing(s.start, s.end, f.start, f.end)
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
                    est = None
                    if detour is not None:
                        est = round(_SLOT_DELAY_COEFF_PS
                                    * slot_w ** _SLOT_DELAY_WIDTH_EXP
                                    * (detour / _SLOT_DELAY_DETOUR_REF_MM), 2)
                    sev = ("high" if est is None or est >= 10.0
                           else "medium" if est >= 3.0 else "low")
                    crossings.append({
                        "net": net_names.get(sid, str(sid)),
                        "at": [round(at[0], 3), round(at[1], 3)],
                        "layer": s.layer, "ref_layer": rly,
                        "offender_net": net_names.get(f.net_id, str(f.net_id)),
                        "slot_width_mm": slot_w, "detour_mm": detour,
                        "est_delay_ps": est, "severity": sev})
    crossings.sort(key=lambda c: (c["est_delay_ps"] is not None,
                                  -(c["est_delay_ps"] or 0.0)))
    return {
        "ok": True, "crossings": crossings,
        "no_crossings": roll_up((not crossings,), complete=not not_checked),
        "not_checked": not_checked,
        "checked_nets": len(sig_ids),
        "reference_nets": list(reference_nets),
        "warnings": warnings,
        "fix": ("reroute the offender off the reference plane, or bridge the "
                "slot with a GND stitch (a bridge recovers ~20 dB @10 GHz — "
                "design/openems_return_path_2026-07-13.md); "
                "authoring.return_path.add_return_path_vias covers the "
                "layer-change-via flavour of this defect")}
