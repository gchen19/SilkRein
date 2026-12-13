"""SR-3394 — do real-part L-match models change the antenna tools' verdicts?

A STUDY script (no solver, no product import changes). For every eval-round
board that ``openems_synthesize_ifa`` emitted WITH a lumped match and the gate
graded ``match: "lumped"``, plus several unmatched boards where the SR-95
synthesizer is asked to pick a network, it cascades the network onto the
recorded Z(f) with each model in :mod:`parts` and grades it with the repo's own
graders (``antenna_gate.antenna_verdict`` for the gate, ``band_coverage`` via
``grade_network_on_sweep`` for the tuner). It also re-runs the candidate search
with the real-part models, measures the antenna-plane impedance error each
model is equivalent to, and sweeps a pad / via sensitivity.

Run (scratch venv with scikit-rf; the repo's packages on PYTHONPATH):

    MURATA_S2P_DIR=<unpacked murata libs> EVALS_CACHE=~/.cache/kicad-mcp-evals \\
    PYTHONPATH=$(ls -d packages/*/src | tr '\\n' :) \\
    <venv>/bin/python kicad_mcp/scripts/real_part_match_3394/experiment.py out.json
"""
from __future__ import annotations

import glob
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parts  # noqa: E402

from silkroute.em.openems.antenna_gate import antenna_verdict  # noqa: E402
from silkroute.em.openems.ifa_coverage import band_coverage  # noqa: E402
from silkroute.em.openems.ifa_lumped_match import (  # noqa: E402
    grade_network_on_sweep,
    l_match_candidates,
    label_of,
    sweep_of,
)

CACHE = os.path.expanduser(os.environ.get("EVALS_CACHE", "~/.cache/kicad-mcp-evals"))
EXTRA = os.path.expanduser(os.environ.get(
    "EXTRA_RUNS", "~/SilkRoute-worktrees/ctl-2980-rerun-ad/evals/runs"))
Z0 = 50.0
MODELS = parts.MODELS
# (pF per signal pad, nH of the shunt part's ground via). 0.04 pF is a 0.6 mm
# 0402 pad over the eval boards' 1.0 mm FR4 (eps 4.4) ground with ~2.5x
# fringing; 0.1-0.3 pF is the brief's range (thin 4-layer stacks); 0.7 nH is a
# 0.3 mm via through 1.0 mm (0.2 h (ln(4h/d) + 1)).
PAD_CASES = ((0.04, 0.0), (0.1, 0.0), (0.2, 0.0), (0.3, 0.0), (0.0, 0.3),
             (0.0, 0.7), (0.04, 0.7))
E24 = (1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6,
       3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1)


# ------------------------------------------------------------------ cascade
def cascade(f, z_load, elements, model="ideal", pad_pf=0.0, via_nh=0.0):
    """Z_in through ``elements`` (source -> antenna). ``pad_pf`` adds that
    shunt capacitance per signal pad at the node it lands on (a series part
    has two, a shunt part one); ``via_nh`` sits in series with a shunt part
    (its ground via)."""
    f = np.asarray(f, float)
    w = 2 * np.pi * f
    z = np.asarray(z_load, complex).copy()
    pads = 0

    def par(a, b):
        return a * b / (a + b)

    for el in reversed(elements):
        ze = parts.element_z(el, f, model)
        if el["role"] == "shunt":
            pads += 1
            z = par(z, ze + 1j * w * via_nh * 1e-9)
        else:
            pads += 1
            if pad_pf:
                z = par(z, 1 / (1j * w * pads * pad_pf * 1e-12))
            z = z + ze
            pads = 1
    if pad_pf:
        z = par(z, 1 / (1j * w * pads * pad_pf * 1e-12))
    return z


