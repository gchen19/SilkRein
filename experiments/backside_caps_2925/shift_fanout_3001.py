"""SR-3001: the BGA fanout on copies of a built board with every footprint shifted.

KRT's under-pad escape count on the TFBGA-216 fixture depends on where the
array sits on the board, not only on what is around it: the same board,
moved as a whole by 0.2 mm in x, loses 6 SD escapes. This script measures
that. Each copy moves every footprint by (dx, dy) and leaves the outline and
the zones where they are; it then runs ``fanout_board`` with consent and
prints one JSON row per copy.

Usage (from kicad_mcp/):
  PYTHONPATH=$PWD .venv/bin/python ../experiments/backside_caps_2925/shift_fanout_3001.py \
      BUILD_DIR OUT_DIR FAB_PROFILE dx[,dy] ...
BUILD_DIR holds <name>.kicad_pcb with its .kicad_pro / .kicad_dru.
"""
import json
import re
import shutil
import sys
import time
from pathlib import Path

from kicad_mcp.autorouter.fanout_stage import fanout_board, public


def _blocks(text: str):
    """(start, end, at-string) of every top-level footprint block."""
    for m in re.finditer(r'\(footprint "', text):
        depth, j = 0, m.start()
        while True:
            c = text[j]
            depth += c == "("
            depth -= c == ")"
            if c == ")" and depth == 0:
                break
            j += 1
        blk = text[m.start():j + 1]
        yield m.start(), j + 1, re.search(r"\n\s*\(at ([^)]*)\)", blk).group(1)


def shifted(text: str, dx: float, dy: float) -> str:
    out, last = [], 0
    for s, e, at in _blocks(text):
        f = at.split()
        new = " ".join([f"{float(f[0]) + dx:.4f}", f"{float(f[1]) + dy:.4f}"] + f[2:])
        out += [text[last:s], text[s:e].replace(f"(at {at})", f"(at {new})", 1)]
        last = e
    return "".join(out) + text[last:]


def run(build: Path, out: Path, prof: str, dx: float, dy: float) -> dict:
    pcb = next(build.glob("*.kicad_pcb"))
    d = out / f"dx{dx:+.2f}_dy{dy:+.2f}"
    (d / "fan").mkdir(parents=True, exist_ok=True)
    for side in build.glob(pcb.stem + ".kicad_*"):
        if side.suffix != ".kicad_pcb":
            shutil.copy(side, d / side.name)
            shutil.copy(side, d / "fan" / side.name)
    (d / pcb.name).write_text(shifted(pcb.read_text(), dx, dy))
    t = time.time()
    r = public(fanout_board(d / pcb.name, d / "fan" / pcb.name, allow_via_in_pad=True,
                            fab_profile=prof, timeout_s=1200))
    arr = next(e for e in r["parts"] if e.get("kind") == "area_array")
    k = arr.get("krt") or {}
    return {"dx": dx, "dy": dy, "s": round(time.time() - t, 1), "escaped": arr.get("escaped"),
            "to_escape": arr.get("balls_to_escape"), "krt": [k.get("requested"), k.get("escaped")],
            "krt_unescaped": k.get("unescaped_nets"), "unconnected_after": r.get("unconnected_after"),
            "vias": (r.get("copper") or {}).get("vias")}


if __name__ == "__main__":
    build, out, prof = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    shifts = [tuple(float(v) for v in (a.split(",") + ["0"])[:2]) for a in sys.argv[4:]]
    for s in shifts:
        print(json.dumps(run(build, out, prof, *s)), flush=True)
