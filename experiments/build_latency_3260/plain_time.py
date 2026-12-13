"""SR-3260 — time a case chain with NO instrumentation, on whatever tree is on PYTHONPATH.

``replay.py`` names today's module layout; this one only calls ``build_project``, so it
also runs on the revision the paid panel ran (the control worktrees), which answers
"is the difference from the eval's timing the box or the code?".

    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python \
        plain_time.py CASE --out results/<label>
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _calibrate() -> float:
    c0 = time.process_time()
    acc = 0
    for i in range(3_000_000):
        acc += (i * i) % 7
    return round(time.process_time() - c0, 4)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-builds", type=int, help="stop after this many builds")
    a = ap.parse_args()
    import kicad_mcp
    from kicad_mcp.tools import authoring
    case = json.load(open(os.path.join(HERE, "cases", f"{a.case}.json")))
    out = tempfile.mkdtemp(prefix=f"bl3260p_{a.case}_")
    shutil.rmtree(out, ignore_errors=True)
    rev = subprocess.run(["git", "-C", kicad_mcp.__path__[0], "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True, check=False).stdout.strip()
    print(f"== {a.case}  tree {kicad_mcp.__path__[0]} @ {rev}", flush=True)
    rows = []
    for b in case["builds"][:a.max_builds]:
        row = {"n": b["n"], "eval_s": b["eval_s"], "load_before": os.getloadavg()[0],
               "calib_before": _calibrate()}
        w0, c0 = time.perf_counter(), sum(os.times()[:4])
        try:
            res = authoring.build_project(b["spec"], out, **b["kwargs"])
        except Exception as exc:
            res = {"ok": False, "error": f"RAISED {type(exc).__name__}: {exc}"}
        row["wall_s"] = round(time.perf_counter() - w0, 2)
        row["cpu_s"] = round(sum(os.times()[:4]) - c0, 2)
        row["load_after"] = os.getloadavg()[0]
        row["calib_after"] = _calibrate()
        stages = (res.get("work_bound") or {}).get("stages") or {}
        row["ok"] = res.get("ok")
        row["pipeline_runs"] = res.get("pipeline_runs")
        row["lever_work"] = (stages.get("lever_work") or {}).get("count")
        rows.append(row)
        print(f"  build {b['n']}: eval {b['eval_s']} s -> wall {row['wall_s']} s, cpu "
              f"{row['cpu_s']} s, load {row['load_before']:.1f}->{row['load_after']:.1f}, "
              f"calib {row['calib_before']}/{row['calib_after']}, pipeline_runs "
              f"{row['pipeline_runs']}, lever_work {row['lever_work']}", flush=True)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, f"{a.case}.json"), "w") as fh:
        json.dump({"id": a.case, "tree": kicad_mcp.__path__[0], "rev": rev, "builds": rows},
                  fh, indent=1)


if __name__ == "__main__":
    main()
