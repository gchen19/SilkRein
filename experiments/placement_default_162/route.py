"""Routes the placements of ``compare.py`` with the default ``autoroute`` and grades them by KiCad's DRC.

    PYTHONPATH=<checkout>/kicad_mcp python route.py OUT JOBS [BOARD ...]

OUT/routed.jsonl gets a line a board as it finishes; a board with a line is skipped.
A route that its time budget cut off is marked: what it left open says how far the clock got."""

import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUDGET_S = 2400


def graded(pcb):
    """What KiCad says of the board with its zones filled anew."""
    out = pcb.with_name("routed_drc.json")
    ask = ["kicad-cli", "pcb", "drc", "--refill-zones", "--format", "json", "--severity-all"]
    subprocess.run([*ask, "-o", str(out), str(pcb)], capture_output=True, check=True)
    said = json.loads(out.read_text())
    errors = Counter(r["type"] for r in said["violations"] if r["severity"] == "error")
    return {"open": len(said["unconnected_items"]), "errors": dict(errors)}


def route(out, name, arm):
    """(in a process of its own)"""
    import kicad_mcp  # noqa: F401  (puts the checkout's packages on the path)
    from silkrein.server.tools import routing

    os.environ["SILKREIN_FR_PASS_CAPS"] = "off"  # what the machine routed before must not count
    src = Path(out) / arm / name / f"{name}.kicad_pcb"
    dst, began = Path(out) / "routed" / arm / name / src.name, time.time()
    dst.parent.mkdir(parents=True, exist_ok=True)
    got = routing.autoroute(str(src), out_pcb=str(dst), timeout_s=BUDGET_S)
    row = {"board": name, "arm": arm, "seconds": round(time.time() - began), "cut_off": bool(got.get("budget_spent") or got.get("partial"))}
    if not dst.exists():
        return {**row, "failed": str(got.get("reason") or got.get("error"))[:300]}
    for ext in (".kicad_pro", ".kicad_dru"):  # the rules it was built with
        if src.with_suffix(ext).exists():
            dst.with_suffix(ext).write_bytes(src.with_suffix(ext).read_bytes())
    text = dst.read_text()
    return {**row, **graded(dst), "vias": text.count("\n\t(via"), "engine": got.get("engine")}


def main():
    out, jobs, *only = sys.argv[1:]
    rows = Path(out, "routed.jsonl")
    done = {(r["board"], r["arm"]) for r in map(json.loads, rows.read_text().splitlines())} if rows.exists() else set()
    placed = json.loads(Path(out, "placed.json").read_text())
    todo = [(n, a) for n, row in placed.items() for a in ("cascade", "floorplan")
            if "refused" not in row[a] and (n, a) not in done and (not only or n in only)]

    def one(job):
        with tempfile.TemporaryDirectory() as tmp:
            said = Path(tmp) / "row.json"
            run = subprocess.run([sys.executable, "-W", "ignore", __file__, "--one", out, *job, str(said)],
                                 capture_output=True, text=True, check=False)
            row = json.loads(said.read_text()) if said.exists() else {
                "board": job[0], "arm": job[1], "failed": run.stderr[-600:]}
        with rows.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print({k: v for k, v in row.items() if k != "engine"}, flush=True)

    with ThreadPoolExecutor(int(jobs)) as pool:
        list(pool.map(one, todo))


if __name__ == "__main__":
    if sys.argv[1] == "--one":
        Path(sys.argv[5]).write_text(json.dumps(route(*sys.argv[2:5])))
    else:
        main()
