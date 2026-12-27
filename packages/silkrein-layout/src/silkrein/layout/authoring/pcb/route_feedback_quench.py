"""Router-in-the-loop placement repair WITH the recipe as constraints (SR-1452, #908).

:func:`route_feedback.refine_pcb_by_routability` (SR-1044) nudges one small part
at a time and accepts iff KRT's ``placement_bound`` set shrinks — a local
un-boxing repair. This is the fuller loop: route, read the **failed and blocker**
nets off the router's summary, move the parts that own their pads a little
(:mod:`quench_moves`: nudge / 90° / same-footprint swap, failed nets weighted 3×),
re-route, keep the round only if it helped, else revert and widen the cap 1.5×.

The loop began as KiCadRoutingTools' ``py_placer/place_route_loop.py``, run from its
checkout. Upstream 0.25 no longer ships that script, so the loop is SilkRein's own now
(#908): it asks KRT only to route (:meth:`KiCadRoutingToolsBackend.route_pcb`, the
command line) and imports nothing of it. The round structure and its numbers are
adapted from that script, MIT License, Copyright (c) 2026 drandyhaas — see
THIRD_PARTY_NOTICES.md.

Measured 2026-09-06 on the bq25622 recipe placement (``design/routing_placement_
strategy_2026-09-06.md`` §4): the script closed the net FR and KRT both leave
open (SDA, 1 → 0 in five rounds, 56 k → 35 k router iterations) — by moving L1
8 mm with a 90° turn plus five passives, and the datasheet grade fell
``placement_mean`` 1.000 → 0.968 (``path_short`` SYS↔VBUS 14.7 → 20.5 mm). The
mechanism works; it has no idea what a hot loop is. This module gives it one:

* **locks** — every IC (by pad count, ``lock_min_pads``) plus any refs the
  caller names, plus what the board file itself pins (:mod:`quench_board`); the
  recipe's rules are NOT turned into locks (that would freeze the very caps the
  loop exists to move);
* **KiCad has the last word on a placement** — the search has a model of the rules, DRC has
  the rules. Each new placement is graded before it is routed (:func:`_settle`; a DRC takes
  under a second, a route up to minutes): where two parts, or a part and its surroundings, have
  more errors of a kind than on the best board so far, the moved ones among them go back, and
  the round goes on with the other moves. A placement with nothing left is not routed, and the
  search asked again;
* **the accept gate** — :mod:`route_feedback_accept`: a round is kept only if DRC
  in place (against the ORIGINAL project rules) does not rise above the input's
  floor, the placement makes no error of its own that the best board so far does not have,
  AND the recipe grade does not drop below the input's, then ranked by the
  M5 floor. The E3 L1 move is rejected by that gate;
* **what is open** — the nets the router names, and when it names none the ones KiCad's
  DRC still finds unconnected on the routed board. ``nothing_to_repair`` means that KiCad
  finds none; ``no_movable_target`` that every part on the open nets is locked, pinned or
  too big (``reason`` names the nets);
* **bounds** — rounds, displacement cap, time budget; reported as ``rounds_run`` /
  ``stopped_because`` / per-round verdicts. When the time runs out the best round
  so far is the result.

The board handed in is the EMITTED one (``build_project`` output, recipe copper
stamped) because that is the board the router sees (SR-1044's finding). Placement
moves footprints and not copper; the stamped escapes it detaches are re-stamped by
the caller's normal route flow. When a part moved, zones that came filled go out unfilled
(``final["zones_to_refill"]`` counts them): the old fill runs through the parts' new places,
and KiCad reads the net of a via off a fill that it finds there.

A part is never set down on another net's copper
or too near to a hole (:mod:`quench_legality`), which the script did not check. The board
may be laid out by another program than KiCad: it is read by its brackets.
"""
from __future__ import annotations

import json
import math
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.core.cli import KiCadCli
from silkrein.core.escape_plan import BoardUnreadable
from silkrein.core.keepout_zone_flags import shut_copy
from silkrein.core.run_report import NoReportError
from silkrein.route.autorouter.krt_edge import krt_edge_options
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend
from silkrein.route.explain_board import net_table

from . import route_feedback_accept as accept
from .quench_board import (
    Pose,
    RepairBoard,
    footprint_blocks,
    read_repair_board,
    text_pose,
    without_fills,
    write_poses,
)
from .quench_moves import quench

