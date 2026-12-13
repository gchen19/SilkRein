import json, sys
src = '/home/user/SilkRoute/experiments/sealed_large_1777/fixtures/one_air_max_root_blk0/spec.json'
s = json.load(open(src))
FILTER = {"C1","C2","C3","C4","C5","C14","C50","C63"}
for p in s['parts']:
    if p['ref'] in FILTER:
        p['role'] = 'filter'
draw = json.load(open('draw.json'))
s['draw'] = draw
json.dump(s, open('one_air_max_root_blk0.spec.json','w'), indent=1)
