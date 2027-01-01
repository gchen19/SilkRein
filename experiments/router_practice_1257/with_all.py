"""The unseen boards once more, with every field that the trial's files lacked put back (#1257).

    with_all.py check <work>
    with_all.py run   <work> <rows.jsonl> [--jobs 8]

Written after the results were seen, and before these runs. #1054's scripts take ``pairs``, the
layers' ``signals_allowed`` and ``plane_nets`` and the nets' ``role`` out of the file that
``export_router_brief`` writes; ``fields`` went on explaining them. They also add a list
``features``, which stays as the agents had it. ``check`` makes each file again and holds it
against the trial's: nothing else may differ.

Said before the runs: the same report and the same named figures as in TRIAL.md. This set is
then the answer to quote, whatever it says; the other two stay in the record beside it.

All 24 routers run on all twelve boards. A run that got a CPU second in more than 1.3 s of wall
time is run again when ``run`` is called again; the last row of a run counts.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]

import answers

LAYER, NET = ("signals_allowed", "plane_nets"), ("role",)


def without(p: dict) -> dict:
    """``p`` as the trial had it."""
    p = json.loads(json.dumps(p))
    p.pop("pairs")
    for part, names in (*((x, LAYER) for x in p["layers"]), *((x, NET) for x in p["nets"])):
        for k in names:
            part.pop(k)
    return p


def whole(held: Path) -> dict[str, dict]:
    """Both forms of the board's problem file with all fields."""
    import spread
    from silkrein.layout.authoring.pcb.router_brief.problem import problem
    from silkrein.layout.authoring.pcb.router_brief.view import read_view
    v = read_view(held / "board.kicad_pcb")
    had = json.loads((held / "problem.ready.json").read_text())
    ready = json.loads(json.dumps(problem(v))) | {k: had[k] for k in ("board", "features")}
    out = {"ready": ready, "spread": json.loads(json.dumps(spread.spread(ready, v)))}
    for form, p in out.items():
        if without(p) != json.loads((held / f"problem.{form}.json").read_text()):
            raise ValueError(held.name, form)
    return out


def check(held: str) -> str:
    p = whole(Path(held))["ready"]
    planes = sum(not x["signals_allowed"] for x in p["layers"])
    poured = sum(x["role"] == "poured" for x in p["nets"])
    return (f"{Path(held).name}: only the missing fields differ; {len(p['pairs'])} pairs, "
            f"{planes} of {len(p['layers'])} layers not for signals, {poured} poured nets")


def one(job: tuple[str, str, str, str]) -> dict:
    import marks
    copy, board, held, name = Path(job[0]), job[1], Path(job[2]), job[3]
    row = {"cell": copy.name, "main": name.split(":")[0], "arm": name.split(":")[1], "on": board}
    return row | marks.attempt(copy, copy / "whole" / board, held, answers.SECONDS, "all fields")


def loaded(r: dict) -> bool:
    return r["cpu_s"] > 10 and r["wall_s"] > 1.3 * r["cpu_s"]


def run(a: argparse.Namespace) -> None:
    import lay_out
    done = {(r["cell"], r["on"]): loaded(r) for r in answers.read(a.rows)}
    key, jobs = json.loads((a.work / "key.json").read_text()), []
    for board in answers.FAR:                   # board by board: all arms meet the same load
        held = a.work / "held" / board
        forms = whole(held)
        for cell, name in sorted(key.items()):
            if done.get((cell, board), True):
                form = lay_out.ARMS[name.split(":")[1]][1]
                copy = a.work / "graded" / cell
                lay_out.give(held, copy / "whole" / board, form)
                (copy / "whole" / board / "problem.json").write_text(json.dumps(forms[form]))
                jobs.append((str(copy), board, str(held), name))
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool, a.rows.open("a") as out:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            out.write(json.dumps(f.result()) + "\n")
            out.flush()
    last = {(r["cell"], r["on"]): loaded(r) for r in answers.read(a.rows)}
    print(f"{len(jobs)} runs; {len(last)} in all, {sum(last.values())} on a loaded machine")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("do", choices=("check", "run")), ap.add_argument("work", type=Path)
    ap.add_argument("rows", type=Path, nargs="?"), ap.add_argument("--jobs", type=int, default=8)
    a = ap.parse_args()
    a.work = a.work.resolve()
    if a.do == "run":
        run(a)
        return 0
    with ProcessPoolExecutor(a.jobs) as pool:
        for line in pool.map(check, [str(a.work / "held" / b) for b in answers.FAR]):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
