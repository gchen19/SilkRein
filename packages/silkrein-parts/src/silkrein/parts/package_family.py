"""Package names as datasheets print them: which family, how many pins (#576).

``SOIC (8)``, ``VSSOP DGK 8``, ``8-Lead MSOP``, ``SOT-23-5`` and ``UFQFPN32`` all
name a package. :func:`find_packages` reads such phrases out of a line of text,
and :func:`same_family` says whether two vendors' names mean the same kind of
package (TI's VSSOP is everyone else's MSOP).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

_DASHES = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-")
                        | {"\u2122": " ", "\u00ae": " ", "\u00a0": " ",
                           "\u00b2": "2", "\u00b3": "3", "\u00b5": "U", "\u03bc": "U"})


def plain(text: str) -> str:
    """Upper case, with the dashes and superscripts vendors use made ASCII."""
    return text.translate(_DASHES).upper()


# Pattern of one family name -> the classes it belongs to. First full match wins.
_CLASSES: tuple[tuple[str, str], ...] = (
    (r"H?TVSOP", "tvsop"),
    (r"(H|HT|E|P)?TSSOP", "tssop"),
    (r"(H|E)?(MSOP|VSSOP)|UMAX|USOP|MICRO-?(8|10)", "msop"),
    (r"H?(SSOP|QSOP)", "ssop"),
    (r"(H|P|E)?(SO|SOP|SOIC)([_-]?[NW])?|DSO", "so"),
    (r"TSOP-?[1-9]", "tsop sot23"),
    (r"H?TSOP(-?I{1,2})?", "tsop"),
    (r"LFCSP|MLF|MLP|LLP|LPCC", "qfn dfn"),
    (r"[A-Z]{0,4}DFN|(X\d?|[A-Z]{0,2})SON", "dfn"),
    (r"[A-Z]{0,4}(QFN|QFPN)", "qfn"),
    (r"[A-Z]{0,4}QFP", "qfp"),
    (r"DSBGA|WCSP", "csp bga"),
    (r"[A-Z]{0,3}(CSP|WLP)", "csp"),
    (r"[A-Z]{0,4}BGA", "bga"),
    (r"[A-Z]{0,3}LGA", "lga"),
    (r"[A-Z]{0,2}LCC", "lcc"),
    (r"[A-Z]{0,3}DIP", "dip"),
    (r"T?SOT-?23[A-Z]?|TSOT|TO-?236[A-Z]{0,2}|SC-?59|SOT-?346|T?SOT-?2[568]|SC-?74A?", "sot23"),
    (r"SOT-?457|SOT-?753|SUPERSOT-?[36]", "sot23"),
    (r"SC-?70|SOT-?3[2356]3|SC-?88A?", "sc70"),
    (r"SOT-?(416|490|523|553|563|583|666|5X3)|SC-?(75|89)A?", "sot5x3"),
    (r"SOT-?223|TO-?261[A-Z]{0,2}|SC-?73", "sot223"),
    (r"SOT-?89|TO-?243[A-Z]{0,2}|SC-?62", "sot89"),
    (r"TO-?252[A-Z]{0,2}|D-?PAK", "dpak"),
    (r"TO-?263[A-Z]{0,2}|D2-?PAK|DD-?PAK", "d2pak"),
    (r"TO-?268[A-Z]{0,2}|D3-?PAK", "d3pak"),
    (r"TO-?(92|226)[A-Z]{0,2}", "to92"),
    (r"SMA|DO-?214AC", "sma"),
    (r"SMB|DO-?214AA", "smb"),
    (r"SMC|DO-?214AB", "smc"),
)

# Names whose number fixes the lead count.
_FIXED_PINS = {"SOT-323": 3, "SOT-353": 5, "SOT-363": 6, "SC-88A": 5, "SC-88": 6,
               "SOT-25": 5, "SOT-26": 6, "SOT-553": 5, "SOT-563": 6, "SOT-416": 3,
               "SOT-523": 3, "SOT-457": 6, "SOT-753": 5, "SC-59": 3, "SOT-346": 3,
               "SOT-28": 8, "TSOT-25": 5, "TSOT-26": 6, "TSOT-28": 8, "SOT-583": 8,
               "MICRO8": 8, "MICRO10": 10, "SUPERSOT3": 3, "SUPERSOT6": 6}

# Names carrying a number of their own come first: their digits are no pin count.
_NAME = (
    r"(?:TSOT-?2[3568]|TSOT|SOT-?5X3|SUPERSOT-?[36]|MICRO-?(?:8|10)(?!\s*LEADLESS)"
    r"|SOT-?\d{2,3}[A-Z]?|TO-?\d{2,3}[A-Z]{0,2}|SC-?\d{2}A?|SOD-?\d{2,3}[A-Z]{0,2}"
    r"|DO-?\d{2,3}[A-Z]{0,2}|D[23]?-?PAK|DD-?PAK|SM[ABC]|(?<=PG-)DSO"
    r"|(?:(?:SO|HSO)(?=\s+POWERPAD))"
    r"|[EHMPQSTUV]{0,3}(?:SOIC|SOP)(?:_[NW]|W)?"
    r"|H?TSOP|UMAX|LFCSP|MLF|MLP|LLP|LPCC"
    r"|[A-Z]{0,4}DFN|(?:X\d?|[HWVUTL]{0,2})SON"
    r"|[A-Z]{0,4}(?:QFN|QFPN|QFP|BGA)|[A-Z]{0,3}(?:CSP|WLP|LGA|DIP)|[PCJ]?LCC"
    r"|H?SO)"
)
_CODE = r"[A-Z]{1,4}"
_QTY = r"(?![\d.,]*\d)(?!\s*(?:/|UNITS|TAPE|REEL|MM|MIL))"
# Infineon writes PG- (green package) before its names: PG-TO252-3, PG-DSO-8.
_NAME_RE = re.compile(rf"(?<![A-Z0-9/])(?:(?<=\bPG-)|(?<![A-Z]-))({_NAME})(?![A-Z])")
# "SO PowerPAD (DDA)", "SOT-23-THIN (DDC)"
_QUAL = r"\s*(?:-\s*THIN|POWERPAD\S*)?"
# What may follow a family name, most specific first. Groups: code, pins.
_AFTER = tuple(re.compile(p) for p in (
    rf"{_QUAL}\s*\(({_CODE})\)\s*(\d{{1,4}}){_QTY}",             # SOIC (D) | 8
    rf"{_QUAL}\s+({_CODE})\s+(\d{{1,4}}){_QTY}",                       # SOIC D 8
    r"()\s*\(\s*(\d{1,4})\s*\)",                                       # SOIC (8)
    r"()-?(\d{1,4})L?(?:-\d*EP)?(?![\d.,]*\d)(?![A-Z])",                  # SOIC-8, UFQFPN32
    r"()\s*,?\s*(\d{1,3})[-\s]*(?:LEADS?|LDS?|PINS?|BALLS?|BUMPS?|L)\b",
    rf"()\s+(\d{{1,3}}){_QTY}(?![\w-])",                                  # SOIC 8
))
_CODE_BEFORE = re.compile(rf"\b({_CODE})\s*\(\s*$")                       # D (SOIC, 8)
_PINS_IN = re.compile(r"\s*,\s*(\d{1,4})\s*\)")
_LEADS = re.compile(r"(?<![\d.])(\d{1,4})[-\s]*(?:LEADS?|LDS?|PINS?|BALLS?|BUMPS?|L)\b"
                    r"|;\s*(\d{1,4})\s+LEADS\b")
_COUNT_BEFORE = re.compile(r"(?<![\d.,-])(\d{1,3})[-\s]+(?:(?:NARROW|WIDE|THIN|PLASTIC)\s+)*$")
_NOT_CODES = {"PIN", "PINS", "LEAD", "LD", "BODY", "TAPE", "REEL", "TUBE", "RAIL", "CASE",
              "MM", "PB", "FREE", "AND", "OR", "THE", "FOR", "WITH", "TO", "PACK"}


@dataclass(frozen=True)
class PackageName:
    """One package phrase: ``family`` as printed (ASCII, upper), pins and code
    when the phrase gives them."""
    family: str
    pins: int | None = None
    code: str = ""


def _dashed(name: str) -> str:
    name = re.sub(r"^(MICRO|SUPERSOT)-", r"\1", name)
    return re.sub(r"^(SOT|TSOT|TO|SC|SOD|DO)-?(?=\d)", r"\1-", name)


# The same package, as other makers write it. Groups: name, count.
_LEADS_WORD = r"(?:PINS?|LEADS?|LDS?|BALLS?|BUMPS?|L)"
_SPELLINGS = tuple(re.compile(p) for p in (
    rf"{_CODE}\s*\(\s*({_NAME}(?:-\d+)?)\s*(?:,\s*|\)\s*\|?\s*)(\d{{1,4}})\)?",   # D (SOIC, 8)
    rf"({_NAME}(?:-\d+)?)\s*\(\s*{_CODE}\s*(?:,\s*|\)\s*\|?\s*)(\d{{1,4}})\)?",   # SOIC (D) 8
    rf"({_NAME})\s*\(\s*(\d{{1,4}})[-\s]*{_LEADS_WORD}?\s*\)",                     # SOIC (8)
    rf"({_NAME})[-\s]*(\d{{1,4}})[-\s]*{_LEADS_WORD}",                             # SOIC-8L
    rf"({_NAME})-(\d{{1,4}})\s*\([^)]*\)",                                      # SOIC-8 (D)
))
# 8-Lead PDIP, 16-PDIP, 8L SOIC, 8-Lead Plastic SO, 20-Lead (4mm x 4mm) QFN
_COUNT_FIRST = re.compile(
    rf"(\d{{1,4}})(?:[-\s]*{_LEADS_WORD}(?![A-Z]))?[-\s]+(?:\([^)]*\)\s*)?(?:PLASTIC\s+)?({_NAME}(?:-\d+)?)"
    rf"(-\d*EP)?(?:\s*\([^)]*\))?")
# 8-Lead Mini Small Outline Package [MSOP]
_BRACKETED = re.compile(rf"(\d{{1,4}})[-\s]*{_LEADS_WORD}\b.*\[({_NAME})(_EP)?(?:_[A-Z]+)?\]")


@lru_cache(maxsize=4096)
def one_spelling(name: str | None) -> str:
    """``name`` in capitals, with the lead count behind the family as KiCad has it:
    ``SOIC-8`` for ``D (SOIC, 8)``, ``8-Lead SOIC``, ``SOIC (8)`` and ``8L SOIC``,
    ``TO252-3`` for ``PG-TO252-3``. Any other name stays as it is."""
    text = re.sub(r"^PG-(?!DSO)", "", plain(name or "").strip())
    if m := next((m for p in _SPELLINGS if (m := p.fullmatch(text))), None):
        return _with_count(m.group(1), m.group(2)) if _can_have(*m.groups()) else text
    if m := _COUNT_FIRST.fullmatch(text) or _BRACKETED.fullmatch(text):
        ep = "-1EP" if m.group(3) else ""
        return _with_count(re.sub(r"_[NW]$", "", m.group(2)), m.group(1)) + ep
    return text


def _can_have(family: str, count: str) -> bool:
    """SOT-23 (318) and SOIC (751) name a case outline, not a number of leads."""
    small = re.match(r"T?SOT|TO|SC|SOD|DO|SM|D.?-?PAK", family) is not None
    row = re.search(r"SO(IC|P)?(_[NW]|W)?$", family) is not None
    return int(count) <= (16 if small else 64 if row else 9999)


def _with_count(family: str, count: str) -> str:
    return family if family.endswith(f"-{count}") else f"{family}-{count}"


#: SOT names with a number of leads behind them. NXP writes the version of a drawing
#: there: SOT96-1 is an SO-8 and SOT313-2 an LQFP48.
_COUNTED_SOT = re.compile(r"T?SOT-?(2[35-8]|89|143|223|3[2-6]3|5[2-8]3)[A-Z]?")


def states_count(code: str, count: int) -> bool:
    """Whether ``count`` behind a package code such as SOT-23 or TO-252 is its number of
    leads."""
    if re.match(r"T?SOT", code) is None:
        return count > 1
    return count > 2 and _COUNTED_SOT.fullmatch(code) is not None


def family_classes(name: str | None) -> frozenset[str]:
    """The kinds of package ``name`` (``"VQFN-16"``, ``"SO-8"``) can mean; empty
    when it is not a name this module knows."""
    text = one_spelling(name)
    m = _NAME_RE.match(text, 3 if text.startswith("PG-") else 0)
    if m is None:
        return frozenset()
    base = m.group(1)
    if base == "TSOP" and (n := re.match(r"-?(\d)(?!\d)", text[m.end():])):
        base = f"TSOP-{n.group(1)}"
    for pattern, classes in _CLASSES:
        if re.fullmatch(pattern, base):
            return frozenset(classes.split())
    # TO-220, SOD-123, SOT-143 ...: the number names the package
    return frozenset({_dashed(re.sub(r"(?<=\d)[A-Z]+$", "", base)).lower()})


def same_family(a: str | None, b: str | None, pins: int | None = None) -> bool | None:
    """Whether two names mean the same kind of package; None when unknown.

    Small no-lead parts are called QFN by one vendor and DFN by the next, so up
    to 14 pins those two agree."""
    ca, cb = family_classes(a), family_classes(b)
    if not ca or not cb:
        return None
    if ca & cb:
        return True
    return (ca | cb) == {"qfn", "dfn"} and pins is not None and pins <= 14


def _count(text: str, start: int, end: int, family: str) -> tuple[int | None, str]:
    """Pins and drawing code for the name at ``text[start:end]``."""
    before, after = text[:start], text[end:]
    code = _CODE_BEFORE.search(before)
    if code and (n := _PINS_IN.match(after)):
        return int(n.group(1)), code.group(1)
    for pattern in _AFTER:
        m = pattern.match(after)
        if m and m.group(1) not in _NOT_CODES and int(m.group(2)) > 1:
            return int(m.group(2)), m.group(1)
    if m := _COUNT_BEFORE.search(before):
        return int(m.group(1)), ""
    # "8-Lead Mini Small Outline Package [MSOP]": the nearest lead count
    leads = [(min(abs(m.start() - start), abs(m.start() - end)), int(m.group(1) or m.group(2)))
             for m in _LEADS.finditer(text)]
    if leads:
        return min(leads)[1], ""
    return _FIXED_PINS.get(_dashed(family)), ""


def find_packages(line: str) -> list[PackageName]:
    """Every package phrase in one line of datasheet text, left to right."""
    raw = line.replace("|", " ")
    text = plain(raw)
    out = []
    for m in _NAME_RE.finditer(text):
        family = m.group(1)
        if family == "SO" and not raw[m.start():m.end()].isupper():
            continue        # the English word "so"
        pins, code = _count(text, m.start(), m.end(), family)
        if family == "DSO":
            family = "PG-DSO"   # alone it is an oscilloscope
        out.append(PackageName(_dashed(family), pins, code))
    return out


__all__ = ["PackageName", "family_classes", "find_packages", "one_spelling", "plain",
           "same_family", "states_count"]
