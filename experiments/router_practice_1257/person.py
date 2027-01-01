"""The grader on people's own copper, for the boards that agents get (#1257).

    person.py <work> <out.jsonl> [--jobs 4]
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "router_brief_1054"
sys.path[:0] = [str(HERE), str(OLD / "trial"), str(OLD), str(OLD / "pilot"),
                str(HERE.parents[1] / "kicad_mcp/scripts")]


def one(job: tuple[str, str, str]) -> dict:
    import importlib.util
    spec = importlib.util.spec_from_file_location("trial_person", OLD / "trial/person.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    return old.one(job)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("work", type=Path), ap.add_argument("out", type=Path)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    import router_bench_corpus as corpus
    jobs = [(b["name"], str(corpus.cache_root() / b["list"] / b["board"] / "board.kicad_pcb"),
             str(a.work.resolve() / "held" / b["name"]))
            for b in json.loads((HERE / "boards.json").read_text())["boards"]]
    with ProcessPoolExecutor(a.jobs) as pool, a.out.open("w") as out:
        for r in pool.map(one, jobs):
            out.write(json.dumps(r) + "\n")
            print(r["board"], f"{r['open']} open, {r['new_errors']} errors, "
                  f"{r['pair_faults']} of {r['pairs']} pairs not kept", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
