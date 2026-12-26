"""Run P-against-A cells under one spending limit: run_cells.py WORK CELLS.json LIMIT_USD KEY_FILE [--dry-run]

CELLS.json: [{"caller": "opus", "fixture": "daq_node", "model": "claude-opus-5-5", "cap": 9.0}, ...]. The two arms of a cell start
together with the same cap. A cell starts only if all money spent, plus the caps of everything running, plus its own two
caps stay within LIMIT_USD. Each arm sees its own directory and the drawing tool: /tmp, the other arms and the published
results are hidden. Nothing is ever rerun: a finished, failed or interrupted arm keeps its row in WORK/cells.jsonl.
"""
import argparse
import json
import os
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAUNCH = HERE.parents[1] / "authoring_ab_1792/harness/arm_headless.sh"
LOCK = threading.Condition()


def boxed(work, out, cmd):
    hide = [*{"/tmp", tempfile.gettempdir()}, str(work), str(HERE.parent / "results")]
    args = ["bwrap", "--die-with-parent", "--dev-bind", "/", "/"]
    for h in hide:
        args += ["--tmpfs", h]
    return [*args, "--bind", str(out), str(out), "--chdir", str(out), *cmd]


def result_line(out):
    try:
        last = json.loads((out / "_headless/transcript.jsonl").read_text().splitlines()[-1])
    except (OSError, IndexError, ValueError):
        return {}
    return last if last.get("type") == "result" else {}


def run_arm(work, arm, cell, key, limit_s):
    out = work / "arms" / f"{arm}_{cell['caller']}" / cell["fixture"]
    env = {k: v for k, v in os.environ.items() if k not in ("KICAD_API_SOCKET", "CLAUDECODE", "ANTHROPIC_API_KEY")}
    cmd = ["bash", str(LAUNCH), str(out / "PROMPT.md"), str(out), cell["model"], str(cell["cap"]), key]
    start, late = time.time(), False
    try:
        code = subprocess.run(boxed(work, out, cmd), env=env, timeout=limit_s, check=False).returncode
    except subprocess.TimeoutExpired:
        code, late = None, True
    r = result_line(out)
    cost = r.get("total_cost_usd")
    return {"arm": arm, "caller": cell["caller"], "fixture": cell["fixture"], "cap": cell["cap"], "exit": code, "timed_out": late,
            "how": r.get("subtype"), "usd": cell["cap"] if cost is None else cost, "cost_known": cost is not None,
            "turns": r.get("num_turns"), "wall_s": round(time.time() - start), "session_id": r.get("session_id")}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("work", type=Path)
    ap.add_argument("cells", type=Path)
    ap.add_argument("limit", type=float)
    ap.add_argument("key_file")
    ap.add_argument("--at-once", type=int, default=2, help="cells, so twice as many agents")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    work, log = a.work.resolve(), a.work.resolve() / "cells.jsonl"
    done = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    seen = {(d["caller"], d["fixture"]) for d in done}
    money = {"spent": sum(d["usd"] for d in done), "held": 0.0, "running": 0}
    todo = [c for c in json.loads(a.cells.read_text()) if (c["caller"], c["fixture"]) not in seen]
    used = [c for c in todo for arm in "PA" if (work / "arms" / f"{arm}_{c['caller']}" / c["fixture"] / "_headless").exists()]
    if used:
        raise SystemExit(f"already started once, not rerun: {used}")

    def reserve(c):
        """Called for one cell at a time, so cells start in the given order."""
        need = 2 * c["cap"]
        with LOCK:
            LOCK.wait_for(lambda: money["running"] < a.at_once and (money["spent"] + money["held"] + need <= a.limit or not money["running"]))
            fits = money["spent"] + money["held"] + need <= a.limit
            if fits:
                money["held"] += need
                money["running"] += 1
            else:
                print(f"NOT STARTED {c['caller']} {c['fixture']}: ${money['spent']:.2f} spent, needs ${need:.2f}", flush=True)
            return fits

    def cell(c):
        with ThreadPoolExecutor(2) as two:
            rows = list(two.map(lambda arm: run_arm(work, arm, c, a.key_file, 3 * 3600), "PA"))
        with LOCK:
            money["held"] -= 2 * c["cap"]
            money["running"] -= 1
            money["spent"] += sum(r["usd"] for r in rows)
            with log.open("a") as f:
                f.writelines(json.dumps(r) + "\n" for r in rows)
            for r in rows:
                print(f"{r['arm']} {r['caller']} {r['fixture']}: {r['how']} ${r['usd']:.2f} {r['wall_s']}s; total ${money['spent']:.2f}", flush=True)
            LOCK.notify_all()

    if a.dry_run:
        for c in todo:
            print(c)
        return
    with ThreadPoolExecutor(a.at_once) as ex:
        jobs = [ex.submit(cell, c) for c in todo if reserve(c)]
    for j in jobs:
        j.result()


if __name__ == "__main__":
    main()
