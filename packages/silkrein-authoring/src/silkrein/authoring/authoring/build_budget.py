"""``build_budget_seconds`` — a wall-clock budget for one ``build_project`` (#498).

A 15-part STM32G030 board took 979 s to build on a 4-core box, 99 % of it in sch_gd's
lever selection, and wrote nothing until the end. A client that stops waiting at
120 s got no files at all. Under a budget:

* the board and project files are written FIRST (:func:`write_board_first`), from
  the board-only path, whose board is byte-identical to a full build's: a build that
  is killed part-way still leaves ``.kicad_pro`` + ``.kicad_pcb`` on disk;
* the schematic search runs under a :mod:`~silkrein.schematic.authoring.sch_gd.
  build_deadline` that ends when what is left of the budget is what the board tail
  needs (:meth:`BudgetScope.search_seconds`); the deadline itself stops the search
  early enough for the sheet that is written;
* the search leaves the caption pass (``place_captions``) the time it needs for the
  sheet at hand (:func:`caption_seconds`), so a search that is cut short still ships
  placed captions. A budget too small to spare that (its share is under the pass's
  minimum) keeps nothing back; with no time left the pass is skipped, and
  ``captions.reason`` says so;
* a search cut short leaves time for one repair of the sheet that is written (#669);
  ``build_budget.repair`` says what was held back for it and what it took;
* the passes over the sheet that is written end at the same deadline (#768): the
  stages it ended are in ``build_budget.stopped`` with the search's;
* the result carries ``build_budget`` (:func:`stamp`) and a warning when the
  deadline cut the search short or the build ran over; ``longest_unchecked`` there is
  the longest stretch in which nothing asked the deadline, and the sheet it was on.

A search that finishes before its deadline is the search without one: the deadline
is read between candidate builds and changes nothing until it has passed. ``None``
(the default, in the library and the MCP tool) opens no deadline: how long a build may
take is the caller's decision, and :mod:`silkrein.core.build_status` is how a caller
sees what a running one is doing. The board-first write does not need a budget: the MCP
tool asks for it on every first build (``board_first``).

A build on record (:mod:`~silkrein.core.build_status`) can also be asked to stop
(:mod:`~silkrein.core.build_stop`, #619). The schematic search ends at the same checks,
budget or no budget, and the result says so in ``stopped_on_request``.
"""
from __future__ import annotations

import copy
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

from silkrein.core import build_status, build_stop
from silkrein.schematic.authoring.sch.caption_place import MIN_SECONDS
from silkrein.schematic.authoring.sch_gd import build_deadline

#: The share of the budget the schematic stage may use when the board-first write was
#: not timed (it raised, or never ran): the rest is for the board and the scans.
SEARCH_SHARE = 0.6

#: The share of the budget a build aims to finish in. The rest is slack for what no
#: measurement predicts (the box got busier).
TARGET_SHARE = 0.95

#: The board tail of a full build (board, project, parity, scans), in board-first
#: writes plus a fixed part. Measured on the issue's board: board-first 2 s, tail 6 s.
TAIL_BOARD_FIRSTS = 3.0
TAIL_FIXED_SECONDS = 5.0

#: What the caption pass needs, per part and in all. Measured on 67 sheets of 4 to 36
#: parts with two other jobs on the 4 cores: 0.9-7.4 s, under this line on every one.
CAPTION_SECONDS_PER_PART = 0.2
CAPTION_FIXED_SECONDS = 2.0
#: It never takes more than this share of the budget from the search.
CAPTION_SHARE = 0.15

#: The clock the budget reads (the deadline reads its own). Tests replace it.
_clock = time.monotonic


class BudgetScope:
    """One build's budget: when it started, and the deadline its search ran under."""

    def __init__(self, seconds: float | None):
        self.seconds = None if seconds is None else float(seconds)
        self.start = _clock()
        self.deadline: build_deadline.Deadline | None = None
        self.board_first: str | None = None
        self.board_first_seconds: float | None = None
        #: seconds kept back from the search for the caption pass
        self.captions = 0.0

    def search_end(self) -> float | None:
        """Seconds after the build's start by which the schematic search must be done:
        the target, less the board tail as the board-first write measured it. Without
        that measurement, :data:`SEARCH_SHARE` of the budget. Less, in both cases,
        what is kept back for the caption pass."""
        if self.seconds is None:
            return None
        if self.board_first_seconds is None:
            return max(0.0, SEARCH_SHARE * self.seconds - self.captions)
        tail = TAIL_BOARD_FIRSTS * self.board_first_seconds + TAIL_FIXED_SECONDS
        return max(0.0, TARGET_SHARE * self.seconds - tail - self.captions)

    def search_seconds(self) -> float | None:
        if self.seconds is None:
            return None
        return max(0.0, self.start + self.search_end() - _clock())

    def caption_seconds_left(self) -> float | None:
        """Seconds the caption pass may still take (``None`` without a budget)."""
        if self.seconds is None:
            return None
        return self.start + self.search_end() + self.captions - _clock()


