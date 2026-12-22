"""#593 — words into lines of text, tick labels into numbers, axis titles into units."""
from __future__ import annotations

import itertools
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

from silkroute.parts.extraction.curve_reader.page import Text
from silkroute.parts.footprints.triage_units import _resolve_unit

__all__ = ["Tick", "axis_quantity", "is_glued_number", "is_number", "lines_of", "ticks_of",
           "title_unit"]

#: What a dash can be printed as: hyphen, en and em dash, minus sign, non-breaking hyphen.
DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2212"
_MINUS = str.maketrans(dict.fromkeys(DASHES, "-"))
#: The prefixes a tick label ends in. A lone ``P`` is no prefix a datasheet uses: it is
#: what the micro sign of a symbol font comes out as.
_PREFIX = {"": 1.0, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
           "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "P": 1e-6}
_TICK = re.compile(r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[+-]?\.\d+)"
                   r"(?:[eE]([+-]?\d+)|([a-zA-Zµμ]))?")
_POWER = re.compile(r"[+-]?\d{1,2}")


@dataclass(frozen=True)
class Tick:
    """A tick label: its number, where its middle is, and whether its prefix was a
    ``P`` that was taken for the micro sign."""

    text: str
    value: float
    x: float
    y: float
    box: tuple[float, float, float, float]
    misread_micro: bool = False


def _overlap(a: Text, b: Text) -> float:
    return min(a.y1, b.y1) - max(a.y0, b.y0)


def lines_of(words: Iterable[Text], gap: float = 1.0) -> list[Text]:
    """Words joined into runs of text, each a :class:`Text` over all of it. Words
    further apart than ``gap`` line heights stay apart, and a subscript joins the word
    it hangs on without a space (``V`` + ``IN``)."""
    runs: list[list[Text]] = []
    for w in sorted(words, key=lambda w: (w.x0, w.y0)):
        near = []
        for run in runs:
            last, tall = run[-1], max(run, key=lambda t: t.height)
            space = w.x0 - last.x1
            if (-0.8 <= space <= gap * tall.height
                    and _overlap(w, tall) >= 0.5 * min(w.height, tall.height)
                    and abs(w.cy - tall.cy) < 0.5 * tall.height):
                near.append((abs(w.cy - tall.cy), space, run))
        if near:
            min(near, key=lambda n: n[:2])[2].append(w)
        else:
            runs.append([w])
    out = []
    for run in runs:
        tall = max(t.height for t in run)
        text = run[0].text
        for a, b in itertools.pairwise(run):
            text += (" " if b.x0 - a.x1 > 0.12 * tall else "") + b.text
        out.append(Text(text, run[0].x0, min(t.y0 for t in run), max(t.x1 for t in run),
                        max(t.y1 for t in run)))
    return sorted(out, key=lambda t: (round(t.cy, 1), t.x0))


def _number(text: str) -> tuple[float, bool] | None:
    """``"10k"`` → 10000; ``None`` when the text is not a number and nothing else."""
    m = _TICK.fullmatch(text.translate(_MINUS))
    if not m or (m[3] or "") not in _PREFIX:
        return None
    base = float(m[1].replace(",", ""))
    if m[2]:
        return base * 10.0 ** int(m[2]), False
    scaled = float(f"{base * _PREFIX[m[3] or '']:.12g}")
    return (scaled, m[3] == "P") if math.isfinite(scaled) else None


def _is_raised(small: Text, base: Text) -> bool:
    return (-0.5 <= small.x0 - base.x1 <= 0.15 * base.height
            and small.height <= 0.85 * base.height and small.cy < base.cy - 0.1 * base.height
            and small.y1 > base.y0)


def ticks_of(words: Iterable[Text]) -> list[Tick]:
    """Every word that is a number, a power such as 10 with a raised -3 read as one. A
    raised part that is no whole number leaves its base out as well."""
    words = [w for w in words if w.upright]
    raised: dict[int, Text] = {}
    for i, base in enumerate(words):
        near = [w for w in words if w is not base and _is_raised(w, base)]
        if near:
            raised[i] = min(near, key=lambda w: w.x0)
    exponents = {id(w) for w in raised.values()}
    out = []
    for i, w in enumerate(words):
        if id(w) in exponents:
            continue
        power, got = raised.get(i), _number(w.text)
        box, text = w.box, w.text
        if power is not None:
            exponent = power.text.translate(_MINUS)
            text, box = f"{w.text}^{exponent}", (w.x0, power.y0, power.x1, w.y1)
            mantissa = re.fullmatch(r"(?:([\d.]+)[x\u00d7·])?10", w.text)
            got = ((float(mantissa[1] or 1) * 10.0 ** int(exponent), False)
                   if mantissa and _POWER.fullmatch(exponent) else None)
        if got is not None:
            out.append(Tick(text, got[0], (box[0] + box[2]) / 2, w.cy, box, got[1]))
    return out