#: ``KiCadRoutingToolsBackend.route_pcb`` options, the same for every round.
ROUTE_OPTIONS = {"grid_step": 0.05, "max_ripup": 8, "escalation": "board"}

_WIDEN = 1.5                 # the cap grows by this after a round that did not help
_MAX_TARGET_PINS = 40        # a part this big is not micro-moved, locked or not
_ROUTE_TIMEOUT_S = 600.0     # of one round


@dataclass
class QuenchRepairResult:
    ok: bool
    available: bool = True
    reason: str | None = None
    out_pcb: str | None = None
    rounds_run: int = 0
    stopped_because: str = "not_run"
    locked_refs: list[str] = field(default_factory=list)
    baseline: dict = field(default_factory=dict)          # floor / mean / failed nets on the input
    final: dict = field(default_factory=dict)             # the same on the output
    failed_before: list[str] = field(default_factory=list)
    failed_after: list[str] = field(default_factory=list)
    iterations_before: int | None = None
    iterations_after: int | None = None
    verdicts: list[dict] = field(default_factory=list)    # one per routed round, + round/kept
    moved: dict[str, dict] = field(default_factory=dict)  # ref -> {from, to}
    krt_version: str | None = None
    secs: float = 0.0
    log_tail: str = ""

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


# --------------------------------------------------------------------------
# board readers (text-level; the board is the truth, not the spec)
# --------------------------------------------------------------------------

def footprint_poses(pcb: Path) -> dict[str, Pose]:
    text = pcb.read_text(errors="replace")
    poses = {ref: text_pose(text, kids) for ref, _start, _end, kids in footprint_blocks(text)}
    return {ref: pose for ref, pose in poses.items() if pose is not None}


def pad_counts(pcb: Path) -> dict[str, int]:
    return {ref: sum(tag == "pad" for tag, _start, _end in kids)
            for ref, _start, _end, kids in footprint_blocks(pcb.read_text(errors="replace"))}


def lock_set(pcb: Path, *, lock_min_pads: int, extra: list[str] | None) -> list[str]:
    """ICs by pad count plus the caller's refs — what the quench may not move.
    The recipe's anchored companions are deliberately NOT locked: they are the
    parts a routability repair legitimately moves, and the accept gate's grade
    check is what keeps that move honest."""
    counts = pad_counts(pcb)
    locked = {r for r, n in counts.items() if n >= lock_min_pads}
    locked |= {r for r in (extra or []) if r in counts}
    return sorted(locked)


# --------------------------------------------------------------------------
# the driver
# --------------------------------------------------------------------------

def repair_placement_quench(
    pcb: Path | str,
    spec: dict,
    recipe: Any,
    *,
    out_pcb: Path | str | None = None,
    rounds: int = 5,
    max_displacement_mm: float = 3.0,
    lock_min_pads: int = 12,
    lock_refs: list[str] | None = None,
    grade_tolerance: float = 0.005,
    route_options: dict | None = None,
    time_budget_s: float = 1800.0,
    krt_backend: KiCadRoutingToolsBackend | None = None,
    cli: KiCadCli | None = None,
    work_dir: Path | str | None = None,
) -> QuenchRepairResult:
    """Repair the placement of ``pcb`` with the router in the loop, under our locks and
    our accept gate; write the repaired placement to ``out_pcb``. ``pcb`` is not changed.

    ``spec`` is the circuit spec dict and ``recipe`` a library name / dict —
    both go to the grader inside the accept gate. Returns a
    :class:`QuenchRepairResult`; ``available=False`` (not an error) when no
    KiCadRoutingTools can be run. ``max_displacement_mm`` is the cap of the first
    round, measured from the last placement kept.
    """
    t0 = time.monotonic()
    pcb = Path(pcb).resolve()
    out_pcb = Path(out_pcb) if out_pcb else pcb.with_name(pcb.stem + ".repaired.kicad_pcb")
    krt = krt_backend or KiCadRoutingToolsBackend()
    ok, why = krt.available()
    if not ok:
        return QuenchRepairResult(ok=False, available=False, reason=why)
    work = Path(work_dir) if work_dir else out_pcb.parent / f".{pcb.stem}.quench"
    job = _Job(pcb=pcb, staged=_stage(pcb, work, spec, recipe), work=work, spec=spec,
               recipe=recipe, krt=krt, cli=cli or KiCadCli(),
               route_options={**ROUTE_OPTIONS, **(route_options or {})},
               deadline=t0 + time_budget_s, rounds=rounds, cap_mm=max_displacement_mm,
               grade_tolerance=grade_tolerance)
    # KRT does not know the edge distance KiCad grades when the project states none (#504)
    job.route_options, _info = krt_edge_options(pcb, job.route_options, None)
    res = QuenchRepairResult(ok=False, krt_version=krt.version)
    try:
        start = _baseline(job)
    except NoReportError as exc:                 # no floor, so no round could be judged by it
        res.reason, res.secs = str(exc), round(time.monotonic() - t0, 1)
        return res
    res.baseline = job.baseline
    try:
        res.locked_refs = lock_set(pcb, lock_min_pads=lock_min_pads, extra=lock_refs)
        board = _read_for_search(job.staged)
        res.locked_refs = sorted({*res.locked_refs, *board.pinned})
        best = _run_loop(job, res, start, board)
    except BoardUnreadable as exc:
        res.stopped_because, res.reason, best = "loop_error", f"cannot read the board: {exc}", None
    if best is not None:
        _finish(res, job, best, out_pcb)
    res.secs = round(time.monotonic() - t0, 1)
    return res


