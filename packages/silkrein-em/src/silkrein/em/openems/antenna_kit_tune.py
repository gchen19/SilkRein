"""Turn the named lengths of a drawn antenna until its bands are under their bars (#1085).

The steps are those that tuned the dual-band inverted-F in a dozen solves (:mod:`.dual_band_tune`),
for any drawing and any number of bands: bring a far-off resonance near with the first
parameter, move each parameter once to learn what it does, then move all of them together
by a forecast built from what was learned. S11 over one band is one resonance on a sloping
background; those four numbers move nearly linearly with a length where S11 in dB does not,
so a dozen solves are enough to forecast from.

On a short board the ground resonates beside the antenna, S11 turns slowly over the band and
no single resonance describes it. There the complex S11 itself moves linearly. Both forecasts
are kept, and the one that has missed the solves so far by less makes the next plan.

Two goals. ``s11``: the worst |S11| of each band against its bar. ``matched``: the power that
reaches the antenna through the best matching network of real 0402 parts the match tuner
finds, for a structure that cannot be matched by its shape alone; it has no forecast of S11,
only a slope in dB.

What was learned is part of the answer: :meth:`Tuner.sensitivities` says what a millimetre
of each parameter does to the resonance and the resistance, so a caller who redraws the
antenna knows which length to reach for.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from .dual_band_tune import Band, eval_band, fit_band, over_goal, read_band
from .dual_band_tune import _goal as s11_goal
from .dual_band_tune import _x as band_x

__all__ = ["GOALS", "Tuner", "solve_points", "tune"]

GOALS = ("s11", "matched")
#: Off its band's middle by more than this, a resonance is first brought near.
_FAR = 0.04
#: A probe moves a parameter this share of its range, within these limits in mm.
_PROBE, _PROBE_MM = 0.06, (0.2, 2.0)
_TRUST = 2.0
#: What a length does at one drawing is read off the solves close to it.
_CLOSE: dict[str, Any] = {"trust": 0.5, "hold": 0.005}
#: A drawing nearer than this to one already solved, in mm, is the same one.
_SAME_MM = 0.03
_CANDIDATES, _ROUNDS = 1500, 8


def solve_points(bands: list[Band], *, wide: bool = True) -> list[float]:
    """Where to solve: each band's ends, its middle and between them, a little outside, and,
    with ``wide``, far enough out to find a resonance that is not in the band yet."""
    out: set[float] = set()
    must: set[float] = set()
    for b in bands:
        n = max(3, min(9, math.ceil((b.hi_hz - b.lo_hz) / b.mid_hz / 0.03)) | 1)
        must |= {round(v, 0) for v in np.linspace(b.lo_hz, b.hi_hz, n).tolist()}
        out |= {0.94 * b.lo_hz, 1.06 * b.hi_hz}
    if wide:
        out |= {k * bands[0].lo_hz for k in (0.70, 0.82)} | {k * bands[-1].hi_hz
                                                             for k in (1.18, 1.35)}
    for f in sorted(round(v, 0) for v in out):       # two bands' outer points may coincide
        if all(abs(f - v) > 0.004 * v for v in must):
            must.add(f)
    return sorted(must)


def dip_hz(f: np.ndarray, s: np.ndarray, band: Band, others: list[Band]) -> tuple[float, bool]:
    """The best matched frequency nearer to this band than to another, and whether it is a dip:
    at the end of what was solved the resonance lies beyond it, and half way to another band it
    is that band's."""
    near = np.ones(len(f), bool)
    for o in others:
        near &= np.abs(np.log(f / band.mid_hz)) <= np.abs(np.log(f / o.mid_hz))
    k = int(np.argmin(np.abs(s[near])))
    return float(f[near][k]), 0 < k < int(near.sum()) - 1


class SolveFailedError(RuntimeError):
    """The solver gave no sweep for a drawing."""


