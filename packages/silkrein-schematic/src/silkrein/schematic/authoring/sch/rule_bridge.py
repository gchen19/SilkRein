"""The rule layout (:mod:`..rule_layout`) as an engine of ``build_project`` (#366).

:func:`draw_sheet` writes one sheet with everything a sheet of the search engine carries: the
page and its title block, the spec's remarks, the hidden net fields, the class flags.
:func:`write_lock` then writes the same position lock, and :func:`by_hand` reads from it
which parts somebody moved.

**The mark in the lock.** The lock's ``last_emitted_hash`` tells a hand move from the last
build only: the next build writes the moved position as its own. So a build that may use the
rule layout also stamps ``sheet_layout`` on the lock, ``{"drawn_by", "hand_placed", "shift"}``.
``hand_placed`` keeps a part once moved by hand until ``preserve_edits=False``, or until the
layout itself puts it there; ``shift`` is how far the sheet stands from the middle of its page.
A lock without the mark comes from an older version or from ``sheet_layout="search"``; nobody
can tell what its owner moved, so its sheet stays with the search engine.
"""
from __future__ import annotations

import json
import re
import statistics
from collections import Counter
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from silkrein.core.authoring.sch.pose import schematic_view
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from .. import rule_layout
from ..lockfile import (
    Lock,
    _stamp,
    extract_part_mirrors,
    extract_part_positions,
    extract_unit_poses,
    load_lock,
    lock_path_for,
    position_hash,
    save_lock,
    unit_name,
)
from .emit import net_intent_properties
from .gd_bridge import _lock_frame, _refresh_lock
from .netclass_flags import add_netclass_flags
from .sheets_block import sheet_metadata, sheet_paper

LOCK_KEY = "sheet_layout"
#: The generator that ``compose_sheets`` names in the header of its pages.
COMPOSED_BY = "silkrein_compose"


# --- the lock -----------------------------------------------------------------

def is_composed(sch_path: Path | str) -> bool:
    """Whether ``compose_sheets`` wrote this page, by the generator in its header."""
    try:
        with Path(sch_path).open(encoding="utf-8", errors="replace") as page:
            head = page.read(400)
    except OSError:
        return False
    return re.search(rf'\(generator\s+"{COMPOSED_BY}"\)', head) is not None


def read_mark(sch_path: Path | str) -> dict | None:
    """The mark on the lock of a sheet, ``None`` when there is no lock or no mark."""
    try:
        mark = json.loads(lock_path_for(sch_path).read_text()).get(LOCK_KEY)
    except (OSError, ValueError, AttributeError):
        return None
    return mark if isinstance(mark, dict) else None


def stamp_mark(sch_path: Path | str, drawn_by: str, hand_placed, shift=(0.0, 0.0),
               cut_short: str = "") -> None:
    """Put the mark on the lock of a sheet. Nothing happens without a lock. ``cut_short``: what
    ended the search for it early, for a build that keeps the sheet."""
    mark = {"drawn_by": drawn_by, "hand_placed": sorted(hand_placed)}
    if any(shift):
        mark["shift"] = [round(float(v), 4) for v in shift]
    if cut_short:
        mark["cut_short"] = cut_short
    _stamp(lock_path_for(sch_path), {LOCK_KEY: mark})


@dataclass(frozen=True)
class ByHand:
    """What somebody changed on a sheet: ``poses``, ``{ref: ((x, y), rotation, mirror)}`` as the
    file has them (one gate of a package under its name in the lock, ``U1#u2``), and ``shift``,
    how far the sheet was moved as a whole. ``others`` are the positions of the parts that stand
    where a build put them."""

    poses: Mapping[str, tuple] = field(default_factory=dict)
    shift: tuple[float, float] = (0.0, 0.0)
    others: Mapping[str, tuple] = field(default_factory=dict)


def by_hand(sch_path: Path | str) -> ByHand:
    """The parts somebody moved, turned or mirrored on the sheet since a build drew it, those
    of earlier rebuilds included."""
    lock = load_lock(lock_path_for(sch_path))
    prior = lock.parts
    if not prior:
        return ByHand()
    here, mirrors = extract_part_positions(sch_path), extract_part_mirrors(sch_path)
    for name, (at, rot, mirror) in extract_unit_poses(sch_path).items():
        if name in prior:
            here[name], mirrors[name] = (at, rot), mirror
    dx, dy = _lock_frame(here, lock) or (0.0, 0.0)
    mark = read_mark(sch_path) or {}
    held = set(mark.get("hand_placed") or ())
    for ref, ((x, y), rot) in here.items():
        entry = prior.get(ref)
        if entry and (position_hash((x - dx, y - dy), rot) != entry.last_emitted_hash
                      or mirrors.get(ref) != entry.mirror):
            held.add(ref)
    shift = (0.0, 0.0)
    if mark.get("drawn_by") == "rule":  # the lock of the search engine is in a frame of its own
        old = mark.get("shift") or (0.0, 0.0)
        shift = (round(old[0] + dx, 4), round(old[1] + dy, 4))
    return ByHand({r: (*here[r], mirrors.get(r)) for r in sorted(held) if r in here}, shift,
                  {r: at for r, (at, _rot) in here.items() if r not in held})