@dataclass
class _Job:
    """What every round of one repair shares."""
    pcb: Path                       # the board handed in: its project is the ruler
    staged: Path
    work: Path
    spec: dict
    recipe: Any
    krt: KiCadRoutingToolsBackend
    cli: KiCadCli
    route_options: dict
    deadline: float                 # time.monotonic()
    rounds: int
    cap_mm: float
    grade_tolerance: float
    baseline: dict = field(default_factory=dict)

    @property
    def left_s(self) -> float:
        return self.deadline - time.monotonic()


@dataclass
class _Routed:
    """One placement and what the router made of it."""
    placed: Path
    summary: dict = field(default_factory=dict)
    log: str = ""
    ran: bool = False               # the router wrote a board
    reason: str | None = None       # why there is no route to judge
    open_nets: tuple[str, ...] = ()     # what KiCad finds unconnected on the routed board
    own: dict = field(default_factory=dict)     # accept.placed_census of ``placed``

    @property
    def failed(self) -> list[str]:
        """The nets the router gave up on or left in pieces."""
        s = self.summary
        many = [m.get("net_name") for m in s.get("failed_multipoint") or [] if isinstance(m, dict)]
        return sorted({n for n in [*(s.get("failed_single") or []), *(s.get("open_single") or []),
                                   *many] if isinstance(n, str) and n})

    @property
    def blockers(self) -> set[str]:
        """The nets whose copper stood in a failed net's way."""
        return {b["net"] for e in self.summary.get("blockers") or [] if isinstance(e, dict)
                for b in e.get("blocked_by") or [] if isinstance(b, dict) and b.get("net")}

    @property
    def wanted(self) -> list[str]:
        """The nets a round is for: the ones the router names, or, when it names none, the
        ones KiCad still finds in pieces."""
        return self.failed or sorted(self.open_nets)

    @property
    def iterations(self) -> int | None:
        n = self.summary.get("total_iterations")
        return int(n) if isinstance(n, (int, float)) else None


def _copy_sidecars(src: Path, dst: Path) -> None:
    for ext in (".kicad_pro", ".kicad_dru"):
        s = src.with_suffix(ext)
        if s.exists():
            shutil.copy(s, dst.with_suffix(ext))


def _stage(pcb: Path, work: Path, spec: dict, recipe: Any) -> Path:
    """A fresh work dir with the board + project in it, and the spec and recipe as JSON
    so that a round can be graded again by hand (``python -m …route_feedback_accept``)."""
    if work.exists():
        shutil.rmtree(work)
    (work / "rounds").mkdir(parents=True)
    staged = work / pcb.name
    shutil.copy(pcb, staged)
    _copy_sidecars(pcb, staged)
    (work / "spec.json").write_text(json.dumps(spec))
    if isinstance(recipe, dict):
        (work / "recipe.json").write_text(json.dumps(recipe))
    return staged


