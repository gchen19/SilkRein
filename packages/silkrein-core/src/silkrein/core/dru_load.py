"""Did KiCad load the board's ``.kicad_dru``? (#848)

One misspelt word or missing bracket makes KiCad drop the WHOLE rules file. kicad-cli
prints nothing, returns 0 and grades the board without a single custom rule, those a
build wrote (keep-outs, isolation, via holes) included.

:func:`check_loaded` asks KiCad itself: it runs DRC on a board of one track, built in a
temporary directory, whose rules file is the user's text with one rule more, which that
track breaks (the canary). The canary is reported when KiCad took the file and not when
it dropped it. The user's own files are only read. The little board has the real board's
``(version)`` and ``(layers)``, because a rule may name a layer by the name the user gave
it, and an outline, because kicad-cli 10.0.9 crashes on a ``creepage`` rule without one.

A second reader of the file (:func:`explain`) only words the refusal: which line, and what
is wrong with it. It never decides. Where it finds nothing (a condition KiCad cannot
compile), the canary finds the first rule that KiCad does not take.

Measured on kicad-cli 10.0.9: about 0.9 s for a file it has not seen, nothing for one it
has (:data:`_SEEN`); a refusal costs one or a few more runs.

:func:`unmatched_names` is the other silent case: a rule KiCad loaded whose condition
names a net or a net class that is not on the board.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .analysis.net_lookup import suggest_nets
from .unrun_check import TOOL_FAILURES, unrun

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .cli import KiCadCli

_CANARY = "silkrein_rules_file_canary"
_CANARY_RULE = '\n(rule "silkrein_rules_file_canary" (constraint track_width (min 1000mm)))\n'
_HEADER = "(version 1)\n"

#: What kicad-cli 10.0.9 accepts, each word tried on it. Only for the message.
CONSTRAINTS = (
    "annular_width", "assertion", "bridged_mask", "clearance", "connection_width",
    "courtyard_clearance", "creepage", "diff_pair_gap", "diff_pair_uncoupled", "disallow",
    "edge_clearance", "hole_clearance", "hole_size", "hole_to_hole", "length",
    "mechanical_clearance", "mechanical_hole_clearance", "min_resolved_spokes",
    "physical_clearance", "physical_hole_clearance", "silk_clearance", "skew",
    "solder_mask_expansion", "solder_mask_sliver", "solder_paste_abs_margin",
    "solder_paste_rel_margin", "text_height", "text_thickness", "thermal_relief_gap",
    "thermal_spoke_width", "track_angle", "track_segment_length", "track_width", "via_count",
    "via_dangling", "via_diameter", "zone_connection",
)
_NO_UNIT = {"assertion", "disallow", "min_resolved_spokes", "solder_paste_rel_margin",
            "track_angle", "via_count", "zone_connection"}
_WORDS = {
    "disallow": ("track", "via", "through_via", "micro_via", "buried_via", "blind_via", "pad",
                 "zone", "text", "graphic", "hole", "footprint"),
    "zone_connection": ("solid", "thermal_reliefs", "none"),
}
_CLAUSES = ("constraint", "condition", "layer", "severity")
_SEVERITIES = ("error", "warning", "ignore", "exclusion")

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+|"')
_VERSION = re.compile(r"\(kicad_pcb\s*\(version\s+(\d+)\)")
_NET = re.compile(r'\(net\s+(?:(?:\d+\s+)?"((?:[^"\\]|\\.)*)"|\d+\s+([^\s()"]+))\s*\)')
_NAME_TEST = re.compile(r"\b(?:AB?|B)\.(NetName|NetClass)\s*[=!]=\s*'((?:\\'|[^'])+)'")
_CLASS_CALL = re.compile(r"\b(?:AB?|B)\.has(?:Exact)?Netclass\(\s*'((?:\\'|[^'])+)'\s*\)",
                         re.IGNORECASE)

#: ``{(kicad-cli, rules text, probe board): (loaded, line, why)}`` for this process: a
#: route grades the same rules many times. An answer KiCad did not give is not kept.
_SEEN: dict[tuple[str, str, str], tuple[bool, int | None, str | None]] = {}
_SEEN_MAX = 256


class DesignRulesError(RuntimeError):
    """The rules a board declares would not be in force, so DRC refuses to grade it.
    ``code`` is the ``error`` a tool returns, ``fix`` what to do about it."""

    code = "design_rules"
    fix = ""


class RulesFileNotLoadedError(DesignRulesError):
    """KiCad drops the board's ``.kicad_dru``: no custom rule would be checked (#848)."""

    code = "rules_file_not_loaded"
    fix = "correct the .kicad_dru at the line named in reason, then run the tool again"


