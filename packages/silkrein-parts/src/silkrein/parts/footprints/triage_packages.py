"""1b. Package normalization and size ordering: aliases, families, board area, ``package_fits``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Optional

# =============================================================================
# 1b. Package normalization + size ordering — pure functions
# =============================================================================

# Every size here is ONE thing: the nominal outline seen from above, body length
# by lead tip to lead tip, in mm (#583). For a chip or a leadless package that is
# the body itself, which is also what a distributor's "(3x2)" gives, so a parsed
# size and a table size compare. It is not the land pattern or the courtyard,
# which are larger for every package.
_PACKAGE_OUTLINE: dict[str, tuple[float, float]] = {
    # chips: the metric size code (0603 = 1608M = 1.6 x 0.8)
    "01005": (0.4, 0.2),
    "0201": (0.6, 0.3),
    "0402": (1.0, 0.5),
    "0603": (1.6, 0.8),
    "0805": (2.0, 1.25),
    "1206": (3.2, 1.6),
    "1210": (3.2, 2.5),
    "1806": (4.5, 1.6),
    "1812": (4.5, 3.2),
    "2010": (5.0, 2.5),
    "2220": (5.7, 5.0),
    "2512": (6.3, 3.2),
    # leaded: body length x overall width across the leads
    "SOT-883": (1.0, 0.6),       # leadless, SOT-named
    "SOT-723": (1.2, 1.2),
    "SOT-553": (1.6, 1.6),
    "SOT-563": (1.6, 1.6),
    "SOT-583": (2.1, 1.6),
    "SOT-323": (2.0, 2.1),       # SC-70-3
    "SOT-353": (2.0, 2.1),       # SC-70-5
    "SOT-363": (2.0, 2.1),       # SC-70-6
    "SOT-23": (2.9, 2.4),        # 3-lead, TO-236
    "SOT-23-3": (2.9, 2.4),
    "SOT-23-5": (2.9, 2.8),      # MO-178, same outline for 5, 6 and 8 leads
    "SOT-23-6": (2.9, 2.8),
    "SOT-23-8": (2.9, 2.8),
    "SOT-89": (4.5, 4.1),
    "SOT-223": (6.5, 7.0),
    "MSOP-8": (3.0, 4.9),        # MO-187
    "MSOP-10": (3.0, 4.9),
    "TSSOP-8": (3.0, 6.4),       # MO-153, 4.4 mm body
    "TSSOP-14": (5.0, 6.4),
    "TSSOP-16": (5.0, 6.4),
    "TSSOP-20": (6.5, 6.4),
    "SOIC-8": (4.9, 6.0),        # MS-012, 3.9 mm body
    "SOIC-14": (8.65, 6.0),
    "SOIC-16": (9.9, 6.0),
    "TO-252": (6.6, 10.0),       # DPAK, tab and leads included
    "TO-263": (10.2, 15.2),      # D2PAK, tab and leads included
    "POWERPAK SO-8": (6.15, 5.15),      # power MOSFETs, in an SOIC-8's footprint
    "POWERPAK 1212-8": (3.3, 3.3),
    # through-hole, standing upright: the body
    "TO-92": (4.8, 3.7),
    "TO-220": (10.2, 4.5),
}

# A DFN or QFN name gives a lead count, not a size. Without a size in the string
# the usual body for that count is assumed, and the source says ``typical``.
_TYPICAL_BODY: dict[str, tuple[float, float]] = {
    "DFN-6": (2.0, 2.0),
    "DFN-8": (3.0, 3.0),
    "DFN-10": (3.0, 3.0),
    "QFN-16": (3.0, 3.0),
    "QFN-20": (4.0, 4.0),
    "QFN-24": (4.0, 4.0),
    "QFN-32": (5.0, 5.0),
}

_PACKAGE_AREA: dict[str, float] = {
    name: round(a * b, 3)
    for name, (a, b) in {**_PACKAGE_OUTLINE, **_TYPICAL_BODY}.items()}

# name → canonical name (applied after cleanup)
_PACKAGE_ALIASES: dict[str, str] = {
    "SOT-25": "SOT-23-5",
    "SOT-26": "SOT-23-6",
    "SOT-753": "SOT-23-5",
    "SOT-457": "SOT-23-6",
    "SC-70": "SOT-323",
    "SC-70-3": "SOT-323",
    "SC-70-5": "SOT-353",
    "SC-70-6": "SOT-363",
    "SC-74A": "SOT-23-5",
    "SC-59": "SOT-23",
    "TO-236AB": "SOT-23",
    "TO-252AA": "TO-252",
    "DPAK": "TO-252",
    "D2PAK": "TO-263",
}

# DigiKey pin-count-prefix families ("8-SOIC", "12-WQFN") → canonical family.
_PACKAGE_FAMILIES: dict[str, str] = {
    "SOIC": "SOIC", "SO": "SOIC", "SOICN": "SOIC",
    "MSOP": "MSOP", "VSSOP": "MSOP", "UMAX": "MSOP",
    "TSSOP": "TSSOP", "HTSSOP": "TSSOP",
    "SSOP": "TSSOP",
    "QFN": "QFN", "WQFN": "QFN", "VQFN": "QFN", "UQFN": "QFN",
    "FQFN": "QFN", "WFQFN": "QFN", "VFQFN": "QFN", "TQFN": "QFN",
    "DFN": "DFN", "WDFN": "DFN", "VDFN": "DFN", "WFDFN": "DFN",
    "SON": "DFN", "WSON": "DFN", "USON": "DFN", "VSON": "DFN",
    "SOT": "SOT-23",  # "5-SOT" style → SOT-23-<n>
    "TSOT": "SOT-23",
    "DIP": "DIP", "PDIP": "DIP",
}

# "(3x2)", "(2.00mm x 2.00mm)", "(3x3x0.9)", "DFN-8 2x2mm", "WSON-6-1EP_2x2mm".
# Not "SOT-23-5 x 2": a number that ends a name or a longer number is no size.
# "4.00mm L x 4.00mm W", an inductor's, is one too.
_DIMS_RE = re.compile(r"(?<![A-Za-z\d.\-])(\d+(?:\.\d+)?)\s*(?:mm)?\s*L?\s*[xX×]\s*"
                      r"(\d+(?:\.\d+)?)(?![\d.])")
# "1008 (2520 Metric)", "U-DFN2020-6": tenths of a millimetre, for a name with no row.
_CODED_DIMS_RE = re.compile(r"\((\d\d)(\d\d) Metric\)|DFN(\d\d)(\d\d)(?!\d)", re.IGNORECASE)
# "4040 (1010 Metric)" is 10 x 10 mm: the inch code before it, in hundredths, tells.
_INCH_CODE_RE = re.compile(r"\b(\d\d)(\d\d) ?\(")
_PIN_PREFIX_RE = re.compile(r"^(\d+)-(X\d(?=[A-Z])[A-Z]+|[A-Z]+)")
_PIN_SUFFIX_RE = re.compile(r"^(?!T?SOT-)([A-Z]+)-(\d+)-?$")
_PIN_SOT_RE = re.compile(r"^\d+-T?SOT-?(?!23\b)(\d{2,4})\b")
_CHIP_RE = re.compile(r"^(01005|0201|0402|0603|0805|1206|1210|1806|1812|2010|2220|2512)\b")
# "(0.295", 7.50mm Width)": the body width.
_WIDTH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*mm\s+Width", re.IGNORECASE)
# These names are used for more than one body, so a body size beside the name
# decides, not the name. First the body width the table's rows are for, then what
# each body width measures across the leads (JEDEC MO-178, MO-187, MS-012, MS-013,
# MO-150, MO-153; the 4.4 and 5.3 mm SOIC are EIAJ's), the likelier width first.
_TABLE_BODY_WIDTH = {"SOT-23": 1.3, "SOT-23-3": 1.3, "SOT-23-5": 1.6, "SOT-23-6": 1.6,
                     "SOT-23-8": 1.6, "SOIC": 3.9, "TSSOP": 4.4, "MSOP": 3.0}
_LEAD_SPAN: dict[str, dict[float, float]] = {
    "SOT-23": {1.3: 2.4, 1.6: 2.8},
    "SOIC": {3.9: 6.0, 4.4: 6.2, 5.3: 7.9, 7.5: 10.3},
    "MSOP": {3.0: 4.9, 2.3: 3.1},
    "TSSOP": {4.4: 6.4, 3.0: 4.9, 3.9: 6.0, 5.3: 7.8, 6.1: 8.1, 7.5: 10.3},  # and SSOP
}
# Body length at a width other than the table row's, for a string that gives only
# the width, as DigiKey does ('16-SOIC (0.295", 7.50mm Width)').
_BODY_LENGTH: dict[str, dict[float, float]] = {
    "SOIC-8": {4.4: 5.0, 5.3: 5.2, 7.5: 5.85},
    "SOIC-14": {4.4: 8.7, 5.3: 10.2, 7.5: 9.0},
    "SOIC-16": {4.4: 10.0, 5.3: 10.2, 7.5: 10.3},
    "MSOP-8": {2.3: 2.0},
    "TSSOP-14": {5.3: 6.2},
    "TSSOP-16": {3.9: 4.9, 5.3: 6.2},
    "TSSOP-20": {3.9: 8.65, 5.3: 7.2},
}
_DROP_WORDS = ("THIN", "WIDE", "EXPOSED PAD", "POWERPAD", "EP")


def _clean_package_token(token: str) -> str:
    """Normalize one comma-part of a package string to a canonical name."""
    t = token.strip().upper().replace("–", "-").replace("®", "")
    t = re.sub(r"\([^)]*\)", " ", t)  # strip parentheticals ("(1608 Metric)", "(DBV)")
    for w in _DROP_WORDS:
        t = re.sub(rf"\b{re.escape(w)}\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip().strip(",").strip()
    m = _CHIP_RE.match(t)
    if m:
        return m.group(1)
    t = re.sub(r"^TSOT-", "SOT-", t)          # TSOT-23-5 → SOT-23-5 (same area class)
    t = re.sub(r"^SOT(\d)", r"SOT-\1", t)     # SOT23-5 → SOT-23-5
    m = _PIN_SOT_RE.match(t)
    if m:                                     # 6-SOT-563 is an SOT-563, not a 6-lead SOT-23
        return f"SOT-{m.group(1)}"
    m = _PIN_PREFIX_RE.match(t)
    if m:  # "8-SOIC" / "12-WQFN" → SOIC-8 / QFN-12
        pins, fam = m.group(1), m.group(2)
        fam = _PACKAGE_FAMILIES.get(fam, fam)
        t = f"{fam}-{pins}"
    m = _PIN_SUFFIX_RE.match(t)
    if m:  # "WQFN-12-EP" → QFN-12, as the prefix spelling gives
        t = f"{_PACKAGE_FAMILIES.get(m.group(1), m.group(1))}-{m.group(2)}"
    return _PACKAGE_ALIASES.get(t, t)


def _usual_width(name: str) -> float | None:
    """The body width ``name``'s table row is for, where the name has several."""
    return _TABLE_BODY_WIDTH.get(name, _TABLE_BODY_WIDTH.get(name.partition("-")[0]))


