import json,sys,time
from kicad_mcp.tools import authoring
spec=json.load(open(sys.argv[1])); out=sys.argv[2]
kw=json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
t=time.time()
r=authoring.build_project(spec,out,project_name='daq_node',**kw)
r['_wall']=time.time()-t
json.dump(r,open(out+'/build_result.json','w'),indent=1,default=str)
print('ok',r.get('ok'),'wall',r['_wall'])
for w in r.get('warnings',[]): print('W:',str(w)[:400])
print('netlist_partition',json.dumps(r.get('netlist_partition'),default=str)[:600])
for k in ('lethal_wire_on_pin','lethal_visual_short','lethal_wire_on_body','lethal_other'):
    v=r.get(k); print(k, v.get('total') if isinstance(v,dict) else (len(v) if isinstance(v,list) else v))
d=r.get('draw')
if d:
    for i,e in enumerate(d.get('entries',[])):
        print('D',i,e.get('decision'),str(e.get('rationale'))[:300])
    print('drift',json.dumps(d.get('drift'),default=str)[:500])