def caption_seconds(seconds: float | None, parts: int) -> float:
    """What to keep back for the caption pass on a design of ``parts`` parts: nothing when
    its share of the budget is less than the pass starts with."""
    if seconds is None or CAPTION_SHARE * seconds <= MIN_SECONDS:
        return 0.0
    return min(CAPTION_SHARE * seconds, CAPTION_FIXED_SECONDS + CAPTION_SECONDS_PER_PART * parts)


def check(seconds) -> float | None:
    """The budget as a float, or a ``ValueError`` for one that is not a positive number."""
    if seconds is None:
        return None
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        value = float("nan")
    if not value > 0:
        msg = f"build_budget_seconds must be a positive number of seconds or None, got {seconds!r}"
        raise ValueError(msg)
    return value


@contextmanager
def search_deadline(scope: BudgetScope) -> Iterator[None]:
    """The schematic stage, under the scope's deadline (none without a budget) and, for a
    build on record, a caller's request to stop."""
    asked = build_stop.asked if build_status.open_record() is not None else None
    with build_deadline.deadline(scope.search_seconds(), asked) as d:
        scope.deadline = d
        yield


def write_board_first(scope: BudgetScope, board_only_build, opts, spec, circuit, rules,
                      recipes, iso_topology, iso_ruleset, auto_split_info, warnings,
                      spec_dict, kept) -> None:
    """The board-only bundle before the schematic search starts: under a budget, and
    for a first build that asks for it (``board_first``). The second is skipped when the
    project already has a board: an interrupted rebuild must leave the last good bundle,
    not a new board beside the old sheet.

    Copies of everything the full build goes on to read, so the full build that follows
    is untouched; its own board tail then rewrites the same files. A board-only build
    that raises leaves the schematic stage to run and report as it would have."""
    if scope.seconds is None and not (opts.board_first and not rules.pcb_path.exists()):
        return
    began = _clock()
    try:
        with build_status.stage_held("board_first"):
            board_only_build(
                replace(opts, schematic=False), spec, copy.deepcopy(circuit), rules,
                copy.deepcopy(recipes), iso_topology, iso_ruleset,
                copy.deepcopy(auto_split_info), list(warnings), spec_dict, kept)
    except Exception as exc:     # the full build that follows is the verdict
        scope.board_first = f"not written: {type(exc).__name__}: {exc}"
    else:
        scope.board_first = "written"
        scope.board_first_seconds = _clock() - began
    build_status.note(board_first=scope.board_first)


@contextmanager
def naming_files_left(scope: BudgetScope, rules) -> Iterator[None]:
    """A refusal of the schematic stage names the board-first files it leaves on disk
    (``exc.files``, keyed as ``result["files"]`` is), unless it already names files. Under
    a budget it also carries ``exc.build_budget`` (#768): a sheet the deadline cut short
    can be one a strict gate refuses, and the refusal must say the clock had a part."""
    try:
        yield
    except ValueError as exc:
        if scope.seconds is not None:
            exc.build_budget = _block(scope)[0]
        if scope.board_first == "written" and not getattr(exc, "files", None):
            paths = {"pro": rules.pro_path, "pcb": rules.pcb_path,
                     "dru": rules.pcb_path.with_suffix(".kicad_dru")}
            exc.files = {k: str(p) if p.is_file() else None for k, p in paths.items()}
        raise


def stamp(scope: BudgetScope, result: dict) -> dict:
    """``result`` with its ``build_budget`` and ``stopped_on_request`` blocks and their
    warnings (unchanged without a budget and a request)."""
    if not isinstance(result, dict):
        return result
    return _stamp_budget(scope, _stamp_request(scope, result))


