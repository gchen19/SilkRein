"""#150: the IFA's L match picked through real 0402 parts, ranked on delivered power.

:func:`~.ifa_lumped_match.l_match_candidates` solves the L sections of ``Z(f0)``
exactly with ideal parts and snaps each value to E24. Real parts move the best
pair: on the 5 GHz boards of rounds 4-9 the ideal pick, 0.51 pF + 3 nH, covers
56-62 % of the band once its parts, pads and via are in the cascade, and
1.3 nH + 0.2 pF covers 94-100 % (``design/openems_150_real_part_search_2026-12-25.md``).

With ``parts_model="typical_0402"`` each ideal candidate is a starting point:
every pair within :data:`NEIGHBOUR_STEPS` E24 steps of its two values is
cascaded with :mod:`.ifa_real_part`'s parts, on capacitor values that can be
bought (:func:`stock_value`), and the best of each neighbourhood is kept.

**Ranked on what reaches the antenna**, mismatch and dissipation together
(:func:`~.match_tuner.evaluate`), never on |S11| alone: through lossy parts an
|S11| ranking buys LTE-low coverage with 3 dB burnt in the inductor. The brief's
bar becomes a delivered-power bar, the power a *lossless* network delivers at
that |S11|, so a network that meets it always meets the bar on |S11| too.
"""
from __future__ import annotations

import itertools
import math

import numpy as np
from silkrein.analysis.authoring.filter_synth_values import e_series_values

from .ifa_coverage import band_coverage
from .ifa_real_part import parasitics_for_stack
from .match_tuner import Rig, evaluate, make_part

__all__ = [
    "NEIGHBOUR_STEPS",
    "cascade_parts",
    "delivered_figures",
    "neighbourhood_picks",
    "parts_rig",
    "real_part_caution",
    "rig_from_record",
    "rig_record",
    "stock_note",
    "stock_value",
]

#: How far each value moves from the ideal one, in E24 steps (SR-3394 §6).
NEIGHBOUR_STEPS = 3
#: The high-Q 0402 C0G range the capacitor model was fitted to (Murata GJM15):
#: 0.1 pF steps below 10 pF, and nothing above 47 pF.
GJM15_STEP_PF, GJM15_FINE_BELOW_PF, GJM15_TOP_PF = 0.1, 10.0, 47.0
#: The high-Q wirewound 0402 family (Murata LQW15AN): where it starts, and the
#: E24 value inside its range that it does not have.
LQW15AN_START_NH, LQW15AN_MISSING_NH = 1.5, (2.2,)
_E24 = tuple(sorted(float(f"{m * 10.0 ** d:.3g}")
                    for m in e_series_values("E24") for d in range(-1, 3)))
_FLOOR_DB = -60.0        # a delivered power below this, or none at all


# ---------------------------------------------------------------------------
# values that can be bought
# ---------------------------------------------------------------------------

def _shown(kind: str, value_si: float) -> float:
    return float(f"{value_si * (1e12 if kind == 'C' else 1e9):.6g}")


def stock_value(kind: str, value_si: float) -> float:
    """``value_si``, a capacitor below 10 pF moved to the 0.1 pF grid."""
    pf = _shown("C", value_si)
    if kind != "C" or pf >= GJM15_FINE_BELOW_PF:
        return value_si
    return float(f"{max(round(pf / GJM15_STEP_PF), 1) * GJM15_STEP_PF:.6g}") * 1e-12


def stock_note(kind: str, value_si: float) -> str | None:
    """What the BOM line needs to say about ordering this value as a high-Q
    0402 part, or ``None`` when the usual family has it."""
    v = _shown(kind, value_si)
    if kind == "C":
        if v > GJM15_TOP_PF:
            return (f"{v:g} pF is above the {GJM15_TOP_PF:g} pF where the high-Q 0402 C0G "
                    f"family (GJM15) stops: order a general C0G (GRM15) and expect more ESR")
        near = _shown("C", stock_value("C", value_si))
        if v < GJM15_FINE_BELOW_PF and abs(near - v) > 1e-6:
            return (f"{v:g} pF is not a high-Q 0402 C0G value (GJM15 steps in 0.1 pF below "
                    f"10 pF): the nearest one is {near:g} pF")
        return None
    if v < LQW15AN_START_NH:
        return (f"{v:g} nH is below the {LQW15AN_START_NH:g} nH where the high-Q wirewound "
                f"LQW15AN starts: it needs LQG15HS (multilayer, lower SRF) or Coilcraft "
                f"0402HP / 0402CS")
    if v in LQW15AN_MISSING_NH:
        return (f"LQW15AN has no {v:g} nH: it needs LQG15HS (multilayer, lower SRF) or "
                f"Coilcraft 0402HP")
    return None


