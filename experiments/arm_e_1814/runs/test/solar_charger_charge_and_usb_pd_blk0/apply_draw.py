import json, sys
spec = json.load(open('.spec_orig.json'))
d = json.load(open(sys.argv[1]))
spec['draw'] = d['draw']
for ref, fields in d.get('parts', {}).items():
    for p in spec['parts']:
        if p['ref'] == ref:
            p.update(fields)
json.dump(spec, open('solar_charger_charge_and_usb_pd_blk0.spec.json', 'w'), indent=1)
