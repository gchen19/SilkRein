#!/usr/bin/env python3
"""SR-1723: can a learned route-free ranker order a slate of placements the way
Freerouting does?

Two subcommands.

``build``
    Turn already-routed slates into labelled rows (one per placement) with
    :func:`placement_features.append_row`. The sources are SR-1720's cascade
    ensemble (``pf_fr.jsonl``: FR ``net_new_floor`` on each ``pre.kicad_pcb``) and
    SR-1722's intent-path nuisance census (``measure.jsonl``: the FR probe's
    unrouted count on each candidate board). The board files must still exist.

``eval``
    Leave-one-board-out: train on the other boards' slates, then rank each slate
    of the held-out board. The question is WITHIN-slate ranking, because that is
    what a selector asks. Per held-out slate it reports:

    * Kendall τ-b against the FR label;
    * top-1 regret (FR label of the predicted best minus the slate's best);
    * ``hit@m``, whether the predicted top-m contains an FR-best candidate.
      This is the SR-1722 stage-2 question: route only m candidates and still find
      the winner.

    Rankers:

    * ``random`` (exact expectation);
    * ``hpwl`` (lower is better, fixed sign);
    * ``best_single``, the one feature and sign with the best mean training τ;
    * ``ridge``, least squares with an L2 penalty on WITHIN-SLATE z-scored
      features and target, pooled over the training boards' slates.

Usage (from ``kicad_mcp/``)::

    PYTHONPATH=$PWD .venv/bin/python scripts/ranker_1723.py build ROWS.jsonl \\
        --cascade PF_FR.jsonl --cascade-dir ENS/pf --intent MEASURE.jsonl --intent-dir N1722/m
    .venv/bin/python scripts/ranker_1723.py eval ROWS.jsonl
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

from kicad_mcp.authoring.pcb.placement_features import FEATURE_NAMES, append_row  # noqa: E402

FR = "freerouting-2.2.4"


def build(a) -> int:
    out = Path(a.rows)
    n = 0
    if a.cascade:
        for line in Path(a.cascade).read_text().splitlines():
            r = json.loads(line)
            if r.get("net_new_floor") is None:
                continue
            pcb = Path(a.cascade_dir) / r["board"] / f"m{r['member']}" / r["arm"] / "pre.kicad_pcb"
            append_row(out, board=r["board"], pcb=pcb, engine=FR, slate=f"{r['board']}:cascade",
                       outcome={"unconnected": r["unconnected"], "drc_errors": r["net_new_errors"],
                                "floor": r["net_new_floor"]},
                       source="SR-1720 pf_fr", member=r["member"], arm=r["arm"],
                       placement_mean=r.get("placement_mean"))
            n += 1
    if a.intent:
        for line in Path(a.intent).read_text().splitlines():
            r = json.loads(line)
            for c in r["census"]:
                if c.get("unrouted") is None:
                    continue
                b = r["board"]
                pcb = Path(a.intent_dir) / b / f"{b}_n{c['idx']}" / f"{b}.kicad_pcb"
                append_row(out, board=b, pcb=pcb, engine=FR + " probe", slate=f"{b}:intent",
                           outcome={"unconnected": c["unrouted"], "floor": c["unrouted"]},
                           source="SR-1722 measure", member=c["member"], arm=c["pack_order"],
                           placement_mean=c.get("placement_mean"))
                n += 1
    print(f"{n} rows -> {out}")
    return 0


# --------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------

def kendall_tau_b(x, y) -> float:
    c = d = tx = ty = 0
    for i, j in combinations(range(len(x)), 2):
        dx, dy = x[i] - x[j], y[i] - y[j]
        if dx == 0 and dy == 0:
            continue
        if dx == 0:
            tx += 1
        elif dy == 0:
            ty += 1
        elif (dx > 0) == (dy > 0):
            c += 1
        else:
            d += 1
    den = math.sqrt((c + d + tx) * (c + d + ty))
    return (c - d) / den if den else 0.0


def _matrix(rows, names):
    """Feature matrix with ``None`` imputed to the column median of these rows."""
    x = np.array([[r["features"].get(n) if r["features"].get(n) is not None else np.nan
                   for n in names] for r in rows], dtype=float)
    med = np.nanmedian(np.where(np.isnan(x), np.nan, x), axis=0)
    idx = np.where(np.isnan(x))
    x[idx] = np.take(np.nan_to_num(med), idx[1])
    return x


def _z(x):
    sd = x.std(axis=0)
    return (x - x.mean(axis=0)) / np.where(sd > 0, sd, 1.0)


def slates_of(rows):
    by = defaultdict(list)
    for r in rows:
        by[r["slate"]].append(r)
    return {k: v for k, v in by.items() if len({r["outcome"]["floor"] for r in v}) > 1}


def metrics(pred, y, ms=(1, 2, 4, 6, 8)) -> dict:
    pred, y = np.asarray(pred, float), np.asarray(y, float)
    best = y.min()
    order = np.argsort(pred, kind="stable")
    out = {"tau": kendall_tau_b(pred, y),
           "regret": float(y[order[0]] - best)}
    for m in ms:
        out[f"hit@{m}"] = float((y[order[:m]] == best).any())
    return out


def random_expectation(y, ms=(1, 2, 4, 6, 8)) -> dict:
    y = np.asarray(y, float)
    n, k = len(y), int((y == y.min()).sum())
    out = {"tau": 0.0, "regret": float(y.mean() - y.min())}
    for m in ms:
        out[f"hit@{m}"] = 1.0 - (math.comb(n - k, m) / math.comb(n, m) if m <= n - k else 0.0)
    return out


def fit_ridge(train_slates, names, alpha):
    xs, ys = [], []
    for rows in train_slates:
        xs.append(_z(_matrix(rows, names)))
        y = np.array([r["outcome"]["floor"] for r in rows], float)
        ys.append((y - y.mean()) / (y.std() or 1.0))
    x, y = np.vstack(xs), np.concatenate(ys)
    w = np.linalg.solve(x.T @ x + alpha * np.eye(x.shape[1]), x.T @ y)
    return w


def evaluate(a) -> int:
    rows = [json.loads(ln) for ln in Path(a.rows).read_text().splitlines() if ln.strip()]
    slates = slates_of(rows)
    names = [n for n in FEATURE_NAMES
             if len({(r["features"].get(n)) for r in rows}) > 1]
    boards = sorted({s.split(":")[0] for s in slates})
    print(f"{len(rows)} rows, {len(slates)} informative slates over {len(boards)} boards, "
          f"{len(names)} varying features\n")
    results = defaultdict(list)       # ranker -> [metrics per held-out slate]
    per_slate = []
    for hb in boards:
        train = [v for k, v in slates.items() if not k.startswith(hb + ":")]
        test = {k: v for k, v in slates.items() if k.startswith(hb + ":")}
        # best single feature + sign, chosen on TRAINING slates only
        taus = {}
        for j, n in enumerate(names):
            for sgn in (1, -1):
                t = [kendall_tau_b(sgn * _matrix(s, names)[:, j],
                                   [r["outcome"]["floor"] for r in s]) for s in train]
                taus[(n, sgn)] = float(np.mean(t))
        (bf, bs), btau = max(taus.items(), key=lambda kv: kv[1])
        ws = {al: fit_ridge(train, names, al) for al in a.alphas}
        for sk, s in test.items():
            y = [r["outcome"]["floor"] for r in s]
            x = _matrix(s, names)
            row = {"slate": sk, "n": len(s), "y": y}
            rnd = random_expectation(y)
            results["random"].append(rnd)
            m = metrics(x[:, names.index("hpwl_mm")], y)
            results["hpwl"].append(m)
            m = metrics(bs * x[:, names.index(bf)], y)
            results["best_single"].append(m)
            row["best_single"] = f"{'+' if bs > 0 else '-'}{bf} (train tau {btau:+.2f})"
            for al, w in ws.items():
                m = metrics(_z(x) @ w, y)
                results[f"ridge a={al}"].append(m)
                row[f"ridge a={al}"] = m
            per_slate.append(row)
    keys = ["tau", "regret", "hit@1", "hit@2", "hit@4", "hit@6", "hit@8"]
    print("| ranker | " + " | ".join(f"mean {k}" for k in keys) + " |")
    print("|---|" + "---|" * len(keys))
    for name, ms in results.items():
        print(f"| {name} | " + " | ".join(f"{np.mean([m[k] for m in ms]):+.3f}"
                                          if k == "tau" else f"{np.mean([m[k] for m in ms]):.3f}"
                                          for k in keys) + " |")
    print("\nper held-out slate (ridge at the first alpha):")
    for r in per_slate:
        m = r[f"ridge a={a.alphas[0]}"]
        print(f"- {r['slate']:18s} n={r['n']:2d} y={sorted(r['y'])}  ridge tau {m['tau']:+.2f} "
              f"regret {m['regret']:.0f} hit@4 {m['hit@4']:.0f} | best_single {r['best_single']}")
    if a.weights:
        w = fit_ridge(list(slates.values()), names, a.alphas[0])
        print("\nridge weights on ALL slates (positive = predicts MORE unrouted):")
        for n, v in sorted(zip(names, w), key=lambda t: -abs(t[1])):
            print(f"  {n:22s} {v:+.3f}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("rows")
    b.add_argument("--cascade")
    b.add_argument("--cascade-dir")
    b.add_argument("--intent")
    b.add_argument("--intent-dir")
    e = sub.add_parser("eval")
    e.add_argument("rows")
    e.add_argument("--alphas", type=float, nargs="+", default=[10.0, 1.0, 100.0])
    e.add_argument("--weights", action="store_true")
    a = ap.parse_args(argv)
    return build(a) if a.cmd == "build" else evaluate(a)


if __name__ == "__main__":
    sys.exit(main())
