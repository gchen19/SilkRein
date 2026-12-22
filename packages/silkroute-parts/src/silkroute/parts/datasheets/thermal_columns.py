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
#: "MAX", "Max." and "MAXIMUM" head the same column. Worst case first.
_STATISTICS = {"MAX": r"max(?:imum)?", "TYP": r"typ(?:ical)?",
               "NOM": r"nom(?:inal)?", "MIN": r"min(?:imum)?"}
_ANY_STATISTIC = "|".join(_STATISTICS.values())
_OTHER_HEADER = re.compile(
    rf"(?=.*\bunits?\b)(?=.*\b(?:parameter|symbol|values?|{_ANY_STATISTIC})\b)", re.IGNORECASE)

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
_EVALUATION_BOARD = re.compile(r"EVM(?![A-Za-z])|evaluation", re.IGNORECASE)
#: "TPS62913", never "TPS62913EVM-077": that is a board.
_PART = r"(?![A-Z0-9-]*EVM)[A-Z]{2,5}\d{3,}[A-Z0-9-]*"
_PART_NUMBER = re.compile(_PART)
#: One heading for several parts: "TLV9102, TLV9102S(2)".
_PART_LIST = re.compile(
    rf"{_PART}{_MARKER}(?:(?:\s*[,/&]\s*|\s+and\s+|\s){_PART}{_MARKER})*,?")
#: Joins the names in ``Column.device`` when a table is for several parts.
DEVICE_SEPARATOR = "/"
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
    #: One part, or several joined by ``DEVICE_SEPARATOR``.
    device: str | None = None
    #: The heading does not single this column out (another one has the very
    #: same), so its value is not known to be this package's.
    ambiguous: bool = False

    @property
    def label(self) -> str:
        return " ".join(self.texts)

    @property
    def is_evaluation_board(self) -> bool:
        """TI adds a column measured on its own evaluation board. That is a
        board, not a package."""
        return _EVALUATION_BOARD.search(self.label) is not None

    @property
    def mentions_package(self) -> bool:
        """The heading prints a package name, whether or not it could be told
        to be this column's."""
        return bool(PACKAGE_RE.search(self.label) or _CODE_AND_FAMILY.search(self.label))

    @property
    def statistic(self) -> str | None:
        return _statistic(self.label)

    @property
    def is_for(self) -> tuple[str | None, str | None, str | None, int | None, bool]:
        return (self.device, self.package_code, self.package, self.pins,
                self.is_evaluation_board)


def _statistic(text: str) -> str | None:
    return next((s for s, spelling in _STATISTICS.items()
                 if re.search(rf"\b{spelling}\b", text, re.IGNORECASE)), None)


def worst_case(placed: list[tuple[Cell, Column]]) -> list[tuple[Cell, Column]]:
    """MIN / TYP / MAX columns of one package reduced to one: the maximum, or
    the next best the row gives. Other columns pass through."""
    out: dict[tuple, tuple[Cell, Column]] = {}
    rank = [*_STATISTICS]
    for n, (cell, col) in enumerate(placed):
        key = col.is_for if col.statistic else (n,)
        kept = out.get(key)
        if kept is None or (cell.value is not None and (
                kept[0].value is None
                or rank.index(col.statistic) < rank.index(kept[1].statistic))):
            out[key] = (cell, col)
    return list(out.values())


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
    """The row's value cells, left to right, "N/A" and dashes included. What
    stands right of the unit is a note, not a value."""
    found = cells(line)
    last_unit = max((k for k, c in enumerate(found) if _UNIT_CELL.fullmatch(c.text)), default=0)
    before = [c for c in found[:last_unit] if c.is_value or c.is_not_given]
    return before or [c for c in found if c.is_value or c.is_not_given]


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
        # A number after a blank line is a page number.
        if is_row(lines[k]) or (is_values_only(lines[k]) and lines[k - 1].strip()):
            rows.append(value_cells(lines[k]))
    n = max((len(r) for r in rows), default=0)
    if n == 0:
        return None
    full = [r for r in rows if len(r) == n]
    spans = [(min(r[k].start for r in full), max(r[k].end for r in full)) for k in range(n)]
    columns = [Column(a, b, (a + b) / 2) for a, b in spans]
    _read_header(lines[_header_top(lines, anchor):first_row], columns)
    title = _title_devices(lines, anchor)
    for c in columns:
        # A title that names several parts leaves the choice to the heading.
        if len(title) == 1 or not c.device:
            c.device = DEVICE_SEPARATOR.join(title) or c.device
        _name_package(c, is_ti)
    nameless = [c for c in columns if c.statistic and not c.package]
    named = [c for c in columns if c.package]
    if nameless and len(named) == 1:
        # One package printed over its own TYP and MAX columns.
        for c in nameless:
            c.package, c.package_code, c.pins = (
                named[0].package, named[0].package_code, named[0].pins)
        nameless = []
    names = [(*c.is_for, c.statistic) for c in columns]
    for c, name in zip(columns, names, strict=True):
        c.ambiguous = names.count(name) > 1 or bool(named and nameless)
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


