import json,sys,time
from kicad_mcp.tools import authoring
spec=json.load(open(sys.argv[1])); out=sys.argv[2]
kw=dict(schematic=False, place_board=True, generate_pours=True, pour_thermal=False, pour_power_planes=True)
kw.update(json.loads(sys.argv[3]) if len(sys.argv)>3 else {})
t=time.time()
r=authoring.build_project(spec,out,project_name='daq_node',**kw)
json.dump(r,open(out+'/build_result.json','w'),indent=1,default=str)
print('ok',r.get('ok'),r.get('reason'),'wall',time.time()-t)
for w in r.get('warnings',[]): print('W:',str(w)[:300])
pl=r.get('placement') or {}
print('placement keys',list(pl)[:40])
for k in ('legal','movable_overlaps','auto_placed'):
    print(k, json.dumps(pl.get(k),default=str)[:800])
print('outline', json.dumps(r.get('outline_fit'),default=str)[:800])
