"""Grade the finished routers of the trial (#1257) and answer its two questions, as TRIAL.md says.

    answers.py run    <work> <cells> <rows.jsonl> [--jobs 8]
    answers.py report <work> <rows.jsonl> [--without y03,...]

``run`` works on copies of the agents' folders: once on each of the twelve unseen boards, 120 CPU
seconds, with the form of the problem file that the router was written for.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from statistics import mean

import numpy as np

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "router_brief_1054"
sys.path[:0] = [str(HERE), str(OLD / "trial"), str(OLD / "pilot"),
                str(HERE.parents[1] / "kicad_mcp/scripts")]

SECONDS = 120
MAINS = [f"main{k}" for k in range(1, 7)]
FAR = [f"far{k:02}" for k in range(1, 13)]
ARMS = ("one-spread", "one-ready", "four-spread", "four-ready")
QUESTIONS = {"four practice boards": (("one-spread", "four-spread"), ("one-ready", "four-ready")),
             "distances on each object": (("one-spread", "one-ready"),
                                          ("four-spread", "four-ready"))}
#: added to a share before its logarithm: a clean board counts, and does not count without end
LEAST = 0.002
#: both questions together; the smaller p is held to half of it (Holm)
LEVEL = 0.05
#: a change that is worth having: faults down by a fifth
WORTH = math.log(0.8)


def one(job: tuple[str, str, str, str]) -> dict:
    import marks
    copy, board, held, name = Path(job[0]), job[1], Path(job[2]), job[3]
    row = {"cell": copy.name, "main": name.split(":")[0], "arm": name.split(":")[1], "on": board}
    try:
        return row | marks.attempt(copy, copy / "graded" / board, held, SECONDS, "graded")
    except Exception as exc:            # a fault of the grader is no result: it is run again
        return row | {"failed": f"{type(exc).__name__}: {exc}"[:200]}


def run(a: argparse.Namespace) -> None:
    import lay_out
    key = json.loads((a.work / "key.json").read_text())
    name = {b["name"]: b["name"] for b in json.loads((HERE / "boards.json").read_text())["far"]}
    done = {(r["cell"], r["on"]) for r in read(a.rows) if "failed" not in r}
    jobs = []
    for cell, what in key.items():
        copy = a.work / "graded" / cell
        if not copy.exists():
            shutil.copytree(a.cells / cell, copy, symlinks=True)
        form = lay_out.ARMS[what.split(":")[1]][1]
        for board in FAR:
            if (cell, board) not in done:
                lay_out.give(a.work / "held" / name[board], copy / "graded" / board, form)
                jobs.append((str(copy), board, str(a.work / "held" / name[board]), what))
    # board by board, so that all arms meet the same load
    jobs.sort(key=lambda j: (FAR.index(j[1]), Path(j[0]).name))
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool, a.rows.open("a") as out:
        for f in as_completed([pool.submit(one, j) for j in jobs]):
            out.write(json.dumps(f.result()) + "\n")
            out.flush()


def read(rows: Path) -> list[dict]:
    return [json.loads(x) for x in rows.read_text().splitlines()] if rows.exists() else []


def figure(r: dict, what: str) -> float | None:
    """One mark of one run; ``None`` where the board has no judged pair."""
    n = r["connections"]
    if what == "faults":                # the named figure
        return math.log(LEAST + min(1.0, (r["open"] + r["new_errors"] + r["pair_faults"]) / n))
    if what == "open or wrong":         # the same without pairs
        return math.log(LEAST + min(1.0, (r["open"] + r["new_errors"]) / n))
    if what == "open":
        return min(1.0, r["open"] / n)
    if what == "kept":
        return 1 - r["pair_faults"] / r["pairs"] if r["pairs"] else None
    if what == "joined":
        return float(r["open"] == 0)
    if what == "lost":
        return float(r["open"] >= 0.6 * n)
    return r["new_errors"] / n


def signs(d) -> float:
    """Two-sided exact sign-flip test on the mean of ``d``."""
    x = np.array(d)
    flips = np.array(list(itertools.product((1, -1), repeat=len(x))))
    return float((np.abs(flips @ x) >= abs(x.sum()) - 1e-12).mean())


def open_range(d, level: float) -> tuple[float, float]:
    """The shifts that the test does not refuse at ``level``, by halving."""
    x, out = np.array(d), []
    for way in (-1, 1):
        near, off = 0.0, max(np.ptp(d), 1e-3) * 2
        for _ in range(30):
            half = (near + off) / 2
            if signs(x - x.mean() - way * half) > level:
                near = half
            else:
                off = half
        out.append(float(x.mean() + way * near))
    return out[0], out[1]


def report(a: argparse.Namespace) -> None:
    rows = {(r["cell"], r["on"]): r for r in read(a.rows) if "failed" not in r}
    key = json.loads((a.work / "key.json").read_text())
    out = set(filter(None, a.without.split(",")))
    cell_of = {tuple(n.split(":")): c for c, n in key.items()}
    missing = [(c, b) for c in key for b in FAR if (c, b) not in rows]
    print(f"{len(rows)} runs; missing {missing or 'none'}; left out {sorted(out) or 'none'}\n")

    def far(cell: str, what: str) -> float:
        got = [figure(rows[cell, b], what) for b in FAR if (cell, b) in rows]
        return mean(x for x in got if x is not None)

    def shown(cell: str) -> str:
        return (f"{math.exp(far(cell, 'faults')) - LEAST:.4f}, {far(cell, 'open'):.3f}, "
                f"{far(cell, 'errors'):.3f}, {far(cell, 'kept'):.2f}, "
                f"{12 * far(cell, 'joined'):.0f}, {12 * far(cell, 'lost'):.0f}")
    print("Unseen boards. Each router: middle fault share (geometric), open, errors, pairs kept, "
          "boards joined, boards lost\n\n| main board | " + " | ".join(ARMS) + " |\n|" + "---|" * 5)
    for m in MAINS:
        print(f"| {m} | " + " | ".join(f"{cell_of[m, arm]}: {shown(cell_of[m, arm])}"
                                       for arm in ARMS) + " |")
    print("| middle fault share | " + " | ".join(
        f"{math.exp(mean(far(cell_of[m, arm], 'faults') for m in MAINS)) - LEAST:.4f}"
        for arm in ARMS) + " |\n")

    def contrast(what: str, sides) -> list[float]:
        pairs = [(cell_of[m, x], cell_of[m, y]) for x, y in sides for m in MAINS]
        return [far(y, what) - far(x, what) for x, y in pairs if not out & {x, y}]
    p = {q: signs(contrast("faults", s)) for q, s in QUESTIONS.items()}
    first = min(p, key=p.get)
    good = {q: p[q] <= (LEVEL / 2 if q == first else LEVEL)
            and p[first] <= LEVEL / 2 for q in p}
    for q, sides in QUESTIONS.items():
        d = contrast("faults", sides)
        lo, hi = open_range(d, LEVEL / 2)
        change = mean(d)
        verdict = "not shown" if not good[q] else (
            "helps" if change <= WORTH else "less faults, too little to be worth it"
            if change < 0 else "HARMS")
        print(f"{q}: faults x {math.exp(change):.2f} [{math.exp(lo):.2f}, {math.exp(hi):.2f}], "
              f"p {p[q]:.4f}, {len(d)} pairs, {sum(x < 0 for x in d)} better   <- the named "
              f"figure: {verdict}")
        for what in ("open or wrong", "open", "errors", "kept", "joined", "lost"):
            d = contrast(what, sides)
            lo, hi = open_range(d, LEVEL / 2)
            print(f"    {what:14} {mean(d):+.3f} [{lo:+.3f}, {hi:+.3f}], p {signs(d):.4f}"
                  + (" (logarithm)" if what == "open or wrong" else ""))
    both = [far(cell_of[m, "four-ready"], "faults") - far(cell_of[m, "four-spread"], "faults")
            - far(cell_of[m, "one-ready"], "faults") + far(cell_of[m, "one-spread"], "faults")
            for m in MAINS if not out & {cell_of[m, arm] for arm in ARMS}]
    print(f"both together against one after the other: x {math.exp(mean(both)):.2f}, "
          f"p {signs(both):.4f}, {len(both)} main boards\n")
    print("Each unseen board: open / new errors / pairs not kept, mean of six routers\n\n"
          "| board | connections, pairs | " + " | ".join(ARMS) + " |\n|" + "---|" * 6)
    for b in FAR:
        r = next((r for (_, on), r in rows.items() if on == b), None)
        if r:
            print(f"| {b} | {r['connections']}, {r['pairs']} | " + " | ".join(
                " / ".join(f"{mean(x):.1f}" if (x := [rows[cell_of[m, arm], b][k] for m in MAINS
                                                    if (cell_of[m, arm], b) in rows]) else "-"
                           for k in ("open", "new_errors", "pair_faults"))
                for arm in ARMS) + " |")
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
