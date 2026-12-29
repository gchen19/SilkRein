"""How much band an inverted-F in a strip of board holds, before one is drawn (#1085).

The textbook bound (Chu) asks how large a sphere holds the antenna. On a small board the
ground radiates, so the sphere holds the whole board and the bound is far too kind; round the
antenna alone it is far too strict. So this is measured instead: the starter inverted-F solved
with EMerge on boards of many shapes, and of each the widest band it would hold once its tap is
right (:func:`held`), alone and behind three ideal parts that add one more resonance.

It follows three lengths over the wavelength: the ground's length, its width, the strip's depth.
The ground is itself a resonator, so no simple law fits; :func:`strip_band` interpolates between
the solved boards (kriging, in the logarithms of the lengths). The error on boards left out of
it, and on inverted-Fs that openEMS tuned, is in the data file and in every answer.
``scripts/antenna_strip_study.py`` makes the data again.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["Kriging", "band_error", "bandwidth_match", "held", "in_wavelengths", "strip_band"]

_C_MM = 299_792_458e3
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


class Kriging:
    """Columns of ``y`` between solved points ``x``: a plane, and what the points miss it by,
    carried over ``scale``. ``flat`` holds the plane level where few points would tilt it. Beyond
    the points it goes no further than their edge."""

    def __init__(self, x: np.ndarray, y: np.ndarray, scale: Any, flat: float = 0.0,
                 noise: float = 0.2):
        self.x, self.scale, self.middle = x, np.asarray(scale, float), x.mean(axis=0)
        inv = np.linalg.inv(self._near(x) + noise ** 2 * np.eye(len(x)))
        h = self._plane(x)
        level = np.diag([1e-6] + [flat + 1e-6] * x.shape[1])
        self.plane = np.linalg.solve(h.T @ inv @ h + level, h.T @ inv @ y)
        self.weight = inv @ (y - h @ self.plane)

    def _plane(self, x: np.ndarray) -> np.ndarray:
        return np.hstack([np.ones((len(x), 1)), x - self.middle])

    def _near(self, x: np.ndarray) -> np.ndarray:
        d = (x[:, None] - self.x[None]) / self.scale
        return np.exp(-0.5 * (d ** 2).sum(axis=2))

    def __call__(self, x: np.ndarray) -> np.ndarray:
        x = np.clip(x, self.x.min(axis=0), self.x.max(axis=0))
        return self._plane(x) @ self.plane + self._near(x) @ self.weight

    def distance(self, x: np.ndarray) -> float:
        """From one point to the nearest solved one, in ``scale``s."""
        return float(np.sqrt((((x - self.x) / self.scale) ** 2).sum(axis=1)).min())


def in_wavelengths(ground_mm: list, depth_mm: float, f_hz: float) -> np.ndarray:
    """``ln`` of ground length, ground width and strip depth over the wavelength, as one row."""
    return np.log(np.array([[*ground_mm, depth_mm]]) * f_hz / _C_MM)


@lru_cache(maxsize=1)
def _doc() -> dict[str, Any]:
    return json.loads(_DATA.read_text())


@lru_cache(maxsize=1)
def _solved() -> Kriging:
    points = np.array(_doc()["points"])
    return Kriging(points[:, :3], points[:, 3:], _doc()["scale"], _doc()["flat"])


def strip_band(ground_mm: list, depth_mm: float, f_hz: float, bar_db: float) -> dict[str, Any]:
    """The fractional band an inverted-F holds at ``bar_db`` on a ground ``[length, width]``
    (away from the strip, along it): ``alone`` and ``with_parts``, ``error_factor`` for both, and
    ``inside``: whether a solved board is as near as they are to one another."""
    doc, at, solved = _doc(), in_wavelengths(ground_mm, depth_mm, f_hz), _solved()
    ten, ten_parts, six, six_parts = solved(at)[0]
    # between and beyond the two bars solved, as one resonance would go
    ten_, six_, here = (math.log(bandwidth_match(1.0, b)) for b in (-10.0, -6.0, bar_db))
    t = (here - ten_) / (six_ - ten_)
    alone, parts = (math.exp(a + t * (b - a)) for a, b in ((ten, six), (ten_parts, six_parts)))
    return {"alone": alone, "with_parts": max(alone, parts),
            "error_factor": max(doc[k]["p90"] for k in ("left_out_factor",
                                                        "openems_boards_factor")),
            "inside": solved.distance(at) <= doc["reach"]}


def band_error() -> dict[str, Any]:
    """How far it was off, as factors on the bandwidth: on boards left out, and on openEMS's."""
    doc = _doc()
    return {k: doc[k] for k in ("boards", "left_out_factor", "openems_boards_factor")}
