"""SR-3447 item 6 — the two soc_bringup_straps outline refusals of SR-3260, timed.

Builds ``../build_latency_3260/cases/soc_bringup_straps.json`` build ``N`` (0 or 1)
in a fresh directory, unpinned, with the panel's own keywords, on whichever tree
is on ``PYTHONPATH``; prints one JSON line: wall / CPU s, load before and after,
ok, reason, board_verdict_first, pipeline_runs, files.

    PYTHONPATH=<tree>/kicad_mcp:<tree>/packages/*/src python soc_timing.py N
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    n = int(sys.argv[1])
    case = json.load(open(os.path.join(HERE, "..", "build_latency_3260", "cases",
                                       "soc_bringup_straps.json")))
    b = case["builds"][n]
    from kicad_mcp.tools import authoring
    out = tempfile.mkdtemp(prefix=f"soc3447_{n}_")
    load0 = os.getloadavg()[0]
    w0, c0 = time.perf_counter(), sum(os.times()[:4])
    res = authoring.build_project(b["spec"], out, **b["kwargs"])
    row = {"build": n, "size_mm": b["spec"]["board"]["size_mm"],
           "wall_s": round(time.perf_counter() - w0, 1),
           "cpu_s": round(sum(os.times()[:4]) - c0, 1),
           "load": [round(load0, 1), round(os.getloadavg()[0], 1)],
           "ok": res.get("ok"), "reason": res.get("reason"),
           "board_verdict_first": res.get("board_verdict_first", False),
           "pipeline_runs": res.get("pipeline_runs"),
           "files": {k: bool(v) for k, v in (res.get("files") or {}).items()
                     if k in ("pro", "sch", "pcb", "lock")}}
    shutil.rmtree(out, ignore_errors=True)
    print("SOC " + json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