# --- axis titles ------------------------------------------------------------

_IN_BRACKETS = re.compile(r"(.*?)\s*[(\[]\s*([^()\[\]]+?)\s*[)\]]\s*$")
_AFTER_DASH = re.compile(rf"(.*?\w.*?)\s*(?:\s[{DASHES}]|,|/)\s*([^\s,/]{{1,6}})\s*$")
_BARE_PERCENT = re.compile(r"(.*\w)\s*(%)\s*$")

#: Axis titles whose quantity is certain, for the unit named beside them: triage's own
#: names, a condition's for an x axis and a field's for a y axis.
_QUANTITIES = (
    ("efficiency_pct", "%", r"(?:[\w ]*\b)?efficiency|η"),
    ("iout", "A", (r"load|(?:dc )?(?:output|load) current(?: ?,? ?i ?(?:out|load|o|l))?"
                   r"|i ?_?(?:out|load|o)|(?:output|load) ?,? ?i ?_?(?:out|load|o)?"
                   r"|i ?_?(?:out|load|o) ?-? ?(?:output|load) current")),
    ("vin", "V", (r"input voltage(?: ?,? ?v ?_?in?)?|v ?_?in?"
                  r"|v ?_?in? ?-? ?input voltage")),
    ("vout", "V", (r"output voltage(?: ?,? ?v ?_?o(?:ut)?)?|v ?_?o(?:ut)?"
                    r"|v ?_?o(?:ut)? ?-? ?output voltage")),
    ("vs", "V", r"supply voltage(?: ?,? ?v ?_?(?:s|dd|cc))?|v ?_?(?:s|dd|cc)"),
    ("freq", "Hz", r"frequency"),
    ("temperature", "degC", (r"(?:ambient |junction |free-air )?temperature"
                             r"(?: ?,? ?t ?_?[aj])?|t ?_?[aj]"
                             r"|t ?_?[aj] ?-? ?(?:ambient |junction )?temperature")),
)


_RESISTANCE = re.compile(r"resistance|\br ?ds", re.IGNORECASE)
_SYMBOLS = re.compile(r"^([mkM]?)[W:]$")


def title_unit(title: str) -> tuple[str, str] | None:
    """``"LOAD CURRENT (mA)"`` → ``("LOAD CURRENT", "mA")``. ``None`` when the title
    gives no unit: what follows a dash counts only when it is a known unit. Units
    whose sign came out as a symbol font's letter are mended: a resistance in ``mW`` is
    in mΩ, ``qC`` is °C and ``PA`` is µA."""
    got = _name_and_unit(title)
    if not got:
        return None
    unit = _SYMBOLS.sub(r"\1Ω", got[1]) if _RESISTANCE.search(got[0]) else got[1]
    unit = re.sub(r"^[qo˚º]\s?C$", "°C", unit)                    # a degree sign
    return got[0], re.sub(r"^P(?=[AVsHFW]$)", "µ", unit)


def _name_and_unit(title: str) -> tuple[str, str] | None:
    title = " ".join(title.split())
    if (m := _IN_BRACKETS.fullmatch(title)) and not re.fullmatch(r"[\d.]+", m[2]):
        return m[1].strip(), m[2]
    for pattern in (_AFTER_DASH, _BARE_PERCENT):
        m = pattern.fullmatch(title)
        if m and m[2] and _resolve_unit(m[2]):
            return m[1].strip(f" {DASHES}"), m[2]
    return None


def axis_quantity(title: str, unit: str) -> str | None:
    """Triage's name for what an axis shows, or ``None`` when that is not certain."""
    known = _resolve_unit(unit)
    name = title.translate(_MINUS).strip().casefold()
    return next((q for q, u, words in _QUANTITIES
                 if known and known[0] == u and re.fullmatch(words, name)), None)


def is_glued_number(text: str) -> bool:
    """``1000``..``10-3``: could this be 10 to a power whose exponent lost its place?"""
    return bool(re.fullmatch(rf"10[{DASHES}]\d{{1,2}}", text))


def is_number(text: str) -> bool:
    return _number(text) is not None
