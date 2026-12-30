"""Grade the finished routers of the trial (#1054) and answer its two questions, as TRIAL.md says.

    finish.py run    <work> <cells> <rows.jsonl> [--jobs 8]
    finish.py report <work> <rows.jsonl> [--without x03,...]

``run`` works on copies of the agents' folders: once on the own board and once on each of the
twelve unseen ones, 120 CPU seconds, with the figures of the router's own arm.
"""
from __future__ import annotations

import argparse
import itertools
import json
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from statistics import mean

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "pilot"), str(HERE.parents[2] / "kicad_mcp/scripts")]

SECONDS = 120
OWN = [f"own{k}" for k in range(1, 7)]
FAR = [f"far{k:02}" for k in range(1, 13)]
ARMS = ("plain", "hard", "pairs", "both")
#: (question, figure, arm without the set, arm with it) and how large a gain is worth having
QUESTIONS = {"hard": ("open", (("plain", "hard"), ("pairs", "both"))),
             "pairs": ("kept", (("plain", "pairs"), ("hard", "both")))}
LEVEL = 0.025


def one(job: tuple[str, str, str]) -> dict:
    import judge
    copy, board, name = Path(job[0]), job[1], job[2]
    row = {"cell": copy.name, "own": name.split("-")[0], "arm": name.split("-")[1], "on": board}
    try:
        return row | judge.attempt(copy, copy / "graded" / board, SECONDS, "graded")
    except Exception as exc:            # a fault of the grader is no result: it is run again
        return row | {"failed": f"{type(exc).__name__}: {exc}"[:200]}


def run(a: argparse.Namespace) -> None:
    import lay
    key = json.loads((a.work / "key.json").read_text())
    done = {(r["cell"], r["on"]) for r in read(a.rows) if "failed" not in r}
    jobs = []
    for cell, name in key.items():
        copy = a.work / "graded" / cell
        if not copy.exists():
            shutil.copytree(a.cells / cell, copy, symlinks=True)
        own, arm = name.split("-")
        for board in [own, *FAR]:
            folder = copy / "graded" / board
            folder.mkdir(parents=True, exist_ok=True)
            for f in lay.FILES:
                shutil.copy(a.work / "boards" / board / f, folder / f)
            shutil.copy(a.work / "boards" / board / f"figures.{arm}.json", folder / "figures.json")
            if (cell, board) not in done:
                jobs.append((str(copy), board, name))
    # board by board, so that all arms meet the same load
    jobs.sort(key=lambda j: ([*FAR, *OWN].index(j[1]), Path(j[0]).name))
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool, a.rows.open("a") as out:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            out.write(json.dumps(f.result()) + "\n")
            out.flush()


def read(rows: Path) -> list[dict]:
    if not rows.exists():
        return []
    return [json.loads(line) for line in rows.read_text().splitlines()]


def figure(r: dict, what: str) -> float | None:
    """One mark of one run; ``None`` where the board has no judged pair."""
    if what == "open":
        return min(1.0, r["open"] / r["connections"])
    if what == "kept":
        return 1 - r["pair_faults"] / r["pairs"] if r["pairs"] else None
    return r[what] / r["connections"] if what == "new_errors" else r[what]


def signs(d: list[float]) -> float:
    """Two-sided exact sign-flip test on the mean of ``d``."""
    x = np.array(d)
    flips = np.array(list(itertools.product((1, -1), repeat=len(x))))
    return float((np.abs(flips @ x) >= abs(x.sum()) - 1e-12).mean())


def open_range(d: list[float]) -> tuple[float, float]:
    """The shifts that the test does not refuse at ``LEVEL``."""
    x, wide = np.array(d), max(np.ptp(d), 1e-3) * 1.5
    grid = np.linspace(x.mean() - wide, x.mean() + wide, 601)
    held = [g for g in grid if signs(list(x - g)) > LEVEL]
    return min(held), max(held)


