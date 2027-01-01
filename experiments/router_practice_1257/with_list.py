"""The unseen boards that have pairs once more, with the ``pairs`` list in the file (#1257).

    with_list.py <work> <rows.jsonl> <new rows.jsonl> [--jobs 10]

Written after the results were seen. ``fields`` in the trial's files explained a list ``pairs``
that the files did not have: ``lay.numbers`` of #1054 takes it out. ``export_router_brief``
writes it. All 24 routers run again, not only those that needed it. The rows of the two boards
without pairs are copied.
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


def put(folder: Path) -> int:
    """Add the list to the problem file in ``folder``, as ``problem.problem`` makes it."""
    from silkrein.core.diff_pair_names import find_diff_pairs
    p = json.loads((folder / "problem.json").read_text())
    joined = {p["nets"][c[0]]["name"] for c in p["connections"]}
    number = {n["name"]: k for k, n in enumerate(p["nets"])}
    p["pairs"] = [[number[a], number[b]] for a, b in find_diff_pairs(joined)]
    (folder / "problem.json").write_text(json.dumps(p))
    return len(p["pairs"])


def one(job: tuple[str, str, str, str]) -> dict:
    import marks
    copy, board, held, name = Path(job[0]), job[1], Path(job[2]), job[3]
    row = {"cell": copy.name, "main": name.split(":")[0], "arm": name.split(":")[1], "on": board}
    return row | marks.attempt(copy, copy / "listed" / board, held, answers.SECONDS, "with list")


def main() -> int:
    import lay_out
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "rows", "out"):
        ap.add_argument(name, type=Path)
    ap.add_argument("--jobs", type=int, default=10)
    a = ap.parse_args()
    old = answers.read(a.rows)
    done = {(r["cell"], r["on"]) for r in answers.read(a.out)}
    key, jobs = json.loads((a.work / "key.json").read_text()), []
    with a.out.open("a") as out:
        for r in old:
            if (r["cell"], r["on"]) in done:
                continue
            if not r["pairs"]:
                out.write(json.dumps(r) + "\n")
                continue
            copy = a.work / "graded" / r["cell"]
            to = copy / "listed" / r["on"]
            lay_out.give(a.work / "held" / r["on"], to, lay_out.ARMS[r["arm"]][1])
            put(to)
            jobs.append((str(copy), r["on"], str(a.work / "held" / r["on"]), key[r["cell"]]))
        out.flush()
        jobs.sort(key=lambda j: (answers.FAR.index(j[1]), Path(j[0]).name))
        with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool:
            for f in as_completed([pool.submit(one, j) for j in jobs]):
                out.write(json.dumps(f.result()) + "\n")
                out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
