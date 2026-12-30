"""Replay specs through the MCP server of this checkout with default settings, then measure. No model runs.
usage: replay.py OUT_DIR SPEC.json [SPEC.json ...] [--jobs N] [--floorplan] [--board-only]
Exit 1 when a build was refused or a column could not be measured; row.json says why.
--floorplan adds an empty `placement` block where the spec has none, which switches on the constraint placer."""
import json
import shutil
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
    for old in ("project", "m"):  # what an earlier run left here must not be measured as this one's
        shutil.rmtree(d / old, ignore_errors=True)
    for old in ("result.json", "row.json"):
        (d / old).unlink(missing_ok=True)
    (d / "args.json").write_text(json.dumps({"spec": s, "out_dir": str(d / "project"), "project_name": spec.stem, "place_board": True, "schematic": not board_only}))
    t = time.time()
    r = subprocess.run([sys.executable, str(HERE / "srmcp.py"), "call", "build_project", str(d / "args.json"), str(d / "result.json")], capture_output=True, text=True, check=False)
    row = {"spec": spec.stem, "build_s": round(time.time() - t, 1), "rc": r.returncode}
    try:
        res = json.loads((d / "result.json").read_text())
    except (OSError, ValueError):
        res = {}
    row["ok"] = res.get("ok") is True
    if not row["ok"]:
        row["why"] = str(res.get("error") or res.get("reason") or r.stderr[-400:] or "no result")[:600]
    row["not_measured"] = []
    if (d / "project").exists():
        m = row["measure"] = measure(d / "project", d / "m", HERE / "netlists" / f"{spec.stem}.xml")
        row["not_measured"] = m.get("failed", []) + [f"{k}: {v['error']}" for k, v in m.items() if isinstance(v, dict) and "error" in v] + ([str(m["error"])] if "error" in m else [])
    state = ("ok" if row["ok"] else f"REFUSED {row['why'][:200]}") + "".join(f"  NOT MEASURED {x[:200]}" for x in row["not_measured"])
    (d / "row.json").write_text(json.dumps(row, indent=1)); print(spec.stem, row["build_s"], "s", state, flush=True); return row

if __name__ == "__main__":
    a = sys.argv[1:]; fp, bo = "--floorplan" in a, "--board-only" in a; a = [x for x in a if x not in ("--floorplan", "--board-only")]
    jobs = int(a.pop(a.index("--jobs") + 1)) if "--jobs" in a else 4
    a = [x for x in a if x != "--jobs"]
    with ThreadPoolExecutor(jobs) as ex:
        rows = list(ex.map(lambda s: one(Path(s).resolve(), Path(a[0]).resolve(), fp, bo), a[1:]))
    sys.exit(int(not rows or not all(r["ok"] and not r["not_measured"] for r in rows)))