def network_efficiency(f, z_load, elements, model="ideal", pad_pf=0.0, via_nh=0.0):
    """P_load / P_in of the network alone (its dissipation; mismatch aside):
    walk antenna -> source carrying V and I."""
    f = np.asarray(f, float)
    w = 2 * np.pi * f
    v = np.asarray(z_load, complex).copy()       # I_load = 1 A
    i = np.ones_like(v)
    p_load = np.real(v * np.conj(i))
    for el in reversed(elements):
        ze = parts.element_z(el, f, model)
        if el["role"] == "shunt":
            i = i + v / (ze + 1j * w * via_nh * 1e-9)
        else:
            v = v + i * ze
    return p_load / np.real(v * np.conj(i))


def skrf_cascade(f, z_load, elements, model="ideal"):
    """The same Z_in, built as scikit-rf two-ports and cascaded with ``**`` —
    the cross-check that the 15-line in-house cascade is exact."""
    import skrf
    freq = skrf.Frequency.from_f(np.asarray(f, float), unit="Hz")
    n = len(f)
    net = None
    for el in elements:                                   # source -> antenna
        ze = parts.element_z(el, np.asarray(f, float), model)
        abcd = np.zeros((n, 2, 2), complex)
        abcd[:, 0, 0] = abcd[:, 1, 1] = 1
        if el["role"] == "series":
            abcd[:, 0, 1] = ze
        else:
            abcd[:, 1, 0] = 1 / ze
        two = skrf.Network(frequency=freq, s=skrf.network.a2s(abcd, Z0), z0=Z0)
        net = two if net is None else net ** two
    zl = np.asarray(z_load, complex)
    load = skrf.Network(frequency=freq, s=((zl - Z0) / (zl + Z0)).reshape(n, 1, 1), z0=Z0)
    return (net ** load).z[:, 0, 0]


def s11_db(z):
    return 20 * np.log10(np.maximum(np.abs((z - Z0) / (z + Z0)), 1e-12))


def grade(f, zin, *, f0, band, bar, tol):
    v = antenna_verdict(f, zin.real, zin.imag, f0_hz=f0, band_hz=band, z_ref_ohm=Z0,
                        s11_max_db=bar, resonance_tol_pct=tol)
    cov = v.get("coverage") or {}
    k0 = int(np.argmin(np.abs(f - f0)))
    inb = (f >= min(band)) & (f <= max(band))
    return {"passed": bool(v["passed"]), "covered_frac": cov.get("covered_frac"),
            "inband_pass": bool(np.max(s11_db(zin)[inb]) <= bar),
            "worst_db": cov.get("worst_db"), "s11_f0_db": round(float(s11_db(zin)[k0]), 2),
            "reasons": v["reasons"]}


def tuner_grade(f, zin, *, f0, band, bar):
    s = s11_db(zin)
    c = band_coverage(f, s, bar_db=bar, band_hz=list(band), f0_hz=f0)
    return {"covered_frac": c.get("covered_frac"), "worst_db": c.get("worst_db")}


def equivalent_z_error(f, z_ant, elements, model, f0, **kw):
    """The antenna-plane impedance error a real-part model is worth: invert
    the IDEAL network on the real-part Z_in at f0 and compare with Z_ant(f0).
    Comparable with the tuner's ROBUST_Z_OHM = 2.5 ohm (SR-2763)."""
    k0 = int(np.argmin(np.abs(f - f0)))
    zin = cascade(f[k0:k0 + 1], z_ant[k0:k0 + 1], elements, model, **kw)[0]
    w = 2 * np.pi * f[k0]
    z = zin
    for el in elements:                    # peel source -> antenna, ideal
        ze = (1j * w * el["value_si"] if el["kind"] == "L"
              else 1 / (1j * w * el["value_si"]))
        z = 1 / (1 / z - 1 / ze) if el["role"] == "shunt" else z - ze
    return float(abs(z - z_ant[k0])), [round(float(z.real), 2), round(float(z.imag), 2)]


# ------------------------------------------------------------------ data
def _load(p):
    with open(p) as fh:
        return json.load(fh)


