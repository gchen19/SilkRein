"""Build + render helper. usage: build.py <out_dir> [--no-board] ; env SPEC_IN, EXTRA_LEVERS (json)."""
import json, sys, time, os, shutil
from kicad_mcp.tools import authoring
N = "rs485_node"
out = sys.argv[1]; os.makedirs(out, exist_ok=True)
if os.path.abspath(out) != os.path.abspath(".") and os.path.exists(f"{N}.constraints.json") and "--no-board" not in sys.argv:
    shutil.copy(f"{N}.constraints.json", f"{out}/{N}.constraints.json")
spec = json.load(open(os.environ.get("SPEC_IN", f"{N}.spec.json")))
kw = dict(preserve_edits=False, auto_split=False)
lv = json.loads(os.environ.get("EXTRA_LEVERS", "{}"))
if lv: kw["sch_gd_levers"] = lv
if "--no-board" not in sys.argv:
    kw.update(place_board=True, generate_pours=True, pour_thermal=False)
t = time.time()
try:
    r = authoring.build_project(spec, out, N, **kw)
except Exception as e:
    import traceback; traceback.print_exc(); print("BUILD RAISED", type(e).__name__); sys.exit(1)
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
print("ok", r.get("ok"), "wall", r["_wall_s"], "reason", r.get("reason"))
pl = r.get("placement") or {}
print("placement: locked", len(pl.get("locked_anchors") or []), "legal", pl.get("legal"), "board_score", json.dumps(pl.get("board_score"), default=str)[:600])
print("outline_fit", r.get("outline_fit"), "outline_ok", r.get("outline_ok"), "lever_selection", r.get("lever_selection"))
for w in r.get("warnings", []): print("  W:", str(w)[:400])
d = r.get("draw") or {}
for i, e in enumerate(d.get("entries", [])):
    dec = e.get("decision")
    if dec != "posed" or e.get("drift") or e.get("partial") or e.get("labelled") or e.get("retracted") or e.get("leader_moved"):
        print(f"  draw[{i}] {dec}: {str(e.get('rationale'))[:300]} | partial={e.get('partial')} labelled={e.get('labelled')} drift={e.get('drift')} lm={e.get('leader_moved')}")
print("draw summary:", {k: v for k, v in d.items() if k != "entries"})
for key in ("lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body", "netlist_partition"):
    v = r.get(key); print(key, (v if not isinstance(v, dict) else {k: v[k] for k in v if k != "items"}))
if os.path.exists(f"{out}/{N}.kicad_sch"):
    print(authoring.render_schematic(f"{out}/{N}.kicad_sch", f"{out}/sch.png", dpi=110)["pages"])
if "--no-board" not in sys.argv and os.path.exists(f"{out}/{N}.kicad_pcb"):
    print(authoring.render_pcb(f"{out}/{N}.kicad_pcb", f"{out}/pcb.png", dpi=200, crop=True)["png_path"])
