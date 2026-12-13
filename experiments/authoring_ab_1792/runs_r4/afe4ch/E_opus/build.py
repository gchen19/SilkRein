import json, sys, time
from kicad_mcp.tools import authoring
spec = json.load(open(sys.argv[1])); out = sys.argv[2]
kw = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
t = time.time()
r = authoring.build_project(spec, out, "afe4ch", preserve_edits=False, **kw)
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open(out + "/build_result.json", "w"), indent=1, default=str)
print("ok", r.get("ok"), "wall", r["_wall_s"], "keys", sorted(r))
for w in r.get("warnings", []): print("WARN", w[:600])
d = r.get("draw")
if d:
    for i, e in enumerate(d.get("entries", [])):
        print(i, e.get("decision"), json.dumps({k: v for k, v in e.items() if k not in ("decision",)}, default=str)[:400])
    print("drift", d.get("drift"), "retracted", d.get("retracted"))
for k in ("lever_selection", "netlist_partition", "auto_split", "placement", "outline_fit", "reason"):
    if k in r: print(k, json.dumps(r[k], default=str)[:800])
