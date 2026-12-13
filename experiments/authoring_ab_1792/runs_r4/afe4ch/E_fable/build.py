"""Build + render helper. usage: build.py <out_dir> [--no-board]"""
import json, sys, time, os
from kicad_mcp.tools import authoring
out = sys.argv[1]; os.makedirs(out, exist_ok=True)
import shutil
if os.path.abspath(out) != os.path.abspath("."): shutil.copy("afe4ch.constraints.json", f"{out}/afe4ch.constraints.json")
spec = json.load(open(os.environ.get("SPEC_IN", "afe4ch.spec.json")))
kw = dict(preserve_edits=False, auto_split=False, sch_gd_levers={"label_outward_justify": True, **json.loads(os.environ.get("EXTRA_LEVERS", "{}"))})
if "--no-board" in sys.argv:
    kw["schematic"] = True
else:
    kw.update(place_board=True, generate_pours=True, pour_thermal=False)
t = time.time()
try:
    r = authoring.build_project(spec, out, "afe4ch", **kw)
except Exception as e:
    import traceback; traceback.print_exc(); sys.exit(1)
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
print("ok", r.get("ok"), "wall", r["_wall_s"])
pl = r.get("placement") or {}
print("placement: locked", len(pl.get("locked_anchors") or []), "legal", pl.get("legal"), "board_score", json.dumps(pl.get("board_score"), default=str)[:800])
print("outline_fit", r.get("outline_fit"), "outline_ok", r.get("outline_ok"))
for w in r.get("warnings", []): print("  W:", w)
d = r.get("draw") or {}
for i, e in enumerate(d.get("entries", [])):
    dec = e.get("decision"); 
    if dec != "posed" or e.get("drift") or e.get("partial") or e.get("labelled") or e.get("retracted"):
        print(f"  draw[{i}] {dec}: {str(e.get('rationale'))[:300]} | partial={e.get('partial')} labelled={e.get('labelled')} drift={e.get('drift')}")
print("draw summary:", {k: v for k, v in d.items() if k != "entries"})
for key in ("lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body", "netlist_partition"):
    v = r.get(key); print(key, (v if not isinstance(v, dict) else {k: v[k] for k in v if k != "items"}))
print(authoring.render_schematic(f"{out}/afe4ch.kicad_sch", f"{out}/sch.png", dpi=110)["pages"])
if "--no-board" not in sys.argv:
    print(authoring.render_pcb(f"{out}/afe4ch.kicad_pcb", f"{out}/pcb.png", dpi=200, crop=True)["png_path"])
