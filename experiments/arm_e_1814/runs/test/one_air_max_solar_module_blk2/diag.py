import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
spec = json.loads(Path(sys.argv[1]).read_text())
diag = Diagnostics()
run = _run_once(spec, diag=diag, use_plan=True)
for r in diag.records:
    if r.component == 'user_pose' or 'stretch' in r.decision:
        print(r.subject, r.decision, '|', r.rationale[:500])
print('net_render', {k:v for k,v in run.net_render.items()})