def _stamp_request(scope: BudgetScope, result: dict) -> dict:
    """#619: what a request to stop did. ``search_cut_short`` is false for one that came
    when no search was left to stop: that build is a complete one."""
    if not build_stop.asked():
        return result
    d, stop = scope.deadline, build_status.open_record().data["stop"]
    cut = d is not None and d.why == build_deadline.REQUESTED
    block = {"stage": stop["requested_in_stage"], "best_at_request": stop["best_at_request"],
             "search_cut_short": cut, "stopped": list(d.stopped) if cut else [],
             "seconds_from_request": build_stop.seconds_since()}
    # A sheet of the rule layout may have been cut short before the request, by the clock.
    early = (result.get("sheet_layout") or {}).get("cut_short")
    none_left = ("a stop was requested, but no schematic search was left to cut short: "
                 + ("the search for this sheet had ended early already, so it is the best found "
                    "then, not the best of a full search." if early else
                    "this is the complete build."))
    said = (f"the schematic search was stopped on request in {block['stage']} (ended: "
            f"{', '.join(block['stopped'])}). The sheet is the best found so far, not the "
            "best of a full search; build again without a stop for that."
            if cut else none_left)
    return {**result, "stopped_on_request": block,
            "warnings": [*(result.get("warnings") or []), said]}


def _repair_said(repair: dict) -> str:
    """What the last repair did, for the warning of a search cut short."""
    if not repair["builds"] and not repair["complete"]:
        return "No time was left to repair it."
    if not repair["builds"]:
        return "It needed no repair."
    left = "" if repair["complete"] else ", not all of what applied"
    return (f"Repairs were tried on it within the budget ({repair['builds']} builds, "
            f"{repair['seconds']:g} s{left}).")


def _unchecked_said(quiet: dict | None) -> str:
    """#768: where an overrun went, as far as the deadline can tell: the longest stretch
    in which nothing asked it, which is one build of a sheet or one pass over it."""
    if quiet is None:
        return ""
    on = f" on sheet {quiet['sheet']!r}" if "sheet" in quiet else ""
    return (f" The longest stretch with no deadline check was {quiet['seconds']:g} s{on}, "
            f"up to the check of {quiet['ended_at']!r}: one build of a sheet is never "
            f"interrupted.")


def _stamp_budget(scope: BudgetScope, result: dict) -> dict:
    if scope.seconds is None:
        return result
    block, repair, quiet = _block(scope)
    elapsed = block["elapsed_seconds"]
    warnings = list(result.get("warnings") or [])
    # The rule layout has a share of the time, not this deadline, and says so itself (#366).
    by_search = block["stopped"] != ["rule_layout"]
    if (block["search_cut_short"] and by_search
            and scope.deadline.why == build_deadline.DEADLINE):
        warnings.append(
            f"build_budget_seconds={scope.seconds:g}: the schematic search was cut short "
            f"at its deadline ({block['search_deadline_seconds']:g} s; stopped: "
            f"{', '.join(block['stopped'])}). The sheet is the best found so far, not "
            f"the best of a full search, and two such builds of one spec can differ. "
            f"{_repair_said(repair)} "
            f"Rebuild with a larger budget for a fuller search.")
    if not block["within"]:
        warnings.append(
            f"build_budget_seconds={scope.seconds:g}: the build took {elapsed:g} s, over "
            f"its budget (the search stops between builds, never inside one, and a "
            f"stretch longer than any it had timed cannot be foreseen).{_unchecked_said(quiet)}")
    return {**result, "build_budget": block, "warnings": warnings}


def _block(scope: BudgetScope) -> tuple[dict, dict | None, dict | None]:
    """``(build_budget block, its repair report, its longest unchecked stretch)`` as of
    now, for a result or a refusal."""
    elapsed = round(_clock() - scope.start, 1)
    dl = build_deadline.report(scope.deadline) or {}
    block = {"seconds": scope.seconds, "elapsed_seconds": elapsed,
             "within": elapsed <= scope.seconds,
             "search_deadline_seconds": round(scope.search_end(), 1),
             "search_cut_short": bool(dl.get("hit")), "stopped": dl.get("stopped", []),
             "board_first": scope.board_first}
    repair = build_deadline.repair_report(scope.deadline)
    if repair is not None:                                       # #669
        block["repair"] = repair
    quiet = build_deadline.unchecked(scope.deadline)
    if quiet is not None:                                        # #768
        block["longest_unchecked"] = quiet
    return block, repair, quiet
