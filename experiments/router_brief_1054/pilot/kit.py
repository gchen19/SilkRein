"""Lay out the folders of the pilot (#1054): the boards, and one folder per agent.

    kit.py <work folder>        needs router_bench_corpus.py prepare --corpus pcbench-4l first
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import backtest as bt
import router_bench_corpus as corpus
from silkrein.layout.authoring.pcb.router_brief import SETS, router_brief
from silkrein.layout.authoring.pcb.router_brief.problem import features, problem

#: neutral name -> PCBench board. ``own`` boards are given to agents, ``far`` ones never are.
OWN = {"alpha": "eeg_brainboardv1", "beta": "draco_draco"}
FAR = {"far1": "Aria_Aria", "far2": "PocketBone_pocketbone-kicad",
       "far3": "kitspace_dropbot_control_board", "far4": "S1G-Mod_S1G_Mod_868",
       "far5": "a123-battery-integration_BCM", "far6": "headstage-adapter_headstage adapter"}
LEGAL, STRATEGIC = ("rules", "planes", "escape", "grid"), ("nets", "congestion", "order")
ARMS = {"base": (), "legal": LEGAL, "strategic": STRATEGIC, "both": LEGAL + STRATEGIC}


def geometry(v) -> dict:
    """The same in every arm: the board as numbers, without what the sets would say of it."""
    out = problem(v)
    for layer in out["layers"]:
        layer.pop("signals_allowed"), layer.pop("plane_nets")
    for net in out["nets"]:
        net.pop("role")
    out["board"] = "board"
    out["features"] = {k: x for k, x in features(v).items()
                       if k not in ("pours_on_signal_layers", "plane_layers")}
    return out


def figures(v, names: tuple, size: int) -> str:
    """The arm's sets as text, padded to ``size`` characters with a list of parts and pads."""
    out = {"what": "figures somebody measured on this board; each set names the decision it is for",
           "sets": router_brief("board", names, view=v)["sets"] if names else {}, "parts_list": []}
    idle = [{"part": p.ref, "footprint": p.footprint, "side": p.side, "pads": len(p.pads)}
            for p in v.parts]
    idle += [{"pad": p.name, "net": p.net, "at": [round(x, 3) for x in p.at]} for p in v.pads]
    room = size - len(json.dumps(out, indent=1))
    for row in idle:
        if (room := room - len(json.dumps(row, indent=1)) - 12) < 0:
            break
        out["parts_list"].append(row)
    return json.dumps(out, indent=1)


def lay_out(name: str, source: str, boards: Path) -> None:
    folder = boards / name
    folder.mkdir(parents=True, exist_ok=True)
    v = bt.stripped_view(corpus.cache_root() / "kicad10-4l" / source / "board.kicad_pcb", folder)
    pcb = folder / "board.kicad_pcb"
    text = (folder / "bare.kicad_pcb").read_text()
    pcb.write_text(re.sub(r"\n\t\(title_block\n.*?\n\t\)", "", text, count=1, flags=re.DOTALL))
    shutil.move(folder / "bare.kicad_pro", folder / "board.kicad_pro")
    (folder / "problem.json").write_text(json.dumps(geometry(v)))
    size = len(figures(v, ARMS["both"], 0))
    for arm, names in ARMS.items():
        (folder / f"figures.{arm}.json").write_text(figures(v, names, size))
    (folder / "bare.kicad_pcb").unlink()
    subprocess.run([sys.executable, str(HERE / "grade.py"), "base", str(folder)], check=True)


def main() -> int:
    work = Path(sys.argv[1]).resolve()
    for name, source in (OWN | FAR).items():
        lay_out(name, source, work / "boards")
    old = (HERE.parents[1] / "agent_routers_919" / "BRIEF.md").read_text()
    method = old[old.index("## Measure the board first"):old.index("# Fixed rules of the test")]
    head, tail = (HERE / "BRIEF.md").read_text().split("<<METHOD>>\n")
    for board in OWN:
        for arm in ARMS:
            cell = work / "cells" / f"{board}-{arm}"
            mine = cell / "boards" / "own"
            mine.mkdir(parents=True, exist_ok=True)
            for f in ("board.kicad_pcb", "board.kicad_pro", "problem.json", "base.json"):
                shutil.copy(work / "boards" / board / f, mine / f)
            shutil.copy(work / "boards" / board / f"figures.{arm}.json", mine / "figures.json")
            (cell / "BRIEF.md").write_text(head + method + tail)
            sh = cell / "try.sh"
            sh.write_text(f'#!/bin/sh\n# ./try.sh [cpu seconds] [note]\ncd "$(dirname "$0")"\n'
                          f'S=${{1:-120}}; [ $# -gt 0 ] && shift\nexec "{sys.executable}" '
                          f'"{HERE / "grade.py"}" try . boards/own "$S" "$@"\n')
            sh.chmod(0o755)
    print("sets:", ", ".join(SETS), "| cells:", len(OWN) * len(ARMS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
