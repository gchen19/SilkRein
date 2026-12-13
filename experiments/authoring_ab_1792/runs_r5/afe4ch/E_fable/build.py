"""E_fable helper: build_project from a spec copy, dump the result, render the schematic."""
import json, sys, time, os
from kicad_mcp.tools import authoring

spec_path, out_dir = sys.argv[1], sys.argv[2]
kw = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
spec = json.load(open(spec_path))
os.makedirs(out_dir, exist_ok=True)
t = time.time()
r = authoring.build_project(spec, out_dir, "afe4ch", preserve_edits=False, auto_split=False, **kw)
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open(os.path.join(out_dir, "build_result.json"), "w"), indent=1, default=str)
print("ok", r.get("ok"), "wall", r["_wall_s"], "engine", r.get("engine"))
for w in r.get("warnings", []):
    print("WARN:", w[:300])
d = r.get("draw")
if d:
    for i, e in enumerate(d.get("entries", [])):
        print(f"draw[{i}]", e.get("decision"), "|", str(e.get("rationale"))[:300], "| undrawn", e.get("undrawn"), "| partial", e.get("partial"), "| labelled", e.get("labelled"))
    print("drift:", d.get("drift"))
print("lethal:", r.get("lethal_wire_on_pin"), r.get("lethal_visual_short", {}).get("total"), r.get("lethal_wire_on_body", {}).get("total"))
print("lever_selection:", r.get("lever_selection"))
print("layer2:", json.dumps(r.get("layer2"), default=str)[:600])
rr = authoring.render_schematic(os.path.join(out_dir, "afe4ch.kicad_sch"), os.path.join(out_dir, "sch.png"), dpi=110)
rr2 = authoring.render_schematic(os.path.join(out_dir, "afe4ch.kicad_sch"), os.path.join(out_dir, "sch_crop.png"), dpi=200, crop=True)
print("crop:", rr2.get("width_px"), rr2.get("height_px"))
print("render:", rr.get("pages"), rr.get("width_px"), rr.get("height_px"))
