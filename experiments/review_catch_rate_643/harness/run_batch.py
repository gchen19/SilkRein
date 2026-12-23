"""Make a randomized schedule and run it under a hard dollar cap (#643).

    python harness/run_batch.py plan --fixtures DIR --stage pilot --seed N --out schedule.json
    python harness/run_batch.py run schedule.json --runs DIR --key-file FILE --max-usd 90 < /dev/null

A session is started only while (spent + the full cap of every session still
running + its own full cap) fits under ``--max-usd``, so the batch cannot pass the
cap even if every running session hits its own. A session directory that already
exists is never run again. ``run`` therefore resumes a stopped batch, and a
failed session stays failed.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
from pathlib import Path

from run_session import CONFIG, run
from sandbox import ARMS

STAGE_REPEATS = {"pilot": {"clean": 1, "defect": 1}, "full": {"clean": 2, "defect": 1}}


def plan(fixtures: Path, stage: str, seed: int) -> dict:
    rows = []
    for board in sorted(p for p in (fixtures / stage).iterdir() if p.is_dir()):
        for variant in sorted(p for p in board.iterdir() if p.is_dir()):
            n = STAGE_REPEATS[stage]["clean" if variant.name == "clean" else "defect"]
            rows += [{"board": board.name, "variant": variant.name, "arm": arm, "rep": k}
                     for k in range(n) for arm in ARMS]
    random.Random(seed).shuffle(rows)
    for i, r in enumerate(rows):
        r["session"] = f"{stage[0]}{i + 1:03d}"
    return {"stage": stage, "seed": seed, "sessions": rows}


def _done(runs: Path) -> dict[str, dict]:
    return {p.parent.name: json.loads(p.read_text()) for p in runs.glob("*/meta.json")}


def execute(schedule: dict, fixtures: Path, runs: Path, key: str, max_usd: float,
            dev_cfg: dict | None = None, spent: float | None = None) -> int:
    """Run what is left of ``schedule``. Only ``dev_loop.py`` passes ``dev_cfg`` and ``spent``."""
    cfg = dev_cfg or CONFIG
    runs.mkdir(parents=True, exist_ok=True)
    lock, cap = threading.Lock(), cfg["max_usd_per_session"]
    if spent is None:
        spent = sum(m["cost_usd"] or 0 for m in _done(runs).values())
    state = {"spent": spent, "running": 0, "stop": ""}
    todo = [r for r in schedule["sessions"] if not (runs / r["session"]).exists()]
    print(f"{len(todo)} to run, ${state['spent']:.2f} already spent, cap ${max_usd:.2f}", flush=True)

    def worker() -> None:
        while True:
            with lock:
                if not todo or state["stop"]:
                    return
                if state["spent"] + (state["running"] + 1) * cap > max_usd:
                    if state["running"] == 0:
                        state["stop"] = "dollar cap"
                        return
                    row = None
                else:
                    row = todo.pop(0)
                    state["running"] += 1
            if row is None:
                time.sleep(5)
                continue
            meta = {}
            try:
                meta = run(fixtures / row.get("stage", schedule["stage"]) / row["board"] / row["variant"], row["arm"],
                           runs / row["session"], key, row["session"], dev_cfg)
            except Exception as exc:  # noqa: BLE001 - one broken session must not end the batch
                print(f"{row['session']} harness error: {type(exc).__name__}: {exc}", flush=True)
            with lock:
                state["running"] -= 1
                # A session the harness lost is charged its whole cap.
                state["spent"] += meta.get("cost_usd", cap)
                print(f"{row['session']} exit={meta.get('exit')} {meta.get('subtype')} "
                      f"answered={meta.get('answered')} ${meta.get('cost_usd', cap):.2f} "
                      f"{meta.get('wall_s')}s total=${state['spent']:.2f}", flush=True)

    threads = [threading.Thread(target=worker) for _ in range(cfg["parallel"])]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(f"batch over: {len(todo)} not run {state['stop']}, spent ${state['spent']:.2f}", flush=True)
    return 1 if todo else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--fixtures", type=Path, required=True)
    p.add_argument("--stage", choices=STAGE_REPEATS, required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("schedule", type=Path)
    r.add_argument("--fixtures", type=Path, required=True)
    r.add_argument("--runs", type=Path, required=True)
    r.add_argument("--key-file", type=Path, required=True)
    r.add_argument("--max-usd", type=float, required=True)
    a = ap.parse_args()
    if a.cmd == "plan":
        s = plan(a.fixtures, a.stage, a.seed)
        a.out.write_text(json.dumps(s, indent=1))
        print(f"{len(s['sessions'])} sessions")
        return 0
    key = a.key_file.expanduser().read_text().strip()
    return execute(json.loads(a.schedule.read_text()), a.fixtures, a.runs, key, a.max_usd)


if __name__ == "__main__":
    sys.exit(main())
