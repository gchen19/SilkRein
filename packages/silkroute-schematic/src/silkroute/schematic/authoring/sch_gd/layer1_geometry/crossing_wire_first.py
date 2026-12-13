"""SR-3245 — wire first: a crossing is repaired with wires before a net becomes labels.

The L3 actor (``glue_stages_labels._stage_trunk_to_label``) converts a wired net
that crosses another net's wire into net-name labels at its pins. Until this
module it did so at once: nothing at that point tried to redraw a wire. The rule
(user, 2026-12-08, recorded on SR-3165 / SR-3245): *optimise the wires first; a label
replaces a wire only after wire routing has been tried and failed.*

:func:`repair_by_wire` is what L3 now calls on its target net before converting.
The redrawing itself ships OFF (``IN_STAGE_REPAIR``, with the measurement that
decided it); the record of each conversion does not. When on it tries, in
order, on the target's crossing runs and on the foreign runs they
cross:

``reroute``
    another orthogonal shape between the run's two fixed ends (the stage
    router's own route when it is tracks-aware, then the pin-escape shapes and
    the detour fan of the uncross pass) — the crossing goes *around*.
``lane_shift``
    one interior segment of the run slid sideways onto a parallel lane, a grid
    step at a time, its two neighbours stretched to follow — the run is combed
    past the wire it crossed, or two runs leaving neighbouring pins are fanned
    out so they stop crossing each other.

A repair is counted on the drawn line (:func:`same_ink.ink_key`), so a vertex put
on the foreign wire cannot pass for a repair (SR-3165), and it must leave every
attachment of the run's net where the run still reaches it, touch no foreign
wire end, and pass the same serialized gate a conversion has to pass (crossings
strictly down, no short, no tier rise). What it does not try is moving a part:
that is a placement decision and is made by the selector's placement levers,
which now see the label this actor had to fall back on
(``Geometry.label_last_resort``, read by ``lever_wire_first``).

:func:`record_last_resort` writes that record when the conversion is kept:
which net, how many crossings were left, and which wire repairs were tried.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from ..ir import Geometry, WireSeg
from .same_ink import ink_key
from .wire_cleanup import (
    _build_runs,
    _crossing_candidates,
    _crossings_of_segs,
    _maze_first,
    _polyline_clean,
    _power_stub_segments,
)

_XY = tuple[float, float]
_Seg = tuple[_XY, _XY]
_EPS = 1e-3
_GRID_MM = 1.27
_PIN_TOL = 0.2

#: A/B switch. ``False`` restores L3 as it was: convert at once, record nothing.
WIRE_FIRST = True
#: Whether L3 actually redraws wires before it converts. OFF: the repairs below
#: are built and tested, and every conversion is still recorded (with
#: ``wire_repairs_tried: []``), but no wire is moved in the stage.
#:
#: Measured on SR-3245's branch (2026-12-08, 101 routine fixtures) with it ON: no
#: shipped sheet kept a wire by it — the uncross pass has already tried the same
#: reroutes and no free lane exists — and its one effect was on tps546c25's bare
#: frame, where it rewires BOOT. That made ``{}`` read better than the pick to
#: the SR-126 legibility guard, which fell back to it: the sheet shipped without
#: ``port_labels`` (GOSNS, PMB_ADDR, SMB_ALERT unnamed) and with a HARD more in
#: the legibility floor's lens. The repair cannot reach BOOT once the port
#: labels are on the sheet. Turn it on when a fallback may no longer drop names.
IN_STAGE_REPAIR = False
#: The repairs, in the order they are tried.
REPAIRS = ("reroute", "lane_shift")
#: What this actor does not try (named in the record so a reader is not misled).
NOT_TRIED = ("part_shift",)
#: Lanes a segment may slide to: one to eight grid steps, nearest first, both sides.
_LANE_STEPS = tuple(s * k * _GRID_MM for k in range(1, 9) for s in (1.0, -1.0))
_SWEEPS = 3


@dataclass(frozen=True)
class WireFirstCtx:
    """What a repair needs to know about the sheet besides its wires."""
    ref_bboxes: dict
    net_pins: dict
    pin_tips: dict
    pin_outward: dict            # (x, y) rounded to 1 um -> outward unit
    movable: frozenset           # nets whose wires this pass may redraw
    maze_router: object = None
    lanes_tried: bool = False    # SR-3166: the build carries a lane-opening seed


@dataclass(frozen=True)
class Outcome:
    """What the wire repairs did for one net. ``kept`` are the repairs the gate
    accepted; ``wires`` is the wire list with them applied."""
    net: str
    tried: tuple
    kept: tuple
    before: int
    after: int
    wires: tuple = ()
    crossed: tuple = ()          # the nets (and "(power stub)") the net's wires cross
    lanes_tried: bool = False

    @property
    def cleared(self) -> bool:
        return self.before > 0 and self.after == 0


def make_ctx(circuit, pin_tips, pin_outward, ref_bboxes, net_render, geometry,
             maze_router=None, lanes_tried: bool = False) -> WireFirstCtx:
    """The context from what ``_run_once`` has in hand after wire hygiene."""
    from .flag_keepout import with_flag_keepouts
    out_at = {(round(xy[0], 3), round(xy[1], 3)): pin_outward(r, pad)
              for (r, pad), xy in pin_tips.items()}
    posed = getattr(geometry, "posed_nets", frozenset())
    geometry.lanes_tried = lanes_tried  # SR-3292: read by the ship pass trunk_destrike
    return WireFirstCtx(
        ref_bboxes=with_flag_keepouts(ref_bboxes, geometry),
        net_pins={n.name: {(r, pad) for r, pad in n.nodes} for n in circuit.nets},
        pin_tips=pin_tips, pin_outward=out_at,
        movable=frozenset(n for n, r in net_render.items()
                          if r == "wire" and n not in posed),
        maze_router=maze_router, lanes_tried=lanes_tried)


def _key(p: _XY) -> _XY:
    return (round(p[0], 3), round(p[1], 3))


def _segs(run) -> list[_Seg]:
    return [(run[i], run[i + 1]) for i in range(len(run) - 1)]


def _all_runs(wires) -> list[tuple[str, list[_XY]]]:
    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in wires:
        by_net[w.net].append(w)
    return [(net, run) for net in sorted(by_net) for run in _build_runs(by_net[net])]


def _on_seg(p: _XY, s: _Seg) -> bool:
    (x0, y0), (x1, y1) = s
    if abs(x0 - x1) <= _EPS:
        return abs(p[0] - x0) <= _EPS and min(y0, y1) - _EPS <= p[1] <= max(y0, y1) + _EPS
    if abs(y0 - y1) <= _EPS:
        return abs(p[1] - y0) <= _EPS and min(x0, x1) - _EPS <= p[0] <= max(x0, x1) + _EPS
    return False


def _on_run(p: _XY, run) -> bool:
    return any(_on_seg(p, s) for s in _segs(run))


def _foreign_segs(runs, net: str, stubs) -> list[_Seg]:
    """The drawn line of every other net's run, plus the power stubs."""
    out = list(stubs)
    for n2, r2 in runs:
        if n2 != net:
            out.extend(_segs(ink_key(r2)))
    return out


