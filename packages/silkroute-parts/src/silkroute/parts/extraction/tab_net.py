"""Is the tab of a power package on the net of the lead it is one piece with? (#574)

In an SOT-223, an SOT-89, a DPAK and a D2PAK the middle lead is part of the metal under
the die, and so is the tab. A reading that puts VOUT on lead 2 and GND on the tab makes a
symbol with two nets on one piece of metal: wired as drawn the part shorts them, and
neither ERC nor DRC can see it. The copper is right, so no reference shows it either.

A few parts do have the tab apart from the middle lead (BSP75N: drain and source). That is
why this is a question for the datasheet, and never a contradiction.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

from silkroute.parts.extraction.exposed_pad import exposed_labels, is_exposed_label
from silkroute.parts.extraction.joined_leads import terminal
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.footprints.land_numbering import tab_and_middle
from silkroute.parts.footprints.parse import Footprint
from silkroute.parts.symbols.pin_functions import (
    is_ground_name,
    name_segments,
    normalize_function,
)

_OUTPUT = re.compile(r"V?OUT(PUT)?\d?|VO\d?|\dV\dOUT|VREG|\+?\d+(\.\d+)?V|\d+V\d+|LX|SW")
_INPUT = re.compile(r"P?V?IN(PUT)?|V(CC|DD|BB|BAT|S)")
_MAIN_TERMINAL = re.compile(r"(?:MT|T|A)_?([12])")
_LETTERS = frozenset("DSCEAKG")
# English words of a sentence that are pin names as well.
_ENGLISH = frozenset({"IN", "OUT", "A", "S", "D", "C", "E", "G", "K", "T", "INPUT", "OUTPUT"})
_NO_NET = re.compile(r"\b(NOT|NEVER|NO|ISOLATED|FLOAT\w*|UNCONNECTED|OPEN|SAME)\b")

# What is on neither end of a load or a pass transistor's channel at once.
_HOT, _COLD = frozenset({"output", "input", "D", "C"}), frozenset({"ground", "S", "E"})


def _kinds(name: str, function: str | None = None) -> set[str]:
    """What a pin name can be: a rail or a transistor's terminal. Empty for any other."""
    out: set[str] = set()
    for word in name_segments(name):
        letter = terminal(word)
        if is_ground_name(word):
            out.add("ground")
        elif _OUTPUT.fullmatch(word):
            out.add("output")
        elif _INPUT.fullmatch(word):
            out.add("input")
        elif letter in _LETTERS:
            out.add(letter)
        elif m := _MAIN_TERMINAL.fullmatch(word):       # of a triac
            out.add(f"T{m[1]}")
    said = {"ground": "ground", "power_out": "output"}.get(normalize_function(function))
    return out or ({said} if said and is_exposed_label(name) else set())


def _hint_kinds(hint: str, names: Mapping[str, str]) -> set[str]:
    """``names``: the pins by number, for a hint such as "connected to pin 1"."""
    text = hint.upper()
    words = [w for w in re.split(r"[^A-Z0-9+\-]+", text) if w]
    if _NO_NET.search(text):
        return set()
    if leads := re.findall(r"\b(?:PIN|LEAD)S?\s*(\d+)", text):
        return _kinds(names[leads[0]]) if len(leads) == 1 and names.get(leads[0]) else set()
    if len(words) > 2:
        words = [w for w in words if w not in _ENGLISH]
    return set().union(*map(_kinds, words)) if words else set()


def _apart(a: str, b: str) -> bool:
    """Whether two kinds cannot be one net of one piece of metal."""
    if a == b or {a, b} == {"K", "C"}:          # both are written for a cathode
        return False
    if (a in _HOT and b in _COLD) or (b in _HOT and a in _COLD) or {a, b} == {"input", "output"}:
        return True
    both = {a, b}
    return both <= _LETTERS or both == {"T1", "T2"}


def _said(e: FootprintExtraction | None, symbol: Mapping[str, str], tab: str,
          middle: str | None) -> list[tuple[str, set[str]]]:
    """``(who says what, its kinds)`` of the middle lead, the tab's pin and the hint."""
    out: list[tuple[str, set[str]]] = []
    pins = {n: [(symbol[n], None)] for n in (middle, tab) if n in symbol}
    if e is not None:
        labels = exposed_labels(e)
        for p in e.pins:
            number = p.number.strip()
            number = tab if is_exposed_label(number) else labels.get(number.upper(), number)
            if number in (middle, tab):
                pins.setdefault(number, []).append((p.name or "", p.function))
    for number, named in pins.items():
        what = f"lead {number}" if number == middle else f"the tab, pad {number},"
        out += [(f"{what} is {name!r}", kinds) for name, function in dict.fromkeys(named)
                if (kinds := _kinds(name, function))]
    hint = ((e.exposed_pad.net_hint if e and e.exposed_pad else None) or "").strip()
    if kinds := _hint_kinds(hint, symbol):
        out.append((f"the tab is said to be connected to {hint!r}", kinds))
    return out


def tab_on_another_net(fp: Footprint, e: FootprintExtraction | None,
                       symbol: Mapping[str, str] | None) -> str | None:
    """What to ask when the names put the tab and its middle lead on two nets; None when
    they agree, say nothing, or the package has no such pair."""
    pair = tab_and_middle(fp)
    if pair is None:
        return None
    said = _said(e, symbol or {}, *pair)
    for i, (first, mine) in enumerate(said):
        for second, theirs in said[i + 1:]:
            if all(_apart(a, b) for a in mine for b in theirs):
                return (f"{first} and {second}, and in this package the tab and the middle lead "
                        f"are one piece of metal: wired like that the part may short the two "
                        f"nets. Check in the datasheet what the tab is connected to")
    return None


__all__ = ["tab_on_another_net"]
