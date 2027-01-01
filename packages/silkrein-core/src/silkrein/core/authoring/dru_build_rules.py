"""The rules a build writes into its ``.kicad_dru``, kept apart from the user's.

A build writes keep-out, impedance, pair, length, crosstalk, isolation, via-hole, peg,
pad-hole and component-hole rules. Rebuilt in the same directory from a spec that calls
for fewer, the file must lose those of the last build and nothing else. Which rules are
the build's:

* the routing rules (everything but the last two): their text, word for word, is in the
  build's own record, ``<project>.kicad_mcp.board.json`` under ``dru_rules``. A rule in
  the file with the exact text the build is about to write is taken for its own too.
  That list is of the finished file. A build that stops before its end leaves the rules
  it put in the file under ``dru_rules_pending``, noted before each write
  (:func:`_note_pending`); the record of the next finished build has no such key;
* the via-hole, peg, pad-hole and component-hole rules are recognised by their fixed form
  (:mod:`.dru_owned_rule`, :mod:`.own_npth_rule`).

Every other rule is the user's, a build's rule somebody edited included. It stays as it
stands, and the build writes none of its own under that name; :func:`write_build_rules`
says so in a warning.

A build from before the record had ``dru_rules`` proves less: only that nobody touched
the file since (its hash). Such a file is the build's when every rule in it also has a
name a build gives (:data:`BUILD_NAME`). In any other, what cannot be proved stays, and
a warning names the rules that look like an earlier build's.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from pathlib import Path

from .board_record import read_record, write_record
from .component_hole_rule import _FIGURES as _HOLE_RULES
from .dru_owned_rule import HEADER, _read, _write, rule_spans, without
from .own_npth_rule import own_npth_blocks
from .pad_hole_rule import _RULE as _PAD_RULE
from .via_hole_rule import _RULE as _VIA_RULE

#: The names a build gives its rules, one alternative per family.
BUILD_NAME = re.compile(
    r"iso_(?:clearance|creepage)_|xtalk_|zdiff\d|z\d|pair_(?:gap|uncoupled|skew)_|max_length_"
    r"|dp_|bus_|ko_|via_hole_clearance$|own_npth_hole_clearance_|pad_hole_size$"
    r"|pad_annular_ring$|pad_hole_to_track$|pad_hole_to_hole$")
#: The record's key for the rules of a build that has not finished.
_PENDING = "dru_rules_pending"
_NAME = re.compile(r'\(rule\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))')
_COMMENT = re.compile(r"(?m)^[ \t]*#.*$")


def rule_names(text: str) -> list[str]:
    """The names of the rules in a ``.kicad_dru`` text, those commented out left out."""
    return [a or b for a, b in _NAME.findall(_COMMENT.sub("", text))]


def _note_pending(pcb: Path, blocks: list[str]) -> None:
    """Add ``blocks`` to the rules a build in progress has put, or is about to put, in the
    ``.kicad_dru``. The rest of the record stays the last finished build's, a missing
    ``dru_rules`` included. The file is replaced whole: a stop here costs nothing of it."""
    record = read_record(pcb)
    had = record.get(_PENDING) or []
    now = list(dict.fromkeys([*had, *blocks]))
    if now != had:
        write_record(pcb, {**record, _PENDING: now})


def note_rewritten(pcb: Path | str, rewrite: Callable[[str], str]) -> None:
    """Call before a build rewrites its own rules in the ``.kicad_dru`` (the new name of a
    net): the rules in progress are then known in both forms."""
    pcb = Path(pcb)
    _note_pending(pcb, [rewrite(b) for b in read_record(pcb).get(_PENDING) or ()])


def rewrite_recorded_rules(pcb: Path | str, rewrite: Callable[[str], str]) -> None:
    """A tool rewrote the build's rules in the ``.kicad_dru`` after the build (#1161): the
    record gets the same text, or the next build takes them for the user's."""
    record = read_record(pcb)
    now = {key: [rewrite(b) for b in record[key]]
           for key in ("dru_rules", _PENDING) if record.get(key)}
    if any(record[key] != blocks for key, blocks in now.items()):
        write_record(pcb, {**record, **now})


def _untouched(record: dict, dru: Path) -> bool:
    files = record.get("files")
    return (isinstance(files, dict) and dru.is_file()
            and files.get(dru.name) == hashlib.sha256(dru.read_bytes()).hexdigest())


def _all_named_by_a_build(text: str) -> bool:
    names = rule_names(text)
    commented = any(n.startswith(("iso_", "xtalk_")) for n in names)   # these carry notes
    return all(map(BUILD_NAME.match, names)) and (commented or "#" not in text)


def _own_spans(text: str, blocks: list[str]) -> tuple[list, list]:
    """``(the routing and via-hole rules, the peg and pad-hole rules)`` of the build."""
    return ([*rule_spans(text, blocks), *(m.span() for m in _VIA_RULE.find(text))],
            [*rule_spans(text, own_npth_blocks(text)), *(m.span() for m in _PAD_RULE.find(text)),
             *(m.span() for rule in _HOLE_RULES for m in rule.find(text))])