def net_crossings(geometry: Geometry, net: str) -> int:
    """Crossings ``net``'s wires make with other nets' wires and power stubs,
    counted on the drawn line."""
    runs = _all_runs(geometry.wires)
    foreign = _foreign_segs(runs, net, _power_stub_segments(geometry.power_symbols))
    return sum(_crossings_of_segs(_segs(ink_key(r)), foreign)
               for n, r in runs if n == net)


def crossed_nets(geometry: Geometry, net: str) -> tuple:
    """The nets whose wires ``net``'s wires cross on the drawn line, by name
    (``"(power stub)"`` for a power symbol's stub)."""
    runs = _all_runs(geometry.wires)
    mine = [s for n, r in runs if n == net for s in _segs(ink_key(r))]
    out = {n for n, r in runs if n != net and _crossings_of_segs(_segs(ink_key(r)), mine)}
    stubs = list(_power_stub_segments(geometry.power_symbols))
    if stubs and _crossings_of_segs(mine, stubs):
        out.add("(power stub)")
    return tuple(sorted(out))


def _reroute_shapes(run, ctx: WireFirstCtx, bodies, others, foreign_tips) -> Iterator:
    a, b = run[0], run[-1]
    mz = _maze_first(ctx.maze_router, a, b, bodies, others, foreign_tips,
                     pin_outward=ctx.pin_outward)
    if mz is not None:
        yield mz
    yield from _crossing_candidates(a, b, ctx.pin_outward.get(_key(a)),
                                    ctx.pin_outward.get(_key(b)))


