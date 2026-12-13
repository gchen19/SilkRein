# Runs check.py but logs every user_pose / retracted diagnostics record to diag.txt (observational only).
import sys, runpy, json
from kicad_mcp.authoring.sch_gd import diagnostics as D
_orig = D.Diagnostics.record
out = open(sys.argv.pop(1), 'w')
def rec(self, **kw):
    r = _orig(self, **kw)
    if kw.get('component') in ('user_pose',) or kw.get('decision') in ('retracted',):
        out.write(f"{kw.get('component')}|{kw.get('subject')}|{kw.get('decision')}|{kw.get('rule')}|{kw.get('rationale')}\n"); out.flush()
    return r
D.Diagnostics.record = rec
sys.argv = [sys.argv[1]] + sys.argv[2:]
runpy.run_path(sys.argv[0], run_name='__main__')