def _route(job: _Job, placed: Path, routed: Path) -> _Routed:
    """Route ``placed`` into ``routed``; never raises."""
    out = _Routed(placed)
    try:
        br = job.krt.route_pcb(placed, routed, options=dict(job.route_options or {}),
                               timeout_s=max(1.0, min(_ROUTE_TIMEOUT_S, job.left_s)))
    except Exception as exc:                 # one round that cannot route is a refused round
        out.reason = f"{type(exc).__name__}: {exc}"
        return out
    stats = br.stats or {}
    out.summary = stats.get("summary") or {}
    out.log, out.ran = str(getattr(br, "log", "") or ""), bool(br.ok)
    if not br.ok:
        out.reason = str(getattr(br, "reason", None) or "the router failed")
    elif not out.summary:
        out.reason = "the router gave no summary" + (
            " (out of time)" if stats.get("timed_out") else "")
    routed.with_name(routed.stem + ".json").write_text(json.dumps(out.summary, default=str))
    return out


def _read_for_search(pcb: Path) -> RepairBoard:
    """``pcb`` for the search, with the areas shut that only some nets may enter (#897): the
    rule that bars the others is not on the zone, and the search would park parts there for
    KiCad to turn down. The files of the loop keep them open, as KiCad grades them;
    ``route_pcb`` shuts them for the router itself."""
    with shut_copy(pcb) as shut:
        return read_repair_board(shut)


def _open_nets(census: dict | None) -> tuple[str, ...]:
    return tuple((census or {}).get("open_nets") or ())


def _baseline(job: _Job) -> _Routed:
    """Round 0: the INPUT's grade, and its floor under the same route options as every
    round — so the gate compares like with like (KRT rounds against a KRT baseline)."""
    mean = accept.grade(job.pcb, job.spec, job.recipe)
    routed = job.work / f"{job.pcb.stem}.baseline_routed.kicad_pcb"
    got = _route(job, job.staged, routed)
    census = accept.census(routed, job.pcb, cli=job.cli) if got.ran else None
    got.open_nets = _open_nets(census)
    got.own = accept.placed_census(job.staged, job.pcb, cli=job.cli) if census else {}
    job.baseline = {"placement_mean": mean,
                    "floor": census["floor"] if census else None,
                    "census": census,
                    "krt_failed": list(got.summary.get("failed_single") or [])}
    return got


# --- the rounds -------------------------------------------------------------

def _on_board(board: RepairBoard, nets) -> set[str]:
    """``nets`` as the board file spells them; DRC and the router write some otherwise."""
    table = net_table({p.net for p in board.placed.pads if p.net})
    return {table.get(n, n) for n in nets}


def _targets(board: RepairBoard, nets: set[str], locked: list[str]) -> list[str]:
    """The parts a round may move: unlocked, not too big, with a pad on one of ``nets``."""
    out = []
    locked = {*locked, *board.obstacles}
    for ref, part in board.placed.parts.items():
        wired = [p.net for p in part.pads if p.net]
        if ref not in locked and len(wired) <= _MAX_TARGET_PINS and nets & set(wired):
            out.append(ref)
    return sorted(out)


def _run_loop(job: _Job, res: QuenchRepairResult, start: _Routed,
              board: RepairBoard) -> Path | None:
    """The rounds. Fills ``res`` and returns the best placement, ``None`` when there was
    nothing to judge one by."""
    base = job.baseline
    res.log_tail = start.log[-1500:]
    res.failed_before = res.failed_after = start.failed
    res.iterations_before = res.iterations_after = start.iterations
    if start.reason is not None or base["floor"] is None:
        res.stopped_because = "time_budget" if job.left_s <= 0 else "loop_error"
        res.reason = start.reason or "the input board could not be graded"
        return None
    if board.placed.outline is None:
        res.stopped_because = "loop_error"
        res.reason = "the board has no Edge.Cuts outline, so no move could be checked"
        return None
    # the input itself is the incumbent: a round must beat it, not only pass the gate
    res.verdicts = [{"round": 0, "accept": True, "kept": False, "floor": base["floor"],
                     "mean": base["placement_mean"], "census": base["census"], "why": "the input",
                     "score": accept.score(base["floor"], start.iterations), "exit_code": 0}]
    best = start
    if start.wanted:
        best = _rounds(job, res, start, board)
    res.rounds_run = len(res.verdicts)
    res.failed_after, res.iterations_after = best.failed, best.iterations
    kept = _kept(res.verdicts)
    if not start.wanted:
        n = base["census"].get("unconnected")
        res.stopped_because = "no_movable_target" if n else "nothing_to_repair"
        res.reason = f"KiCad finds {n} open connection(s) and names no net" if n else None
    elif kept and (kept[-1].get("census") or {}).get("unconnected") == 0:
        # KiCad's DRC after a refill is the verdict, not KRT's own `failed`
        # list (measured: SDA "failed" for KRT, connected for KiCad).
        res.stopped_because = "converged"
    elif res.stopped_because not in ("time_budget", "no_movable_target", "loop_error"):
        res.stopped_because = "rounds_exhausted" if kept else "no_round_accepted"
    return best.placed


