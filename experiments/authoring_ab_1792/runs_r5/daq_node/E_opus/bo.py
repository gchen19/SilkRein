import json, sys, time
from kicad_mcp.tools import authoring
spec = json.load(open(sys.argv[1])); out = sys.argv[2]
t = time.time()
r = authoring.build_project(spec, out, "daq_node", preserve_edits=False, schematic=False, place_board=True,
        generate_pours=True, pour_power_planes=True, pour_thermal=False)
print("secs", round(time.time() - t))
json.dump(r, open(out + "/build_result.json", "w"), indent=1, default=str)
for k in ("ok", "warnings", "placement", "outline_fit", "pours"):
    if k in r: print("==", k, json.dumps(r[k], default=str)[:3000])