@contextmanager
def handed_over(sch_path: Path | str, poses: Mapping[str, tuple]):
    """While the search engine draws a sheet that the rule layout drew before, the lock holds the
    parts moved by hand and no other: the places of the rest were chosen for other wires. The
    lock is put back when the engine fails."""
    path = lock_path_for(sch_path)
    before, prior = path.read_text(), load_lock(path).parts
    save_lock(path, Lock(parts={
        ref: replace(prior[ref], at_mm=at, rotation_deg=rot, mirror=mirror,
                     last_emitted_hash=position_hash(at, rot))
        for ref, (at, rot, mirror) in poses.items() if ref in prior}))
    try:
        yield
    except BaseException:
        path.write_text(before)
        raise


def write_lock(sch_path: Path | str, drawing, circuit, *, preserve_edits: bool) -> Path | None:
    """The position lock of a drawn sheet, by the rule of the search engine; its path, or
    ``None`` when none was written."""
    lock = lock_path_for(sch_path)
    placed = {name: drawing.parts[r] for name, r in _lock_names(drawing).items()}
    return lock if _refresh_lock(lock, placed, circuit, preserve_edits=preserve_edits) else None


def _lock_names(drawing) -> dict[str, str]:
    """``{name in the lock: name in the drawing}``."""
    return {unit_name(p.ref, p.unit) if r in drawing.units else r: r
            for r, p in drawing.parts.items()}


def shown(names) -> str:
    """Names of the lock as a reader finds them on the sheet: ``U1#u2`` is ``U1B``."""
    cut = (name.partition("#u") for name in sorted(names))
    return ", ".join(ref + (rule_layout.unit_letters(int(unit)) if unit else "")
                     for ref, _at, unit in cut)


# --- the sheet ----------------------------------------------------------------

def layout_spec(spec: dict, extra_lib_symbols: dict | None = None) -> dict:
    """The spec as the rule layout reads it: the schematic's own poses, the caller's symbols,
    one entry for a package that the spec lists once per unit, with the ``units`` it lists (the
    layout finds those it wires by itself), and nodes on every net."""
    out = dict(schematic_view(spec))
    out["nets"] = [{"nodes": [], **n} for n in out.get("nets") or ()]
    if extra_lib_symbols:
        out["_lib_symbols"] = {**(spec.get("_lib_symbols") or {}), **extra_lib_symbols}
    first = {}
    for part in out.get("parts") or ():
        first.setdefault(str(part.get("ref")), part)
    if len(first) != len(out.get("parts") or ()):
        units = rule_layout.listed_units(out["parts"])
        out["parts"] = [{k: v for k, v in p.items() if k != "unit"}
                        | ({"units": sorted(units[r])} if r in units else {})
                        for r, p in first.items()]
    return out


def _flagged(drawing, circuit, renamed) -> set[str]:
    """The nets that get a PWR_FLAG: those that need one, but the spec's own word counts.
    ``renamed``: ``{net of the spec: its name on the sheet}``."""
    asked = {renamed.get(n.name, n.name): n.pwr_flag for n in circuit.nets}
    need = set(rule_layout.undriven_nets(drawing))
    return {n for n in need | {n for n, v in asked.items() if v} if asked.get(n) is not False}


@dataclass(frozen=True)
class Sheet:
    """A drawn sheet: the drawing as it stands on its page, or ``None``, the report on it, and
    ``hand``, what of the hand moves the next build has to know."""

    drawing: rule_layout.Drawing | None
    report: rule_layout.Report
    hand: ByHand = field(default_factory=ByHand)


def _settled(drawing, hand: ByHand) -> tuple[float, float]:
    """How far the drawing goes so that the parts nobody moved stand where they stood: a part
    put beside its neighbours stays beside them when the circuit has grown."""
    gone = [tuple(round(a - b, 4) for a, b in zip(at, drawing.parts[r].at_mm, strict=True))
            for r, at in sorted(hand.others.items())] if hand.poses else []
    if not gone:
        return hand.shift
    move, votes = Counter(gone).most_common(1)[0]
    if votes > 1:
        return move
    return tuple(statistics.median_low(v) for v in zip(*gone, strict=True))


