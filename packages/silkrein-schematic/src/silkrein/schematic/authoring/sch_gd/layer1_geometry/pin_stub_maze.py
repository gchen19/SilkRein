"""SR-2534 — route a run that STILL rakes a foreign pin stub round it with the maze.

The pin-stub passes of the wire-hygiene stage (``resolve_pin_stub_crossings``, with and
without the crossing trade) pick from a fan of shapes with at most two bends plus a
one-grid pin escape. Where a run's two ends sit either side of an IC whose pins face the
run, every shape in that fan crosses a stub and the passes return 0 with the rake in
place. Measured on solar_charger_full's ``sheet_p1`` (96 parts): ``Net-(L2-Pad2)``, L2.2
to U2.2, was routed straight through U2's body; ``reroute_dirty_hops`` took the first
shape clear of bodies and pin tips — the ``b.x + 15 mm`` channel, under U8 across the
U8.3 stub and up across the U8.4 stub — the 80-shape pin-stub fan held six body-clean
shapes, none with fewer than two rakes, and ``build_project`` refused the sheet
(``strict_wire_on_pin``). The lever selector and its rescue rungs do not run above the
30-part size gate, so nothing else was going to clear it.

This is the last rake actor, and it is not size-gated: for each signal run that still
crosses a foreign stub, ask the grid A* (:class:`~.maze_router.MazeRouter`) for a route
with every foreign pin's whole stub band — tip to body edge — boxed as an obstacle, and
take it when it is clean by the fan's own predicate, crosses fewer stubs than the run
does, and does not raise the run's stubs + wire crossings. The caller's ``accept`` then
judges the sheet on the scorer; a refused run is put back, one run at a time.

SR-3003 — where the maze has no such route, or the sheet's score refuses it, the run takes
the fan shape with the fewest stub crossings even if that ADDS wire crossings. The two
trade rules above it (the fan's ``allow_crossing_trade`` and the maze's) ask for rakes +
crossings to drop in total, as if the two cost the same; on the scorer both are gated
with, a rake is LETHAL and a crossing is SOFT. So a run with one rake that every other
shape pays one crossing to clear stayed on the pin, and ``strict_wire_on_pin`` refused
the sheet: round-6 ``daq_node``, SWCLK and SWDIO from two adjacent U1 pins to a header
pinned under U1, where the uncross pass (whose gate scores with the rake kind off) had
moved SWCLK off SWDIO and one grid step into U1's pin band, across U1.25. The sheet's
score judges this shape too, on the same rule plus one: HARD may not rise — a crossing
is all it may pay.

#1078 — the maze's own route is offered there too. solar_charger_full's ``Net-(J4-Pad2)``
ran beside J4 across two of its pins; the maze had a route on no pin for two crossings,
the total rule (2 against 2) turned it down, and no fan shape got off both pins. So the
paid step takes the maze route that only that rule refused and the fan shape, the one
with fewer stub crossings, then fewer wire crossings, first (the fan shape on a tie), and
the other if the score refuses it.

Two limits on it. It is not offered (``pay_crossings=False``) where the
``derake_uncross`` lever is on: that lever turns a net still raking at the end of the
pipeline into pin labels, which clears the rake for no crossing at all (tps546c25's
VDRV, which this shape would otherwise have kept as a wire for two). And, like the
SR-2124 member-body repair, only the SHIPPED build draws it (``defer_paid``): every other
build puts the shape back and counts it, so no selector candidate, rescue or lever A/B
frame moves (on tps65263 under ``label_outward_justify`` a later glyph actor answered
the rerouted SS2 differently and a lever floor test moved with it).

A sheet with no raking run is not touched and costs one geometric count: no route is
asked for and ``accept`` is never called.
"""
from __future__ import annotations

import copy
from collections import defaultdict
from collections.abc import Callable
from functools import partial

from .. import work_bound
from ..ir import Geometry, WireSeg
from .maze_router import MazeRouter
from .wire_cleanup import (
    _build_runs,
    _crossing_candidates,
    _crossings_of_segs,
    _pin_stub_seg,
    _polyline_clean,
    _power_stub_segments,
    _run_stub_crossings,
)

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]

_STUB_PAD_MM = 0.5     # half a grid step short of the neighbouring track
_TIP_PAD_MM = 0.4      # ``maze_obstacles``' box round a bare pin tip