def _is_usual_width(name: str, text: str) -> bool:
    """Does the body width written in ``text``, if any, fit ``name``'s table row?"""
    width = _WIDTH_RE.search(text)
    usual = _usual_width(name)
    return (width is None or usual is None
            or abs(float(width.group(1)) - usual) <= 0.2)


def normalize_package(text: Any) -> Optional[str]:
    """Normalize a distributor package string to a canonical name.

    Handles DigiKey's composite forms: ``"SOT-23-5 Thin, TSOT-23-5"`` →
    ``SOT-23-5``; ``"0603 (1608 Metric)"`` → ``0603``; ``"8-SOIC (0.154",
    3.90mm Width)"`` → ``SOIC-8``; ``"12-WQFN (3x2)"`` → ``QFN-12``.
    Prefers the first comma-part whose size is known; falls back to the first
    cleaned token. Returns ``None`` for empty input.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    body = re.sub(r"\([^)]*\)", lambda m: m.group(0).replace(",", ";"), text)
    tokens = [p for p in (t.strip() for t in body.split(",")) if p]
    cleaned = [_clean_package_token(t) for t in tokens]
    cleaned = [c for c in cleaned if c]
    if not cleaned:
        return None
    for c in cleaned:
        if c in _PACKAGE_AREA and _is_usual_width(c, text):
            return c
    return cleaned[0]


# Leads beyond a quad flat pack's body, both sides together: MS-026 for the thin
# ones, MS-022 for the thick MQFP and PQFP.
_QFP_LEADS_MM, _THICK_QFP_LEADS_MM = 2.0, 3.2
# Gull-wing families whose bracketed size, if any, is the body without the leads.
_GULL_WING_RE = re.compile(r"^(SOT|SOIC|SOP|SO|TSSOP|SSOP|QSOP|MSOP|TSOP|VFSOP|HSOP|TO)\b")
# Names folded into a family above for matching, but not of its size: an SSOP is
# wider than a TSSOP, a wide SOIC is not the 3.9 mm one, and an ultra-thin or
# HotRod part is smaller than the usual body.
_OTHER_SIZE_RE = re.compile(r"\b(SSOP|WIDE|UQFN|USON|HR|HOTROD)\b", re.IGNORECASE)


@dataclass(frozen=True)
class PackageSize:
    """A package's outline area and where it came from.

    ``source``: ``string`` (the text gives the size), ``table`` (the name fixes
    it), ``typical`` (the name gives only a lead count: the usual body for it is
    assumed) or ``unknown`` (``area`` is ``None``)."""

    area: float | None
    source: str

    def display(self) -> str:
        if self.area is None:
            return "size unknown"
        return f"{self.area:.3g} mm²" + (
            ", usual body assumed" if self.source == "typical" else "")


_UNKNOWN_SIZE = PackageSize(None, "unknown")


def _dims_in(text: str) -> tuple[float, float] | None:
    """The size written in ``text``, in mm, in the order it is written."""
    if m := _DIMS_RE.search(text):
        a, b = float(m.group(1)), float(m.group(2))
    elif m := _CODED_DIMS_RE.search(text):
        a, b = (int(d) / 10 for d in m.groups() if d)
        inch = _INCH_CODE_RE.match(text) if m[1] else None
        if inch and not 0.6 < a / (int(inch[1]) * 0.254) < 1.6:
            return None
    else:
        return None
    return (a, b) if 0.2 <= a <= 60 and 0.2 <= b <= 60 else None


def _near(dims: tuple[float, float], other: tuple[float, float]) -> bool:
    return any(abs(a - other[0]) < 0.201 and abs(b - other[1]) < 0.201
               for a, b in (dims, dims[::-1]))


def _lead_spans(name: str) -> dict[float, float] | None:
    """Overall width by body width for a name that stands for several bodies."""
    if name.startswith("SOT-"):
        return _LEAD_SPAN["SOT-23"] if re.match(r"SOT-23\b", name) else None
    family = name.partition("-")[0]
    return _LEAD_SPAN.get(_PACKAGE_FAMILIES.get(family, family))


def _leaded_size(name: str, text: str, spans: dict[float, float]) -> PackageSize:
    """The outline of a leaded package whose name stands for several bodies.

    A size in the text that is the table row's, as a body or with the leads, is
    that row. Otherwise the body width it gives, alone or in a size, says how far
    the leads go. With neither, the name means the usual body, unless it is one of
    those that do not (``SSOP``)."""
    row, dims, width = _PACKAGE_OUTLINE.get(name), _dims_in(text), _WIDTH_RE.search(text)
    if dims:
        if row and (_near(dims, row) or _near(dims, (row[0], _usual_width(name) or 0.0))):
            return PackageSize(_PACKAGE_AREA[name], "table")
        sides = [(across, length) for body, across in spans.items()
                 for w, length in (dims, dims[::-1]) if abs(w - body) <= 0.05]
        return (PackageSize(round(math.prod(sides[0]), 3), "string") if sides
                else _UNKNOWN_SIZE)
    if row and (_is_usual_width(name, text) if width else not _OTHER_SIZE_RE.search(text)):
        return PackageSize(_PACKAGE_AREA[name], "table")
    length = _BODY_LENGTH.get(name, {}).get(float(width.group(1))) if width else None
    return (_UNKNOWN_SIZE if length is None else
            PackageSize(round(length * spans[float(width.group(1))], 3), "table"))


def _area_from_string(text: str, name: str) -> float | None:
    """The outline area from a size written in ``text``."""
    dims = _dims_in(text)
    if dims is None:
        return None
    a, b = dims
    if "QFP" in name:
        leads = _THICK_QFP_LEADS_MM if re.search("[MP]QFP", name) else _QFP_LEADS_MM
        return (a + leads) * (b + leads)
    if _GULL_WING_RE.match(name):
        return None                 # the body, and how far the leads go is not said
    return a * b


# An outline with a tab, named with a count of leads: DigiKey's SOT-223-4 and its
# TO-261-4, TO-261AA are SOT-223, a TO-252-3 or -5 is a DPAK (#819). SOT-89-5 is larger.
_COUNTED = ((re.compile(r"(?:SOT-223|TO-261)(?:-[3-6]|AA)?"), "SOT-223"),
            (re.compile(r"SOT-89-3|TO-243(?:-3|AA)?"), "SOT-89"),
            (re.compile(r"TO-252(?:-[2-5]|A[A-D])"), "TO-252"),
            (re.compile(r"TO-263(?:-[2-9]|[A-C][A-B])"), "TO-263"))


def _outline_name(name: str) -> str:
    """The row of the table that ``name`` is, if it is one with its leads counted. The name
    itself stays: a part with five leads fits no land for three."""
    return next((row for rx, row in _COUNTED if rx.fullmatch(name)), name)


def package_size(text: Any) -> PackageSize:
    """The nominal outline area (mm², leads included) of a package string.

    For a chip, and a leaded name that stands for one body (``SOT-223``), the table
    wins over a size in the string, which for such a part leaves out the leads.
    An SOIC, MSOP, TSSOP or SOT-23 comes in several bodies: a size or a width in
    the string decides (:func:`_leaded_size`). For every other package the string
    wins. Nothing is guessed: a name that fixes no size (``DSBGA-6``, ``Module``), or
    that the text contradicts, is ``unknown``."""
    name = normalize_package(text)
    if name is None:
        return _UNKNOWN_SIZE
    spans, other = _lead_spans(name), _OTHER_SIZE_RE.search(text)
    if spans:
        return _leaded_size(name, text, spans)
    if (row := _outline_name(name)) in _PACKAGE_OUTLINE and not other:
        return PackageSize(_PACKAGE_AREA[row], "table")
    area = _area_from_string(text, name)
    if area is not None:
        return PackageSize(round(area, 3), "string")
    if name in _TYPICAL_BODY and not other:
        return PackageSize(_PACKAGE_AREA[name], "typical")
    return _UNKNOWN_SIZE


# DDPAK is left out: some makers call a package of another size so.
_TAB_PACKAGES = ((re.compile(r"\bTO-?263(?!\d)|\bD[2²]-?PAK\b", re.IGNORECASE), "TO-263"),
                 (re.compile(r"\bTO-?252(?!\d)|\bD-?PAK\b", re.IGNORECASE), "TO-252"))


def tab_package_area(text: Any) -> float | None:
    """The outline area (mm²) of a TO-252 or TO-263 with any number of leads, of which
    :func:`package_size` knows the plain names. For the least a part can heat up
    (#725), where the outline is an upper end of what is soldered down."""
    return next((_PACKAGE_AREA[name] for rx, name in _TAB_PACKAGES
                 if rx.search(str(text or ""))), None)


# Through-hole packages with a tab for a heat sink. A TO-92 has none, and IPAK is a TO-251.
_UPRIGHT = re.compile(r"\bTO-?(?:3P|126|202|218|220|247|251|262|264)(?!\d)|\bI2?-?PAK\b"
                      r"|\bPENTAWATT\b|\bMULTIWATT", re.IGNORECASE)


def stands_upright(text: Any) -> str | None:
    """The package's name if it stands on its leads with a tab for a heat sink, as a
    TO-220 with any number of leads does (#755)."""
    hit = _UPRIGHT.search(str(text or ""))
    return hit[0] if hit and tab_package_area(text) is None else None


def package_area(text: Any) -> Optional[float]:
    """Nominal outline area (mm²) for size ordering; ``None`` when unknown.

    :func:`package_size` also says where the figure came from."""
    return package_size(text).area


def contradicts_name(text: Any) -> bool:
    """Does the text say that the package is not the usual one its name stands for,
    without giving a size we know (``SOIC-16 Wide``)?"""
    return normalize_package(text) in _PACKAGE_OUTLINE and package_area(text) is None


def package_text(texts: list[str]) -> str:
    """One text from what a vendor's package parameters say, the preferred first.

    That is the first one, joined with a later one that changes its size: DigiKey
    gives a wide SOIC as ``16-SOIC`` and its body width only in the other. One of
    unknown size keeps its name: a later ``DPAK`` does not rename it."""
    first, name = package_size(texts[0]), normalize_package(texts[0])
    if first.source != "string":
        for more in texts[1:]:
            both = f"{texts[0]}, {more}"
            if package_size(both) != first and (
                    first.area is not None or normalize_package(both) == name):
                return both
    return texts[0]


def package_fits(candidate: Any, ceiling: Any) -> Optional[bool]:
    """Is ``candidate`` the ceiling package or smaller? ``None`` = unknown."""
    ca, xa = package_area(candidate), package_area(ceiling)
    if ca is None or xa is None:
        return None
    return ca <= xa * 1.001


def packages_agree(a: Any, b: Any) -> bool:
    """Can two vendors' package strings mean one package? The names must match
    once normalized, and so must the sizes when both strings fix one. A size that
    follows from the name alone does not agree with a text that contradicts it."""
    if normalize_package(a) != normalize_package(b):
        return False
    for one, two in ((a, b), (b, a)):
        if contradicts_name(one) and package_size(two).source == "table":
            return False
    sizes = [x for x in (package_size(a), package_size(b))
             if x.source in ("string", "table")]
    return len(sizes) < 2 or abs(sizes[0].area - sizes[1].area) <= 0.1 * sizes[0].area
