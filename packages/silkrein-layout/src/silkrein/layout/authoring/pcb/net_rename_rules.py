"""#1161: the net classes and custom rules of a net follow it when the board sync renames it.

A board's rules name a net in two files beside it: the ``.kicad_pro`` (net class patterns
and assignments, colours, the declared constraints) and the ``.kicad_dru`` (the
``A.NetName == '…'`` tests). :func:`.board_schematic_sync.sync_board_file` renamed the net
in the ``.kicad_pcb`` alone, so KiCad put it in class ``Default`` and its pair rules tested
a name the board no longer had.

:func:`.auto_net_follow.follow_in_sidecars` does this for a build, as text: every quoted
occurrence, one name after the other. A build only renames nets KiCad named and never onto a
name in use. A sync carries any name, so here only the places that hold a net name are
changed (a net may be called like its class), and all names at once (``A`` and ``B`` may
swap).

What names more than one net (a wildcard, a regular expression) is left as written;
:func:`carry_warnings` says which net it no longer covers.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from silkrein.core.authoring.board_record import write_outside_build
from silkrein.core.authoring.dru_build_rules import carry_build_rules, rewrite_recorded_rules
from silkrein.core.authoring.net_constraints import CONSTRAINTS_VAR
from silkrein.core.dru_load import _matches
from silkrein.core.sexpr import dru_literal, read_dru_literal

SIDECARS = (".kicad_pro", ".kicad_dru")
_NET_TEST = re.compile(r"(\b(?:AB?|B)\.NetName\s*[=!]=\s*')((?:[^'\\]|\\.)*)(?=')", re.DOTALL)
# How many names one warning lists.
_SAMPLE = 12


def named(names: Iterable[str]) -> str:
    """The first names of a list, and how many more there are."""
    names = list(names)
    more = len(names) - _SAMPLE
    return ", ".join(names[:_SAMPLE]) + (f" and {more} more" if more > 0 else "")


def _read(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


# --- the .kicad_pro --------------------------------------------------------------

def _load(text: str) -> dict:
    """The project, ``{}`` when it cannot be read as one."""
    try:
        doc = json.loads(text)
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _settings(doc: dict) -> dict:
    got = doc.get("net_settings")
    return got if isinstance(got, dict) else {}


def _as_list(classes) -> list[str]:
    return [classes] if isinstance(classes, str) else [str(c) for c in classes or ()]


def _rekey(table: dict, moves: dict[str, str], done: set[str], join=None) -> dict:
    """``table`` under the new names. A name two entries end on keeps the entry of the
    net that did not move, or ``join(kept, other)``."""
    out = {k: v for k, v in table.items() if k not in moves}
    for old, row in table.items():
        if old not in moves:
            continue
        done.add(old)
        new = moves[old]
        out[new] = row if new not in out else join(out[new], row) if join else out[new]
    # an entry stays where it stood
    at = {moves.get(k, k): i for i, k in reversed(list(enumerate(table)))}
    return dict(sorted(out.items(), key=lambda kv: at[kv[0]]))


def _both(a, b):
    got = list(dict.fromkeys([*_as_list(a), *_as_list(b)]))
    return a if got == _as_list(a) else got


def _carry_constraints(doc: dict, moves: dict[str, str], done: set[str]) -> None:
    variables = doc.get("text_variables")
    raw = variables.get(CONSTRAINTS_VAR) if isinstance(variables, dict) else None
    rows = _load(raw) if isinstance(raw, str) else {}
    here: set[str] = set()
    rows = _rekey(rows, moves, here)
    for row in rows.values():
        if isinstance(row, dict) and (mate := row.get("diff_pair_with")) in moves:
            row["diff_pair_with"] = moves[mate]
            here.add(mate)
    if here:
        variables[CONSTRAINTS_VAR] = json.dumps(rows, sort_keys=True)
        done |= here


def _in_project(text: str, moves: dict[str, str]) -> tuple[str, set[str]]:
    doc, done = _load(text), set()
    settings = _settings(doc)
    rows = settings.get("netclass_patterns")
    if isinstance(rows, list):
        now: list = []
        for row in rows:
            old = row.get("pattern") if isinstance(row, dict) else None
            if isinstance(old, str) and old in moves:
                done.add(old)
                row = {**row, "pattern": moves[old]}      # noqa: PLW2901
            if row not in now:
                now.append(row)
        settings["netclass_patterns"] = now
    for key, join in (("netclass_assignments", _both), ("net_colors", None)):
        if isinstance(settings.get(key), dict):
            settings[key] = _rekey(settings[key], moves, done, join)
    _carry_constraints(doc, moves, done)
    if not done:
        return text, done
    return (json.dumps(doc, indent=2, ensure_ascii=text.isascii())
            + ("\n" if text.endswith("\n") else "")), done


def _covers(pattern: str, net: str) -> bool:
    """Does a net class pattern hold ``net``: as a wildcard or as a regular expression,
    of the whole name either way."""
    if _matches(pattern, {net}):
        return True
    try:
        return re.fullmatch(pattern, net) is not None
    except re.error:
        return False


def _classes(text: str, net: str) -> list[str]:
    """The net classes the project puts ``net`` in, ``["Default"]`` when it names none."""
    settings = _settings(_load(text))
    got = [str(row.get("netclass")) for row in settings.get("netclass_patterns") or ()
           if isinstance(row, dict) and row.get("pattern")
           and _covers(str(row["pattern"]), net)]
    got += _as_list((settings.get("netclass_assignments") or {}).get(net))
    return sorted(set(got)) or ["Default"]


# --- the .kicad_dru --------------------------------------------------------------

def _in_rules(text: str, moves: dict[str, str]) -> tuple[str, set[str]]:
    done: set[str] = set()

    def swap(m: re.Match) -> str:
        old = read_dru_literal(m.group(2))
        if old not in moves:
            return m.group(0)
        done.add(old)
        return m.group(1) + dru_literal(moves[old])
    return _NET_TEST.sub(swap, text), done


# --- both --------------------------------------------------------------------------

def carried(ext: str, text: str, moves: dict[str, str]) -> tuple[str, set[str]]:
    """``(text, the old names it held)`` of a rule file under the new net names. ``text``
    is returned as it is when it names none of them."""
    if not moves:
        return text, set()
    return (_in_project if ext == ".kicad_pro" else _in_rules)(text, moves)


def renames(report: dict) -> dict[str, str]:
    """``{old: new}`` of the nets the sync renamed. One merged into a net that stays is
    not in it: that net has rules of its own."""
    return {r["from"]: r["to"] for r in report["nets_renamed"]}


def carry_beside(pcb: Path, moves: dict[str, str],
                 only: Iterable[str] = SIDECARS) -> None:
    """Rewrite the rule files beside ``pcb``, and the build's record of its own rules in
    them, so that the next build still knows those for its own."""
    for ext in only:
        side = Path(pcb).with_suffix(ext)
        text = _read(side)
        if text is None:
            continue
        new, done = carried(ext, text, moves)
        if not done:
            continue
        write_outside_build(pcb, side, new.encode("utf-8"))
        if ext == ".kicad_dru":
            rewrite_recorded_rules(pcb, lambda block: _in_rules(block, moves)[0])


def carry_to_copy(source: Path, copy: Path, written: Iterable[str],
                  moves: dict[str, str]) -> list[dict]:
    """:func:`carry_beside` for a board written elsewhere, in the rule files that were
    copied there just now (``written``). One that was there before is not ours. Returns
    :func:`carry_report` of the copies."""
    new = [ext for ext in SIDECARS if str(copy.with_suffix(ext)) in set(written)]
    if ".kicad_dru" in new:
        text = _read(copy.with_suffix(".kicad_dru"))
        if text is not None and _in_rules(text, moves)[1]:
            carry_build_rules(source, copy)
    report = carry_report(copy, moves, new)
    carry_beside(copy, moves, new)
    return report


def carry_report(pcb: Path, moves: dict[str, str],
                 only: Iterable[str] = SIDECARS) -> list[dict]:
    """``[{file, nets}]``: the renamed nets each rule file beside ``pcb`` names."""
    out = []
    for ext in only:
        side = Path(pcb).with_suffix(ext)
        text = _read(side)
        done = carried(ext, text, moves)[1] if text is not None else ()
        if done:
            out.append({"file": side.name, "nets": sorted(done)})
    return out


def _class_warnings(report: dict, name: str, old: str, new: str) -> list[str]:
    out = []
    for r in report["nets_renamed"]:
        had, has = _classes(old, r["from"]), _classes(new, r["to"])
        if had != has:
            out.append(f"{r['to']} was in net class {' + '.join(had)} as {r['from']} and is in "
                       f"{' + '.join(has)} now: {name} has a pattern for several nets, or an "
                       "entry for the new name already. Correct it there")
    for r in report["nets_merged"]:
        had, has = _classes(old, r["from"]), _classes(new, r["into"])
        if had != has:
            out.append(f"{r['from']} (net class {' + '.join(had)}) was merged into {r['into']}, "
                       f"which keeps its own net class, {' + '.join(has)}, in {name}")
    return out


def _dropped_tests(text: str, moves: dict[str, str]) -> dict[str, list[str]]:
    """``{pattern: nets}``: the name tests that held for a net and do not for its new name."""
    out: dict[str, list[str]] = {}
    for m in _NET_TEST.finditer(text):
        pattern = read_dru_literal(m.group(2))
        if pattern in moves or pattern in out:
            continue
        if lost := [a for a, b in moves.items()
                    if _matches(pattern, {a}) and not _matches(pattern, {b})]:
            out[pattern] = lost
    return out


def carry_warnings(report: dict, pcb: Path) -> list[str]:
    """What does not follow in the rule files beside ``pcb``."""
    moves = renames(report)
    gone = {*moves, *(r["from"] for r in report["nets_merged"])} - set(moves.values())
    out = []
    if not (moves or gone):
        return out
    for ext in SIDECARS:
        side = Path(pcb).with_suffix(ext)
        if not side.exists():
            continue
        text = _read(side)
        if text is None or (ext == ".kicad_pro" and not _load(text)):
            new, blind = side.read_text(encoding="utf-8", errors="replace"), True
        else:
            new, blind = carried(ext, text, moves)[0], False
            if ext == ".kicad_pro":
                out += _class_warnings(report, side.name, text, new)
            else:
                out += [f"{side.name}: the name test {p!r} no longer holds for {named(nets)} "
                        "(renamed); correct the rule"
                        for p, nets in _dropped_tests(text, moves).items()]
        if (ext == ".kicad_dru" or blind) and (hit := _still_names(new, gone)):
            out.append(_dead(side.name, hit))
    return out


def uncarried(copy: Path, written: Iterable[str], moves: dict[str, str]) -> list[str]:
    """What :func:`carry_to_copy` left: a rule file that stood beside the copy before and
    names a net the board there no longer has."""
    written, out = set(written), []
    for ext in SIDECARS:
        side = copy.with_suffix(ext)
        if str(side) in written or not side.exists():
            continue
        body = side.read_text(encoding="utf-8", errors="replace")
        if hit := _still_names(body, moves):
            out.append(f"{_dead(side.name, hit)}. The file was beside the output before this "
                       "sync and was left alone")
    return out


def _still_names(body: str, nets: Iterable[str]) -> list[str]:
    return sorted(n for n in nets if f'"{n}"' in body or f"'{n}'" in body)


def _dead(name: str, nets: list[str]) -> str:
    return (f"{name} still names {named(nets)} — a netclass assignment or custom rule on "
            "the old name no longer applies")
