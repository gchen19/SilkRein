"""Build the spec once into build/probe/ and dump user_pose / caption diagnostics."""
import json, sys
from pathlib import Path
from kicad_mcp.authoring.sch.entry import build_sch
spec = json.loads(Path('tinytapeout_demo_root_blk6.spec.json').read_text())
out = Path('build/probe'); out.mkdir(parents=True, exist_ok=True)
res = build_sch(spec, out / 'probe.kicad_sch', preserve_edits=False, engine='sch_gd',
                sch_gd_levers={'use_plan': True})
print('result keys:', list(res.keys()))
def walk(o, path=''):
    if isinstance(o, dict):
        if o.get('component') == 'user_pose' or 'caption' in json.dumps(o)[:200].lower():
            print(path, json.dumps(o, default=str)[:600])
            return
        for k, v in o.items(): walk(v, path + '/' + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o): walk(v, path + f'[{i}]')
walk(res)
