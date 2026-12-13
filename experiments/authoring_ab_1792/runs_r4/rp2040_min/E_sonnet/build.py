import json, sys, time
from kicad_mcp.tools import authoring
spec=json.load(open('rp2040_min.spec.json'))
t=time.time()
r=authoring.build_project(spec, '.', 'rp2040_min', place_board=True, generate_pours=True, pour_thermal=False, preserve_edits=False, auto_split=False)
json.dump(r, open('build_result.json','w'), indent=1, default=str)
print('ok',r.get('ok'), time.time()-t)
print('warnings'); [print(' ',w) for w in r.get('warnings',[])]
print('draw'); 
for e in (r.get('draw') or {}).get('entries',[]): print(' ',e.get('decision'), str(e.get('rationale'))[:200], e.get('anchor') or e.get('place'))
for k in ('placement','outline_fit','netlist_partition','lethal_wire_on_pin','lethal_visual_short','lethal_wire_on_body','erc'):
    print(k, str(r.get(k))[:400])