# --- the file, read for its line numbers --------------------------------------------

@dataclass
class _Node:
    line: int
    start: int
    end: int
    items: list          # of _Node and (line, text) pairs

    def words(self) -> list[str]:
        return [_bare(i[1]) for i in self.items if isinstance(i, tuple)]

    def nodes(self) -> list[_Node]:
        return [i for i in self.items if isinstance(i, _Node)]

    @property
    def head(self) -> str:
        first = self.items[0] if self.items else None
        return first[1] if isinstance(first, tuple) else ""


def _bare(token: str) -> str:
    return token[1:-1] if len(token) > 1 and token.startswith('"') else token


def _tokens(text: str) -> Iterator[tuple[int, int, str]]:
    """``(line, offset, token)``. As in KiCad, a string ends on its line and a comment is
    a line whose first character is ``#``."""
    at = 0
    for n, line in enumerate(text.splitlines(keepends=True), 1):
        if not line.lstrip().startswith("#"):
            for m in _TOKEN.finditer(line):
                yield n, at + m.start(), m.group(0)
        at += len(line)


def _read(text: str) -> tuple[list[_Node], tuple[int, str] | None]:
    """The top-level lists, and ``(line, why)`` when the brackets or strings do not close."""
    top: list[_Node] = []
    stack: list[_Node] = []
    for line, at, token in _tokens(text):
        if token == '"':
            return top, (line, "a text in quotes is not closed on its line")
        if token == "(":
            stack.append(_Node(line, at, at, []))
        elif token == ")":
            if not stack:
                return top, (line, "a closing bracket has no opening one")
            node = stack.pop()
            node.end = at + 1
            (stack[-1].items if stack else top).append(node)
        elif stack:
            stack[-1].items.append((line, token))
            if token == "rule" and len(stack) > 1 and len(stack[-1].items) == 1:
                return top, _unclosed(stack[0])
        else:
            return top, (line, f"{token[:40]!r} is outside any bracket")
    if stack:
        return top, _unclosed(stack[0])
    return top, None


def _unclosed(node: _Node) -> tuple[int, str]:
    return node.line, f"{_title(node)} is not closed: a closing bracket is missing"


def _title(node: _Node) -> str:
    words = node.words()
    return f"rule {words[1]!r}" if node.head == "rule" and len(words) > 1 else f"({node.head}"


def _unknown(what: str, word: str, known: tuple[str, ...]) -> str:
    near = difflib.get_close_matches(word.lower(), known, n=1, cutoff=0.6)
    hint = (f"; did you mean {near[0]!r}?" if near
            else f"; KiCad takes {', '.join(known)}" if len(known) <= 12 else "")
    return f"unknown {what} {word!r}{hint}"


def _constraint_fault(node: _Node) -> tuple[int, str] | None:
    words = node.words()
    kind = words[1] if len(words) > 1 else ""
    if not kind:
        return node.line, "a constraint without a type"
    if kind not in CONSTRAINTS:
        return node.line, _unknown("constraint", kind, CONSTRAINTS)
    for word in words[2:] if kind in _WORDS else ():
        if word not in _WORDS[kind]:
            return node.line, _unknown(f"{kind} item", word, _WORDS[kind])
    for value in node.nodes():
        said = value.words()
        if value.head not in ("min", "opt", "max", "within_diff_pairs"):
            return value.line, _unknown("constraint value", value.head, ("min", "opt", "max"))
        if kind not in _NO_UNIT and len(said) == 2 and re.fullmatch(r"[-+]?[\d.]+", said[1]):
            return value.line, f"{said[1]!r} has no unit; write {said[1]}mm"
    return None


def _clause_fault(node: _Node) -> tuple[int, str] | None:
    if node.head not in _CLAUSES:
        return node.line, _unknown("clause", node.head, _CLAUSES)
    if node.head == "constraint":
        return _constraint_fault(node)
    words = node.words()
    if node.head == "severity" and (len(words) < 2 or words[1] not in _SEVERITIES):
        return node.line, _unknown("severity", words[1] if len(words) > 1 else "", _SEVERITIES)
    return None


