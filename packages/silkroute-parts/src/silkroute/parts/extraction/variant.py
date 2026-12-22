"""Which package an order code names, read from the datasheet's own text (#576).

A datasheet covers one die in several packages. Its ordering table says which
one ``LM358DGKR`` is, so that is looked up here with text extraction, before any
model call: the page finder uses it to send the right drawing, and the
extraction is checked against it afterwards.

Table styles read: TI ("VSSOP DGK 8" and "VSSOP (DGK) | 8"), ST (order-code
tables and the STM32 ordering scheme), ADI / LTC ("8-Lead MSOP  RM-8"),
Microchip ("/SN" with its legend, and Atmel's "32A" legend), onsemi
("SOIC-8 (Pb-Free)"), Nexperia and Maxim. When the rows disagree, or none can be
read, the answer is None: a wrong package is worse than an unknown one.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from silkroute.parts.extraction.pdf_text import PdfText
from silkroute.parts.footprints.mpn_match import same_order_code, without_packing
from silkroute.parts.package_family import (
    PackageName,
    family_classes,
    find_packages,
    plain,
    same_family,
)

# ADI's package option column: RM-8, CP-16-22, RJ-5.
_ADI_CODE = re.compile(r"(?<![A-Z0-9-])([A-Z]{1,2}-\d{1,3}(?:-\d{1,3})?)(?![A-Z0-9-])")
_CASE = re.compile(r"\bCASE\s+(\d{2,4}[A-Z]{0,3}(?:-\d{2})?)")
_STM = re.compile(r"^STM\d{1,2}[A-Z]{1,3}[0-9A-Z]{2,3}([A-Z])[0-9A-Z]([A-Z])\d")
# TI's drawing code: D0008A, DGK0008A.
_DRAWING = re.compile(r"[A-Z]{1,4}\d{4}[A-Z]")
_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9./#+_-]{3,}")
# A package cell of TI's device tables: "DGK (VSSOP, 8)", in older sheets "VSSOP (8)".
_NAME = r"[A-Z][A-Z0-9-]{1,12}(?: [A-Z]{3,9})?"
_CELL = re.compile(rf"[A-Z]{{1,4}}\s*\(\s*({_NAME})\s*,\s*(\d{{1,4}})\s*\)"
                   rf"|({_NAME})\s*\((\d{{1,4}})\)")
_TI_CODE = re.compile(r"[A-Z]{1,4}")

#: Families whose tab is a lead to one vendor and not to the next, so the lead
#: count may differ by one.
_TAB_CLASSES = frozenset({"dpak", "d2pak", "d3pak", "sot223", "sot89"})


@dataclass(frozen=True)
class Variant:
    """The package one order code names.

    ``code`` is the vendor's package code when the row prints one (TI ``DGK``,
    ADI ``RM-8``), else ``""``. ``page`` is the 1-indexed page the row is on and
    ``row`` its text."""
    family: str
    code: str
    pins: int | None
    page: int
    row: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form."""
        return asdict(self)

    def label(self) -> str:
        """``"VSSOP-8 (DGK)"``."""
        said = self.pins is None or self.family == f"MICRO{self.pins}"
        name = self.family if said else f"{self.family}-{self.pins}"
        return f"{name} ({self.code})" if self.code else name


def _key(part_number: str) -> str:
    return re.sub(r"\s+", "", plain(part_number or ""))


def _exact(key: str) -> re.Pattern[str]:
    # "TPS5430" must not match inside "TPS54302" nor "LM358" inside "LM358-N"
    return re.compile(rf"(?<![A-Z0-9]){re.escape(key)}(?![A-Z0-9]|-[A-Z0-9])")


def _foreign(token: str, key: str) -> bool:
    """Another order code of the same series: the row lists several parts."""
    return token[:4] == key[:4] and not (token.startswith(key) or key.startswith(token))


