#!/bin/bash
# usage: chk.sh pcb [sch]  -> DRC summary by type
P=$1
kicad-cli pcb drc --format json --refill-zones --severity-all -o /tmp/drc_$$.json $P >/dev/null 2>&1
python3 - <<PY
import json,collections
d=json.load(open('/tmp/drc_$$.json'))
c=collections.Counter(v['type'] for v in d['violations'])
print('violations',dict(c),'unconnected',len(d.get('unconnected_items',[])))
for v in d['violations']:
    if v['type'] in ('courtyards_overlap','shorting_items','copper_edge_clearance','hole_clearance','clearance','pth_inside_courtyard'):
        print(v['type'],[ (i.get('description','')[:50]) for i in v['items']][:2])
PY