def _segs_of(run: list[_XY]) -> list[tuple[_XY, _XY]]:
    return [(run[i], run[i + 1]) for i in range(len(run) - 1)]


def _stub_box(stub) -> _BBox:
    (ax, ay), (bx, by) = stub
    p = _STUB_PAD_MM
    return (min(ax, bx) - p, min(ay, by) - p, max(ax, bx) + p, max(ay, by) + p)


def _set_wires(geometry: Geometry, runs: list) -> None:
    geometry.wires[:] = [WireSeg(a=run[i], b=run[i + 1], net=net)
                         for net, run in runs for i in range(len(run) - 1)]


def _maze_candidate(router, run, stubs, bodies, foreign_tips, others, pin_outward, pin_tol):
    """``(cur_stub, cur_cross, best, paid)`` for one raking run: its own stub and crossing
    counts, the maze route that beats them — ``(points, stubs, crossings)`` or ``None`` —
    and the one that crosses fewer stubs but does not lower the total (#1078), or ``None``."""
    cur_stub = _run_stub_crossings(_segs_of(run), stubs)
    cur_cross = _crossings_of_segs(_segs_of(run), others)
    obstacles = [*bodies, *(_stub_box(st) for _xy, st in stubs),
                 *((x - _TIP_PAD_MM, y - _TIP_PAD_MM, x + _TIP_PAD_MM, y + _TIP_PAD_MM)
                   for x, y in foreign_tips)]
    ledger = [(p, q, "\x00foreign") for p, q in others]
    a, b = run[0], run[-1]
    esc_a = (pin_outward or {}).get((round(a[0], 3), round(a[1], 3)))
    esc_b = (pin_outward or {}).get((round(b[0], 3), round(b[1], 3)))
    best = paid = None
    for ea, eb in dict.fromkeys(((esc_a, esc_b), (None, None))):
        try:
            r = router.route(a, b, obstacles, foreign_segs=ledger, net="\x00self",
                             esc_a=ea, esc_b=eb)
        except Exception:  # an unroutable window is "no better route", not a failure
            continue
        # A*'s cells are grid multiples; the ends stay the pin tips, to the bit.
        cand = [a, *((round(x, 3), round(y, 3)) for x, y in r.points[1:-1]), b]
        if cand == run or not _polyline_clean(cand, bodies, foreign_tips, pin_tol, others):
            continue
        n_stub = _run_stub_crossings(_segs_of(cand), stubs)
        n_cross = _crossings_of_segs(_segs_of(cand), others)
        if n_stub >= cur_stub:
            continue
        if n_stub + n_cross <= cur_stub + cur_cross - 1:
            best = (cand, n_stub, n_cross)
            break
        if paid is None or (n_stub, n_cross) < paid[1:]:
            paid = (cand, n_stub, n_cross)
    return cur_stub, cur_cross, best, paid


def _fan_candidate(run, stubs, bodies, foreign_tips, others, pin_outward, pin_tol, cur_stub):
    """SR-3003: the clean fan shape for a raking run with the fewest stub crossings (fewer
    than ``cur_stub``), then the fewest wire crossings — ``(points, stubs, crossings)``,
    or ``None``. Unlike the trade passes it does not hold the crossing count: a crossing
    is the cheaper defect."""
    a, b = run[0], run[-1]
    esc_a = (pin_outward or {}).get((round(a[0], 3), round(a[1], 3)))
    esc_b = (pin_outward or {}).get((round(b[0], 3), round(b[1], 3)))
    best = None
    for cand in _crossing_candidates(a, b, esc_a, esc_b):
        if cand == run or not _polyline_clean(cand, bodies, foreign_tips, pin_tol, others):
            continue
        n_stub = _run_stub_crossings(_segs_of(cand), stubs)
        if n_stub >= cur_stub:
            continue
        n_cross = _crossings_of_segs(_segs_of(cand), others)
        if best is None or (n_stub, n_cross) < (best[1], best[2]):
            best = (cand, n_stub, n_cross)
    return best


_MAZE_RULE = "pin_stub_maze_escape"
_PAID_RULE = "pin_stub_rake_for_crossing"


