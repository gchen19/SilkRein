"""Inject the agent's `draw` list (and per-part fields) into the spec copy.

Usage: python set_draw.py draw_vN.json
Only `draw` and per-part `role`/`rotation_deg`/`mirror` fields change; parts,
symbols, values, nets and _lib_symbols are untouched.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = HERE / "jetson_agx_thor_baseboard_som_io2_blk0.spec.json"

layout = json.loads(Path(sys.argv[1]).read_text())
spec = json.loads(SPEC.read_text())
spec["draw"] = layout["draw"]
part_fields = layout.get("parts", {})
for p in spec["parts"]:
    for k in ("role", "rotation_deg", "mirror"):
        p.pop(k, None)
    for k, v in part_fields.get(p["ref"], {}).items():
        p[k] = v
SPEC.write_text(json.dumps(spec, indent=1) + "\n")
print("draw entries:", len(spec["draw"]), "part overrides:", part_fields)
