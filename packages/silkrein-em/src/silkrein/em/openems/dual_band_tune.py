"""Tune the dual-band inverted-F: five lengths, two bands, a dozen solves (#924).

**Why not one length at a time.** The long arm sets the lower band and the side-arm's
length the upper one, but how deep the upper one is depends on the side-arm's gap, width
and height, and each of those also slides it along in frequency. So the tuner moves one
length at a time only to learn what each does, then all of them together.

**What it learns.** |S11| at a fixed frequency is no straight line in a length: the
resonance slides past. Its description is one, over a useful step: each band is fitted as
``S11(f) = a + b x + r / (x - p)`` (:func:`fit_band`), and the four complex numbers of each
band are what is taken as linear in the lengths. Measured on the 30 x 50 mm board, a 0.4 mm
step of the side-arm predicted that way misses S11 by 0.09, and by 0.20 taken point by point.

**What it aims at** is more than the bars (:func:`over_goal`): ``spare_db`` under each across
the band, under it still with the antenna :data:`SHIFT` off either way, and the resonance
in its band or near its middle (:func:`dip_rooms`). Held to the bars alone it left the lower
resonance 8 % high: met on the skirt, and refused by the gate.

The figures returned are always those of a shape that was solved, never a prediction.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from .dual_band_board import Board, Shape, feed_width_mm, layout_of
from .ifa_side_arm import MIN_COPPER_GAP_MM

__all__ = [
    "DIP_OFF",
    "SHIFT",
    "Band",
    "dip_penalty",
    "dip_rooms",
    "eval_band",
    "fit_band",
    "over_goal",
    "read_band",
    "solve_points",
    "start_shape",
    "tune_dual_band",
]

#: The shape every start is scaled from: tuned on 30 x 50 mm of 1.0 mm FR4 with 8 mm of
#: strip (design/dual_band_antenna_924.md).
_REF = Shape(arm=17.587, height=6.5, tap=1.621, width=1.0,
             side_length=3.709, side_height=3.0, side_gap=0.695, side_width=3.512)
_REF_HZ, _REF_HIGH_HZ, _REF_EPS_R, _REF_EPS_EFF = 2.442e9, 5.5e9, 4.5, 1.56
#: Strip left between the arm's edge and the copper-to-board-edge clearance.
_ROOM_OVER_ARM_MM = 0.5
#: The most the start's arm is cut to fit a narrow board: under 5 % of its frequency.
_ARM_CUT_MM = 1.0
#: Between the feed line and the ground pads beside it, at the start.
_GAP_MM = MIN_COPPER_GAP_MM + 0.002
#: The lengths tuned for each band, in the order they are learnt, and the step in mm that
#: tells what each does.
#: The long arm and the tap are in the upper band's list too: at 2.4 GHz there is room to
#: spare, and at 5 GHz they are part of what the side-arm couples to. The side-arm's height
#: is not: it does what its length does.
_PROBES = {"side_length": -0.4, "side_gap": 0.4, "arm": -0.8, "side_width": 0.4, "tap": 0.6}
_OF_BAND = (("arm", "tap"), tuple(_PROBES))
#: A band this far under its goal needs none of its own lengths turned.
_EASY_DB = 1.0
_TRUST = 2.0                       # the furthest a planned step goes, in probe steps
_CANDIDATES, _ROUNDS = 2000, 12    # tried at random, then nearer and nearer the best
#: A band's resonance further off than this is moved there before anything is learnt.
_FAR = 0.04
#: What a housing, a hand or another laminate batch does to an antenna's frequency.
SHIFT = 0.02
#: How far off its band's middle a resonance may be. The gate refuses 5 %, and reads it up
#: to 1.8 % from where this solver does.
DIP_OFF, _GATE_APART = 0.03, 0.018
#: Under the bar where the goal has no other spare, so that a rounding does not decide.
_HAIR_DB = 0.05
_FIT_MARGIN = 0.03                 # the fit reads this much past each band edge


@dataclass(frozen=True)
class Band:
    lo_hz: float
    hi_hz: float
    bar_db: float

    @property
    def mid_hz(self) -> float:
        return (self.lo_hz + self.hi_hz) / 2


def _x(f: np.ndarray, band: Band) -> np.ndarray:
    """Frequency across the band's fitted span, -1 to 1."""
    half = (band.hi_hz - band.lo_hz) / 2 + _FIT_MARGIN * band.mid_hz
    return (np.asarray(f, dtype=float) - band.mid_hz) / half


