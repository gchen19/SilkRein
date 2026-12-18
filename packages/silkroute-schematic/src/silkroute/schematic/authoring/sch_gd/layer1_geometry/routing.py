"""Orthogonal routing (migration Step 7) — pluggable, bend-minimal first.

Router decision (Open Q 5): build the bend-minimal router now, but behind a
strategy interface so we can A/B it against the simpler L-router on real designs
— we need to experiment, not commit blind.

Two strategies share one candidate generator + obstacle-clear test (the latter
reuses the Step-3 ``cross_cluster.segment_enters_bbox_interior``, so "does this
wire cross a body" has ONE definition across the whole codebase):

  - ``LRouter``     — return the FIRST candidate (HV, then VH, then detours) that
                      clears all obstacles. Cheap; mimics the existing
                      ``sch/routing.py`` behavior.
  - ``BendMinRouter`` — return the clear candidate with the FEWEST bends (then
                      shortest). This is the "bend-minimal" choice; for the small
                      per-net subgraphs a schematic actually routes, picking the
                      min-bend orthogonal path is the practical realization of
                      Tamassia's bend objective. (A full global TSM min-cost-flow
                      orthogonalization can slot in later as a third strategy —
                      the interface is the point.)

Both are diagnostics-instrumented: each route records its bend count, length, and
whether it found a clean path (a route that couldn't clear obstacles shows up in
``diag.anomalies()``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Protocol, runtime_checkable

from ...sch.cross_cluster import segment_enters_bbox_interior
from .. import work_bound
from .._util import (
    _near_pt,
    _on_seg,
    _segs_cross,
    _segs_overlap_collinear,
    _snap_grid,
)
from ..diagnostics import Diagnostics
from ..ir import Geometry, LabelGlyph, NetGraph, PowerSym, WireSeg

# Phase 2: power-rail grouping + connectivity-repair moved here from glue.py.
# Their leaf helpers come from sch_gd/_util.py (the one-directional import rule);
# the lane-pairing primitive _decap_anchored_groups lives in layer2_templates/comb
# and is imported LAZILY inside _rail_power_net to avoid a comb<->routing cycle.
from . import repair_route
from .ship_grid import _twinned, _vets_ship_variants  # noqa: F401  (wire_cleanup's imports)

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]


@dataclass
class Route:
    """A routed polyline (endpoints included) plus its quality metrics."""

    points: list[_XY]
    bends: int
    length: float
    clear: bool


@runtime_checkable
class Router(Protocol):
    name: str

    def route(
        self,
        a: _XY,
        b: _XY,
        obstacles: list[_BBox],
        *,
        diag: Optional[Diagnostics] = None,
        subject: str = "",
    ) -> Route:
        ...


# --- shared candidate generation + evaluation -------------------------------

def _candidates(a: _XY, b: _XY) -> list[list[_XY]]:
    """Orthogonal route candidates between ``a`` and ``b``, cheapest shape first."""
    cands: list[list[_XY]] = []
    collinear = abs(a[0] - b[0]) < 1e-9 or abs(a[1] - b[1]) < 1e-9
    if collinear:
        cands.append([a, b])  # 0 bends
    else:
        cands.append([a, (b[0], a[1]), b])  # HV (1 bend)
        cands.append([a, (a[0], b[1]), b])  # VH (1 bend)
    # 2-bend detours via mid / offset channels (clear a single body).
    mx = (a[0] + b[0]) / 2.0
    my = (a[1] + b[1]) / 2.0
    for cx in (mx, a[0] + 15.0, a[0] - 15.0, b[0] + 15.0, b[0] - 15.0):
        cands.append([a, (cx, a[1]), (cx, b[1]), b])
    for cy in (my, a[1] + 15.0, a[1] - 15.0, b[1] + 15.0, b[1] - 15.0):
        cands.append([a, (a[0], cy), (b[0], cy), b])
    return cands


def _bends(points: list[_XY]) -> int:
    if len(points) < 3:
        return 0
    n = 0
    for i in range(1, len(points) - 1):
        h1 = abs(points[i][1] - points[i - 1][1]) < 1e-9
        h2 = abs(points[i + 1][1] - points[i][1]) < 1e-9
        if h1 != h2:
            n += 1
    return n


def _length(points: list[_XY]) -> float:
    return sum(
        math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1])
        for i in range(len(points) - 1)
    )


def _is_clear(points: list[_XY], obstacles: list[_BBox]) -> bool:
    for i in range(len(points) - 1):
        for bb in obstacles:
            if segment_enters_bbox_interior(points[i], points[i + 1], bb):
                return False
    return True


def _route_of(points: list[_XY], obstacles: list[_BBox]) -> Route:
    return Route(points=points, bends=_bends(points), length=_length(points),
                 clear=_is_clear(points, obstacles))


def _record(diag, subject, router_name, r: Route) -> None:
    if diag is None:
        return
    diag.record(
        component="routing",
        subject=subject,
        decision=f"{r.bends}bend",
        rule=router_name,
        rationale=f"{r.bends} bends, {r.length:.1f}mm, "
                  f"{'clear' if r.clear else 'OVERLAPS'}",
        features={"bends": r.bends, "length": round(r.length, 2), "clear": r.clear},
        # An unclear route is a fragile/failed decision → surfaces in anomalies().
        margins=({} if r.clear else {"obstacle_clear": (0.0, 1.0)}),
    )


# --- strategies -------------------------------------------------------------

class LRouter:
    """First-clear: cheapest-shape candidate that avoids all obstacles."""

    name = "lroute"

    def route(self, a, b, obstacles, *, diag=None, subject=""):
        cands = _candidates(a, b)
        for pts in cands:
            r = _route_of(pts, obstacles)
            if r.clear:
                _record(diag, subject, self.name, r)
                return r
        # Nothing clear — best effort: cheapest shape.
        r = _route_of(cands[0], obstacles)
        _record(diag, subject, self.name, r)
        return r


class BendMinRouter:
    """Fewest bends among clear candidates (ties broken by length)."""

    name = "bendmin"

    def route(self, a, b, obstacles, *, diag=None, subject=""):
        routes = [_route_of(pts, obstacles) for pts in _candidates(a, b)]
        clear = [r for r in routes if r.clear]
        pool = clear if clear else routes
        best = min(pool, key=lambda r: (r.bends, r.length))
        _record(diag, subject, self.name, best)
        return best


_STRATEGIES: dict[str, Router] = {
    LRouter.name: LRouter(),
    BendMinRouter.name: BendMinRouter(),
}
DEFAULT_ROUTER = _STRATEGIES[BendMinRouter.name]


# --- inter-net crossing resolution (R2-3) -----------------------------------
#
# The per-net routers above are net-LOCAL: each net is routed against body /
# foreign-pin obstacles, but NOT against the other nets' already-chosen wires.
# Two nets can therefore pick Manhattan elbows whose segments cross at an
# interior point — a different-net wire crossing (SOFT inter_net_wire_crossing
# in the production scorer; the gold references have ZERO). The crossing is
# real KiCad-valid geometry (no junction → no short), just visually busy, so we
# can safely flip one net's elbow to remove it WITHOUT touching endpoints/ERC.
#
# This pass is scorer-faithful: it detects crossings with the SAME axis-aligned
# interior-cross test the production scorer uses, and only accepts a reroute
# that (a) still clears that hop's body/pin obstacles AND (b) strictly lowers
# the GLOBAL inter-net crossing count (so it can't trade one crossing for
# another). Endpoints are never moved, so ERC connectivity is preserved. The
# full boundary_score re-score downstream is the final gate.

_CROSS_TOL = 0.1


def _seg_is_h(a: _XY, b: _XY) -> bool:
    return abs(a[1] - b[1]) < _CROSS_TOL


def _seg_is_v(a: _XY, b: _XY) -> bool:
    return abs(a[0] - b[0]) < _CROSS_TOL


def _segments_cross_interior(a0: _XY, a1: _XY, b0: _XY, b1: _XY) -> bool:
    """Mirror of ``boundary_score._axis_aligned_segments_cross_interior``:
    True iff one H + one V segment cross at a point STRICTLY interior to both.
    Shared endpoints (junctions) and collinear overlaps are NOT crossings."""
    tol = _CROSS_TOL
    if _seg_is_h(a0, a1) and _seg_is_h(b0, b1):
        return False
    if _seg_is_v(a0, a1) and _seg_is_v(b0, b1):
        return False
    if not (_seg_is_h(a0, a1) or _seg_is_v(a0, a1)):
        return False
    if not (_seg_is_h(b0, b1) or _seg_is_v(b0, b1)):
        return False
    if _seg_is_v(a0, a1):
        a0, a1, b0, b1 = b0, b1, a0, a1
    y_h = a0[1]
    x_v = b0[0]
    ax_lo, ax_hi = sorted((a0[0], a1[0]))
    by_lo, by_hi = sorted((b0[1], b1[1]))
    cx, cy = x_v, y_h
    if not (ax_lo + tol < cx < ax_hi - tol):
        return False
    if not (by_lo + tol < cy < by_hi - tol):
        return False
    return True


def _polyline_segments(points: list[_XY]):
    for i in range(len(points) - 1):
        yield points[i], points[i + 1]


def _shares_endpoint(a0: _XY, a1: _XY, b0: _XY, b1: _XY) -> bool:
    pa = {(round(a0[0], 3), round(a0[1], 3)), (round(a1[0], 3), round(a1[1], 3))}
    pb = {(round(b0[0], 3), round(b0[1], 3)), (round(b1[0], 3), round(b1[1], 3))}
    return bool(pa & pb)


def _crossings_between(pl_a: list[_XY], pl_b: list[_XY]) -> int:
    """Count interior crossings between two polylines."""
    n = 0
    for a0, a1 in _polyline_segments(pl_a):
        for b0, b1 in _polyline_segments(pl_b):
            if _shares_endpoint(a0, a1, b0, b1):
                continue
            if _segments_cross_interior(a0, a1, b0, b1):
                n += 1
    return n


@dataclass
class _RoutedHop:
    """One pin-pair hop of a net: its polyline + the net it belongs to + the
    obstacle list its own route must keep clear of.

    ``strict_obstacles`` (optional) is the same set but with each foreign pin's
    TIP keepout widened to its full DRAWN STUB (``pin_stub_keepout``). A hop whose
    route is NOT clear of these rakes a foreign pin-stub band (wire_over_pin_stub);
    ``resolve_pin_stub_rakes`` reroutes it against this set to push the trunk beyond
    the pin tips. ``None`` ⇒ no rake post-pass for this hop."""

    net: str
    points: list[_XY]
    obstacles: list[_BBox]
    strict_obstacles: Optional[list[_BBox]] = None


def _total_inter_net_crossings(hops: list["_RoutedHop"]) -> int:
    total = 0
    for i in range(len(hops)):
        for j in range(i + 1, len(hops)):
            if hops[i].net == hops[j].net:
                continue
            total += _crossings_between(hops[i].points, hops[j].points)
    return total


@work_bound.stage("crossing_reroute")
def resolve_inter_net_crossings(
    hops: list["_RoutedHop"],
    *,
    diag: Optional[Diagnostics] = None,
    max_passes: int = 6,
    score_fn=None,
) -> tuple[list["_RoutedHop"], int, int]:
    """Greedily flip elbows to remove different-net wire crossings.

    For each still-crossing pair, try every alternate orthogonal candidate for
    ONE of the two hops (then the other). A candidate must always still clear
    that hop's own obstacles (bodies + foreign-pin keepouts → no
    wire_through_body / wire_through_foreign_pin).

    The ACCEPT test depends on ``score_fn``:

    * ``score_fn`` provided — a callable ``(hops) -> lex_tuple`` that serializes
      the CURRENT hop geometry into the full schematic and runs the production
      ``boundary_score``. A flip is accepted iff the resulting lex tuple is
      strictly LOWER (Python tuple order = tier-strict lexicographic). This is
      the faithful gate: it can never raise lethal/HARD and never trades a
      crossing for an equal-or-worse soft/cosmetic (e.g. wire_over_pin_text or
      a sub-threshold graze the geometry-only test can't see).
    * ``score_fn`` None — fall back to the geometry-only proxy: accept iff the
      GLOBAL inter-net crossing count strictly drops. Used by unit tests that
      have no serializer/catalog.

    Endpoints are never touched, so ERC connectivity is preserved. Returns
    ``(hops, before_crossings, after_crossings)``.
    """
    before = _total_inter_net_crossings(hops)
    if before == 0:
        return hops, 0, 0

    use_score = score_fn is not None
    # Baseline metric we're trying to beat (lex tuple if scored, else crossings).
    current_metric = score_fn(hops) if use_score else before

    def _try_reroute_hop(idx: int) -> bool:
        nonlocal current_metric
        hop = hops[idx]
        a, b = hop.points[0], hop.points[-1]
        # SR-249 guard: a flip must never land this hop on a DIFFERENT-net track
        # (collinear overlap = net merge at the netlister). The scored path
        # rejects such a flip anyway (lethal tier rises), but the geometry-only
        # fallback would trade a crossing for a short without this.
        foreign = [(s0, s1, h.net) for h in hops if h.net != hop.net
                   for s0, s1 in _polyline_segments(h.points)]
        for cand in _candidates(a, b):
            if cand == hop.points:
                continue
            r = _route_of(cand, hop.obstacles)
            if not r.clear:
                continue
            if segments_touch_foreign(cand, foreign, net=hop.net):
                continue
            if not work_bound.take("crossing_reroute"):
                return False
            saved = hop.points
            hop.points = cand
            if use_score:
                cand_metric = score_fn(hops)
                # Strict lex improvement AND cosmetic non-increasing. The lex
                # gate alone would accept a soft↓/cosmetic↑ trade (lex still
                # lower), but trading an inter_net_wire_crossing for a
                # sub-threshold graze is net-neutral readability churn — and on
                # protected targets it can breach a cosmetic budget. Require the
                # cosmetic tier to hold so only genuine, clean uncrossings land.
                accept = (cand_metric < current_metric
                          and cand_metric[3] <= current_metric[3])
            else:
                cand_metric = _total_inter_net_crossings(hops)
                accept = cand_metric < current_metric
            if accept:
                if diag is not None:
                    diag.record(
                        component="routing", subject=hop.net,
                        decision="reroute_uncross", rule="inter_net_crossing",
                        rationale=f"elbow flip accepted: {current_metric}->{cand_metric}",
                        features={"before": str(current_metric), "after": str(cand_metric)},
                    )
                current_metric = cand_metric
                return True
            hop.points = saved
        return False

    for _ in range(max_passes):
        if _total_inter_net_crossings(hops) == 0:
            break
        progressed = False
        for i in range(len(hops)):
            for j in range(i + 1, len(hops)):
                if hops[i].net == hops[j].net:
                    continue
                if _crossings_between(hops[i].points, hops[j].points) == 0:
                    continue
                if _try_reroute_hop(i) or _try_reroute_hop(j):
                    progressed = True
                    break
            if progressed:
                break
        if not progressed:
            break

    after = _total_inter_net_crossings(hops)
    return hops, before, after


def _hop_rakes(hop: "_RoutedHop") -> bool:
    """True if this hop's route is NOT clear of its ``strict_obstacles`` (the
    foreign pin-STUB bands) — i.e. it rakes a pin-stub. ``strict_obstacles`` None
    ⇒ never (the hop opted out of the rake pass)."""
    return (hop.strict_obstacles is not None
            and not _is_clear(hop.points, hop.strict_obstacles))


@work_bound.stage("crossing_reroute")
def resolve_pin_stub_rakes(
    hops: list["_RoutedHop"],
    *,
    router: Router,
    diag: Optional[Diagnostics] = None,
    score_fn=None,
) -> tuple[list["_RoutedHop"], int, int]:
    """Reroute each hop that RAKES a foreign pin-stub band so its trunk runs beyond
    the pin tips instead of through the stub band (wire_over_pin_stub — the dense
    single-edge IC column). For each raking hop, re-route its endpoints against the
    hop's ``strict_obstacles`` (foreign STUB keepouts, own-net pins already excluded),
    which forces the router past the tips. A reroute is accepted iff it BOTH strictly
    lowers the FAITHFUL rake count AND does not raise the lexicographic tuple — so it
    only lands when it removes a real rake the scorer sees, and the coarse strict-
    obstacle pre-filter (``_hop_rakes`` is an AABB test that may over-flag a hop merely
    grazing the band) can NEVER cause byte churn on a rake-free build: that build's
    faithful rake count can't drop, so every candidate is rejected and the geometry is
    byte-identical. ``score_fn`` MUST score with wire_over_pin_stub ON and return
    ``(lex_tuple, rake_count)``. Returns ``(hops, before, after)`` faithful rake counts.
    Without ``score_fn`` (unit tests), uses the coarse ``_hop_rakes`` count for both."""
    if not any(_hop_rakes(h) for h in hops):
        return hops, 0, 0
    use_score = score_fn is not None
    if use_score:
        cur_lex, before = score_fn(hops)
    else:
        before = sum(1 for h in hops if _hop_rakes(h))
        cur_lex = None
    current_rake = before
    for hop in hops:
        if hop.strict_obstacles is None or not _hop_rakes(hop):
            continue
        a, b = hop.points[0], hop.points[-1]
        r = router.route(a, b, hop.strict_obstacles, diag=diag, subject=hop.net)
        cand = [(round(p[0], 4), round(p[1], 4)) for p in r.points]
        if cand == hop.points or not r.clear:
            continue                       # no beyond-tip route exists → leave it
        if not work_bound.take("crossing_reroute"):
            break
        saved = hop.points
        hop.points = cand
        if use_score:
            cand_lex, cand_rake = score_fn(hops)
            accept = cand_rake < current_rake and cand_lex <= cur_lex
        else:
            cand_rake = sum(1 for h in hops if _hop_rakes(h))
            cand_lex, accept = None, cand_rake < current_rake
        if accept:
            if diag is not None:
                diag.record(component="routing", subject=hop.net,
                            decision="reroute_unrake", rule="wire_over_pin_stub",
                            rationale=f"trunk pushed beyond pin tips: rakes "
                                      f"{current_rake}->{cand_rake}")
            current_rake = cand_rake
            cur_lex = cand_lex if use_score else None
        else:
            hop.points = saved
    after = (score_fn(hops)[1] if use_score
             else sum(1 for h in hops if _hop_rakes(h)))
    return hops, before, after


# --- SR-249: different-net track sharing (net-merge at the netlister) ----------
#
# The per-net routers are net-LOCAL (see R2-3 above), so two nets between the
# same two pin columns generate IDENTICAL channel candidates (the ``_candidates``
# offsets are endpoint-relative: mid, ±15) and lay their runs on ONE shared
# track. Unlike an interior X-crossing, a TOUCH is not merely visual: measured
# against kicad-cli 10.0.0 (scratchpad ground-truth probe, 2026-07-14), the
# netlister FUSES two different-net wires when they share an exact vertex, when
# one lies collinear FULLY INSIDE the other's span, or when a junction dot sits
# on the touch point — interf_u shipped 173→171 nets exactly this way (SR-249:
# end-to-end elbow runs stacked on the x=201.93 track). Partial collinear
# overlap and junction-less perpendicular T-touches do NOT fuse today, but both
# read as a bonded connection (the LETHAL ``inter_net_wire_overlap`` class) and
# sit one hygiene-pass split away from becoming a real merge — banned alike.
# Emit-time contract: a hop's snapped polyline must have NO point-contact with a
# DIFFERENT-net segment (shared vertex, vertex-on-interior either direction, or
# collinear overlap; proper X-crossings stay allowed — SOFT, resolver-handled).
# An offending hop is rerouted with channel candidates nudged in grid-pitch
# steps onto the next free track; a hop that cannot get a free track
# label-falls-back (a label can't short).

_TRACK_PITCH_MM = 2.54
_TOUCH_TOL = 1e-3


def _seg_touches(p: _XY, q: _XY, fa: _XY, fb: _XY) -> bool:
    """Point-contact between two axis-aligned segments: collinear overlap,
    shared vertex, or a vertex of one on the other (interior included).
    A proper interior X-crossing is NOT a touch."""
    if _segs_overlap_collinear(p, q, fa, fb):
        return True
    for v in (p, q):
        if _on_seg(v, fa, fb, tol=_TOUCH_TOL):
            return True
    for v in (fa, fb):
        if _on_seg(v, p, q, tol=_TOUCH_TOL):
            return True
    return False


def segments_touch_foreign(points: list[_XY], foreign_segs, *, net=None) -> bool:
    """True if any segment of ``points`` touches (see :func:`_seg_touches`) a
    segment tagged with a DIFFERENT net in ``foreign_segs`` (``[(a, b, net),
    ...]``)."""
    for p, q in _polyline_segments(points):
        for fa, fb, fnet in foreign_segs:
            if net is not None and fnet == net:
                continue
            if _seg_touches(p, q, fa, fb):
                return True
    return False


def route_off_foreign_tracks(a: _XY, b: _XY, obstacles, foreign_segs, net, *,
                             snap=None, diag=None, subject="", max_nudge=8,
                             keep_endpoints=False):
    """Bend-min CLEAR candidate whose snapped polyline does NOT collinear-overlap
    any different-net segment. Beyond the standard candidates, the channel
    candidates are nudged ±k grid pitches off the midline so parallel nets fan
    onto adjacent free tracks instead of stacking on one. Returns the snapped
    point list, or ``None`` when no clear overlap-free route exists (the caller
    label-falls-back — connectivity by name, never a short).

    ``keep_endpoints``: the returned polyline keeps ``a``/``b`` at their RAW
    coordinates (pin / anchor positions — snapping an endpoint un-anchors the
    wire from its pin). Each interior vertex takes its endpoint-derived
    coordinate back from the raw endpoint so every segment stays axis-aligned
    when the endpoint is off-grid (else the endpoint-adjacent leg emits a
    DIAGONAL); channel-derived coordinates keep their snap. The foreign-touch
    check runs on the polyline as returned — check what you emit."""
    snap = snap or (lambda v: v)
    cands = list(_candidates(a, b))
    mx = (a[0] + b[0]) / 2.0
    my = (a[1] + b[1]) / 2.0
    for k in range(1, max_nudge + 1):
        for s in (1.0, -1.0):
            d = k * _TRACK_PITCH_MM * s
            cands.append([a, (mx + d, a[1]), (mx + d, b[1]), b])
            cands.append([a, (a[0], my + d), (b[0], my + d), b])
    best_key, best_pts = None, None
    for pts in cands:
        r = _route_of(pts, obstacles)
        if not r.clear:
            continue
        spts = [(snap(p[0]), snap(p[1])) for p in r.points]
        if keep_endpoints:
            raw = r.points
            spts[0], spts[-1] = raw[0], raw[-1]
            for i, e in ((1, 0), (len(spts) - 2, len(spts) - 1)):
                if 0 < i < len(spts) - 1:
                    x, y = spts[i]
                    if raw[i][0] == raw[e][0]:
                        x = raw[e][0]
                    if raw[i][1] == raw[e][1]:
                        y = raw[e][1]
                    spts[i] = (x, y)
        if segments_touch_foreign(spts, foreign_segs, net=net):
            continue
        key = (_bends(spts), _length(spts))
        if best_key is None or key < best_key:
            best_key, best_pts = key, spts
    if best_pts is not None and diag is not None:
        diag.record(component="routing", subject=subject or str(net),
                    decision="nudge_off_track", rule="inter_net_wire_overlap",
                    rationale=f"rerouted off a shared different-net track: "
                              f"{_bends(best_pts)} bends, {_length(best_pts):.1f}mm")
    return best_pts


def make_router(strategy: str = "bendmin") -> Router:
    """Get a router by name (``"lroute"`` | ``"bendmin"`` | ``"maze"``). The selection point
    for experiments."""
    if strategy == "maze" and strategy not in _STRATEGIES:  # SR-1636: opt-in, own module
        from .maze_router import MazeRouter
        _STRATEGIES[strategy] = MazeRouter()
    try:
        return _STRATEGIES[strategy]
    except KeyError:
        raise ValueError(
            f"unknown router strategy {strategy!r}; have {sorted(_STRATEGIES)}"
        ) from None


# --- adapter ----------------------------------------------------------------

def route_nets(
    graph: NetGraph,
    geometry: Geometry,
    *,
    router: Router = DEFAULT_ROUTER,
    net_pins: Optional[dict[str, list[_XY]]] = None,
    obstacles: Optional[list[_BBox]] = None,
    diag: Optional[Diagnostics] = None,
) -> Geometry:
    """Route the WIRE-classified nets and append their segments to ``geometry``.

    ``net_pins`` maps a net name to its pin world-coords (≥2). For a 2-pin net
    the router connects the pair; for >2 it chains consecutive pins (a simple
    spanning path — a proper Steiner/MST is a later refinement).

    TODO(step8-glue): without ``net_pins`` this raises, because extracting pin
    world-coords needs the placement + symbol catalog the pipeline supplies. The
    per-net router cores above are the tested deliverable; this is the wiring.
    """
    if net_pins is None:
        raise NotImplementedError(
            "route_nets needs net_pins (pin world-coords); the catalog-driven "
            "extraction is pipeline glue — Step 8"
        )
    obstacles = obstacles or []
    out = Geometry(
        part_poses=dict(geometry.part_poses),
        wires=list(geometry.wires),
        labels=list(geometry.labels),
        power_symbols=list(geometry.power_symbols),
        sheet=geometry.sheet,
    )
    for name, pins in net_pins.items():
        for i in range(len(pins) - 1):
            r = router.route(pins[i], pins[i + 1], obstacles, diag=diag, subject=name)
            for j in range(len(r.points) - 1):
                out.wires.append(WireSeg(a=r.points[j], b=r.points[j + 1], net=name))
    return out


# --- Phase 2: power-rail grouping + connectivity repair (moved from glue.py) -
# Half-size of the keepout box placed around each foreign pin tip during routing,
# so wires steer off foreign pin lines (avoids wire_through_foreign_pin shorts).
# 1.0 mm < the 2.54 mm pin pitch, so it blocks raking without sealing channels.
_PIN_KEEPOUT_MM = 1.0
# Drawn length of a pin lead (tip -> body root). The keepout must span the whole
# STUB, not just the tip: a vertical trunk routed at the body-edge/root line clears
# a tip-only box yet rakes the full stub (the dense single-edge IC column —
# wire_over_pin_stub). Covering tip..root forces trunks strictly beyond the tips.
_PIN_STUB_LEN_MM = 2.54


def pin_stub_keepout(tip, outward, *, margin=_PIN_KEEPOUT_MM, stub_len=_PIN_STUB_LEN_MM):
    """Keepout bbox spanning a foreign pin's DRAWN STUB (tip→root), inflated by
    ``margin`` along/perpendicular. ``outward`` is the axis-unit vector body→tip
    (``glue.pin_outward``); the root is ``tip - outward*stub_len``. The perpendicular
    half stays = ``margin`` (< the 2.54 mm pitch) so inter-pin channels are NOT
    sealed; the along-stub span is what newly blocks a root-line trunk."""
    ox, oy = outward
    rx, ry = tip[0] - ox * stub_len, tip[1] - oy * stub_len   # body-end (root)
    ax, ay = tip[0] + ox * margin, tip[1] + oy * margin        # margin beyond tip
    xs, ys = (ax, rx), (ay, ry)
    if ox != 0.0:    # horizontal stub → inflate perpendicular in y
        return (min(xs), min(ys) - margin, max(xs), max(ys) + margin)
    return (min(xs) - margin, min(ys), max(xs) + margin, max(ys))  # vertical stub


# --- power-rail grouping ----------------------------------------------------
_RAIL_MERGE_MM = 18.0   # power-net pins within this distance form one rail group
# Pin-reach margin: grow a foreign multi-pin IC body by this much to model its
# pin/pin-name BAND as an obstacle for the cap↔cap rail decision (so a rail can't
# snake along the chip's pin column). ~2 grid steps clears the stub band + names.
_PIN_BAND_MM = 2.54
_TIP_EPS = 1e-6       # SR-2013: the band stops this far short of the tip line


def _cluster_local(items: list, thresh: float) -> list[list]:
    """Single-linkage cluster ``items`` (each ``(ref, pad, xy)``) by xy distance.
    Deterministic (union-find over input order)."""
    n = len(items)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if math.hypot(items[i][2][0] - items[j][2][0],
                          items[i][2][1] - items[j][2][1]) <= thresh:
                parent[find(i)] = find(j)
    groups: dict[int, list] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(items[i])
    return list(groups.values())


def _drop_written_duplicate_vertices(pts: list) -> list:
    """SR-2104: drop a polyline vertex that WRITES (``%.4f``) the same as its
    predecessor, so no zero-length wire is cut from the pair. The two ends are
    kept exact (they are a pin / anchor coordinate); an interior vertex is the
    one dropped. The repair route spliced a raw endpoint onto a snapped vertex
    one ULP away (opamp_summing NINV)."""
    def w(p):
        return (f"{p[0]:.4f}", f"{p[1]:.4f}")
    out = [pts[0]]
    for i, p in enumerate(pts[1:], start=1):
        if w(p) != w(out[-1]):
            out.append(p)
        elif i == len(pts) - 1 and len(out) > 1:
            out[-1] = p  # keep the exact END; drop the interior twin
    return out


def _repair_floating_pins(
    circuit, geometry: Geometry, pin_xy, router: Router, *,
    ref_bboxes: dict, pin_tips: dict, avoid_foreign_pins: bool,
    net_render: dict, small_2pin: frozenset = frozenset(),
    pin_outward=None,
    diag: Optional[Diagnostics] = None,
    stub_rule: bool = True,
    report: dict | None = None,
) -> int:
    """Safety net: guarantee no net-member pin is left electrically floating
    (ERC ``pin_not_connected``). Some upstream actors leave a pin in a different
    physical component than the rest of its net — the oscillator template's rotated
    geometry routes AROUND the crystal (Y1 placed, never wired), and a wire-hygiene
    reroute can collapse a 3-pin net to its endpoints (dropping the middle pin,
    dual_ldo C1). Neither shows in the boundary score (a floating pin is an absence
    of geometry, not an overlap), so the gate can't see it.

    Build a union-find over the emitted geometry's physical connectivity (wire
    segments + power-symbol stubs), then for each net join any member that sits in
    a separate component to the net's largest component by routing a clean wire to
    the nearest network point (a wire endpoint, so KiCad's junction pass ties it
    in). Routes avoid foreign bodies + foreign pins, so the repair can't short.

    SR-271 touch ban: a repair route additionally must not POINT-TOUCH a
    DIFFERENT-net wire or power stub (shared vertex / vertex-on-interior /
    collinear overlap — the netlister-fuse classes plus their near-misses; see
    the SR-249 section above). The old "connectivity wins" fallback could thread
    a repair wire through another net's elbow vertex; the serializer's junction
    pass then bonds them — kit's crystal⊕VDDPLL 278→277 net merge. Foreignness
    is resolved through :class:`foreign_wire.WireNetResolver` (template wires
    carry qualified internal names like ``"XTAL:U1"``; string compare would ban
    a repair from touching its OWN template geometry), with the target anchor
    component always exempt. When NO clear touch-free route exists the stray is
    connected BY NAME instead (a net label at the pin — ERC-clean and
    netlist-exact; a label can't short), never force-wired."""
    K = lambda p: (round(p[0], 3), round(p[1], 3))  # noqa: E731
    parent: dict = {}
    coord: dict = {}

    def find(x):
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    def add(p):
        k = K(p)
        if k not in coord:
            coord[k] = p
            parent.setdefault(k, k)
        return k

    for w in geometry.wires:
        union(add(w.a), add(w.b))
    for ps in geometry.power_symbols:
        chain = [ps.at] + list(ps.stub) + ([ps.sym_at] if ps.sym_at is not None else [])
        for a, b in zip(chain, chain[1:]):
            union(add(a), add(b))
    segs = [(w.a, w.b) for w in geometry.wires]
    # Pins connected BY NAME (a power symbol or a net label at the pin) are not
    # floating and must NOT be wire-joined to each other — that is how power nets
    # connect (every VDD/GND pin on its own symbol), and wiring two power-symbol
    # pins together shorts power_output↔power_output (mcu pin_to_pin).
    named_pts = [ps.at for ps in geometry.power_symbols] + [l.at for l in geometry.labels]

    # SR-271: net identity for the touch ban. Template wires carry qualified
    # internal names ("XTAL:U1"); resolve them to spec-net identity through the
    # shared coincidence resolver. Wires appended DURING this pass always carry
    # the spec net name, so they resolve via the direct branch.
    from .foreign_wire import WireNetResolver
    spec_net_names = {n.name for n in circuit.nets}
    _pin_net = {(r, pad): n.name for n in circuit.nets for r, pad in n.nodes}
    _resolver = WireNetResolver(geometry, pin_net=_pin_net, pin_tips=pin_tips)

    def _wire_ident(w):
        return w.net if w.net in spec_net_names else _resolver.net_of_wire(w)

    def comp(p):
        k = K(p)
        if k in coord:
            return find(k)
        for a, b in segs:                       # a pin tapping a wire mid-span
            if _on_seg(p, a, b):
                union(add(p), K(a))
                return find(K(p))
        return None

    def join_coincident(members):
        # SR-2152: KiCad bonds two pins whose tips COINCIDE — no wire needed
        # (SR-2133 taught ``verification/netlist.py`` the same). Without this,
        # each abutting pin came back from ``comp`` as None, both read as
        # floating, and one was "repaired" onto the other (a [p, p] route) —
        # or, on a net with a wired member too, each was routed to the anchor
        # separately. Make the shared tip a network node (same ``K``
        # quantisation), tied to a wire it taps mid-span exactly as ``comp``
        # would tie either pin alone.
        by_tip: dict = {}
        for _r, _pad, p in members:
            by_tip.setdefault(K(p), []).append(p)
        for k, pts in by_tip.items():
            if len(pts) < 2 or k in coord:
                continue
            add(pts[0])
            for a, b in segs:
                if _on_seg(pts[0], a, b):
                    union(k, K(a))
                    break

    repaired = 0
    for net in circuit.nets:
        # Only geometric nets (drawn as wires / a template motif) rely on wire
        # connectivity. Label- and power-rendered nets connect BY NAME — the
        # union-find can't see that, so it would falsely "repair" them and rake the
        # board. They're already ERC-connected; leave them alone.
        if net_render.get(net.name) not in ("wire", "template"):
            continue
        members = [(r, pad, pin_xy(r, pad)) for r, pad in net.nodes]
        members = [(r, pad, p) for r, pad, p in members if p is not None]
        if len(members) < 2:
            continue
        join_coincident(members)
        groups: dict = {}
        for r, pad, p in members:
            if any(_near_pt(p, np) for np in named_pts):
                continue                        # connected by name (power sym / label)
            groups.setdefault(comp(p), []).append(p)
        if not groups:
            continue                            # every member name-connected (power net)
        # #131: a component joins the net's name only if it carries it.
        # Looked up, not added: a label point must not become a repair target.
        named_comps = list(dict.fromkeys(
            find(K(q)) if K(q) in coord else
            next((find(K(a)) for a, b in segs if _on_seg(q, a, b)), None)
            for q in ([ps.at for ps in geometry.power_symbols if ps.net == net.name]
                      + [lb.at for lb in geometry.labels if lb.net == net.name])))
        named_comps = [c for c in named_comps if c is not None]
        anchor, stray_comps, rescued = repair_route.pick_anchor(groups, named_comps)
        if anchor is None and None not in groups:
            continue                            # single wire component — fully connected
        if anchor is None:                      # no wire component: anchor the first stray
            first = groups[None][0]
            anchor = find(add(first))
            groups[None] = groups[None][1:]
        anchor_pts = [coord[k] for k in coord if find(k) == anchor]
        member_refs = {r for r, _, _ in members}
        # Own-body-aware repair (Task C): a SMALL same-net 2-pin part (cap) whose
        # pin tips extend well clear of its body is added back as an obstacle — just
        # like the main net router (see ``small_2pin`` there). Otherwise the repair
        # route to a stray member's nearest network point (e.g. dual_ldo C1 → C2's
        # VIN_5V pin) threads that cap's tiny body to reach its far pin: the HV and
        # VH elbows tie on (bends, length) and the HV-first candidate wins, drawing
        # the wire straight through the body (a scorer-DEMOTED structural_pin_label
        # cosmetic the gate can't see, but a visible defect). With the body an
        # obstacle the router prefers the body-clear VH elbow (approach the pin from
        # its outward side); connectivity still wins via the fall-back if no clean
        # route exists. SR-2101: the LARGE multi-pin members' bodies are obstacles
        # too (``bodies``) — leaving them out let a repair cut through the part it
        # was repairing toward; ``repair_route`` owns that choice.
        obstacles = [bb for r, bb in ref_bboxes.items()
                     if r not in member_refs or r in small_2pin]
        bodies = repair_route.member_bodies(member_refs, ref_bboxes, small_2pin)
        stub_keepouts, stub_segs = [], []
        if avoid_foreign_pins:
            own = {(r, pad) for r, pad, _ in members}
            obstacles += [(xy[0] - _PIN_KEEPOUT_MM, xy[1] - _PIN_KEEPOUT_MM,
                           xy[0] + _PIN_KEEPOUT_MM, xy[1] + _PIN_KEEPOUT_MM)
                          for key, xy in pin_tips.items() if key not in own]
            if pin_outward is not None and bodies:
                stub_keepouts = repair_route.foreign_stub_keepouts(
                    pin_tips, own, pin_outward, ref_bboxes)
                stub_segs = repair_route.foreign_stub_segments(
                    pin_tips, own, pin_outward, ref_bboxes)
        # Connect one representative of each non-anchor wire component + EVERY
        # truly-floating member (comp None) to the anchor network.
        strays = [groups[c][0] for c in stray_comps]
        strays += list(groups.get(None, []))
        existing = [(w.a, w.b) for w in geometry.wires]
        foreign_wires = [(w.a, w.b) for w in geometry.wires if _wire_ident(w) != net.name]
        stray_pin = {K(p): (r, pad) for r, pad, p in members}
        joined = labeled = 0
        for m in strays:
            # SR-271: a candidate must be obstacle-CLEAR and must not point-touch
            # a different-net wire/stub on its SNAPPED polyline (the serializer
            # snaps the final emit — a raw near-miss can land ON a foreign
            # vertex). The anchor component and same-net wires are exempt (the
            # route TERMINATES on the anchor by construction). Among admissible
            # candidates, prefer one that also neither crosses nor runs
            # collinear-over ANY existing wire (same-net churn included).
            anchor_keys = {k for k in coord if find(k) == anchor}
            foreign_segs = []
            for w in geometry.wires:
                if K(w.a) in anchor_keys or K(w.b) in anchor_keys:
                    continue
                ident = _wire_ident(w)
                if ident == net.name:
                    continue
                foreign_segs.append((w.a, w.b, ident))
            for ps in geometry.power_symbols:
                if ps.net == net.name:
                    continue
                chain = [ps.at] + list(ps.stub) + ([ps.sym_at] if ps.sym_at is not None else [])
                foreign_segs += [(a, b, ps.net) for a, b in zip(chain, chain[1:])]
            best = repair_route.choose_repair_route(
                m, repair_route.open_nodes(anchor_pts, geometry.wires, geometry.power_symbols,
                                           pin_tips) if rescued else anchor_pts,
                obstacles, bodies=bodies, stub_keepouts=stub_keepouts, stub_segs=stub_segs,
                stub_rule=stub_rule, report=report,
                foreign_segs=foreign_segs, foreign_wires=foreign_wires,
                existing=existing, net_name=net.name, diag=diag)
            if best is None:
                # No clear touch-free wire exists → connect BY NAME (a label
                # can't short). Oriented outward when the stray is a known pin.
                # BOTH sides need the name: a pure-wire anchor component carries
                # no label, so KiCad auto-names it (Net-(C1-Pad1)) and a label
                # on the stray alone would NOT join it (kit U301.128 shipped as
                # a singleton exactly this way). Drop a second label on an
                # anchor point unless the anchor already carries the net name.
                rot = 0.0
                rp = stray_pin.get(K(m))
                if rp is not None and pin_outward is not None:
                    from ..occupancy import rotation_for_label_outward
                    rot = float(rotation_for_label_outward(pin_outward(*rp)))
                lab = LabelGlyph(at=m, net=net.name, rotation=rot)
                geometry.labels.append(lab)
                named_pts.append(m)
                anchor_named = any(
                    K(l.at) in anchor_keys and l.net == net.name
                    for l in geometry.labels
                ) or any(
                    K(ps.at) in anchor_keys and ps.net == net.name
                    for ps in geometry.power_symbols
                )
                if not anchor_named:
                    apt = min(anchor_pts,
                              key=lambda t: abs(t[0] - m[0]) + abs(t[1] - m[1]))
                    alab = LabelGlyph(at=apt, net=net.name, rotation=0.0)
                    geometry.labels.append(alab)
                    named_pts.append(apt)
                labeled += 1
                if diag is not None:
                    diag.record(
                        component="connectivity", subject=net.name,
                        decision="label", rule="repair_label_fallback",
                        rationale="no clear touch-free repair route → net label "
                                  "at the stray pin (a wire would merge nets)",
                    )
                continue
            pts, tgt = best
            pts = _drop_written_duplicate_vertices(pts)  # SR-2104
            for j in range(len(pts) - 1):
                geometry.wires.append(WireSeg(a=pts[j], b=pts[j + 1], net=net.name))
            existing += list(zip(pts, pts[1:]))
            for pt in pts:
                union(add(pt), K(tgt))
            anchor = find(K(tgt))
            anchor_pts = [coord[k] for k in list(coord) if find(k) == anchor]
            joined += 1
            repaired += 1
        if (joined or labeled) and diag is not None:
            diag.record(component="connectivity", subject=net.name, decision="repaired",
                        rule="floating_pin",
                        rationale=f"joined {joined} stray pin(s)"
                                  + (f", labeled {labeled}" if labeled else ""))
    return repaired


def _own_net_attachment_points(geometry, wired: set, ident_of, key) -> dict[str, set]:
    """Per wired net, every coordinate that already CONNECTS a member pin: a
    wire endpoint, a same-net label anchor, a same-net power glyph (either
    frame). ``split_wires_at_own_pin_tips`` leaves a tip on one of these alone."""
    attached: dict[str, set] = {}
    for w in geometry.wires:
        ident = ident_of(w)
        if ident in wired:
            attached.setdefault(ident, set()).update((key(w.a), key(w.b)))
    for lab in geometry.labels:
        if lab.net in wired:
            attached.setdefault(lab.net, set()).add(key(lab.at))
    for ps in geometry.power_symbols:
        if ps.net in wired:
            s = attached.setdefault(ps.net, set())
            s.add(key(ps.at))
            if ps.sym_at is not None:
                s.add(key(ps.sym_at))
    return attached


def split_wires_at_own_pin_tips(
    geometry: Geometry, circuit, *, pin_tips: dict, net_render: dict,
    diag: Diagnostics | None = None,
) -> int:
    """SR-1125 terminal OPEN gate: a pin tip on a wire's INTERIOR is NOT connected.

    KiCad bonds a pin to a wire only where the pin's connection point meets a
    wire ENDPOINT (or a junction dot) — a wire drawn straight OVER a pin tip
    passes it by. MEASURED, not assumed: it is the same truth-table row the
    SR-271 fuse model records for C1 coloring (``test_perpendicular_T_without_
    junction_does_not_fuse``), and it is what orphaned interf_u's crystal load
    cap — the template's ``Net-(U9-P/A3)`` wire runs (60.96,127)→(76.2,127)
    straight across C2.1's tip at (73.66,127), and kicad-cli emits C2.1 as a
    1-pin net. Nothing upstream can see it: the wire IS there, on the RIGHT
    net, visually touching the pin, and ``_repair_floating_pins`` models a
    mid-span tap as connected, so its safety net never fires.

    The repair is the smallest one that exists: SPLIT the wire at the tip, so
    the tip becomes a shared endpoint of two collinear same-net segments — a
    real connection, no junction dot required, no routing churn and no new
    geometry. Runs as a terminal actor (after every wire producer and hygiene
    pass, before the fuse gate) so nothing downstream can merge the split away.
    No interior tap ⇒ no split ⇒ byte-identical by construction. Returns the
    number of splits made."""
    from .foreign_wire import WireNetResolver

    def _K(pt) -> tuple:
        return (round(pt[0], 2), round(pt[1], 2))

    spec_names = {n.name for n in circuit.nets}
    pin_net = {(r, pad): n.name for n in circuit.nets for r, pad in n.nodes}
    # Only nets whose connectivity is CARRIED by wires: a label/power-rendered
    # net connects by name and its members are not expected to sit on a wire.
    wired = {n for n in spec_names if net_render.get(n) in ("wire", "template")}
    if not wired:
        return 0
    tips_by_net: dict[str, list] = {}
    for key, xy in pin_tips.items():
        net = pin_net.get(key)
        if net in wired:
            tips_by_net.setdefault(net, []).append((key, xy))
    if not tips_by_net:
        return 0

    # Cheap net-blind pre-scan: unless SOME tip lies strictly interior to SOME
    # wire there is nothing to do, and the identity resolver (the only real cost
    # here) is never built. This is the byte-identical path every clean board
    # takes.
    _all_tips = [xy for _k, xy in pin_tips.items()]
    if not any(_on_seg(xy, w.a, w.b) and not _near_pt(xy, w.a)
               and not _near_pt(xy, w.b)
               for w in geometry.wires for xy in _all_tips):
        return 0

    resolver = WireNetResolver(geometry, pin_net=pin_net, pin_tips=pin_tips)

    def _ident(w) -> str:
        return w.net if w.net in spec_names else resolver.net_of_wire(w)

    # Own-net CONNECTION points: a tip sitting on one of these is already
    # attached (a wire END bonds a pin; so does a same-net label or power
    # glyph). Only a tip that touches NOTHING but a wire's interior is the
    # SR-1125 open — opamp_summing's Rin2.2 is an endpoint of one NINV wire AND
    # interior to a second, redundant NINV wire, and splitting there would
    # churn a golden for a pin that was never floating.
    attached = _own_net_attachment_points(geometry, wired, _ident, _K)

    splits = 0
    out: list[WireSeg] = []
    for w in geometry.wires:
        net = _ident(w)
        cuts = []
        for key, xy in tips_by_net.get(net, ()):  # own-net member pins only
            if not _on_seg(xy, w.a, w.b):
                continue
            if _near_pt(xy, w.a) or _near_pt(xy, w.b):
                continue                       # already an endpoint — connected
            if _K(xy) in attached.get(net, ()):
                continue                       # attached elsewhere on its net
            cuts.append((math.hypot(xy[0] - w.a[0], xy[1] - w.a[1]), xy, key))
        if not cuts:
            out.append(w)
            continue
        cuts.sort(key=lambda c: c[0])
        prev = w.a
        for _d, xy, key in cuts:
            out.append(WireSeg(a=prev, b=xy, net=w.net))
            prev = xy
            splits += 1
            if diag is not None:
                diag.record(
                    component="connectivity", subject=f"{key[0]}.{key[1]}",
                    decision="wire_split", rule="interior_pin_tap",
                    rationale=f"net {net} ran over the tip at {xy} without an "
                              f"endpoint — wire {w.a}->{w.b} split there so the "
                              f"pin actually connects")
        out.append(WireSeg(a=prev, b=w.b, net=w.net))
    if splits:
        geometry.wires[:] = out
    return splits


def _rail_rides_pin_band(routes, grp, ref_bboxes, pin_count, snap,
                         pin_keepout) -> bool:
    """SR-408: does any NON-TERMINAL rail segment SNAKE along a >=3-pin part's
    pin band — ride inside the band (body bbox grown by ``_PIN_BAND_MM``, and
    out to the part's pin tips where its pins are longer than that, SR-2013)
    across >= 2 of that part's pin rows?

    A rail may APPROACH a dense part's pin — the terminal segment that ends at
    that part's own pin tip inevitably enters the band, and a short non-terminal
    elbow crossing a SINGLE pin row is a normal corner (diff_pair_mirror /
    qspi_flash_bootsel: vetoing those measured-harmful — the per-pin fallback
    perturbed the registry's coupled_mirror / decap_power_hop guard dims and
    flipped their production selection). The multi-row ride is the snake this
    rejects: on ``signal_bus_crossing`` the U1(GND)↔Cmcu.2 rail dropped its
    riser at the cap-pad x, INSIDE the mirrored connector's pin-name column,
    raking Pin_5..Pin_8's text across FOUR pin rows (the SR-408 defect; the
    router only models pin TIPS, so it reported clear). Vetoing it falls
    through to per-pin glyphs — the gold layout (a local GND glyph at the pin,
    a glyph on the cap), same fallback the cap↔cap ``both_small``
    band-obstacle uses.

    Per-segment exemption is keyed to the part the segment TERMINATES on
    (endpoint == that part's grouped pin tip), so a cap-side riser gets no
    exemption from the IC's band. Pin rows come from ``pin_keepout`` (the
    caller's tip-keepout map, keyed ``(ref, pad) -> tip bbox``); with no pin
    info (``avoid_foreign_pins`` off) the rail is never vetoed — the legacy
    behaviour."""
    band_of = {
        r: (bb[0] - _PIN_BAND_MM, bb[1] - _PIN_BAND_MM,
            bb[2] + _PIN_BAND_MM, bb[3] + _PIN_BAND_MM)
        for r, bb in ref_bboxes.items() if pin_count.get(r, 0) >= 3
    }
    if not band_of or not pin_keepout:
        return False
    tips_of: dict = {}
    for (r, _pad), kbb in pin_keepout.items():
        if r in band_of:
            tips_of.setdefault(r, []).append(
                ((kbb[0] + kbb[2]) / 2.0, (kbb[1] + kbb[3]) / 2.0))
    # SR-2013: the band must reach the part's pin TIPS. ``_PIN_BAND_MM`` is two
    # grid steps, the stub length of an IC symbol; a ``Connector_Generic`` pin
    # is 3.81 mm, so the grid line one step inside its tip column sat exactly ON
    # the band's edge and the strict test below called it outside. rs485_node:
    # the +5V rail J2.2 -> L1.1 turned down at L1's x, 1.27 mm inside the 2x3
    # header's tips, through the stubs of J2.4 and J2.6 — 2 LETHAL
    # wire_over_pin_stub, the build refused. The tip line itself stays outside:
    # the router's tip keepouts own it, and a rail arriving ALONG it is the
    # correct one. ``_TIP_EPS`` makes that hold against float noise — a tip at
    # 138.42999999999998 put a rail snapped to 138.43 "inside" by 2e-14 and
    # vetoed a clean rail (crystal_load_caps, the ``decap_anchor`` candidate).
    for r, tl in tips_of.items():
        bb = band_of[r]
        band_of[r] = (min(bb[0], min(t[0] for t in tl) + _TIP_EPS),
                      min(bb[1], min(t[1] for t in tl) + _TIP_EPS),
                      max(bb[2], max(t[0] for t in tl) - _TIP_EPS),
                      max(bb[3], max(t[1] for t in tl) - _TIP_EPS))
    tips = [((snap(xy[0]), snap(xy[1])), r) for r, _pad, xy in grp]

    def _tip_ref(pt):
        for txy, r in tips:
            if abs(pt[0] - txy[0]) < 1e-6 and abs(pt[1] - txy[1]) < 1e-6:
                return r
        return None

    for rt in routes:
        spts = [(snap(p[0]), snap(p[1])) for p in rt.points]
        for j in range(len(spts) - 1):
            a, b = spts[j], spts[j + 1]
            sx0, sx1 = sorted((a[0], b[0]))
            sy0, sy1 = sorted((a[1], b[1]))
            touch = {_tip_ref(a), _tip_ref(b)} - {None}
            vertical = abs(a[0] - b[0]) < 1e-6
            for r, bb in band_of.items():
                if r in touch:
                    continue        # terminal approach to THIS part's own pin
                if not (sx0 < bb[2] and bb[0] < sx1
                        and sy0 < bb[3] and bb[1] < sy1):
                    continue
                # Inside the band: a SNAKE crosses >= 2 of the part's pin rows
                # along its run axis; a single-row elbow corner is normal.
                rows = sum(
                    1 for tx, ty in tips_of.get(r, ())
                    if (sy0 - 0.3 < ty < sy1 + 0.3 if vertical
                        else sx0 - 0.3 < tx < sx1 + 0.3))
                if rows >= 2:
                    return True
    return False


def _rail_meets_posed_wire(rail_segs, geometry, net_name) -> tuple | None:
    """SR-1970: the first ``(rail_seg, wire)`` pair where a candidate power rail
    would CROSS, run collinear ON, or T-touch a wire of another net that a spec
    ``draw`` pose owns (``geometry.posed_nets``, SR-1855); ``None`` when the rail
    is clear of every one — always, on a sheet with no ``draw`` chains.

    ``Router.route``'s ``clear`` is measured against BODIES and foreign pin TIPS
    only — drawn wires are not in its obstacle set — so a "clear" rail can be laid
    straight across a wire that was routed before the power pass ran. For a wire
    the router drew that is repaired downstream: ``resolve_wire_crossings``
    reroutes the SIGNAL run around the rail. It skips two kinds of net, power
    nets and posed nets, so a rail across a posed wire is the one crossing no
    later pass can take back: it ships as the sheet's ``inter_net_wire_crossing``
    (lethal). A collinear run or a T-touch would be worse — it bonds the nets."""
    posed = getattr(geometry, "posed_nets", None)
    if not posed:
        return None
    for a, b in rail_segs:
        for w in geometry.wires:
            if w.net == net_name or w.net not in posed:
                continue
            if (_segs_cross(a, b, w.a, w.b)
                    or _segs_overlap_collinear(a, b, w.a, w.b)
                    or _on_seg(a, w.a, w.b) or _on_seg(b, w.a, w.b)
                    or _on_seg(w.a, a, b) or _on_seg(w.b, a, b)):
                return (a, b), w
    return None


def _rail_power_net(net, power_pins, geometry, pwr_pin_owner, pin_count,
                    pin_outward, router, ref_bboxes, pin_keepout, diag,
                    keep_obstacle_refs=frozenset(),
                    decap_power_hop: bool = False,
                    decap_refs=frozenset(),
                    lane_pairing: bool = False) -> None:
    """Power-rail routing: group a power net's pins by locality; for each group
    of ≥2 pins route a short rail connecting them and place ONE symbol at the
    most-OPEN pin (fewest-pin part, e.g. a cap rather than the dense IC) — like
    the hand-wired references. Singletons / unroutable groups fall back to a
    symbol per pin (connect by name). Distant groups of the same net each get
    their own rail+symbol (same power lib → same net by name).

    ``keep_obstacle_refs``: member refs whose body STAYS an obstacle even though
    the net owns it — small 2-terminal parts (caps/resistors). Their pin tips are
    outside the tiny body, so the rail should approach from outside instead of
    cutting THROUGH the part (the crystal_rotated Cvcc wire_through_own_body)."""
    member = {n[0] for n in net.nodes}
    own_pins = {(r, pad) for r, pad in net.nodes}
    obstacles = [bb for r, bb in ref_bboxes.items()
                 if r not in member or r in keep_obstacle_refs]
    obstacles += [kbb for key, kbb in pin_keepout.items() if key not in own_pins]

    def _add_symbol(r: str, pad: str, xy: _XY) -> None:
        ps = PowerSym(at=xy, net=net.name, outward=pin_outward(r, pad))
        pwr_pin_owner[id(ps)] = (r, pad)
        geometry.power_symbols.append(ps)

    # Comb S1 (opt-in): lane-ordered (planar) pin↔decap pairing instead of single-
    # linkage distance clustering, so a decap-bank IC's rails nest like a comb (no
    # crossings). Falls back to clustering when there is no bank.
    # Phase 2: _decap_anchored_groups lives in layer2_templates/comb; import it
    # here (not at module top) to keep comb<->routing one-directional.
    from ..layer2_templates.comb import _decap_anchored_groups
    from .rail_decision import direct_run_is_clear
    _rail_groups = (_decap_anchored_groups(power_pins, pin_count, decap_refs)
                    if lane_pairing and decap_refs
                    else _cluster_local(power_pins, _RAIL_MERGE_MM))
    for group in _rail_groups:
        band_vetoed = False
        # Rail only a clean 2-pin pair on DISTINCT parts (the cap↔consumer case
        # behind the visible LDO crowding). Railing 3+ pins or a multi-pin IC's
        # own pin-column weaves through intervening foreign pins and bridges nets
        # (GND/VCC short) — those stay per-pin symbols (keepout-placed, no short).
        if len(group) == 2 and group[0][0] != group[1][0]:
            grp = sorted(group, key=lambda g: (g[2][0], g[2][1]))  # chain order
            pts = [g[2] for g in grp]
            # A cap↔cap pair (BOTH members small 2-terminal passives, i.e. in
            # ``keep_obstacle_refs``) sits on the same chip side, so a rail joining
            # them must snake along the IC's pin column. The router doesn't model
            # the foreign pin-NAME band as an obstacle (only foreign pin TIPS are
            # in ``obstacles``), so it draws that snake flush against the dense IC
            # body edge, RAKING the whole pin-name column (the bq25622 GND rail
            # over ILIM/TS_BIAS/TS/QON/BAT/SYS). For that decision ONLY, add each
            # foreign (≠ either cap) multi-pin IC's PIN BAND — the body grown by a
            # pin-reach margin — to the obstacle set, so a column-raking route
            # reports NOT clear and falls through to per-pin GND symbols (the gold
            # layout: a local ground glyph on each cap, never a snake). A genuine
            # cap↔IC rail (one member is the IC) is unaffected — it terminates at
            # the IC pin, and an open-space cap↔passive rail (opamp R1↔C2) still
            # rails because its route never enters a chip's pin band.
            both_small = (grp[0][0] in keep_obstacle_refs
                          and grp[1][0] in keep_obstacle_refs)
            route_obstacles = obstacles
            if both_small:
                grp_refs = {grp[0][0], grp[1][0]}
                route_obstacles = obstacles + [
                    (bb[0] - _PIN_BAND_MM, bb[1] - _PIN_BAND_MM,
                     bb[2] + _PIN_BAND_MM, bb[3] + _PIN_BAND_MM)
                    for r, bb in ref_bboxes.items()
                    if r not in grp_refs and pin_count.get(r, 0) >= 3
                ]
            if lane_pairing:
                # S3 channel separation: route this net's rail AROUND the OTHER power
                # net's already-routed rails (thin-bbox obstacles), so VDD and GND get
                # SEPARATE lanes instead of overlapping spines in one channel (the
                # inter_net_wire_overlap S1 leaves). The first net routed is free; the
                # second routes around it. A rail that can't clear falls back to a
                # per-pin glyph (no overlap), so this can only trade an overlap for a
                # glyph, never bridge nets.
                _lhw = 0.3
                route_obstacles = route_obstacles + [
                    (min(w.a[0], w.b[0]) - _lhw, min(w.a[1], w.b[1]) - _lhw,
                     max(w.a[0], w.b[0]) + _lhw, max(w.a[1], w.b[1]) + _lhw)
                    for w in geometry.wires if w.net != net.name
                ] + [
                    # member multi-pin IC bodies stay keepouts (pin tip is on the body
                    # edge, so the rail still terminates) — else routing AROUND the
                    # foreign rail pushes this net's spine THROUGH the chip body
                    # (mcu's 4 wire_through_body). Mirrors decap_power_hop's hop_obstacles.
                    bb for r2, bb in ref_bboxes.items()
                    if r2 in member and r2 not in keep_obstacle_refs
                    and pin_count.get(r2, 0) >= 3]
            routes = [router.route(pts[i], pts[i + 1], route_obstacles, diag=diag,
                                   subject=net.name) for i in range(len(pts) - 1)]
            # SR-408: even a "clear" route can snake INSIDE a dense part's pin-name
            # column (the router models pin TIPS only, and a cap placed under the
            # pin field puts the L-corner mid-band). Such a rail rakes the whole
            # pin-text column when drawn; reject it and fall through to per-pin
            # glyphs instead (the gold layout for a connector's power pin).
            clear = all(rt.clear for rt in routes)
            rail_segs = [
                ((_snap_grid(rt.points[j][0]), _snap_grid(rt.points[j][1])),
                 (_snap_grid(rt.points[j + 1][0]), _snap_grid(rt.points[j + 1][1])))
                for rt in routes for j in range(len(rt.points) - 1)] if clear else []
            if clear and _rail_rides_pin_band(routes, grp, ref_bboxes, pin_count,
                                              _snap_grid, pin_keepout):
                band_vetoed = True
                if diag is not None:
                    diag.record(component="power_rail", subject=net.name,
                                decision="per_pin", rule="rail_rides_pin_band",
                                rationale="rail's non-terminal segment rides a "
                                          ">=3-pin part's pin band → "
                                          "per-pin glyphs, never a pin-column snake")
            elif (clear and len(pts) == 2
                  and not direct_run_is_clear(pts[0], pts[1], route_obstacles)):
                # SR-2352: a rail that loops round a body is not the cap↔pin link it
                # stands for; per-pin glyphs read as the same net, shorter. SR-2999:
                # decided on the pins and obstacles, not on the drawn run's length.
                band_vetoed = True
                if diag is not None:
                    diag.record(component="power_rail", subject=net.name,
                                decision="per_pin", rule="no_direct_rail",
                                rationale="a body stands between the pins → "
                                          "per-pin glyphs")
            elif clear and (hit := _rail_meets_posed_wire(
                    rail_segs, geometry, net.name)) is not None:
                # SR-1970: ``clear`` knows bodies and pin tips, not WIRES, and nothing
                # downstream reroutes either a rail or a posed wire. A rail that
                # would cross (or lie on / touch) one is not a rail — fall through
                # to per-pin glyphs, the fallback an unroutable pair takes. afe4ch:
                # the last of four identical posed op-amp rows was the only one
                # whose GND pair was a clean 2-pin group (rows 1-3 also cluster the
                # NEXT row's diode pin → 3 pins → per-pin), so it alone got a rail,
                # drawn across the caller's posed feedback leg.
                if diag is not None:
                    diag.record(component="power_rail", subject=net.name,
                                decision="per_pin", rule="rail_meets_posed_wire",
                                rationale=f"rail {hit[0][0]}->{hit[0][1]} would meet "
                                          f"posed net {hit[1].net}'s wire {hit[1].a}->"
                                          f"{hit[1].b} → per-pin glyphs")
            elif clear:
                for a, b in rail_segs:
                    geometry.wires.append(WireSeg(a=a, b=b, net=net.name))
                anchor = min(grp, key=lambda g: (pin_count.get(g[0], 99), g[0], g[1]))
                _add_symbol(*anchor)
                if diag is not None:
                    diag.record(component="power_rail", subject=net.name,
                                decision="railed", rule="rail_group",
                                rationale=f"{len(grp)} pins → 1 rail + 1 symbol @ {anchor[0]}")
                continue
        # Local-power-hop (Finding C, opt-in): wire each decoupling cap's pad in this
        # group to the NEAREST same-net multi-pin IC power pin with a short clean
        # wire, instead of a floating per-cap glyph. The IC pins keep their feeder
        # glyphs (ERC power_out driver); the cap reads as decoupling THAT pin (gold's
        # four_sided layout). Route-gated: a cap that can't be cleanly wired keeps its
        # glyph (no rake, no regression).
        hopped: set = set()
        # Ground nets never hop: the cap's two pads want the SAME column, so
        # hops are first-come-first-served against collinear overlap — whichever
        # net is processed first starves the other. Under the authored net order
        # the supply net came first and ground hops were the rejected ones (the
        # good outcome: supply pad direct-wired, ground pad keeps its idiomatic
        # GND glyph). Canonical alphabetical order processes GND first and
        # starved every supply hop (four_sided decap_glyph_only 0→4). Skipping
        # ground hops outright reproduces the authored outcome under ANY net
        # order — the supply side is what decap_glyph_only measures and what
        # reads as "this cap decouples THIS pin".
        _nu = (net.name or "").upper()
        _net_is_ground = (_nu in ("GND", "VSS", "AGND", "DGND", "GNDA", "GNDD",
                                  "PGND", "GNDPWR")
                          or _nu.startswith("GND") or _nu.endswith("_GND"))
        if decap_power_hop and decap_refs and not _net_is_ground:
            ic_pins = [(r, pad, xy) for (r, pad, xy) in group if pin_count.get(r, 0) >= 3]
            if ic_pins:
                # Route obstacles = the rail's (non-member bodies + foreign pin
                # keepouts) PLUS member multi-pin IC bodies, so a hop can't cut
                # THROUGH a chip; the target pin TIP is outside the body so it stays
                # reachable, and the cap starts at its pad outside its own tiny body.
                hop_obstacles = obstacles + [
                    bb for r2, bb in ref_bboxes.items()
                    if r2 in member and r2 not in keep_obstacle_refs
                    and pin_count.get(r2, 0) >= 3
                ]
                from .wire_hygiene import _collinear_overlap_len

                def _overlaps_any(cand_segs) -> bool:
                    # A hop must not lie collinear-on-top of an EXISTING wire (same
                    # OR different net): a same-net overlap is a redundant doubled
                    # wire, a different-net one is a legibility-short (Finding A). The
                    # cap's two pads stack the VCC and GND hops in one column unless
                    # the cap is oriented (sch-gd-orientation); reject those so the
                    # hop never creates an overlap (it then keeps its glyph instead).
                    for (ca, cb) in cand_segs:
                        for w in geometry.wires:
                            if _collinear_overlap_len((ca, cb), (w.a, w.b)) > 0.1:
                                return True
                    return False

                # Nearest IC pin first; assign each pin to at most ONE cap so two
                # caps don't double a wire onto the same pin.
                used_pins: set = set()
                cand_caps = sorted(
                    (g for g in group if g[0] in decap_refs),
                    key=lambda g: min(math.hypot(t[2][0] - g[2][0], t[2][1] - g[2][1])
                                      for t in ic_pins))
                for r, pad, xy in cand_caps:
                    avail = [t for t in ic_pins if (t[0], t[1]) not in used_pins] or ic_pins
                    tgt = min(avail, key=lambda t: math.hypot(
                        t[2][0] - xy[0], t[2][1] - xy[1]))
                    rt = router.route(xy, tgt[2], hop_obstacles, diag=diag,
                                      subject=net.name)
                    if not rt.clear:
                        continue
                    segs = [((_snap_grid(rt.points[j][0]), _snap_grid(rt.points[j][1])),
                             (_snap_grid(rt.points[j + 1][0]), _snap_grid(rt.points[j + 1][1])))
                            for j in range(len(rt.points) - 1)]
                    if _overlaps_any(segs):
                        continue   # would double/short an existing wire → keep glyph
                    for a, b in segs:
                        geometry.wires.append(WireSeg(a=a, b=b, net=net.name))
                    used_pins.add((tgt[0], tgt[1]))
                    # Feeder-consolidation: SUPPRESS the IC pin's glyph (not the cap's).
                    # The cap keeps its own glyph as the rail anchor and the hop wire
                    # feeds the IC pin, so the IC pin's outward glyph-stub — which would
                    # run collinear-on-top of the hop wire (the WIRE x STUB doubling
                    # dedup_collinear can't see, since stubs aren't geometry.wires) —
                    # is no longer emitted. The IC pin stays driven: IC pin -> hop ->
                    # cap pad -> cap glyph (global rail).
                    hopped.add((tgt[0], tgt[1]))
                    if diag is not None:
                        diag.record(component="power_rail", subject=net.name,
                                    decision="decap_hop", rule="local_power_hop",
                                    rationale=f"{r}.{pad} -> {tgt[0]}.{tgt[1]} "
                                              f"(wire; IC-pin glyph suppressed)")
        # Per-pin glyph for every pin NOT fed by a hop. A hopped-to IC pin is fed via
        # the cap's hop + the cap's kept glyph, so it needs none; but guard >=1 glyph
        # per group (ERC power_out driver) — if every pin was suppressed, restore one.
        deferred = None
        added = 0
        # SR-408: a band-vetoed group emits its per-pin glyphs MOST-OPEN pin first
        # (fewest-pin part — the cap), the same preference the rail anchor uses.
        # The net's coincident PWR_FLAG rides the FIRST emitted glyph of the net;
        # on the dense part's pin the flag diamond pokes into the neighbouring
        # signal rows (signal_bus_crossing: the U1.5 flag under the D3 run — a
        # wire_over_power_glyph overlay short that made the selector's guard
        # reject the whole coupled_mirror combo). On the cap it is clear. Scoped
        # to vetoed groups only, so every other group's glyph order — and its
        # deterministic UUID stream — is byte-identical.
        emit_order = (sorted(group, key=lambda g: (pin_count.get(g[0], 99), g[0], g[1]))
                      if band_vetoed else group)
        for r, pad, xy in emit_order:      # singleton / unroutable → per-pin symbol
            if (r, pad) in hopped:
                deferred = deferred or (r, pad, xy)
                continue
            _add_symbol(r, pad, xy)
            added += 1
        if added == 0 and deferred is not None:
            _add_symbol(*deferred)

