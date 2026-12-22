"""How well a library name matches an ordered part number (#576).

A prefix rule cannot tell ``NE555DR`` (the SOIC-8 on a reel) from ``NE555PWR``
(a TSSOP-8, although ``NE555P`` is a DIP-8), so the characters left over are read:
only packing codes may be left when a footprint is adopted. Shared by the KiCad
stock tier, LCSC and the Ultra Librarian folder scan.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

EXACT = "exact"
WILDCARD_FULL = "wildcard_full"
PACKING_SUFFIX = "packing_suffix"
INEXACT = "inexact"

#: Qualities that name one orderable package. Anything else is the family only.
PROVEN = (EXACT, WILDCARD_FULL, PACKING_SUFFIX)

_MIN_NAME = 3       # shorter names hit everything
_MIN_STUB = 4       # an ordered number shorter than a library name
_MAX_WILDCARDS = 3
_MIN_WILDCARD_NAME = 6

# Reel, tape, tube and lead-finish codes. They never change the package.
_PACKING = re.compile(
    r"""(?:
        [/\s-]*NOPB | X/NOPB | E/NOPB
      | \#?PBF | \#(?:TR|TRPBF|TRM|TRMPBF|WTRPBF)
      | TR[LR]?PBF
      | \+{1,2}(?:T(?:&R)?)? | /?T&R
      | -?TR(?:7|13)? | -?REEL(?:7|13)? | -R[257] | -RL7? | -TP | -?TR-?G1
      | 013TR | 13TR
      | -(?:7|13)-[FG]
      | -T[137]-G?E3 | -E3(?:[-/]\w{2,3})? | -GS(?:08|18)
      | ,\d{3}
    )""",
    re.VERBOSE | re.IGNORECASE,
)
# Codes that are packing only when the name already ends in its package letters:
# ``NE555D`` + ``R`` is a reel, ``2N7002`` + ``T`` is another package.
_PACKING_AFTER_LETTER = re.compile(
    r"(?:R|RL|RG4|TG4|RE4|TE4|G4|E4|G|R2G|T1G|T3G|-7|-13)(?:[/\s-]*NOPB)?", re.IGNORECASE)
# A lone T is a small reel behind these package codes, and a package elsewhere.
# DBT and DCT are packages themselves.
_SMALL_REEL = re.compile(r"\w(?:D[A-Z]{2}|D[LW]|PWP?|R[A-Z]{2}|KTT|NS)$", re.IGNORECASE)
# Vendor grade codes that follow a package letter, by the start of the number.
_GRADES = (
    (re.compile(r"AT(?:MEGA|TINY|SAM|XMEGA)", re.IGNORECASE),
     re.compile(r"[UNF][RT]?", re.IGNORECASE)),
    (re.compile(r"W25", re.IGNORECASE), re.compile(r"[IJE][QMN](?:\s*TR)?", re.IGNORECASE)),
    (re.compile(r"AD\w*[A-Z]$", re.IGNORECASE),
     re.compile(r"Z(?:-R7|-RL7?|-REEL7?)?", re.IGNORECASE)),
)
# onsemi's reel code without its lead-free G: MMBT3904LT1.
_REEL_BEFORE_G = re.compile(r"[A-Z](?:T[13]|R2)$", re.IGNORECASE)
# A mark TI and Atmel set off with a hyphen because the bare letter is a package.
_FAMILY_MARK = re.compile(r"-[NP](?![A-Z0-9])", re.IGNORECASE)
# KiCad marks the package of a generic number behind an underscore: LM317_TO-220.
_PACKAGE_TAIL = re.compile(
    r"_(?:TO-?\d|D2?PAK|DD?PAK|SOT|SOD|SOIC|SOJ|SOP|SO-?\d|SC-?\d|[HMTV]*S+OP|P?DIP|SIP"
    r"|[A-Z]*DFN|[A-Z]*QFN|[A-Z]*SON|[A-Z]*QFP|[A-Z]*BGA|WLCSP)", re.IGNORECASE)

# Package codes whose land is known. They let a name without a package letter keep
# its footprint: ``TPS62130`` with its VQFN-16 is what the TPS62130RGTR is. The
# patterns are KiCad's names for the land, several per package.
_TI_CODES: dict[str, str] = {
    "DBQ": r"[SQ]SOP-\d+_3\.9", "DBV": r"T?SOT-23-[56]", "DBZ": r"SOT-23(?!-\d)",
    "DCK": r"(?:SOT-3[2356]3|SC-70|R-PDSO-G[56])", "DCN": r"SOT-23-8",
    "DCU": r"VSSOP-8_2\.3", "DCY": r"SOT-223",
    "DDA": r"(?:TI_SO-PowerPAD-8|H[ST]*OP-8|SOIC-8-1EP|R-PDSO-G8_EP)",
    "DDC": r"T?SOT-23-[56]", "DDF": r"SOT-(?:23-)?8", "DGG": r"TSSOP-\d+_6\.1",
    "DGK": r"(?:VSSOP|MSOP|TSSOP)-8_3x3", "DGN": r"(?:HVSSOP|MSOP|VSSOP)-8-1EP",
    "DGQ": r"(?:HVSSOP|MSOP|VSSOP)-10-1EP", "DGS": r"(?:(?:VSSOP|MSOP|TSSOP)-10_|TSSOP-\d+_3x5)",
    "DPW": r"X2SON-5", "DRL": r"(?:SOT-(?:563|553|583)|R-PDSO-N[568])",
    "DRV": r"\w*SON-6", "DSG": r"\w*SON-8", "DW": r"SOIC-\d+W?_7\.5x",
    "KTT": r"TO-263-", "NS": r"SO(?:P|IC)?-\d+W?_5\.3", "PS": r"SO(?:P|IC)?-8_5\.3",
    "PW": r"TSSOP-\d+_", "PWP": r"H?TSSOP-\d+-1EP",
    "RGE": r"\w*QFN-24-1EP_4x4", "RGT": r"\w*QFN-16-1EP_3x3", "RGZ": r"\w*QFN-48-1EP_7x7",
    "RHB": r"\w*QFN-32-1EP_5x5", "RSA": r"\w*QFN-16-1EP_4x4",
    "RTE": r"(?:\w*QFN-16-1EP_3x3|S-PWQFN-N16)",
}
_ONSEMI_CODES = {"LT": r"SOT-23(?!-\d)", "WT": r"SOT-323", "TT": r"SOT-416"}
_PACKAGE_CODES = _TI_CODES | _ONSEMI_CODES      # onsemi's stand before 1G / 3G
_LTC_CODES = {"MS8": r"MSOP-8", "MS8E": r"MSOP-8-1EP", "S8": r"SO(?:IC)?-8_3\.9",
              "TS8": r"TSOT-23-8"}
#: Whose codes stand at the end of a number, by the host of its datasheet: ST's DW
#: is a TSSOP-8 where TI's is a wide SOIC.
_CODES_BY_MAKER = (
    (re.compile(r"(?:^|[/.])(?:ti|national)\.com\b", re.IGNORECASE), _TI_CODES),
    (re.compile(r"(?:^|[/.])(?:analog|linear)\.com\b", re.IGNORECASE), _LTC_CODES),
)
_TI = _CODES_BY_MAKER[0][0]
_SOIC = r"SO(?:IC|P)?-\d+_3\.9x"
_CODED = re.compile(
    r"(" + "|".join(sorted(_PACKAGE_CODES, key=len, reverse=True)) + r")(.*)",
    re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class NameMatch:
    """``quality`` is one of the module's constants. ``leftover`` is what the
    longer name has more than the shorter, as written; ``stub`` says the longer
    one is the library's, so the order leaves something open."""
    quality: str
    leftover: str = ""
    stub: bool = False

    @property
    def proven(self) -> bool:
        return self.quality in PROVEN


