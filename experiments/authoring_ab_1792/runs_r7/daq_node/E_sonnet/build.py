import json,sys,time
from kicad_mcp.tools import authoring
spec=json.load(open('daq_node.spec.json'))
t=time.time()
kw=dict(place_board=True, generate_pours=True, pour_thermal=False, pour_power_planes=True, auto_split=False)
r=authoring.build_project(spec,'.','daq_node',**kw)
print('secs',time.time()-t)
json.dump(r,open('build_result.json','w'),indent=1,default=str)
for k in ('ok','error','warnings','refused','reason'):
    if k in r: print(k, json.dumps(r[k],default=str)[:3000])
print(list(r.keys()))
