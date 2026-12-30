"""Do the figures of a router brief say which boards routers fail on? (#1054)

The outcomes were recorded before the brief existed: Freerouting, KRT and Trouting on the 50
two-layer boards of #141 and the 15 four-layer boards of #658. Each figure is computed on
the stripped board and compared with plain size as a predictor of failure.

    cd kicad_mcp
    .venv/bin/python ../experiments/router_brief_1054/outcomes.py measure --out outcomes.jsonl
    .venv/bin/python ../experiments/router_brief_1054/outcomes.py report outcomes.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import backtest as bt
import router_bench_corpus as corpus
from silkrein.layout.authoring.pcb.router_brief import access, cuts, sets

BENCH = bt.REPO / "design" / "router_bench"
RUNS = {"two-layer": (BENCH / "2026-12-14-141-pcbworld-d3-pr50" / "rows.jsonl",
                      ("fr", "krt_pin", "ext:trouting")),
        "four-layer": (BENCH / "2026-12-23-658-four-layer-corpus" / "rows.jsonl",
                       ("tool:freerouting", "tool:krt", "tool:trouting"))}
#: figure -> what it is; ``connections`` is the size every other one has to beat.
FIGURES = ("connections", "tree_mm", "density", "board_fill", "fullest_cut", "fullest_cell",
           "crossings", "crossings_per_connection", "hard_pads", "class_pitch_over_pad_pitch")


def is_clean(r: dict) -> bool:
    return (bool(r.get("ok")) and "error" not in r and r.get("unconnected") == 0
            and (r.get("net_new_errors") or 0) <= 0)


def recorded() -> list[dict]:
    out = []
    for run, (path, engines) in RUNS.items():
        rows = [json.loads(x) for x in path.read_text().splitlines()]
        by: dict[str, dict] = {}
        for r in rows:
            if r.get("engine") in engines and corpus.corpus_of(r["board"]):
                by.setdefault(r["board"], {})[engines.index(r["engine"])] = is_clean(r)
        out += [{"run": run, "board": b, "clean": [e[k] for k in sorted(e)]}
                for b, e in sorted(by.items())]
    return out


def figures(row: dict) -> dict:
    pcb, _ = corpus.resolve_board(row["board"])
    with tempfile.TemporaryDirectory() as tmp:
        v = bt.stripped_view(pcb, Path(tmp))
        full, nets, order = cuts.congestion_set(v, 1), sets.nets_set(v, 0), sets.order_set(v, 0)
        kinds: Counter = Counter()
        tight = 0.0
        for part, pitch, _ in access.dense_parts(v):
            kinds.update(way for _, way in access.pad_exits(v, part, pitch))
            own = [v.of(p.net) for p in part.pads if p.net in v.nets]
            tight = max([tight, *((c["track_width"] + c["clearance"]) / pitch for c in own)])
    n = nets["signal_connections"]
    return row | {
        "connections": n, "tree_mm": nets["tree_mm"], "density": n / nets["area_mm2"],
        "board_fill": full["board_fill"],
        "fullest_cut": max((c["fill"] for c in full["fullest_cuts"]), key=cuts._full),
        "fullest_cell": max((c for r in full["map"]["rows_from_y0"] for c in r), key=cuts._full),
        "crossings": order["tree_crossings"],
        "crossings_per_connection": order["per_connection"],
        "hard_pads": sum(n for k, n in kinds.items() if k != "surface"),
        "class_pitch_over_pad_pitch": tight}


def interval(values: np.ndarray, failed: np.ndarray, base: np.ndarray) -> str:
    rng = np.random.default_rng(1054)
    auc = lambda x, i: bt.auc(list(x[i][failed[i]]), list(x[i][~failed[i]]))
    every = np.arange(len(failed))
    draws = []
    for _ in range(2000):
        i = rng.integers(0, len(failed), len(failed))
        a, b = auc(values, i), auc(base, i)
        if a is not None:
            draws.append((a, a - b))
    lo, hi = np.percentile(np.array(draws), [2.5, 97.5], axis=0)
    return (f"{auc(values, every):.3f} [{lo[0]:.3f}, {hi[0]:.3f}]   less size "
            f"{auc(values, every) - auc(base, every):+.3f} [{lo[1]:+.3f}, {hi[1]:+.3f}]")


def report(rows: list[dict]) -> None:
    for run in RUNS:
        part = [r for r in rows if r["run"] == run]
        fails = np.array([sum(not c for c in r["clean"]) for r in part])
        print(f"\n{run}: {len(part)} boards; routers that failed, 0..3: "
              f"{[int((fails == k).sum()) for k in range(4)]}")
        base = np.array([r["connections"] for r in part], float)
        for what, bad in (("two or more of three routers failed", fails >= 2),
                          ("all three failed", fails == 3)):
            if min(bad.sum(), (~bad).sum()) < 3:
                continue
            print(f"  {what}: {bad.sum()} of {len(bad)}; AUC")
            for f in FIGURES:
                x = np.array([cuts._full(r[f]) for r in part], float)
                print(f"    {f:27} {interval(x, bad, base)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    me = sub.add_parser("measure")
    me.add_argument("--out", type=Path, required=True)
    me.add_argument("--jobs", type=int, default=6)
    sub.add_parser("report").add_argument("rows", type=Path)
    a = ap.parse_args()
    if a.cmd == "report":
        report([json.loads(x) for x in a.rows.read_text().splitlines()])
        return 0
    with ProcessPoolExecutor(a.jobs) as ex, a.out.open("w") as f:
        for row in ex.map(figures, recorded()):
            f.write(json.dumps(row) + "\n")
            f.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
