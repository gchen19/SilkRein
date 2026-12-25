"""Deterministic work bounds over the schematic stage (SR-3114, from SR-2573).

A sch_gd build spends its time in score-gated loops: try a move, rebuild and score
the whole sheet, keep or undo. Every loop is finite, but until SR-3114 only the
legibility refine (SR-1865) and lever selection (SR-708, SR-2573) had a ceiling, so a
sheet with many glyphs, labels or runs ran for hours and nothing said where.

**What is counted.** Units of work — candidate moves tried, runs repaired, candidate
builds — and never seconds (SR-708, ``test_budget_is_not_wall_clock``): where a pass
stops is a function of the spec alone, on any box under any load. Counts are per
stage INVOCATION (one pass of the pipeline, one serialize, one promotion), memo hits
included, so a warm process stops where a cold one does. A unit's cost still grows
with the sheet; a count bounds how many are paid for, not how long one takes.

**On hitting a bound** the stage stops offering moves. Every loop is keep-or-undo, so
the sheet it leaves is the best state accepted so far; ERC, the lethal scans and the
netlist partition run on it as on any other sheet. The one place with no such state is
the pin-tip declash running out of rounds with pin tips still on one point: that
merges nets, and the build is refused on it as before — now naming the stage.

**Reporting.** Each pass has a ledger (``RunResult.work``): every bounded stage that
ran, its count, limit and whether it was hit. ``build_sch`` / ``build_project`` return
it as ``work_bound`` and add one warning per hit (:func:`warnings`).

**The one clock (#768).** A budgeted build already depends on the clock
(``build_deadline``). For the passes over the sheet that is written, the stages in
:data:`CLOCKED` also stop when that build's deadline has passed (:func:`cut`): each of
their units is a score of the whole sheet, and on a large sheet they ran for minutes
after the deadline. With no timed deadline open, and in every frame the search judges,
:func:`cut` is False and nothing here reads a clock.

``LIMITS`` is the whole policy. Measured counts and margins are beside each entry; no
sheet shipped by the repo reaches one (the refine's, older than this module, is the
one that some do).
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from . import build_deadline

#: stage -> (limit, unit). The comment is the largest count of any default build measured
#: for SR-3114 (the 101 goldens, the three BGA fixtures, held_out, dense_corpus, the
#: hierarchy goldens, the round 6-7 authoring specs). Every limit is at least 4 times it,
#: so no default build changes; LETHAL-prone repairs that run a handful of times get a
#: floor of 20 to 100. What a unit costs is in the stage (a glyph move is one to three
#: full-sheet scores).
LIMITS: dict[str, tuple[int, str]] = {
    "power_glyph_pierce": (8_000, "glyph moves tried"),         # 1810, kit
    "glyph_off_label": (100, "glyph moves tried"),              # 20, kit
    "glyph_label_refine": (6_000, "glyph/label moves tried"),   # 1214, tps546c23
    "crossing_reroute": (600, "hop reroutes tried"),            # 124, interf_u
    "pin_stub_maze": (50, "raking runs tried"),                 # 5, afe4ch
    "member_body_repair": (50, "cut runs tried"),               # 5, kit
    "label_column_bus": (60, "label columns tried"),            # 8, ltm4644
    "power_column_bus": (80, "glyph columns tried"),            # 14, daq_node
    "trunk_to_label": (60, "tied nets tried"),                  # 14, kit
    "host_nudge": (100, "host moves tried"),                    # 9, mcu_with_12_decouplers
    "divider_restack": (20, "dividers tried"),                  # 1, bq25622_planes
    "interior_pin_leaders": (200, "labels tried"),              # 0: lever-only
    "label_uncross": (100, "label moves tried"),                # 5, bga216
    "glyph_clear_for_flip": (24, "glyph moves tried"),          # #438: 2, tps546c25
    "flag_body_clear": (40, "flag poses tried"),                # #26: 2, solar_charger_full
    "bus_run": (20, "parallel runs tried"),                     # SR-3146: 1, rp2040_min E_opus
    "trunk_destrike": (40, "striking nets tried"),              # SR-3292: MAX_NETS is 8
    "emit_pierce_clear": (200, "pierced glyphs tried"),         # 44, kit
    "one_global_label": (8_000, "label choices scored"),        # 1895, kit
    "place_reruns": (12, "pipeline re-runs"),                   # 1, draw_corpus
    "lever_candidates": (180, "candidate builds"),              # 36, timer_555_pwm
    "lever_work": (1_200_000, "units over all candidate builds"),  # 255357, solar_mcu_display
}


#: The stages a build's deadline also ends, on the sheet that is written (#768): the two
#: whose unit is a score of the whole shipped sheet, nested (a destrike trial runs one
#: whole promotion). Measured on a 56-part sheet: 257 s and 25 s after a 70 s build.
CLOCKED = frozenset({"trunk_destrike", "one_global_label"})


def cut(name: str) -> bool:
    """Has the build's deadline ended ``name`` (:data:`CLOCKED`, the written sheet only)?
    The stage then stops as at its limit; ``build_budget.stopped`` names it."""
    return name in CLOCKED and build_deadline.overdue(name)


@dataclass
class Ledger:
    """What one pass spent: ``stages[name] = {count, limit, unit, hit}``.

    ``count`` is the largest invocation's (a stage may run more than once in a pass:
    serialize does), ``total`` every unit taken, in any stage."""
    stages: dict = field(default_factory=dict)
    total: int = 0
    candidate_hits: dict = field(default_factory=dict)

    def note(self, name: str, count: int, limit: int | None, unit: str, hit: bool) -> None:
        row = self.stages.setdefault(
            name, {"count": 0, "limit": limit, "unit": unit, "hit": False})
        if count >= row["count"]:
            row["count"], row["limit"] = count, limit
        row["hit"] = row["hit"] or hit


class _Count:
    """One stage invocation's count against its limit."""

    __slots__ = ("limit", "n", "name", "unit")

    def __init__(self, name: str):
        self.name = name
        self.limit, self.unit = LIMITS[name]
        self.n = 0

    def take(self) -> bool:
        """Charge one unit. False — and the hit on record — once the limit is spent."""
        if cut(self.name):                      # #768: the clock, not the count
            return False
        ok = self.n < self.limit
        if ok:
            self.n += 1
            spend(1)
        _LEDGER.get().note(self.name, self.n, self.limit, self.unit, not ok)
        return ok


