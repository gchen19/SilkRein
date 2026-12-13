import json, sys, time, shutil, os
from kicad_mcp.tools import authoring
out = sys.argv[1]; schem = sys.argv[2] == 'sch' if len(sys.argv) > 2 else True
os.makedirs(out, exist_ok=True)
if os.path.abspath(out) != os.getcwd(): shutil.copy('rp2040_min.constraints.json', out)
spec = json.load(open('rp2040_min.spec.json'))
t = time.time()
r = authoring.build_project(spec, out, 'rp2040_min', preserve_edits=False, place_board=True,
                            generate_pours=True, pour_thermal=False, auto_split=False, schematic=schem, strict_wire_on_pin=(os.environ.get("STRICT","1")=="1"))
r['_elapsed_s'] = time.time() - t
json.dump(r, open(f'{out}/result.json', 'w'), indent=1, default=str)
print('ok', r.get('ok'), 'elapsed', round(r['_elapsed_s']))
for w in r.get('warnings', []): print('W:', str(w)[:300])