@dataclass(frozen=True)
class _Name:
    raw: str
    chars: str                # lower-case letters and digits
    at: tuple[int, ...]       # where each of them is in ``raw``
    pattern: re.Pattern | None

    def rest(self, n: int) -> str:
        """What follows the first ``n`` letters and digits, as written."""
        return self.raw[self.at[n - 1] + 1:]

    def cuts(self, n: int) -> set[int]:
        """Positions below ``n`` where a separator stands. A decimal point is
        none: order codes leave it out."""
        return {i for i in range(1, min(n, len(self.at)))
                if self.raw[self.at[i - 1] + 1:self.at[i]].strip(".")}

    def splits_number(self, n: int) -> bool:
        """Is the cut after ``n`` characters inside a run of digits? ``LM35`` is
        no part of ``LM358``."""
        return (0 < n < len(self.chars) and self.at[n] == self.at[n - 1] + 1
                and self.chars[n - 1].isdigit() and self.chars[n].isdigit())


def norm(s: str) -> str:
    """Lower-case letters and digits only."""
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


@lru_cache(maxsize=65536)
def _parse(s: str) -> _Name:
    at = tuple(i for i, ch in enumerate(s) if ch.isascii() and ch.isalnum())
    chars = "".join(s[i] for i in at).lower()
    # KiCad's placeholder is a lower-case x: STM32F103C8Tx, but MAX232 is not one.
    wild = [s[i] == "x" for i in at]
    pattern = None
    if any(wild) and sum(wild) <= _MAX_WILDCARDS and len(chars) >= _MIN_WILDCARD_NAME:
        pattern = re.compile("".join(
            "." if w else ch for ch, w in zip(chars, wild, strict=True)))
    return _Name(s, chars, at, pattern)