_NO_PASS = Ledger()          # outside any pass: counted nowhere a result can read
_LEDGER: ContextVar[Ledger] = ContextVar("sch_gd_work_ledger", default=_NO_PASS)
_ACTIVE: ContextVar[dict | None] = ContextVar("sch_gd_work_active", default=None)
_TALLIES: ContextVar[tuple] = ContextVar("sch_gd_work_tallies", default=())
_RERUNS: ContextVar[dict | None] = ContextVar("sch_gd_work_reruns", default=None)


# -- counting ----------------------------------------------------------------

def spend(n: int) -> None:
    """Add ``n`` units to the pass and to every open :func:`tally`."""
    _LEDGER.get().total += n
    for t in _TALLIES.get():
        t[0] += n


def within(name: str, items: Iterable) -> Iterator:
    """``items`` while the stage's limit lasts — one unit each, one fresh count."""
    count = _Count(name)
    for item in items:
        if not count.take():
            return
        yield item


@contextmanager
def stage(name: str) -> Iterator[None]:
    """One invocation of ``name``; :func:`take` / :func:`each` inside it charge its
    count. Also a decorator."""
    token = _ACTIVE.set({**(_ACTIVE.get() or {}), name: _Count(name)})
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def take(name: str) -> bool:
    """Charge one unit of the open ``name`` stage; False when it is spent. Outside the
    stage (a helper called on its own) there is nothing to bound: True."""
    count = (_ACTIVE.get() or {}).get(name)
    return True if count is None else count.take()


def each(name: str, items: Iterable) -> Iterator:
    """``items`` while :func:`take` allows — for a loop nested in an open stage."""
    for item in items:
        if not take(name):
            return
        yield item


