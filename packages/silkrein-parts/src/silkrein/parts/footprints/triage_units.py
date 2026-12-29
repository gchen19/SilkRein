"""1a. Unit parser: SI prefixes, unit aliases, ``Quantity``, ``parse_quantity``, ``parse_range``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Optional

# =============================================================================
# 1a. Unit parser — pure functions
# =============================================================================

#: Relative tolerance band that turns a near-miss into ``marginal``.
DEFAULT_TOLERANCE = 0.10

_SI_PREFIXES: dict[str, float] = {
    "": 1.0,
    "f": 1e-15,
    "p": 1e-12,
    "n": 1e-9,
    "µ": 1e-6,  # micro sign µ
    "μ": 1e-6,  # greek mu μ
    "u": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "G": 1e9,
}

# canonical unit → (aliases matched case-insensitively at the token's end,
#                   extra scale into the canonical unit)
# Lengths canonicalize to **mm** (the spec-side unit), hence the 1000 factor
# on the SI base "m".
_UNIT_ALIASES: tuple[tuple[str, str, float], ...] = (
    ("ohm", "OHMS", 1.0),
    ("ohm", "OHM", 1.0),
    ("ohm", "Ω", 1.0),   # Ω
    ("degC", "°C", 1.0),  # °C
    ("Hz", "HZ", 1.0),
    ("V", "V", 1.0),
    ("A", "A", 1.0),
    ("F", "F", 1.0),
    ("W", "W", 1.0),
    ("%", "%", 1.0),
    ("mm", "M", 1000.0),      # meters → mm
    ("mm2", "MM2", 1.0),      # an area (#595); no prefix goes with it
    ("mm2", "MM²", 1.0),
    # Slew rate (op-amps). NB: str.upper() maps both the micro sign µ and
    # greek mu μ to the greek capital Μ, hence the second alias spelling.
    ("V/us", "V/US", 1.0),
    ("V/us", "V/ΜS", 1.0),    # "1.9V/µs" uppercased
    # Input voltage-noise density (op-amps): nV/√Hz spellings.
    ("V/sqrtHz", "V/SQRTHZ", 1.0),
    ("V/sqrtHz", "V/√HZ", 1.0),
    ("V/sqrtHz", "V/RTHZ", 1.0),
    # Op-amp current noise, offset drift, phase margin and a gain as a ratio (#713).
    *(("A/sqrtHz", f"A/{t}", 1.0) for t in ("SQRTHZ", "√HZ", "RTHZ")),
    *(("V/degC", f"V/{t}", 1.0) for t in ("°C", "DEGC", "C", "K")),
    *(("deg", t, 1.0) for t in ("DEG", "DEGREE", "DEGREES", "°")),
    ("", "V/V", 1.0),
    # Radio silicon (SR-331): RF output power / sensitivity in dBm (logarithmic —
    # magnitude compares fine, negatives allowed) and serial/air data rate in
    # bit/s. "8dBm" → 8 dBm; "-95dBm" → -95 dBm; "2Mbps" → 2e6 bps.
    ("dBm", "DBM", 1.0),
    # Rejection ratios (PSRR / CMRR) from a datasheet table (#462).
    ("dB", "DB", 1.0),
    ("bps", "BPS", 1.0),
    ("bps", "BIT/S", 1.0),
    # Inductors, MOSFETs, references and thermal data (#591).
    ("H", "H", 1.0),
    ("s", "S", 1.0),
    ("C", "C", 1.0),                # coulomb; a bare "C" is a temperature, see below
    ("Vpp", "VPP", 1.0),            # peak to peak is no RMS and no level
    ("Vpp", "VP-P", 1.0),
    *(("degC/W", f"{t}/W", 1.0) for t in ("°C", "DEGC", "C", "K")),
    *(("ppm/degC", f"PPM/{t}", 1.0) for t in ("°C", "DEGC", "C", "K")),
)
# Longest alias first so "OHMS" wins over "OHM", "HZ" over nothing, etc.
_UNIT_ALIASES = tuple(sorted(_UNIT_ALIASES, key=lambda t: (-len(t[1]), t[1])))


def tidy(x: float) -> float:
    """``x`` without its float rounding: 3300 * 1e-3 is 3.3000000000000003, and
    a ranking took that for a difference between two 3.3 V parts (#582)."""
    return float(f"{x:.12g}")


@dataclass(frozen=True)
class Quantity:
    """A parsed physical quantity in its canonical unit.

    ``unit`` is one of ``V A ohm F H C s Hz W % mm degC deg V/us V/sqrtHz A/sqrtHz
    V/degC Vpp dBm dB bps degC/W ppm/degC`` or ``""`` (dimensionless). ``value`` is already
    scaled: ``parse_quantity("300mV")`` → ``Quantity(0.3, "V")``. Memory sizes parse to
    a *dimensionless* Quantity whose magnitude is in KB (the field name carries the
    unit, e.g. ``flash_kb``).
    """

    value: float
    unit: str

    def display(self) -> str:
        u, value = self.unit.replace("degC", "°C"), self.value
        if u == "Hz" and abs(value) >= 1e3:         # 2.1 MHz, not 2.1e+06 Hz (#756)
            times, u = next((x for x in ((1e9, "GHz"), (1e6, "MHz")) if abs(value) >= x[0]),
                            (1e3, "kHz"))
            value /= times
        return f"{value:g} {u}".rstrip()


def _resolve_unit(token: str) -> Optional[tuple[str, float]]:
    """``"mV"`` → ``("V", 1e-3)``; ``"kOhms"`` → ``("ohm", 1e3)``; unknown → None."""
    tok = token.strip()
    if not tok:
        return ("", 1.0)
    if tok in ("C", "degC"):        # "125 C" is a temperature, "12 nC" a charge
        return ("degC", 1.0)
    up = tok.upper()
    for canon, alias, extra in _UNIT_ALIASES:
        if up.endswith(alias):
            prefix = tok[: len(tok) - len(alias)]
            if prefix in _SI_PREFIXES:
                return (canon, _SI_PREFIXES[prefix] * extra)
    return None


_QTY_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*(.*)$")


def parse_quantity(text: Any) -> Optional[Quantity]:
    """Parse ``"300mV"`` / ``"0.3 V"`` / ``"±10%"`` / ``"10 µF"`` → :class:`Quantity`.

    - a ``"@"`` qualifier is dropped (``"300mV @ 500mA"`` → the 300 mV part);
    - a leading ``±`` is stripped (tolerances are magnitudes);
    - an unrecognized unit returns ``None`` (never guess);
    - a bare number parses as dimensionless (``unit == ""``).
    """
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return Quantity(float(text), "")
    if not isinstance(text, str):
        return None
    s = text.split("@")[0].strip().lstrip("±").strip()
    m = _QTY_RE.match(s)
    if not m:
        return None
    value = float(m.group(1))
    resolved = _resolve_unit(m.group(2))
    if resolved is None:
        return None
    canon, scale = resolved
    return Quantity(tidy(value * scale), canon)


def parse_range(text: Any) -> Optional[tuple[Quantity, Quantity]]:
    """Parse a DigiKey-style range ``"4V ~ 36V"`` / ``"-40°C ~ 125°C"``."""
    if not isinstance(text, str) or "~" not in text:
        return None
    lo_s, _, hi_s = text.partition("~")
    lo, hi = parse_quantity(lo_s), parse_quantity(hi_s)
    if lo is not None and hi is not None and not lo.unit:
        lo = parse_quantity(lo_s + hi_s.strip().lstrip("±+-0123456789. "))   # "0.6 ~ 5.5V"
    if lo is None or hi is None:
        return None
    return (lo, hi)


def _same(a: float, b: float) -> bool:
    """Equal but for float rounding (3300 mV is 3.3000000000000003 V). The
    slack is relative only: an absolute one accepted 100 pF for 1 nF."""
    return math.isclose(a, b, rel_tol=1e-9)


def _le(a: float, b: float) -> bool:
    """``a <= b``, forgiving float rounding."""
    return a <= b or _same(a, b)


def refuse_unknown_keys(d: dict, what: str, known: tuple[str, ...]) -> None:
    """A misspelt or unsupported key of a caller's dict is an error, not dropped."""
    unknown = sorted(str(k) for k in d if k not in known)
    if unknown:
        msg = f"{what} has unknown key(s) {', '.join(unknown)} (known: {', '.join(known)})"
        raise ValueError(msg)


def difference(a: float, b: float) -> float:
    """``a - b`` without float rounding. That is as large as ``a`` and ``b`` make
    it, so it can show in a small difference: 3.3001 and 3.2999 are equally far
    from 3.3, and one of them ranked before price (#582)."""
    size = max(abs(a), abs(b))
    if not size or math.isinf(size):
        return a - b
    return round(a - b, 11 - math.floor(math.log10(size)))


def same_quantity(a: Quantity | tuple, b: Quantity | tuple) -> bool:
    """Are two quantities, or two ``(lo, hi)`` spans, the same value and unit?"""
    pa, pb = (q if isinstance(q, tuple) else (q,) for q in (a, b))
    return len(pa) == len(pb) and all(
        x.unit == y.unit and _same(x.value, y.value) for x, y in zip(pa, pb, strict=True))
