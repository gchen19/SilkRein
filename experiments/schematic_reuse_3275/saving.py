"""SR-3275 — what reuse saves on the paid panel: every ``build_project`` call of a run,
replayed in order in one process, with the default policy or with a full search forced.

``experiments/build_latency_3260/builds_index.json`` holds all 92 calls of the 24 runs
with their arguments. A run's calls go to one fresh directory per ``out_dir`` the
agent used. Per call: how the schematic was answered, the pipeline passes, CPU seconds
and load. Passes do not depend on the box; CPU seconds do.

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python saving.py RUN_INDEX --arm auto \
        --out results/saving
    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python saving.py --list
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "..", "build_latency_3260", "builds_index.json")


def runs() -> list[tuple[str, list]]:
    by_run: dict = {}
    for r in json.load(open(INDEX)):
        by_run.setdefault(r["run"], []).append(r)
    return sorted(by_run.items())


def replay(run: str, calls: list, arm: str) -> dict:
    from kicad_mcp.tools import authoring
    dirs: dict[str, str] = {}
    rows = []
    for r in calls:
        inp = dict(r["input"])
        spec = inp.pop("spec")
        spec = spec if isinstance(spec, dict) else json.loads(spec)
        out = dirs.setdefault(inp.pop("out_dir"), tempfile.mkdtemp(prefix="sr3275s_"))
        if arm == "search" and not inp.get("reuse_schematic") and inp.get("schematic", True):
            inp["reuse_schematic"] = "search"
        w0, c0 = time.perf_counter(), sum(os.times()[:4])
        try:
            res = authoring.build_project(spec, out, **inp)
        except Exception as exc:
            res = {"ok": False, "error": f"RAISED {type(exc).__name__}: {exc}"[:200]}
        reuse = res.get("schematic_reuse") or {}
        rows.append({
            "n": r["n"], "eval_s": r["duration_s"], "eval_ok": r["ok"],
            "eval_passes": r.get("pipeline_runs"),
            "ok": res.get("ok"), "error": (str(res.get("error") or "")[:120] or None),
            "how": reuse.get("how"), "sheets": reuse.get("sheets"),
            "reused_1231": (res.get("schematic_reused") or {}).get("schematic_reused"),
            "passes": res.get("pipeline_runs"),
            "cpu_s": round(sum(os.times()[:4]) - c0, 1),
            "wall_s": round(time.perf_counter() - w0, 1),
            "load": round(os.getloadavg()[0], 1)})
        print(f"  {calls[0]['scenario']} #{r['n']}: {rows[-1]['how']} passes "
              f"{rows[-1]['passes']} (eval {rows[-1]['eval_passes']}) cpu "
              f"{rows[-1]['cpu_s']} s (eval wall {r['duration_s']} s)", flush=True)
    for d in dirs.values():
        shutil.rmtree(d, ignore_errors=True)
    return {"run": run, "scenario": calls[0]["scenario"], "arm": arm, "calls": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("index", nargs="*", type=int)
    ap.add_argument("--arm", choices=("auto", "search"), default="auto")
    ap.add_argument("--out")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    all_runs = runs()
    if a.list:
        for i, (run, calls) in enumerate(all_runs):
            print(i, calls[0]["scenario"], len(calls), round(sum(c["duration_s"] for c in calls)))
        return
    import kicad_mcp  # noqa: F401 — puts the packages on the path
    os.makedirs(a.out, exist_ok=True)
    for i in a.index:
        run, calls = all_runs[i]
        row = replay(run, calls, a.arm)
        with open(os.path.join(a.out, f"{a.arm}_{i:02d}_{row['scenario']}.json"), "w") as fh:
            json.dump(row, fh, indent=1)


if __name__ == "__main__":
    main()
