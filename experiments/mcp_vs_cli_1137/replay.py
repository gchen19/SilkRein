"""Replay specs through the MCP server of this checkout with default settings, then measure. No model runs.
usage: replay.py OUT_DIR SPEC.json [SPEC.json ...] [--jobs N] [--floorplan] [--board-only]
--floorplan adds an empty `placement` block where the spec has none, which switches on the constraint placer."""
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from measure import measure

HERE = Path(__file__).resolve().parent

def one(spec, out, floorplan=False, board_only=False):
    s = json.loads(spec.read_text())
    if floorplan:
        s.setdefault("placement", {})
    d = out / spec.stem; d.mkdir(parents=True, exist_ok=True)
    (d / "args.json").write_text(json.dumps({"spec": s, "out_dir": str(d / "project"), "project_name": spec.stem, "place_board": True, "schematic": not board_only}))
    t = time.time()
    r = subprocess.run([sys.executable, str(HERE / "srmcp.py"), "call", "build_project", str(d / "args.json"), str(d / "result.json")], capture_output=True, text=True, check=False)
    row = {"spec": spec.stem, "build_s": round(time.time() - t, 1), "rc": r.returncode}
    if (d / "project").exists():
        row["measure"] = measure(d / "project", d / "m", HERE / "netlists" / f"{spec.stem}.xml")
    (d / "row.json").write_text(json.dumps(row, indent=1)); print(spec.stem, row["build_s"], "s rc", r.returncode, flush=True); return row

if __name__ == "__main__":
    a = sys.argv[1:]; fp, bo = "--floorplan" in a, "--board-only" in a; a = [x for x in a if x not in ("--floorplan", "--board-only")]
    jobs = int(a.pop(a.index("--jobs") + 1)) if "--jobs" in a else 4
    a = [x for x in a if x != "--jobs"]
    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(lambda s: one(Path(s).resolve(), Path(a[0]).resolve(), fp, bo), a[1:]))
