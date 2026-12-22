"""Column geometry of a datasheet's thermal table (#585).

TI prints one value column per package::

    THERMAL METRIC(1)                       D (SOIC)   DRB (VSON)   UNIT
                                             8 PINS      8 PINS
    RθJA       Junction-to-ambient ...       124.0       46.7       °C/W
    RθJC(bot)  Junction-to-case (bottom) ...  N/A        10.3       °C/W

``pdftotext -layout`` keeps the character positions, so a value belongs to the
package printed above it. This module finds a row's value cells ("N/A" and
dashes included: they hold a column's place but give no number) and says which
package each one is under. It reads no numbers out of prose, footnotes or
package names; :mod:`~silkroute.parts.datasheets.thermal_table` decides what a
row means.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

UNIT = r"(?:°?\s*C\s*/\s*W|K\s*/\s*W|°C/W)"
_NUMBER = r"\d{1,4}(?:\.\d{1,3})?"
#: A footnote marker, as ``(1)`` or ``(1)(2)``. Never part of a value.
_MARKER = r"(?:\s*\(\d{1,2}\))*"
_VALUE_CELL = re.compile(rf"({_NUMBER}){_MARKER}\s*(?:{UNIT})?{_MARKER}", re.IGNORECASE)
_NOT_GIVEN_CELL = re.compile(
    rf"(?:n\s*/\s*a|n\.\s*a\.?|na|tbd|not\s+applicable|-{{1,3}}){_MARKER}\s*(?:{UNIT})?",
    re.IGNORECASE)
_UNIT_CELL = re.compile(rf"\(?{UNIT}\)?", re.IGNORECASE)
#: "... thermal resistance 28.7" with the unit in the next cell.
_TRAILING_NUMBER = re.compile(rf"^(.*[A-Za-z)])\s({_NUMBER})$")
_CELL = re.compile(r"\S+(?: \S+)*")

#: A line that is a footnote, not a row: "(1) For more ...", "1. Guaranteed",
#: "Note 2:", "* Measured on".
FOOTNOTE_LINE = re.compile(r"\s*(?:\(\d{1,2}\)\s|\d{1,2}[.)]\s|notes?\b|[*†‡]\s?)",
                           re.IGNORECASE)
_SECTION_HEADING = re.compile(r"\s*\d{1,2}(?:\.\d{1,2})+\s+[A-Z]")
_TI_HEADER = re.compile(r"thermal\s+metric", re.IGNORECASE)
_OTHER_HEADER = re.compile(
    r"(?=.*\bunits?\b)(?=.*\b(?:parameter|symbol|min|typ|max|value)\b)", re.IGNORECASE)

# NFKC folds U+00B5 MICRO SIGN to U+03BC GREEK SMALL MU, but either can survive
# a bad extraction. A mu prefix is common (uDFN, uMAX, uSOIC) and it defeats a
# plain \b, because Python treats a Greek letter as a word character — so
# "6 uDFN" would match only the bare "DFN" and let a *distant* package name win
# the nearest-wins tiebreak. Match the prefix explicitly instead.
PACKAGE_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    # uMAX / uSOIC only count as packages *with* the mu — bare "MAX" is the
    # vendor's part-number prefix, not a package.
    r"([μµ](?:MAX|SOIC)\d{0,3}"
    r"|[μµ]?(?:"
    r"[VWU]?[QD]FN(?:-?[A-Z]{1,3})?(?:-?\d{1,3})?"
    r"|LQFP\d{0,3}|TQFP\d{0,3}|UFQFPN\d{0,3}|UFBGA\d{0,3}|[TVW]?SSOP\d{0,3}"
    r"|SOIC\d{0,3}|WLCSP\d{0,3}|WLP|BGA\d{0,3}|TO-?\d{2,3}|SOT-?\d{2,3}"
    r"|DSBGA|[SD]?PAK"
    r"))(?![A-Za-z0-9])", re.IGNORECASE)
_CODE_AND_FAMILY = re.compile(r"\b([A-Z][A-Z0-9-]{0,7})\s*\(([A-Z][A-Z0-9 -]{0,11})\)")
_PINS = re.compile(r"\b(\d{1,4})[\s-]*(?:PINS?|LEADS?|BALLS?|BUMPS?)\b", re.IGNORECASE)
_PART_NUMBER = re.compile(r"[A-Z]{2,5}\d{3,}[A-Z0-9-]*")
_STATISTICS = ("MAX", "TYP", "NOM", "MIN")
_NOT_A_CODE = {*_STATISTICS, "VALUE", "UNIT", "UNITS", "SYMBOL", "PIN", "PINS", "PACKAGE",
               "JEDEC", "JESD", "PCB", "EVM", "BOARD", "TEST"}


@dataclass
class Cell:
    """One run of text in a line, with where it is printed."""
    text: str
    start: int
    end: int

    @property
    def mid(self) -> float:
        return (self.start + self.end) / 2

    @property
    def is_value(self) -> bool:
        return _VALUE_CELL.fullmatch(self.text) is not None

    @property
    def is_not_given(self) -> bool:
        return _NOT_GIVEN_CELL.fullmatch(self.text) is not None

    @property
    def value(self) -> float | None:
        """The number, or None for "N/A" and dashes."""
        m = _VALUE_CELL.fullmatch(self.text)
        return float(m.group(1)) if m else None


@dataclass
class Column:
    """One value column and the package its header names."""
    start: int
    end: int
    #: Centre of the values. ``start`` / ``end`` grow to cover the header text.
    mid: float
    texts: list[str] = field(default_factory=list)
    package: str | None = None        # "SOIC", or the code when no family is printed
    package_code: str | None = None   # "D"
    pins: int | None = None
    device: str | None = None

    @property
    def label(self) -> str:
        return " ".join(self.texts)

    @property
    def is_evaluation_board(self) -> bool:
        """TI adds a column measured on its own evaluation board. That is a
        board, not a package."""
        return re.search(r"\bEVM\b|EVM\d|evaluation", self.label, re.IGNORECASE) is not None

    @property
    def mentions_package(self) -> bool:
        """The heading prints a package name, whether or not it could be told
        to be this column's."""
        return bool(PACKAGE_RE.search(self.label) or _CODE_AND_FAMILY.search(self.label))

    @property
    def statistic(self) -> str | None:
        words = self.label.upper().split()
        return next((s for s in _STATISTICS if s in words), None)


