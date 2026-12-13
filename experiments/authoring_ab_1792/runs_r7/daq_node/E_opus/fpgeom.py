import json,sys
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.pcb import footprint_geom as fg
s=json.load(open(sys.argv[1]))
c=parse_spec(s)
seen=set()
for p in c.parts:
    fp=p.footprint
    r=fg.courtyard_offset_rect(p,rot_deg=0,clearance_mm=0)
    if fp in seen and len(sys.argv)<3: continue
    seen.add(fp)
    pads=fg.pad_world_positions(p,at=(0,0),rot_deg=0)
    pl=sorted(pads.items(), key=lambda kv:(kv[1][1],kv[1][0]))
    print(p.ref,fp,'crt',tuple(round(v,2) for v in r), ' '.join(f"{k}:({v[0]:.2f},{v[1]:.2f})" for k,v in pl[:60]))