def _code_in(row: str, package: PackageName) -> str:
    if package.code:
        return package.code
    if m := _CASE.search(row):
        return m.group(1)
    for m in _ADI_CODE.finditer(row):
        if not family_classes(m.group(1)):
            return m.group(1)
    return ""


def _package_after(text: str, key: str) -> PackageName | None:
    """The first package in ``text``, unless another order code comes before it."""
    found = find_packages(text)
    if not found:
        return None
    first = found[0]
    base = first.family.split("-")[0]
    tokens = _TOKEN.findall(plain(text).split(base)[0])
    if any("#" in t for t in tokens):
        # LTC's order codes all end in #PBF or #TRPBF; one without is the marking.
        tokens = [t for t in tokens if "#" in t]
    if any(_foreign(t, key) for t in tokens) or _lists_several(text, first, key):
        return None
    return first


def _lists_several(text: str, first: PackageName, key: str) -> bool:
    """``XY358  SOIC (8)  VSSOP (8)`` or ``XY358  D (SOIC, 8)  DGK (VSSOP, 8)``:
    a base part number and all its packages.

    A second name without its own lead count is an alias of the first
    ("TSSOP5 ... SOT353-1"), not another package."""
    row = plain(text)
    for m in _TOKEN.finditer(row):      # the row of the next order code
        if m.group(0)[:4] == key[:4]:
            row = row[:m.start()]
            break
    return any(same_family(m[1] or m[3], first.family) is False for m in _CELL.finditer(row))


def _cells_around(lines: list[str], at: int) -> list[PackageName]:
    """The packages above and below ``lines[at]`` that belong to the same part number.

    TI prints the number once, beside any of its rows or between two of them, and
    each other row then begins with its package cell."""
    out = []
    for step in (-1, 1):
        i = at + step
        while 0 <= i < len(lines):
            row = plain(lines[i]).strip()
            if row and not (cell := _CELL.match(row)):
                break
            if row:
                out += find_packages(cell.group(0))[:1]
            i += step
    return out


def _legend(lines: list[str], code: str) -> PackageName | None:
    """``32A   32-lead Thin Plastic Quad Flat Package (TQFP)`` on the same page."""
    pattern = re.compile(rf"^{re.escape(code)}\s*[=:]?\s+\S")
    for line in lines:
        if pattern.match(plain(line)) and (found := find_packages(line)):
            return next((p for p in found if p.pins), found[0])
    return None


def _is_marking(before: str, key: str) -> bool:
    """Whether a number printed after its row's package is the part marking of the
    order code the row starts with: ``XY358DR  SOIC (D) | 8  ...  XY358``."""
    if any(t.startswith(key) and t != key for t in _TOKEN.findall(before)):
        return True
    first = re.match(r"\s*([A-Z0-9][A-Z0-9./#+_-]{5,})(?=\s)", before)
    code = first and first.group(1)
    return bool(code and re.search(r"[A-Z]", code) and re.search(r"\d", code)
                and not family_classes(code) and not _DRAWING.fullmatch(code)
                and not key.startswith(code) and code[:2] == key[:2])


def _wrapped(lines: list[str], at: int) -> PackageName | None:
    """The package of a row whose cell wrapped onto the next line or two."""
    for line in lines[at + 1:at + 3]:
        if any(re.match(r"[A-Z]{2,}\d{2,}", t) and not family_classes(t)
               for t in _TOKEN.findall(plain(line))):
            return None         # the next row already
        if found := find_packages(line):
            return found[0]
    return None


def _read_row(lines: list[str], at: int, match: re.Match[str], key: str
              ) -> tuple[PackageName, str] | None:
    """The package the row at ``lines[at]`` gives for the code matched there."""
    row = plain(lines[at])
    after, before = row[match.end():], row[:match.start()]
    if package := _package_after(after, key):
        return package, _code_in(after, package)
    ahead = find_packages(before)
    several = any(_foreign(t, key) for t in _TOKEN.findall(before))
    if ahead and not several and not _is_marking(before, key):
        return ahead[-1], _code_in(before, ahead[-1])
    for token in re.findall(r"(?<![A-Z0-9])\d{1,3}[A-Z]\d?(?![A-Z0-9])", after):
        if package := _legend(lines, token):
            return package, token
    return None


