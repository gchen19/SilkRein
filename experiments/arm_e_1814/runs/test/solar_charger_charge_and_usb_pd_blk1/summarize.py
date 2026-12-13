import json,re,sys
t=open(sys.argv[1]).read()
j=json.loads(t[t.index('{'):])
print({k:j[k] for k in ('seconds','parity','total','matched','extra','erc_errors')})
for e in j['layer2']['engaged']: print('engaged', e['anchor_ref'], e['owns_refs'], e['owns_nets'])
for k in j['layer2']:
    if k!='engaged': print(k, j['layer2'][k])
t=open('build/solar_charger_charge_and_usb_pd_blk1.kicad_sch').read()
for m in re.finditer(r'\(symbol\s*\(lib_id "([^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) (\d+)\)(\s*\(mirror \w+\))?[\s\S]*?\(property "Reference" "([^"]+)"', t):
    if not m.group(6).startswith('#'): print(m.group(6), m.group(2), m.group(3), m.group(4))
