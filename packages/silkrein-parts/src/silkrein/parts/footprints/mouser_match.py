"""Which of Mouser's listings are the part that was asked for (#887, #888).

Mouser's keyword search is loose: a number it does not have comes back with
unrelated products. Its part-number search leaves such a number out and says
nothing. Here a listing is the part when its maker's number or Mouser's own is
the number asked for. Case and punctuation do not count, but for a decimal point:
``MAX3232ESE`` is also ``MAX3232ESE+``, the lead-free version of the same part (#923).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TYPE_CHECKING

from silkrein.core.pin_limits import normalize_mpn

if TYPE_CHECKING:
    from silkrein.parts.footprints.mouser import MouserPartListing

_MIN_NUMBER = 5     # X7R, NP0 and 1206 are no part numbers
# 10uF, 4.7k, 50V; 4k7 and 2n2, but not 2N7002 or 1N4148.
_VALUE = re.compile(
    r"[\d.]+(?:[pnuµmkMGR]|meg)?(?:F|H|Hz|V|A|W|R|ohms?|Ω|%|mm|mil|ppm|bit)?"
    r"|\d{1,3}[pnuµmkMR]\d{1,2}(?:F|H|ohms?|Ω)?", re.IGNORECASE)
# SOT-23-5, TO220AB, DFN-10-1EP, BGA-1156, but not the receiver TSOP4838
_PACKAGE = re.compile(
    r"(?:[A-Z]*(?:SOT|SOD|SOIC|SOP|SON|DIP|QFN|QFP|DFN|BGA|LGA|CSP|LCC|SIP|SOJ)|SO|SC|TO|DO)"
    r"(?:-\d{1,4}|\d{1,3})[A-Z]{0,2}(?:-\d{1,3}(?:EP|[A-Z])?)*", re.IGNORECASE)


def looks_like_part_number(words: str) -> bool:
    """One word with letters and digits that is neither a value nor a package."""
    word = words.strip()
    if len(word) < _MIN_NUMBER or re.search(r"\s", word):
        return False
    if not (re.search(r"[A-Za-z]", word) and re.search(r"\d", word)):
        return False
    return not (_PACKAGE.fullmatch(word)
                or all(_VALUE.fullmatch(w) for w in re.split(r"[/,;_-]", word) if w))


def _numbers(listing: MouserPartListing) -> set[str]:
    return {normalize_mpn(listing.mpn), normalize_mpn(listing.mouser_pn)} - {""}


def exact_matches(asked: str, listings: Iterable[MouserPartListing]) -> int:
    """How many listings are the part number ``asked``."""
    number = normalize_mpn(asked)
    return sum(number in _numbers(li) for li in listings)


NO_ANSWER = "Mouser's reply has no list of parts"


def answered(raw: object) -> bool:
    """Whether a reply says which parts there are, if only that there are none. An
    empty or cut-off one, or one with a nameless error, says nothing about a number."""
    results = raw.get("SearchResults") if isinstance(raw, dict) else None
    if not isinstance(results, dict):
        return False
    parts = results.get("Parts")
    if parts and isinstance(parts, list):
        return True
    return not raw.get("Errors") and (parts == [] or results.get("NumberOfResult") == 0)


def missing(asked: Iterable[str], listings: Iterable[MouserPartListing], *,
            exact: bool = True) -> list[str]:
    """The numbers of ``asked`` no listing has, each once. Without ``exact`` a
    listing whose number begins with the one asked for is enough."""
    have = set().union(*map(_numbers, listings))

    def found(number: str) -> bool:
        return number in have or (not exact and any(h.startswith(number) for h in have))

    return [m for m in dict.fromkeys(asked) if not found(normalize_mpn(m))]


def keyword_match(words: str, listings: list[MouserPartListing], *,
                  in_stock_only: bool = False) -> dict:
    """``exact_matches`` for a keyword search, and ``warnings`` when the words are
    a part number that none of the hits has."""
    count = exact_matches(words, listings)
    if count or not listings or not looks_like_part_number(words):
        return {"exact_matches": count}
    number = normalize_mpn(words)
    longer = sum(any(n.startswith(number) for n in _numbers(li)) for li in listings)
    what = (f"{longer} of them begin with it and are other orderable parts: check the package "
            "and grade" if longer else "they are Mouser's loose keyword hits, not this part")
    where = " in stock" if in_stock_only else ""
    return {"exact_matches": 0, "warnings": [
        f"none of the {len(listings)} listings{where} has the number {words.strip()!r}; {what}"]}


__all__ = ["NO_ANSWER", "answered", "exact_matches", "keyword_match", "looks_like_part_number",
           "missing"]
