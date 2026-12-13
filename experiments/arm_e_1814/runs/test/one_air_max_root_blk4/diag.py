# helper: same build as check.py, but prints user_pose diagnostics records
import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch_gd import diagnostics as D
REC=[]
_orig=D.Diagnostics.record
def rec(self, **kw):
    r=_orig(self, **kw)
    if kw.get('component') in ('user_pose',) or 'pose' in kw.get('component',''):
        REC.append((kw.get('component'),kw.get('subject'),kw.get('decision'),kw.get('rule'),kw.get('rationale')))
    return r
D.Diagnostics.record=rec
from kicad_mcp.authoring.sch.entry import build_sch
spec=json.loads(Path(sys.argv[1]).read_text())
out=Path('diagbuild'); out.mkdir(exist_ok=True)
build_sch(spec, out/'x.kicad_sch', preserve_edits=False, engine="sch_gd", sch_gd_levers={"use_plan": True})
seen=set()
for r in REC:
    if r in seen: continue
    seen.add(r)
    if r[2] in ('engaged','emitted') : continue
    print(r)
