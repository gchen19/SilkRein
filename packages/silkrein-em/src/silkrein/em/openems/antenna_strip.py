"""How much band an inverted-F in a strip of board holds, before one is drawn (#1085).

The textbook bound (Chu) asks how large a sphere holds the antenna. On a small board the
ground radiates, so the sphere holds the whole board and the bound is far too kind; round the
antenna alone it is far too strict. So this is measured instead: inverted-Fs tuned with EMerge and
openEMS on boards of many shapes, and of each the widest band it would hold once its tap is
right (:func:`held`), alone and behind three ideal parts that add one more resonance.

:func:`strip_band` gives the average of those boards and how far single ones lay from it. It does
not follow the size of the ground or the strip: laws fitted to them did not foretell a board left
out surely better than the average did. The figures are in the data file;
``scripts/antenna_strip_study.py`` makes them again.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["band_error", "bandwidth_match", "held", "in_wavelengths", "strip_band"]

_C_MM = 299_792_458e3
#: The bars the boards were read at, in dB: the error is known between them only.
BARS = (-10.0, -6.0)
_DATA = Path(__file__).resolve().parents[1] / "footprints" / "data" / "antenna_strip_band.json"


def bandwidth_match(q: float, s11_max_db: float) -> float:
    """The widest fractional band in which one resonance of quality ``q`` holds the bar, its
    match chosen for it (Lopez): ``tan`` is ``sinh`` of ``ln 1/|S11|`` over 1."""
    return 1.0 / (q * math.sinh(-math.log(10) * s11_max_db / 20))


def held(f: np.ndarray, z: np.ndarray, bar_db: float) -> dict[str, float]:
    """The widest band round its own dip in which the load ``z(f)`` holds ``bar_db``, as a
    fraction: ``alone``, with its impedance level free, as the tap sets it, and ``with_parts``,
    a lossless reactance in series and one LC, in series or across it, on top. Neither is more
    than the sweep holds: ``cut`` says that the wider band ran into its end."""
    k = int(np.argmin(np.abs((z - 50) / (z + 50))))
    f0, bar = float(f[k]), 10 ** (bar_db / 20)
    r0, bend = float(z[k].real), f / f0 - f0 / f
    refs = r0 * np.geomspace(0.25, 4.0, 45)[:, None]

    def widest(load: np.ndarray) -> tuple[float, bool]:
        ok = np.abs((load[None] - refs) / (load[None] + refs)) <= bar
        best = 0.0, False
        for row in ok[ok[:, k]]:
            out = np.flatnonzero(~row)
            lo, hi = out[out < k].max(initial=-1) + 1, out[out > k].min(initial=len(f)) - 1
            best = max(best, (float(f[hi] - f[lo]) / f0, bool(lo == 0 or hi == len(f) - 1)))
        return best

    alone = parts = widest(z)
    for off in np.linspace(-1.0, 1.0, 17):
        x = off * r0 - float(z[k].imag)
        load = z + 1j * (x * f / f0 if x > 0 else x * f0 / f)
        parts = max(parts, widest(load))
        for slope in np.geomspace(0.3, 12.0, 9):
            parts = max(parts, widest(load + 1j * slope * r0 * bend),
                        widest(1 / (1 / load + 1j * slope / r0 * bend)))
    return {"at_hz": f0, "alone": alone[0], "with_parts": parts[0], "cut": parts[1]}


def in_wavelengths(ground_mm: list, depth_mm: float, f_hz: float) -> np.ndarray:
    """``ln`` of ground length, ground width and strip depth over the wavelength, as one row."""
    return np.log(np.array([[*ground_mm, depth_mm]]) * f_hz / _C_MM)


@lru_cache(maxsize=1)
def _doc() -> dict[str, Any]:
    return json.loads(_DATA.read_text())


def strip_band(ground_mm: list, depth_mm: float, f_hz: float, bar_db: float) -> dict[str, Any]:
    """The fractional band an inverted-F holds at ``bar_db`` on a small board, the average of the
    solved ones: ``alone`` and ``with_parts``; ``error_factor`` for each, which nine in ten boards
    lay within; ``bar_db``, the bar these are for: the nearest solved one where that asked lies
    beyond the two, since the boards were not tuned for it; and ``inside``: whether a ground
    ``[length, width]`` (away from the strip, along it) and a strip like these were among them,
    counted in wavelengths."""
    doc, at = _doc(), in_wavelengths(ground_mm, depth_mm, f_hz)[0]
    points = np.array(doc["points"])
    ten, ten_parts, six, six_parts = points[:, 3:].mean(axis=0)
    bar_db = min(max(bar_db, BARS[0]), BARS[1])
    # between the two bars solved, as one resonance would go
    ten_, six_, here = (math.log(bandwidth_match(1.0, b)) for b in (*BARS, bar_db))
    t = (here - ten_) / (six_ - ten_)
    alone, parts = (math.exp(a + t * (b - a)) for a, b in ((ten, six), (ten_parts, six_parts)))
    lo, hi = points[:, :3].min(axis=0), points[:, :3].max(axis=0)
    return {"alone": alone, "with_parts": max(alone, parts), "bar_db": bar_db,
            "error_factor": {k: doc["left_out_factor"][k]["p90"] for k in ("alone", "with_parts")},
            "inside": bool(((lo <= at) & (at <= hi)).all())}


def band_error() -> dict[str, Any]:
    """How far the average of the others was off for each board, as factors on the bandwidth,
    and what that does not count: the boards no match brings to -10 dB, and those that held the
    bar with parts to an end of their sweep, whose band is a lower bound."""
    doc = _doc()
    return {k: doc[k] for k in ("boards", "left_out_factor", "unmatched_left_out", "cut_boards")}
