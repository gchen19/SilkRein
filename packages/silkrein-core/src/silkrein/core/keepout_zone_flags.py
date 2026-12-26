"""Keep-out zones whose spec lets some nets in (``allow_nets``): the zone's flags for
KiCad's DRC, and the same zone shut again for everything that lays copper.

A ``board.keepouts`` entry is written twice: a zone with ``(keepout (tracks
not_allowed) …)`` and a ``.kicad_dru`` rule that bars every net but the allowed ones.
KiCad 10.0.4 and later hold the zone's own flags against every net, and no rule can
lift them off a track (measured on 10.0.9: a ``(severity ignore)`` rule excuses a via,
not a track). So the allowed net's own feed was a DRC error.

The two readers need different zones, and the rule tells which areas are meant:

* **the board on disk** (:func:`open_areas`, the last thing a build does to it) has the
  flags the rule already covers set to ``allowed``. The rule alone then bars the other
  nets, as an error, over the whole area. Only an area whose rule KiCad is known to
  apply is opened (:func:`rule_can_stand_alone`);
* **a router** is given the zone shut, exactly as it was before: it cannot read "all
  nets but this one" off a zone, and must not be let in for the others.
  :func:`shut_during` shuts a board a router edits in place and opens it again after;
  :func:`shut_copy` gives a router that only reads the board a shut copy;
* **our own readers** of a saved board ask :func:`bars_by_rule` as well as the flags.

``copperpour`` and ``footprints`` are never opened: a pour is kept out by the flag, not
by the rule, and a footprint is on no net.
"""
from __future__ import annotations

import contextlib
import re
import shutil
import tempfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from .authoring.board_record import write_bytes
from .board_route_rules import _DRU_BOARD_KEEPOUT_RE, _DRU_EXCLUDED_NET_RE, _dru_unquote
from .npth_layers import _block_end
from .sexpr import unescape

#: ``disallow`` token of the rule → the zone flag it stands for.
_FLAG_OF = {"track": "tracks", "via": "vias", "pad": "pads"}
_DISALLOW = re.compile(r"\s*\(constraint\s+disallow\s+([a-z_ ]+)\)\s*\)")
_COMMENT = re.compile(r"(?m)^[ \t]*#.*$")
_KEEPOUT = re.compile(r"\(keepout\b")
_NAME = re.compile(r'\(name\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))\s*\)')
_UUID = re.compile(r'\((?:uuid|tstamp)\s+"?([^"\s)]+)"?\s*\)')
_SIDECARS = (".kicad_pro", ".kicad_dru", ".kicad_prl")
#: In KiCad's rule language ``*`` and ``?`` are wildcards and ``${`` a variable; a quote or
#: a backslash may not survive two levels of quoting.
_UNSAFE = re.compile(r"""['"\\*?$]""")


def rule_can_stand_alone(area: str, nets: Iterable[str]) -> bool:
    """Whether KiCad applies the area's rule to exactly the nets it should. ``insideArea('A')``
    and ``('B')`` mean the item under test, not a zone of that name: such a rule never
    fires (measured on 10.0.9, as for a name with ``"`` or ``${``)."""
    return (bool(area) and area.upper() not in ("A", "B")
            and not any(_UNSAFE.search(s) for s in (area, *nets)))


def allowed_areas(dru_text: str) -> dict[str, dict]:
    """``{area name: {"flags": {…}, "nets": […]}}`` for every keep-out rule in force that
    excuses a net: the zone flags the rule stands for, and the nets it lets in."""
    text = _COMMENT.sub("", dru_text)
    out: dict[str, dict] = {}
    for m in _DRU_BOARD_KEEPOUT_RE.finditer(text):
        nets = [_dru_unquote(n) for n in _DRU_EXCLUDED_NET_RE.findall(m.group("excl") or "")]
        what = _DISALLOW.match(text, m.end())
        if not nets or what is None:
            continue
        area = out.setdefault(_dru_unquote(m.group("area")), {"flags": set(), "nets": []})
        area["flags"] |= {_FLAG_OF[t] for t in what.group(1).split() if t in _FLAG_OF}
        area["nets"] += [n for n in nets if n not in area["nets"]]
    return out


def _areas_beside(*boards: Path | str | None) -> dict[str, dict]:
    """:func:`allowed_areas` of the ``.kicad_dru`` beside each of ``boards``, together."""
    out: dict[str, dict] = {}
    for board in boards:
        if board is None:
            continue
        try:
            text = Path(board).with_suffix(".kicad_dru").read_text(errors="replace")
        except OSError:
            continue
        for name, area in allowed_areas(text).items():
            had = out.setdefault(name, {"flags": set(), "nets": []})
            had["flags"] |= area["flags"]
            had["nets"] += [n for n in area["nets"] if n not in had["nets"]]
    return out


