"""More than one band graded on one solve of the antenna gate (#924).

``also_bands`` on the gate names the bands beside ``band_hz``: ``[{"band_hz": [lo, hi],
"f0_hz": the middle, "s11_max_db": the gate's bar}]``. The sidecar keeps one verdict for
each antenna, so a second gate run on the other band of a 2.4 / 5 GHz antenna used to
overwrite the first; here both are in one verdict. ``passed`` is true only when every band
passes, and ``bands`` has a row for each, the main one (``f0_hz`` / ``band_hz``) first.

**One solve.** The air is a quarter wave of the lowest band, the cell the highest band's
(:func:`knobs_for`), and the sweep holds every band with a margin (:func:`window`).

**Each band is graded as its own gate run would read it**: on the part of the sweep that
run would have had (:func:`own_part`), so the dip of the other band is not taken for its
resonance, bare or behind the match as the main one is. What says the RUN cannot be
trusted is read on the whole sweep, and said once. In a band beside the main one a
resonance anywhere inside the band is on target: 5.15-5.85 GHz is 6.4 % to each side of
its middle, more than the tolerance.

**Reading a record** is the second half: :func:`answer_for` picks the band a declared
antenna asks for, :func:`pass_stale` says which declared band the record does not answer.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from itertools import pairwise
from numbers import Real
from typing import Any

import numpy as np

from .ifa_coverage import sweep_gap

_KEYS = ("band_hz", "f0_hz", "s11_max_db")
#: Outside this a frequency was not given in Hz (2.45, 2450).
_F_MIN_HZ, _F_MAX_HZ = 1e6, 1e11
#: The least the window's low end may be of its top. The pulse is centred on half the top,
#: so what is far below that is weakly driven. One band's window is 0.55 to 1.45 x f0, a
#: ratio of 0.38; a low end at 0.4 x f0 (0.28) read +2.24 dB on a passive port (SR-744).
#: Set between those two. A 2.4 + 5 GHz solve found the 5 GHz resonance where a solve of
#: that band alone did; the low end has no such pair (design/dual_band_antenna_924.md).
LOW_END_OF_TOP = 0.30
#: The margin past the outer band edges: one band's own at most, and at the least enough
#: that a resonance just outside the band is still in the sweep.
MAX_MARGIN, MIN_MARGIN = 0.45, 0.05
#: How far a band's substrate loss may be from the declared one before a PASS says so. One
#: band's own gate is off by 7 % at the edges of 5.15-5.85 GHz.
LOSS_OFF = 0.10
#: What one band's gate sweeps, times its f0.
OWN_WINDOW = (0.55, 1.45)


def band_text(band: Sequence[float]) -> str:
    return f"{min(band) / 1e9:.5g}-{max(band) / 1e9:.5g} GHz"


# --- what was asked ------------------------------------------------------------------------

def _is_number(v: Any) -> bool:
    return isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v)


def _is_band(v: Any) -> bool:
    return (isinstance(v, (list, tuple)) and len(v) == 2 and v[0] != v[1]
            and all(_is_number(f) and _F_MIN_HZ <= f <= _F_MAX_HZ for f in v))


def _entry_problem(row: Any) -> str | None:
    if not isinstance(row, dict):
        return f"must be an object with band_hz, got {type(row).__name__}"
    if unknown := sorted(str(k) for k in set(row) - set(_KEYS)):
        return f"has unknown key(s) {unknown}; known: {list(_KEYS)}"
    band, f0, bar = (row.get(k) for k in _KEYS)
    if not _is_band(band) or band[0] > band[1]:
        return f"band_hz must be [low, high] in Hz (1e6 to 1e11), low first, got {band!r}"
    if f0 is not None and not (_is_number(f0) and band[0] <= f0 <= band[1]):
        return f"f0_hz must be a frequency in Hz inside band_hz {list(band)}, got {f0!r}"
    if bar is not None and not (_is_number(bar) and bar < 0):
        return f"s11_max_db must be a return-loss bar below 0 dB, got {bar!r}"
    return None


def problem(also_bands: Any, band_hz: Any = None) -> str | None:
    """What is wrong with an ``also_bands`` list beside the main ``band_hz`` (``None``: not
    declared), or ``None``."""
    if also_bands is None:
        return None
    if not isinstance(also_bands, (list, tuple)):
        return (f"also_bands must be a list of {{band_hz, f0_hz, s11_max_db}}, "
                f"got {type(also_bands).__name__}")
    for i, row in enumerate(also_bands):
        if p := _entry_problem(row):
            return f"also_bands[{i}] {p}"
    seen = [("band_hz", band_hz)] if _is_band(band_hz) else []
    seen += [(f"also_bands[{i}]", row["band_hz"]) for i, row in enumerate(also_bands)]
    seen.sort(key=lambda s: min(s[1]))
    for (a, low), (b, high) in pairwise(seen):
        if min(high) < max(low):
            return (f"{a} {band_text(low)} and {b} {band_text(high)} overlap: declare them "
                    "as one band")
    return None


def asks(also_bands: Any, main: dict) -> tuple[dict, ...]:
    """What each further band is graded on: the keywords of the main band's grade. Raises
    ``ValueError`` on a malformed list, or on a main band that cannot stand beside one."""
    if not also_bands and isinstance(also_bands, (list, tuple, type(None))):
        return ()
    band = main["band_hz"]
    wrong = _entry_problem({**{k: main[k] for k in _KEYS},
                            "band_hz": sorted(band) if _is_band(band) else band})
    if wrong := f"the main band's {wrong}" if wrong else problem(also_bands, band):
        raise ValueError(wrong)
    return tuple({
        **main, "band_hz": [float(f) for f in row["band_hz"]],
        "feature_band_hz": [float(f) for f in row["band_hz"]],
        "f0_hz": float(row["f0_hz"] if row.get("f0_hz") is not None
                       else sum(row["band_hz"]) / 2.0),
        "s11_max_db": float(row["s11_max_db"] if row.get("s11_max_db") is not None
                            else main["s11_max_db"])} for row in also_bands)


def pending(main: dict, extra: Sequence[dict]) -> dict:
    """The ``bands`` block before a solve, or nothing for a gate on one band."""
    if not extra:
        return {}
    return {"bands": [{**{k: a[k] for k in _KEYS}, "passed": None, "reasons": [],
                       "in_band_max_db": None, "at_f0_db": None, "resonance": None,
                       "coverage": None} for a in (main, *extra)]}


# --- one solve for all of them ---------------------------------------------------------------

def knobs_for(f0_hz: float, extra: Sequence[dict], recipe: dict) -> dict:
    """The gate's recipe: the air of the lowest band, the cell of the highest. The default
    loss model is exact at one frequency only, here the middle of the bands (by ratio)."""
    from .antenna_gate import recipe_for, verdict_cell_mm
    if not extra:
        return recipe_for(f0_hz, **recipe)
    f0s = [f0_hz, *(a["f0_hz"] for a in extra)]
    knobs = recipe_for(min(f0s), **recipe)
    if recipe.get("resolution_mm") is None:
        knobs["resolution_mm"] = verdict_cell_mm(max(f0s))
    if recipe.get("df_f0_hz") is None:
        knobs["df_f0_hz"] = math.sqrt(min(f0s) * max(f0s))
    return knobs


def window(bands: Sequence[Sequence[float]]) -> tuple[float, float] | None:
    """The sweep that holds every band with the widest margin the excitation supports, or
    ``None`` when they are too far apart for one."""
    low, high = min(map(min, bands)), max(map(max, bands))
    need = LOW_END_OF_TOP * high / low
    margin = min(MAX_MARGIN, (1.0 - need) / (1.0 + need))
    return None if margin < MIN_MARGIN else ((1.0 - margin) * low, (1.0 + margin) * high)


def set_window(knobs: dict, main: dict, extra: Sequence[dict], recipe: dict,
               f_min_hz: float | None, f_max_hz: float | None) -> str | None:
    """:func:`~.antenna_gate._set_window` for every band: puts the window in ``knobs``, or
    returns why one solve cannot answer for all of them. An end the caller gives is kept."""
    from .antenna_gate import _set_window
    if not extra:
        return _set_window(knobs, main["band_hz"], main["f0_hz"], f_min_hz, f_max_hz)
    bands = [main["band_hz"], *(a["band_hz"] for a in extra)]
    ends = (f_min_hz, f_max_hz)
    if None in ends:
        own = window(bands)
        if own is None:
            return (f"{', '.join(map(band_text, bands))} are too far apart for one solve: its "
                    "excitation is weak at the low end of a sweep that holds them all. Gate "
                    "them in separate runs (each replaces the antenna's record), or pass both "
                    "f_min_hz and f_max_hz to set the sweep yourself")
        ends = tuple(o if e is None else e for e, o in zip(ends, own, strict=True))
    lo, hi = knobs["f_min_hz"], knobs["f_max_hz"] = ends
    if gaps := [g for b in bands if (g := sweep_gap([lo, hi], b))]:
        return f"{'; '.join(gaps)}. Widen f_min_hz / f_max_hz"
    f_low = min(main["f0_hz"], *(a["f0_hz"] for a in extra))
    # The lowest band is read on the step its own gate would have had, and given as long to
    # ring down: the budget counts lengths of a pulse that a higher top makes shorter.
    own_span = (OWN_WINDOW[1] - OWN_WINDOW[0]) * f_low
    points = int(knobs["n_freq"])
    knobs["n_freq"] = max(points, math.ceil((hi - lo) / own_span * (points - 1)) + 1)
    if "excitation_multiple" not in recipe:
        knobs["excitation_multiple"] *= max(1.0, hi / (OWN_WINDOW[1] * f_low))
    return None


def _loss_factors(loss_model: dict | None, knobs: dict, bands: Sequence[dict]) -> list[float]:
    """The substrate's loss in each band over the declared one; empty when the model holds
    it level or there is none. Constant conductivity: tan δ falls as 1/f."""
    if (not (loss_model or {}).get("loss_tangent") or not knobs.get("df_f0_hz")
            or knobs.get("dielectric_model") != "constant_kappa"):
        return []
    return [knobs["df_f0_hz"] / b["f0_hz"] for b in bands]


def _factor_text(factors: Sequence[float], bands: Sequence[dict]) -> str:
    return ", ".join(f"{x:.2f}x at {b['f0_hz'] / 1e9:.4g} GHz"
                     for x, b in zip(factors, bands, strict=True))


def loss_caveat(loss_model: dict | None, main: dict, extra: Sequence[dict],
                knobs: dict) -> list[str]:
    """By how much the constant-conductivity loss misses the declared tan δ in each band."""
    bands = (main, *extra)
    factors = _loss_factors(loss_model, knobs, bands) if extra else []
    if not factors:
        return []
    at, held = knobs["df_f0_hz"], _factor_text(factors, bands)
    return [(f"one solve for {1 + len(extra)} bands: the substrate's loss is the declared one "
             f"at {at / 1e9:.4g} GHz only, {held}; dielectric_model='djordjevic' holds it "
             "level, for a longer solve")]


# --- the grade ---------------------------------------------------------------------------------

def own_part(zf: dict, ask: dict) -> dict:
    """The part of a sweep a gate on this band alone would have had."""
    f = np.asarray(zf["freq_hz"], dtype=float)
    lo = min(OWN_WINDOW[0] * ask["f0_hz"], 0.95 * min(ask["band_hz"]))
    hi = max(OWN_WINDOW[1] * ask["f0_hz"], 1.05 * max(ask["band_hz"]))
    keep = (f >= lo) & (f <= hi)
    return {k: np.asarray(zf[k], dtype=float)[keep] for k in ("freq_hz", "re", "im")}


def _said(ask: dict, reasons: Sequence[str]) -> list[str]:
    return [f"{band_text(ask['band_hz'])}: {r}" for r in reasons]


def _row(ask: dict, verdict: dict, bare: dict | None, void: Callable) -> dict:
    s11, reasons = verdict["s11"], _without(verdict["reasons"], void)
    out = {**{k: ask[k] for k in _KEYS}, "passed": not reasons, "reasons": reasons,
           "in_band_max_db": s11["in_band_max_db"], "at_f0_db": s11["at_f0_db"],
           "resonance": verdict["resonance"], "coverage": verdict["coverage"]}
    if bare:
        why = _without(bare["reasons"], void)
        out["bare"] = {"passed": not why, "reasons": why, "coverage": bare["coverage"],
                       "in_band_max_db": bare["s11"]["in_band_max_db"]}
    return out


def _without(reasons: Sequence[str], void: Callable) -> list[str]:
    bad = void(reasons)
    return [r for r in reasons if r not in bad]


def _together(whole: dict, rows: Sequence[dict], extra: Sequence[dict], void: Callable) -> dict:
    """``passed`` / ``reasons`` over every band: the run's, the main band's, the others' by
    name."""
    reasons = [*void(whole["reasons"]), *rows[0]["reasons"]]
    for ask, row in zip(extra, rows[1:], strict=True):
        reasons += _said(ask, row["reasons"])
    return {"passed": not reasons, "reasons": reasons}


def grade(view: Callable[[dict, dict], tuple[dict, dict | None]], zf: dict, main: dict,
          extra: Sequence[dict]) -> tuple[dict, dict | None, list[dict], list[str]]:
    """``(verdict, lumped, rows, warnings)``: the main band's own figures with the reasons
    of every band. ``view(sweep, ask)`` grades one band, matched or bare."""
    from .antenna_gate import _real_part_warning, void_reasons
    whole, whole_lumped = view(zf, main)
    graded = [view(own_part(zf, ask), ask) for ask in (main, *extra)]
    rows = [_row(ask, v, lumped and lumped["bare"], void_reasons)
            for ask, (v, lumped) in zip((main, *extra), graded, strict=True)]
    verdict, lumped = graded[0]
    verdict = {**verdict, **_together(whole, rows, extra, void_reasons), "s11": {
        **verdict["s11"], **{k: whole["s11"][k] for k in ("passive_ok", "max_db", "f_max_db_hz")}}}
    if lumped:
        bare = _together(whole_lumped["bare"], [r["bare"] for r in rows], extra, void_reasons)
        lumped = {**lumped, "bare": {**lumped["bare"], **bare}}
    notes = [n for ask, (_v, lm) in zip(extra, graded[1:], strict=True)
             for n in _said(ask, _real_part_warning(lm))]
    return verdict, lumped, rows, notes


def ungraded(rows: list[dict] | None, *, unread: bool) -> None:
    """A run that cannot be used passes no band. With a match that could not be read
    (``unread``) the sweep is the port's without it: nothing is said of the antenna."""
    for row in rows or []:
        row["passed"] = None
        if unread:
            row["reasons"] = []
        if "bare" in row:
            row["bare"]["passed"] = None


