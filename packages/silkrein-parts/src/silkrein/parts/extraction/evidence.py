"""Check that the numbers a model cites are printed where it says (#576).

Each dimension comes back with its printed text and page. The page's own text says
whether that is true, without a second model call. Two things are checked: the
printed numbers are on one of the pages sent, and the millimetre values follow
from them (as printed, or converted from inches or mils).

A drawing that is a picture has no text to check against; its dimensions are
marked ``no_text`` rather than reported as wrong. That needs a page: a number whose
page was never sent, and which no page that was sent prints, is ``not_found``.
"""
from __future__ import annotations

import re
from typing import Any

from silkrein.parts.extraction.pdf_text import PdfText

#: A number, not the digits of a name (``SOT23``). One letter may touch a decimal
#: (``R0.05``, ``44x0,5``, a datum letter's ``B1.4``), and a diameter sign any number.
_NUMBER = re.compile(r"(?:(?<![\w.])|(?<=[\u00d8\u00f8\u03a6\u03c6])"
                     r"|(?<=(?<![^\W\d_])[^\W\d_])(?=\d*[.,]\d))\d*[.,]?\d+")
_ROUNDING_MM = 0.0051
_ROUNDING_CONVERTED_MM = 0.02       # 0.05 in printed for 1.27 mm rounds more


def _numbers(text: str) -> list[float]:
    found = [m.group(0).replace(",", ".") for m in _NUMBER.finditer(text)]
    return [float(n) for n in found if n not in (".", "")]


def _follows(value: float, printed: list[float]) -> bool:
    """``value`` mm is one of the numbers, their middle, or ``a +/- b``."""
    candidates = list(printed)
    candidates += [(a + b) / 2 for a in printed for b in printed]
    candidates += [a + s * b for a in printed for b in printed for s in (1, -1)]
    return any(abs(c - value) <= _ROUNDING_MM
               or abs(c * 25.4 - value) <= _ROUNDING_CONVERTED_MM
               or abs(c * 0.0254 - value) <= _ROUNDING_CONVERTED_MM for c in candidates)


def _on_page(printed: list[float], page: list[float]) -> bool:
    return all(any(abs(n - p) < 1e-6 for p in page) for n in printed)


def check_citations(cited: list[dict[str, Any]], text: PdfText,
                    pages: list[int] | None) -> tuple[list[dict[str, Any]], list[str]]:
    """``(citations with a "check" key, review reasons)``.

    ``check`` is ``found``, ``not_found``, ``value_differs`` or ``no_text``;
    ``page`` in each citation is the original page number, and ``pages`` are the
    original pages that were sent."""
    if text.total == 0 or pages is None:
        return [{**c, "check": "no_text"} for c in cited], []
    on_page: dict[int, list[float]] = {}

    def numbers_on(page: int) -> list[float]:
        if page not in on_page:
            on_page[page] = _numbers(text.plain(page - 1))
        return on_page[page]

    def has_numbers(page: int) -> bool:
        return len(numbers_on(page)) >= 4

    out, reasons = [], []
    for c in cited:
        printed = _numbers(c["printed_text"])
        page, name = c["page"], c["quantity"].replace("_", " ")
        values = [c[k] for k in ("min", "nom", "max") if c[k] is not None]
        order = ([page] if page else []) + [p for p in pages if p != page]
        if printed and any(_on_page(printed, numbers_on(p)) for p in order):
            verdict = "found"
        elif not any(map(has_numbers, [page] if page else pages)):
            verdict = "no_text"         # the drawing is a picture
        else:
            verdict = "not_found"
            where = (f"page {page}" if page else
                     "any page sent, and the page it was read from is not one of them")
            reasons.append(f"{name}: '{c['printed_text']}' is not printed on {where}")
        wrong = [v for v in values if printed and not _follows(v, printed)]
        if wrong and verdict != "not_found":
            verdict = "value_differs"
            reasons.append(f"{name}: {wrong[0]:g} mm does not follow from the printed "
                           f"'{c['printed_text']}'")
        out.append({**c, "check": verdict})
    return out, reasons


__all__ = ["check_citations"]
