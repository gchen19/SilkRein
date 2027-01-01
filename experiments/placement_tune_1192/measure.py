"""Build every spec with this checkout's floorplan placer and measure it beside the direct board.

    python measure.py OUT [BOARD ...]     boards by the start of their name, else all; needs KiCad 10

Each board is built as ``build_project`` builds it, graded by KiCad's DRC, and held against the rules
written for its brief. ``PYTHONPATH=<checkout>/kicad_mcp`` chooses the placer that is measured."""

import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the checkout's packages on the path)
import rulers

HERE = Path(__file__).resolve().parent
KEYS = ("missed", "off_mm", "length_mm", "crossings")


def drc_errors(pcb):
    out = pcb.with_name("drc.json")
    cli = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
    ask = [cli, "pcb", "drc", "--format", "json", "--severity-all", "-o", str(out), str(pcb)]
    subprocess.run(ask, capture_output=True, check=True)
    rows = json.loads(out.read_text())["violations"]
    return dict(Counter(r["type"] for r in rows if r["severity"] == "error"))


def measured(pcb, problem, rules):
    from silkrein.layout.authoring.pcb.placement_board import read_placed_board

    board = read_placed_board(pcb)
    dx, dy = (problem.rect[k] - board.outline[k] for k in (0, 1))
    poses = {r: (p.at[0] + dx, p.at[1] + dy, p.rot) for r, p in board.parts.items()}
    yards = {r: p.courtyard_local for r, p in board.parts.items()}
    return rulers.score(rulers.Board(problem, poses, yards), rules)


def one(job):
    out, name = job
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.layout.authoring.pcb.floorplan import from_circuit

    spec = json.loads((HERE / "specs" / f"{name}.json").read_text())
    spec["placement"] = spec.get("placement") or {}
    seen, solve = [], from_circuit.solve
    from_circuit.solve = lambda problem, *a, **k: seen.append(problem) or solve(problem, *a, **k)
    folder, began = Path(out) / name, time.time()
    try:
        built = build_project(
            spec, out_dir=str(folder), project_name=name, schematic=False, place_board=True
        )
    except Exception as e:  # a board the placer refuses is a result
        return name, {"refused": str(e)[:200]}
    finally:
        from_circuit.solve = solve
    took = round(time.time() - began)
    pcb = folder / f"{name}.kicad_pcb"
    rules = json.loads((HERE / "rules" / f"{name}.json").read_text())
    row = {
        "seconds": took,
        "ok": built.get("ok"),
        "legal": built["placement"]["legal"],
        "drc_errors": drc_errors(pcb),
        "placer": measured(pcb, seen[0], rules),
    }
    with tempfile.TemporaryDirectory() as tmp:
        ref = Path(tmp) / f"{name}.kicad_pcb"
        ref.write_bytes(gzip.decompress((HERE / "reference" / f"{ref.name}.gz").read_bytes()))
        row["direct"] = measured(ref, seen[0], rules)
    return name, row


def line(name, legal, seconds, pairs, errors=""):
    cells = (f"{a:g} ({b:g})".rjust(17) for a, b in pairs)
    print(name.ljust(16), str(legal).ljust(5), str(seconds).rjust(4), *cells, errors)


def main():
    out, *only = sys.argv[1:]
    names = [f.stem for f in sorted((HERE / "specs").glob("*.json"))]
    names = [n for n in names if not only or n.startswith(tuple(only))]
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as pool:
        rows = dict(pool.map(one, [(out, n) for n in names]))
    Path(out, "rows.json").write_text(json.dumps(rows, indent=1))
    heads = (f"{k.removesuffix('_mm')} (direct)".rjust(17) for k in KEYS)
    print("board".ljust(16), "legal", "   s", *heads, "DRC errors")
    for name, row in rows.items():
        if "refused" in row:
            print(name.ljust(16), "refused:", row["refused"])
            continue
        pairs = [(row["placer"][k], row["direct"][k]) for k in KEYS]
        line(name, row["legal"], row["seconds"], pairs, row["drc_errors"] or "")
    built = [r for r in rows.values() if "refused" not in r]
    line("sum", "", "", [[round(sum(r[s][k] for r in built), 1) for s in ("placer", "direct")] for k in KEYS])


if __name__ == "__main__":
    main()
