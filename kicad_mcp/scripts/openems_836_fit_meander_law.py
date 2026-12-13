#!/usr/bin/env python
"""Issue SR-836 — fit the meander frequency law to the sweep, and grade the fit.

Reads ``design/data/openems_836_meander_sweep.json`` and answers three
questions in order. The order matters: each one can invalidate the next.

1. **Which points are admissible?** A run is evidence only if the engine
   decayed, the port stayed passive, the resonance was found inside the search
   window by the *series* detector, and the feed was actually connected to the
   radiator (SR-991). Everything else is reported and dropped, never averaged in.
2. **What is the constant?** The straight-arm controls fix
   ``C = f_res x (L + H)`` on this board, with no fold involved.
3. **What is eta?** For each folded point, invert
   ``f_res x (L_eff + H) = C`` with ``L_eff = span + eta x limb`` for the
   ``eta`` that point implies. The law is only useful if that ``eta`` is
   roughly the same number across the sweep — so the spread IS the result, and
   the per-series breakdown says what it depends on.

Usage (from ``kicad_mcp/``)::

    PYTHONPATH=$PWD .venv/bin/python scripts/openems_836_fit_meander_law.py
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = (Path(__file__).resolve().parents[2] / "design" / "data"
       / "openems_836_meander_sweep.json")

#: Series membership, for the per-axis breakdown. A point may be in more than
#: one (the hub is in all three).
SERIES = {
    "A_length": ["L085_n8_a4", "L100_n8_a4", "L115_n8_a4", "L130_n8_a4"],
    "B_fold_depth": ["L100_n8_a0", "L100_n8_a2", "L100_n8_a4", "L100_n8_a6"],
    "C_limbs_at_constant_compression": ["L100_n4_a8", "L100_n8_a4",
                                        "L100_n12_a2667"],
}

_GOOD_VERDICTS = {"decayed", "healthy", "reached_end_criteria"}


def admissible(r: dict) -> tuple[bool, str]:
    """Grade the RUN before the physics. Returns ``(ok, why_not)``."""
    if not r.get("ok"):
        return False, f"solve failed: {r.get('error')}"
    con = r.get("connectivity") or {}
    if con.get("feed") is False or con.get("short") is False:
        return False, "feed or short not connected to the radiator (SR-991)"
    if r.get("passive_ok") is False:
        return False, f"|S11| reached {r.get('s11_max_db')} dB — passive gain"
    if not r.get("resonance_in_window"):
        return False, "resonance not inside the search window"
    if r.get("f_res_from") in ("argmin_s11_fallback", "im_z_anti_crossing"):
        return False, f"resonance from {r['f_res_from']}, not the series mode"
    verdict = (r.get("engine_health") or {}).get("verdict")
    if verdict not in _GOOD_VERDICTS:
        return False, f"engine verdict {verdict!r} — a marginal run is not a run"
    return True, ""


def _grade(runs: dict) -> tuple[dict, dict]:
    """Split the sweep into admissible evidence and reported rejects."""
    good, bad = {}, {}
    for pid, r in runs.items():
        ok, why = admissible(r)
        if ok:
            good[pid] = r
        else:
            bad[pid] = why
    print("=" * 78)
    print("ADMISSIBILITY")
    print("=" * 78)
    for pid in sorted(runs):
        mark = "ok  " if pid in good else "DROP"
        print(f"  [{mark}] {pid:<16} {bad.get(pid, '')}")
    return good, bad


def _constant(good: dict, height: float) -> float | None:
    """``C = f_res x (L + H)`` from the straight controls — no fold involved."""
    print()
    print("=" * 78)
    print("C = f_res x (L + H), from the STRAIGHT controls (no fold involved)")
    print("=" * 78)
    cs = []
    for pid, r in sorted(good.items()):
        if r["amplitude_mm"] != 0:
            continue
        c = r["f_res_hz"] / 1e6 * (r["arm_mm"] + height)
        cs.append(c)
        print(f"  {pid:<16} arm={r['arm_mm']:6.1f}  "
              f"f_res={r['f_res_hz']/1e6:8.2f} MHz   C={c:10.1f} mm.MHz")
    if not cs:
        print("  (none yet)")
        return None
    c_mean = sum(cs) / len(cs)
    spread = (max(cs) - min(cs)) / c_mean * 100.0 if len(cs) > 1 else 0.0
    print(f"  mean C = {c_mean:.1f} mm.MHz   spread = {spread:.2f} % "
          f"over {len(cs)} control(s)")
    return c_mean


def _etas(good: dict, c_mean: float, height: float) -> dict:
    """The ``eta`` each folded point implies, one row per solve."""
    print()
    print("=" * 78)
    print("eta implied by each FOLDED point: f_res x (span + eta.limb + H) = C")
    print("=" * 78)
    print(f"  {'id':<16}{'arm':>7}{'span':>7}{'limb':>7}{'pitch':>7}"
          f"{'compr':>7}{'f_res':>10}{'L_eff':>8}{'eta':>8}")
    etas = {}
    for pid, r in sorted(good.items()):
        if r["amplitude_mm"] == 0:
            continue
        l_eff = c_mean / (r["f_res_hz"] / 1e6) - height
        etas[pid] = (l_eff - r["span_mm"]) / r["limb_copper_mm"]
        print(f"  {pid:<16}{r['arm_mm']:7.1f}{r['span_mm']:7.1f}"
              f"{r['limb_copper_mm']:7.1f}{r['pitch_mm']:7.2f}"
              f"{r['compression']:7.3f}{r['f_res_hz']/1e6:10.2f}"
              f"{l_eff:8.2f}{etas[pid]:8.3f}")
    return etas


def _breakdown(etas: dict) -> float:
    """Per-series spread — what says whether eta is a constant or a function."""
    vals = list(etas.values())
    mean = sum(vals) / len(vals)
    print()
    print(f"  eta over all {len(vals)} folded points: mean {mean:.3f}, "
          f"range {min(vals):.3f} .. {max(vals):.3f} "
          f"(absolute spread {max(vals)-min(vals):.3f})")
    print()
    print("  per series (CONSTANT or FUNCTION?):")
    for name, ids in SERIES.items():
        have = [(p, etas[p]) for p in ids if p in etas]
        if len(have) < 2:
            print(f"    {name:<34} needs >= 2 folded points, have {len(have)}")
            continue
        vs = [v for _p, v in have]
        print(f"    {name:<34} eta {min(vs):.3f} .. {max(vs):.3f}  "
              f"(spread {max(vs)-min(vs):.3f})  "
              + ", ".join(f"{p.split('_', 1)[1]}={v:.3f}" for p, v in have))
    return mean


def _residual(good: dict, etas: dict, eta: float, c_mean: float,
              height: float) -> float:
    """What a SINGLE constant eta costs in predicted frequency."""
    print()
    print(f"  residual of a SINGLE constant eta = {eta:.3f}:")
    worst = 0.0
    for pid, r in sorted(good.items()):
        if pid not in etas:
            continue
        l_eff = r["span_mm"] + eta * r["limb_copper_mm"]
        f_pred = c_mean / (l_eff + height)
        err = (f_pred / (r["f_res_hz"] / 1e6) - 1.0) * 100.0
        worst = max(worst, abs(err))
        print(f"    {pid:<16} f_pred={f_pred:8.2f} MHz  "
              f"measured={r['f_res_hz']/1e6:8.2f} MHz   {err:+6.2f} %")
    print(f"    worst |error| = {worst:.2f} %")
    return worst


def _vs_pitch(good: dict, etas: dict) -> None:
    """Is the leftover structure in ``eta`` explained by the fold's PITCH?

    The interesting comparison is between points that share a pitch while
    differing in everything else — if those agree, pitch is the variable and
    ``amplitude``/``span``/``arm`` are only along for the ride.
    """
    rows = sorted(((good[p]["pitch_mm"], good[p]["amplitude_mm"],
                    good[p]["arm_mm"], p, e) for p, e in etas.items()))
    print()
    print("  eta sorted by PITCH (the residual structure):")
    print(f"    {'pitch':>7}{'amp':>7}{'arm':>7}  {'id':<16}{'eta':>7}")
    for pitch, amp, arm, pid, e in rows:
        print(f"    {pitch:7.3f}{amp:7.2f}{arm:7.1f}  {pid:<16}{e:7.3f}")
    if len(rows) < 3:
        return
    # Least squares eta = a + b.pitch, reported with its worst residual so the
    # reader can see whether it is a law or a line through a cloud.
    n = len(rows)
    sx = sum(r[0] for r in rows)
    sy = sum(r[4] for r in rows)
    sxx = sum(r[0] * r[0] for r in rows)
    sxy = sum(r[0] * r[4] for r in rows)
    den = n * sxx - sx * sx
    if abs(den) < 1e-12:
        return
    b = (n * sxy - sx * sy) / den
    a = (sy - b * sx) / n
    worst = max(abs(e - (a + b * pitch)) for pitch, _am, _ar, _p, e in rows)
    print(f"    least squares: eta = {a:.4f} + {b:.5f} x pitch_mm   "
          f"(worst residual {worst:.3f})")
    print("    NOTE a line in pitch cannot be the whole law — it leaves the "
          "physical range [0,1] at both ends. Local fit only.")


def main() -> int:
    doc = json.loads(OUT.read_text())
    height = doc["common"]["height_mm"]
    good, _bad = _grade(doc["runs"])
    c_mean = _constant(good, height)
    if c_mean is None:
        return 0
    etas = _etas(good, c_mean, height)
    if etas:
        _residual(good, etas, _breakdown(etas), c_mean, height)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
