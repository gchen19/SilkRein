import json,sys,time
from kicad_mcp.tools import authoring
out=sys.argv[1]
spec=json.load(open("afe4ch.spec.json"))
t=time.time()
r=authoring.build_project(spec,out,"afe4ch",preserve_edits=False,auto_split=False)
print("time %.0f"%(time.time()-t))
json.dump(r,open(out+"_result.json","w"),indent=1,default=str)
print("ok",r.get("ok"))
for w in r.get("warnings",[]): print("W:",w[:300])
for i,e in enumerate((r.get("draw") or {}).get("entries",[])):
    print(i,e.get("decision"),str(e.get("rationale"))[:260])
print("drift",(r.get("draw") or {}).get("drift"))
for k in ("lethal_wire_on_pin","lethal_visual_short","lethal_wire_on_body","netlist_partition"):
    v=r.get(k); print(k, json.dumps(v,default=str)[:300])
print(authoring.render_schematic(out+"/afe4ch.kicad_sch",out+"_sch.png",dpi=120,crop=True)["ok"])
