"""1b. Package normalization and size ordering: aliases, families, board area, ``package_fits``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import re
from typing import Any, Optional

# =============================================================================
# 1b. Package normalization + size ordering — pure functions
# =============================================================================

# Approximate occupied board area in mm² — ordering-only, not courtyard truth.
# What matters is that the *relative* order is right so "SOT-23-5 or smaller"
# is evaluable. Chip sizes use nominal L×W; leaded packages include the lead
# span (which is why SOT-23 ≫ 0603).
_PACKAGE_AREA: dict[str, float] = {
    "01005": 0.08,
    "0201": 0.18,
    "0402": 0.50,
    "0603": 1.28,
    "0805": 2.50,
    "1206": 5.12,
    "1210": 8.00,
    "1806": 8.90,
    "1812": 14.4,
    "2010": 12.7,
    "2220": 28.5,
    "2512": 19.8,
    "SOT-883": 0.60,
    "SOT-723": 0.96,
    "SOT-563": 1.92,
    "SOT-323": 2.50,   # SC-70-3
    "SOT-353": 2.55,   # SC-70-5
    "SOT-363": 2.60,   # SC-70-6
    "SOT-23": 6.90,    # 3-lead
    "SOT-23-3": 6.90,
    "SOT-23-5": 7.00,
    "SOT-23-6": 7.10,
    "SOT-23-8": 7.20,
    "SOT-89": 11.3,
    "SOT-223": 23.0,
    "DFN-6": 4.00,
    "DFN-8": 9.00,
    "DFN-10": 9.20,
    "MSOP-8": 9.10,
    "MSOP-10": 9.15,
    "QFN-16": 9.00,
    "QFN-20": 16.0,
    "QFN-24": 16.5,
    "QFN-32": 25.0,
    "TSSOP-8": 13.3,
    "TSSOP-14": 22.0,
    "TSSOP-16": 22.1,
    "TSSOP-20": 28.4,
    "SOIC-8": 19.1,
    "SOIC-14": 33.9,
    "SOIC-16": 38.6,
    "TO-92": 20.0,
    "TO-252": 40.0,   # DPAK
    "TO-220": 45.0,
    "TO-263": 90.0,   # D2PAK
}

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

_DIMS_RE = re.compile(r"\(\s*(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)\s*\)")
_PIN_PREFIX_RE = re.compile(r"^(\d+)-([A-Z]+)")
_CHIP_RE = re.compile(r"^(01005|0201|0402|0603|0805|1206|1210|1806|1812|2010|2220|2512)\b")
_DROP_WORDS = ("THIN", "WIDE", "EXPOSED PAD", "POWERPAD", "EP")


def _clean_package_token(token: str) -> str:
    """Normalize one comma-part of a package string to a canonical name."""
    t = token.strip().upper().replace("–", "-")
    t = re.sub(r"\([^)]*\)", " ", t)  # strip parentheticals ("(1608 Metric)", "(DBV)")
    for w in _DROP_WORDS:
        t = re.sub(rf"\b{re.escape(w)}\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip().strip(",").strip()
    m = _CHIP_RE.match(t)
    if m:
        return m.group(1)
    t = re.sub(r"^TSOT-", "SOT-", t)          # TSOT-23-5 → SOT-23-5 (same area class)
    t = re.sub(r"^SOT(\d)", r"SOT-\1", t)     # SOT23-5 → SOT-23-5
    m = _PIN_PREFIX_RE.match(t)
    if m:  # "8-SOIC" / "12-WQFN" → SOIC-8 / QFN-12
        pins, fam = m.group(1), m.group(2)
        fam = _PACKAGE_FAMILIES.get(fam, fam)
        t = f"{fam}-{pins}"
    return _PACKAGE_ALIASES.get(t, t)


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
        if c in _PACKAGE_AREA:
            return c
    return cleaned[0]


def package_area(text: Any) -> Optional[float]:
    """Approximate area (mm²) for size ordering; ``None`` when unknown.

    Explicit body dims in the string — ``"12-WQFN (3x2)"`` — win over the
    table, so unlisted QFN/DFN variants stay comparable.
    """
    if not isinstance(text, str):
        return None
    m = _DIMS_RE.search(text)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        if 0.2 <= a <= 60 and 0.2 <= b <= 60:
            return a * b
    name = normalize_package(text)
    if name is None:
        return None
    return _PACKAGE_AREA.get(name)


def package_fits(candidate: Any, ceiling: Any) -> Optional[bool]:
    """Is ``candidate`` the ceiling package or smaller? ``None`` = unknown."""
    ca, xa = package_area(candidate), package_area(ceiling)
    if ca is None or xa is None:
        return None
    return ca <= xa * 1.001
