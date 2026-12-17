"""#93 (after SR-3463) — one SR-3260 eval-panel chain (``experiments/build_latency_3260/cases``), in a
fresh process and one fresh out_dir, like ``replay.py``.

    SILKROUTE_93_SKIP_PRIOR=0|1 PYTHONPATH=<tree>/kicad_mcp <venv>/python panel_chain.py CASE OUTDIR

Per build: ``_run_once`` passes, CPU s, the selected combo, the sha256 of every
emitted ``.kicad_sch`` and ``.kicad_pcb`` (copied to ``OUTDIR/sch/<CASE>_<n>/``), and the open-lanes
trace. Writes ``OUTDIR/<CASE>.json``.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

import kicad_mcp  # noqa: F401 — path setup

import harness

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = os.path.join(HERE, "..", "..", "build_latency_3260", "cases")


def main() -> None:
    case_id, outdir = sys.argv[1], sys.argv[2]
    harness.install()
    from kicad_mcp.tools import authoring
    with open(os.path.join(CASES, f"{case_id}.json")) as fh:
        case = json.load(fh)
    work = tempfile.mkdtemp(prefix=f"ol93_{case_id}_")
    rows = []
    for b in case["builds"]:
        harness.STATE["n"] = 0
        c0, w0 = harness.cpu(), time.perf_counter()
        try:
            res = authoring.build_project(b["spec"], work, **b["kwargs"])
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": f"RAISED {type(exc).__name__}: {exc}"}
        row = {"n": b["n"], "passes": harness.STATE["n"],
               "cpu_s": round(harness.cpu() - c0, 2),
               "wall_s": round(time.perf_counter() - w0, 2), "load": os.getloadavg()[0],
               "ok": res.get("ok"), "error": str(res.get("error") or "")[:300],
               "combo": (res.get("lever_selection") or {}).get("combo"),
               "trace": harness.take_trace(), "sch": {}}
        dest = os.path.join(outdir, "sch", f"{case_id}_{b['n']}")
        for root, _d, files in os.walk(work):
            for f in sorted(files):
                if f.endswith((".kicad_sch", ".kicad_pcb")):
                    p = os.path.join(root, f)
                    rel = os.path.relpath(p, work)
                    with open(p, "rb") as fh:
                        row["sch"][rel] = hashlib.sha256(fh.read()).hexdigest()
                    os.makedirs(os.path.dirname(os.path.join(dest, rel)), exist_ok=True)
                    shutil.copy(p, os.path.join(dest, rel))
        rows.append(row)
        print(f"RESULT {case_id} #{b['n']} passes={row['passes']} cpu={row['cpu_s']} "
              f"trials={len(row['trace'])} ok={row['ok']}", flush=True)
    shutil.rmtree(work, ignore_errors=True)
    with open(os.path.join(outdir, f"{case_id}.json"), "w") as fh:
        json.dump({"case": case_id, "variant": harness.variant(), "builds": rows}, fh, indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