def _with_hand(result, drawing, hand: ByHand) -> Sheet:
    """The drawing with the moved parts where they were put, and the report on it as it is
    then. A part that the layout puts at the same place by itself is no longer held. ``hand``
    speaks the names of the lock, the drawing those of its bodies."""
    names = _lock_names(drawing)
    hand = replace(hand, **{f: {names[r]: v for r, v in getattr(hand, f).items() if r in names}
                            for f in ("poses", "others")})
    drawing = rule_layout.shifted(drawing, *(shift := _settled(drawing, hand)))
    poses = {r: p for r, p in hand.poses.items() if p != (
        drawing.parts[r].at_mm, drawing.parts[r].rotation_deg, drawing.parts[r].mirror)}
    held = rule_layout.hold(drawing, poses)
    report, before = result.check(held), result.report
    missed = {r.id for r in report.missed} - {r.id for r in before.missed}
    worse = {k for k, n in report.faults.items() if n > before.faults.get(k, 0)}
    return Sheet(held, replace(report, by_hand=(*sorted(missed), *sorted(worse))),
                 ByHand({name: poses[r] for name, r in names.items() if r in poses}, shift))


def draw_sheet(spec: dict, out: Path, *, sheet_uuid: str, project: str,
               max_parts: int | None, max_seconds: float,
               hand: ByHand | None = None, asked: Callable[[], bool] | None = None,
               accept: Callable[[Sheet], bool] | None = None,
               finish: Callable | None = None, max_evals: int = rule_layout.MAX_EVALS) -> Sheet:
    """Draw ``spec`` (see :func:`layout_spec`) into the file ``out``, with the parts of ``hand``
    where they were put. The result's drawing stands where it stands on the page; without one no
    file is written. ``asked()``, once true, ends the search like the clock does; but first
    ``accept(sheet)`` is asked about the sheet as it is then, in ``out``, and a no lets the search
    go on for a while. When that sheet is the last, accepted or not, it is returned and its file
    left as ``accept`` left it.
    ``finish(drawing, doc)`` gives both back as they shall be written; ``max_evals`` is the effort.
    Raises ``CannotHoldError`` when a moved part cannot be wired."""
    shown = []  # the sheet ``accept`` was asked about

    def good(result) -> bool:
        try:
            shown[:] = [(result.drawing, _written(
                result, spec, out, sheet_uuid, project, hand, finish))]
        except rule_layout.CannotHoldError:
            return False
        return accept(shown[0][1])

    result = rule_layout.draw(spec, max_parts=max_parts, max_evals=max_evals,
                              max_seconds=max_seconds, asked=asked, accept=accept and good)
    if shown and result.drawing is shown[0][0]:
        return shown[0][1]
    if result.drawing is None:
        return Sheet(None, result.report)
    return _written(result, spec, out, sheet_uuid, project, hand, finish)


def _written(result, spec: dict, out: Path, sheet_uuid: str, project: str,
             hand: ByHand | None, finish: Callable | None = None) -> Sheet:
    """The sheet of a drawing, written into the file ``out``."""
    circuit = parse_spec(spec, strict=False)
    refs = {p.ref for p in result.drawing.parts.values()}
    names = result.report.renamed         # a property is found by the name the sheet has
    nets = [{**n, "name": names.get(n["name"], n["name"])} for n in spec.get("nets") or ()]
    doc = rule_layout.Document(
        sheet_uuid=sheet_uuid, project=project, paper=sheet_paper(circuit),
        metadata=sheet_metadata(circuit), annotations=tuple(circuit.annotations or ()),
        fields=net_intent_properties(nets, refs))
    drawing, doc = rule_layout.page(result.drawing, doc)
    sheet = Sheet(drawing, result.report)
    if hand is not None and (hand.poses or any(hand.shift)):
        sheet = _with_hand(result, drawing, hand)
    flags = _flagged(sheet.drawing, circuit, result.report.renamed)
    if finish is not None:
        drawing, doc = finish(sheet.drawing, doc)
        sheet = replace(sheet, drawing=drawing)
    text = rule_layout.sheet_text(sheet.drawing, flags, doc)
    out.write_text(text, encoding="utf-8")
    add_netclass_flags(out, [(n.name, n.length_class, n.nodes) for n in circuit.nets
                             if n.length_class])
    return sheet
