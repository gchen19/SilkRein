"""Baseline: the same circuit with NO `draw` (default schematic layout). usage: build_baseline.py <out_dir> [strict]
`strict` keeps build_project's default gates (the default build of this spec is REFUSED — see notes.md, defect 1);
without it the build passes strict_wire_on_pin=False so a sheet exists to compare against."""
import json, sys, time, os, shutil, traceback
from kicad_mcp.tools import authoring
N = "rs485_node"; out = sys.argv[1]; os.makedirs(out, exist_ok=True)
spec = json.load(open(os.environ.get("SPEC_IN", f"{N}.spec.pristine.json")))
spec.pop("draw", None)
kw = dict(preserve_edits=False, auto_split=False)
if "strict" not in sys.argv: kw["strict_wire_on_pin"] = False
if os.environ.get("BOARD") == "1":
    shutil.copy(f"{N}.constraints.json", f"{out}/{N}.constraints.json")
    kw.update(place_board=True, generate_pours=True, pour_thermal=False)
t = time.time()
try:
    r = authoring.build_project(spec, out, N, **kw)
except Exception as e:
    traceback.print_exc(); print("BUILD RAISED", type(e).__name__, round(time.time() - t, 1)); sys.exit(1)
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
print("ok", r.get("ok"), "wall", r["_wall_s"], "lever_selection", r.get("lever_selection"))
for w in r.get("warnings", []): print("  W:", str(w)[:300])
for key in ("lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body", "netlist_partition"):
    v = r.get(key); print(key, (v if not isinstance(v, dict) else {k: v[k] for k in v if k != "items"}))
print(authoring.render_schematic(f"{out}/{N}.kicad_sch", f"{out}/sch.png", dpi=110)["pages"])