# --- a corner, in the warning that names it --------------------------------------------------

def over_db(worst: float | None, bar: float | None) -> float | None:
    """By how much the worst in-band |S11| misses its bar, dB; ``None`` when it does not."""
    over = None if worst is None or bar is None else round(worst - bar, 2)
    return over if over is not None and over > 0 else None


def worst_miss(rows: Sequence[dict]) -> dict | None:
    """``{band_hz, over_db}`` of the band furthest over its own bar."""
    missed = [{"band_hz": r["band_hz"], "over_db": o} for r in rows
              if (o := over_db(r["in_band_max_db"], r["s11_max_db"]))]
    return max(missed, key=lambda m: m["over_db"], default=None)


def nominal_reads(record: dict) -> str:
    """The figure of each band on the nominal laminate, for a corner's warning."""
    if rows := record.get("bands"):
        return " and ".join(f"{r['in_band_max_db']:g} dB in {band_text(r['band_hz'])}"
                            for r in rows if r["in_band_max_db"] is not None)
    worst = (record.get("s11") or {}).get("in_band_max_db")
    return "" if worst is None else f"{worst:g} dB"


# --- a record, read for a declared antenna ---------------------------------------------------

def _pick(rows: Sequence[dict], band: Any, f0: Any) -> int | None:
    """The row a declaration means: the one its band lies in most, else the one at its f0."""
    if _is_band(band):
        shared = [min(max(band), max(r["band_hz"])) - max(min(band), min(r["band_hz"]))
                  for r in rows]
        best = max(range(len(rows)), key=shared.__getitem__)
        return best if shared[best] > 0 else None
    if not _is_number(f0):
        return None
    near = min(range(len(rows)), key=lambda i: abs(rows[i]["f0_hz"] - f0))
    inside = min(rows[near]["band_hz"]) <= f0 <= max(rows[near]["band_hz"])
    return near if inside else None


