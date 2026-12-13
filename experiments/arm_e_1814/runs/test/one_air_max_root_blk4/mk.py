import json,sys
src='/home/user/SilkRoute/experiments/sealed_large_1777/fixtures/one_air_max_root_blk4/spec.json'
s=json.load(open(src))
roles={'C53':'filter','C54':'filter','C55':'filter','C56':'filter'}
for p in s['parts']:
    if p['ref'] in roles: p['role']=roles[p['ref']]
draw=json.load(open(sys.argv[1]))
s['draw']=draw
json.dump(s,open('one_air_max_root_blk4.spec.json','w'),indent=1)
