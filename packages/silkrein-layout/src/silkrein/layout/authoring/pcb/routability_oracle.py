"""KRT-backed routability ORACLE for board placement (Phase 18, #1).

The Phase-15 proxy module (:mod:`routability`) is explicit that its candidate
route-free proxies stay *unvalidated* "until validated against the
place→route→DRC oracle". That oracle was Freerouting — 15–30 s per evaluation,
which makes a real correlation study (and a place→score search loop)
prohibitively slow. KiCadRoutingTools' diagnostic runs the same kind of
evaluation in **1–2 s**, and crucially it doesn't just say *how many* nets fail,
it says *why* — which pads are **placement-bound** (boxed in by neighbours, no
router can help) vs **congestion** (a routing-order problem). Placement-bound is
exactly the quantity a placer controls.

So this module turns ``diagnose_routability`` into a placement *objective*:
``score_placement_routability(pcb)`` → a scalar (lower = better) plus its
components, cheap enough to (a) score candidate placements in a search loop
(the datasheet-density mainline) and (b) serve as the fast oracle the Phase-15
proxies are validated against.

This is READ-ONLY (the underlying diagnostic routes into a discarded temp
copy). It is a PROBE, not a route: production routing is whichever engine
wins the board — ``autoroute(engine="best")`` (SR-1451) — and a probe used as a
placement oracle should be the production router's, because the oracle is
router-specific (``design/routing_placement_strategy_2026-09-06.md`` §3).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

# placement-bound pads are what the placer can actually move; weight them above
# generic failures so the objective tracks the lever the placer controls.
_PLACEMENT_BOUND_WEIGHT = 10


def score_placement_routability(
    pcb: Path | str,
    *,
    route_nets: Optional[list[str]] = None,
    grid_step: Optional[float] = 0.05,
    clearance: Optional[float] = None,
    track_width: Optional[float] = None,
    timeout_s: float = 180.0,
    backend=None,
) -> dict:
    """Score a placed board's routability via the KRT diagnostic.

    Returns a dict with a scalar ``score`` (lower = more routable) and its
    components::

        {
          "ok": bool, "available": bool, "pcb": str,
          "score": int,              # PLACEMENT_BOUND_WEIGHT*placement_bound + failed
          "placement_bound": int,    # pads boxed in by neighbours (placer-actionable)
          "congestion": int,         # nets blocked by routed nets (order-fixable)
          "failed": int,             # total nets KRT couldn't route
          "routed": int,
          "placement_bound_nets": [net...],
          "elapsed_s": float,
        }

    The score deliberately weights ``placement_bound`` above generic failures:
    that's the component a placer can move, so minimising the score steers
    placement toward routability rather than chasing congestion the placer
    can't fix. On ground-poured boards pass ``route_nets=["*", "!GND"]``.

    Degrades gracefully: returns ``{ok: False, available: False}`` (never
    raises) when KRT isn't installed — a caller scoring a placement treats that
    as "no routability signal available", not a placement failure.
    """
    # Local import keeps the authoring→autorouter dependency lazy and one-way.
    from silkrein.route.autorouter import diagnose_routability

    diag = diagnose_routability(
        pcb, route_nets=route_nets, grid_step=grid_step, clearance=clearance,
        track_width=track_width, timeout_s=timeout_s, backend=backend)
    base = {"pcb": str(pcb), "available": diag.get("available", False)}
    if not diag.get("ok"):
        return {"ok": False, "reason": diag.get("reason"), **base}

    s = diag["summary"]
    placement_bound = s["placement_bound_nets"]
    failed = s["nets_failed"]
    return {
        "ok": True,
        **base,
        "score": _PLACEMENT_BOUND_WEIGHT * placement_bound + failed,
        "placement_bound": placement_bound,
        "congestion": s["congestion_nets"],
        "failed": failed,
        "routed": s["nets_routed"],
        "placement_bound_nets": diag["placement_bound"],
        "elapsed_s": diag["elapsed_s"],
    }


def score_placement_fr_probe(
    pcb: Path | str,
    *,
    route_nets: Optional[list[str]] = None,
    timeout_s: float = 1200.0,
    backend=None,
) -> dict:
    """Plain-FREEROUTING probe as a placement-selection arbiter (SR-308).

    The KRT oracle above is measured-unable to rank placement candidates by
    FR-routability where it matters (2026-07-18, the PR SR-297 arm pair: KRT
    prefers the FR-worse arm on tps546c23 and scores identically on tps59124
    — see design/routability_selection_308_2026-07-18.md). Since production
    routing IS Freerouting, the only arbiter that measured directionally
    faithful is FR itself: one plain route (no fanout search, no cooperative
    finish; 25–55 s on the SR-297 boards) into a discarded ``.frprobe`` copy,
    scored by the refill-aware top-level ``unconnected_items`` count.

    Same contract as :func:`score_placement_routability`: returns
    ``{ok, available, pcb, score, unrouted, elapsed_s}`` with ``score`` lower
    = better, and degrades gracefully (``{ok: False, available: False}``)
    when the FR toolchain is missing. On ground-poured boards pass
    ``route_nets=["*", "!GND"]``. ⚠ The count is short- and DRC-blind — it
    ranks candidates; a manufacturable claim still needs the full gate
    (DRC the routed board separately).
    """
    import time

    from silkrein.core.cli import KiCadCli
    from silkrein.core.drc_report import counted_report
    from silkrein.route.autorouter import FreeroutingJarBackend
    from silkrein.route.autorouter.orchestrator import autoroute

    pcb = Path(pcb)
    backend = backend or FreeroutingJarBackend()
    ok, reason = backend.available()
    base = {"pcb": str(pcb), "available": ok}
    if not ok:
        return {"ok": False, "reason": reason, **base}
    t0 = time.monotonic()
    # The probe copy lives BESIDE the candidate (candidate dirs are
    # per-candidate build output, so the litter is contained) — but adjacency
    # is NOT enough: kicad-cli resolves the project by SAME STEM, and
    # `<stem>.frprobe` is a different stem. SR-1202: rules_from=pcb stages the
    # candidate's own .kicad_pro/.kicad_dru for the refill and the DRC, which
    # until now ran against KiCad's built-in 0.2 mm defaults.
    out = pcb.with_name(pcb.stem + ".frprobe.kicad_pcb")
    try:
        # SR-2971: the probe RANKS candidates, so every one routes the same
        # configuration — never under a pass cap a previous search learned.
        autoroute(pcb, backend, options={"pass_cap": False}, out_pcb=out, verify=False,
                  route_nets=route_nets, timeout_s=timeout_s)
        cli = KiCadCli()
        try:
            # DRC is zone-blind on unfilled planes
            cli.refill_zones(out, rules_from=pcb)
        except Exception:
            pass
        rep = counted_report(cli.drc(out, schematic_parity=False, rules_from=pcb), out)
        unrouted = len(rep.get("unconnected_items", []) or [])
    except Exception as exc:
        return {"ok": False, "available": True,
                "reason": f"{type(exc).__name__}: {exc}", **base}
    return {"ok": True, **base, "score": unrouted, "unrouted": unrouted,
            "elapsed_s": round(time.monotonic() - t0, 1), "fr_pass_caps": "off"}


# --- SR-308 congestion-signal class: escape-corridor occupancy -----------------
#
# The mechanism PR SR-297 measured (design/side_hint_reliability_gate_2026-07-17):
# the FR-worse arms pack companions PIN-TIGHT against the IC pin ring, crowding
# the escape corridors Freerouting needs; the FR-better arms spread them across
# (wrong-but-spacious) edges, leaving the pin ring open. Neither the intent
# score nor the KRT diagnostic sees that — KRT's cooperative router threads the
# tight corridors happily (measured INVERTED/blind on the SR-297 arms). This
# scorer measures the corridor geometry itself: no router in the loop.

def _pad_world_aabb(pad, inflate: float = 0.0):
    """Axis-aligned world bbox of a parsed pad (rot folded in), inflated."""
    import math
    if getattr(pad, "copper", None) is not None or any(pad.shape_offset_mm):
        # #310: a custom pad's box, or a pad whose drill offset moves its
        # copper off ``world_at`` — size and centre from the one rectangle
        from silkrein.core.analysis.pdn_parse import pad_rect_of
        x0, y0, x1, y1 = pad_rect_of(pad).aabb()
        return (x0 - inflate, y0 - inflate, x1 + inflate, y1 + inflate)
    w, h = pad.size_mm
    th = math.radians(pad.rot_deg or 0.0)
    hx = abs(w / 2 * math.cos(th)) + abs(h / 2 * math.sin(th))
    hy = abs(w / 2 * math.sin(th)) + abs(h / 2 * math.cos(th))
    x, y = pad.world_at
    return (x - hx - inflate, y - hy - inflate, x + hx + inflate, y + hy + inflate)


def _excluded_nets(route_nets) -> frozenset:
    """Net names the router would NOT route (the ``!NET`` patterns of a
    ``route_nets`` spec, e.g. ``["*", "!GND"]`` → {"GND"}). Those nets escape
    via plane/pour, so their pads are not corridor *demand* — but their copper
    still *blocks* (they stay obstacles)."""
    return frozenset(p[1:] for p in (route_nets or ()) if str(p).startswith("!"))


def score_placement_escape_occupancy(
    pcb: Path | str,
    *,
    route_nets: Optional[list[str]] = None,
    reach_mm: float = 5.0,
    inflate_mm: float = 0.25,
    ring_min_pads: int = 6,
    edge_frac: float = 0.30,
) -> dict:
    """Pin-ring escape-corridor occupancy — a GEOMETRIC congestion signal (SR-308).

    For every perimeter pad of every multi-pin footprint (≥ ``ring_min_pads``
    pads — the components whose pin-ring escapes decide FR's fate), cast an
    outward escape ray (the normal of the nearest footprint-bbox edge, starting
    at the pad's own copper edge) and measure the free run before it hits
    other-net copper — any other footprint's pad rect on the same layer,
    inflated by ``inflate_mm`` (≈ clearance + half a trace). Per-pad occupancy
    is ``1 − free/reach_mm`` ∈ [0, 1]; the board ``score`` is the **worst
    footprint's mean occupancy** (max over per-ref means, lower = better).
    Worst-ring, not board-mean, deliberately: congestion is local — FR fails
    at the most crowded pin ring — and the board mean measurably DILUTES a
    crowded FET ring under a big IC's pad count (tps59124 inverts on the mean,
    ranks correctly on the worst ring; tps546c23 ranks correctly on both).

    Same contract as the other arbiters ({ok, available, score lower=better});
    ``available`` is always True — this is pure geometry (deterministic, ~ms,
    no router, no external toolchain). ``route_nets`` is read only for its
    ``!NET`` exclusions (e.g. ``["*", "!GND"]``): excluded nets' pads escape
    via plane so they contribute no demand rays, but they remain obstacles.
    Interior pads (an EPAD — nearest bbox edge farther than ``edge_frac`` of
    the smaller footprint dimension) and netless pads cast no ray.

    ⚠ Signal status: discriminates the SR-297 ground-truth arm pairs correctly
    (prefers the FR-better arm on tps546c23 AND tps59124, where the KRT oracle
    inverted / was blind) — but it is NOT router truth; FR ×3 interleaved
    validation gates any default-path use, same standing lesson as always.
    """
    import time

    t0 = time.monotonic()
    pcb = Path(pcb)
    base = {"pcb": str(pcb), "available": True}
    try:
        pads, id_to_name = _parse_board_pads(pcb)
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}", **base}

    exclude = _excluded_nets(route_nets)

    def on_layer(p, layer: str) -> bool:
        return "*.Cu" in p.layers or layer in p.layers

    by_ref: dict[str, list] = {}
    for p in pads:
        by_ref.setdefault(p.ref, []).append(p)

    occ: list[float] = []
    blocked_1mm = 0
    per_ref: dict[str, dict] = {}
    for ref, ps in sorted(by_ref.items()):
        if len(ps) < ring_min_pads:
            continue
        rects = [_pad_world_aabb(p) for p in ps]
        bx0 = min(r[0] for r in rects); by0 = min(r[1] for r in rects)
        bx1 = max(r[2] for r in rects); by1 = max(r[3] for r in rects)
        ref_occ: list[float] = []
        ref_blocked = 0
        for p, r0 in zip(ps, rects):
            net = id_to_name.get(p.net_id or 0, "")
            if not net or net in exclude or not p.layers:
                continue
            x, y = p.world_at
            d_min, (dx, dy) = min(
                [(x - bx0, (-1, 0)), (bx1 - x, (1, 0)),
                 (y - by0, (0, -1)), (by1 - y, (0, 1))],
                key=lambda t: t[0])
            if d_min > edge_frac * min(bx1 - bx0, by1 - by0):
                continue  # interior pad (EPAD) — no perimeter escape ray
            layer = "F.Cu" if on_layer(p, "F.Cu") else p.layers[0]
            sx = r0[2] if dx > 0 else (r0[0] if dx < 0 else x)
            sy = r0[3] if dy > 0 else (r0[1] if dy < 0 else y)
            free = reach_mm
            for q in pads:
                if q.ref == ref or q.net_id == p.net_id or not on_layer(q, layer):
                    continue
                ox0, oy0, ox1, oy1 = _pad_world_aabb(q, inflate_mm)
                if dx:
                    if not (oy0 <= sy <= oy1):
                        continue
                    d = (ox0 - sx) if dx > 0 else (sx - ox1)
                    grazing = (ox1 >= sx) if dx > 0 else (ox0 <= sx)
                else:
                    if not (ox0 <= sx <= ox1):
                        continue
                    d = (oy0 - sy) if dy > 0 else (sy - oy1)
                    grazing = (oy1 >= sy) if dy > 0 else (oy0 <= sy)
                if d < 0:
                    if not grazing:
                        continue  # obstacle entirely behind the ray start
                    d = 0.0
                free = min(free, d)
            o = 1.0 - free / reach_mm
            ref_occ.append(o)
            if free < 1.0:
                ref_blocked += 1
        if ref_occ:
            per_ref[ref] = {
                "n": len(ref_occ),
                "mean": round(sum(ref_occ) / len(ref_occ), 4),
                "blocked_1mm": ref_blocked,
            }
            occ.extend(ref_occ)
            blocked_1mm += ref_blocked
    mean_occ = (sum(occ) / len(occ)) if occ else 0.0
    worst = max((d["mean"] for d in per_ref.values()), default=0.0)
    return {
        "ok": True, **base,
        "score": round(worst, 6),
        "worst_ref_occupancy": round(worst, 6),
        "mean_occupancy": round(mean_occ, 6),
        "n_pads": len(occ),
        "blocked_1mm": blocked_1mm,
        "per_ref": per_ref,
        "elapsed_s": round(time.monotonic() - t0, 3),
    }


class BoardNotReadable(ValueError):
    """The board gave the route-free scorers nothing to score (SR-1885).

    Every one of them is lower-is-better, so a board whose nets could not be
    read would otherwise return 0 — the best score there is. Raised by
    :func:`_parse_board_pads`; each scorer turns it into ``ok: False``.
    """


def _parse_board_pads(pcb: Path | str):
    """``(pads, id_to_name)`` for a placed board — the shared parse behind every
    file-level route-free proxy (SR-1012), so one board is read once per scorer.

    Reads both net dialects through :func:`pdn_parse._net_tables`: our emitter's
    ``(net N "name")`` table and KiCad 10's table-less ``(net "name")`` pads
    (SR-1885 — the latter used to resolve every pad to no net, and the scorers
    returned a perfect 0 for it). Raises :class:`BoardNotReadable` when the
    board has no pads, or has pads of which none resolves to a named net.
    """
    from silkrein.core import sexpr
    from silkrein.core.analysis.pdn_parse import _net_tables, _parse_pads

    doc = sexpr.load(Path(pcb))
    id_to_name, name_to_id = _net_tables(doc)
    pads = list(_parse_pads(doc, name_to_id).values())
    reason = None
    if not pads:
        reason = "board has no pads — nothing to score"
    elif not any(id_to_name.get(p.net_id or 0, "") for p in pads):
        reason = (f"{len(pads)} pads but none resolves to a named net — the "
                  "board's nets could not be read, so a score would be meaningless")
    if reason:
        raise BoardNotReadable(reason)
    return pads, id_to_name


def _net_pads(pcb: Path | str, route_nets=None):
    """``(nets, board_bbox)`` — ``nets[name] = [(x, y), ...]`` pad centres.

    Shared front end for the route-free proxies (SR-1012): parse once, drop the
    ``!NET`` exclusions (a plane-escaped net makes no lateral routing demand),
    and drop 1-pad nets (nothing to connect).
    """
    pads, id_to_name = _parse_board_pads(pcb)
    exclude = _excluded_nets(route_nets)

    nets: dict[str, list] = {}
    xs: list[float] = []
    ys: list[float] = []
    for pd in pads:
        x, y = pd.world_at
        xs.append(x)
        ys.append(y)
        name = id_to_name.get(pd.net_id or 0, "")
        if not name or name in exclude:
            continue
        nets.setdefault(name, []).append((x, y))
    nets = {k: v for k, v in nets.items() if len(v) >= 2}
    if not xs:
        return {}, (0.0, 0.0, 0.0, 0.0)
    return nets, (min(xs), min(ys), max(xs), max(ys))


def score_placement_rudy(
    pcb: Path | str,
    *,
    route_nets: list[str] | None = None,
    bin_mm: float = 2.0,
    percentile: float = 0.95,
) -> dict:
    """**RUDY** — Rectangular Uniform wire DensitY (SR-1012). Route-free, ~ms.

    The standard analytic congestion estimate from IC placement: spread each
    net's expected wire volume uniformly over its own pad bounding box and sum
    the per-bin demand. A net spanning a large box contributes thin demand over
    a wide area; a net crammed into one bin contributes a spike there.

    Per net, demand density = ``(w + h) / (w * h)`` — the classic RUDY term (wire
    length over box area) — added to every bin the box covers. The board
    ``score`` is the ``percentile`` of the non-empty bin values (default p95, not
    the max: a single pathological bin under a BGA is not what decides a route,
    and the max is dominated by whichever net happens to be smallest).

    Same contract as the other arbiters (``{ok, available, score}``, **lower =
    better**). ⚠ This is a PROXY. It is only worth using where it has been shown
    to CORRELATE with the router — see the ρ study in the SR-1012 PR; a proxy that
    does not correlate must not drive selection (the SR-308 KRT lesson).
    """
    import time
    t0 = time.monotonic()
    pcb = Path(pcb)
    base = {"pcb": str(pcb), "available": True, "proxy": "rudy"}
    try:
        nets, (bx0, by0, bx1, by1) = _net_pads(pcb, route_nets)
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}", **base}
    if not nets:
        return {"ok": True, "score": 0.0, "nets": 0, "bins": 0, **base}

    bin_mm = max(float(bin_mm), 0.1)
    nx = max(1, int((bx1 - bx0) / bin_mm) + 1)
    ny = max(1, int((by1 - by0) / bin_mm) + 1)
    grid: dict[tuple[int, int], float] = {}
    for pts in nets.values():
        x0 = min(q[0] for q in pts)
        x1 = max(q[0] for q in pts)
        y0 = min(q[1] for q in pts)
        y1 = max(q[1] for q in pts)
        w = max(x1 - x0, bin_mm)
        h = max(y1 - y0, bin_mm)
        dens = (w + h) / (w * h)          # RUDY: HPWL-ish length over box area
        i0 = int((x0 - bx0) / bin_mm)
        i1 = int((x1 - bx0) / bin_mm)
        j0 = int((y0 - by0) / bin_mm)
        j1 = int((y1 - by0) / bin_mm)
        for i in range(max(i0, 0), min(i1, nx - 1) + 1):
            for j in range(max(j0, 0), min(j1, ny - 1) + 1):
                grid[(i, j)] = grid.get((i, j), 0.0) + dens

    vals = sorted(grid.values())
    k = min(len(vals) - 1, max(0, int(percentile * (len(vals) - 1))))
    return {"ok": True, "score": round(vals[k], 6),
            "peak": round(vals[-1], 6), "mean": round(sum(vals) / len(vals), 6),
            "nets": len(nets), "bins": len(vals), "bin_mm": bin_mm,
            "secs": round(time.monotonic() - t0, 3), **base}


def _segments_cross(a, b, c, d) -> bool:
    """True iff open segments ``ab`` and ``cd`` properly cross (no shared endpoint)."""
    if a in (c, d) or b in (c, d):
        return False

    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 1e-12) - (v < -1e-12)
    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return o1 != o2 and o3 != o4 and o1 != 0 and o3 != 0


def score_placement_crossings(
    pcb: Path | str,
    *,
    route_nets: list[str] | None = None,
    max_nets: int = 400,
) -> dict:
    """Cross-net **flight-line crossings** — a surrogate for PCBAgent's NSLW
    (Number of Surface-Layer Wires), route-free (SR-1012).

    Each net is reduced to a Euclidean-MST over its pad centres — the cheapest
    connection topology a router could hope for. Two MST edges of *different*
    nets that properly cross cannot both stay on one layer: one must take a via
    to another layer. Counting those crossings therefore lower-bounds the layer
    changes the route needs, which is what NSLW measures.

    Named ``crossings``, **not** ``nslw``: PCBAgent's NSLW counts surface-layer
    wires under its own board model, and this is a crossing-count surrogate for
    it, not a reimplementation. Do not quote it as NSLW.

    ``score`` = crossing count (**lower = better**), same ``{ok, available,
    score}`` contract. ⚠ A PROXY — see the ρ study in the SR-1012 PR before letting
    it drive selection.
    """
    import time
    t0 = time.monotonic()
    pcb = Path(pcb)
    base = {"pcb": str(pcb), "available": True, "proxy": "crossings"}
    try:
        nets, _bbox = _net_pads(pcb, route_nets)
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}", **base}
    if not nets:
        return {"ok": True, "score": 0, "nets": 0, "edges": 0, **base}

    # Cap the work on pathological boards; report when the cap BINDS so a
    # truncated number is never read as a complete one.
    names = sorted(nets)
    truncated = len(names) > max_nets
    names = names[:max_nets]

    edges: list[tuple] = []          # (p, q, net)
    for name in names:
        pts = sorted(set(nets[name]))
        if len(pts) < 2:
            continue
        # Prim's MST over pad centres (nets are small; O(n^2) is fine).
        inside = {pts[0]}
        rest = set(pts[1:])
        while rest:
            best = min(((u, v) for u in inside for v in rest),
                       key=lambda uv: ((uv[0][0] - uv[1][0]) ** 2
                                       + (uv[0][1] - uv[1][1]) ** 2))
            edges.append((best[0], best[1], name))
            inside.add(best[1])
            rest.discard(best[1])

    crossings = 0
    for i in range(len(edges)):
        a, b, na = edges[i]
        for j in range(i + 1, len(edges)):
            c, d, nb = edges[j]
            if na == nb:
                continue
            if _segments_cross(a, b, c, d):
                crossings += 1

    out = {"ok": True, "score": crossings, "nets": len(names),
           "edges": len(edges), "secs": round(time.monotonic() - t0, 3), **base}
    if truncated:
        out["truncated_to_nets"] = max_nets
        out["warning"] = (f"net count exceeded max_nets={max_nets}; score covers "
                          "only the first N nets by name and is NOT comparable "
                          "to an untruncated one")
    return out


def score_placement_escape_deficit(
    pcb: Path | str,
    *,
    route_nets: list[str] | None = None,
    target_mm: float = 2.0,
) -> dict:
    """Σ over pads of ``max(0, target_mm − nearest-foreign-pad distance)``, read
    off a placed ``.kicad_pcb`` (SR-1012).

    The board-file twin of :func:`routability.escape_deficit` — the one
    route-free term Phase 15 slice 1 actually **validated** (ρ≈−0.56 with routed
    failure, robust across fixtures) and the term ``routability_cost`` already
    ships as the placer's tie-break. It is in this study as the **incumbent to
    beat**: a new proxy that does not out-correlate it buys nothing.

    Differs from :func:`routability.escape_deficit` only in where the pads come
    from (parsed board vs placer model); the arithmetic is the same pad-centre
    nearest-foreign distance. Same ``{ok, available, score}`` contract, **lower =
    better**.
    """
    import math
    import time

    t0 = time.monotonic()
    pcb = Path(pcb)
    base = {"pcb": str(pcb), "available": True, "proxy": "escape_deficit"}
    try:
        pads, id_to_name = _parse_board_pads(pcb)
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}", **base}

    exclude = _excluded_nets(route_nets)
    pts = []
    for pd in pads:
        name = id_to_name.get(pd.net_id or 0, "")
        if not name or name in exclude:
            continue
        x, y = pd.world_at
        pts.append((x, y, pd.ref, name))
    n = len(pts)
    if n < 2:
        return {"ok": True, "score": 0.0, "pads": n, **base}

    nearest = [math.inf] * n
    for i in range(n):
        xi, yi, ri, ni = pts[i]
        for j in range(i + 1, n):
            xj, yj, rj, nj = pts[j]
            if ni == nj or ri == rj:      # same net, or same part: not foreign
                continue
            d = math.hypot(xi - xj, yi - yj)
            nearest[i] = min(nearest[i], d)
            nearest[j] = min(nearest[j], d)
    finite = [d for d in nearest if math.isfinite(d)]
    deficit = sum(max(0.0, target_mm - d) for d in finite)
    return {"ok": True, "score": round(deficit, 6),
            "pads": n, "target_mm": target_mm,
            "min_nearest": round(min(finite), 4) if finite else None,
            "secs": round(time.monotonic() - t0, 3), **base}


def rank_placements(pcbs: list[Path | str], **score_kwargs) -> list[dict]:
    """Score several candidate placements and return them best-first.

    Each entry is the ``score_placement_routability`` dict plus the input path.
    Unavailable/failed scores sort last (treated as +inf) so a missing KRT or a
    broken candidate never wins. Intended as the inner evaluation of a
    place→score search loop (Phase 18 #1, slice 2).
    """
    scored = []
    for pcb in pcbs:
        r = score_placement_routability(pcb, **score_kwargs)
        r["score_sort"] = r["score"] if r.get("ok") else float("inf")
        scored.append(r)
    return sorted(scored, key=lambda r: r["score_sort"])


# --- slice 2: oracle-as-selector over placer candidates ---------------------

# Density scales to sweep (× the base spacing knobs), tightest first. The
# spacing knobs (decoupler proximity + intra/inter-cluster gaps) are what move
# a generic placement's density; rel_anchor_gap alone is a weak lever on
# role-less specs (measured neutral on BQ). The oracle picks the scale whose
# placement actually routes best — typically a sweet spot, not the extreme:
# too tight boxes pads in, too loose lengthens/crosses nets.
DEFAULT_DENSITY_SCALES = (0.5, 1.0, 2.0, 4.0)


def density_sweep_configs(scales=DEFAULT_DENSITY_SCALES, base=None):
    """Candidate ``(label, BoardPlacerConfig)`` over a placement-density axis.

    Each config scales the base spacing knobs — ``decoupler_proximity_mm``,
    ``cluster_gap_mm``, ``inter_cluster_gap_mm`` (and ``rel_anchor_gap_mm``, the
    datasheet cap-hug knob) — by one factor. ``base`` supplies every other
    setting; None ⇒ placer defaults. The oracle then selects the density that
    routes best.
    """
    from dataclasses import replace

    from .board_placer import BoardPlacerConfig
    base = base or BoardPlacerConfig()
    return [(f"x{s}", replace(
        base,
        decoupler_proximity_mm=base.decoupler_proximity_mm * s,
        cluster_gap_mm=base.cluster_gap_mm * s,
        inter_cluster_gap_mm=base.inter_cluster_gap_mm * s,
        rel_anchor_gap_mm=base.rel_anchor_gap_mm * s,
    )) for s in scales]


def select_placement_by_routability(
    spec: dict,
    configs: Optional[list] = None,
    *,
    out_dir: Path | str,
    project_name: str = "cand",
    route_nets: Optional[list[str]] = None,
    score_kwargs: Optional[dict] = None,
) -> dict:
    """Place ``spec`` under each candidate config, score each placement with the
    KRT oracle, and return the most-routable one.

    **Oracle-as-selector** — the architecture slice 2 needs: the placer's fast
    in-memory proxy explores *within* each config (its many-eval hill-climb is
    untouched); the expensive (~0.6 s) KRT oracle arbitrates only *between* the
    handful of finished candidates. Total cost = ``len(configs)`` placements +
    routes, which stays seconds, not the hours a per-move oracle would take.

    ``configs`` is a list of ``(label, BoardPlacerConfig)``; defaults to
    :func:`density_sweep_configs` (a cap-hug-gap sweep — the datasheet-density
    axis). Each candidate is emitted PCB-only via ``build_pcb`` (no schematic,
    no kicad-cli) into ``out_dir``.

    Returns::

        {
          "ok": bool, "available": bool,
          "best": {label, config, pcb, score, placement_bound, failed, ...} | None,
          "ranking": [ {label, ...score dict...}, ... ],  # best-first
        }

    Ties (equal score — e.g. several gaps all route clean) break toward the
    EARLIER config, so a tightest-first sweep yields the densest routable
    placement. Degrades gracefully: if KRT is unavailable the ranking entries
    carry ``available:False`` and ``best`` is None (caller keeps its default
    placement) rather than raising.
    """
    from ..pcb_writer import build_pcb  # lazy: avoid import cycle at module load

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if configs is None:
        configs = density_sweep_configs()
    score_kwargs = dict(score_kwargs or {})
    if route_nets is not None:
        score_kwargs["route_nets"] = route_nets

    ranking = []
    for idx, (label, cfg) in enumerate(configs):
        entry = {"label": label, "rank_index": idx}
        try:
            pcb = out_dir / f"{project_name}_{label}.kicad_pcb"
            build_pcb(spec, pcb, place_board=True, placer=cfg)
            entry.update(score_placement_routability(pcb, **score_kwargs))
            entry["config"] = cfg
        except Exception as exc:  # a bad candidate must not abort the sweep
            entry.update({"ok": False, "available": True,
                          "reason": f"{type(exc).__name__}: {exc}"})
        # tie-break toward earlier (tighter) configs via rank_index
        entry["score_sort"] = (entry["score"], idx) if entry.get("ok") \
            else (float("inf"), idx)
        ranking.append(entry)

    ranking.sort(key=lambda e: e["score_sort"])
    available = any(e.get("available") for e in ranking)
    best = ranking[0] if ranking and ranking[0].get("ok") else None
    return {"ok": best is not None, "available": available,
            "best": best, "ranking": ranking}


# --- slice 3: bounded local SEARCH over the density×seed knob space ----------


def _scale_seed_configs(pairs, base=None):
    """``[(scale, seed)]`` → ``[(label, BoardPlacerConfig)]``.

    Same density scaling as :func:`density_sweep_configs` (the spacing knobs),
    plus the placer's RNG ``refine_seed`` as a second axis. The label encodes
    both so identical (scale, seed) pairs collapse to one cache key.
    """
    from dataclasses import replace

    from .board_placer import BoardPlacerConfig
    base = base or BoardPlacerConfig()
    out = []
    for scale, seed in pairs:
        out.append((f"x{scale}_s{seed}", replace(
            base,
            decoupler_proximity_mm=base.decoupler_proximity_mm * scale,
            cluster_gap_mm=base.cluster_gap_mm * scale,
            inter_cluster_gap_mm=base.inter_cluster_gap_mm * scale,
            rel_anchor_gap_mm=base.rel_anchor_gap_mm * scale,
            refine_seed=int(seed),
        )))
    return out


def search_placement_routability(
    spec: dict,
    *,
    base=None,
    out_dir: Path | str,
    route_nets: Optional[list[str]] = None,
    scales=DEFAULT_DENSITY_SCALES,
    seeds=(0,),
    max_evals: int = 24,
    project_name: str = "search",
    score_kwargs: Optional[dict] = None,
) -> dict:
    """Bounded greedy local search over the (density-scale, refine-seed) knob
    space, scored by the KRT routability oracle (lower = more routable).

    This is the search the oracle-as-selector was built to power: rather than a
    fixed discrete sweep, it (1) runs an initial :func:`density_sweep_configs`
    pass over ``scales`` × the *base* seed (``seeds[0]``) to find a promising
    density, then (2) locally REFINES around the winning scale on a finer grid
    (geometric-mean neighbours toward the adjacent sweep points) and (3) tries
    the alternate ``seeds`` at the winning scale. Every candidate is emitted
    PCB-only and oracle-scored exactly as :func:`select_placement_by_routability`
    does — no emit logic is duplicated; both phases call it. The global best is
    kept across all phases.

    The whole thing is bounded by ``max_evals`` oracle calls (each ~1 s): the
    initial sweep consumes ``len(scales)`` of the budget, refinement + seed
    trials split the remainder. Candidates already evaluated (same scale+seed)
    are never re-scored, so the budget buys distinct placements.

    Returns::

        {
          "ok": bool, "available": bool,
          "best": {label, config, pcb, score, scale, seed, ...} | None,
          "evaluated": [ {label, scale, seed, ...score dict...}, ... ],  # eval order
          "n_evals": int,        # distinct oracle calls actually spent
        }

    Ties break toward TIGHTER/EARLIER (smaller scale, then earlier eval), so the
    densest equally-routable placement wins — same convention as the sweep.
    Degrades gracefully: KRT absent ⇒ ``best`` is None, ``ok`` False, never
    raises. The contract guarantees the returned best is never worse than the
    plain ``density_sweep_configs`` best: that sweep is run first and its winner
    seeds the search, and a strictly-better candidate only replaces it.
    """
    score_kwargs = dict(score_kwargs or {})
    if route_nets is not None:
        score_kwargs["route_nets"] = route_nets

    scales = list(scales)
    seeds = list(seeds)
    base_seed = seeds[0] if seeds else 0
    max_evals = max(1, int(max_evals))

    # evaluated cache keyed by (scale, seed) → score entry; sort key picks best.
    evaluated: list[dict] = []
    seen: set[tuple[float, int]] = set()

    def _key(e):
        # tighter (smaller scale) then earlier eval index wins ties on score.
        sort_score = e["score"] if e.get("ok") else float("inf")
        return (sort_score, e["scale"], e["eval_index"])

    def _eval_pairs(pairs) -> bool:
        """Emit+score each unseen (scale, seed); record; respect max_evals.

        Returns True while budget remains for more candidates.
        """
        for scale, seed in pairs:
            ck = (float(scale), int(seed))
            if ck in seen:
                continue
            if len(evaluated) >= max_evals:
                return False
            seen.add(ck)
            cfgs = _scale_seed_configs([(scale, seed)], base=base)
            label = cfgs[0][0]
            sub = select_placement_by_routability(
                spec, cfgs, out_dir=out_dir, project_name=project_name,
                score_kwargs=score_kwargs)
            entry = dict(sub["ranking"][0])  # single candidate
            entry["scale"] = float(scale)
            entry["seed"] = int(seed)
            entry["eval_index"] = len(evaluated)
            entry.pop("score_sort", None)
            entry.pop("rank_index", None)
            evaluated.append(entry)
        return len(evaluated) < max_evals

    # Phase 1 — initial density sweep at the base seed (seeds the search).
    budget_left = _eval_pairs([(s, base_seed) for s in scales])

    def _best():
        ok = [e for e in evaluated if e.get("ok")]
        return min(ok, key=_key) if ok else None

    best = _best()

    # Phase 2 — refine scale locally around the winning density (finer grid:
    # geometric-mean neighbours toward each adjacent sweep point).
    if best is not None and budget_left:
        ordered = sorted(scales)
        ws = best["scale"]
        i = ordered.index(ws) if ws in ordered else None
        neighbours = []
        if i is not None:
            if i > 0:
                neighbours.append((ordered[i - 1] * ws) ** 0.5)  # toward tighter
            if i < len(ordered) - 1:
                neighbours.append((ordered[i + 1] * ws) ** 0.5)  # toward looser
        # round to a stable grid so labels/cache keys don't drift on float noise
        neighbours = [round(n, 4) for n in neighbours]
        budget_left = _eval_pairs([(n, base_seed) for n in neighbours])
        best = _best()

    # Phase 3 — try alternate seeds at the (refined) winning scale.
    if best is not None and budget_left and len(seeds) > 1:
        ws = best["scale"]
        budget_left = _eval_pairs([(ws, sd) for sd in seeds[1:]])
        best = _best()

    available = any(e.get("available") for e in evaluated)
    if best is not None:
        best = dict(best)
    return {"ok": best is not None, "available": available,
            "best": best, "evaluated": evaluated, "n_evals": len(evaluated)}
