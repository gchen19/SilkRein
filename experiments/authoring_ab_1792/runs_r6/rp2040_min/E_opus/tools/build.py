import json, sys, time
from kicad_mcp.tools import authoring
spec_path, out = sys.argv[1], sys.argv[2]
extra = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
spec = json.load(open(spec_path))
t = time.time()
r = authoring.build_project(spec, out, "rp2040_min", preserve_edits=False, **extra)
json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
print("ok", r.get("ok"), "build_s", r.get("build_s"), r.get("build_work"))
d = r.get("draw") or {}
for i, e in enumerate(d.get("entries", [])):
    print(i, e.get("decision"), str(e.get("rationale"))[:260])
print("drift", str(d.get("drift"))[:600])
for w in r.get("warnings", []):
    if "pin/pad" not in w: print("W:", str(w)[:300])
for k in ("lethal_visual_short", "lethal_wire_on_body", "netlist_partition"):
    v = r.get(k); print(k, {kk: vv for kk, vv in (v or {}).items() if kk != "items"} if isinstance(v, dict) else v)
    if isinstance(v, dict):
        for it in v.get("items", [])[:8]: print("   ", str(it)[:250])
print(authoring.render_schematic(r["files"]["sch"], f"{out}/sch.png", dpi=110)["ok"])