def fit_band(f: np.ndarray, s: np.ndarray, band: Band) -> np.ndarray:
    """``[a, b, r, p]`` of one resonance on a sloping background, over ``band`` and a
    little more. ``p`` keeps off the real axis: a pole there is a point, not a band."""
    grid = np.linspace(-1.0, 1.0, 61)
    half = (band.hi_hz - band.lo_hz) / 2 + _FIT_MARGIN * band.mid_hz
    at = band.mid_hz + grid * half
    y = np.interp(at, f, s.real) + 1j * np.interp(at, f, s.imag)

    def miss(p: complex) -> tuple[float, np.ndarray]:
        basis = np.stack([np.ones_like(grid), grid, 1 / (grid - p)], 1).astype(complex)
        c = np.linalg.lstsq(basis, y, rcond=None)[0]
        return float(np.linalg.norm(basis @ c - y)), c

    starts = (complex(a, b) for a in np.linspace(-1.5, 1.5, 13)
              for b in np.geomspace(0.1, 3.0, 9))
    p = min(starts, key=lambda q: miss(q)[0])
    step = 0.1
    while step > 1e-4:
        near = [q for d in (1, -1, 1j, -1j)
                if 0.05 <= (q := p + step * d).imag <= 5 and abs(q.real) <= 3]
        best = min(near, key=lambda q: miss(q)[0], default=p)
        if miss(best)[0] < miss(p)[0]:
            p = best
        else:
            step /= 2
    return np.array([*miss(p)[1], p])


def eval_band(v: np.ndarray, x: np.ndarray) -> np.ndarray:
    """S11 of one or many fits (``[..., 4]``) at the positions ``x``."""
    a, b, r, p = (v[..., k, None] for k in range(4))
    return a + b * x + r / (x - p)


def read_band(f: np.ndarray, s: np.ndarray, band: Band, shift: float = 0.0) -> dict:
    """The worst |S11| of ``band`` and where, with the antenna ``shift`` higher in
    frequency (0.02 is 2 %)."""
    at = np.linspace(band.lo_hz, band.hi_hz, 141)
    y = np.interp(at / (1 + shift), f, s.real) + 1j * np.interp(at / (1 + shift), f, s.imag)
    db = 20 * np.log10(np.maximum(np.abs(y), 1e-6))
    k = int(np.argmax(db))
    return {"worst_db": round(float(db[k]), 2), "worst_at_hz": float(at[k]),
            "met": bool(db[k] <= band.bar_db),
            "covered_frac": round(float(np.mean(db <= band.bar_db)), 3)}


def _goal(band: Band, spare_db: float) -> tuple[np.ndarray, np.ndarray]:
    """``(frequencies, dB)`` to stay under: ``spare_db`` under the bar in the band, just
    under it out to where a shifted antenna brings it."""
    f = np.linspace(band.lo_hz / (1 + SHIFT), band.hi_hz / (1 - SHIFT), 61)
    inside = (f >= band.lo_hz) & (f <= band.hi_hz)
    return f, band.bar_db - np.where(inside, spare_db, _HAIR_DB)


def over_goal(f: np.ndarray, s: np.ndarray, goal: tuple[np.ndarray, np.ndarray]) -> float:
    """dB over ``goal`` at the worst point: what every step lowers."""
    at, bar = goal
    y = np.abs(np.interp(at, f, s.real) + 1j * np.interp(at, f, s.imag))
    return float(np.max(20 * np.log10(np.maximum(y, 1e-6)) - bar))


def dip_rooms(bands: list[Band]) -> list[float]:
    """How far off its band's middle each resonance may be, as a fraction, for the gate to
    pass it: the upper one, beside its main band, is right anywhere in its band."""
    high = bands[1]
    return [DIP_OFF, max(DIP_OFF, (high.hi_hz - high.lo_hz) / 2 / high.mid_hz - _GATE_APART)]


