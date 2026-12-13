import json
s = json.load(open('one_air_max_root_blk2.spec.json'))
# (U, pull-up R, Cin, Cout)
B = {"U13":("R64","C57","C32"), "U14":("R65","C58","C59"),
     "U15":("R66","C66","C60"), "U16":("R69","C68","C62"),
     "U17":("R67","C73","C61"), "U18":("R70","C74","C64")}
COLGAP, ROWGAP = 58.42, 22.86
draw = [
 {"place":"U13","relative_to":"sheet","side":"left","rotation":180},
 {"place":"U14","relative_to":"U13","side":"right","gap_mm":COLGAP,"align":"pin:U13.4=U14.4","rotation":180},
 {"place":"U15","relative_to":"U13","side":"below","gap_mm":ROWGAP,"align":"pin:U13.4=U15.4","rotation":180},
 {"place":"U16","relative_to":"U15","side":"right","gap_mm":COLGAP,"align":"pin:U15.4=U16.4","rotation":180},
 {"place":"U17","relative_to":"U15","side":"below","gap_mm":ROWGAP,"align":"pin:U15.4=U17.4","rotation":180},
 {"place":"U18","relative_to":"U17","side":"right","gap_mm":COLGAP,"align":"pin:U17.4=U18.4","rotation":180},
]
for U,(R,Cin,Cout) in B.items():
    draw += [
      {"place":Cin,"relative_to":U,"side":"left","gap_mm":20.32,"align":f"pin:{U}.4={Cin}.2","rotation":90,"override":True},
      {"anchor":f"{U}.6","chain":[{"gap_mm":12.7},{"shunt_up":R}]},
      {"anchor":f"{U}.2","override":True,"chain":[{"gap_mm":12.7},{"shunt_down":Cout},{"gap_mm":5.08},{"label":True}]},
    ]
s['draw'] = draw
filt = {v[1] for v in B.values()} | {v[2] for v in B.values()}
for p in s['parts']:
    p.pop('role', None)
    if p['ref'] in filt: p['role'] = 'filter'
json.dump(s, open('one_air_max_root_blk2.spec.json','w'), indent=1)
