"""Net class patterns of the ``.kicad_pro`` that match no net on the board (#1244).

KiCad says nothing about one, and the class it assigns then holds no net through it. A
wildcard may match nothing on purpose, so this is a note and never a failure.

What a pattern matches, measured on kicad-cli 10.0.9 with one rule per class: the whole net
name as the board file has it, letter case and ``{slash}`` included, either as a wildcard
(``*``, ``?``) or as a regular expression. A bus ``D[0..7]`` stands for its members, and so
does ``{A B}``. That list, and what KiCad's regular expressions know and Python's do not, is
given as not checked unless it matches as it stands.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .analysis.net_lookup import suggest_nets

_NET = re.compile(r'\(net\s+(?:(?:\d+\s+)?"((?:[^"\\]|\\.)*)"|\d+\s+([^\s()"]+))\s*\)')
_NOT_READ = re.compile(r"\{(?!slash\})|\(\?|\[\[?:")
_BUS = re.compile(r"([^\[\]]*)\[(\d+)\.\.(\d+)\]([^\[\]]*)")
# How many patterns the note names.
_SAMPLE = 3


def _in_bus(pattern: str, nets: set[str]) -> bool:
    bus = _BUS.fullmatch(pattern)
    if not bus:
        return False
    head, a, b, tail = bus.groups()
    member = re.compile(re.escape(head) + r"(0|[1-9]\d*)" + re.escape(tail))
    low, high = sorted((int(a), int(b)))
    return any(low <= int(m[1]) <= high for m in map(member.fullmatch, nets) if m)


def _matches(pattern: str, nets: set[str]) -> bool:
    """Does ``pattern`` hold one of ``nets``?"""
    if _in_bus(pattern, nets):
        return True
    wildcard = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
    readings = [wildcard] if _NOT_READ.search(pattern) else [wildcard, pattern]
    for reading in readings:
        try:
            rx = re.compile(reading, re.DOTALL)
        except re.error:                    # a wildcard, such as ``*_P``
            continue
        if any(map(rx.fullmatch, nets)):
            return True
    return False


def _rows(pro: Path) -> list[tuple[str, str]]:
    """``(pattern, net class)`` of the project, ``[]`` when there is none to read: the DRC
    beside this check refuses such a board itself."""
    try:
        settings = json.loads(pro.read_text(encoding="utf-8")).get("net_settings") or {}
        return [(str(row["pattern"]), str(row.get("netclass", "")))
                for row in settings.get("netclass_patterns") or () if row.get("pattern")]
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def _more(rows: list) -> str:
    return f" and {len(rows) - _SAMPLE} more" if len(rows) > _SAMPLE else ""


def _named(pattern: str, netclass: str, nets: set[str]) -> str:
    near = suggest_nets(pattern, nets)
    hint = f"; did you mean {' or '.join(map(repr, near))}?" if near else ""
    return f"{pattern!r} (class {netclass}{hint})"


def unmatched_patterns(pcb: Path | str) -> dict:
    """``{netclass_unmatched: [{pattern, netclass}], netclass_not_checked: [pattern],
    netclass_note}`` for the project beside ``pcb``; a key with nothing in it is left out,
    and the result is empty when every pattern matches a net."""
    from .sexpr import unescape

    pcb = Path(pcb)
    pro = pcb.with_suffix(".kicad_pro")
    rows = _rows(pro)
    if not rows:
        return {}
    nets = {unescape(a or b) for a, b in _NET.findall(
        pcb.read_text(encoding="utf-8", errors="replace"))} - {""}
    left = [(p, c) for p, c in dict.fromkeys(rows) if not _matches(p, nets)]
    dead = [(p, c) for p, c in left if not _NOT_READ.search(p)]
    unread = [p for p, _c in left if _NOT_READ.search(p)]
    out: dict = {}
    said = []
    if dead:
        out["netclass_unmatched"] = [{"pattern": p, "netclass": c} for p, c in dead]
        said.append("net class patterns that match no net on the board: "
                    + ", ".join(_named(p, c, nets) for p, c in dead[:_SAMPLE]) + _more(dead)
                    + ". Not a failure: a wildcard may match nothing on purpose")
    if unread:
        out["netclass_not_checked"] = unread
        said.append("net class patterns not checked: "
                    + ", ".join(map(repr, unread[:_SAMPLE])) + _more(unread))
    if said:
        out["netclass_note"] = f"{pro.name}: " + ". ".join(said)
    return out


__all__ = ["unmatched_patterns"]