def explain(text: str) -> tuple[int, str] | None:
    """``(line, what is wrong)`` in a rules file KiCad dropped, or ``None`` when this
    reader sees nothing wrong with it."""
    if text.startswith("\ufeff"):
        return 1, "the file starts with a byte-order mark; save it as UTF-8 without one"
    top, fault = _read(text)
    if top and top[0].head != "version":
        return top[0].line, "the file must start with (version 1)"
    for node in top:
        if node.head != "rule":
            continue
        for clause in node.nodes():
            if found := _clause_fault(clause):
                return found
    return fault


# --- KiCad's own answer -------------------------------------------------------------

def _layers_block(pcb_text: str) -> str:
    at = pcb_text.find("(layers")
    depth = 0
    for m in _TOKEN.finditer(pcb_text, at) if at >= 0 else ():
        depth += {"(": 1, ")": -1}.get(m.group(0), 0)
        if not depth:
            return pcb_text[at:m.end()]
    return '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))'


def _probe_board(pcb: Path) -> str:
    """One track inside an outline, on ``pcb``'s layers and in its file version."""
    text = pcb.read_text(encoding="utf-8", errors="replace")
    version = _VERSION.search(text)
    layers = _layers_block(text)
    top = re.search(r'\(0\s+"?([^\s")]+)', layers)
    return (f"(kicad_pcb (version {version.group(1) if version else 20241229}) "
            f'(generator "silkrein")\n{layers}\n'
            "(gr_rect (start -5 -5) (end 10 5) (stroke (width 0.1) (type solid)) "
            '(layer "Edge.Cuts"))\n'
            "(segment (start 0 0) (end 5 0) (width 0.2) "
            f'(layer "{top.group(1) if top else "F.Cu"}")))\n')


def _fires(cli: KiCadCli, board: str, rules: str) -> bool | None:
    """Is the canary reported when ``rules`` are loaded? ``None``: DRC gave no report."""
    with tempfile.TemporaryDirectory(prefix="dru_848_") as tmp:
        pcb = Path(tmp) / "canary.kicad_pcb"
        pcb.write_text(board, encoding="utf-8")
        pcb.with_suffix(".kicad_dru").write_bytes(
            (rules + _CANARY_RULE).encode("utf-8", "surrogateescape"))
        report = cli._drc_raw(pcb, report_path=Path(tmp) / "canary.json",
                              schematic_parity=False).report
    if not isinstance(report, dict):
        return None
    return any(_CANARY in str(v.get("description", "")) for v in report.get("violations") or ())


def _first_refused(cli: KiCadCli, board: str, text: str) -> tuple[int | None, str]:
    """Which rule KiCad does not take, in a file :func:`explain` finds nothing in."""
    top, _fault = _read(text)
    good, bad = 0, len(top)
    while bad - good > 1:
        mid = (good + bad) // 2
        if _fires(cli, board, text[:top[mid - 1].end]):
            good = mid
        else:
            bad = mid
    if not top:
        return None, "KiCad does not say why"
    node = top[bad - 1]
    why = ("; most likely its condition: an unknown property or function, or a syntax error"
           if any(n.head == "condition" for n in node.nodes()) else "")
    return node.line, f"KiCad does not take {_title(node)}{why}"


def _ask(cli: KiCadCli, board: str, text: str) -> tuple[bool | None, int | None, str | None]:
    fired = _fires(cli, board, text)
    if fired:
        return True, None, None
    # Not reported: the file was dropped, or this board cannot show it. The header alone
    # tells the two apart.
    if fired is None or not _fires(cli, board, _HEADER):
        return None, None, "DRC of the one-track test board gave no answer"
    line, why = explain(text) or _first_refused(cli, board, text)
    return False, line, why


