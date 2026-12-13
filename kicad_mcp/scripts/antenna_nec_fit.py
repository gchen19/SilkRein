"""SR-3395 — does one dielectric scale factor map NEC-2 onto openEMS?

Reads the ``antenna_nec_vs_openems`` row files and reports, for the ratio
``k = f_openems / f_nec_free_space``:

* the spread of k (one constant eps_eff = 1 / k**2 would need it flat);
* the error of predicting each openEMS resonance from its NEC resonance with
  (a) the k fitted on the SR-583 reference arm alone (22.71 mm), (b) the global
  mean k, (c) leave-one-out linear fits of k against simple substrate
  features (h / w, h / lambda, folded or not).

    python antenna_nec_fit.py rows_a.json rows_b.json
"""
from __future__ import annotations

import json
import sys

import numpy as np


def main(paths: list[str]) -> None:
    rows = []
    for p in paths:
        rows += [r for r in json.load(open(p)) if r.get("k")]
    k = np.array([r["k"] for r in rows])
    f_o = np.array([r["f_openems_hz"] for r in rows])
    f_n = np.array([r["f_nec_hz"] for r in rows])
    ref = [r for r in rows if r.get("id") == "arm22.71"]
    k_ref = ref[0]["k"] if ref else float(np.median(k))
    print(f"n={len(rows)}  k mean {k.mean():.4f}  sd {k.std():.4f}  "
          f"min {k.min():.4f}  max {k.max():.4f}  -> eps_eff {1 / k.max()**2:.2f}..{1 / k.min()**2:.2f}")

    def err(pred):
        e = 100 * (pred / f_o - 1)
        return e, float(np.sqrt(np.mean(e**2))), float(np.max(np.abs(e)))

    _, rms, mx = err(k_ref * f_n)
    print(f"(a) k from the 22.71 mm reference ({k_ref:.4f}): rms {rms:.2f} %  max {mx:.2f} %")
    _, rms, mx = err(k.mean() * f_n)
    print(f"(b) global mean k: rms {rms:.2f} %  max {mx:.2f} %")
    feats = np.array([[1.0, r["h_mm"] / r["w_mm"],
                       r["h_mm"] / (299_792_458.0 / r["f_openems_hz"] * 1e3),
                       1.0 if r.get("meander") else 0.0] for r in rows])
    for cols, name in (([0, 1], "k ~ h/w"), ([0, 2], "k ~ h/lambda"),
                       ([0, 1, 3], "k ~ h/w + folded"), ([0, 1, 2, 3], "k ~ all")):
        pred = np.empty(len(rows))
        for i in range(len(rows)):
            msk = np.arange(len(rows)) != i
            beta, *_ = np.linalg.lstsq(feats[msk][:, cols], k[msk], rcond=None)
            pred[i] = feats[i, cols] @ beta
        _, rms, mx = err(pred * f_n)
        print(f"(c) leave-one-out {name:18s}: rms {rms:.2f} %  max {mx:.2f} %")
    # (d) one openEMS solve per family calibrates k; NEC predicts the rest of it
    fam = np.array([r["set"] if r["set"] != "best" else r["id"] for r in rows])
    errs = []
    for f in sorted(set(fam)):
        idx = np.flatnonzero(fam == f)
        if len(idx) < 3:
            continue
        for i in idx:
            others = [j for j in idx if j != i]
            errs.append(100 * (np.mean(k[others]) * f_n[i] / f_o[i] - 1))
        o, n_ = f_o[idx], f_n[idx]
        rank_o, rank_n = np.argsort(np.argsort(o)), np.argsort(np.argsort(n_))
        rho = 1 - 6 * np.sum((rank_o - rank_n) ** 2) / (len(idx) * (len(idx) ** 2 - 1))
        print(f"(d) family {f[-30:]:30s} n={len(idx)}  k {k[idx].min():.3f}..{k[idx].max():.3f}  "
              f"Spearman(f_oe, f_nec) {rho:.3f}")
    if errs:
        e = np.array(errs)
        print(f"(d) leave-one-out, k = mean of the rest of its family: rms {np.sqrt(np.mean(e**2)):.2f} %"
              f"  max {np.abs(e).max():.2f} %  (n={len(e)})")
    print("\nper case:")
    for r, e in zip(rows, err(k_ref * f_n)[0], strict=True):
        print(f"  {r['set']:8s} {r['id'][-46:]:46s} f_oe {r['f_openems_hz'] / 1e6:8.1f}  "
              f"f_nec {r['f_nec_hz'] / 1e6:8.1f}  k {r['k']:.4f}  err@k_ref {e:+6.2f} %  "
              f"R oe {r.get('r_openems_ohm')}  R nec {r.get('r_nec_ohm') or 0:.1f}  "
              f"cpu {r.get('nec_cpu_s')} s")


if __name__ == "__main__":
    main(sys.argv[1:])
