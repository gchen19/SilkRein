#!/bin/bash
cd "$(dirname "$0")/.."
python3 gen/make_sch.py gen/../rp2040_min.kicad_sch || exit 1
kicad-cli sch erc --format json -o erc.json rp2040_min.kicad_sch >/dev/null
python3 -c "
import json;d=json.load(open('erc.json'))
from collections import Counter
c=Counter()
for s in d['sheets']:
  for v in s['violations']: c[(v['severity'],v['type'])]+=1; print(v['severity'],v['type'],v['description'],[i['description'] for i in v['items']][:3])
print('ERC',dict(c))
"
kicad-cli sch export netlist --format kicadsexpr -o gen/out/sch.net rp2040_min.kicad_sch >/dev/null && python3 gen/check_net.py gen/out/sch.net
gen/render_sch.sh $1