def _lane_shapes(run, ctx: WireFirstCtx, bodies, others, foreign_tips) -> Iterator:
    """``run`` with one interior segment slid onto a parallel lane. The segment
    before and the one after must be perpendicular to it; each is stretched or
    shortened, never turned round, and an end segment keeps at least one grid
    step so the run still leaves its pin the way it did."""
    n = len(run)
    for i in range(1, n - 2):
        p, q = run[i], run[i + 1]
        horiz = abs(p[1] - q[1]) <= _EPS
        if not horiz and abs(p[0] - q[0]) > _EPS:
            continue
        ax = 1 if horiz else 0                      # the axis the segment slides on
        prev, nxt = run[i - 1], run[i + 2]
        if abs(prev[1 - ax] - p[1 - ax]) > _EPS or abs(nxt[1 - ax] - q[1 - ax]) > _EPS:
            continue                                # a neighbour is not perpendicular
        for off in _LANE_STEPS:
            v = round(p[ax] + off, 3)
            ok = True
            for end, old, terminal in ((prev, p, i == 1), (nxt, q, i + 2 == n - 1)):
                was, now = old[ax] - end[ax], v - end[ax]
                if was * now < 0 or (terminal and abs(now) < _GRID_MM - _EPS):
                    ok = False
            if not ok:
                continue
            np_ = (v, p[1]) if ax == 0 else (p[0], v)
            nq = (v, q[1]) if ax == 0 else (q[0], v)
            yield [*run[:i], np_, nq, *run[i + 2:]]


_SHAPES: dict[str, Callable] = {"reroute": _reroute_shapes, "lane_shift": _lane_shapes}


def _attachments(geometry: Geometry, runs, ri: int, ctx: WireFirstCtx) -> list[_XY]:
    """Points on run ``ri`` its net is attached at besides the run's own two
    ends: another run's end, a label, a power symbol, a pin tip."""
    net, run = runs[ri]
    pts = [r2[k] for j, (n2, r2) in enumerate(runs) if n2 == net and j != ri
           for k in (0, -1)]
    pts += [lb.at for lb in geometry.labels if lb.net == net]
    pts += [ps.at for ps in geometry.power_symbols if ps.net == net]
    pts += [ctx.pin_tips[k] for k in sorted(ctx.net_pins.get(net, ())) if k in ctx.pin_tips]
    ends = {_key(run[0]), _key(run[-1])}
    return [p for p in pts if _key(p) not in ends and _on_run(p, run)]


def _touches_foreign(cand, runs, net: str, geometry: Geometry) -> bool:
    """A corner of ``cand`` on another net's wire, or another net's wire end,
    label or power pin on ``cand``: a contact KiCad may bond or a reader will."""
    foreign_ends: list[_XY] = []
    for n2, r2 in runs:
        if n2 == net:
            continue
        foreign_ends += [r2[0], r2[-1]]
        if any(_on_run(c, r2) for c in cand):
            return True
    foreign_ends += [lb.at for lb in geometry.labels if lb.net != net]
    foreign_ends += [ps.at for ps in geometry.power_symbols if ps.net != net]
    return any(_on_run(p, cand) for p in foreign_ends)


def _ink_boxes(geometry: Geometry, net: str) -> list:
    """What a redrawn wire of ``net`` may not run through besides part bodies:
    every power glyph and every other net's label. The L3 gate scores with the
    overlay detectors off, so it cannot refuse a wire drawn over one."""
    from ..occupancy import power_symbol_bbox
    from .wire_label import _label_bbox
    hexn = getattr(geometry, "hex_label_nets", ())
    boxes = [power_symbol_bbox(ps.net, ps.sym_at if ps.sym_at is not None else ps.at,
                               rotation=int(ps.rotation))
             for ps in geometry.power_symbols]
    boxes += [_label_bbox(lb.net, lb.at, int(lb.rotation), lb.justify or "left", hexn)
              for lb in geometry.labels if lb.net != net]
    return boxes


def _norm(points) -> list[_XY]:
    out: list[_XY] = []
    for p in points:
        k = _key(p)
        if not out or out[-1] != k:
            out.append(k)
    return out


def _movers(runs, net: str, ctx: WireFirstCtx, stubs) -> list[int]:
    """Indices of ``net``'s crossing runs, then of the movable foreign runs they
    cross — the target first, so its own wire is the first one redrawn."""
    mine = [i for i, (n, r) in enumerate(runs) if n == net]
    foreign = _foreign_segs(runs, net, stubs)
    crossing = [i for i in mine
                if _crossings_of_segs(_segs(ink_key(runs[i][1])), foreign)]
    target_segs = [s for i in crossing for s in _segs(ink_key(runs[i][1]))]
    partners = [i for i, (n, r) in enumerate(runs)
                if n != net and n in ctx.movable
                and _crossings_of_segs(_segs(ink_key(r)), target_segs)]
    return (crossing if net in ctx.movable else []) + partners


