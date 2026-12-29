"""0402 RF inductors and capacitors a matching network is built from: what a part
number says, and what a catalogue row says.

A matching network needs more than a value. The part's family sets its loss and
self-resonance, its tolerance sets how many boards pass, and both are in the
part number. :data:`SERIES` holds the series that are decoded; any other part is
read from the figures its listing carries (:func:`listed_figures`).
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

__all__ = ["SERIES", "RfSeries", "Tolerance", "decode_mpn", "listed_figures", "series_row",
           "si_value"]


class Tolerance(NamedTuple):
    """The larger of a share of the value and a fixed amount (F or H)."""
    pct: float
    abs_si: float

    def text(self, kind: str) -> str:
        if self.abs_si:
            scale, unit = (1e12, "pF") if kind == "C" else (1e9, "nH")
            return f"±{self.abs_si * scale:g} {unit}"
        return f"±{self.pct:g} %"


@dataclass(frozen=True)
class RfSeries:
    """One maker's series. ``prefix`` is also the search word: a catalogue
    answers it with the whole series."""
    prefix: str
    maker: str
    kind: str              # L | C
    family: str            # wire-wound | multilayer | high-Q C0G
    package: str = "0402"


SERIES = (
    RfSeries("LQW15AN", "Murata", "L", "wire-wound"),
    RfSeries("LQG15HS", "Murata", "L", "multilayer"),
    RfSeries("GJM1555C1H", "Murata", "C", "high-Q C0G"),
)

#: Murata's tolerance letters. Inductors and capacitors differ in what C and D mean.
_L_TOLERANCE = {"W": (0.0, 0.05e-9), "B": (0.0, 0.1e-9), "C": (0.0, 0.2e-9),
                "S": (0.0, 0.3e-9), "D": (0.0, 0.5e-9), "G": (2.0, 0.0), "H": (3.0, 0.0),
                "J": (5.0, 0.0), "K": (10.0, 0.0)}
_C_TOLERANCE = {"W": (0.0, 0.05e-12), "B": (0.0, 0.1e-12), "C": (0.0, 0.25e-12),
                "D": (0.0, 0.5e-12), "F": (1.0, 0.0), "G": (2.0, 0.0), "J": (5.0, 0.0),
                "K": (10.0, 0.0)}
#: 3N0 = 3.0 nH, 12N = 12 nH, R10 = 100 nH; R50 = 0.50 pF, 1R0 = 1.0 pF, 120 = 12 pF.
_L_CODE = re.compile(r"(?P<whole>\d*)N(?P<frac>\d*)|R(?P<tenths>\d\d)")
_C_CODE = re.compile(r"R(?P<hundredths>\d\d)|(?P<whole>\d)R(?P<frac>\d)|(?P<two>\d\d)(?P<zeros>\d)")
_CODE_LENGTH = 3


def _inductance_nh(code: str) -> float | None:
    m = _L_CODE.fullmatch(code)
    if m is None:
        return None
    if m["tenths"]:
        return float(m["tenths"]) * 10.0
    return float(f"{m['whole'] or 0}.{m['frac'] or 0}") or None


def _capacitance_pf(code: str) -> float | None:
    m = _C_CODE.fullmatch(code)
    if m is None:
        return None
    if m["hundredths"]:
        return float(m["hundredths"]) / 100.0 or None
    if m["two"]:
        return float(m["two"]) * 10.0 ** int(m["zeros"]) or None
    return float(f"{m['whole']}.{m['frac']}") or None


def decode_mpn(mpn: str) -> dict | None:
    """``{mpn, series, manufacturer, kind, family, package, value_si, tolerance}``
    for a part number of :data:`SERIES`, else ``None``."""
    text = str(mpn).strip().upper()
    s = next((s for s in SERIES if text.startswith(s.prefix)), None)
    if s is None:
        return None
    rest = text[len(s.prefix):]
    code, letter = rest[:_CODE_LENGTH], rest[_CODE_LENGTH:_CODE_LENGTH + 1]
    is_c = s.kind == "C"
    value = _capacitance_pf(code) if is_c else _inductance_nh(code)
    tol = (_C_TOLERANCE if is_c else _L_TOLERANCE).get(letter)
    if value is None or tol is None:
        return None
    return {"mpn": text, "series": s.prefix, "manufacturer": s.maker, "kind": s.kind,
            "family": s.family, "package": s.package,
            "value_si": float(f"{value:.6g}e{-12 if is_c else -9}"), "tolerance": Tolerance(*tol)}


# ---------------------------------------------------------------------------
# what a listing says
# ---------------------------------------------------------------------------

_PREFIX = {"": 1.0, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3,
           "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
_QUANTITY = r"(?P<num>\d+(?:\.\d+)?)\s*(?P<prefix>[pnuµμmkKMG]?)\s*(?P<unit>{unit})(?![A-Za-z])"
_Q_AT = re.compile(r"(?P<q>\d+(?:\.\d+)?)\s*@\s*(?P<f>.+)")
_PERCENT = re.compile(r"±?\s*(?P<pct>\d+(?:\.\d+)?)\s*%")


def si_value(text: object, unit: str) -> float | None:
    """The first ``<number><prefix><unit>`` in ``text``, in SI: ``("3.3 nH", "H")``."""
    m = re.search(_QUANTITY.format(unit=unit), str(text))
    if m is None:
        return None
    return float(f"{float(m['num']) * _PREFIX[m['prefix']]:.6g}")


def _tolerance(text: object, kind: str) -> Tolerance | None:
    m = _PERCENT.search(str(text))
    if m:
        return Tolerance(float(m["pct"]), 0.0)
    fixed = si_value(text, "F" if kind == "C" else "H")
    return Tolerance(0.0, fixed) if fixed else None


def listed_figures(parameters: Mapping[str, object], description: str = "") -> dict:
    """The figures of an inductor or capacitor in a distributor's parameter table
    (JLCPCB's and DigiKey's names both), the description filling a missing value:
    ``{kind, value_si, tolerance, q, q_hz, srf_hz, dcr_ohm}``, absent ones ``None``."""
    by = {re.sub(r"[^a-z]", "", str(k).lower()): v for k, v in parameters.items()}
    found = [(k, v) for k, v in (
        ("L", si_value(by.get("inductance", ""), "H") or si_value(description, "H")),
        ("C", si_value(by.get("capacitance", ""), "F") or si_value(description, "F"))) if v]
    # A name or description with both is a filter or a kit, not one element.
    kind, value = found[0] if len(found) == 1 else (None, None)
    q_at = _Q_AT.search(str(by.get("qfrequency") or by.get("qfreq") or ""))
    q_hz = si_value(q_at["f"], "Hz") if q_at else None
    return {
        "kind": kind, "value_si": value,
        "tolerance": _tolerance(by.get("tolerance", ""), kind) if kind else None,
        "q": float(q_at["q"]) if q_at and q_hz else None, "q_hz": q_hz,
        "srf_hz": si_value(by.get("frequencyselfresonant", ""), "Hz"),
        "dcr_ohm": si_value(by.get("dcresistancedcr", ""), "Ω|[Oo]hms?"),
    }


def series_row(mpn: str, figures: Mapping) -> dict | None:
    """:func:`decode_mpn` with the listing's own figures beside it, or ``None``
    when the part is not of a known series or the listing states another value:
    then one of the two is wrong, and neither is used."""
    part = decode_mpn(mpn)
    stated = figures.get("value_si")
    if part is None or (stated and (figures["kind"] != part["kind"]
                                    or abs(stated / part["value_si"] - 1.0) > 0.01)):
        return None
    return {**part, **{k: figures.get(k) for k in ("q", "q_hz", "srf_hz", "dcr_ohm")}}
