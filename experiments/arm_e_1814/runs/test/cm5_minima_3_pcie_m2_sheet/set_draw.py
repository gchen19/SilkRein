import json, sys
P='cm5_minima_3_pcie_m2_sheet.spec.json'
s=json.load(open(P))
draw=json.load(open(sys.argv[1]))
roles=draw.pop('roles',{}) if isinstance(draw,dict) else {}
if isinstance(draw,dict): draw=draw['draw']
for p in s['parts']:
    p.pop('role',None)
    if p['ref'] in roles: p['role']=roles[p['ref']]
s['draw']=draw
json.dump(s,open(P,'w'),indent=1)
print('draw entries',len(draw))
