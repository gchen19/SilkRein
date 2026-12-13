"""Fixture-local experiment helper: build spec variants into build_<tag>/ and dump labels.
usage: variant.py <tag> <python-expr-modifying-draw-list-as 'd'>"""
import json, sys, subprocess, re, os
tag, expr = sys.argv[1], sys.argv[2]
s = json.load(open('cm5_minima_3_usb_sheet.spec.json'))
d = s['draw']
exec(expr)
s['draw'] = d
os.makedirs(f'build_{tag}', exist_ok=True)
json.dump(s, open(f'build_{tag}/spec.json', 'w'), indent=1)
env = dict(os.environ, PYTHONPATH='/home/user/SilkRoute/kicad_mcp')
out = subprocess.run(['timeout', '1200', '/home/user/SilkRoute/kicad_mcp/.venv/bin/python',
    '/home/user/SilkRoute/experiments/arm_e_1814/check.py', f'build_{tag}/spec.json', f'build_{tag}', '--name', 'v'],
    env=env, capture_output=True, text=True)
txt = out.stdout; i = txt.find('{')
try:
    r = json.loads(txt[i:])
    print(tag, {k: r[k] for k in ('parity', 'matched', 'total', 'extra', 'erc_errors')})
    for e in r['layer2']['engaged']: print('  ENG', e['anchor_ref'], e['owns_refs'], e['owns_nets'])
except Exception as ex:
    print('FAIL', ex, out.stderr[-2000:])
    sys.exit(1)
t = open(f'build_{tag}/v.kicad_sch').read()
for m in re.finditer(r'\((label|global_label) "([^"]+)"\s*(?:\(shape \w+\)\s*)?\(at ([-\d.]+) ([-\d.]+) (\d+)\)', t):
    print('  LBL', m.groups())
subprocess.run(['/home/user/SilkRoute/kicad_mcp/.venv/bin/python', '-c',
    f"from kicad_mcp.rendering import render_schematic; render_schematic('build_{tag}/v.kicad_sch', 'build_{tag}/v.png', crop=True, dpi=120)"], env=env)
