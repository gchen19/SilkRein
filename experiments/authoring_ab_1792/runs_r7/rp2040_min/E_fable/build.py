import json, sys, time
from kicad_mcp.tools import authoring
spec = json.load(open("rp2040_min.spec.json"))
kw = dict(place_board=("--board" in sys.argv), generate_pours=("--board" in sys.argv), pour_thermal=False,
          preserve_edits=False, auto_split=False,
          sch_gd_levers={"wire_net_names": True})
t = time.time()
try:
    r = authoring.build_project(spec, ".", "rp2040_min", **kw)
except Exception as e:
    import traceback; traceback.print_exc(); r = {"ok": False, "exception": repr(e)}
r["_wall_s"] = round(time.time() - t, 1)
json.dump(r, open("build_result.json", "w"), indent=1, default=str)
keys = ("ok", "engine", "erc", "netlist_partition", "lethal_wire_on_pin", "lethal_visual_short", "lethal_wire_on_body",
        "lethal_other", "warnings", "_wall_s", "exception")
print(json.dumps({k: r.get(k) for k in keys if k in r}, indent=1, default=str)[:6000])
d = r.get("draw") or {}
for i, e in enumerate(d.get("entries", [])):
    if e.get("decision") != "posed":
        print(i, e.get("decision"), (e.get("rationale") or "")[:300])
print("drift:", d.get("drift"))