def _set_flags(text: str, flags_for: Callable[[str, str], Iterable[str]],
               value: str) -> tuple[str, list[dict]]:
    """Set the flags ``flags_for(name, uuid)`` names to ``value`` in each keep-out zone.
    Returns the text and ``[{name, uuid, flags}]`` of what was not ``value`` before."""
    parts, last, changed = [], 0, []
    for m in _KEEPOUT.finditer(text):
        head = text[max(text.rfind("(zone", 0, m.start()), 0):m.start()]
        name, uuid = _NAME.search(head), _UUID.search(head)
        if name is None:
            continue
        nm = unescape(name.group(1)) if name.group(1) is not None else name.group(2)
        uid = uuid.group(1) if uuid else ""
        end = _block_end(text, m.start())
        block, done = text[m.start():end], []
        for flag in sorted(flags_for(nm, uid)):
            new = re.sub(rf"\({flag}\s+(?:not_allowed|allowed)\s*\)", f"({flag} {value})", block)
            if new != block:
                done.append(flag)
                block = new
        if done:
            parts += [text[last:m.start()], block]
            last = end
            changed.append({"name": nm, "uuid": uid, "flags": done})
    return ("".join([*parts, text[last:]]) if changed else text), changed


def _rewrite(pcb: Path, flags_for: Callable[[str, str], Iterable[str]], value: str) -> list[dict]:
    with pcb.open(encoding="utf-8", newline="") as fh:
        text = fh.read()
    new, changed = _set_flags(text, flags_for, value)
    if changed:
        # through the build's record: a build stopped after this is not a hand edit
        write_bytes(pcb, new.encode("utf-8"))
    return changed


def open_areas(pcb: Path | str) -> tuple[list[dict], list[str]]:
    """Open, in the saved board ``pcb``, the zone flags that its ``.kicad_dru`` holds against
    every net but the allowed ones. Returns ``([{name, uuid, flags}], [area names left shut])``;
    a board with no such rule is not read, let alone written."""
    pcb = Path(pcb)
    areas = _areas_beside(pcb)
    safe = {n: a["flags"] for n, a in areas.items() if rule_can_stand_alone(n, a["nets"])}
    opened = _rewrite(pcb, lambda name, _uuid: safe.get(name, ()), "allowed") if safe else []
    return opened, sorted(n for n, a in areas.items() if n not in safe and a["flags"])


def shut_areas(pcb: Path | str, rules_from: Path | str | None = None) -> list[dict]:
    """Shut those areas again in ``pcb``, by the rules beside it and beside ``rules_from``.
    Returns what :func:`reopen_areas` needs; empty when nothing was open."""
    pcb = Path(pcb)
    areas = _areas_beside(pcb, rules_from)
    if not areas or not pcb.is_file():
        return []
    return _rewrite(pcb, lambda name, _uuid: areas[name]["flags"] if name in areas else (),
                    "not_allowed")


def open_now(pcb: Path | str) -> list[dict]:
    """What :func:`shut_areas` would shut in ``pcb``; nothing is written."""
    areas = _areas_beside(pcb)
    if not areas:
        return []
    return _set_flags(Path(pcb).read_text(encoding="utf-8"),
                      lambda name, _uuid: areas[name]["flags"] if name in areas else (),
                      "not_allowed")[1]


def reopen_areas(pcb: Path | str, shut: list[dict]) -> list[dict]:
    """Undo :func:`shut_areas` on ``pcb`` or on the board a router made from it. Returns
    what it opened."""
    if not shut or not Path(pcb).is_file():
        return []
    by_uuid = {s["uuid"]: s["flags"] for s in shut if s["uuid"]}
    by_name = {s["name"]: s["flags"] for s in shut}

    def flags_for(name: str, uuid: str) -> Iterable[str]:
        return by_uuid.get(uuid) or by_name.get(name, ())
    return _rewrite(Path(pcb), flags_for, "allowed")


@contextlib.contextmanager
def shut_during(pcb: Path | str, rules_from: Path | str | None = None) -> Iterator[None]:
    """``pcb``, which a router reads and rewrites in place, with those areas shut meanwhile."""
    shut = shut_areas(pcb, rules_from)
    try:
        yield
    finally:
        reopen_areas(pcb, shut)


@contextlib.contextmanager
def shut_copy(pcb: Path | str) -> Iterator[Path]:
    """The board a router that only reads ``pcb`` is to be given: ``pcb`` itself, or, when
    an area in it is open, a copy with it shut and the project files beside it."""
    pcb = Path(pcb)
    if not pcb.is_file() or not _areas_beside(pcb):
        yield pcb
        return
    with tempfile.TemporaryDirectory(prefix="silkrein_shut_") as td:
        copy = Path(td) / pcb.name
        shutil.copyfile(pcb, copy)
        for ext in _SIDECARS:
            if pcb.with_suffix(ext).is_file():
                shutil.copyfile(pcb.with_suffix(ext), copy.with_suffix(ext))
        yield copy if shut_areas(copy) else pcb


def bars_by_rule(pcb: Path | str) -> dict[str, frozenset[str]]:
    """``{area name: flags}`` barred to every net but the allowed ones by the rules beside
    ``pcb``: what a reader of the board adds to the zone's own flags."""
    return {name: frozenset(a["flags"]) for name, a in _areas_beside(pcb).items()}


__all__ = ["allowed_areas", "bars_by_rule", "open_areas", "open_now", "reopen_areas",
           "rule_can_stand_alone", "shut_areas", "shut_copy", "shut_during"]
