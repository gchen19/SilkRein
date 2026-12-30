"""What matching parts make of a solved or measured antenna impedance (#1085, #1086).

One call round :mod:`.match_tuner` for the callers that have a ``Z(f)`` and want to know what
the antenna is worth behind real 0402 parts: the network, the power it delivers at the worst
point of the bands, |S11| there, and what the parts burn.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from .ifa_real_part import parasitics_for_stack
from .match_tuner import (
    LAYOUTS,
    Rig,
    antenna_q,
    band_grid,
    bode_fano_s11_db,
    catalog_parts,
    evaluate,
    pad_capacitance_pf,
    search,
)

__all__ = ["match_reading", "matching_rig", "q_and_limit"]

#: Under this a slope of Z is two resonances in one band, not the Q of one.
_LEAST_Q = 3.0


def matching_rig(h_mm: float, eps_r: float) -> Rig:
    """0402 parts on this laminate, over the ground of its other side."""
    return Rig(pad_pf=pad_capacitance_pf(h_mm, eps_r),
               via_nh=max(parasitics_for_stack(h_mm, eps_r)["via_nh"], 0.0))


def match_reading(f: np.ndarray, z: np.ndarray, bands: list, rig: Rig,
                  bars: list[float] | None = None, *, layout: str = "pi",
                  shifts: tuple[float, ...] = ()) -> dict[str, Any]:
    """``{parts, delivered_worst_db, delivered_mean_pct, s11_worst_db, s11_by_band_db,
    loss_worst_db}`` of the network of ``layout`` that delivers most at the worst point of ``bands``
    (``[[lo, hi], ...]``, Hz). ``parts`` runs from the radio to the antenna, ``0R`` and
    ``DNP`` for a slot not needed.

    With ``bars``, |S11| in dB a band, a network that holds them all comes before one that
    delivers a little more and does not. ``shifts`` adds ``shifted_s11_by_band_db``: the same
    parts with the antenna that much higher in frequency (0.02 is 2 %)."""
    grid = band_grid(bands)
    if grid.min() < f[0] or grid.max() > f[-1]:
        msg = f"the sweep, {f[0] / 1e6:.0f}-{f[-1] / 1e6:.0f} MHz, does not reach every band"
        raise ValueError(msg)

    def antenna(shift: float = 0.0) -> np.ndarray:
        at = grid / (1 + shift)
        return np.interp(at, f, z.real) + 1j * np.interp(at, f, z.imag)

    def by_band(got: dict) -> list[float]:
        return [round(float(np.max(got["s11_db"][(grid >= lo) & (grid <= hi)])), 2)
                for lo, hi in bands]
    za = antenna()
    parts, _notes = catalog_parts([hi for _lo, hi in bands], rig)

    def networks(keep: int) -> list[dict]:
        return search(grid, za, LAYOUTS[layout], parts, rig, keep_per_arrangement=keep)[0]

    def holds(net: dict) -> bool:
        at = by_band(evaluate(grid, za, net["slots"], net["parts"], rig))
        return all(v <= bar for v, bar in zip(at, bars, strict=True))
    found = networks(12 if bars else 1)
    best = found[0]
    if bars:                             # the few that deliver most, then every one there is
        best = next(filter(holds, found), None) or next(filter(holds, networks(10 ** 9)), best)
    got = evaluate(grid, za, best["slots"], best["parts"], rig)
    more = {} if not shifts else {"shifted_s11_by_band_db": [
        by_band(evaluate(grid, antenna(d), best["slots"], best["parts"], rig)) for d in shifts]}
    return {"parts": [{"slot": s, "part": p.label} for s, p in
                      zip(best["slots"], best["parts"], strict=True)],
            "delivered_worst_db": round(float(np.min(got["delivered_db"])), 2),
            "delivered_mean_pct": round(100 * float(np.mean(10 ** (got["delivered_db"] / 10))), 1),
            "s11_worst_db": round(float(np.max(got["s11_db"])), 2),
            "s11_by_band_db": by_band(got),
            "loss_worst_db": round(float(np.max(np.abs(got["loss_db"]))), 2), **more}


def q_and_limit(f: np.ndarray, z: np.ndarray, band: list) -> dict[str, float | None]:
    """The antenna's Q at the band's middle and the best |S11| any lossless network could
    hold over the band with it (Bode and Fano). Both speak of one resonance: ``None`` where
    the antenna's and the board's lie together and the impedance hardly turns."""
    lo, hi = band
    mid = (lo + hi) / 2
    q = antenna_q(f, z, mid, (hi - lo) / 2)
    if not q or q < _LEAST_Q:
        return {"q": None, "s11_limit_db": None}
    return {"q": round(q, 1), "s11_limit_db": round(bode_fano_s11_db(q, (hi - lo) / mid), 1)}
