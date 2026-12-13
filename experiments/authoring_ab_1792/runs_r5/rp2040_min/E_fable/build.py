import json, sys, time
from kicad_mcp.tools import authoring
D="/home/user/SilkRoute/experiments/authoring_ab_1792/runs_r5/rp2040_min/E_fable"
spec=json.load(open(f"{D}/rp2040_min.spec.json"))
t=time.time()
r=authoring.build_project(spec, D, "rp2040_min", place_board=True, generate_pours=True,
                          pour_thermal=False, auto_split=False, preserve_edits=False,
                          sch_gd_levers={"label_outward_justify": True})
r["_wall_s"]=round(time.time()-t,1)
json.dump(r, open(f"{D}/build_result.json","w"), indent=1, default=str)
keys=("ok","engine","build_s","_wall_s","warnings","lethal_wire_on_pin","lethal_visual_short","lethal_wire_on_body","netlist_partition","lever_selection","skipped_parts")
for k in keys:
    v=r.get(k)
    s=json.dumps(v, default=str)
    print(f"== {k}: {s[:1500]}")
dr=r.get("draw") or {}
print("== draw keys:", list(dr.keys()) if isinstance(dr,dict) else type(dr))
for i,e in enumerate(dr.get("entries",[]) if isinstance(dr,dict) else []):
    dec=e.get("decision"); 
    print(f"  [{i}] {dec}: {str(e.get('rationale'))[:300]}  | partial={e.get('partial')} labelled={e.get('labelled')} undrawn={e.get('undrawn')} drift={e.get('drift')}")
pl=r.get("placement") or {}
print("== placement:", json.dumps({k:pl.get(k) for k in ("legal","movable_overlaps","auto_placed","locked_anchors","outline_ok","reason")}, default=str)[:2000])
print("== outline_fit:", json.dumps(r.get("outline_fit"), default=str)[:800])
