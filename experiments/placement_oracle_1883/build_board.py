"""SR-1883 — turn a placement JSON into an unrouted board through the MCP's own path.

usage: build_board.py <spec.json> <placement.json> <out_dir> [name]

placement.json::

    {"board_mm": [W, H],
     "parts": {"U1": [x_mm, y_mm, rotation_deg], ...}}   # every ref in the spec

Every part becomes a locked ``fixed`` entry in ``<name>.constraints.json`` (the
arm-E mechanism of SR-1810), ``board.size_mm`` is set, and ``build_project`` is
run board-only (``schematic=False``) with a GND pour. The caller's judgement is
the placement and nothing else: no file-format work, no routing.

Prints one JSON line: the board path, refs the build did not honour (pose drift
over 0.01 mm / 0.1 deg), and build warnings.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from kicad_mcp.authoring import build_project

spec = json.loads(Path(sys.argv[1]).read_text())
place = json.loads(Path(sys.argv[2]).read_text())
out = Path(sys.argv[3])
name = sys.argv[4] if len(sys.argv) > 4 else Path(sys.argv[1]).name.split(".")[0]
out.mkdir(parents=True, exist_ok=True)

refs = [p["ref"] for p in spec["parts"]]
missing = [r for r in refs if r not in place["parts"]]
unknown = [r for r in place["parts"] if r not in refs]
if missing or unknown:
    print(json.dumps({"ok": False, "missing_refs": missing, "unknown_refs": unknown}))
    sys.exit(2)

spec.setdefault("board", {})["size_mm"] = list(place["board_mm"])
(out / f"{name}.constraints.json").write_text(json.dumps({
    "version": 1,
    "fixed": [{"ref": r, "x_mm": float(x), "y_mm": float(y), "rotation_deg": float(rot), "lock": True}
              for r, (x, y, rot) in place["parts"].items()]}, indent=1))

t = time.time()
res = build_project(spec, out, project_name=name, schematic=False, place_board=True,
                    place_intent=False, generate_pours=True)
pcb = out / f"{name}.kicad_pcb"
text = pcb.read_text() if pcb.exists() else ""

# The contract is "the board carries the caller's poses". Read them back off
# the emitted file, relative to the common translation (the build centres the
# board on the page), instead of trusting the result dict.
emitted = {}
for m in re.finditer(r'\(footprint\s+"[^"]*".*?\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\)'
                     r'.*?\(property\s+"Reference"\s+"([^"]+)"', text, re.S):
    emitted[m.group(4)] = (float(m.group(1)), float(m.group(2)), float(m.group(3) or 0.0))
drift = {}
if emitted:
    dxs = sorted(emitted[r][0] - place["parts"][r][0] for r in refs if r in emitted)
    dys = sorted(emitted[r][1] - place["parts"][r][1] for r in refs if r in emitted)
    dx, dy = dxs[len(dxs) // 2], dys[len(dys) // 2]
    for r in refs:
        if r not in emitted:
            drift[r] = "absent"
            continue
        ex, ey, er = emitted[r]
        px, py, pr = place["parts"][r]
        d = max(abs(ex - dx - px), abs(ey - dy - py))
        dr = abs((er - pr + 180) % 360 - 180)
        if d > 0.01 or dr > 0.1:
            drift[r] = [round(d, 3), round(dr, 1)]
print(json.dumps({"ok": bool(res.get("ok")) and pcb.exists(), "pcb": str(pcb), "build_s": round(time.time() - t, 1),
                  "page_offset_mm": [round(dx, 3), round(dy, 3)] if emitted else None,
                  "not_honoured": drift, "warnings": (res.get("warnings") or [])[:20]}, default=str))