def dip_penalty(off: np.ndarray, room: float) -> np.ndarray:
    """A dB for each percent a resonance ``off`` (a fraction) is past its ``room``."""
    return 100 * (np.abs(off) - room)


def solve_points(bands: list[Band]) -> list[float]:
    """The frequencies a solve needs for a fit through both bands: each band's ends and
    middle, and a point 6 % outside it on either side."""
    out: list[float] = []
    for b, n in zip(bands, (3, 5), strict=True):
        out += [0.94 * b.lo_hz, *np.linspace(b.lo_hz, b.hi_hz, n).tolist(), 1.06 * b.hi_hz]
    return [round(v, 0) for v in out]


def start_shape(board: Board, bands: list[Band]) -> Shape:
    """The reference shape for this board and these bands. ``ValueError`` when the long arm
    does not fit the edge."""
    eps = 1 + (_REF_EPS_EFF - 1) * (board.eps_r - 1) / (_REF_EPS_R - 1)
    slow = math.sqrt(_REF_EPS_EFF / eps)
    low, high = slow * _REF_HZ / bands[0].mid_hz, slow * _REF_HIGH_HZ / bands[1].mid_hz
    height = round(min(board.depth_mm - board.edge_mm - _REF.width / 2 - _ROOM_OVER_ARM_MM,
                       1.4 * _REF.height * low), 3)
    arm = (_REF.arm + _REF.height) * low - height
    room = board.width_mm - 2 * board.edge_mm - _REF.width - 0.01
    if room < arm <= room + _ARM_CUT_MM:         # near enough: the tuner turns the rest
        arm = room
    # between its root pad and the long arm, both a trace width of copper
    floor, roof = _REF.width + 0.03, height - _REF.width / 2 - MIN_COPPER_GAP_MM - 0.03
    side_width = min(_REF.side_width, roof - floor)
    side_height = max(floor + side_width / 2, min(_REF.side_height, roof - side_width / 2))
    # clear of the feed line, which on a thick board is far wider than the tap
    gap = max(_REF.side_gap, (feed_width_mm(board) - _REF.width) / 2 + _GAP_MM)
    # what the side-arm's upright loses, its strip gains
    side = max(side_width / 2 + 0.2, (_REF.side_length + _REF.side_height) * high - side_height)
    tap = max(_REF.tap * low, (max(feed_width_mm(board), _REF.width) + _REF.width) / 2 + _GAP_MM)
    return Shape(arm=round(arm, 3), height=height, tap=round(tap, 3),
                 width=_REF.width, side_length=round(side, 3),
                 side_height=round(side_height, 3), side_gap=round(gap, 3),
                 side_width=round(side_width, 3))


def _dip_hz(f: np.ndarray, s: np.ndarray, band: Band) -> float:
    near = (f > 0.8 * band.lo_hz) & (f < 1.2 * band.hi_hz)
    return float(f[near][int(np.argmin(np.abs(s[near])))])


class _SolveFailedError(RuntimeError):
    """The solver gave no sweep for a shape."""