def _around(kind: str, value_si: float) -> list[float]:
    """The buyable values within :data:`NEIGHBOUR_STEPS` E24 steps and, for a
    capacitor under 1 pF, at least one 0.1 pF step to each side."""
    scale = 1e12 if kind == "C" else 1e9
    at = min(range(len(_E24)), key=lambda i: abs(math.log(_E24[i] / (value_si * scale))))
    near = _E24[max(0, at - NEIGHBOUR_STEPS):at + NEIGHBOUR_STEPS + 1]
    if kind == "C" and value_si < 1e-12:
        near = (*near, value_si * scale - GJM15_STEP_PF, value_si * scale + GJM15_STEP_PF)
    return sorted({stock_value(kind, float(f"{v / scale:.6g}")) for v in near})


# ---------------------------------------------------------------------------
# one network through real parts
# ---------------------------------------------------------------------------

def parts_rig(parts_model: str, stack: tuple, z0: float) -> Rig | None:
    """What the match's parts sit in, or ``None`` for ideal parts.
    ``stack`` = ``(eps_r, h_mm)`` under the pads."""
    if parts_model == "ideal":
        return None
    eps_r, h_mm = (float(v) for v in stack)
    par = parasitics_for_stack(h_mm, eps_r)
    return Rig(model=parts_model, pad_pf=par["pad_pf"], via_nh=par["via_nh"], z0_ohm=z0)


def rig_record(rig: Rig | None) -> dict:
    """``{parts_model, parts_rig}`` for a result, read by :func:`rig_from_record`."""
    if rig is None:
        return {}
    return {"parts_model": rig.model,
            "parts_rig": {"pad_pf": rig.pad_pf, "via_nh": rig.via_nh, "z0_ohm": rig.z0_ohm}}


def rig_from_record(block: dict) -> Rig | None:
    rig = block.get("parts_rig")
    return Rig(model=block["parts_model"], **rig) if rig else None


def cascade_parts(f, z_ant, elements: list, rig: Rig) -> dict:
    """``elements`` (source → antenna) on the swept antenna: ``z_in_ohm``,
    ``delivered_db``, ``loss_db`` per frequency (:func:`~.match_tuner.evaluate`)."""
    slots = tuple(e["role"] for e in elements)
    parts = [make_part(e["kind"], float(e["value_si"])) for e in elements]
    with np.errstate(divide="ignore", invalid="ignore"):
        return evaluate(np.asarray(f, dtype=float), np.asarray(z_ant, dtype=complex),
                        slots, parts, rig)


def _lossless_s11_db(delivered_db) -> np.ndarray:
    """The |S11| at which a lossless network delivers as much."""
    p = np.minimum(10.0 ** (np.asarray(delivered_db, dtype=float) / 10.0), 1.0)
    return 10.0 * np.log10(np.maximum(1.0 - p, 1e-6))


def _delivered_db(lossless_s11_db: float | None) -> float | None:
    if lossless_s11_db is None:
        return None
    p = 1.0 - 10.0 ** (min(lossless_s11_db, 0.0) / 10.0)
    return round(max(10.0 * math.log10(p), _FLOOR_DB), 2) if p > 0 else _FLOOR_DB


