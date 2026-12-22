"""E-series preferred values, snapping, and engineering-notation value formatting.

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

import math

# --- E-series preferred values ----------------------------------------------

# E12/E24 are the historic rounded series (they deviate from the pure
# geometric progression); E48/E96 match round(10^(k/N), 3 sig figs).
_E12 = (1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2)
_E24 = (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
        3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1)


def _geometric_series(n: int) -> tuple:
    return tuple(float(f"{10.0 ** (k / n):.3g}") for k in range(n))


_SERIES = {
    "E12": _E12,
    "E24": _E24,
    "E48": _geometric_series(48),
    "E96": _geometric_series(96),
}


def e_series_values(series: str) -> tuple:
    """The per-decade mantissas of an E-series (``"E12"|"E24"|"E48"|"E96"``)."""
    try:
        return _SERIES[series.upper()]
    except KeyError:
        raise ValueError(
            f"unknown E-series {series!r}; expected one of {sorted(_SERIES)}"
        ) from None


def snap_e_series(value: float, series: str = "E24") -> float:
    """Snap ``value`` to the nearest E-series preferred value.

    Nearest is geometric (minimum |log ratio|), which is how tolerance bands
    are laid out. Returns the snapped value in the same unit.
    """
    if value <= 0 or not math.isfinite(value):
        raise ValueError(f"cannot snap non-positive value {value!r}")
    mantissas = e_series_values(series)
    exp = math.floor(math.log10(value))
    best, best_err = None, None
    # Consider the neighbouring decades so 9.76 can snap up to 10.
    for e in (exp - 1, exp, exp + 1):
        for m in mantissas:
            cand = m * 10.0 ** e
            err = abs(math.log(value / cand))
            if best_err is None or err < best_err:
                best, best_err = cand, err
    # Round away float dust (1.5000000000000002e-08 → 1.5e-08).
    return float(f"{best:.3g}")


# --- value formatting ---------------------------------------------------------

_PREFIXES = (
    (1e12, "T"), (1e9, "G"), (1e6, "Meg"), (1e3, "k"),
    (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p"),
)


def format_value(value: float, unit: str = "") -> str:
    """Format a component value as a SPICE-safe engineering string.

    ``1.59e-08`` (F) → ``"15.9n"``. Mega is spelled ``Meg`` because SPICE
    reads a bare ``M`` suffix as milli.
    """
    if value == 0:
        return "0"
    for scale, prefix in _PREFIXES:
        if abs(value) >= scale * 0.9999:
            return f"{value / scale:.3g}{prefix}{unit}"
    return f"{value:.3g}{unit}"
