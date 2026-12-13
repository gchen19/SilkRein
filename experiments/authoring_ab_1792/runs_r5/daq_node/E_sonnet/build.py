import json,sys,time
from kicad_mcp.tools import authoring
spec=json.load(open(sys.argv[1])); out=sys.argv[2]
t=time.time()
kw=json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
r=authoring.build_project(spec,out,"daq_node",**kw)
print("secs",time.time()-t)
json.dump(r,open(out+"/build_result.json","w"),indent=1,default=str)
for k in ("engine","warnings","draw","erc","drc"):
    if k in r: print(k, json.dumps(r[k],default=str)[:3000])
print(list(r.keys()))
