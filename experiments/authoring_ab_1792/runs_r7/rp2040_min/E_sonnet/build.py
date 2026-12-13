import json,sys,time
sys.path.insert(0,'/home/user/SilkRoute/kicad_mcp')
from kicad_mcp.tools import authoring
import subprocess
subprocess.run(['python3','mkspec.py'],check=True)
spec=json.load(open('rp2040_min.spec.json'))
t=time.time()
kw=dict(place_board=True,generate_pours=True,pour_thermal=False,auto_split=False)
if len(sys.argv)>1 and sys.argv[1]=='sch': kw['place_board']=False
r=authoring.build_project(spec,'.',project_name='rp2040_min',**kw)
json.dump(r,open('build_result.json','w'),indent=1,default=str)
print('t',time.time()-t,'ok',r.get('ok'))
for k in ('warnings','draw','netlist_partition','placement'):
    v=r.get(k)
    if k=='draw' and v:
        for i,e in enumerate(v.get('entries',[])): print(i,e.get('decision'),str(e.get('rationale'))[:300])
        print('drift',v.get('drift'))
    else: print(k,json.dumps(v,default=str)[:1500])