def spent(name: str) -> bool:
    """Is the open ``name`` stage out of units? Asked only where more are wanted, so a
    True is a hit and goes on record as one."""
    count = (_ACTIVE.get() or {}).get(name)
    return count is not None and (cut(name) or (count.n >= count.limit and not count.take()))


# -- passes and results ------------------------------------------------------

def begin_pass() -> None:
    """A new pipeline pass: a fresh ledger (``_stage_prepare``). A re-run keeps the
    count of re-runs so far, and whether the pass that asked for it was the last."""
    prev, new = _LEDGER.get(), Ledger()
    for kind, n in (_RERUNS.get() or {}).items():
        if kind in LIMITS:
            limit, unit = LIMITS[kind]
            hit = prev.stages.get(kind, {}).get("hit", False)
            new.note(kind, min(n, limit), limit, unit, hit)
    _LEDGER.set(new)
    spend(1)                                   # the pass itself


def charge_served(res) -> None:
    """A build served from a memo costs what building it did: :class:`Sweep` must not
    read a warm process as a cheaper one."""
    total = getattr(getattr(res, "work", None), "total", 0)
    for t in _TALLIES.get():
        t[0] += total


def end_pass() -> Ledger:
    """The finished pass's ledger, for its ``RunResult``. What runs after it — a
    selector lens serializing some other build, say — is not this pass's work."""
    done = _LEDGER.get()
    _LEDGER.set(Ledger())
    return done


def note_rounds(name: str, rounds: int, limit: int, hit: bool) -> None:
    """A re-entry that counts its own rounds (the pin-tip declash) reports them here."""
    _LEDGER.get().note(name, rounds, limit, "pipeline re-runs", hit)


def note(name: str, count: int, limit: int | None, unit: str, hit: bool) -> None:
    """A stage that keeps its own count (the refine, SR-1865) reports it here."""
    spend(count)
    _LEDGER.get().note(name, count, limit, unit, hit)


@contextmanager
def on(res) -> Iterator[None]:
    """Charge ``res``'s own ledger: the ship-time passes run after the build, when the
    running ledger may be a later candidate's."""
    ledger = getattr(res, "work", None)
    token = _LEDGER.set(ledger if isinstance(ledger, Ledger) else Ledger())
    try:
        yield
    finally:
        _LEDGER.reset(token)


@contextmanager
def tally() -> Iterator[list]:
    """``[n]``: every unit spent inside, in any pass."""
    t = [0]
    token = _TALLIES.set((*_TALLIES.get(), t))
    try:
        yield t
    finally:
        _TALLIES.reset(token)


@contextmanager
def rerun(kind: str) -> Iterator[None]:
    """One pipeline re-entry of ``kind`` (they nest: a re-run is a call)."""
    depth = _RERUNS.get() or {}
    token = _RERUNS.set({**depth, kind: depth.get(kind, 0) + 1})
    try:
        yield
    finally:
        _RERUNS.reset(token)


def rerun_allowed(kind: str) -> bool:
    """May the pass that just ran re-enter once more? Records the re-entries so far."""
    n, (limit, unit) = (_RERUNS.get() or {}).get(kind, 0), LIMITS[kind]
    _LEDGER.get().note(kind, min(n, limit), limit, unit, n >= limit)
    return n < limit


# -- lever selection ---------------------------------------------------------

class Sweep:
    """One lever selection's spend: candidate builds, and the units inside them.

    Both are charged per EVALUATION (:meth:`charge` takes the recorded cost of a build
    served from the memo), so a warm ``_BUILD_CACHE`` cannot buy a longer search."""

    def __init__(self):
        self.candidates = 0
        self.failed = 0                       # admitted builds that raised (#498)
        self.stops: list[dict] = []           # ``search_stops`` rows of this selection
        self.work = 0
        self.hit: list[str] = []
        self.stage_hits: dict[str, int] = {}

    def admit(self) -> bool:
        for name, n in (("lever_candidates", self.candidates), ("lever_work", self.work)):
            if n >= LIMITS[name][0] and name not in self.hit:
                self.hit.append(name)
        if not self.hit:
            self.candidates += 1
        return not self.hit

    def charge(self, cost: int, res=None) -> None:
        self.work += cost
        for name, row in getattr(getattr(res, "work", None), "stages", {}).items():
            if row["hit"]:
                self.stage_hits[name] = self.stage_hits.get(name, 0) + 1

    def rows(self) -> dict:
        return {name: {"count": n, "limit": LIMITS[name][0], "unit": LIMITS[name][1],
                       "hit": name in self.hit}
                for name, n in (("lever_candidates", self.candidates),
                                ("lever_work", self.work))}