def discover():
    """Every eval-round workdir with a tuner record and a gate verdict."""
    rows = []
    roots = glob.glob(os.path.join(CACHE, "round*_runs", "**", "workdir", "*.ifa_result.json"),
                      recursive=True)
    roots += glob.glob(os.path.join(EXTRA, "antenna_*", "*", "workdir", "*.ifa_result.json"))
    for rf in sorted(roots):
        stem = rf[: -len(".ifa_result.json")]
        rec = _load(rf)["result"]
        sw = sweep_of((rec.get("best") or {}).get("resonance"))
        if sw is None:
            continue
        vf, zf = stem + ".antenna_verdict.json", stem + ".antenna_zin.json"
        gate = next(iter(_load(vf)["antennas"].values())) if os.path.exists(vf) else None
        zin = next(iter(_load(zf)["antennas"].values())) if os.path.exists(zf) else None
        rnd = (rf.split("round")[1].split("_runs")[0] if "_runs" in rf else "2980-rerun")
        rows.append({"round": rnd, "scenario": os.path.basename(stem), "path": rf,
                     "rec": rec, "sweep": sw, "gate": gate, "zin": zin})
    return rows


ROUND_NAME = {"2416": "r3", "2489": "r4", "2539": "r5", "2683": "r6", "2774": "r7",
              "2882": "r8", "2980": "r9", "2980-rerun": "r9-rerun"}


def gate_sweep(row, z_tuner_f0):
    """The gate's Z(f): the SR-2951 sidecar when recorded, else the tuner sweep
    plus the gate-minus-tuner offset at f0 (the SR-2763 proxy)."""
    if row["zin"]:
        z = row["zin"]
        return (np.asarray(z["freq_hz"], float),
                np.asarray(z["re"], float) + 1j * np.asarray(z["im"], float), "sidecar")
    lm = (row["gate"] or {}).get("lumped_match") or {}
    zp = lm.get("z_port_at_f0_ohm")
    if not zp:
        return None
    f, z = row["sweep"]
    off = complex(*zp) - z_tuner_f0
    return f, z + off, f"proxy (tuner + {off.real:+.2f}{off.imag:+.2f}j ohm)"


# ------------------------------------------------------------------ studies
def shifted(f, z, d):
    fs = f / (1 + d)
    return np.interp(fs, f, z.real) + 1j * np.interp(fs, f, z.imag)


def robustness(f, z, els, model, *, f0, band, bar):
    """The tuner's SR-2625 / SR-2763 checks, evaluated through ``model``."""
    cov = []
    for d in np.linspace(-0.03, 0.03, 7):
        cov.append(tuner_grade(f, cascade(f, shifted(f, z, d), els, model),
                               f0=f0, band=band, bar=bar)["covered_frac"] or 0.0)
    nominal = cov[3]
    gains = []
    for k in range(12):
        zz = z + 2.5 * np.exp(2j * np.pi * k / 12)
        m = tuner_grade(f, cascade(f, zz, els, model), f0=f0, band=band, bar=bar)["covered_frac"] or 0
        b = tuner_grade(f, zz, f0=f0, band=band, bar=bar)["covered_frac"] or 0
        gains.append(m - b)
    return {"shift_min": round(min(cov), 4), "fragile": bool(nominal > 0 and min(cov) < 0.5 * nominal),
            "gain_min": round(min(gains), 4), "gain_holds": bool(min(gains) > 0)}


def e24_neighbours(v, kind, n=3):
    unit = 1e-12 if kind == "C" else 1e-9
    x = v / unit
    grid = sorted({round(m * 10 ** e, 4) for e in (-1, 0, 1, 2) for m in E24})
    lo, hi = parts.BUILD_RANGE[kind]
    grid = [g for g in grid if lo <= g <= hi]
    i = int(np.argmin([abs(math.log(g / x)) for g in grid]))
    return [g * unit for g in grid[max(0, i - n): i + n + 1]]


