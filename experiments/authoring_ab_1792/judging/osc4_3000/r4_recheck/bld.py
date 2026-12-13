"""bld.py <spec> <outroot>: default build_project, score both lenses, ERC, partition, crystal distances"""
import json,os,sys,time,subprocess
from kicad_mcp.tools import authoring
import kicad_mcp
from kicad_mcp.schematic_inspect import score_schematic_report
sp,root=sys.argv[1],sys.argv[2]
name=os.path.basename(sp).replace(".spec.json","").replace(".json","")
if len(sys.argv)>3: name=sys.argv[3]
out=f"{root}/{name}"; os.makedirs(out,exist_ok=True)
os.environ["SILKROUTE_FR_PASS_CAPS"]="off"
spec=json.load(open(sp)); t=time.time()
for k in ("schematic",): spec.pop(k,None)
r=authoring.build_project(spec,out,project_name=name)
res={"name":name,"pkg":kicad_mcp.__file__,"ok":r.get("ok"),"wall":round(time.time()-t),"error":str(r.get("error"))[:600] if not r.get("ok") else None,
 "lever_selection":r.get("lever_selection"),"warnings":r.get("warnings"),"netlist_partition":r.get("netlist_partition")}
sch=f"{out}/{name}.kicad_sch"
import glob
res["sheets"]=sorted(os.path.basename(x) for x in glob.glob(out+"/*.kicad_sch"))
if os.path.exists(sch):
    circ=spec.get("circuit",spec)
    for lens in ("production","eyeball"):
        s=score_schematic_report(sch,spec=circ,lens=lens)
        res[lens]=s.get("lex"); 
        from collections import Counter
        res[lens+"_kinds"]={t:dict(Counter(v["kind"] for v in vs)) for t,vs in s.get("violations",{}).items()}
        res[lens+"_viol"]={t:[(v["kind"],v["location"],v["description"][:140]) for v in vs] for t,vs in s.get("violations",{}).items() if t in("lethal","hard","LETHAL","HARD")}
    e=subprocess.run(["kicad-cli","sch","erc","--format","json","-o",out+"/erc.json",sch],capture_output=True,text=True)
    try:
        j=json.load(open(out+"/erc.json")); res["erc"]=dict(Counter(v["type"]+":"+v["severity"] for s in j["sheets"] for v in s["violations"]))
    except Exception as x: res["erc"]=repr(x)
json.dump(res,open(f"{out}/res.json","w"),indent=1,default=str)
print(name,res["ok"],res.get("production"),res.get("eyeball"),res.get("erc"),(res["netlist_partition"] or {}).get("ok"),res["wall"],res["error"])
