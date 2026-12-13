"""Build the bundle from afe4ch.spec.json (+ afe4ch.constraints.json), render, dump the result."""
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
from kicad_mcp.tools import authoring

tag = sys.argv[1] if len(sys.argv) > 1 else "v"
spec = json.load(open(os.path.join(HERE, "afe4ch.spec.json")))
t = time.time()
try:
    r = authoring.build_project(spec, HERE, "afe4ch", preserve_edits=False, auto_split=False,
                                place_board=True, generate_pours=True, pour_thermal=False)
except Exception as e:  # refusal: still record it
    import traceback; traceback.print_exc()
    json.dump({"ok": False, "exception": repr(e)}, open(os.path.join(HERE, f"build_{tag}.json"), "w"), indent=1)
    sys.exit(1)
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open(os.path.join(HERE, f"build_{tag}.json"), "w"), indent=1, default=str)

def show(k):
    v = r.get(k)
    print(f"--- {k}: {json.dumps(v, indent=1, default=str)[:4000]}")

print("ok", r.get("ok"), "engine", r.get("engine"), "wall", r["_wall_s"], "pipeline_runs", r.get("pipeline_runs"))
show("warnings")
d = r.get("draw") or {}
for i, e in enumerate(d.get("entries", [])):
    print(f"draw[{i}] {e.get('decision')}: {str(e.get('rationale'))[:300]}"
          + (f" | undrawn={e.get('undrawn')}" if e.get('undrawn') else "")
          + (f" | partial={e.get('partial')}" if e.get('partial') else ""))
print("drift", d.get("drift"))
show("netlist_partition")
show("lethal_wire_on_pin"); show("lethal_visual_short"); show("lethal_wire_on_body"); show("lethal_other")
pl = r.get("placement") or {}
print("placement legal", pl.get("legal"), "locked_anchors", pl.get("locked_anchors"), "auto_placed", pl.get("auto_placed"),
      "movable_overlaps", pl.get("movable_overlaps"), "outline_fit", pl.get("outline_fit"))
print("board_score", json.dumps(pl.get("board_score"), default=str)[:2500])

rs = authoring.render_schematic(os.path.join(HERE, "afe4ch.kicad_sch"), os.path.join(HERE, f"sch_{tag}.png"), dpi=120)
print("render sch", rs.get("ok"), rs.get("pages"))
rp = authoring.render_pcb(os.path.join(HERE, "afe4ch.kicad_pcb"), os.path.join(HERE, f"pcb_{tag}.png"), dpi=300, crop=True)
print("render pcb", rp.get("ok"), rp.get("png_path"))