def cells(line: str) -> list[Cell]:
    """``line`` split where two or more spaces separate the text.

    ``@TH@`` / ``@PSI@`` stand for one printed character each, so they are
    folded back to one: positions must match the header line's."""
    line = line.replace("@TH@", "T").replace("@PSI@", "P")
    out = [Cell(m.group(), m.start(), m.end()) for m in _CELL.finditer(line)]
    for i in range(len(out) - 1, 0, -1):
        if _UNIT_CELL.fullmatch(out[i].text) is None:
            continue
        m = _TRAILING_NUMBER.match(out[i - 1].text)
        if m:
            c = out[i - 1]
            cut = c.start + m.start(2)
            out[i - 1:i] = [Cell(m.group(1), c.start, c.start + m.end(1)),
                            Cell(m.group(2), cut, c.end)]
    return out


def value_cells(line: str) -> list[Cell]:
    """The row's value cells, left to right, "N/A" and dashes included."""
    return [c for c in cells(line) if c.is_value or c.is_not_given]


def is_values_only(line: str) -> bool:
    """A value printed on a line of its own, with at most its unit."""
    found = cells(line)
    return bool(value_cells(line)) and all(
        c.is_value or c.is_not_given or _UNIT_CELL.fullmatch(c.text) for c in found)


def columns_for(lines: list[str], i: int, is_row: Callable[[str], bool]) -> list[Column] | None:
    """The columns of the table that line ``i`` belongs to, or None when no
    column header stands above it. ``is_row`` says whether a line names a
    thermal metric."""
    anchor = _header_line(lines, i)
    if anchor is None:
        return None
    is_ti = _TI_HEADER.search(lines[anchor]) is not None
    first_row = next((k for k in range(anchor + 1, i + 1) if is_row(lines[k])), i)
    rows = []
    for k in range(first_row, len(lines)):
        if k > i and (_ends_table(lines[k])
                      or not "".join(lines[k:k + 2]).strip()):
            break
        # Only this table's rows shape its columns: metric rows, and values
        # wrapped onto a line of their own.
        if is_row(lines[k]) or is_values_only(lines[k]):
            rows.append(value_cells(lines[k]))
    n = max((len(r) for r in rows), default=0)
    if n == 0:
        return None
    full = [r for r in rows if len(r) == n]
    spans = [(min(r[k].start for r in full), max(r[k].end for r in full)) for k in range(n)]
    columns = [Column(a, b, (a + b) / 2) for a, b in spans]
    _read_header(lines[_header_top(lines, anchor):first_row], columns)
    title = _title_device(lines, anchor)
    for c in columns:
        c.device = title or c.device
        _name_package(c, is_ti)
    names = [(c.device, c.package_code, c.package) for c in columns]
    for c, name in zip(columns, names, strict=True):
        if names.count(name) > 1:
            # One heading over two value columns: it does not say which is
            # which, so neither value may be given as that package's.
            c.package = c.package_code = None
    return columns


def place(row: list[Cell], columns: list[Column]) -> list[tuple[Cell, Column]]:
    """Each value cell with its column: in order when the row fills every
    column, else the nearest one."""
    if len(row) == len(columns):
        return list(zip(row, columns, strict=True))
    return [(c, _nearest(c, columns)) for c in row]


