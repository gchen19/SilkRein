import json,sys,time
from kicad_mcp.tools import authoring
out=sys.argv[1]; kw=json.loads(sys.argv[2]) if len(sys.argv)>2 else {}
bp=getattr(authoring.build_project,'fn',authoring.build_project)
spec=json.load(open(sys.argv[3] if len(sys.argv)>3 else 'rp2040_min.spec.json'))
t=time.time()
try:
    r=bp(spec,out,'rp2040_min',preserve_edits=False,auto_split=False,**kw)
except Exception as e:
    print('EXC',type(e).__name__,str(e)[:3000]); sys.exit(1)
json.dump(r,open(out+'/result.json','w'),indent=1,default=str)
print('ok',r.get('ok'),'t',round(time.time()-t))
for w in r.get('warnings',[]): print('W',w[:400])
d=r.get('draw') or {}
for i,e in enumerate(d.get('entries',[])):
    if e.get('decision') not in ('posed','placed') or e.get('leader_moved') or e.get('order_bound'):
        print('DRAW',i,json.dumps(e,default=str)[:600])
print({k:v for k,v in d.items() if k!='entries'})
for k in ('lethal_wire_on_pin','lethal_visual_short','lethal_wire_on_body','netlist_partition','lever_selection'):
    print(k,str(r.get(k))[:1500])
if r.get('files',{}).get('sch'):
    rs=getattr(authoring.render_schematic,'fn',authoring.render_schematic)
    print(rs(out+'/rp2040_min.kicad_sch',out+'/sch.png',dpi=110))
    print(rs(out+'/rp2040_min.kicad_sch',out+'/sch_crop.png',dpi=130,crop=True))
