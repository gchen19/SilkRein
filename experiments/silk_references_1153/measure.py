"""Arrange the references of finished boards and let KiCad count what is left (#1153).

    PYTHONPATH=<checkout>/kicad_mcp python measure.py [OUT]            # the boards of this folder
    PYTHONPATH=<checkout>/kicad_mcp python measure.py OUT --boards DIR # every .kicad_pcb in DIR

Needs ``kicad-cli`` on the path. ``--shrunk`` measures only how many references fit, on the boards
made smaller and smaller.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import json
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import kicad_mcp  # noqa: F401  (sets up the package paths)
from silkrein.layout.authoring.pcb import silk_board
from silkrein.layout.authoring.pcb.silk_refs import arrange_references

HERE = Path(__file__).parent
KINDS = ("silk_overlap", "silk_over_copper", "silk_edge_clearance")
PROJECT = {"board": {"design_settings": {"rule_severities": dict.fromkeys(KINDS, "warning")}}}


def read(path: Path) -> str:
    return gzip.open(path, "rt").read() if path.suffix == ".gz" else path.read_text()


def rows(text: str, path: Path) -> list[dict]:
    """KiCad's silkscreen rows. ``silk_over_copper`` is off in a built project (#1154), on here."""
    path.write_text(text)
    path.with_suffix(".kicad_pro").write_text(json.dumps(PROJECT))
    out = path.with_suffix(".drc.json")
    cmd = ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all"]
    subprocess.run([*cmd, "-o", str(out), str(path)], capture_output=True, check=True)
    return [v for v in json.loads(out.read_text())["violations"] if v["type"] in KINDS]


def count(found: list[dict]) -> str:
    kinds = collections.Counter(v["type"] for v in found)
    named = sum(any("Reference" in i["description"] for i in v["items"]) for v in found)
    return f"{'/'.join(str(kinds[k]) for k in KINDS)} ({named} with a reference)"


def one(out: Path, path: Path) -> tuple:
    name, text = path.name.split(".")[0], read(path)
    new, report = arrange_references(text)
    before, after = rows(text, out / f"{name}_before.kicad_pcb"), rows(new, out / f"{name}.kicad_pcb")
    return name, report, before, after


def room(path: Path) -> tuple[float, int, int, int]:
    """How much of the board is parts and pads, the references, and how many fit at 1.0 and 0.8 mm."""
    text = read(path)
    board = silk_board._read(text)
    x0, y0, x1, y1 = silk_board._around([p for e in board.edges for p in e])
    boxes = [p.own.box for p in board.parts if p.own]
    full = 100 * sum((b[2] - b[0]) * (b[3] - b[1]) for b in boxes) / ((x1 - x0) * (y1 - y0))
    big, small = (arrange_references(text, min_height_mm=h)[1] for h in (1.0, 0.8))
    n = big["references"]
    return full, n, n - len(big["left_off"]), n - len(small["left_off"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", nargs="?", type=Path, default=Path(tempfile.mkdtemp()))
    ap.add_argument("--boards", type=Path, default=HERE / "boards")
    ap.add_argument("--shrunk", action="store_true")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(6) as pool:
        if a.shrunk:
            paths = sorted([*(HERE / "shrunk").glob("*.gz"), *(HERE / "boards").glob("*.gz")])
            got = list(pool.map(room, paths))
            print("covered   boards  shown at 1.0 mm  at 0.8 mm")
            for lo, hi in ((0, 25), (25, 40), (40, 55), (55, 70), (70, 999)):
                q = [g for g in got if lo <= g[0] < hi]
                n = sum(g[1] for g in q) or 1
                share = [round(100 * sum(g[i] for g in q) / n) for i in (2, 3)]
                print(f"{lo:3}-{hi:<3} %  {len(q):4}  {share[0]:10} %  {share[1]:10} %")
            return
        total = collections.Counter()
        paths = sorted(p for p in a.boards.iterdir() if ".kicad_pcb" in p.name)
        for name, r, before, after in pool.map(partial(one, a.out), paths):
            left = ", ".join(r["left_off"]) or "-"
            print(f"{name:18} {count(before)} -> {count(after)}; {r['references']} references, off: {left}")
            total.update(references=r["references"], left_off=len(r["left_off"]))
            total["rows before"] += len(before)
            total["rows after"] += len(after)
    print(dict(total))


if __name__ == "__main__":
    main()
