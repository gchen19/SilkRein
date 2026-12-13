import json,sys,os
sys.path.insert(0,'/home/user/SilkRoute/kicad_mcp')
from kicad_mcp.tools import authoring
D=os.path.dirname(os.path.abspath(__file__))
spec=json.load(open(D+'/rp2040_min.spec.json'))
draw=json.load(open(D+'/draw.json'))
spec['draw']=draw
spec['board']['size_mm']=json.load(open(D+'/board.json'))['size_mm']
full = len(sys.argv)>1 and sys.argv[1]=='full'
kw={}
if full: kw=dict(place_board=True,generate_pours=True)
r=authoring.build_project(spec,D,'rp2040_min',preserve_edits=False,**kw)
json.dump(r,open(D+'/build_result.json','w'),indent=1,default=str)
print({k:r.get(k) for k in ('ok','engine','erc','warnings') if k in r})
d=r.get('draw') or {}
for i,e in enumerate(d.get('entries',[])):
    print(i,e.get('decision'),(e.get('rationale') or '')[:200])
print('drift',d.get('drift'))
os.makedirs(D+'/renders',exist_ok=True)
rr=authoring.render_schematic(D+'/rp2040_min.kicad_sch',D+'/renders/sch.png',dpi=130)
print(rr)
