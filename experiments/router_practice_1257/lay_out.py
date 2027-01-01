"""Lay out the trial (#1257): the boards in both forms, and one folder per agent.

    lay_out.py boards <work> [--jobs 6]     work/held/<board>: for the grader; both forms
    lay_out.py cells <work> <cells>         24 folders y01 to y24; work/key.json says which is which
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "router_brief_1054"
sys.path[:0] = [str(HERE), str(OLD / "trial"), str(OLD), str(OLD / "pilot"),
                str(HERE.parents[1] / "kicad_mcp/scripts")]

#: boards to practise on, form of the rules
ARMS = {"one-spread": (1, "spread"), "one-ready": (1, "ready"),
        "four-spread": (4, "spread"), "four-ready": (4, "ready")}
SEED = 1257
#: rules that the problem file states as distances
STATED = ("clearance", "hole_clearance", "copper_edge_clearance", "solder_mask_bridge")
READY = ("**`keep` is the one distance to hold**: every pad, net and hole has it, and clearance, "
         "mask opening and hole distance are already in it (`fields` says how two of them "
         "combine). `nets[i]` also has the track width, clearance and via size. `minima` are the "
         "limits of the board that hold for every net.")
SPREAD = ("**`rules` has the distances to hold**: the clearance of each net class, the mask "
          "opening, the hole distance and the edge distance, all of which apply (`fields` says how "
          "they combine); a pad that differs has its own `clearance` or `mask_margin`. "
          "`rules.classes` also has the track width and via size. `rules.minima` are the limits "
          "of the board that hold for every net.")


def hold(folder: Path) -> list[str]:
    """Make KiCad count every distance that the problem file states as an error: some projects
    only warn, and their agents would learn from the grader that the file asks too much."""
    import grade
    from router_bench import census
    pro = json.loads((folder / "board.kicad_pro").read_text())
    said = pro["board"]["design_settings"].setdefault("rule_severities", {})
    if odd := [k for k in STATED if said.get(k, "error") != "error"]:
        said |= dict.fromkeys(odd, "error")
        (folder / "board.kicad_pro").write_text(json.dumps(pro, indent=2))
        (folder / "base.json").write_text(json.dumps(census(grade.drc(folder / "board.kicad_pcb"))))
    return odd


def board(job: tuple[str, str, str]) -> str:
    import lay
    import spread
    from silkrein.layout.authoring.pcb.router_brief.view import read_view
    folder = Path(job[2])
    said = lay.board(job)
    if not job[0].startswith("far") and (odd := hold(folder)):
        said += f"; now errors: {', '.join(odd)}"
    ready = json.loads((folder / "problem.json").read_text())
    form = spread.spread(ready, read_view(folder / "board.kicad_pcb"))
    if bad := spread.same(ready, form):
        return f"{job[0]}: THE FORMS DIFFER in {len(bad)}: {bad[:4]}"
    (folder / "problem.ready.json").write_text(json.dumps(ready))
    (folder / "problem.spread.json").write_text(json.dumps(form))
    figures = json.loads((folder / "figures.plain.json").read_text())
    figures.pop("parts_list")
    (folder / "figures.ready.json").write_text(json.dumps(figures, indent=1))
    figures["sets"]["rules"]["mask"]["why"] = (
        "foreign copper inside a pad's mask opening is a solder-mask error. Hold each pad to its "
        "own margin (rules.mask_margin in the problem file, or the pad's own): the largest one, "
        "kept from every pad, closes ways that are open")
    (folder / "figures.spread.json").write_text(json.dumps(figures, indent=1))
    return f"{said}; both forms ask the same"


def give(held: Path, to: Path, form: str) -> None:
    """What an agent, or its router, sees of a board."""
    to.mkdir(parents=True, exist_ok=True)
    for f in ("board.kicad_pcb", "board.kicad_pro"):
        shutil.copy(held / f, to / f)
    for f in ("problem", "figures"):
        shutil.copy(held / f"{f}.{form}.json", to / f"{f}.json")


def brief(boards: int, form: str) -> str:
    old = (HERE.parent / "agent_routers_919" / "BRIEF.md").read_text()
    one = boards == 1
    words = {
        "METHOD\n": lambda: old[old.index("## Measure the board first"):
                                old.index("# Fixed rules of the test")],
        "BOARDS": lambda: ("You have one printed circuit board, already placed and not routed."
                           if one else "You have four printed circuit boards, already placed and "
                           "not routed."),
        "IT": lambda: "the board" if one else "them", "EACH": lambda: "the board" if one
        else "each board", "THIS": lambda: "this board" if one else "these boards",
        "HERE": lambda: "on this board" if one else "on these boards",
        "FOLDERS": lambda: ("- `boards/b1`: the board.\n" if one else
                            "- `boards/b1` to `boards/b4`: four different boards.\n"),
        "SHARE": lambda: "" if one else ", for all four boards together: you decide how to "
                                        "divide them",
        "RULES": lambda: READY if form == "ready" else SPREAD}
    text = (HERE / "BRIEF.md").read_text()
    for k, say in words.items():
        text = text.replace("<<" + k.replace("\n", ">>\n") + ("" if k.endswith("\n") else ">>"),
                            say())
    if "<<" in text:
        raise ValueError(text[text.index("<<"):][:40])
    return text


def cells(work: Path, out: Path) -> None:
    chosen = json.loads((HERE / "boards.json").read_text())
    names = [f"y{k:02}" for k in range(1, 25)]
    random.Random(SEED).shuffle(names)
    key, grader = {}, work / "grader"
    grader.mkdir(exist_ok=True)
    for (main, arm), cell in zip([(m, a) for m in chosen["mains"] for a in ARMS], names,
                                 strict=True):
        count, form = ARMS[arm]
        key[cell] = f"{main['name']}:{arm}"
        mine = [main["board"], *main["practice"]][:count]
        for k, b in enumerate(mine, 1):
            give(work / "held" / b, out / cell / "boards" / f"b{k}", form)
        (grader / f"{cell}.json").write_text(json.dumps(
            {f"b{k}": str(work / "held" / b) for k, b in enumerate(mine, 1)}))
        (out / cell / "BRIEF.md").write_text(brief(count, form))
        sh = out / cell / "try.sh"
        sh.write_text(f'#!/bin/sh\n# ./try.sh <board> [cpu seconds] [note]\ncd "$(dirname "$0")"\n'
                      f'B=${{1:-b1}}; [ $# -gt 0 ] && shift\nS=${{1:-120}}; [ $# -gt 0 ] && shift\n'
                      f'TRIAL_GRADER="{grader}" exec "{sys.executable}" '
                      f'"{HERE / "marks.py"}" try . "$B" "$S" "$@"\n')
        sh.chmod(0o755)
    (work / "key.json").write_text(json.dumps(dict(sorted(key.items())), indent=1) + "\n")
    print(len(key), "cells")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("what", choices=("boards", "cells"))
    ap.add_argument("work", type=Path)
    ap.add_argument("cells", type=Path, nargs="?")
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    work = a.work.resolve()
    if a.what == "cells":
        cells(work, a.cells.resolve())
        return 0
    import router_bench_corpus as corpus
    chosen = json.loads((HERE / "boards.json").read_text())
    jobs = [(b["name"], str(corpus.cache_root() / b["list"] / b["board"] / "board.kicad_pcb"),
             str(work / "held" / b["name"])) for b in (*chosen["boards"], *chosen["far"])]
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as pool:
        for f in as_completed([pool.submit(board, j) for j in jobs]):
            print(f.result(), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