def _improve(geometry: Geometry, net: str, ctx: WireFirstCtx, shapes) -> list | None:
    """The wire list after one kind of repair, or ``None`` when no run moved."""
    runs = _all_runs(geometry.wires)
    stubs = _power_stub_segments(geometry.power_symbols)
    bodies = list(ctx.ref_bboxes.values())
    moved: set[str] = set()
    for _ in range(_SWEEPS):
        progressed = False
        for ri in _movers(runs, net, ctx, stubs):
            n, run = runs[ri]
            if len(run) < 2:
                continue
            others = list(stubs)
            for rj, (_n2, r2) in enumerate(runs):
                if rj != ri:
                    others.extend(_segs(ink_key(r2)))
            best, best_x = None, _crossings_of_segs(_segs(ink_key(run)), others)
            if best_x == 0:
                continue
            own = ctx.net_pins.get(n, set())
            foreign_tips = [xy for k, xy in ctx.pin_tips.items() if k not in own]
            attached = _attachments(geometry, runs, ri, ctx)
            solid = bodies + _ink_boxes(geometry, n)
            for raw in shapes(run, ctx, bodies, others, foreign_tips):
                cand = _norm(raw)
                if len(cand) < 2 or cand == _norm(run):
                    continue
                x = _crossings_of_segs(_segs(ink_key(cand)), others)
                if x >= best_x:
                    continue
                if not _polyline_clean(cand, solid, foreign_tips, _PIN_TOL, others):
                    continue
                if not all(_on_run(p, cand) for p in attached):
                    continue
                if _touches_foreign(cand, runs, n, geometry):
                    continue
                best, best_x = cand, x
                if x == 0:
                    break
            if best is not None:
                runs[ri] = (n, best)
                moved.add(n)
                progressed = True
        if not progressed:
            break
    if not moved:
        return None
    kept = [w for w in geometry.wires if w.net not in moved]
    redrawn = [WireSeg(a=run[i], b=run[i + 1], net=n)
               for n, run in runs if n in moved for i in range(len(run) - 1)]
    return kept + redrawn


def repair_by_wire(geometry: Geometry, net: str, ctx: WireFirstCtx | None, *,
                   score: Callable[[], tuple],
                   accepted: Callable[[tuple, tuple], bool]) -> Outcome | None:
    """Try every wire repair on ``net``'s crossings, keeping each one the L3 gate
    accepts. ``None`` when the pass is off. Mutates ``geometry.wires`` only by a
    kept repair."""
    if not WIRE_FIRST or ctx is None:
        return None
    before = net_crossings(geometry, net)
    crossed = crossed_nets(geometry, net)
    tried: list[str] = []
    kept: list[str] = []
    pre = None
    after = before
    for name in REPAIRS if IN_STAGE_REPAIR else ():
        if after == 0:
            break
        tried.append(name)
        wires = _improve(geometry, net, ctx, _SHAPES[name])
        if wires is None:
            continue
        if pre is None:
            pre = score()
        snap = list(geometry.wires)
        geometry.wires[:] = wires
        post = score()
        if accepted(pre, post):
            kept.append(name)
            pre = post
            after = net_crossings(geometry, net)
        else:
            geometry.wires[:] = snap
    return Outcome(net=net, tried=tuple(tried), kept=tuple(kept), before=before, after=after,
                   wires=tuple(geometry.wires) if kept else (), crossed=crossed,
                   lanes_tried=ctx.lanes_tried)


def before_conversion(geometry: Geometry, net: str, ctx: WireFirstCtx | None,
                      score, accepted, diag) -> tuple:
    """L3's step before it converts ``net``: ``(outcome, wires to convert from)``.

    The wire list is ``None`` when a repair cleared every crossing of the net —
    its wires stay and there is nothing to convert. A repair that lowered the
    count without clearing it is set aside: the conversion starts from the wires
    as they were (so a kept conversion is the one L3 always made), and
    :func:`wires_without_conversion` brings the partial repair back when the
    conversion is refused."""
    snap = list(geometry.wires)
    outcome = repair_by_wire(geometry, net, ctx, score=score, accepted=accepted)
    if outcome is not None and outcome.cleared:
        record_wire_repair(outcome, diag)
        return outcome, None
    geometry.wires[:] = snap
    return outcome, snap


