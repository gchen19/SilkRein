"""The marks of the trial for the copper that people drew (#1054): is the grader fair?

    person.py <work> <out.jsonl> [--jobs 4]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "pilot"),
                str(HERE.parents[2] / "kicad_mcp/scripts")]


def one(job: tuple[str, str, str]) -> dict:
    import backtest as bt
    import judge
    import scan
    name, source, folder = job[0], Path(job[1]), Path(job[2])
    with tempfile.TemporaryDirectory() as tmp:
        v = bt.stripped_view(source, Path(tmp))
        number = {n: k for k, n in enumerate(v.nets)}
        vias = [[number[x.net], *x.at, x.size, x.drill] for x in bt.human(source, v)[1]
                if x.net in number]
        got, _ = judge.judge(folder, {"tracks": scan.person(source, v), "vias": vias})
    return {"board": name} | got


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work", type=Path), ap.add_argument("out", type=Path)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    import router_bench_corpus as corpus
    jobs = [(b["name"], str(corpus.cache_root() / b["list"] / b["board"] / "board.kicad_pcb"),
             str(a.work / "boards" / b["name"]))
            for b in json.loads((HERE / "boards.json").read_text())["boards"]]
    with ProcessPoolExecutor(a.jobs) as pool, a.out.open("w") as out:
        for r in pool.map(one, jobs):
            out.write(json.dumps(r) + "\n")
            print(r["board"], f"{r['open']} open, {r['new_errors']} errors, "
                  f"{r['pair_faults']} of {r['pairs']} pairs not kept, {r['vias']} vias, "
                  f"{r['track_mm']} mm", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
