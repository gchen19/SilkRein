import json,time
from kicad_mcp.tools import authoring
spec=json.load(open("afe4ch.spec.json"))
t=time.time()
r=authoring.build_project(spec,".","afe4ch",preserve_edits=False,auto_split=False,
    place_board=True,generate_pours=True,pour_thermal=False)
print("time %.0f"%(time.time()-t))
json.dump(r,open("build_result.json","w"),indent=1,default=str)
print("ok",r.get("ok"))
for w in r.get("warnings",[]): print("W:",w[:400])
ents=(r.get("draw") or {}).get("entries",[])
print("draw entries",len(ents),"non-posed",[(i,e.get("decision")) for i,e in enumerate(ents) if e.get("decision")!="posed"],"drift",(r.get("draw") or {}).get("drift"))
pl=r.get("placement") or {}
print("legal",pl.get("legal"),"movable_overlaps",pl.get("movable_overlaps"),"locked_collisions",pl.get("locked_collisions"))
for k in ("lethal_wire_on_pin","lethal_visual_short","lethal_wire_on_body","netlist_partition","lever_selection","engine"):
    print(k, json.dumps(r.get(k),default=str)[:300])
