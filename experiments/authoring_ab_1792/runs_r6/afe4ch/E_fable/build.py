import json, sys, os, time
D = os.path.dirname(os.path.abspath(__file__))
from kicad_mcp.tools import authoring
spec = json.load(open(os.path.join(D, "afe4ch.spec.json")))
t = time.time()
kw = dict(place_board=True, generate_pours=True, pour_thermal=False, auto_split=False,
          preserve_edits=False)
for a in sys.argv[1:]:
    k, v = a.split("=", 1); kw[k] = json.loads(v)
try:
    r = authoring.build_project(spec, D, "afe4ch", **kw)
except Exception as e:
    print("REFUSED:", type(e).__name__, str(e)[:3000]); sys.exit(1)
json.dump(r, open(os.path.join(D, "build_result.json"), "w"), indent=1, default=str)
print("ok", r.get("ok"), "build_s", round(time.time() - t, 1), "engine", r.get("engine"))
print("WARNINGS:"); [print("  -", w[:400]) for w in r.get("warnings", [])]
dr = r.get("draw") or {}
print("DRAW: declined / drift summary")
for i, e in enumerate(dr.get("entries", [])):
    dec = e.get("decision")
    if dec != "posed" or e.get("drift") or e.get("undrawn") or e.get("partial"):
        print(f"  [{i}] {dec}: {str(e.get('rationale'))[:500]} | undrawn={e.get('undrawn')} partial={e.get('partial')} drift={e.get('drift')}")
print("drift:", dr.get("drift"))
pl = r.get("placement") or {}
print("PLACEMENT legal:", pl.get("legal"), "movable_overlaps:", pl.get("movable_overlaps"), "outline_fit:", r.get("outline_fit"))
bs = pl.get("board_score") or {}
print("board_score:", {k: bs.get(k) for k in bs if k != 'notes'})
for n in (bs.get("notes") or [])[:40]: print("   note:", str(n)[:300])
for k in ("lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body"):
    v = r.get(k); print(k, (v if not isinstance(v, dict) else {kk: v[kk] for kk in v if kk != 'items'}))
print("netlist_partition:", r.get("netlist_partition"))
print("lever_selection:", r.get("lever_selection"))
