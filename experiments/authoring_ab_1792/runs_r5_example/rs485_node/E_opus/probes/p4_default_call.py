"""Probe P4: the plain default call on the pristine spec — build_project(spec, out, name), no kwargs at all."""
import json, time, traceback, os
from kicad_mcp.tools import authoring
spec = json.load(open("rs485_node.spec.pristine.json")); out = "probes/p4_default"; os.makedirs(out, exist_ok=True)
t = time.time()
try:
    r = authoring.build_project(spec, out, "rs485_node")
    print("ok", r.get("ok"), "wall", round(time.time() - t, 1), "files", r.get("files"), "auto_split", str(r.get("auto_split"))[:300])
    print("lethal_wire_on_pin", r.get("lethal_wire_on_pin")); print("warnings", [w[:200] for w in r.get("warnings", [])])
    json.dump(r, open(f"{out}/result.json", "w"), indent=1, default=str)
except Exception as e:
    print("RAISED", type(e).__name__, str(e)[:600], "wall", round(time.time() - t, 1))