class _Tuner:
    def __init__(self, board: Board, bands: list[Band], solve: Callable, spare_db: float):
        self.board, self.bands, self.solve_shape = board, bands, solve
        self.rows: list[dict] = []
        self.points: list[tuple[Shape, np.ndarray]] = []
        self.keys: list[str] = []            # the lengths tried, fitting or not
        self.goals = [_goal(b, spare_db) for b in bands]
        self.rooms = dip_rooms(bands)

    def fits(self, shape: Shape) -> str | None:
        try:
            layout_of(shape, self.board, self.bands[0].mid_hz)
        except ValueError as exc:
            return str(exc)
        return None

    def solve(self, shape: Shape, why: str) -> dict:
        r = self.solve_shape(shape)
        if not r.get("ok"):
            raise _SolveFailedError(r.get("error") or "the solve failed")
        f, s = np.asarray(r["freq_hz"], float), np.asarray(r["s11"], complex)
        row = {"shape": shape, "why": why, "freq_hz": f, "s11": s, "solve": r, "bands": [
            {"band_hz": [b.lo_hz, b.hi_hz], "bar_db": b.bar_db, "dip_hz": _dip_hz(f, s, b),
             **read_band(f, s, b)} for b in self.bands]}
        row["met"] = all(b["met"] for b in row["bands"])
        off = []
        for b, band, goal, room in zip(row["bands"], self.bands, self.goals, self.rooms,
                                       strict=True):
            off.append(b["dip_hz"] / band.mid_hz - 1)
            b["over_goal_db"] = max(over_goal(f, s, goal), float(dip_penalty(off[-1], room)))
        row["over_goal_db"] = max(b["over_goal_db"] for b in row["bands"])
        self.rows.append(row)
        self.points.append((shape, np.concatenate(
            [*(fit_band(f, s, b) for b in self.bands), off])))
        return row

    @property
    def best(self) -> dict:
        """Bars met first, then the nearest to the goal."""
        return min(self.rows, key=lambda r: (not r["met"], r["over_goal_db"]))

    @property
    def nearest(self) -> dict:
        """The nearest to the goal, bars met or not: where the next step starts."""
        return min(self.rows, key=lambda r: r["over_goal_db"])

    def done(self) -> bool:
        return self.best["over_goal_db"] <= 0

    def centred(self, row: dict) -> Shape | None:
        """``row``'s shape with each far-off resonance brought to its band, as far as the
        board has room for it, or ``None`` when nothing moves."""
        shape = row["shape"]
        for key, band, b in zip(("arm", "side_length"), self.bands, row["bands"], strict=True):
            off = b["dip_hz"] / band.mid_hz - 1
            if abs(off) <= _FAR or b["met"]:
                continue
            up = shape.height if key == "arm" else shape.side_height
            by = off * (getattr(shape, key) + up)
            shape = next((s for part in (1, 0.5, 0.25)
                          if self.fits(s := shape.moved(**{key: part * by})) is None), shape)
        return None if shape == row["shape"] else shape

    def to_learn(self) -> str | None:
        """The next length to try: of a band that is not well inside its goal, not tried
        yet. While the goal is not reached there is such a band."""
        return next((k for of_band, b in zip(_OF_BAND, self.nearest["bands"], strict=True)
                     if b["over_goal_db"] > -_EASY_DB
                     for k in of_band if k not in self.keys), None)

    def probe(self, key: str) -> Shape | None:
        """The nearest shape so far with ``key`` one step off, whichever way fits."""
        self.keys.append(key)
        for sign in (1, -1):
            shape = self.nearest["shape"].moved(**{key: sign * _PROBES[key]})
            if self.fits(shape) is None:
                return shape
        return None

    def plan(self, scale: float) -> tuple[Shape, float] | None:
        """The shape the fits say is best within ``scale`` trust regions of the nearest one
        solved, and how far over the goal it should read; ``None`` when no step that fits
        is forecast to help."""
        k0 = min(range(len(self.rows)), key=lambda i: self.rows[i]["over_goal_db"])
        x0, v0 = self.points[k0]
        # one that fitted no step either way has no slope: a move of it would look free
        keys = [k for k in self.keys if len({getattr(s, k) for s, _ in self.points}) > 1]
        if not keys:
            return None
        unit = np.array([abs(_PROBES[k]) for k in keys])
        others = [p for i, p in enumerate(self.points) if i != k0]
        dx = np.array([[getattr(s, k) - getattr(x0, k) for k in keys] for s, _ in others]) / unit
        dv = np.array([v - v0 for _, v in others])
        near = 1 / (1 + (np.linalg.norm(dx, axis=1) / _TRUST) ** 2)     # far points count less
        # a little ridge: two points in nearly one direction must not blow a slope up
        a = np.vstack([dx * near[:, None], 0.05 * np.eye(len(keys))])
        slope = np.linalg.lstsq(a, np.vstack([dv * near[:, None],
                                              np.zeros((len(keys), dv.shape[1]))]),
                                rcond=None)[0]
        over = self._forecast(k0, v0, slope)
        rng = np.random.default_rng(len(self.rows))
        reach = _TRUST * scale
        at = np.zeros(len(keys))
        stay = value = float(over(at[None])[0])
        for width in reach * 0.7 ** np.arange(_ROUNDS):
            steps = np.clip(at + rng.uniform(-width, width, (_CANDIDATES, len(keys))),
                            -reach, reach)
            got = over(steps)
            for k in np.argsort(got):
                if got[k] >= value:
                    break
                if self.fits(self._shape(x0, keys, steps[k] * unit)) is None:
                    at, value = steps[k], float(got[k])
                    break
        return (self._shape(x0, keys, at * unit), value) if value < stay - 0.01 else None

    @staticmethod
    def _shape(x0: Shape, keys: list[str], by: np.ndarray) -> Shape:
        return x0.moved(**dict(zip(keys, by.tolist(), strict=True)))

    def _forecast(self, k0: int, v0: np.ndarray, slope: np.ndarray) -> Callable:
        """``steps -> dB over the goal at the worse band``. What the fit misses of the best
        shape is carried along: a step of nothing predicts exactly what was solved."""
        s, sweep, known = self.rows[k0]["s11"], self.rows[k0]["freq_hz"], []
        for i, (band, (f, goal)) in enumerate(zip(self.bands, self.goals, strict=True)):
            solved = np.interp(f, sweep, s.real) + 1j * np.interp(f, sweep, s.imag)
            part, x = slice(4 * i, 4 * i + 4), _x(f, band)
            known.append((part, x, solved - eval_band(v0[part], x), goal))

        def forecast(steps: np.ndarray) -> np.ndarray:
            got, worst = v0 + steps @ slope, np.full(len(steps), -np.inf)
            for i, room in enumerate(self.rooms):
                worst = np.maximum(worst, dip_penalty(got[:, i - 2].real, room))
            for part, x, missed, bar in known:
                y = np.abs(eval_band(got[:, part], x) + missed)
                over = 20 * np.log10(np.maximum(y, 1e-6)) - bar
                worst = np.maximum(worst, over.max(axis=1))
            return worst
        return forecast


