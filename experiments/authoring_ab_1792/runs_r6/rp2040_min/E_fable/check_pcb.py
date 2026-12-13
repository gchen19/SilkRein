"""Offline collision check of the constraints file against the placer's own courtyard rects (+0.25 spacing)."""
import json, itertools, sys
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.pcb import footprint_geom as geom
HERE='/home/user/SilkRoute/experiments/authoring_ab_1792/runs_r6/rp2040_min/E_fable'
spec=json.load(open(f'{HERE}/rp2040_min.spec.json')); cons=json.load(open(f'{HERE}/rp2040_min.constraints.json'))
circuit=parse_spec(spec)
from kicad_mcp.authoring.library_footprint import register_library_footprint
for p in circuit.parts:
    try: register_library_footprint(p.footprint)
    except Exception as e: pass
by={p.ref:p for p in circuit.parts}
rects={}
for c in cons['fixed']:
    r=geom.courtyard_rect_world(by[c['ref']], at=(c['x_mm'],c['y_mm']), rot_deg=c['rotation_deg'])
    rects[c['ref']]=r
W,H=spec['board']['size_mm']; bad=0
for a,b in itertools.combinations(rects,2):
    ra,rb=rects[a],rects[b]; s=0.25
    ox=min(ra[2],rb[2])-max(ra[0],rb[0])+2*s; oy=min(ra[3],rb[3])-max(ra[1],rb[1])+2*s
    if ox>1e-6 and oy>1e-6: print(f'OVERLAP {a}/{b}: dx={ox:.2f} dy={oy:.2f}  {a}={tuple(round(v,2) for v in ra)} {b}={tuple(round(v,2) for v in rb)}'); bad+=1
for a,r in rects.items():
    if r[0]<0 or r[1]<0 or r[2]>W or r[3]>H: print(f'OFFBOARD {a}: {tuple(round(v,2) for v in r)}')
print('overlaps',bad)
