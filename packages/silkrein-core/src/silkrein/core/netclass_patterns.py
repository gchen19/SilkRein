"""Net class patterns and assignments of the ``.kicad_pro`` that match no net on the board
(#1244, #1260), and what a pattern matches (:func:`holds`).

KiCad says nothing about one, and the class it assigns then holds no net through it. A
wildcard may match nothing on purpose, so this is a note and never a failure.

What a pattern matches, measured on kicad-cli 10.0.9 with one rule per class: the whole net
name as the board file has it, letter case and ``{slash}`` included, either as a wildcard
(``*``, ``?``) or as a regular expression, which KiCad reads as ``^`` pattern ``$``: unbracketed,
``VBUS|HV`` also holds ``VBUS_SENSE`` (#1266). A bus ``D[0..7]`` stands for its members, and so
does ``{A B}``. That list, and what KiCad's regular expressions know and Python's do not, is
given as not checked unless it matches as it stands. An entry of ``netclass_assignments`` holds
the net of exactly that name: letter case and ``{slash}`` count, and ``*`` is no wildcard.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from .analysis.net_lookup import suggest_nets
from .kicad_files import read_project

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
    readings = [f"(?:{wildcard})$"] + ([] if _NOT_READ.search(pattern) else [f"^{pattern}$"])
    for reading in readings:
        try:
            rx = re.compile(reading, re.DOTALL)
        except re.error:                    # a wildcard, such as ``*_P``
            continue
        if any(map(rx.match, nets)):
            return True
    return False


def holds(pattern: str, nets: set[str]) -> bool | None:
    """Does a net class pattern hold one of ``nets``? ``None``: it matches none as it stands
    and says something KiCad reads and this does not."""
    return _matches(pattern, nets) or (None if _NOT_READ.search(pattern) else False)


@lru_cache(maxsize=65536)
def holds_net(pattern: str, net: str) -> bool:
    """Is ``net`` in the class of ``pattern``? For a reader that asks net by net (#1266). A
    pattern that is not read (``holds`` says ``None``) holds no net here; ``verify`` names it
    (:func:`unmatched_patterns`)."""
    return holds(pattern, {net}) is True


def board_nets(pcb: Path | str) -> set[str]:
    """The names of the nets in the board file."""
    from .sexpr import unescape  # sexpr needs sexpdata, and importing this must not

    return {unescape(a or b) for a, b in _NET.findall(
        Path(pcb).read_text(encoding="utf-8", errors="replace"))} - {""}


def _settings(pro: Path) -> dict:
    """The project's net settings, ``{}`` when there are none to read: the DRC beside this
    check refuses such a board itself."""
    try:
        settings = read_project(pro).get("net_settings")
    except (OSError, ValueError, AttributeError):
        return {}
    return settings if isinstance(settings, dict) else {}


def _rows(settings: dict) -> list[tuple[str, str]]:
    """``(pattern, net class)`` of the project."""
    try:
        return [(str(row["pattern"]), str(row.get("netclass", "")))
                for row in settings.get("netclass_patterns") or () if row.get("pattern")]
    except (AttributeError, TypeError):
        return []


def _assigned(settings: dict) -> list[tuple[str, str]]:
    """``(net, its net classes)`` of the project's assignments by name."""
    table = settings.get("netclass_assignments")
    return [(net, classes if isinstance(classes, str) else ", ".join(map(str, classes or ())))
            for net, classes in table.items()] if isinstance(table, dict) else []


def _more(rows: list) -> str:
    return f" and {len(rows) - _SAMPLE} more" if len(rows) > _SAMPLE else ""


def _named(pattern: str, netclass: str, nets: set[str]) -> str:
    near = suggest_nets(pattern, nets)
    hint = f"; did you mean {' or '.join(map(repr, near))}?" if near else ""
    return f"{pattern!r} (class {netclass}{hint})"


def unmatched_patterns(pcb: Path | str) -> dict:
    """``{netclass_unmatched: [{pattern, netclass}], netclass_not_checked: [pattern],
    netclass_assignments_unmatched: [{net, netclass}], netclass_note}`` for the project
    beside ``pcb``; a key with nothing in it is left out, and the result is empty when every
    pattern and assignment matches a net."""
    pcb = Path(pcb)
    pro = pcb.with_suffix(".kicad_pro")
    settings = _settings(pro)
    rows, assigned = _rows(settings), _assigned(settings)
    if not (rows or assigned):
        return {}
    nets = board_nets(pcb)
    found = {(p, c): holds(p, nets) for p, c in rows}
    dead = [row for row, held in found.items() if held is False]
    unread = [p for (p, _c), held in found.items() if held is None]
    gone = [(n, c) for n, c in assigned if n not in nets]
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
    if gone:
        out["netclass_assignments_unmatched"] = [{"net": n, "netclass": c} for n, c in gone]
        said.append("net class assignments to a net that is not on the board: "
                    + ", ".join(_named(n, c, nets) for n, c in gone[:_SAMPLE]) + _more(gone))
    if said:
        out["netclass_note"] = f"{pro.name}: " + ". ".join(said)
    return out


__all__ = ["board_nets", "holds", "holds_net", "unmatched_patterns"]
