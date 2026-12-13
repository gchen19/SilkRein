import json,sys,time,os,shutil
from kicad_mcp.tools import authoring
out=sys.argv[1]
os.makedirs(out,exist_ok=True)
shutil.copy(sys.argv[2] if len(sys.argv)>2 else "afe4ch.constraints.json", out+"/afe4ch.constraints.json")
spec=json.load(open("afe4ch.spec.json"))
t=time.time()
r=authoring.build_project(spec,out,"afe4ch",preserve_edits=False,auto_split=False,
    place_board=True,generate_pours=True,pour_thermal=False)
print("time %.0f"%(time.time()-t))
json.dump(r,open(out+"_result.json","w"),indent=1,default=str)
print("ok",r.get("ok"))
for w in r.get("warnings",[]): print("W:",w[:400])
dec=[(i,e.get("decision")) for i,e in enumerate((r.get("draw") or {}).get("entries",[])) if e.get("decision")!="posed"]
print("non-posed draw entries",dec, "drift",(r.get("draw") or {}).get("drift"))
pl=r.get("placement") or {}
print("placement keys",list(pl.keys())[:30])
for k in ("legal","movable_overlaps","outline_fit","auto_placed","locked","moved"):
    if k in pl: print(" ",k,json.dumps(pl[k],default=str)[:600])
print("netlist", json.dumps(r.get("netlist_partition"),default=str)[:200])
