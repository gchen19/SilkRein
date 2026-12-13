import json,sys,time
from kicad_mcp.tools import authoring
out=sys.argv[1]; specp=sys.argv[2]; kw=json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
bp=getattr(authoring.build_project,'fn',authoring.build_project)
spec=json.load(open(specp))
args=dict(schematic=False,place_board=True,generate_pours=True,pour_thermal=False); args.update(kw)
r=bp(spec,out,'rp2040_min',**args)
json.dump(r,open(out+'/board_result.json','w'),indent=1,default=str)
print('ok',r.get('ok'))
for w in r.get('warnings',[]):
    if 'pin/pad' not in w: print('W',w[:400])
p=r.get('placement',{})
for k in ('legal','courtyard_overlaps','off_board_parts'): print(k,p.get(k))
print('outline_fit',str(r.get('outline_fit') or p.get('outline_fit'))[:300])
rp=getattr(authoring.render_pcb,'fn',authoring.render_pcb)
print(rp(out+'/rp2040_min.kicad_pcb',out+'/pcb.png',dpi=300,crop=True))