def tune_dual_band(board: Board, bands: list[Band], solve: Callable[[Shape], dict], *,
                   start: Shape | None = None, max_solves: int = 12,
                   spare_db: float = 0.5) -> dict[str, Any]:
    """The shape nearest the goal of :func:`over_goal` in both bands, in ``max_solves``.

    ``solve(shape)`` returns ``{ok, freq_hz, s11, ...}`` over both bands. It stops at the
    goal, when three planned steps in a row bring less than 0.1 dB, or when a solve fails,
    keeping those before it. Returns ``{best, history, stop_reason}``; each row has
    ``shape``, ``why``, ``met``, ``bands`` and ``over_goal_db``."""
    t = _Tuner(board, bands, solve, spare_db)
    shape = start or start_shape(board, bands)
    if why := t.fits(shape):
        raise ValueError(why)
    t.solve(shape, "start")
    try:
        stop = _search(t, max_solves)
    except _SolveFailedError as exc:            # what was solved before it still stands
        stop = f"a solve failed: {exc}"
    return {"best": t.best, "history": t.rows,
            "stop_reason": "goal reached" if t.done() else stop}


def _search(t: _Tuner, max_solves: int) -> str:
    """Centre, learn, then plan; why it stopped short of the goal."""
    while len(t.rows) < min(4, max_solves) and not t.done():
        if (shape := t.centred(t.rows[-1])) is None:
            break
        t.solve(shape, "centre")
    while len(t.rows) < max_solves and not t.done() and (key := t.to_learn()):
        if (shape := t.probe(key)) is not None:
            t.solve(shape, key)
    stuck, scale = 0, 1.0
    while len(t.rows) < max_solves and not t.done():
        before = t.nearest["over_goal_db"]
        planned = t.plan(scale) if len(t.rows) > 1 else None
        if planned is None:
            return "no further gain"
        t.solve(planned[0], "plan")["predicted_db"] = round(planned[1], 2)
        if t.nearest["over_goal_db"] < before - 0.1:
            stuck = 0
        else:
            stuck, scale = stuck + 1, scale / 2
        if stuck == 3:
            return "no further gain"
    return "max_solves"