def _asked(rows: Sequence[dict], entry: dict) -> set[int]:
    also = entry.get("also_bands")
    wants = [entry, *(also if problem(also) is None and also else [])]
    return {i for w in wants if (i := _pick(rows, w.get("band_hz"), w.get("f0_hz"))) is not None}


def answer_for(v: dict | None, entry: dict, antennas: Sequence[dict] = ()) -> dict | None:
    """The record ``v`` as the declared ``entry`` reads it: the band it asks for in the
    place of the main one. A list that names the antenna once for each band gets each its
    own answer; a band nobody in it names still counts against the entry, as it does
    against the record. A record of one band is returned as it is."""
    rows = (v or {}).get("bands")
    if not rows:
        return v
    at = _pick(rows, entry.get("band_hz"), entry.get("f0_hz")) or 0
    others = [a for a in antennas if a is not entry and a.get("ref") == entry.get("ref")]
    elsewhere = set().union(*(_asked(rows, a) for a in others)) - _asked(rows, entry) - {at}
    kept = [at, *(i for i in range(len(rows)) if i != at and i not in elsewhere)]
    row = rows[at]
    out = {**v, "bands": [rows[i] for i in kept]}
    if elsewhere:
        theirs = {r for i in elsewhere for r in (
            _said(rows[i], rows[i]["reasons"]) if i else rows[i]["reasons"])}
        out["reasons"] = [r for r in v["reasons"] if r not in theirs]
        out["passed"] = None if v["passed"] is None else not out["reasons"]
    if at:
        out |= {"f0_hz": row["f0_hz"], "band_hz": row["band_hz"], "resonance": row["resonance"],
                "coverage": row["coverage"],
                "thresholds": {**v["thresholds"], "s11_max_db": row["s11_max_db"]},
                "s11": {k: row[k] for k in ("in_band_max_db", "at_f0_db")}}
    if "bare" in row and (at or elsewhere):
        out["bare"] = {**row["bare"], "passed": all(rows[i]["bare"]["passed"] for i in kept)}
    return out