@lru_cache(maxsize=65536)
def _spellings(s: str) -> tuple[_Name, ...]:
    """``s``, and without a trailing ``.0`` when it has one: KiCad writes
    ``LM2596S-5`` for the LM2596S-5.0."""
    short = re.sub(r"(?<=\d)\.0(?!\d)", "", s)
    return (_parse(s),) if short == s else (_parse(s), _parse(short))


def is_packing_suffix(stem: str, leftover: str) -> bool:
    """Is ``leftover``, found behind ``stem``, only reel / finish / grade coding?"""
    return _is_reel(stem, leftover) or (stem[-1:].isalpha() and any(
        who.match(stem) and code.fullmatch(leftover) for who, code in _GRADES))


def _is_reel(stem: str, leftover: str) -> bool:
    if not leftover or _PACKING.fullmatch(leftover):
        return True
    if not stem[-1:].isalpha():
        return leftover.upper() == "G" and _REEL_BEFORE_G.search(stem) is not None
    if leftover.upper() == "T":
        return _SMALL_REEL.search(stem) is not None
    if leftover[:2].upper() == "RL" and stem[-1] in "dD":
        return False        # ``TPS22918D`` + ``RL``: DRL is a SOT-5X3
    # ``-H`` + ``R`` is a new code, ``SOH`` + ``R`` a reel.
    return (stem[-2:-1].isalnum()
            and _PACKING_AFTER_LETTER.fullmatch(leftover) is not None)


def without_packing(mpn: str) -> str:
    """``mpn`` without the reel, tube or finish code at its end, one code at a time:
    ``LT3080EQ#PBF`` is ``LT3080EQ``, and ``LM358DGKR`` ``LM358DGK``."""
    return next((mpn[:n] for n in range(_MIN_STUB, len(mpn)) if _is_reel(mpn[:n], mpn[n:])), mpn)


def names_this_package(leftover: str, footprint_id: str) -> bool:
    """Does ``leftover`` start with the package code of ``footprint_id`` and
    hold nothing but packing codes after it?"""
    m = _CODED.fullmatch(leftover)
    if m is None or not footprint_id:
        return False
    code, reel = m[1].upper(), m[2]
    if code in ("LT", "WT", "TT"):
        packed = re.fullmatch(r"[13]G?", reel, re.IGNORECASE) is not None
    else:
        packed = is_packing_suffix(code, reel)
    return packed and _is_land(code, _PACKAGE_CODES[code], footprint_id)


def _is_land(code: str, pattern: str, footprint_id: str) -> bool:
    land = footprint_id.partition(":")[2].removeprefix("Texas_")
    # Texas_DSG0008A_WSON-8-1EP, Texas_PWP0020A: TI's own drawing codes
    return re.match(rf"{code}\d{{4}}|(?:{code}_)?(?:{pattern})", land,
                    re.IGNORECASE) is not None


@dataclass(frozen=True)
class PackageCode:
    """The package code at the end of an order code. ``certain`` is False for one
    that is also a variant letter: the D of ``L293D`` is no SOIC."""
    code: str
    pattern: str
    certain: bool = True

    def fits(self, footprint_id: str) -> bool:
        return _is_land(self.code, self.pattern, footprint_id)


def package_code(mpn: str, datasheet_url: str) -> PackageCode | None:
    """The package code ``mpn`` ends in, reel and finish codes aside, when the
    maker is known from its datasheet's address and its codes are listed here."""
    number = re.sub(r"-?Q1$", "", mpn.strip().upper())
    codes = next((c for who, c in _CODES_BY_MAKER if who.search(datasheet_url or "")), {})
    for code in sorted(codes, key=len, reverse=True):
        at = number.rfind(code)
        if at > 0 and is_packing_suffix("X" + code, number[at + len(code):]):
            return PackageCode(code, codes[code])
    if _TI.search(datasheet_url or "") and re.search(r"[0-9A-Z]D(?:[RT]|R?G4|RE4)?$", number):
        return PackageCode("D", _SOIC, certain=False)
    return None


def package_marker_base(name: str) -> str | None:
    """``LM317`` for ``LM317_TO-220``; ``None`` for a name without such a tail."""
    m = _PACKAGE_TAIL.search(name)
    base = name[:m.start()] if m else ""
    return base if len(base) >= _MIN_STUB and any(c.isdigit() for c in base) else None