def _notes(dru: Path, kept: list[str], unproved: list[str]) -> list[str]:
    out = []
    if kept:
        out.append(
            f"{dru.name} holds rules of your own under names this build uses: "
            f"{', '.join(kept)}. They were left as they stand and the build's own were not "
            f"written, so DRC checks yours. To have the build's back, delete or rename yours")
    if unproved:
        out.append(
            f"{dru.name} holds rules that look like an earlier build's, which this build "
            f"cannot prove and does not call for: {', '.join(unproved)}. They were left in "
            f"force; delete them if they are not yours")
    return out


def write_build_rules(pcb: Path | str, blocks: list[str],
                      result: dict | None = None) -> Path | None:
    """Make the ``.kicad_dru`` beside ``pcb`` hold ``blocks`` in place of the routing
    rules the last build left there. The user's rules keep their bytes and their order.

    A file with nothing of the user's in it is written as in a new directory, or removed
    when ``blocks`` is empty. Returns the file when this build wrote it, else ``None``;
    messages go into ``result["warnings"]``."""
    pcb = Path(pcb)
    dru = pcb.with_suffix(".kicad_dru")
    text, record = _read(dru), read_record(pcb)
    fresh = HEADER + "".join(b + "\n" for b in blocks)
    known = record.get("dru_rules")
    if text is None:
        rest = None
    else:
        routing, fitted = _own_spans(text, [
            *(known or ()), *(record.get(_PENDING) or ()), *blocks])
        rest = without(text, routing + fitted)
        unedited = _untouched(record, dru)
        nothing_left = rest.strip() in ("", HEADER.strip()) and (routing or fitted or unedited)
        if nothing_left or (known is None and unedited and _all_named_by_a_build(text)):
            rest = None
    if rest is None:
        if blocks:
            _note_pending(pcb, blocks)
            _write(dru, fresh)
            return dru
        dru.unlink(missing_ok=True)
        return None

    theirs = set(rule_names(rest))
    todo = [b for b in blocks if not theirs.intersection(rule_names(b))]
    kept = sorted(theirs.intersection(n for b in blocks for n in rule_names(b)))
    unproved = [] if known is not None else sorted(
        n for n in theirs.difference(kept) if BUILD_NAME.match(n))
    if result is not None and (notes := _notes(dru, kept, unproved)):
        result["warnings"] = [*(result.get("warnings") or []), *notes]

    # our rules go where the first of them stood: KiCad lets a later rule win
    at = min((s for s, _e in routing + fitted), default=len(text))
    head, tail = text[:at], without(text[at:], [(s - at, e - at) for s, e in routing])
    if todo and not head.strip():
        head += HEADER
    if todo and not head.endswith("\n"):
        head += "\n"
    new = head + "".join(b + "\n" for b in todo) + tail
    _note_pending(pcb, todo)           # an unchanged file too: its nets may be renamed yet
    if new != text:
        _write(dru, new)
    return dru if new != text or todo else None


def rules_left(dru: Path | str | None, blocks: list[str]) -> list[str]:
    """Those of ``blocks`` that are in the finished ``dru``: what the build records."""
    text = _read(Path(dru)) if dru else None
    return [b for b in dict.fromkeys(blocks) if text and rule_spans(text, [b])]


def users_rules(pcb: Path | str) -> str:
    """The text of the ``.kicad_dru`` beside ``pcb`` without the rules a build wrote; empty
    when there is no file. A routed copy has its board's rules but not its record, so the
    record of the board it was routed from counts too."""
    from silkrein.core.schematic import schematic_candidates

    dru = Path(pcb).with_suffix(".kicad_dru")
    text = _read(dru)
    if text is None:
        return ""
    records = [read_record(origin) for origin in schematic_candidates(pcb)]
    if ("dru_rules" not in records[0] and _untouched(records[0], dru)
            and _all_named_by_a_build(text)):
        return ""                       # a build from before the record had the rules
    blocks = [b for r in records for key in ("dru_rules", _PENDING) for b in r.get(key) or ()]
    routing, fitted = _own_spans(text, blocks)
    return without(text, routing + fitted)


def carry_build_rules(source_pcb: Path | str, copy_pcb: Path | str) -> None:
    """Give ``copy_pcb`` (a panel or a coupon, which takes a copy of ``source_pcb``'s
    ``.kicad_dru``) the record of which of those rules a build wrote, so a reader of the
    copy does not take the build's rules for the user's (:func:`users_rules`)."""
    records = [read_record(origin) for origin in _origins(source_pcb)]
    blocks = [b for r in records for key in ("dru_rules", _PENDING) for b in r.get(key) or ()]
    if blocks:
        write_record(copy_pcb, {**read_record(copy_pcb), "dru_rules": list(dict.fromkeys(blocks))})


def _origins(pcb: Path | str) -> list[Path]:
    from silkrein.core.schematic import schematic_candidates
    return schematic_candidates(pcb)