def _shapes(maze, maze_paid, fan):
    """``(rule, what, shape)`` in the order to try them: the maze route that costs nothing,
    then the shapes that pay crossings, fewest stub crossings first. ``fan()`` is asked for
    only when the maze route was not kept; ``fan=None`` withholds the paid shapes."""
    if maze is not None:
        yield _MAZE_RULE, "maze route", maze
    if fan is None:
        return
    paid = [("fan shape", fan()), ("maze route", maze_paid)]
    for what, shape in sorted(((w, c) for w, c in paid if c is not None),
                              key=lambda e: e[1][1:]):
        yield _PAID_RULE, what, shape


def _try_shape(geometry, runs, ri, points, accept) -> bool | None:
    """Draw run ``ri`` as ``points`` and return ``accept``'s verdict: ``True`` keeps it;
    ``False`` (refused) and ``None`` (passed, but left for the shipped build) put the
    run back."""
    net, run = runs[ri]
    runs[ri] = (net, points)
    _set_wires(geometry, runs)
    verdict = True if accept is None else accept()
    if not verdict:
        runs[ri] = (net, run)
        _set_wires(geometry, runs)
    return verdict


def _rationale(rule, what, a, b, cur_stub, cur_cross, cand, ok) -> str:
    refused = ("" if ok else " — left for the shipped build" if ok is None
               else " — the sheet's score refused it")
    if rule == _MAZE_RULE:
        return (f"run {a}->{b} raked {cur_stub} foreign pin stub(s) after the fan passes; "
                f"maze route {cand[1]} stub(s), {cand[2]} crossing(s) vs {cur_cross}{refused}")
    return (f"run {a}->{b} still raked {cur_stub} foreign pin stub(s) after the maze; "
            f"{what} {cand[1]} stub(s), {cand[2]} crossing(s) vs {cur_cross}{refused}")


def maze_escape_pin_stub_rakes(
    geometry: Geometry,
    *,
    ref_bboxes: dict[str, _BBox],
    net_pins: dict[str, set[tuple[str, str]]],
    pin_tips: dict[tuple[str, str], _XY],
    power_nets: frozenset = frozenset(),
    pin_outward: dict[tuple[float, float], _XY] | None = None,
    pin_tol: float = 0.2,
    accept: Callable[[], bool] | None = None,
    before_first: Callable[[], None] | None = None,
    diag=None,
    pay_crossings: bool = True,
    accept_paid: Callable[[], bool] | None = None,
) -> int:
    """Reroute each signal run that crosses a foreign pin's stub round the stub bands
    (see the module docstring). ``accept()`` is called after each reroute, with the
    geometry holding it, and returns whether the sheet keeps it; ``None`` keeps every
    geometric win; ``before_first()`` is called once, before the first reroute is
    applied (the caller's moment to score the sheet as it stood). Endpoints never move.
    ``pay_crossings=False`` withholds the shapes that pay crossings (SR-3003, #1078);
    ``accept_paid`` judges them (``accept`` when not given) and may answer ``None``: the
    shape passed but is put back for the shipped build to draw. Returns the runs rerouted
    and kept."""
    all_stubs = []
    for (ref, pad), xy in pin_tips.items():
        bb = ref_bboxes.get(ref)
        st = _pin_stub_seg(xy, bb) if bb is not None else None
        if st is not None:
            all_stubs.append(((ref, pad), xy, st))
    if not all_stubs:
        return 0
    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in geometry.wires:
        by_net[w.net].append(w)
    runs = [(net, run) for net, segs in by_net.items() for run in _build_runs(segs)]

    def foreign_stubs_of(net):
        own = net_pins.get(net, set())
        return [(xy, st) for key, xy, st in all_stubs if key not in own]

    raking = [ri for ri, (net, run) in sorted(enumerate(runs), key=lambda e: e[1])
              if net not in power_nets and len(run) >= 2
              and _run_stub_crossings(_segs_of(run), foreign_stubs_of(net))]
    if not raking:
        return 0
    original = list(geometry.wires)
    bodies = list(ref_bboxes.values())
    pwr_stubs = _power_stub_segments(geometry.power_symbols)
    router = MazeRouter()
    kept = 0
    for ri in work_bound.within("pin_stub_maze", raking):
        net, run = runs[ri]
        own = net_pins.get(net, set())
        stubs = foreign_stubs_of(net)
        foreign_tips = [xy for key, xy in pin_tips.items() if key not in own]
        for ps in geometry.power_symbols:
            foreign_tips.append(ps.at)
            if ps.sym_at is not None:
                foreign_tips.append(ps.sym_at)
        others = list(pwr_stubs)
        for rj, (_n2, r2) in enumerate(runs):
            if rj != ri:
                others.extend(_segs_of(r2))
        cur_stub, cur_cross, best, best_paid = _maze_candidate(
            router, run, stubs, bodies, foreign_tips, others, pin_outward, pin_tol)
        a, b = run[0], run[-1]
        # SR-3003: no maze route (or the score refused it) — pay crossings to leave the pin.
        fan = partial(_fan_candidate, run, stubs, bodies, foreign_tips, others, pin_outward,
                      pin_tol, cur_stub) if pay_crossings else None
        for rule, what, cand in _shapes(best, best_paid, fan):
            if before_first is not None:
                before_first()
                before_first = None
            ok = _try_shape(geometry, runs, ri, cand[0],
                            accept if rule == _MAZE_RULE else accept_paid or accept)
            kept += bool(ok)
            if diag is not None:
                diag.record(component="wire_hygiene", subject=net,
                            decision=("rerouted" if ok else
                                      "deferred" if ok is None else "reverted"), rule=rule,
                            rationale=_rationale(rule, what, a, b, cur_stub, cur_cross, cand, ok))
            if ok or ok is None:      # kept, or left for the shipped build to draw
                break
    if not kept:
        geometry.wires[:] = original      # byte-for-byte what the stage handed in
    return kept