def _longer_number(name: _Name, mpn: _Name, length: int, quality: str) -> NameMatch | None:
    """``name`` covers the first ``length`` characters of ``mpn``."""
    if not name.cuts(length) <= mpn.cuts(length) or any(
            _FAMILY_MARK.match(mpn.raw, mpn.at[i - 1] + 1)
            for i in mpn.cuts(length) - name.cuts(length)):
        # ``ATmega328-P`` is the ATmega328 in a DIP, not an ATmega328P, and
        # ``LM3914-N`` is TI's family, not the LM3914N in a DIP.
        return NameMatch(INEXACT, mpn.rest(length))
    if length == len(mpn.chars):
        return NameMatch(quality)
    if mpn.splits_number(length):
        return None
    left = mpn.rest(length)
    stem = mpn.raw[:mpn.at[length - 1] + 1]
    return NameMatch(PACKING_SUFFIX if is_packing_suffix(stem, left) else INEXACT, left)


def _compare(name: _Name, mpn: _Name) -> NameMatch | None:
    n, m = len(name.chars), len(mpn.chars)
    if n > m and set(name.raw[name.at[m - 1] + 1:]) == {"x"} and name.pattern is not None \
            and name.pattern.match(mpn.chars.ljust(n, "0")):
        # Only the placeholder is missing: STM32L412K8U is every STM32L412K8Ux.
        return NameMatch(WILDCARD_FULL, name.rest(m), stub=True)
    if mpn.chars.startswith(name.chars):
        return _longer_number(name, mpn, n, EXACT)
    if name.pattern is not None and name.pattern.match(mpn.chars):
        return _longer_number(name, mpn, n, WILDCARD_FULL)
    if m >= _MIN_STUB and name.chars.startswith(mpn.chars) and not name.splits_number(m):
        return NameMatch(INEXACT, name.rest(m), stub=True)
    return None


_ORDER = {EXACT: 0, WILDCARD_FULL: 1, PACKING_SUFFIX: 2, INEXACT: 3}


def rank(match: NameMatch) -> tuple[int, int]:
    """Sort key: the better quality, then the shorter leftover."""
    return _ORDER[match.quality], len(match.leftover)


def match_name(name: str, mpn: str) -> NameMatch | None:
    """How the library name ``name`` matches the ordered ``mpn``, or ``None``.

    A name with a package tail (``LM317_TO3``) is compared without it; whether
    that settles the package is for the caller, who sees the other names.
    """
    if len(norm(name)) < _MIN_NAME or not norm(mpn):
        return None
    names = _spellings(name)
    base = package_marker_base(name)
    if base is not None:
        if norm(name) == norm(mpn):
            return NameMatch(EXACT)
        names = _spellings(base)
    found = [hit for a in names for b in _spellings(mpn)
             if (hit := _compare(a, b)) is not None]
    return min(found, key=rank) if found else None


def _set_off(name: _Name) -> set[int]:
    """Where a hyphen sets a family mark off a number: ``LM2904-N``."""
    return {i for i in name.cuts(len(name.chars))
            if name.chars[i - 1].isdigit() and _FAMILY_MARK.match(name.raw, name.at[i - 1] + 1)}


def _one_stem(a: _Name, b: _Name) -> NameMatch | None:
    """``TPS62130RGTR`` and ``TPS62130RGTT``: one part on two reels."""
    common = next((i for i, (x, y) in enumerate(zip(a.chars, b.chars, strict=False))
                   if x != y), min(len(a.chars), len(b.chars)))
    for n in range(common, max(common - 3, _MIN_STUB), -1):
        rests = [x.rest(n) for x in (a, b)]
        if all(_is_reel(x.raw[:x.at[n - 1] + 1], left)
               for x, left in zip((a, b), rests, strict=True)):
            return NameMatch(PACKING_SUFFIX, max(rests, key=len))
    return None


def same_order_code(a: str, b: str) -> NameMatch | None:
    """Do two order codes name one part in one package? They may differ by
    packing codes only, whichever of the two is the longer.

    ``LM2904-N`` (TI's family, in any package) and ``LM2904N`` (a DIP-8) hold the
    same characters and are two parts, whichever of them is asked for."""
    a, b = a.strip().upper(), b.strip().upper()  # neither has KiCad's lower-case placeholder
    if norm(a) != norm(b) and (package_marker_base(a) or package_marker_base(b)):
        return None
    left, right = _parse(a), _parse(b)
    shared = min(len(left.chars), len(right.chars))
    if any(i < shared for i in (_set_off(left) - right.cuts(shared))
           | (_set_off(right) - left.cuts(shared))):
        return None
    hits = [h for h in (match_name(a, b), match_name(b, a)) if h is not None and h.proven]
    return min(hits, key=rank) if hits else _one_stem(left, right)


__all__ = [
    "EXACT", "INEXACT", "PACKING_SUFFIX", "PROVEN", "WILDCARD_FULL",
    "NameMatch", "PackageCode", "is_packing_suffix", "match_name", "names_this_package",
    "norm", "package_code", "package_marker_base", "rank", "same_order_code",
    "without_packing",
]
