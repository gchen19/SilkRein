import json,sys
p='jetson_agx_thor_baseboard_csi_blk0.spec.json'
s=json.load(open(p))
draw=json.load(open(sys.argv[1]))
s['draw']=draw['draw']
roles=draw.get('roles',{})
for part in s['parts']:
    part.pop('role',None)
    if part['ref'] in roles: part['role']=roles[part['ref']]
json.dump(s,open(p,'w'),indent=1)
