"""``draw``: a spec in, a drawing and a report out."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from silkrein.parts.authoring.symbol_text import symbol_snapshot

from . import clock
from .captions import FAULTS
from .counts import metrics
from .emission import with_flag_wires
from .layout import MAX_EVALS, NoDrawing, lay_out
from .likeness import drawn_alike
from .reading import Reading, Substitution
from .rules import Rule, check_rules
from .search import Stop
from .sheet import Drawing

#: How large a sheet ``auto`` gives to this layout: the owner's decision. Of ten sheets with 16 to
#: 25 parts, drawn by lot, the owner accepted six at first and all ten after three rounds of rules,
#: which were made from those same sheets (``experiments/part_limit_1006/RESULTS.md``). One that
#: the layout declines costs its time on top of the search engine's.
MAX_PARTS = 25
MAX_SECONDS = 120.0


@dataclass(frozen=True)
class Report:
    """What was done with a spec. ``declined`` is empty when there is a drawing, else the reason
    there is none; the fields after it are filled as far as the work got."""

    declined: str = ""
    kinds: Mapping[str, str] = field(default_factory=dict)  # ref -> what the part is
    substitutions: tuple[Substitution, ...] = ()  # parts drawn with another symbol
    unknown: Mapping[str, str] = field(default_factory=dict)  # ref -> why nobody can name it
    rules: tuple[Rule, ...] = ()
    exceptions: Mapping[str, str] = field(default_factory=dict)  # "U1.3" -> why it left its side
    hidden: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # ref -> open unnamed pads
    notes: tuple[str, ...] = ()  # written on the sheet
    joined_by_name: tuple[str, ...] = ()  # nets with a name in place of a wire
    like: tuple[tuple[tuple[str, ...], bool], ...] = ()  # groups of like channels: drawn alike?
    unnamed: tuple[str, ...] = ()  # nets whose name the sheet does not show: KiCad names them
    renamed: Mapping[str, str] = field(default_factory=dict)  # net of the spec -> name on the sheet
    left_out: Mapping[str, Mapping] = field(default_factory=dict)  # ref -> {unit: pads}, not drawn
    faults: Mapping[str, int] = field(default_factory=dict)  # drawing faults left, by kind
    retries: tuple[str, ...] = ()  # errors an earlier try ran into
    evaluated: int = 0  # drawings tried
    seconds: float = 0.0
    cut_short: str = ""  # "deadline" or "stop_requested": the best found when the search was ended
    by_hand: tuple[str, ...] = ()  # rules and faults that only the parts moved by hand cause

    @property
    def missed(self) -> tuple[Rule, ...]:
        """The rules the drawing breaks."""
        return tuple(r for r in self.rules if r.met is False)


@dataclass(frozen=True)
class Result:
    """A drawing, or ``None`` with the reason in ``report.declined``."""

    drawing: Drawing | None
    report: Report
    check: Callable[[Drawing], Report] | None = None  # the report on a changed copy of `drawing`


def _refused(spec, max_parts):
    """Why a spec is not even tried, or an empty text."""
    count = len({str(p.get("ref")) for p in spec.get("parts") or ()})
    if not count or not spec.get("nets"):
        return "the spec has no parts or no nets"
    if max_parts is not None and count > max_parts:
        return f"{count} parts; the rule layout draws sheets of up to {max_parts}"
    return ""


def _reason(error):
    if isinstance(error, clock.OutOfTimeError):
        return "the time ran out before the drawing was finished"
    if isinstance(error, NoDrawing):
        return f"no arrangement was free of faults: {error}"
    if isinstance(error, LookupError):  # without the folders of this machine
        return f"a symbol is missing: {str(error).partition(' not found')[0]}"
    return f"the spec cannot be drawn: {error}"


def draw(
    spec: Mapping,
    *,
    max_parts: int | None = MAX_PARTS,
    max_evals: int = MAX_EVALS,
    max_seconds: float | None = MAX_SECONDS,
    asked: Callable[[], bool] | None = None,
    accept: Callable[[Result], bool] | None = None,
) -> Result:
    """Draw a circuit spec by the rules. ``max_evals`` bounds the drawings tried for each group
    of joined parts; the same spec then gives the same drawing on every machine. ``max_seconds``
    bounds the time of the search, and ``asked()``, once true, ends it too: the drawing is then
    the best found so far, finished and checked like any other, and ``report.cut_short`` says what
    ended the search. Finishing and checking come on top, within the limit of :mod:`.clock`: a
    sheet that takes longer is declined, but one that is right already is kept when only the tries
    for its texts are late. ``None`` lifts a limit.

    ``accept(result)`` is asked once, about the drawing a request to stop would give. When it says
    no, the search goes on where it was, for :data:`.search.GRACE` seconds at most; without time for
    that (:data:`.search.WHOLE`) the refused drawing is the result."""
    start = time.monotonic()
    known: dict = {}

    def declined(why):
        return Result(None, Report(why, seconds=round(time.monotonic() - start, 3), **known))

    why = _refused(spec, max_parts)
    if why:
        return declined(why)
    stop = Stop(None if max_seconds is None else start + max_seconds, asked)
    with symbol_snapshot(), clock.limit(start, max_seconds):
        try:
            reading = Reading(spec)
            known = {
                "kinds": {r: p.kind for r, p in reading.whole.items()},
                "substitutions": tuple(reading.substitutions),
                "unknown": reading.unknown,
                "renamed": reading.renamed,
            }
            got = lay_out(reading, reading.source, max_evals, stop, accept and (
                lambda got: accept(_result(got, start, known))))
        except (LookupError, ValueError, NoDrawing, clock.OutOfTimeError) as e:
            return declined(_reason(e))
        except Exception as e:  # a fault of the layout must not cost the caller the sheet
            return declined(f"internal error, please report it: {type(e).__name__}: {e}")
        return _result(got, start, known)


def _result(got, start, known) -> Result:
    """The drawing with what the checks say of it, however late it is."""
    d, model, trace = got
    known = {**known, "renamed": model.reading.renamed}  # signals may have got a name since
    with clock.limit(start, None):
        found = _found(d, model, trace)
    report = Report(
        exceptions={f"{d.parts[r].ref}.{p}": why for (r, p), why in sorted(model.strays.items())},
        hidden={r: pads for r, box in model.plan.items() if (pads := box.hidden())},
        left_out=d.left_out,
        joined_by_name=tuple(sorted({*trace["cut"], *trace["at_pins"]})),
        retries=tuple(trace["raised"]),
        evaluated=trace["evals"],
        cut_short=trace["cut_short"],
        seconds=round(time.monotonic() - start, 3),
        **known,
        **found,
    )
    return Result(d, report, lambda e: replace(report, **_found(e, model, trace)))


def _found(d, model, trace):
    """What the checks say of a drawing, by the names of the report's fields."""
    counts, flagged = metrics(d)["counts"], metrics(with_flag_wires(d))["counts"]
    named = {n for n, *_ in (*d.labels, *d.powers)} | {n for ns, *_ in d.buses for n in ns}
    return {
        "rules": check_rules(d, model, [*trace["notes_left"], *trace["regions_left"]]),
        "faults": counts | {k: flagged[k] for k in FAULTS if k in flagged},
        "notes": tuple(t for t, _at in d.notes),
        "like": tuple(drawn_alike(model, d)),
        "unnamed": tuple(sorted({n["name"] for n in model.source["nets"]} - named)),
    }
