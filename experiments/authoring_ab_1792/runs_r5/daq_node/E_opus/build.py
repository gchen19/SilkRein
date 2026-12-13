import json, sys, time
from kicad_mcp.tools import authoring
spec = json.load(open(sys.argv[1])); out = sys.argv[2]
board = sys.argv[3] == "board" if len(sys.argv) > 3 else False
t = time.time()
kw = dict(preserve_edits=False, auto_split=False)
if board:
    kw.update(place_board=True, generate_pours=True, pour_power_planes=True, pour_thermal=False)
r = authoring.build_project(spec, out, "daq_node", **kw)
print("secs", round(time.time() - t))
json.dump(r, open(out + "/build_result.json", "w"), indent=1, default=str)
for k in ("ok", "engine", "warnings", "netlist_partition", "lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body", "lever_selection", "placement", "outline_fit", "build_work", "pipeline_runs"):
    if k in r:
        print("==", k, json.dumps(r[k], default=str)[:2500])
dr = r.get("draw") or {}
for i, e in enumerate(dr.get("entries", [])):
    dec = e.get("decision")
    if dec != "posed" or e.get("leader_moved") or e.get("order_bound"):
        print("DRAW", i, json.dumps(e, default=str)[:600])
print("draw keys", list(dr.keys()))
print("drift", json.dumps(dr.get("drift"), default=str)[:1500])
print("retracted", json.dumps(dr.get("retracted"), default=str)[:800])
