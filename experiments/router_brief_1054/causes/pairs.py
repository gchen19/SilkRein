"""How much of each pair by name runs side by side: the routers and the person (#1054).

    pairs.py <work> <out.jsonl> [--form given] [--jobs 3]

Only pairs that both the router and the person connected with track are counted.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean, median
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "kicad_mcp/scripts")]


def segments(routes: Path, names: list[str]) -> list:
    if not routes.exists():
        return []
    return [SimpleNamespace(net=names[n], layer=ly, a=(x, y), b=(x2, y2), width=w,
                            length=((x - x2) ** 2 + (y - y2) ** 2) ** 0.5)
            for n, ly, x, y, x2, y2, w in json.loads(routes.read_text())["tracks"]]


def board(job: tuple[str, str, str, str]) -> list[dict]:
    import backtest as bt
    work, name, source, form = Path(job[0]), *job[1:]
    names = [n["name"] for n in json.loads(
        (work / "boards" / name / "full.json").read_text())["nets"]]
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        v = bt.stripped_view(Path(source), Path(tmp))
        drawn = {"person": bt.human(Path(source), v)[0]}
        for w in json.loads((work / "key.json").read_text()):
            drawn[w] = segments(work / "routers" / w / "last" / f"{name}.{form}.routes.json", names)
        for who, segs in drawn.items():
            by: dict[str, list] = {}
            for s in segs:
                by.setdefault(s.net, []).append(s)
            for a, b in v.pairs:
                if a in by and b in by:
                    long = [sum(s.length for s in by[n]) for n in (a, b)]
                    out.append({"board": name, "who": who, "pair": [a, b],
                                "beside": round(bt._beside(by[a], by[b],
                                                           2.5 * v.of(a)["clearance"]), 3),
                                "mm": [round(x, 2) for x in long]})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work", type=Path), ap.add_argument("out", type=Path)
    ap.add_argument("--form", default="given")
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args()
    import router_bench_corpus as corpus
    root = corpus.cache_root()
    jobs = [(str(a.work), b["name"], str(root / b["list"] / b["board"] / "board.kicad_pcb"), a.form)
            for b in json.loads((HERE / "chosen.json").read_text())["boards"] if b["name"] != "c02"]
    with ProcessPoolExecutor(a.jobs) as pool:
        rows = [r for part in pool.map(board, jobs) for r in part]
    a.out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    person = {(r["board"], *r["pair"]): r for r in rows if r["who"] == "person"}
    print(f"{len(person)} pairs drawn by people on {len({k[0] for k in person})} boards")
    print("who     pairs  beside: median  mean  at least half | person, same pairs | "
          "lengths differ by, median mm: router, person")
    for who in sorted({r["who"] for r in rows} - {"person"}) + ["all"]:
        mine = [(r, person[k]) for r in rows if (who == "all" or r["who"] == who)
                and r["who"] != "person" and (k := (r["board"], *r["pair"])) in person]
        if mine:
            (x, y), n = zip(*((r["beside"], p["beside"]) for r, p in mine), strict=True), len(mine)
            d = [median(abs(r["mm"][0] - r["mm"][1]) for r in side)
                 for side in zip(*mine, strict=True)]
            half = [sum(i >= 0.5 for i in side) / n for side in (x, y)]
            print(f"{who:6} {n:6} {median(x):15.2f} {mean(x):6.2f} {half[0]:14.0%}"
                  f" | {median(y):.2f} {mean(y):.2f} {half[1]:.0%}"
                  f" | {d[0]:.2f} {d[1]:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