def _title_devices(lines: list[str], anchor: int) -> list[str]:
    """"6.6 Thermal Information: TLV9062" says which part the table is for."""
    for k in range(anchor - 1, max(-1, anchor - 8), -1):
        m = re.search(r"thermal information\s*:\s*(\S.*)", lines[k], re.IGNORECASE)
        if m:
            title = m.group(1).upper()
            named = list(dict.fromkeys(_PART_NUMBER.findall(title)))
            return named or [title.split()[0].strip(",;.")]
    return []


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
    values = [(c.start, c.end) for c in columns]
    for line in header:
        found = _header_cells(line, left)
        parts = [_PART_NUMBER.findall(c.text) for c in found
                 if _PART_LIST.fullmatch(c.text) and not PACKAGE_RE.search(c.text)]
        if parts and len(parts) == len(found):
            _name_devices(columns, parts)
            continue
        for cell, over in _columns_under(found, columns, values):
            for k in over:
                columns[k].texts.append(cell.text)
            if len(over) == 1:
                col = columns[over[0]]
                col.start, col.end = min(col.start, cell.start), max(col.end, cell.end)


def _name_devices(columns: list[Column], parts: list[list[str]]) -> None:
    """Part numbers centred over several package columns. With more than one,
    where each group ends cannot be told, so every column names them all. A
    long list goes on over the next line."""
    every = [name for names in parts for name in names]
    for k, col in enumerate(columns):
        known = col.device.split(DEVICE_SEPARATOR) if col.device else []
        col.device = DEVICE_SEPARATOR.join(dict.fromkeys(
            known + (parts[k] if len(parts) == len(columns) else every)))


def _columns_under(found: list[Cell], columns: list[Column],
                   values: list[tuple[int, int]]) -> list[tuple[Cell, list[int]]]:
    """Each header text of one line with the columns it heads. ``values`` are
    the columns' extents before any header text widened them."""
    statistics = [c for c in found if _statistic(c.text)]
    for cells_ in (found, statistics):
        if len(cells_) == len(columns):
            return [(c, [k]) for k, c in enumerate(cells_)]
    out = [(c, [k for k, col in enumerate(columns) if c.start < col.end and col.start < c.end]
            or [columns.index(_nearest(c, columns))]) for c in found]
    headed = {k for _, over in out for k in over}
    for cell, over in out:
        # "DBV" printed between "5 PINS" and "6 PINS" is the name of both.
        for k in range(len(columns) - 1):
            pair = {k, k + 1}
            if (values[k][1] <= cell.start and cell.end <= values[k + 1][0]
                    and len(over) == 1 and over[0] in pair and not pair <= headed):
                over[:] = sorted(pair)
    return out


def _name_package(col: Column, is_ti: bool) -> None:
    """Read package family, vendor code and pin count out of a header.

    Only TI's own header may name a package by a bare code ("YFP"); under any
    other header a short word is as likely to be something else. Two names
    over one column of values leave it unnamed: either could be the one."""
    text = re.sub(r"\(\d{1,2}\)", " ", col.label.upper())      # "DRL(2) (SOT-553)"
    pins = {int(n) for n in _PINS.findall(text)}
    col.pins = pins.pop() if len(pins) == 1 else None
    both = {m.groups() for m in _CODE_AND_FAMILY.finditer(text)}
    if both:
        if len(both) == 1:
            first, second = (w.strip() for w in both.pop())
            if PACKAGE_RE.fullmatch(first) and not PACKAGE_RE.fullmatch(second):
                first, second = second, first
            col.package_code, col.package = first, second
        _mark_evaluation_board(col)
        return
    families = set(PACKAGE_RE.findall(text))
    rest = PACKAGE_RE.sub(" ", _PINS.sub(" ", text))
    codes = {w for w in rest.split() if re.fullmatch(r"[A-Z][A-Z0-9]{0,3}", w)
             and w not in _NOT_A_CODE} if is_ti else set()
    if len(families) > 1 or len(codes) > 1:
        return
    col.package_code = codes.pop() if codes else None
    col.package = families.pop() if families else col.package_code
    _mark_evaluation_board(col)


def _mark_evaluation_board(col: Column) -> None:
    if col.is_evaluation_board:
        named = [n for n in (col.package, col.package_code)
                 if n and not _EVALUATION_BOARD.search(n)]
        col.package = f"{named[0] if named else 'vendor'} evaluation board"
