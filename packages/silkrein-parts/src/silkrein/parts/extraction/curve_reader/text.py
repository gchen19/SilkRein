"""#593 — words into lines of text, tick labels into numbers, axis titles into units."""
from __future__ import annotations

import itertools
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from silkrein.parts.extraction.curve_reader.page import Text
from silkrein.parts.footprints.triage_units import _resolve_unit

__all__ = ["Tick", "axis_quantity", "is_glued_number", "is_number", "is_tick", "lines_of",
           "one_notation", "ticks_of", "title_unit"]

#: What a dash can be printed as: hyphen, en and em dash, minus sign, non-breaking hyphen.
DASHES = "-\u2010\u2011\u2012\u2013\u2014\u2212"
_MINUS = str.maketrans(dict.fromkeys(DASHES, "-"))
#: The prefixes a tick label ends in. A lone ``P`` is no prefix a datasheet uses: it is
#: what the micro sign of a symbol font comes out as.
_PREFIX = {"": 1.0, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
           "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "P": 1e-6}
_TICK = re.compile(r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[+-]?\.\d+)"
                   r"(?:[eE]([+-]?\d+)|([a-zA-Zµμ]))?")
#: A comma that can only be a decimal one: ``0,100`` and ``1,5``, but not ``1,000``.
_DECIMAL_COMMA = re.compile(r"[+-]?(?:0+,\d+|\d+,(?:\d{1,2}|\d{4,}))(?![\d,])")
_WITH_UNIT = re.compile(r"(.*?\d)([^\d\s.,+-]+)")
_POWER = re.compile(r"[+-]?\d{1,2}")


@dataclass(frozen=True)
class Tick:
    """A tick label: its number, where its middle is, whether its prefix was a ``P`` that
    was taken for the micro sign, and the unit printed with it (``10%``, ``0.5 W``)."""

    text: str
    value: float
    x: float
    y: float
    box: tuple[float, float, float, float]
    misread_micro: bool = False
    unit: str = ""


def _overlap(a: Text, b: Text) -> float:
    return min(a.y1, b.y1) - max(a.y0, b.y0)


def lines_of(words: Iterable[Text], gap: float = 1.0,
             starts: Iterable[Text] = ()) -> list[Text]:
    """Words joined into runs of text, each a :class:`Text` over all of it. Words
    further apart than ``gap`` line heights stay apart, and a subscript joins the word
    it hangs on without a space (``V`` + ``IN``). Each of ``starts`` begins a run of its own
    where more than a space is before it."""
    first = {w.box for w in starts}
    runs: list[list[Text]] = []
    for w in sorted(words, key=lambda w: (w.x0, w.y0)):
        near = []
        for run in runs:
            last, tall = run[-1], max(run, key=lambda t: t.height)
            space = w.x0 - last.x1
            if (-0.8 <= space <= gap * tall.height
                    and _overlap(w, tall) >= 0.5 * min(w.height, tall.height)
                    and abs(w.cy - tall.cy) < 0.5 * tall.height
                    and not (w.box in first and space > 0.5 * tall.height)):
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
    text = text.translate(_MINUS)
    if _DECIMAL_COMMA.match(text):
        text = text.replace(",", ".", 1)
    m = _TICK.fullmatch(text)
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


def _with_unit(text: str) -> tuple[str, str]:
    """``"200mW"`` → ``("200", "mW")``; the unit is empty where none is known."""
    m = _WITH_UNIT.fullmatch(text)
    if m and _number(text) is None and _resolve_unit(m[2]):
        return m[1], m[2]
    return text, ""


def _follower(w: Text, words: list[Text]) -> Text | None:
    """The word printed right after a number, a space away at most."""
    near = [o for o in words if o is not w and w.y0 < o.cy < w.y1
            and -0.5 <= o.x0 - w.x1 <= 0.8 * w.height and not is_number(o.text)]
    return min(near, key=lambda o: o.x0, default=None)


def _spaced(w: Text, words: list[Text]) -> tuple[Text, str] | None:
    """A number with the prefix or the unit that a space sets off from it (``100 m``,
    ``0.5 W``). ``None`` when another word follows: the number is part of a text."""
    after = _follower(w, words)
    if after is None:
        return w, ""
    text = after.text
    if text in _PREFIX and _number(w.text + text) is not None:
        return replace(w, text=w.text + text, x1=after.x1), ""
    return (replace(w, x1=after.x1), text) if _resolve_unit(text) else None