def _agree(found: list[Variant]) -> Variant | None:
    """One variant when every row names the same package, else None."""
    if not found:
        return None
    best = max(found, key=lambda v: (v.pins is not None, bool(v.code), -v.page))
    for v in found:
        if same_family(v.family, best.family, best.pins) is False:
            return None
        if v.pins is not None and best.pins is not None and v.pins != best.pins:
            return None
    return best


def _rows(text: PdfText, key: str, *, wrapped: bool = False) -> list[Variant]:
    """What every line that prints ``key`` says its package is."""
    pattern, out = _exact(key), []
    for page in range(text.total):
        if not pattern.search(plain(text.plain(page))) and text.plain(page).strip():
            continue
        lines = text.lines(page)
        for at, line in enumerate(lines):
            row = plain(line)
            for match in pattern.finditer(row):
                got = _read_row(lines, at, match, key)
                if got is None and wrapped and (below := _wrapped(lines, at)):
                    got = below, below.code
                if got:
                    package, code = got
                    said = re.sub(r"\s+", " ", line)[:160]
                    out.append(Variant(package.family, code, package.pins, page + 1, said))
                    out += [Variant(p.family, p.code, p.pins, page + 1, said)
                            for p in _cells_around(lines, at)]
    return out


def _legend_value(text: PdfText, letter: str, want: str) -> list[tuple[Any, int, str]]:
    """What an ordering scheme's ``letter = ...`` lines say: a pin count or a package."""
    head = re.compile(rf"(?<![A-Z0-9]){re.escape(letter)}\s*[=:]\s*(\S.*)")
    out = []
    for page in range(text.total):
        body = plain(text.plain(page))
        if body.strip() and not head.search(body):
            continue
        for line in text.lines(page):
            m = head.search(plain(line))
            if m is None:
                continue
            value = re.split(r"\s[A-Z0-9]{1,3}\s*=\s", m.group(1))[0]
            if want == "pins":
                n = re.match(r"(\d{1,3})\s*(?:-?\s*PINS?|BALLS?)", value)
                if n:
                    out.append((int(n.group(1)), page + 1, line))
            elif found := find_packages(value):
                out.append((found[0], page + 1, line))
    return out


def _from_scheme(text: PdfText, key: str) -> Variant | None:
    """ST's "K = 32 pins, U = UFQFPN" and Microchip's "/SN = SOIC, 8-lead"."""
    if m := _STM.match(key):
        pin_letter, package_letter = m.groups()
        pins = {n for n, _p, _l in _legend_value(text, pin_letter, "pins")}
        if len(pins) != 1:
            return None
        count = pins.pop()
        return _agree([Variant(p.family, package_letter, count, page, line)
                       for p, page, line in _legend_value(text, package_letter, "package")])
    if m := re.search(r"/([A-Z][A-Z0-9]{0,3})$", key):
        return _agree([Variant(p.family, m.group(1), p.pins, page, line)
                       for p, page, line in _legend_value(text, m.group(1), "package")])
    return None


def _tokens(text: PdfText) -> set[str]:
    return {t.rstrip("./-") for page in range(text.total)
            for t in _TOKEN.findall(plain(text.plain(page)))}


def _longer(tokens: set[str], key: str) -> set[str]:
    return {t for t in tokens if t.startswith(key) and t != key
            and not (t[len(key)].isdigit() and key[-1].isdigit())}