class Tuner:
    """``solve(values)`` returns ``{ok, freq_hz, s11, ...}``, a sweep dense enough to read a
    resonance off (EMerge's rational fit has 801 points); ``check(values)`` raises
    ``ValueError`` where the drawing cannot be built; ``matched(f, s11)``, for the ``matched``
    goal, is the worst delivered power in the bands, dB, and whether the parts hold every bar."""

    def __init__(self, bands: list[Band], limits: dict[str, dict], solve: Callable,
                 check: Callable, *, spare_db: float = 0.5,
                 matched: Callable | None = None):
        self.bands, self.limits, self.solve_at, self.check = bands, limits, solve, check
        self.matched, self.rows, self.tried = matched, [], []
        self.goals = [s11_goal(b, spare_db) for b in bands]
        self.among: list[dict] = []                  # base only on these, once there are any
        self.missed = dict.fromkeys(("resonance", "direct"), 0.0)

    # --- one solve ---

    def solve(self, values: dict[str, float], why: str) -> dict:
        r = self.solve_at(values)
        if not r.get("ok"):
            msg = r.get("error") or "the solve failed"
            raise SolveFailedError(msg)
        f, s = np.asarray(r["freq_hz"], float), np.asarray(r["s11"], complex)
        bands = []
        for b, goal in zip(self.bands, self.goals, strict=True):
            dip, found = dip_hz(f, s, b, [o for o in self.bands if o is not b])
            z = 50 * (1 + (si := complex(np.interp(b.mid_hz, f, s.real),
                                         np.interp(b.mid_hz, f, s.imag)))) / (1 - si)
            bands.append({"band_hz": [b.lo_hz, b.hi_hz], "bar_db": b.bar_db,
                          "dip_hz": dip if found else None, "toward_hz": dip,
                          "z_mid_ohm": [round(z.real, 2), round(z.imag, 2)],
                          "over_goal_db": over_goal(f, s, goal), **read_band(f, s, b)})
        row = {"values": dict(values), "why": why, "freq_hz": f, "s11": s, "solve": r,
               "bands": bands, "fits": np.concatenate([fit_band(f, s, b) for b in self.bands]),
               "met": all(b["met"] for b in bands)}
        if self.matched is not None:
            row["matched_db"], row["met_with_parts"] = self.matched(f, s)
            row["cost"] = -row["matched_db"]
        else:
            row["cost"] = max(b["over_goal_db"] for b in bands)
        self.rows.append(row)
        if self.among:
            self.among.append(row)
        return row

    @property
    def best(self) -> dict:
        met = "met" if self.matched is None else "met_with_parts"
        return min(self.rows, key=lambda r: (not r[met], r["cost"]))

    @property
    def nearest(self) -> dict:
        return min(self.rows, key=lambda r: r["cost"])

    @property
    def base(self) -> dict:
        """Where the next step starts from."""
        return min(self.among or self.rows, key=lambda r: r["cost"])

    def done(self) -> bool:
        return self.matched is None and self.best["cost"] <= 0

    # --- moves ---

    def moved(self, values: dict[str, float], by: dict[str, float]) -> dict[str, float]:
        return {k: round(float(min(max(v + by.get(k, 0.0), self.limits[k]["min"]),
                                   self.limits[k]["max"])), 4) for k, v in values.items()}

    def buildable(self, values: dict[str, float]) -> bool:
        try:
            self.check(values)
        except ValueError:
            return False
        return True

    def step_mm(self, key: str) -> float:
        lim = self.limits[key]
        room = lim["max"] - lim["min"]
        return min(max(_PROBE * room, _PROBE_MM[0]), _PROBE_MM[1], max(room / 2, 0.01))

    def centred(self) -> dict[str, float] | None:
        """The last drawing with the first parameter moved to bring the first band's
        resonance in: by proportion, then by the slope of the two solves nearest."""
        row, key = self.rows[-1], next(iter(self.limits))
        band, x = row["bands"][0], row["values"][key]
        off = math.log(band["toward_hz"] / self.bands[0].mid_hz)
        if abs(off) <= _FAR or row["met"] or (self.matched and band["dip_hz"] is None):
            return None                              # in the band, or nothing that resonates
        by = off * x                                 # a longer one is lower
        seen = sorted(((abs(r["values"][key] - x), r) for r in self.rows[:-1]
                       if r["values"][key] != x), key=lambda t: t[0])
        if seen:
            r = seen[0][1]
            slope = math.log(band["toward_hz"] / r["bands"][0]["toward_hz"]) / (
                x - r["values"][key])
            if abs(slope) * abs(x) > 0.15:           # it does move the resonance
                by = -off / slope
        by = max(-0.35 * abs(x), min(0.35 * abs(x), by))
        for part in (1, 0.5, 0.25):
            new = self.moved(row["values"], {key: part * by})
            if abs(new[key] - x) > 0.05 and self.buildable(new):
                return new
        return None

    def probe(self, key: str) -> dict[str, float] | None:
        self.tried.append(key)
        at, step = self.base["values"], self.step_mm(key)
        for by in (step, -step, step / 2, -step / 2):
            new = self.moved(at, {key: by})
            if abs(new[key] - at[key]) >= 0.45 * step and self.buildable(new):
                return new
        return None

    # --- the forecast ---

    def _slopes(self, base: dict, what: Callable[[dict], np.ndarray], keys: list[str],
                among: list[dict] | None = None, *, trust: float = _TRUST,
                hold: float = 0.05) -> np.ndarray:
        """``what`` per probe step of each of ``keys``, from every row, near ones most:
        ``trust`` steps away counts half, and ``hold`` keeps to 0 what no row tells."""
        unit = np.array([self.step_mm(k) for k in keys])
        rows = [r for r in (self.rows if among is None else among) if r is not base]
        dx = np.array([[r["values"][k] - base["values"][k] for k in keys] for r in rows]) / unit
        dv = np.array([np.atleast_1d(what(r) - what(base)) for r in rows])
        near = 1 / (1 + (np.linalg.norm(dx, axis=1) / trust) ** 2)
        a = np.vstack([dx * near[:, None], hold * np.eye(len(keys))])
        b = np.vstack([dv * near[:, None], np.zeros((len(keys), dv.shape[1]))])
        return np.linalg.lstsq(a, b, rcond=None)[0]

    def learned(self) -> list[str]:
        return [k for k in self.limits if len({r["values"][k] for r in self.rows}) > 1]

    def plan(self, scale: float) -> tuple[dict[str, float], float] | None:
        """The drawing forecast best within ``scale`` trust regions of the nearest one."""
        base, keys = self.base, self.learned()
        if not keys:
            return None
        unit = np.array([self.step_mm(k) for k in keys])
        cost = self._forecast(base, keys, min(self.missed, key=self.missed.__getitem__))
        rng = np.random.default_rng(len(self.rows))
        reach, at = _TRUST * scale, np.zeros(len(keys))
        lo = np.array([self.limits[k]["min"] - base["values"][k] for k in keys]) / unit
        hi = np.array([self.limits[k]["max"] - base["values"][k] for k in keys]) / unit
        stay = value = float(cost(at[None])[0])
        for width in reach * 0.7 ** np.arange(_ROUNDS):
            steps = np.clip(at + rng.uniform(-width, width, (_CANDIDATES, len(keys))),
                            np.maximum(lo, -reach), np.minimum(hi, reach))
            got = cost(steps)
            for k in np.argsort(got)[:200]:
                if got[k] >= value:
                    break
                new = self.moved(base["values"], dict(zip(keys, steps[k] * unit, strict=True)))
                if self.buildable(new):
                    at, value = steps[k], float(got[k])
                    break
        new = self.moved(base["values"], dict(zip(keys, at * unit, strict=True)))
        if value > stay - 0.05 or any(
                all(abs(r["values"][k] - new[k]) < _SAME_MM for k in keys) for r in self.rows):
            return None
        return new, value

    def judge(self, base: dict, row: dict, learned: list[dict]) -> None:
        """Add what each forecast, made from ``learned`` before ``row`` was solved, missed
        its cost by."""
        if self.matched is not None:
            return
        rows, self.rows = self.rows, learned
        try:
            keys = self.learned()
            step = np.array([[(row["values"][k] - base["values"][k]) / self.step_mm(k)
                              for k in keys]])
            for how in self.missed:
                self.missed[how] += abs(float(self._forecast(base, keys, how)(step)[0])
                                        - row["cost"])
        finally:
            self.rows = rows

    def _forecast(self, base: dict, keys: list[str], how: str = "resonance") -> Callable:
        """``steps -> cost``. What the fit misses of the solved sweep is carried along, so a
        step of nothing forecasts exactly what was solved."""
        if self.matched is not None:
            slope = self._slopes(base, lambda r: np.array([r["cost"]]), keys)[:, 0]
            # no curvature is known: charge a long step for that
            return lambda steps: base["cost"] + steps @ slope + 0.05 * (steps ** 2).sum(axis=1)
        if how == "direct":
            return self._direct(base, keys)
        slope, v0 = self._slopes(base, lambda r: r["fits"], keys), base["fits"]
        known = []
        for i, (band, (f, bar)) in enumerate(zip(self.bands, self.goals, strict=True)):
            s = (np.interp(f, base["freq_hz"], base["s11"].real)
                 + 1j * np.interp(f, base["freq_hz"], base["s11"].imag))
            part, x = slice(4 * i, 4 * i + 4), band_x(f, band)
            known.append((part, x, s - eval_band(v0[part], x), bar))

        def cost(steps: np.ndarray) -> np.ndarray:
            got, worst = v0 + steps @ slope, np.full(len(steps), -np.inf)
            for part, x, missed, bar in known:
                y = np.abs(eval_band(got[:, part], x) + missed)
                worst = np.maximum(worst, (20 * np.log10(np.maximum(y, 1e-6)) - bar).max(axis=1))
            return worst
        return cost

    def _direct(self, base: dict, keys: list[str]) -> Callable:
        """The forecast that moves S11 at each frequency in a straight line."""
        f = np.concatenate([g[0] for g in self.goals])
        bar = np.concatenate([g[1] for g in self.goals])

        def s11(r: dict) -> np.ndarray:
            return (np.interp(f, r["freq_hz"], r["s11"].real)
                    + 1j * np.interp(f, r["freq_hz"], r["s11"].imag))
        slope, s0 = self._slopes(base, s11, keys), s11(base)

        def cost(steps: np.ndarray) -> np.ndarray:
            y = np.abs(s0 + steps @ slope)
            return (20 * np.log10(np.maximum(y, 1e-6)) - bar).max(axis=1)
        return cost

    def sensitivities(self) -> dict[str, dict]:
        """What 1 mm more of each learned parameter does at the best drawing: to each band's
        resonance in percent, ``None`` where it was not seen in two solves, and to R and X at
        its middle in ohm. Z turns too fast round a resonance to be drawn through far solves; it
        is read off the forecast of S11, whose numbers go nearly straight."""
        keys, base = self.learned(), self.best
        if not keys or len(self.rows) < 2:
            return {}
        s_at = self._middles(base, keys)
        out = {}
        for i, k in enumerate(keys):
            dips, step = [], np.zeros(len(keys))
            step[i] = 0.1
            for j in range(len(self.bands)):
                seen = [r for r in self.rows if r["bands"][j]["dip_hz"]]
                move = None
                if base["bands"][j]["dip_hz"] and len({r["values"][k] for r in seen}) > 1:
                    move = float(self._slopes(base, lambda r, j=j: np.array(
                        [100 * math.log(r["bands"][j]["dip_hz"])]), keys, seen, **_CLOSE)[i, 0])
                dips.append(None if move is None else round(move / self.step_mm(k), 2))
            z = [50 * (1 + s) / (1 - s) for s in (s_at(step), s_at(-step))]
            per_mm = (z[0] - z[1]) / (0.2 * self.step_mm(k))
            out[k] = {"dip_pct": dips, "z_mid_ohm": [
                [round(float(v.real), 2), round(float(v.imag), 2)] for v in per_mm]}
        return out

    def _middles(self, base: dict, keys: list[str]) -> Callable:
        """``step -> S11`` at each band's middle, by the forecast that missed less."""
        mids = np.array([b.mid_hz for b in self.bands])

        def solved(r: dict) -> np.ndarray:
            return (np.interp(mids, r["freq_hz"], r["s11"].real)
                    + 1j * np.interp(mids, r["freq_hz"], r["s11"].imag))
        s0 = solved(base)
        if self.missed["direct"] < self.missed["resonance"]:
            slope = self._slopes(base, solved, keys, **_CLOSE)
            return lambda step: s0 + step @ slope
        slope, v0 = self._slopes(base, lambda r: r["fits"], keys, **_CLOSE), base["fits"]

        def fitted(v: np.ndarray) -> np.ndarray:
            return np.array([eval_band(v[None, 4 * i:4 * i + 4], band_x(np.array([f]), b))[0, 0]
                             for i, (f, b) in enumerate(zip(mids, self.bands, strict=True))])
        return lambda step: s0 + fitted(v0 + step @ slope) - fitted(v0)