def report(a: argparse.Namespace) -> None:
    rows = {(r["cell"], r["on"]): r for r in read(a.rows) if "failed" not in r}
    key = json.loads((a.work / "key.json").read_text())
    out = set(filter(None, a.without.split(",")))
    cell_of = {tuple(n.split("-")): c for c, n in key.items()}
    missing = [(c, b) for c, n in key.items() for b in [n.split("-")[0], *FAR]
               if (c, b) not in rows]
    print(f"{len(rows)} runs; missing {missing or 'none'}; left out {sorted(out) or 'none'}\n")

    def far(cell: str, what: str) -> float:
        got = [figure(rows[cell, b], what) for b in FAR if (cell, b) in rows]
        return mean(x for x in got if x is not None)
    marks = ("open", "kept", "new_errors", "score")
    print("Unseen boards, mean of each router\n\n| own board | "
          + " | ".join(f"{a}: open, kept, errors, score" for a in ARMS) + " |\n|" + "---|" * 5)
    for own in OWN:
        print(f"| {own} | " + " | ".join(
            f"{cell_of[own, arm]}: " + ", ".join(f"{far(cell_of[own, arm], m):.3f}" for m in marks)
            for arm in ARMS) + " |")
    print("| mean | " + " | ".join(", ".join(
        f"{mean(far(cell_of[o, arm], m) for o in OWN if cell_of[o, arm] not in out):.3f}"
        for m in marks) for arm in ARMS) + " |\n")

    def contrast(what: str, sides) -> tuple[list[float], float]:
        pairs = [(cell_of[o, x], cell_of[o, y]) for x, y in sides for o in OWN]
        kept = [(x, y) for x, y in pairs if not out & {x, y}]
        return ([far(y, what) - far(x, what) for x, y in kept], mean(far(x, what) for x, _ in kept))
    for q, (named, sides) in QUESTIONS.items():
        for what in (named, *(m for m in marks if m != named)):
            d, before = contrast(what, sides)
            lo, hi = open_range(d)
            print(f"{q:6} {what:10} without {before:.3f}, change {mean(d):+.3f} "
                  f"[{lo:+.3f}, {hi:+.3f}], p {signs(d):.4f}, {len(d)} pairs, "
                  f"{sum(x < 0 for x in d)} down {sum(x > 0 for x in d)} up"
                  + ("   <- the named figure" if what == named else ""))
            if what == named:
                good = mean(d) <= -before / 4 if named == "open" else mean(d) >= 0.10
                print("       " + ("helps" if good and signs(d) <= LEVEL else "not shown"))
        print()
    print("Each unseen board: open / new errors / pairs not kept, mean of the six routers\n\n"
          "| board | connections, pairs | " + " | ".join(ARMS) + " |\n|" + "---|" * 6)
    for b in FAR:
        r = next((r for (_, on), r in rows.items() if on == b), None)
        if r:
            print(f"| {b} | {r['connections']}, {r['pairs']} | " + " | ".join(
                " / ".join(f"{mean(x):.1f}" if (x := [rows[cell_of[o, arm], b][k] for o in OWN
                                                    if (cell_of[o, arm], b) in rows]) else "-"
                           for k in ("open", "new_errors", "pair_faults"))
                for arm in ARMS) + " |")
    print("\nOwn board: open / new errors / pairs not kept\n\n| board | "
          + " | ".join(ARMS) + " |\n|" + "---|" * 5)
    for o in OWN:
        print(f"| {o} | " + " | ".join(
            f"{r['open']} / {r['new_errors']} / {r['pair_faults']} of {r['pairs']}"
            if (r := rows.get((cell_of[o, arm], o))) else "-" for arm in ARMS) + " |")
    bad = [f"{c} on {b}" for (c, b), r in sorted(rows.items())
           if r["exit"] != 0 or "no_routes" in r or "bad_routes" in r]
    print(f"\n{len(bad)} runs that crashed, were killed or left nothing usable: {', '.join(bad)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="what", required=True)
    p = sub.add_parser("run")
    for name in ("work", "cells", "rows"):
        p.add_argument(name, type=Path)
    p.add_argument("--jobs", type=int, default=8)
    p = sub.add_parser("report")
    p.add_argument("work", type=Path), p.add_argument("rows", type=Path)
    p.add_argument("--without", default="")
    a = ap.parse_args()
    {"run": run, "report": report}[a.what](a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