def delivered_figures(f, run: dict, *, f0_hz: float, band_hz, bar_db: float) -> dict:
    """What reaches the antenna: the band covered at the delivered-power bar, the
    worst point, f0, and what the two parts keep. ``run`` is :func:`cascade_parts`."""
    f = np.asarray(f, dtype=float)
    d = np.nan_to_num(run["delivered_db"], nan=_FLOOR_DB, neginf=_FLOOR_DB, posinf=0.0)
    cov = band_coverage(f, _lossless_s11_db(d), bar_db=bar_db,
                        band_hz=list(band_hz) if band_hz else None, f0_hz=f0_hz)
    k0 = int(np.argmin(np.abs(f - f0_hz)))
    loss = np.nan_to_num(run["loss_db"], nan=0.0)
    inband = ((f >= min(band_hz)) & (f <= max(band_hz)) if band_hz
              else np.arange(f.size) == k0)
    return {
        "bar_db": _delivered_db(bar_db),
        "covered_frac": cov["covered_frac"],
        "worst_db": _delivered_db(cov["worst_db"]),
        "at_f0_db": round(float(d[k0]), 2),
        "loss_db_at_f0": round(float(loss[k0]), 3),
        "loss_db_max_in_band": round(float(loss[inband].max()), 3) if inband.any() else None,
    }


# ---------------------------------------------------------------------------
# the search
# ---------------------------------------------------------------------------

def _rank(row: dict) -> tuple:
    d = row["delivered"]
    return (0 if row["buildable"] else 1, -(d["covered_frac"] or 0.0),
            -(d["worst_db"] if d["worst_db"] is not None else d["at_f0_db"]), -d["at_f0_db"])


def _rank_kept(row: dict) -> tuple:
    """:func:`_rank` between neighbourhoods. Without a band: the bar met at f0, then the
    widest window at the bar, or 0.1 dB at f0 would buy a match far narrower than another."""
    d = row["delivered"]
    if d["covered_frac"] is not None:
        return _rank(row)
    return (0 if row["buildable"] else 1, -min(d["at_f0_db"], d["bar_db"]),
            -(row["matched"]["window_width_hz"] or 0), -d["at_f0_db"])


def neighbourhood_picks(f, z, candidates: list, *, rig: Rig, ask: dict, grade,
                        buildable) -> list:
    """The best real-part network of each ideal candidate's neighbourhood, best
    first, in the candidates' own shape. ``ask`` is ``f0_hz``, ``band_hz`` and
    ``bar_db``; ``grade(elements)`` gives a kept network's ``matched`` figures."""
    kept = []
    for cand in candidates:
        rows = []
        for values in itertools.product(*(_around(e["kind"], e["value_si"])
                                          for e in cand["elements"])):
            els = [{**e, "value_si": v, "label": make_part(e["kind"], v).label}
                   for e, v in zip(cand["elements"], values, strict=True)]
            rows.append({"elements": els, "buildable": buildable(els),
                         "delivered": delivered_figures(
                             f, cascade_parts(f, z, els, rig), **ask)})
        best = min(rows, key=_rank)
        # exact_si and the constant-load figures are the ideal start's, not this network's
        els = [{k: v for k, v in e.items() if k != "exact_si"} for e in best["elements"]]
        kept.append({**cand, "elements": els,
                     "network": {"q_loaded": cand["network"]["q_loaded"]},
                     "buildable": best["buildable"], "buildable_0402": best["buildable"],
                     "delivered": best["delivered"], "matched": grade(best["elements"]),
                     "searched": len(rows),
                     "ideal_start": [e["label"] for e in cand["elements"]]})
    kept.sort(key=_rank_kept)
    return kept


def real_part_caution(block: dict) -> str | None:
    """The warning that goes out with an emitted match on which ideal and real
    parts disagree about the bar, or with a part that self-resonates near the band."""
    rp = block.get("real_part") or {}
    if not rp.get("sensitive"):
        return None
    return (f"the emitted match is REAL-PART SENSITIVE ({rp['parts_model']}): "
            f"{'; '.join(rp['triggers'])}. It is on the board because, with real parts, more "
            f"power reaches the antenna than without it. openems_antenna_gate's `passed` grades "
            f"ideal parts: read its lumped_match.real_part with "
            f"parts_model=\"{rp['parts_model']}\", and measure a board before "
            f"ordering the reel")
