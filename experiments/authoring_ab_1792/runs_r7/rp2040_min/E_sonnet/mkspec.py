import json
s=json.load(open('base.spec.json'))
s['board']['size_mm']=[60,62]
draw=json.load(open('draw.json'))
s['draw']=draw
json.dump(s,open('rp2040_min.spec.json','w'),indent=1)
