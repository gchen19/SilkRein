import json,sys
from kicad_mcp.authoring import symbol_lib as sl
s=json.load(open(sys.argv[1]))
net={}
for n in s['nets']:
    for r,p in n['nodes']: net[(r,p)]=n['name']
seen={}
for p in s['parts']:
    seen.setdefault(p['symbol'],[]).append(p['ref'])
side={0:'L',180:'R',90:'B',270:'T'}  # rot0 => pin extends from tip rightwards into body; tip on left
for sym,refs in seen.items():
    b=sl.extract_symbol_block(sym)
    pins=sl.parse_pins_from_symbol_block(b)
    units=sl.parse_pin_units(b)
    print('==',refs[0],'(%d)'%len(refs),sym,'bbox',sl.parse_body_bbox(b))
    out=[]
    for q in sorted(pins,key=lambda q:(units.get(q['number'],0),side[int(q['at'][2])],-q['at'][1],q['at'][0])):
        x,y,r=q['at']
        out.append('%s%s:%s@%s(%g,%g)%s[%s]'%('u%s '%units.get(q['number']) if units.get(q['number'],1)!=1 or True else '',q['number'],q['name'],side[int(r)],x,-y,'H' if q['hide'] else '',net.get((refs[0],q['number']),'-')))
    print('   '+'\n   '.join(out))
