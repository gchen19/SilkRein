import json,sys,time
from kicad_mcp.tools import authoring
spec=json.load(open("afe4ch.spec.json"))
t=time.time()
r=authoring.build_project(spec,"scratch/b0","afe4ch",preserve_edits=False)
print("time",time.time()-t)
json.dump(r,open("scratch/b0_result.json","w"),indent=1,default=str)
print(r.get("ok"),r.get("warnings"))