def _order_codes_of(text: PdfText, key: str, found: Variant) -> list[Variant]:
    """The rows of the longer order codes that show ``key`` to be a base number.

    A number that ends in a digit, or one a sentence gives without a lead count, has
    them all. One that ends in a letter may be an order code itself: LM2904B is the
    base of LM2904BIDGKR, where the package code DGK comes after it, and XY358D is
    not the base of XY358DGKR, where the code begins inside it."""
    is_base = key[-1].isdigit() or (found.pins is None and not found.code)
    return [v for t in sorted(_longer(_tokens(text), key)) for v in _rows(text, t)
            if is_base or (_TI_CODE.fullmatch(v.code) and v.code in t[len(key):])]


def _agree_for_base(rows: list[Variant]) -> Variant | None:
    """:func:`_agree` for a base number, whose SOIC-8 may be both D and DWV."""
    codes = {v.code for v in rows if _TI_CODE.fullmatch(v.code)}
    return _agree(rows) if len(codes) < 2 else None


def _from_neighbours(text: PdfText, key: str) -> Variant | None:
    """The code is printed only in a longer or a shorter form.

    A form that differs by reel and finish marks only ("LM358DGK" asked,
    "LM358DGKR" printed) is the same part. A base part number ("TPS5430") printed
    on its own stands for all its order codes, so those must agree."""
    tokens = _tokens(text)
    longer = _longer(tokens, key)
    same = {t for t in tokens if t[:4] == key[:4] and len(t) >= 5 and t != key
            and (m := same_order_code(t, key)) is not None and m.proven}
    if rows := [v for t in sorted(same) for v in _rows(text, t)]:
        return _agree(rows)
    if key not in tokens:
        return None
    return _agree_for_base([v for t in sorted(longer) for v in _rows(text, t)])


def resolve_variant(pdf_path: Path | str, part_number: str | None,
                    *, text: PdfText | None = None) -> Variant | None:
    """The package ``part_number`` names in this datasheet, or None when unsure.

    ``text`` lets a caller that already read the file share its page text."""
    key = _key(part_number or "")
    if len(key) < 4 or not any(c.isdigit() for c in key):
        return None
    text = text or PdfText(pdf_path)
    if text.total == 0:
        return None
    tried = []
    code = key
    while code not in tried:
        tried.append(code)
        rows = _rows(text, code)
        if rows:
            found = _agree(rows)
            if found and (longer := _order_codes_of(text, code, found)):
                # a sentence or a base number: "TPS5430 converter in SOIC (8)"
                found = _agree_for_base(rows + longer)
            return found
        code = without_packing(code)
    if found := _from_scheme(text, tried[-1]):
        return found
    # The last letter can be a package too: ADI's AD8606AR is no AD8606A on a reel.
    near = (_from_neighbours(text, code) for code in tried)
    return (next((v for v in near if v is not None), None)
            or _agree(_rows(text, tried[-1], wrapped=True)))


def _norm_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", plain(code))


def check_variant(extraction: Any, variant: Variant | None, *,
                  drawing_code: str = "") -> list[str]:
    """Reasons to review an extraction whose package is not the resolved one.

    ``drawing_code`` is the code printed on the drawing the numbers came from;
    TI prints ``D0008A`` for package ``D`` with 8 pins. Empty list = agrees."""
    if variant is None:
        return []
    where = f"the order table (page {variant.page}) says {variant.label()}"
    out = []
    family = getattr(extraction, "package_family", None)
    pins = getattr(extraction, "pin_count", None)
    if same_family(family, variant.family, variant.pins) is False:
        out.append(f"package: the extraction says {family}, {where}")
    slack = 1 if family_classes(variant.family) & _TAB_CLASSES else 0
    if variant.pins and pins and abs(pins - variant.pins) > slack:
        out.append(f"pin count: the extraction has {pins}, {where}")
    ti = re.fullmatch(r"([A-Z]{1,4}?)0*(\d{1,4})[A-Z]?", _norm_code(drawing_code))
    if ti and re.fullmatch(r"[A-Z]{1,4}", variant.code) and ti.group(1) != variant.code:
        out.append(f"drawing: the dimensions came from {drawing_code}, {where}")
    return out


__all__ = ["Variant", "check_variant", "resolve_variant"]
