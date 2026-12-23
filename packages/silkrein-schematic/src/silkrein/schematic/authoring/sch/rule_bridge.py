"""The rule layout (:mod:`..rule_layout`) as an engine of ``build_project`` (#366).

:func:`draw_sheet` writes one sheet with everything a sheet of the search engine carries: the
page and its title block, the spec's remarks, the hidden net fields, the class flags.
:func:`write_lock` then writes the same position lock, and :func:`by_hand` reads from it
which parts somebody moved.

**The mark in the lock.** The lock's ``last_emitted_hash`` tells a hand move from the last
build only: the next build writes the moved position as its own. So a build that may use the
rule layout also stamps ``sheet_layout`` on the lock, ``{"drawn_by", "hand_placed"}``, and
``hand_placed`` keeps every part once moved by hand until ``preserve_edits=False``. A lock
without the mark comes from an older version or from ``sheet_layout="search"``; nobody can tell
what its owner moved, so its sheet stays with the search engine.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from silkrein.core.authoring.sch.pose import schematic_view
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from .. import rule_layout
from ..lockfile import (
    _stamp,
    extract_part_mirrors,
    extract_part_positions,
    extract_unit_poses,
    load_lock,
    lock_path_for,
    position_hash,
    unit_name,
)
from .emit import net_intent_properties
from .gd_bridge import _lock_frame, _refresh_lock
from .netclass_flags import add_netclass_flags
from .sheets_block import sheet_metadata, sheet_paper

LOCK_KEY = "sheet_layout"


# --- the lock -----------------------------------------------------------------

def read_mark(sch_path: Path | str) -> dict | None:
    """The mark on the lock of a sheet, ``None`` when there is no lock or no mark."""
    try:
        mark = json.loads(lock_path_for(sch_path).read_text()).get(LOCK_KEY)
    except (OSError, ValueError, AttributeError):
        return None
    return mark if isinstance(mark, dict) else None


def stamp_mark(sch_path: Path | str, drawn_by: str, hand_placed) -> None:
    """Put the mark on the lock of a sheet. Nothing happens without a lock."""
    _stamp(lock_path_for(sch_path),
           {LOCK_KEY: {"drawn_by": drawn_by, "hand_placed": sorted(hand_placed)}})


@dataclass(frozen=True)
class ByHand:
    """What somebody changed on a sheet: ``poses``, ``{ref: ((x, y), rotation, mirror)}`` as the
    file has them (one gate of a package under its name in the lock, ``U1#u2``), and ``shift``,
    how far the sheet was moved as a whole."""

    poses: Mapping[str, tuple] = field(default_factory=dict)
    shift: tuple[float, float] = (0.0, 0.0)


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
    held = set((read_mark(sch_path) or {}).get("hand_placed") or ())
    for ref, ((x, y), rot) in here.items():
        entry = prior.get(ref)
        if entry and (position_hash((x - dx, y - dy), rot) != entry.last_emitted_hash
                      or mirrors.get(ref) != entry.mirror):
            held.add(ref)
    return ByHand({r: (*here[r], mirrors.get(r)) for r in sorted(held) if r in here}, (dx, dy))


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


# --- the sheet ----------------------------------------------------------------

def layout_spec(spec: dict, extra_lib_symbols: dict | None = None) -> dict:
    """The spec as the rule layout reads it: the schematic's own poses, the caller's symbols,
    one entry for a package that the spec lists once per unit, with the ``units`` it lists (the
    layout finds those it wires by itself), and nodes on every net."""
    out = dict(schematic_view(spec))
    out["nets"] = [{"nodes": [], **n} for n in out.get("nets") or ()]
    if extra_lib_symbols:
        out["_lib_symbols"] = {**(spec.get("_lib_symbols") or {}), **extra_lib_symbols}
    first, units = {}, {}
    for part in out.get("parts") or ():
        ref = str(part.get("ref"))
        first.setdefault(ref, part)
        units.setdefault(ref, []).append(part.get("unit") or 1)
    if len(first) != len(out.get("parts") or ()):
        out["parts"] = [{k: v for k, v in p.items() if k != "unit"}
                        | ({"units": units[r]} if len(units[r]) > 1 else {})
                        for r, p in first.items()]
    return out


def _flagged(drawing, circuit) -> set[str]:
    """The nets that get a PWR_FLAG: those that need one, but the spec's own word counts."""
    asked = {n.name: n.pwr_flag for n in circuit.nets}
    need = set(rule_layout.undriven_nets(drawing))
    return {n for n in need | {n for n, v in asked.items() if v} if asked.get(n) is not False}


def draw_sheet(spec: dict, out: Path, *, sheet_uuid: str, project: str,
               max_parts: int | None, max_seconds: float,
               hand: ByHand | None = None) -> rule_layout.Result:
    """Draw ``spec`` (see :func:`layout_spec`) into the file ``out``, with the parts of ``hand``
    where they were put. The result's drawing stands where it stands on the page; without one no
    file is written. Raises ``CannotHoldError`` when a moved part cannot be wired."""
    result = rule_layout.draw(spec, max_parts=max_parts, max_seconds=max_seconds)
    if result.drawing is None:
        return result
    circuit = parse_spec(spec, strict=False)
    refs = {p.ref for p in result.drawing.parts.values()}
    doc = rule_layout.Document(
        sheet_uuid=sheet_uuid, project=project, paper=sheet_paper(circuit),
        metadata=sheet_metadata(circuit), annotations=tuple(circuit.annotations or ()),
        fields=net_intent_properties(spec.get("nets") or (), refs))
    drawing, doc = rule_layout.page(result.drawing, doc)
    report = result.report
    if hand is not None and (hand.poses or any(hand.shift)):
        names = _lock_names(drawing)
        poses = {names[r]: p for r, p in hand.poses.items() if r in names}
        drawing = rule_layout.hold(rule_layout.shifted(drawing, *hand.shift), poses)
        report = replace(report, faults=rule_layout.metrics(drawing)["counts"])
    text = rule_layout.sheet_text(drawing, _flagged(drawing, circuit), doc)
    out.write_text(text, encoding="utf-8")
    add_netclass_flags(out, [(n.name, n.length_class, n.nodes) for n in circuit.nets
                             if n.length_class])
    return rule_layout.Result(drawing, report)
