"""Lay out the trial (#1054): 18 boards with the files of each arm, and one folder per agent.

    lay.py boards <work> [--jobs 6]
    lay.py cells <work>             24 folders, x01 to x24; key.json says what each one is
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "pilot"),
                str(HERE.parents[2] / "kicad_mcp/scripts")]

ARMS = ("plain", "hard", "pairs", "both")
#: every arm has these: what is allowed
LEGAL = ("rules", "planes", "escape", "grid")
FILES = ("board.kicad_pcb", "board.kicad_pro", "problem.json", "base.json", "pairs.json")
#: for the names of the folders only; which agent gets which is no choice of anybody
SEED = 1054


def numbers(v) -> dict:
    """The same in every arm: the board, without what the sets under test would say of it."""
    import kit
    out = kit.geometry(v)
    out.pop("pairs"), out["features"].pop("differential_pairs", None)
    return out


def figures(v, arm: str, size: int) -> str:
    """The arm's figures as text, filled up to ``size`` characters with a list of parts."""
    import trial_sets
    from silkrein.layout.authoring.pcb.router_brief import router_brief
    held = router_brief("board", LEGAL, view=v)["sets"]
    if arm in ("hard", "both"):
        held["hard"] = trial_sets.hard_set(v)
    if arm in ("pairs", "both"):
        held["pairs"] = trial_sets.pairs_set(v)
    out = {"what": "figures somebody measured on this board; each set names the decision it is "
                   "for. Nets and pads by number, as in problem.json", "sets": held,
           "parts_list": []}
    idle = [{"part": p.ref, "footprint": p.footprint, "side": p.side, "pads": len(p.pads)}
            for p in v.parts]
    idle += [{"pad": p.name, "net": p.net, "at": [round(x, 3) for x in p.at]} for p in v.pads]
    room = size - len(trial_sets.text(out))
    for row in idle:
        if (room := room - len(json.dumps(row)) - 5) < 0:
            break
        out["parts_list"].append(row)
    return trial_sets.text(out)


def board(job: tuple[str, str, str]) -> str:
    import backtest as bt
    import final
    import grade
    import pair_score
    import scan
    from router_bench import census
    name, source, folder = job[0], Path(job[1]), Path(job[2])
    if (folder / "strict.json").exists():
        return f"{name} is there"
    folder.mkdir(parents=True, exist_ok=True)
    v = bt.stripped_view(source, folder)
    p = numbers(v)
    number = {n: k for k, n in enumerate(v.nets)}
    named = [[number[n] for n in pair] for pair in v.pairs]
    judged = [r for r in pair_score.measure(p, scan.person(source, v), named)
              if pair_score.kept(r) and max(r["mm"]) >= pair_score.LEAST_MM]
    (folder / "pairs.json").write_text(json.dumps([r["pair"] for r in judged]))
    size = len(figures(v, "both", 0))
    for arm in ARMS:
        (folder / f"figures.{arm}.json").write_text(figures(v, arm, size))
    (folder / "problem.json").write_text(json.dumps(p))
    text = (folder / "bare.kicad_pcb").read_text()
    (folder / "board.kicad_pcb").write_text(
        re.sub(r"\n\t\(title_block\n.*?\n\t\)", "", text, count=1, flags=re.DOTALL))
    shutil.move(folder / "bare.kicad_pro", folder / "board.kicad_pro")
    (folder / "bare.kicad_pcb").unlink()
    base = census(grade.drc(folder / "board.kicad_pcb"))
    (folder / "base.json").write_text(json.dumps(base))
    final.strict_base(folder)
    return (f"{name}: {len(p['connections'])} connections, KiCad {base['unconnected']} open, "
            f"{len(judged)} pairs judged, figures {size // 1000} kB")


def cells(work: Path) -> None:
    old = (HERE.parents[1] / "agent_routers_919" / "BRIEF.md").read_text()
    method = old[old.index("## Measure the board first"):old.index("# Fixed rules of the test")]
    head, tail = (HERE / "BRIEF.md").read_text().split("<<METHOD>>\n")
    names = [f"x{k:02}" for k in range(1, 25)]
    random.Random(SEED).shuffle(names)
    key = {}
    for (own, arm), cell in zip([(f"own{k}", a) for k in range(1, 7) for a in ARMS], names,
                                strict=True):
        key[cell] = f"{own}-{arm}"
        mine = work / "cells" / cell / "boards" / "own"
        mine.mkdir(parents=True, exist_ok=True)
        for f in FILES:
            shutil.copy(work / "boards" / own / f, mine / f)
        shutil.copy(work / "boards" / own / f"figures.{arm}.json", mine / "figures.json")
        (work / "cells" / cell / "BRIEF.md").write_text(head + method + tail)
        sh = work / "cells" / cell / "try.sh"
        sh.write_text(f'#!/bin/sh\n# ./try.sh [cpu seconds] [note]\ncd "$(dirname "$0")"\n'
                      f'S=${{1:-120}}; [ $# -gt 0 ] && shift\nexec "{sys.executable}" '
                      f'"{HERE / "judge.py"}" try . boards/own "$S" "$@"\n')
        sh.chmod(0o755)
    (work / "key.json").write_text(json.dumps(dict(sorted(key.items())), indent=1) + "\n")
    print(len(key), "cells")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("what", choices=("boards", "cells"))
    ap.add_argument("work", type=Path)
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    work = a.work.resolve()
    if a.what == "cells":
        cells(work)
        return 0
    import router_bench_corpus as corpus
    jobs = [(b["name"], str(corpus.cache_root() / b["list"] / b["board"] / "board.kicad_pcb"),
             str(work / "boards" / b["name"]))
            for b in json.loads((HERE / "boards.json").read_text())["boards"]]
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool:
        for f in as_completed([pool.submit(board, j) for j in jobs]):
            print(f.result(), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