def _unanswered(rows: Sequence[dict], want: dict) -> str | None:
    band = want["band_hz"]
    held = [r for r in rows if min(r["band_hz"]) <= band[0] * (1 + 1e-6)
            and max(r["band_hz"]) >= band[1] * (1 - 1e-6)]
    if not held:
        return f"did not grade {band_text(band)}, which the spec declares"
    row, bar, f0 = held[0], want.get("s11_max_db"), want.get("f0_hz")
    if bar is not None and row["s11_max_db"] > bar + 1e-9:
        return (f"graded {band_text(band)} at a bar of {row['s11_max_db']:g} dB, the spec "
                f"declares {bar:g} dB")
    if f0 is not None and abs(row["f0_hz"] - f0) > 1e-6 * f0:
        return (f"graded {band_text(band)} at {row['f0_hz'] / 1e9:.4f} GHz, the spec declares "
                f"{f0 / 1e9:.4f} GHz")
    return None


def pass_stale(v: dict, entry: dict) -> str | None:
    """Why a recorded PASS does not answer for the ``also_bands`` a spec declares."""
    also = entry.get("also_bands")
    if wrong := problem(also, entry.get("band_hz")):
        return (f"the spec's {wrong}, so the recorded PASS cannot be held to it: correct the "
                "spec")
    if not also:
        return None
    # a record of one band answers for it, when it says which that was
    one = {k: v.get(k) or (v.get("thresholds") or {}).get(k) for k in _KEYS}
    rows = v.get("bands") or ([one] if all(one.values()) else [])
    why = [w for want in also if (w := _unanswered(rows, want))]
    return (f"the recorded PASS {'; it '.join(why)} — re-run the gate with also_bands"
            if why else None)


