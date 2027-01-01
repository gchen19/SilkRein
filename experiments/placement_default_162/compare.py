"""Builds every board of ``boards.json`` with both placers and measures the placements. Needs KiCad 10.

    PYTHONPATH=<checkout>/kicad_mcp python compare.py OUT [BOARD ...]

OUT/<arm>/<board>/ is the project as ``build_project`` writes it; OUT/placed.json has the figures. The rulers
are those of ``placement_tune_1192`` and ``floorplan_162``; they know nothing of either placer's cost."""

import json
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the checkout's packages on the path)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE.parent / "placement_tune_1192"), str(HERE.parent / "floorplan_162")]
import rulers
from decap_loop import decap_rows
from measure import drc_errors

ARMS = ("cascade", "floorplan")


def placer_of(arm):
    """``floorplan`` is what a build does that is told nothing, with its fallback to the cascade."""
    from silkrein.layout.authoring.pcb.placer_types import CASCADE

    return {"placer": CASCADE} if arm == "cascade" else {}


def spec_of(name):
    row = json.loads((HERE / "boards.json").read_text())[name]
    spec = json.loads((ROOT / row["spec"]).read_text())
    spec.pop("placement", None)
    if "size_mm" in row:
        spec["board"] = {**(spec.get("board") or {}), "size_mm": row["size_mm"]}
    return spec


def figures(pcb, circuit):
    from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
    from silkrein.layout.authoring.pcb.placement_board import read_placed_board

    board, problem = read_placed_board(pcb), problem_from_circuit(circuit)
    dx, dy = (problem.rect[k] - board.outline[k] for k in (0, 1))
    poses = {r: (p.at[0] + dx, p.at[1] + dy, p.rot) for r, p in board.parts.items()}
    lines = rulers.ratsnest(rulers.Board(problem, poses, {}))
    pins, cap, loop = decap_rows(board)
    return {
        "length_mm": round(sum(rulers.math.dist(a, b) for _, a, b in lines), 1),
        "crossings": sum(rulers.crossing(a, b) for a, b in rulers.combinations(lines, 2)),
        "decap_pins": pins,
        "decap_mm": cap and round(cap, 2),
        "decap_loop_mm": loop and round(loop, 2),
    }


def one(job):
    out, name, arm = job
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    folder, began = Path(out) / arm / name, time.time()
    try:
        built = build_project(spec_of(name), out_dir=str(folder), project_name=name,
                              schematic=False, place_board=True, generate_pours=True, **placer_of(arm))
    except Exception as e:  # a board the placer refuses is a result
        return name, arm, {"refused": f"{type(e).__name__}: {e}"[:400]}
    row = {"seconds": round(time.time() - began, 1), "ok": built.get("ok")}
    if not built.get("files"):
        return name, arm, {**row, "refused": json.dumps(built.get("error"))[:400]}
    place, pcb = built["placement"], folder / f"{name}.kicad_pcb"
    row |= {"legal": place["legal"], "placer": place["placer"], "drc": drc_errors(pcb)}
    row["far"] = len(place.get("decouplers_far") or ())
    row["warned"] = [w[:200] for w in built.get("warnings") or () if re.search("LEGAL|not met", w)]
    return name, arm, {**row, **figures(pcb, parse_spec(spec_of(name)))}


def main():
    out, *only = sys.argv[1:]
    boards = json.loads((HERE / "boards.json").read_text())
    names = [n for n in boards if not only or n in only]
    rows = {n: {"set": boards[n]["set"]} for n in names}
    with ProcessPoolExecutor(6) as pool:
        for name, arm, row in pool.map(one, [(out, n, a) for n in names for a in ARMS]):
            rows[name][arm] = row
    Path(out, "placed.json").write_text(json.dumps(rows, indent=1) + "\n")
    for name, row in rows.items():
        print(f"{row['set']:6}{name:28}", end="")
        for arm in ARMS:
            r = row[arm]
            if "refused" in r:
                print("REFUSED", r["refused"][:150], end=" | ")
                continue
            print(f"{'ok ' if r['legal'] else 'ILL'} {r['seconds']:5.1f}s {r['length_mm']:7.0f}mm x{r['crossings']:<4}"
                  f"cap {r['decap_mm'] or 0:4.1f} far {r['far']:<3}{r['drc'] or ''}", end=" | ")
        print()


if __name__ == "__main__":
    main()
