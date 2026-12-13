"""SR-1865 — where does a slow ``build_project`` spend its wall time?

Builds one bench fixture twice: once plain (the wall time that counts), once under
cProfile (the split). The profile is read per pipeline function, not per line: how
many times the whole sch_gd pipeline ran (``_run_once``), and the cumulative time
of each ``_stage_*`` and of the few known multipliers.

  PYTHONPATH=<tree>/kicad_mcp kicad_mcp/.venv/bin/python \
      experiments/mechanics_bench_1852/profile_stages.py ID [ID ...] --out DIR

Writes ``DIR/<ID>.json`` and prints one table per fixture. ``uptime`` is recorded
beside every timing — a loaded box swamps the effect (about 20x in SR-1810).
"""
from __future__ import annotations

import argparse
import cProfile
import json
import os
import pstats
import shutil
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# Named beside the stages because the issue names them as multipliers.
_ALSO = ("_run_once", "run_pipeline", "refine_for_legibility", "select_best_levers",
         "select_lever_combo_registry", "build_project", "_score", "score_legibility",
         "apply_templates", "solve_layout")


def _load() -> float:
    return os.getloadavg()[0]


def _build(fx: dict, out: str):
    d = os.path.join(HERE, "fixtures", fx["id"])
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    spec = json.load(open(f"{d}/spec.json"))
    name = fx["circuit"]
    if fx["constraints"]:
        shutil.copy(f"{d}/constraints.json", f"{out}/{name}.constraints.json")
    from kicad_mcp.tools import authoring
    return authoring.build_project(spec, out, project_name=name, **dict(fx["build_kwargs"]))


def profile_one(fx: dict, out_root: str) -> dict:
    out = os.path.join(out_root, fx["id"])
    row = {"id": fx["id"], "uptime": subprocess.run(["uptime"], capture_output=True,
                                                    text=True).stdout.strip()}
    stats_file = os.path.join(out_root, f"{fx['id']}.refine.jsonl")
    if os.path.exists(stats_file):
        os.remove(stats_file)

    load0 = _load()
    t = time.perf_counter()
    res = _build(fx, out + "_plain")
    row["plain_s"] = round(time.perf_counter() - t, 1)
    row["plain_load"] = [load0, _load()]
    row["ok"] = bool(res.get("ok"))
    draw = res.get("draw") or {}
    row["declined"] = sum(1 for e in draw.get("entries", ())
                          if e.get("decision") not in ("posed", "stretched"))

    os.environ["KICAD_MCP_REFINE_STATS_FILE"] = stats_file
    prof = cProfile.Profile()
    load0 = _load()
    t = time.perf_counter()
    prof.enable()
    try:
        _build(fx, out + "_prof")
    finally:
        prof.disable()
        os.environ.pop("KICAD_MCP_REFINE_STATS_FILE", None)
    row["profiled_s"] = round(time.perf_counter() - t, 1)
    row["profiled_load"] = [load0, _load()]

    st = pstats.Stats(prof)
    funcs = {}
    for (path, _line, fn), (_cc, nc, tt, ct, _callers) in st.stats.items():
        if "kicad_mcp" not in path:
            continue
        if fn.startswith("_stage_") or fn in _ALSO:
            key = f"{os.path.basename(path)}:{fn}"
            prev = funcs.get(key, {"calls": 0, "cum_s": 0.0, "self_s": 0.0})
            funcs[key] = {"calls": prev["calls"] + nc, "cum_s": round(prev["cum_s"] + ct, 2),
                          "self_s": round(prev["self_s"] + tt, 2)}
    row["functions"] = dict(sorted(funcs.items(), key=lambda kv: -kv[1]["cum_s"]))
    if os.path.exists(stats_file):
        refine = [json.loads(ln) for ln in open(stats_file) if ln.strip()]
        row["refine_calls"] = len(refine)
        row["refine_p1_iters"] = [r["p1_iters"] for r in refine]
        row["refine_converged"] = sum(1 for r in refine if r["p1_converged"])
    for sfx in ("_plain", "_prof"):
        shutil.rmtree(out + sfx, ignore_errors=True)
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--top", type=int, default=22)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    fixtures = {f["id"]: f for f in json.load(open(os.path.join(HERE, "fixtures.json")))["fixtures"]}
    for fid in a.ids:
        row = profile_one(fixtures[fid], a.out)
        json.dump(row, open(os.path.join(a.out, f"{fid}.json"), "w"), indent=1)
        print(f"\n== {fid}  plain {row['plain_s']} s (load {row['plain_load']})  "
              f"profiled {row['profiled_s']} s  declined {row['declined']}  "
              f"refine calls {row.get('refine_calls')}", flush=True)
        for k, v in list(row["functions"].items())[:a.top]:
            print(f"  {v['cum_s']:9.1f} s  x{v['calls']:<6} {k}", flush=True)


if __name__ == "__main__":
    main()
