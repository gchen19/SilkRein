import json,sys
P='/home/user/SilkRoute/experiments/arm_e_1814/runs/test/jetson_agx_thor_baseboard_dcdc_blk9/jetson_agx_thor_baseboard_dcdc_blk9.spec.json'
s=json.load(open(P))
for p in s['parts']:
    if p['ref'].startswith('C'): p['role']='filter'
def cap(c): return [{"gap_mm":7.62},{"shunt_down":c,"drop_mm":5.08}]
draw=[
 # input bank above VIN pin
 {"place":"C374","relative_to":"U75","side":"above","gap_mm":10.16,"align":"pin:U75.1=C374.1","rotation":270},
 {"place":"C370","relative_to":"C374","side":"left","gap_mm":7.62,"rotation":90},
 {"place":"C371","relative_to":"C370","side":"left","gap_mm":7.62,"rotation":90},
 {"place":"C372","relative_to":"C371","side":"left","gap_mm":7.62,"rotation":90},
 {"place":"C373","relative_to":"C372","side":"left","gap_mm":7.62,"rotation":90},
 # left control pins (staircase)
 {"anchor":"U75.14","chain":[{"gap_mm":2.54},{"label":True}]},
  {"anchor":"U75.12","chain":[{"gap_mm":20.32},{"shunt_down":"C376","drop_mm":5.08}]},
 {"anchor":"U75.21","chain":[{"gap_mm":30.48},{"shunt_down":"R309","drop_mm":0,"mirror":"x"},{"gap_mm":5.08},{"shunt_down":"R310","drop_mm":5.08}]},
 {"anchor":"U75.15","override":True,"chain":[{"gap_mm":25.4},{"shunt_down":"C375","drop_mm":5.08},{"to":"R309.2"}]},
 {"anchor":"U75.20","chain":[{"gap_mm":2.54},{"label":True}]},
 {"place":"R311","relative_to":"U75","side":"below","gap_mm":7.62,"align":"pin:U75.20=R311.2","rotation":90},
 {"anchor":"U75.19","chain":[{"gap_mm":5.08},{"shunt_up":"R75","drop_mm":0},{"gap_mm":35.56},{"shunt_down":"C6","drop_mm":5.08},{"gap_mm":5.08},{"shunt_down":"R251","drop_mm":5.08}]},
 # right side
 {"place":"C377","relative_to":"U75","side":"right","gap_mm":5.08,"align":"pin:U75.24=C377.1","rotation":90},
 {"anchor":"U75.24","chain":[{"to":"C377.1"}]},
 {"anchor":"U75.23","chain":[{"gap_mm":2.54},{"to":"C377.2","corner":"vh"}]},
 {"anchor":"U75.5","chain":[{"series":"L8","gap_mm":10.16}]},
 {"place":"R312","relative_to":"U75","side":"right","gap_mm":20.32,"align":"pin:U75.17=R312.1","rotation":0},
 {"anchor":"U75.17","chain":[{"gap_mm":7.62},{"shunt_down":"R313","drop_mm":5.08},{"to":"R312.1"}]},
 {"anchor":"U75.18","override":True,"chain":[{"gap_mm":15.24},{"branch":[[{"to":"L8.2"}],[{"gap_mm":10.16},{"branch":[[{"to":"R312.2"}],
     cap("C378")+cap("C379")+cap("C380")+cap("C381")]}]]}]},
]
s['draw']=draw
json.dump(s,open(P,'w'),indent=1)
