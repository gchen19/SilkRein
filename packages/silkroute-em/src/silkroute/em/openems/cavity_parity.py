"""Name a plane-pair cavity's peaks by their mirror symmetry (#523).

A rectangular plane pair's mode ``(m, n)`` has the shape
``cos(m·π·x/Lx)·cos(n·π·y/Ly)``. Mirrored about the plate's centre line in x
it changes sign by ``(-1)^m``, and in y by ``(-1)^n``. So the voltage across
the gap at a point P, at its x-mirror, its y-mirror and its xy-mirror, summed
with the four sign patterns, splits the response into four classes, each of
which holds only the modes of one parity: ``"-+"`` (m odd, n even) holds
(1,0), ``"+-"`` holds (0,1), ``"--"`` holds (1,1) and ``"++"`` holds (2,0).
The (1,1) and (2,0) modes of the 50 x 30 mm fixture, ~80 MHz apart, land in
different classes, so which peak is which no longer depends on resolving
them from each other or on which one is nearer its closed-form value.

The second thing this module handles is the window. The cavity is lossless
except for its port, so its modes still ring when the run ends, and the
transform of a truncated ring has sidelobes ``~1/T`` apart around each mode.
On the 150k-step gate (T = 19.5 ns) those sidelobes are the "unpredicted"
peaks of #523: 2.338 GHz is a sidelobe of the (0,1) at 2.415 GHz, and
2.767 GHz, which the nearest-peak match took for the (1,1), is a sidelobe of
the (1,1) at 2.839 GHz. :func:`damped_spectrum` evaluates the transform at
``s = σ + j·2πf`` instead of on the jω axis, which is the same response
seen a distance σ off the axis: each pole becomes a peak of half-width
``σ/2π`` at its own frequency, and the cut-off ring is weighted down by
``exp(-σT)``. With ``σ = 3/T`` the sidelobes drop below a tenth of their
mode on the fixture and the peaks stay where they were.

Pure math: everything here takes arrays, so it is tested without a solver.
:func:`~silkroute.em.openems.cavity.run_cavity_point` wires it to a solve.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

__all__ = [
    "PARITY_CLASSES",
    "ParityInputError",
    "assign_modes_by_parity",
    "damped_spectrum",
    "mirror_points",
    "mode_parity",
    "parity_class_peaks",
    "parity_class_spectra",
]

#: Class key -> (sign under the x mirror, sign under the y mirror).
PARITY_CLASSES: dict[str, tuple[int, int]] = {
    "++": (1, 1), "-+": (-1, 1), "+-": (1, -1), "--": (-1, -1),
}

#: Default damping, in units of 1/T: the cut-off ring is weighted by e^-3
#: (5 %), the peaks are 3/(2πT) wide (24 MHz half-width at the 150k gate).
DEFAULT_SIGMA_T = 3.0

#: A class's next-strongest peak must stay below this fraction of the
#: weakest peak matched in it. Measured on the fixture with σT = 3: at most
#: 0.13 at 150k steps and 0.04 at 450k.
DEFAULT_RIVAL_FRAC = 0.4


_INPUT_ERRORS = {
    "record": "t_s and x need the same length, at least 2",
    "points": "need the voltage at exactly four mirror points",
}


class ParityInputError(ValueError):
    """Arrays this module cannot read as one probe record or one probe set."""

    def __init__(self, kind: str) -> None:
        super().__init__(f"cavity parity: {_INPUT_ERRORS[kind]}")


def mode_parity(m: int, n: int) -> str:
    """The class key of mode ``(m, n)``: ``"-"`` where the index is odd."""
    return ("-" if m % 2 else "+") + ("-" if n % 2 else "+")


def mirror_points(at_mm: Sequence[float],
                  plate_mm: Sequence[float]) -> list[tuple[float, float]]:
    """``[P, P mirrored in x, P mirrored in y, P mirrored in both]``.

    ``plate_mm`` is the plate rectangle ``(x0, y0, x1, y1)``; the mirrors are
    about its centre lines. The order is the one
    :func:`parity_class_spectra` expects.
    """
    x, y = float(at_mm[0]), float(at_mm[1])
    x0, y0, x1, y1 = (float(v) for v in plate_mm)
    xm, ym = x0 + x1 - x, y0 + y1 - y
    return [(x, y), (xm, y), (x, ym), (xm, ym)]


def damped_spectrum(t_s: Sequence[float], x: Sequence[float],
                    freq_hz: Sequence[float], *,
                    sigma_per_s: float = 0.0) -> np.ndarray:
    """``X(s) = Σ x(t)·e^(-s·t)·Δt`` at ``s = σ + j·2πf`` for each ``f``.

    ``sigma_per_s = 0`` is the plain transform of the record. A ratio of two
    such spectra of one run (U/I) is the run's impedance at ``s``: the poles
    of a passive cavity sit just left of the jω axis, so a small σ leaves
    their frequencies alone and removes the sidelobes of a record cut off
    while it still rings.
    """
    t = np.asarray(t_s, dtype=float)
    v = np.asarray(x, dtype=float)
    f = np.asarray(freq_hz, dtype=float)
    if t.shape != v.shape or t.size < 2:
        raise ParityInputError("record")
    dt = float(np.mean(np.diff(t)))
    weights = v * np.exp(-sigma_per_s * t) * dt
    return np.exp(-2j * np.pi * np.outer(f, t)) @ weights


def parity_class_spectra(u_at_points: Sequence[np.ndarray],
                         i_port: np.ndarray) -> dict[str, np.ndarray]:
    """The transfer impedance of each parity class, ``{key: complex array}``.

    ``u_at_points`` are the gap-voltage spectra at the four points of
    :func:`mirror_points` (P, x-mirror, y-mirror, xy-mirror); ``i_port`` is
    the driven port's current spectrum. Class ``(sx, sy)`` is
    ``(U_P + sx·U_x + sy·U_y + sx·sy·U_xy) / 4 / I``: a mode of the other
    parities adds to it with signs that cancel.
    """
    if len(u_at_points) != 4:
        raise ParityInputError("points")
    u_p, u_x, u_y, u_xy = (np.asarray(u) for u in u_at_points)
    i = np.asarray(i_port)
    return {key: (u_p + sx * u_x + sy * u_y + sx * sy * u_xy) / 4.0 / i
            for key, (sx, sy) in PARITY_CLASSES.items()}


def parity_class_peaks(freq_hz: Sequence[float],
                       class_z: Mapping[str, np.ndarray], *,
                       n_peaks: int = 3,
                       f_lo_hz: float | None = None,
                       f_hi_hz: float | None = None,
                       min_sep_frac: float = 0.02) -> dict[str, list[dict]]:
    """The strongest ``|Z|`` peaks of each class, strongest first.

    Each list holds up to ``n_peaks`` entries ``{"f_hz", "z_ohm"}`` (the
    peak-finder of :func:`~silkroute.em.openems.cavity.cavity_z_peaks`, band
    and separation rules included), ordered by ``z_ohm`` descending so the
    first is the class's mode and the rest are its rivals.
    """
    from .cavity import cavity_z_peaks

    out: dict[str, list[dict]] = {}
    for key, z_raw in class_z.items():
        z = np.asarray(z_raw)
        peaks = cavity_z_peaks(freq_hz, np.real(z), np.imag(z),
                               n_peaks=n_peaks, min_sep_frac=min_sep_frac,
                               f_lo_hz=f_lo_hz, f_hi_hz=f_hi_hz)
        out[key] = sorted(peaks, key=lambda p: -p["z_ohm"])
    return out


def _pair_class(peaks: list[dict], modes: list[dict]) -> tuple[list, float | None]:
    """The class's ``len(modes)`` strongest peaks paired with its modes in
    frequency order, and the rival ratio: the next peak over the weakest one
    paired (``None`` when the class has no further peak)."""
    k = len(modes)
    top = sorted(peaks[:k], key=lambda p: p["f_hz"])
    pairs = [(md, top[j] if j < len(top) else None)
             for j, md in enumerate(sorted(modes, key=lambda md: md["f_hz"]))]
    rival = None
    if len(peaks) > k and top:
        weakest = min(p["z_ohm"] for p in top)
        rival = peaks[k]["z_ohm"] / weakest if weakest > 0 else float("inf")
    return pairs, rival


def assign_modes_by_parity(class_peaks: Mapping[str, Sequence[dict]],
                           expected_modes: Sequence[dict], *,
                           within_pct: float,
                           n_check: int | None = None,
                           rival_frac: float = DEFAULT_RIVAL_FRAC) -> dict:
    """Match each closed-form mode to a peak of its own parity class.

    ``class_peaks`` is :func:`parity_class_peaks`'s output; ``expected_modes``
    the ``cavity_modes`` table (``[{"m", "n", "f_hz"}]``), of which the first
    ``n_check`` (default all) are checked. The assignment is one-to-one by
    construction: a class holding k checked modes gives them its k strongest
    peaks, in frequency order, and no peak serves two classes. A mode passes
    when

    * its peak is within ``within_pct`` of the closed form,
    * the class's next-strongest peak is below ``rival_frac`` of the weakest
      peak the class matched (``rival_ratio``) — so no unpredicted peak of
      that parity competes with the one taken, and
    * the measured modes come in the closed form's frequency order
      (``order_ok``) — (1,1) below (2,0) — so two modes whose values were
      exchanged fail even when each lands within ``within_pct`` of the other.

    Returns ``{"modes": [{m, n, parity, f_expected_hz, f_measured_hz,
    z_ohm, err_pct, rival_ratio, pass}], "order_ok", "all_pass",
    "n_checked", "within_pct", "rival_frac"}``.
    """
    modes = list(expected_modes)
    n = len(modes) if n_check is None else min(n_check, len(modes))
    checked = modes[:n]
    by_class: dict[str, list[dict]] = {}
    for md in checked:
        by_class.setdefault(mode_parity(int(md["m"]), int(md["n"])), []).append(md)

    found: dict[tuple, dict] = {}
    for key, cls_modes in by_class.items():
        pairs, rival = _pair_class(list(class_peaks.get(key) or []), cls_modes)
        for md, pk in pairs:
            f_exp = float(md["f_hz"])
            row = {"m": md.get("m"), "n": md.get("n"), "parity": key,
                   "f_expected_hz": f_exp, "f_measured_hz": None,
                   "z_ohm": None, "err_pct": None,
                   "rival_ratio": None if rival is None else round(rival, 4),
                   "pass": False}
            if pk is not None:
                err = abs(pk["f_hz"] - f_exp) / f_exp * 100.0
                row.update(f_measured_hz=float(pk["f_hz"]), z_ohm=pk["z_ohm"],
                           err_pct=round(err, 3),
                           **{"pass": (err <= within_pct
                                       and (rival is None or rival < rival_frac))})
            found[(md.get("m"), md.get("n"))] = row
    rows = [found[(md.get("m"), md.get("n"))] for md in checked]
    order_ok = _order_ok(rows)
    return {"modes": rows, "order_ok": order_ok,
            "all_pass": bool(rows) and order_ok and all(r["pass"] for r in rows),
            "n_checked": n, "within_pct": within_pct, "rival_frac": rival_frac}


def _order_ok(rows: list[dict]) -> bool:
    """Whether every pair of modes the closed form puts in a strict order is
    measured in that order (a mode with no peak fails its own row instead)."""
    have = [r for r in rows if r["f_measured_hz"] is not None]
    for a in have:
        for b in have:
            if (a["f_expected_hz"] < b["f_expected_hz"]
                    and not a["f_measured_hz"] < b["f_measured_hz"]):
                return False
    return True
