#!/bin/bash
# build routed board and DRC it. usage: drc.sh [maxlines] [typefilter]
cd "$(dirname "$0")/.."
python3 gen/make_pcb.py route >/dev/null || exit 1
kicad-cli pcb drc --format json --schematic-parity --refill-zones --save-board -o drc.json rp2040_min.kicad_pcb >/dev/null 2>&1
python3 - "$@" <<'PY'
import json, sys
from collections import Counter
d = json.load(open('drc.json'))
n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
flt = sys.argv[2] if len(sys.argv) > 2 else ''
c = Counter((v['severity'], v['type']) for v in d['violations'])
print('VIOLATIONS', dict(c))
print('UNCONNECTED', len(d['unconnected_items']), 'PARITY', len(d['schematic_parity']))
k = 0
for v in d['violations']:
    if v['type'] in ('silk_over_copper', 'silk_overlap', 'silk_edge_clearance') and not flt: continue
    if flt and flt not in v['type']: continue
    if k >= n: break
    k += 1
    print(' ', v['type'], '|', v['description'][:70], '|', ['%s @(%.2f,%.2f)' % (i['description'][:50], i['pos']['x']-100, i['pos']['y']-100) for i in v['items']])
nets = Counter()
for v in d['unconnected_items']:
    for i in v['items'][:1]:
        nets[i['description'].split('[')[1].split(']')[0] if '[' in i['description'] else i['description']] += 1
print('unconnected by net', dict(nets))
for v in d['schematic_parity'][:10]:
    print(' P', v['description'], [i['description'] for i in v['items']])
PY