def ticks_of(words: Iterable[Text]) -> list[Tick]:
    """Every word that is a number, a power such as 10 with a raised -3 read as one. A
    raised part that is no whole number leaves its base out as well, and so does a word
    after a number that is neither its prefix nor its unit."""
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
        power = raised.get(i)
        if power is not None:
            exponent = power.text.translate(_MINUS)
            box = (w.x0, power.y0, power.x1, w.y1)
            mantissa = re.fullmatch(r"(?:([\d.]+)[x\u00d7·])?10", w.text)
            if mantissa and _POWER.fullmatch(exponent):
                out.append(Tick(f"{w.text}^{exponent}",
                                float(mantissa[1] or 1) * 10.0 ** int(exponent),
                                (box[0] + box[2]) / 2, w.cy, box))
            continue
        text, unit = _with_unit(w.text)
        got = _number(text)
        whole = (w, unit) if unit or got is None else _spaced(w, words)
        if got is None or whole is None:
            continue
        t, unit = whole
        got = got if unit else _number(t.text)
        out.append(Tick(t.text if _with_unit(t.text)[1] or not unit else f"{t.text} {unit}",
                        got[0], t.cx, t.cy, t.box, got[1], unit))
    return out


def one_notation(ticks: list[Tick]) -> list[Tick]:
    """One axis writes all its commas alike: beside ``0,500`` the label ``1,000`` is 1."""
    if not any(_DECIMAL_COMMA.match(k.text.translate(_MINUS)) for k in ticks):
        return ticks
    plain = [(k, _number(k.text.replace(",", "."))) for k in ticks]
    return [replace(k, value=got[0]) if "," in k.text and got else k for k, got in plain]


# --- axis titles ------------------------------------------------------------

_IN_BRACKETS = re.compile(r"(.*?)\s*[(\[]\s*([^()\[\]]+?)\s*[)\]]\s*$")
_AFTER_DASH = re.compile(rf"(.*?\w.*?)\s*(?:\s[{DASHES}]|,|/)\s*([^\s,/]{{1,6}})\s*$")
_BARE_PERCENT = re.compile(r"(.*\w)\s*(%)\s*$")

#: Axis titles whose quantity is certain, for the unit named beside them: triage's own
#: names, a condition's for an x axis and a field's for a y axis.
_QUANTITIES = (
    ("efficiency_pct", "%", r"(?:[\w ]*\b)?efficiency|η"),
    ("iout", "A", (r"load|(?:dc )?(?:output|load) current(?: ?,? ?i ?(?:out|load|o|l))?"
                   r"|i ?[_-]?(?:out|load|o)|(?:output|load) ?,? ?i ?_?(?:out|load|o)?"
                   r"|i ?_?(?:out|load|o) ?-? ?(?:output|load) current")),
    ("vin", "V", (r"input voltage(?: ?,? ?v ?_?in?)?|v ?_?in?"
                  r"|v ?_?in? ?-? ?input voltage")),
    ("vout", "V", (r"output voltage(?: ?,? ?v ?_?o(?:ut)?)?|v ?_?o(?:ut)?"
                    r"|v ?_?o(?:ut)? ?-? ?output voltage")),
    ("vs", "V", r"supply voltage(?: ?,? ?v ?_?(?:s|dd|cc))?|v ?_?(?:s|dd|cc)"),
    ("freq", "Hz", r"frequency"),
    ("temperature", "degC", (r"(?:ambient |junction |free-air )?temperature"
                             r"(?: ?,? ?t ?_?[aj])?|t ?_?[aj]"
                             r"|t ?_?[aj] ?-? ?(?:ambient |junction )?temperature"
                             r"|(?:t ?_?c ?-? ?)?case temperature")),
    # a MOSFET's and a linear regulator's (#823)
    ("vgs", "V", r"(?:v ?_?gs ?-? ?)?gate[ -]to[ -]source voltage|v ?_?gs"),
    ("rds_on", "ohm", (r"(?:r ?_?ds ?_?\(?on\)? ?-? ?)?(?:drain[ -]to[ -]source )?on[ -]?"
                       r"(?:state )?resistance|r ?_?ds ?_?\(?on\)?")),
    ("gate_threshold_voltage", "V", (r"(?:v ?_?gs ?_?\(?th\)? ?-? ?)?(?:gate )?threshold voltage"
                                     r"|v ?_?gs ?_?\(?th\)?")),
    ("dropout_voltage", "V", (r"dropout(?: voltage)?(?: ?,? ?v ?_?do)?"
                              r"|v ?_?do(?: ?-? ?dropout voltage)?")),
    ("psrr_db", "dB", (r"power[ -]supply (?:ripple )?rejection(?: ratio)?(?: ?,? ?\(?psrr\)?)?"
                       r"|psrr")),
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
    """``10-3``: could this be 10 to a power whose exponent lost its place?"""
    return bool(re.fullmatch(rf"10[{DASHES}]\d{{1,2}}", text))


def is_number(text: str) -> bool:
    return _number(text) is not None


def is_tick(text: str) -> bool:
    """A number, or one with a percent sign: what stands along an axis."""
    return is_number(text) or is_number(text.removesuffix("%").strip())
