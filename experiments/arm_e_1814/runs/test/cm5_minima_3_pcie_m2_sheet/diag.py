import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch_gd import diagnostics as D
_orig=D.Diagnostics.record
seen=[]
def rec(self, **kw):
    if kw.get('component')=='user_pose':
        seen.append((kw.get('subject'),kw.get('decision'),kw.get('rule'),(kw.get('rationale') or '')[:400]))
    return _orig(self, **kw)
D.Diagnostics.record=rec
from kicad_mcp.authoring.sch.entry import build_sch
spec=json.load(open('cm5_minima_3_pcie_m2_sheet.spec.json'))
Path('diagbuild').mkdir(exist_ok=True)
res=build_sch(spec, Path('diagbuild/x.kicad_sch'), preserve_edits=False, engine="sch_gd", sch_gd_levers={"use_plan": True})
for s in seen: print(s)
