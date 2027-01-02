"""Net classes of the ``.kicad_pro`` as KiCad reads them: what a pattern matches
(:func:`holds`), which class gives a net its figures (:class:`NetClasses`), how to write a net
name so that it holds that net alone (:func:`exact_patterns`), and the patterns and assignments
that match no net on the board (#1244, #1260; a note and never a failure, since KiCad says
nothing and a wildcard may match nothing on purpose).

Measured on KiCad 10.0.9 (kicad-cli, and the board's nets in its Python):

* A pattern matches the whole net name as the board file has it, letter case and ``{slash}``
  included, as a wildcard (``*``, ``?``) or as a regular expression, which KiCad reads as ``^``
  pattern ``$``: unbracketed, ``VBUS|HV`` also holds ``VBUS_SENSE`` (#1266), and the net name
  ``VBAT+`` also holds ``VBAT`` (#1309).
* A bus stands for its members, a pattern each: ``D[0..7]``, and ``USB{DP DM}`` for the nets
  ``DP`` and ``DM``. So ``A{slash}B`` is a group with the one member ``slash``. A net that no
  pattern holds is taken apart the same way and gets the class its members share: a pattern
  ``A{slash}B`` holds every net with a ``{slash}`` that no other pattern holds (#1309).
* An entry of ``netclass_assignments`` holds the net of exactly that name: letter case and
  ``{slash}`` count, and ``*`` is no wildcard.
* A net is in every class that holds it. The order of the patterns does not count: each figure
  comes from the class with the lowest ``priority`` number that states it, then by name.

What KiCad's regular expressions know and Python's do not is given as not checked.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from .analysis.net_lookup import suggest_nets
from .kicad_files import read_project

_NET = re.compile(r'\(net\s+(?:(?:\d+\s+)?"((?:[^"\\]|\\.)*)"|\d+\s+([^\s()"]+))\s*\)')
_POSIX_SET = re.compile(r"\[\[?:")
_VECTOR = re.compile(r"([^\[\] ]*)\[([0-9]*)\.\.([0-9]*)\]([-+PN}]*)")
_SPECIAL = re.compile(r"[\\^$.|?*+()\[\]{}]")
_SPELLED = re.compile(r"\\x(7b|7d|24)|\\(.)")
# Not ``\{``, which still opens a group, nor ``\$``: KiCad ends no pattern that has its own ``$``.
_BY_CODE = {"{": r"\x7b", "}": r"\x7d", "$": r"\x24"}
# What a ``{`` after one of these opens is a raised, lowered or barred text and no group.
_MARKUP = "~^_"
# How many patterns the note names.
_SAMPLE = 3


def _vector(name: str) -> list[str]:
    """The members of ``D[0..7]``, ``[]`` when ``name`` is no such bus."""
    m = _VECTOR.fullmatch(name)
    if not m or name.count("{") != name.count("}") or re.search(r"(?<![~^_])\{", m[1]):
        return []
    low, high = sorted((int(m[2] or 0), int(m[3] or 0)))
    return [f"{m[1]}{k}{m[4]}" for k in range(low, high + 1)] if low < high else []


def _group(name: str) -> list[str]:
    """The members of ``USB{DP DM}``, ``[]`` when ``name`` is no group. KiCad reads no further
    than the closing brace."""
    depth, start = 0, None
    for i, ch in enumerate(name):
        if ch == "{":
            if i and name[i - 1] in _MARKUP:
                depth += 1
            elif start is None and not depth:
                start = i + 1
            else:
                return []
        elif ch == "}":
            if start is not None and not depth:
                return [w.replace("\\ ", " ").replace("/", "{slash}")
                        for w in re.split(r"(?<!\\) |,", name[start:i]) if w]
            depth -= 1
        elif start is None and ch in " []":
            return []
    return []


def _members(name: str) -> list[str]:
    """The names a bus stands for, or ``[name]``."""
    return (_vector(name) or [m for word in _group(name) for m in _members(word)] or [name])


@lru_cache(maxsize=65536)
def _readings(pattern: str) -> tuple[tuple[re.Pattern, ...], bool]:
    """``(what the pattern is read as, was all of it read)``."""
    ways, read = [], True
    for name in _members(pattern):
        wildcard = re.escape(name).replace(r"\*", ".*").replace(r"\?", ".")
        ways.append(re.compile(f"(?:{wildcard})$", re.DOTALL))
        if _POSIX_SET.search(name):
            read = False
            continue
        flags = re.match(r"(?:\(\?[a-zA-Z]+\))*", name)[0]        # Python wants them in front
        try:
            # KiCad adds no second $, and so leaves a pattern that ends in \\$ open
            end = "" if name.endswith("$") else "$"
            ways.append(re.compile(f"{flags}^{name[len(flags):]}{end}", re.DOTALL))
        except re.error:                    # a wildcard, such as ``*_P``
            read = read and "(?" not in name and "\\" not in name
    return tuple(ways), read


def _matches(pattern: str, net: str) -> bool:
    return any(way.match(net) for way in _readings(pattern)[0])


@lru_cache(maxsize=65536)
def holds_net(pattern: str, net: str) -> bool:
    """Is ``net`` in the class of ``pattern``, when no other pattern holds it? With more than
    one, ask :class:`NetClasses`. A pattern that is not read (``holds`` says ``None``) holds no
    net here; ``verify`` names it (:func:`unmatched_patterns`)."""
    return _matches(pattern, net) or all(_matches(pattern, m) for m in _members(net))


def holds(pattern: str, nets: Iterable[str]) -> bool | None:
    """Does a net class pattern hold one of ``nets``? ``None``: it matches none as it stands
    and says something KiCad reads and this does not."""
    return any(holds_net(pattern, net) for net in nets) or (
        False if _readings(pattern)[1] else None)


# --- which class gives a net its figures ----------------------------------------------

def _number(said, otherwise: float) -> float:
    return said if isinstance(said, (int, float)) else otherwise


def _as_list(classes) -> list[str]:
    return [classes] if isinstance(classes, str) else [str(c) for c in classes or ()]


class NetClasses:
    """The net classes of a project's ``net_settings``, and what they give a net. A missing
    ``priority`` counts as -1. KiCad 8 and before (settings version 3) wrote none: there the
    first class in the file wins. KiCad 6 (before 3) lists the nets in the class itself."""

    def __init__(self, settings: dict | None):
        settings = settings if isinstance(settings, dict) else {}
        self.classes: dict[str, dict] = {
            str(c["name"]): c for c in settings.get("classes") or ()
            if isinstance(c, dict) and c.get("name")}
        meta = settings.get("meta")
        version = _number(meta.get("version") if isinstance(meta, dict) else None, 4)
        self._rank = {
            name: (_number(c.get("priority"), -1), name) if version >= 4
            else (name == "Default", k)
            for k, (name, c) in enumerate(self.classes.items())}
        rows = _rows(settings)
        if version < 3:
            rows += [(str(net), name) for name, c in self.classes.items()
                     for net in c.get("nets") or ()]
        self._rows = rows
        assigned = settings.get("netclass_assignments")
        self._assigned = {net: _as_list(c) for net, c in assigned.items()} if isinstance(
            assigned, dict) else {}
        self._found: dict[str, tuple[str, ...]] = {}

    def _own(self, net: str) -> set[str]:
        """The classes that hold ``net``, not counting that every net is in ``Default``."""
        own = {*self._assigned.get(net, ()), *(c for p, c in self._rows if _matches(p, net))}
        if own or (members := _members(net)) == [net]:
            return own
        first, *rest = (self._own(m) for m in members)
        return first if all(r == first for r in rest) else set()

    def names(self, net: str | None) -> tuple[str, ...]:
        """The classes of ``net``, the one that wins first. ``Default`` is always one."""
        if not net:                                             # a pad in no net
            return ("Default",)
        if net not in self._found:
            own = self._own(net)
            last = (2 ** 31 - 1, "")                        # a class the project does not have
            order = sorted(own, key=lambda c: self._rank.get(c, last))
            self._found[net] = tuple(order if "Default" in own else [*order, "Default"])
        return self._found[net]

    def stated_by(self, net: str | None, key: str) -> str | None:
        """The class ``net`` has ``key`` from: the first of its classes that states it."""
        return next((name for name in self.names(net)
                     if self.classes.get(name, {}).get(key) is not None), None)

    def value(self, net: str | None, key: str):
        """What ``net`` gets for ``key``, ``None`` when no class of it says."""
        name = self.stated_by(net, key)
        return None if name is None else self.classes[name][key]

    def figures(self, net: str | None) -> dict:
        """Everything :meth:`value` gives ``net``; ``name`` is its first class that the
        project has."""
        out: dict = {}
        for name in reversed(self.names(net)):
            out.update({k: v for k, v in self.classes.get(name, {}).items() if v is not None})
        return out


# --- a net name written as a pattern --------------------------------------------------

def spelled_exactly(net: str) -> str:
    """The pattern that holds the net ``net`` and no other, whatever is in its name."""
    return _SPECIAL.sub(lambda m: _BY_CODE.get(m[0], "\\" + m[0]), net)


def named_net(pattern: str) -> str:
    """The net name :func:`spelled_exactly` wrote as ``pattern``; any other pattern as it is."""
    net = _SPELLED.sub(lambda m: chr(int(m[1], 16)) if m[1] else m[2], pattern)
    return net if spelled_exactly(net) == pattern else pattern


def pattern_for(net: str, nets: Iterable[str]) -> str:
    """The pattern for ``net`` on a board with ``nets``: its name, unless that holds another
    of them too (``VBAT+`` holds ``VBAT``). A name that is a group (``A{slash}B``) is always
    spelled exactly: it also holds the ``unconnected-(U1-C{slash}D-Pad3)`` of an unused pin,
    a net the spec does not list and the board may get later."""
    if _SPECIAL.search(net) and (_members(net) != [net] or any(
            n != net and holds_net(net, n) for n in nets)):
        return spelled_exactly(net)
    return net


def exact_patterns(settings: dict | None, nets: Iterable[str]) -> dict | None:
    """``net_settings`` in which a pattern that is the name of one of ``nets`` holds that net
    alone. ``settings`` itself when nothing has to change. For patterns the caller wrote: in
    a project somebody else wrote, ``VBAT+`` may well mean ``VBAT`` too."""
    nets = set(nets)
    rows = (settings or {}).get("netclass_patterns") or []
    now = [{**row, "pattern": pattern_for(row["pattern"], nets)}
           if isinstance(row, dict) and row.get("pattern") in nets else row for row in rows]
    return settings if now == rows else {**settings, "netclass_patterns": now}


# --- patterns and assignments that match no net ---------------------------------------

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


__all__ = ["NetClasses", "board_nets", "exact_patterns", "holds", "holds_net", "named_net",
           "pattern_for", "spelled_exactly", "unmatched_patterns"]
