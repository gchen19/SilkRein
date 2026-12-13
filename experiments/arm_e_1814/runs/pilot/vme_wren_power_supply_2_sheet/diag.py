import json, sys
import faulthandler, os
if os.environ.get("FH"): faulthandler.dump_traceback_later(int(os.environ["FH"]), repeat=True, file=open("fh.log","w"))
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
spec = json.load(open(sys.argv[1]))
diag = Diagnostics()
run = _run_once(spec, diag=diag, **json.loads(os.environ.get("LEV","{}")))
for r in diag.records:
    if r.component in ("user_pose",) or (r.component == "templates" and r.decision == "retracted"):
        f = r.features or {}
        print(r.component, r.subject, r.decision, (r.rationale or "")[:300])
        held = {**f.get("placed", {}), **f.get("adopted", {})}
        for ref, (xy, rot) in held.items():
            fx, fy = run.positions[ref][0]
            d = max(abs(fx-xy[0]), abs(fy-xy[1]))
            if d > 0.01: print("   DRIFT", ref, xy, rot, "->", run.positions[ref])
print("net_render:", {n: h for n, h in run.net_render.items()})