def _rounds(job: _Job, res: QuenchRepairResult, start: _Routed, board: RepairBoard) -> _Routed:
    best, best_score, cap = start, res.verdicts[0]["score"], job.cap_mm
    refused: list[dict[str, Pose]] = []             # placements the gate has turned down
    for n in range(1, job.rounds + 1):
        if not best.wanted or not _time_left(job, res):
            break
        targets, nets = _aim(best, board, res.locked_refs)
        if not targets:
            res.stopped_because = "no_movable_target"
            res.reason = ("every part on the open nets is locked, pinned or too big to move: "
                          + ", ".join(sorted({*best.failed, *best.open_nets})))
            break
        placed = job.work / "rounds" / f"loop_round{n}.kicad_pcb"
        _copy_sidecars(job.staged, placed)
        try:
            new, cap = _new_placement(job, (targets, nets), board, cap, refused, best, placed)
        except (KeyError, ValueError) as exc:        # the reader and the writer disagree
            res.stopped_because, res.reason = "loop_error", f"cannot move the parts: {exc}"
            break
        if not new.poses:
            res.reason = new.why
            break
        poses = new.poses
        got = _route(job, placed, placed.with_name(placed.stem + "_routed.kicad_pcb"))
        got.own = new.own
        v = _judge(job, got, next(v for v in reversed(res.verdicts)
                                  if v.get("kept") or v["round"] == 0)["census"])
        got.open_nets = _open_nets(v.get("census"))
        v.update(round=n, placed=str(placed), moved=sorted(poses), cap_mm=round(cap, 3),
                 undone=new.undone, kept=bool(v["accept"] and v["score"] < best_score))
        res.verdicts.append(v)
        if v["kept"]:
            res.log_tail = got.log[-1500:]
            best, best_score, cap = got, v["score"], job.cap_mm
            try:
                board, refused = _read_for_search(placed), []
            except BoardUnreadable as exc:           # the round stands, and is the last
                res.stopped_because = "loop_error"
                res.reason = f"cannot read the board of round {n}: {exc}"
                break
        else:
            refused.append(poses)
            cap *= _WIDEN
    if best.wanted and res.stopped_because == "not_run":
        _time_left(job, res)                      # did the clock end it?
    return best


def _time_left(job: _Job, res: QuenchRepairResult) -> bool:
    """Is there time for another round? Notes in ``res`` when there is not."""
    if job.left_s <= 0:
        res.stopped_because = "time_budget"
        return False
    return True


def _aim(best: _Routed, board: RepairBoard, locked: list[str]) -> tuple[list[str], set[str]]:
    """``(the parts to move, the nets it is for)``. The router's own list comes first; the
    nets KiCad finds open serve when that is empty or leads to no part that may move."""
    for nets, near in ((best.failed, best.blockers), (best.open_nets, ())):
        aim = _on_board(board, nets)
        targets = _targets(board, aim | _on_board(board, near), locked) if aim else []
        if targets:
            return targets, aim
    return [], set()


@dataclass
class _Settled:
    """What KiCad's DRC leaves of a placement the search found."""
    poses: dict[str, Pose] = field(default_factory=dict)    # empty: nothing to route
    undone: list[str] = field(default_factory=list)         # the parts put back
    own: dict = field(default_factory=dict)                 # accept.placed_census of it
    why: str | None = None                                  # the last errors it made


