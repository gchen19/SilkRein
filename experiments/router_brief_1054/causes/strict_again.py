"""Count ``strict_new`` again for runs that were graded without their project (#1054).

    strict_again.py <rows.jsonl> <folder of cells> <folder of cases> [--jobs 4]

Until 2026-12-28 ``pilot/final.py`` copied the routed board without its ``.kicad_pro``, and KiCad
held it to 0.2 mm for tracks and clearances. The score never used that count.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "kicad_mcp/scripts"), str(HERE.parent / "pilot")]

import final
from router_bench import net_new_errors


def again(row: dict, cell: str, name: str, last: Path, source: Path) -> dict:
    routed = last / f"{name}.kicad_pcb"
    if "strict_new" not in row:
        return row
    if routed.with_name(f"{name}.kicad_pro").exists():
        got = final.counts(routed.with_suffix(".strict.json"))
    else:
        for ext in (".kicad_pro", ".kicad_dru"):
            if (side := (source / "board.kicad_pcb").with_suffix(ext)).exists():
                shutil.copy(side, routed.with_name(f"{name}{ext}"))
        got = final.strict(routed)
    base = json.loads((source / "strict.json").read_text())
    if row["strict_new"] != (new := net_new_errors(got, base)):
        print(cell, name, row["strict_new"], "->", new, flush=True)
    return row | {"strict_new": new, "shorts": got["shorts"],
                  "capped": got["unconnected"] >= 499 or max(got["drc_kinds"].values(),
                                                             default=0) >= 199,
                  "hole_warnings": got["hole_warnings"] - base["hole_warnings"]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("rows", type=Path), ap.add_argument("cells", type=Path)
    ap.add_argument("cases", type=Path), ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    rows = final.read(a.rows)
    key = {n: c for c, n in json.loads((a.cells / "key.json").read_text()).items()}
    def do(row: dict) -> dict:
        cell = key[row["cell"]]
        name = row["board"] + (f".{row['form']}" if "form" in row else "")
        source = a.cases / cell / name
        return again(row, cell, name, a.cells / cell / "last",
                     source if source.exists() else a.cases / cell / "graded" / name)
    with ThreadPoolExecutor(a.jobs) as pool:
        rows = list(pool.map(do, rows))
    a.rows.with_suffix(".tmp").write_text("".join(json.dumps(r) + "\n" for r in rows))
    a.rows.with_suffix(".tmp").replace(a.rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