def tune(bands: list[Band], limits: dict[str, dict], start: dict[str, float], solve: Callable,
         check: Callable, *, max_solves: int = 12, spare_db: float = 0.5,
         matched: Callable | None = None) -> dict[str, Any]:
    """``{best, rows, sensitivities, stop_reason}``. ``start`` and ``limits`` hold the
    parameters to turn, the one that sets the first band's frequency first. A solve that
    fails ends the tune; those before it stand."""
    t = Tuner(bands, limits, solve, check, spare_db=spare_db, matched=matched)
    check(start)
    try:
        t.solve(dict(start), "start")
        stop = _search(t, max_solves)
    except SolveFailedError as exc:
        if not t.rows:
            raise
        stop = f"a solve failed: {exc}"
    return {"best": t.best, "rows": t.rows, "sensitivities": t.sensitivities(),
            "stop_reason": "goal reached" if t.done() else stop}


def _search(t: Tuner, max_solves: int) -> str:
    def more() -> bool:
        return len(t.rows) < max_solves and not t.done()

    if not t.limits:
        return "nothing to tune: no parameter has min and max"
    while more() and len(t.rows) < 5 and (new := t.centred()) is not None:
        t.solve(new, "centre")
    for key in t.limits:
        if more() and key not in t.learned() and (new := t.probe(key)) is not None:
            t.solve(new, key)
    centre = next((r for r in reversed(t.rows) if r["why"] in ("start", "centre")), t.rows[0])
    stop = "max_solves"
    for again in (False, True):
        if again and (t.base is centre or not more()):
            break
        if again:                                    # what else is near the centred drawing
            t.among = [centre]
        stop = _descend(t, more)
    return stop


def _descend(t: Tuner, more: Callable) -> str:
    stuck, scale = 0, 1.0
    while more():
        base, known, before = t.base, list(t.rows), t.base["cost"]
        planned = t.plan(scale)
        if planned is None:
            return "no further gain forecast"
        row = t.solve(planned[0], "plan")
        row["predicted_cost"] = round(planned[1], 2)
        t.judge(base, row, known)
        if row["cost"] < before - 0.1:
            stuck = 0
            if before - row["cost"] > 0.5 * (before - planned[1]):
                scale = min(2.0, 1.5 * scale)        # it did what was forecast: go further
        else:
            stuck, scale = stuck + 1, scale / 2
        if stuck == 3:
            return "no further gain"
    return "max_solves"
