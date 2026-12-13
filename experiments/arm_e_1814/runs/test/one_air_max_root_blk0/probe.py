import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch.entry import build_sch
spec=json.load(open('one_air_max_root_blk0.spec.json'))
res=build_sch(spec, Path('probe_build/p.kicad_sch'), preserve_edits=False, engine="sch_gd", sch_gd_levers={"use_plan": True})
print(list(res.keys()))
s=json.dumps(res, default=str)
import re
for key in sys.argv[1:]:
    for m in re.finditer(re.escape(key), s):
        print('...', s[max(0,m.start()-400):m.start()+300].replace('\\n',' '))
        print('-----')