def passed_detail(v: dict) -> str:
    """The figures of the bands after the first, for a passed antenna's one line."""
    return "".join(f"; {band_text(r['band_hz'])}: in-band |S11| max {r['in_band_max_db']} dB "
                   f"(bar {r['s11_max_db']:g} dB)" for r in (v.get("bands") or [])[1:])


def loss_notes(v: dict) -> list[str]:
    """What the fab check says of a PASS whose bands were not graded at the declared loss:
    the recorded tan δ is the nominal one, so the record is not stale by it."""
    bands = v.get("bands") or []
    factors = _loss_factors(v.get("loss_model"), v.get("recipe") or {}, bands)
    off = [(x, b) for x, b in zip(factors, bands, strict=False) if abs(x - 1.0) > LOSS_OFF]
    if not (v.get("passed") and off):
        return []
    return [(f"passed with {_factor_text(*zip(*off, strict=True))} of the substrate loss the "
             "board declares: one solve for several bands is exact at one frequency. Too much "
             "loss flatters an under-matched port, too little an over-matched one; for a band "
             "close to its bar, re-run the gate with dielectric_model='djordjevic'")]


def easy_bars(v: dict, default_db: float) -> list[str]:
    """A note for each band after the first that passed at an easier bar than the default."""
    return [(f"{band_text(r['band_hz'])} passed at a bar of {r['s11_max_db']:g} dB, easier "
             f"than the gate's default {default_db:g} dB")
            for r in (v.get("bands") or [])[1:]
            if v.get("passed") and r["s11_max_db"] > default_db + 1e-9]