_SWEEP: ContextVar[Sweep | None] = ContextVar("sch_gd_work_sweep", default=None)


@contextmanager
def sweeping() -> Iterator[Sweep]:
    s = Sweep()
    token = _SWEEP.set(s)
    try:
        yield s
    finally:
        _SWEEP.reset(token)


def sweep() -> Sweep | None:
    return _SWEEP.get()


def note_sweep(res, swept: Sweep | None) -> None:
    """Put a selection's spend on the ledger of the build it shipped, with the bounds
    its CANDIDATES hit (a candidate that stopped early was judged as it stood)."""
    ledger = getattr(res, "work", None)
    if swept is None or not isinstance(ledger, Ledger):
        return
    ledger.stages.update(swept.rows())
    ledger.candidate_hits = dict(sorted(swept.stage_hits.items()))


# -- reports -----------------------------------------------------------------

def report(res) -> dict:
    """The ``work_bound`` block of one sheet: ``{ok, hits, stages}`` — plus
    ``candidate_hits`` (``{stage: candidate builds}``) when lever selection judged
    builds that had themselves stopped on a bound."""
    ledger = getattr(res, "work", None)
    stages = getattr(ledger, "stages", {})
    candidate_hits = getattr(ledger, "candidate_hits", {})
    hits = [{"stage": name, "count": row["count"], "limit": row["limit"],
             "unit": row["unit"]} for name, row in sorted(stages.items()) if row["hit"]]
    return {"ok": not hits, "hits": hits,
            "stages": {name: dict(row) for name, row in sorted(stages.items())},
            **({"candidate_hits": dict(sorted(candidate_hits.items()))}
               if candidate_hits else {})}


def merged(sheets: dict[str, dict]) -> dict:
    """The ``work_bound`` block of a hierarchy: each sheet's, and every hit named with
    its sheet."""
    hits = [{"sheet": name, **h} for name, b in sheets.items() for h in b.get("hits", ())]
    return {"ok": not hits, "hits": hits, "sheets": sheets}


def not_run(reason: str) -> dict:
    """The block of a build that ran no schematic stage — no ``ok``: nothing was bounded,
    which is not the same as nothing was hit."""
    return {"ran": False, "reason": reason, "hits": [], "stages": {}}


def warnings(blk: dict | None) -> list[str]:
    """One build warning per hit."""
    out = []
    for h in (blk or {}).get("hits", ()):
        where = f" on sheet {h['sheet']!r}" if "sheet" in h else ""
        out.append(f"schematic work bound hit{where}: stage {h['stage']!r} stopped at "
                   f"{h['count']} of {h['limit']} {h['unit']}; {_EFFECT.get(h['stage'], _KEPT)}")
    return out


#: why a ``place`` entry was declined when ``place_reruns`` ran out
PLACE_BOUND = ("declined by the schematic work bound: each declined 'place' re-runs the "
               "pipeline, and the re-runs are used up")

_KEPT = "the sheet keeps the best state reached so far and may be less legible"
_EFFECT = {
    "lever_candidates": "the levers are the best of the candidates built, not of all of them",
    "lever_work": "the levers are the best of the candidates built, not of all of them",
    "one_global_label": "the remaining nets took their first label choice, the others unscored",
    "place_reruns": "every remaining 'place' entry was declined",
    "flag_body_clear": "a global flag may still be printed into a part",
    "bus_run": "the remaining parallel runs stay wires",
    "cluster_clearance": "two cluster frames may still overlap",
    "pin_tip_declash": "pin tips of different nets may still coincide (a net merge)",
}