def check_loaded(pcb: Path | str, dru: Path, cli: KiCadCli) -> dict:
    """``{"dru_loaded": True}``, or ``None`` there with a ``dru_not_checked`` reason when
    KiCad gave no answer. Raises :class:`RulesFileNotLoadedError` when it drops ``dru``."""
    try:
        text = dru.read_bytes().decode("utf-8", "surrogateescape")
        board = _probe_board(Path(pcb))
        key = (str(getattr(cli, "binary", "")), hashlib.sha256(dru.read_bytes()).hexdigest(), board)
        answer = _SEEN.get(key) or _ask(cli, board, text)
    except Exception as exc:  # recorded: the DRC itself still runs
        rec = unrun(exc, expected=TOOL_FAILURES, what="rules-file load check")
        return {"dru_loaded": None, "dru_not_checked": rec.pop("reason"),
                **{k: v for k, v in rec.items() if k != "checked"}}
    loaded, line, why = answer
    if loaded is None:
        return {"dru_loaded": None, "dru_not_checked": why}
    if len(_SEEN) >= _SEEN_MAX:
        _SEEN.clear()
    _SEEN[key] = answer
    if loaded:
        return {"dru_loaded": True}
    where = f" at line {line}" if line else ""
    refusal = (f"{dru.name} was NOT applied: KiCad rejects it{where} ({why}). It drops the "
               "whole file, so no custom rule would be checked and a DRC would prove nothing "
               "about them")
    raise RulesFileNotLoadedError(refusal)


# --- names that match nothing -------------------------------------------------------

def _matches(pattern: str, names: set[str]) -> bool:
    """KiCad's ``==`` on names: any letter case, ``*`` and ``?`` as wildcards (measured)."""
    want = re.escape(pattern.replace("{slash}", "/")).replace(r"\*", ".*").replace(r"\?", ".")
    rx = re.compile(want, re.IGNORECASE | re.DOTALL)
    return any(rx.fullmatch(n.replace("{slash}", "/")) for n in names)


def _pattern_hits(pattern: str, names: set[str]) -> bool:
    """A net-class pattern of the project: a wildcard, or a regular expression."""
    if _matches(pattern, names):
        return True
    try:
        rx = re.compile(pattern)
    except re.error:
        return False
    return any(rx.search(n) for n in names)


def _classes_in_use(pcb: Path, nets: set[str]) -> set[str] | None:
    """The net classes some net of the board is in; ``None`` with no project to read."""
    try:
        doc = json.loads(pcb.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
        settings = doc.get("net_settings") or {}
        used = {"Default"}
        for row in settings.get("netclass_patterns") or ():
            if _pattern_hits(str(row.get("pattern", "")), nets):
                used.add(str(row.get("netclass", "")))
        for net, classes in (settings.get("netclass_assignments") or {}).items():
            if net in nets:
                used.update([classes] if isinstance(classes, str) else map(str, classes or ()))
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    return used


def unmatched_names(pcb: Path | str, dru: Path) -> list[dict]:
    """A row per net or net-class name in a rule's condition that nothing on the board
    has: ``{rule, line, kind, name, message}``. KiCad says nothing about these either."""
    pcb = Path(pcb)
    text = dru.read_text(encoding="utf-8", errors="replace")
    if "'" not in text:
        return []
    # imported here: sexpr needs sexpdata, and importing drc must not
    from .sexpr import unescape

    nets = {unescape(a or b) for a, b in _NET.findall(
        pcb.read_text(encoding="utf-8", errors="replace"))} - {""}
    known = {"NetName": nets, "NetClass": _classes_in_use(pcb, nets)}
    out: dict[tuple, dict] = {}
    for rule in _read(text)[0]:
        if rule.head != "rule":
            continue
        for clause in rule.nodes():
            if clause.head != "condition":
                continue
            # as KiCad reads it: the string first, then \' in a name (#106)
            said = unescape(" ".join(clause.words()[1:]))
            tests = [*_NAME_TEST.findall(said),
                     *(("NetClass", name) for name in _CLASS_CALL.findall(said))]
            for prop, literal in tests:
                name = literal.replace("\\'", "'")
                have = known[prop]
                if have is None or _matches(name, have):
                    continue
                what = "net" if prop == "NetName" else "net class"
                near = suggest_nets(name, have)
                hint = f" (did you mean {' or '.join(map(repr, near))}?)" if near else ""
                lacks = "is not on the board" if what == "net" else "has no net on the board"
                out.setdefault((rule.start, prop, name), {
                    "rule": [*rule.words(), ""][1], "line": clause.line, "kind": what,
                    "name": name,
                    "message": f"{dru.name} line {clause.line}: {_title(rule)} names {what} "
                               f"{name!r}, which {lacks}{hint}; that test matches nothing"})
    return list(out.values())


__all__ = ["CONSTRAINTS", "DesignRulesError", "RulesFileNotLoadedError", "check_loaded",
           "explain", "unmatched_names"]
