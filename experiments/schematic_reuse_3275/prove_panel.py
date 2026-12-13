"""SR-3275 — reuse against the full search on the 16 replayed panel builds (SR-3260).

One case chain (``experiments/build_latency_3260/cases/<id>.json``) is replayed twice
in lockstep in one process: into ``auto`` with the default policy and into ``ref`` with
``reuse_schematic="search"`` on every call. After each chain build, and after one
repeat of it with the same arguments, the ``.kicad_sch`` / ``.kicad_pcb`` files of the
two directories are compared; the chain build is also compared with the hashes the
SR-3260 replay recorded on main before this change (``results/run2``; for the
``reuse_schematic=True`` build, ``results/fix_respin``). ``auto`` then gets two more
repeats — one after the records' ``file`` entries are dropped, so every sheet with a
recorded combo is rebuilt from it, and one more, which must be kept — each compared
with ``ref`` again.

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python prove_panel.py CASE --out results/panel
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
L3260 = os.path.join(HERE, "..", "build_latency_3260")


def _files(out: str) -> dict:
    return {os.path.relpath(p, out): hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]
            for p in sorted(glob.glob(os.path.join(out, "**", "*.kicad_*"), recursive=True))
            if p.endswith((".kicad_sch", ".kicad_pcb"))}


def _call(spec, out, kwargs):
    from kicad_mcp.tools import authoring
    c0 = sum(os.times()[:4])
    try:
        res = authoring.build_project(spec, out, **kwargs)
    except Exception as exc:
        res = {"ok": False, "error": f"RAISED {type(exc).__name__}: {exc}"[:160]}
    reuse = res.get("schematic_reuse") or {}
    return {"ok": res.get("ok"), "error": (str(res.get("error") or "")[:120] or None),
            "how": reuse.get("how"), "sheets": reuse.get("sheets"),
            "reused_1231": (res.get("schematic_reused") or {}).get("schematic_reused"),
            "passes": res.get("pipeline_runs"),
            "cpu_s": round(sum(os.times()[:4]) - c0, 1), "files": _files(out)}


def _drop_file_entries(out: str) -> None:
    for p in glob.glob(os.path.join(out, "**", "*.kicad_mcp.reuse.json"), recursive=True):
        rec = json.load(open(p))
        rec.pop("file", None)
        json.dump(rec, open(p, "w"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    import kicad_mcp
    case = json.load(open(os.path.join(L3260, "cases", f"{a.case}.json")))
    base = json.load(open(os.path.join(L3260, "results", "run2", f"{a.case}.json")))
    fixed = os.path.join(L3260, "results", "fix_respin", f"{a.case}.json")
    fixed = json.load(open(fixed)) if os.path.exists(fixed) else None
    auto, ref = tempfile.mkdtemp(prefix="sr3275a_"), tempfile.mkdtemp(prefix="sr3275r_")
    rows = []
    for i, b in enumerate(case["builds"]):
        kw = dict(b["kwargs"])
        forced = {**kw, "reuse_schematic": "search"} if not kw.get("reuse_schematic") else kw
        baseline = (fixed if fixed and kw.get("reuse_schematic") else base)["builds"][i]["files"]
        row = {"n": b["n"], "kwargs": kw, "eval_s": b["eval_s"],
               "eval_passes": b.get("eval_pipeline_runs"), "steps": []}
        for label, out, kwargs in (("chain", auto, kw), ("chain", ref, forced),
                                   ("repeat", auto, kw), ("repeat", ref, forced)):
            step = _call(b["spec"], out, kwargs)
            step.update(step=label, dir="auto" if out is auto else "ref")
            row["steps"].append(step)
        chain_a, chain_r, rep_a, rep_r = row["steps"]
        row["chain_matches_main"] = chain_a["files"] == baseline
        row["chain_matches_search"] = chain_a["files"] == chain_r["files"]
        row["repeat_matches_search"] = rep_a["files"] == rep_r["files"]
        _drop_file_entries(auto)
        pinned = _call(b["spec"], auto, kw)
        kept = _call(b["spec"], auto, kw)
        pinned.update(step="repeat, file entries dropped", dir="auto")
        kept.update(step="repeat again", dir="auto")
        row["steps"] += [pinned, kept]
        row["pinned_matches_search"] = pinned["files"] == rep_r["files"]
        row["kept_matches_search"] = kept["files"] == rep_r["files"]
        row["load"] = round(os.getloadavg()[0], 1)
        for s in row["steps"]:
            s["files"] = len(s["files"])
        rows.append(row)
        print(a.case, b["n"], [(s["dir"], s["how"], s["passes"]) for s in row["steps"]],
              {k: v for k, v in row.items() if k.endswith(("_main", "_search"))}, flush=True)
    for d in (auto, ref):
        shutil.rmtree(d, ignore_errors=True)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, f"{a.case}.json"), "w") as fh:
        json.dump({"id": a.case, "tree": kicad_mcp.__path__[0], "builds": rows}, fh, indent=1)


if __name__ == "__main__":
    main()