def _new_placement(job: _Job, aim: tuple[list[str], set[str]], board: RepairBoard, cap: float,
                   refused: list[dict[str, Pose]], best: _Routed,
                   placed: Path) -> tuple[_Settled, float]:
    """The poses that a search for ``aim``, ``(targets, nets)``, changes and KiCad accepts, which
    ``placed`` then holds, and the cap that gave them. A search that moves nothing, or finds a
    placement that has already been turned down, is repeated with a wider cap: routing the
    same board again would give the same answer. No poses when no cap up to the size of the
    board gives a new one, or the time is up."""
    x0, y0, x1, y1 = board.placed.outline
    why = None
    while job.left_s > 0:
        got = quench(board, movable=aim[0], failed_nets=aim[1], cap_mm=cap,
                     swap_cap_mm=job.cap_mm, deadline=job.deadline)
        if got.poses and got.poses not in refused:
            new = _settle(job, best, got.poses, placed)
            if new.poses and new.poses not in refused:
                return new, cap
            why = new.why or why
        if cap >= math.hypot(x1 - x0, y1 - y0):
            break
        cap *= _WIDEN
    return _Settled(why=why), cap


def _settle(job: _Job, best: _Routed, poses: dict[str, Pose], placed: Path) -> _Settled:
    """Writes the best board so far with ``poses`` to ``placed`` and has KiCad grade it. While it
    has more errors of a kind than the best one, the moved parts that the new errors name go
    back, and it is graded again: a part that is put back may meet another that came to
    its place. Every turn puts at least one back, or gives up."""
    out, text = _Settled(dict(poses)), best.placed.read_text(encoding="utf-8")
    while out.poses:
        placed.write_text(write_poses(text, out.poses), encoding="utf-8")
        try:
            out.own = accept.placed_census(placed, job.pcb, cli=job.cli)
        except Exception as exc:                     # no word from KiCad is not a yes
            out.poses, out.why = {}, str(exc)
            break
        refs, why = accept.at_fault(out.own, best.own, out.poses)
        if not why:
            break
        out.why, out.undone = why, sorted({*out.undone, *refs})
        out.poses = {r: p for r, p in out.poses.items() if r not in refs} if refs else {}
    return out


def _judge(job: _Job, got: _Routed, best: dict) -> dict:
    """The accept gate on one round; a round that could not be routed or graded is refused.
    ``best``: the census of the best board so far."""
    base = job.baseline
    if got.reason is not None:
        return {**accept.refusal(got.reason), "routed": None}
    routed = got.placed.with_name(got.placed.stem + "_routed.kicad_pcb")
    v = accept.judge(got.placed, routed, routed.with_name(routed.stem + ".json"), spec=job.spec,
                     recipe=job.recipe, rules_from=job.pcb, baseline_floor=base["floor"],
                     baseline_mean=base["placement_mean"], grade_tolerance=job.grade_tolerance,
                     best_placement_errors=best.get("placement_errors"), cli=job.cli)
    return {**v, "routed": str(routed)}


def _kept(verdicts: list[dict]) -> list[dict]:
    """The rounds that became the incumbent. A round the gate passes is still reverted
    unless its score is strictly below the incumbent's (SR-2162), and round 0 is the
    input, not a move."""
    return [v for v in verdicts if v.get("kept") and v.get("round") != 0]


def _finish(res: QuenchRepairResult, job: _Job, placed: Path, out_pcb: Path) -> None:
    """The final placement to ``out_pcb`` (the input's own text when no round was kept),
    graded, with what moved."""
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(placed, out_pcb)
    _copy_sidecars(job.pcb, out_pcb)
    before, after = footprint_poses(job.pcb), footprint_poses(out_pcb)
    res.moved = {r: {"from": before[r], "to": after[r]} for r in before
                 if r in after and before[r] != after[r]}
    accepted = _kept(res.verdicts)
    res.final = {"placement_mean": accept.grade(out_pcb, job.spec, job.recipe),
                 "floor": (accepted[-1]["floor"] if accepted else job.baseline["floor"]),
                 "moved_refs": sorted(res.moved)}
    if res.moved:
        text, emptied = without_fills(out_pcb.read_text(encoding="utf-8"))
        res.final["zones_to_refill"] = emptied
        if emptied:
            out_pcb.write_text(text, encoding="utf-8")
    res.out_pcb = str(out_pcb)
    res.ok = res.stopped_because != "loop_error"