def _nearest(cell: Cell, columns: list[Column]) -> Column:
    return min(columns, key=lambda c: abs(c.mid - cell.mid))


def _ends_table(line: str) -> bool:
    return bool("\f" in line or FOOTNOTE_LINE.match(line) or _SECTION_HEADING.match(line)
                or _TI_HEADER.search(line))


def _header_line(lines: list[str], i: int) -> int | None:
    blanks = 0
    for k in range(i - 1, max(-1, i - 45), -1):
        line = lines[k]
        if _TI_HEADER.search(line):
            return k
        if blanks == 0 and _OTHER_HEADER.search(line):
            return k
        if not line.strip():
            blanks += 1
            if blanks > 2:
                return None
        # A footnote marker can be the only thing on a header line.
        elif _ends_table(line) and not re.fullmatch(r"\s*\(\d{1,2}\)\s*", line):
            return None
    return None


def _header_top(lines: list[str], anchor: int) -> int:
    top = anchor
    while top > max(0, anchor - 5):
        above = lines[top - 1]
        if not above.strip() or _ends_table(above) or "thermal information" in above.lower():
            break
        top -= 1
    return top


def _title_device(lines: list[str], anchor: int) -> str | None:
    """"6.6 Thermal Information: TLV9062" says which part the table is for."""
    for k in range(anchor - 1, max(-1, anchor - 8), -1):
        m = re.search(r"thermal information\s*:\s*(\S+)", lines[k], re.IGNORECASE)
        if m:
            return m.group(1).strip(",;.").upper()
    return None


def _header_cells(line: str, left: float) -> list[Cell]:
    out = []
    found = cells(line)
    # On the "THERMAL METRIC" line everything to its right is a column.
    left = next((c.end for c in found if _TI_HEADER.search(c.text)), left)
    for c in found:
        if (c.end <= left or _TI_HEADER.search(c.text)
                or re.fullmatch(r"units?|\(\d{1,2}\)", c.text, re.IGNORECASE)):
            continue
        # A tight table prints "D (SOIC) DGK (VSSOP)" with one space between.
        named = list(_CODE_AND_FAMILY.finditer(c.text))
        if len(named) > 1:
            out += [Cell(m.group(), c.start + m.start(), c.start + m.end()) for m in named]
        else:
            out.append(c)
    return out


def _read_header(header: list[str], columns: list[Column]) -> None:
    """Hand each header text to the column(s) it is printed over."""
    gap = columns[1].start - columns[0].end if len(columns) > 1 else 20
    left = columns[0].start - gap / 2
    for line in header:
        found = _header_cells(line, left)
        parts = [c.text for c in found if _PART_NUMBER.fullmatch(c.text)]
        if parts and len(parts) == len(found):
            # Part numbers centred over several package columns. With more than
            # one, where each group ends cannot be told, so name them all.
            for k, col in enumerate(columns):
                col.device = parts[k] if len(parts) == len(columns) else "/".join(parts)
            continue
        for k, c in enumerate(found):
            if len(found) == len(columns):
                over = [columns[k]]
            else:
                over = ([col for col in columns if c.start < col.end and col.start < c.end]
                        or [_nearest(c, columns)])
            for col in over:
                col.texts.append(c.text)
            if len(over) == 1:
                over[0].start = min(over[0].start, c.start)
                over[0].end = max(over[0].end, c.end)


def _name_package(col: Column, is_ti: bool) -> None:
    """Read package family, vendor code and pin count out of a header.

    Only TI's own header may name a package by a bare code ("YFP"); under any
    other header a short word is as likely to be something else. Two names
    over one column of values leave it unnamed: either could be the one."""
    text = col.label.upper()
    pins = {int(n) for n in _PINS.findall(text)}
    col.pins = pins.pop() if len(pins) == 1 else None
    both = {m.groups() for m in _CODE_AND_FAMILY.finditer(text)}
    if both:
        if len(both) == 1:
            first, second = (w.strip() for w in both.pop())
            if PACKAGE_RE.fullmatch(first) and not PACKAGE_RE.fullmatch(second):
                first, second = second, first
            col.package_code, col.package = first, second
        return
    families = set(PACKAGE_RE.findall(text))
    rest = PACKAGE_RE.sub(" ", _PINS.sub(" ", text))
    codes = {w for w in rest.split() if re.fullmatch(r"[A-Z][A-Z0-9]{0,3}", w)
             and w not in _NOT_A_CODE} if is_ti else set()
    if len(families) > 1 or len(codes) > 1:
        return
    col.package_code = codes.pop() if codes else None
    col.package = families.pop() if families else col.package_code
    if col.is_evaluation_board:
        col.package = f"{col.package or 'vendor'} evaluation board"