def _freeze(geometry: Geometry) -> list:
    """The glyph and label state a scoring serialize may rewrite in place, by object."""
    return [(name, list(items), [(o, copy.deepcopy(vars(o))) for o in items])
            for name in ("power_symbols", "labels")
            for items in [getattr(geometry, name)]]


def _thaw(geometry: Geometry, frozen: list) -> None:
    for name, items, states in frozen:
        getattr(geometry, name)[:] = items
        for obj, state in states:
            vars(obj).update(copy.deepcopy(state))


def stage_maze_escape(geometry: Geometry, *, lex_rake_of, serialize, diag=None,
                      defer_paid: bool = False, report: dict | None = None, **kw) -> int:
    """The hygiene stage's call: :func:`maze_escape_pin_stub_rakes` gated on the scorer
    — a reroute stays iff the faithful ``wire_over_pin_stub`` count strictly drops and
    the ``(lethal, hard, soft)`` tiers do not rise (the rake-trade pass's contract); a
    shape that pays crossings (SR-3003, #1078) must also leave HARD where it was. Under
    ``defer_paid`` (every build but the shipped one) such a shape that passes is put back
    and counted in ``report["paid_pending"]``.
    ``lex_rake_of(text) -> (lex, rakes)``; ``serialize() -> text`` of the geometry as it
    stands. Nothing is serialized or scored until a run has a candidate route.

    Serializing a candidate is not read-only — on bq25622 it turned a GND glyph to suit
    a reroute the gate then refused — so a refusal also puts the glyphs and labels back
    as they stood before the candidate was drawn."""
    state: dict = {}

    def before_first() -> None:
        state["cur"] = lex_rake_of(serialize())
        state["frozen"] = _freeze(geometry)

    def accept(hold_hard: bool = False) -> bool:
        lex, rakes = lex_rake_of(serialize())
        cur_lex, cur_rakes = state["cur"]
        if (rakes < cur_rakes and tuple(lex[:3]) <= tuple(cur_lex[:3])
                and not (hold_hard and lex[1] > cur_lex[1])):
            state["cur"] = (lex, rakes)
            state["frozen"] = _freeze(geometry)
            return True
        _thaw(geometry, state["frozen"])
        return False

    def accept_paid() -> bool | None:
        if not defer_paid:
            return accept(hold_hard=True)
        before = dict(state)
        if not accept(hold_hard=True):
            return False
        _thaw(geometry, before["frozen"])   # the sheet as it stood, scoring state included
        state.update(before)
        if report is not None:
            report["paid_pending"] = report.get("paid_pending", 0) + 1
        return None

    return maze_escape_pin_stub_rakes(geometry, accept=accept, before_first=before_first,
                                      accept_paid=accept_paid, diag=diag, **kw)
