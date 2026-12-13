import json, sys, os
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
spec = json.load(open(sys.argv[1]))
diag = Diagnostics()
run = _run_once(spec, diag=diag, **json.loads(os.environ.get("LEV","{}")))
keys = sys.argv[2].split(",")
for r in diag.records:
    s = f"{r.component} | {r.subject} | {r.decision} | {r.rule} | {r.rationale}"
    if any(k in s for k in keys): print(s[:400])