def wires_without_conversion(outcome: Outcome | None, snap: list, diag) -> list:
    """The wires to keep when the conversion to labels was refused: the partial
    wire repair when there was one, else the wires as they were."""
    if outcome is None or not outcome.kept:
        return snap
    record_wire_repair(outcome, diag)
    return list(outcome.wires)


def record_wire_repair(outcome: Outcome | None, diag) -> None:
    """Say so when a wire repair kept a net's wires."""
    if outcome is None or not outcome.kept or diag is None:
        return
    diag.record(component="crossing_trunk", subject=outcome.net,
                decision="rewired" if outcome.cleared else "partly_rewired",
                rule="crossing_wire_first",
                rationale=f"net {outcome.net} crossings {outcome.before}->{outcome.after} "
                          f"by {'+'.join(outcome.kept)}; wires kept"
                          + ("" if outcome.cleared else ", crossings left"),
                features={"tried": list(outcome.tried), "kept": list(outcome.kept)})


#: SR-3166 — the lane-opening search of ``sch_gd.open_lanes`` (a bounded part
#: shift, verified by a rebuild), named in a record when the build carries its seed.
LANE_OPEN = "lane_open"


def last_resort_entry(tried, kept, lanes_tried: bool, *, stage: str, cause: str,
                      crossed=(), before: int = 0, left: int = 0, pins: int = 0) -> dict:
    """One ``Geometry.label_last_resort`` record. ``stage`` is the actor that
    converted the net (``"L3"`` or ``"derake"``), ``cause`` why (``crossing``,
    ``wire_over_pin_stub``, ``wire_on_body``). With ``lanes_tried`` the build
    was made with a lane-opening seed and this net is still on labels: the
    bounded part shift was tried and is no longer listed as not tried."""
    tried = [*tried, *([LANE_OPEN] if lanes_tried else [])]
    return {"wire_repairs_tried": tried,
            "wire_repairs_partial": list(kept),
            "not_tried": [r for r in REPAIRS if r not in tried]
                         + ([] if lanes_tried else list(NOT_TRIED)),
            "crossings_before": before, "crossings_left": left,
            "pin_labels": pins, "stage": stage, "cause": cause,
            "crossed": list(crossed)}


def record_last_resort(geometry: Geometry, outcome: Outcome | None, *, pins: int,
                       diag) -> None:
    """The conversion of ``outcome.net`` to labels was kept: record that the
    label is the last resort, after which wire repairs."""
    if outcome is None:
        return
    entry = last_resort_entry(outcome.tried, outcome.kept, outcome.lanes_tried,
                              stage="L3", cause="crossing", crossed=outcome.crossed,
                              before=outcome.before, left=outcome.after, pins=pins)
    geometry.label_last_resort[outcome.net] = entry
    if diag is not None:
        diag.record(component="crossing_trunk", subject=outcome.net,
                    decision="label_last_resort", rule="crossing_wire_first",
                    rationale=f"net {outcome.net} -> {pins} pin labels only after "
                              f"{', '.join(entry['wire_repairs_tried']) or 'no wire repair'} left "
                              f"{outcome.after} crossing(s)",
                    features=entry)


def record_conversion(diag, net: str, pre: tuple, post: tuple, *, segs: int = 0,
                      pins: int = 0) -> None:
    """L3's own record of a conversion it kept (``pins`` labels for ``segs`` wire
    segments) or reverted (``pins == 0``). The wording is what it always wrote."""
    if diag is None:
        return
    (pre_lex, pre_x, pre_s), (post_lex, post_x, post_s) = pre[:3], post[:3]
    if pins:
        diag.record(component="crossing_trunk", subject=net,
                    decision="cleaned", rule="crossing_trunk_to_label",
                    rationale=f"net {net} trunk ({segs} seg) "
                              f"-> {pins} pin labels; crossings "
                              f"{pre_x}->{post_x} lex {pre_lex}->{post_lex}")
    else:
        diag.record(component="crossing_trunk", subject=net,
                    decision="reverted",
                    rule="crossing_trunk_to_label_guard",
                    rationale=f"net {net} label conversion did not drop "
                              f"crossings / added short / raised a tier "
                              f"x{pre_x}->{post_x} s{pre_s}->{post_s} "
                              f"{pre_lex}->{post_lex}; reverted")