def rank_key(g):
    return (-(g["covered_frac"] or 0.0), g["worst_db"] if g["worst_db"] is not None else 0.0)


def search(f, z, cands, model, *, f0, band, bar):
    """Best network over each ideal candidate's topology with both values
    moved up to 3 E24 steps, graded through ``model`` on the tuner sweep."""
    best = None
    for c in cands:
        a, b = c["elements"]
        for va in e24_neighbours(a["value_si"], a["kind"]):
            for vb in e24_neighbours(b["value_si"], b["kind"]):
                els = [{**a, "value_si": va, "label": label_of(a["kind"], va)},
                       {**b, "value_si": vb, "label": label_of(b["kind"], vb)}]
                try:
                    g = tuner_grade(f, cascade(f, z, els, model), f0=f0, band=band, bar=bar)
                except LookupError:
                    continue
                if best is None or rank_key(g) < rank_key(best[1]):
                    best = (els, g)
    return best


def main(out_path):
    rows = discover()
    out = {"matched": [], "unmatched": [], "pads": [], "search": [], "zerr": [],
           "parts": {}, "gjm15_fit": parts.fit_gjm15(), "dupes": []}
    seen = {}
    for row in rows:
        rec, gate = row["rec"], row["gate"]
        lm = rec.get("lumped_match") or {}
        bm = (rec.get("board") or {}).get("match")
        f, z = row["sweep"]
        f0 = lm.get("f0_hz") or (gate or {}).get("f0_hz")
        band = lm.get("band_hz") or (gate or {}).get("band_hz")
        thr = (gate or {}).get("thresholds") or {}
        bar = lm.get("bar_db") or thr.get("s11_max_db")
        tol = thr.get("resonance_tol_pct", 5.0)
        if not (f0 and band and bar):
            continue
        k0 = int(np.argmin(np.abs(f - f0)))
        name = f"{ROUND_NAME.get(row['round'], row['round'])} {row['scenario'].replace('_ifa', '')}"
        els = (bm or {}).get("elements") or lm.get("elements")
        matched_gate = bool(gate and gate.get("match") == "lumped")
        if lm.get("z_at_f0_ohm"):
            assert abs(complex(*lm["z_at_f0_ohm"]) - z[k0]) < 0.05, (name, lm["z_at_f0_ohm"], z[k0])
        key = (row["scenario"], tuple((e["label"], e["role"]) for e in els or []),
               (gate or {}).get("coverage", {}).get("worst_db"))
        if key in seen and matched_gate:
            out["dupes"].append({"case": name, "same_as": seen[key]})
            continue
        seen[key] = name
        gs = gate_sweep(row, z[k0]) if gate else None
        if matched_gate and els:
            entry = {"case": name, "elements": [f"{e['label']} {e['role']}" for e in els],
                     "f0_hz": f0, "band_hz": band, "bar_db": bar,
                     "recorded_gate": {"passed": gate["passed"],
                                       "covered_frac": gate["coverage"]["covered_frac"],
                                       "worst_db": gate["coverage"]["worst_db"]},
                     "recorded_tuner": {"covered_frac": (lm.get("matched") or {}).get("covered_frac"),
                                        "worst_db": (lm.get("matched") or {}).get("worst_db")},
                     "gate_source": gs[2] if gs else None, "models": {}}
            for m in MODELS:
                try:
                    tz = tuner_grade(f, cascade(f, z, els, m), f0=f0, band=band, bar=bar)
                    gz = grade(gs[0], cascade(gs[0], gs[1], els, m), f0=f0, band=band,
                               bar=bar, tol=tol) if gs else None
                    rb = robustness(f, z, els, m, f0=f0, band=band, bar=bar)
                    zerr = equivalent_z_error(f, z, els, m, f0)
                except LookupError as exc:
                    entry["models"][m] = {"error": str(exc)}
                    continue
                eta = network_efficiency(f, z, els, m)
                inb = (f >= min(band)) & (f <= max(band))
                info: dict = {}
                for el in els:
                    parts.element_z(el, f[:2], m, info)
                dz = float(np.max(np.abs(skrf_cascade(f, z, els, m) - cascade(f, z, els, m))))
                entry["models"][m] = {"tuner": tz, "gate": gz, "robust": rb,
                                      "skrf_max_abs_dz_ohm": dz,
                                      "s2p_files": info.get("parts"),
                                      "z_err_ohm": round(zerr[0], 2),
                                      "loss_db_f0": round(float(-10 * np.log10(eta[k0])), 3),
                                      "loss_db_max_inband": round(float(-10 * np.log10(eta[inb].min())), 3)}
            # pad / via sensitivity on the gate sweep (ideal parts, then S2P)
            for m in ("ideal", "s2p_lqw"):
                for pad, via in PAD_CASES:
                    try:
                        gz = grade(gs[0], cascade(gs[0], gs[1], els, m, pad, via), f0=f0,
                                   band=band, bar=bar, tol=tol) if gs else None
                        zerr = equivalent_z_error(f, z, els, m, f0, pad_pf=pad, via_nh=via)
                    except LookupError:
                        continue
                    out["pads"].append({"case": name, "model": m, "pad_pf": pad, "via_nh": via,
                                        "gate": gz, "z_err_ohm": round(zerr[0], 2)})
            out["matched"].append(entry)
        # synthesizer: what it picks ideal vs through each real model
        cands = l_match_candidates(f, z, f0_hz=f0, band_hz=band, bar_db=bar)
        if cands["ok"]:
            c2 = [c for c in cands["candidates"] if c["buildable"]][:4]
            pick = c2[0]["elements"] if c2 else None
            srow = {"case": name, "emitted": bool(matched_gate), "ideal_pick":
                    [f"{e['label']} {e['role']}" for e in pick] if pick else None, "models": {}}
            for m in MODELS:
                if not pick:
                    break
                try:
                    as_is = tuner_grade(f, cascade(f, z, pick, m), f0=f0, band=band, bar=bar)
                except LookupError:
                    continue
                best = search(f, z, c2, m, f0=f0, band=band, bar=bar)
                if m == "ideal":
                    ideal_best = best[0]
                ib = tuner_grade(f, cascade(f, z, ideal_best, m), f0=f0, band=band, bar=bar)
                eta = network_efficiency(f, z, best[0], m)
                inb = (f >= min(band)) & (f <= max(band))
                srow["models"][m] = {
                    "ideal_pick_through_model": as_is,
                    "ideal_best_through_model": ib,
                    "best_loss_db_max_inband": round(float(-10 * np.log10(eta[inb].min())), 3),
                    "best_pick": [f"{e['label']} {e['role']}" for e in best[0]],
                    "best": best[1]}
            out["search"].append(srow)
            if not matched_gate and gs is not None and pick:
                urow = {"case": name, "network": srow["ideal_pick"], "gate_source": gs[2],
                        "bare_gate": grade(gs[0], gs[1], f0=f0, band=band, bar=bar, tol=tol),
                        "models": {}}
                for m in MODELS:
                    try:
                        urow["models"][m] = grade(gs[0], cascade(gs[0], gs[1], pick, m), f0=f0,
                                                  band=band, bar=bar, tol=tol)
                    except LookupError:
                        pass
                out["unmatched"].append(urow)
    for l_nh in (0.91, 1.0, 1.2, 1.6, 1.8, 2.2, 3.0, 5.6, 6.2, 6.8, 22):
        out["parts"][str(l_nh)] = parts.l_part_card(l_nh)
    with open(out_path, "w") as fh:
        json.dump(out, fh, indent=1, default=float)
    return out


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "real_part_match_3394.json")
