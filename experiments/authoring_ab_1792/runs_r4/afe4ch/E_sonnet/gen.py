import json,copy
base=json.load(open('afe4ch.spec.json'))
spec=copy.deepcopy(base)
spec['board']['size_mm']=[84,62]
# channel k: (u unit, in R, fb R(out), gnd R, outR, C in, C out, D, pins)
ch={1:dict(u=1,Rin='R1',Rf='R2',Rg='R3',Ro='R4',Ci='C1',Co='C2',D='D2',po=1,pm=2,pp=3),
    2:dict(u=2,Rin='R5',Rf='R6',Rg='R7',Ro='R8',Ci='C3',Co='C4',D='D3',po=7,pm=6,pp=5),
    3:dict(u=3,Rin='R9',Rf='R10',Rg='R11',Ro='R12',Ci='C5',Co='C6',D='D4',po=8,pm=9,pp=10),
    4:dict(u=4,Rin='R13',Rf='R14',Rg='R15',Ro='R16',Ci='C7',Co='C8',D='D5',po=14,pm=13,pp=12)}
draw=[]
# op-amp stack (sheet)
draw.append({"place":"U1#u1","relative_to":"sheet","side":"right","gap_mm":0,"override":True})
prev='U1#u1'
for k in (2,3,4):
    draw.append({"place":f"U1#u{k}","relative_to":prev,"side":"below","gap_mm":40.64,"override":True}); prev=f"U1#u{k}"
draw.append({"place":"U1#u5","relative_to":"U1#u4","side":"below","gap_mm":15.24,"override":True})
for k,c in ch.items():
    U=f"U1.{c['pp']}"
    draw.append({"anchor":f"U1.{c['pp']}","override":True,"chain":[{"gap_mm":7.62},{"shunt_up":c['Ci']},{"series":c['Rin'],"gap_mm":6.35},{"label":True}]})
    draw.append({"anchor":f"U1.{c['pm']}","override":True,"chain":[{"gap_mm":2.54},{"shunt_down":c['Rg']}]})
    draw.append({"anchor":f"U1.{c['po']}","override":True,"chain":[{"gap_mm":2.54},{"branch":[[{"series":c['Ro'],"gap_mm":7.62},{"shunt_down":c["Co"]},{"label":True}],[{"shunt_up":c['Rf']},{"label":True}]]}]})
    draw.append({"place":c['D'],"relative_to":f"U1#u{c['u']}","side":"above","gap_mm":12.7,"override":True})
draw.append({"place":"J1","relative_to":"U1#u1","side":"left","gap_mm":45.72,"mirror":"y"})
draw.append({"place":"U2","relative_to":"U1#u1","side":"right","gap_mm":50.8})
draw.append({"place":"J2","relative_to":"U2","side":"right","gap_mm":30.48})
draw.append({"place":"U3","relative_to":"U2","side":"below","gap_mm":30.48})
draw.append({"place":"C10","relative_to":"U2","side":"above","gap_mm":12.7})
draw.append({"place":"R18","relative_to":"U2","side":"above","gap_mm":25.4})
draw.append({"place":"R19","relative_to":"R18","side":"right","gap_mm":7.62})
draw.append({"place":"R20","relative_to":"R19","side":"right","gap_mm":7.62})
draw.append({"place":"C9","relative_to":"U1#u5","side":"right","gap_mm":10.16})
draw.append({"place":"C11","relative_to":"U3","side":"left","gap_mm":12.7})
draw.append({"place":"C12","relative_to":"U3","side":"right","gap_mm":12.7})
draw.append({"place":"R17","relative_to":"U3","side":"below","gap_mm":15.24})
draw.append({"place":"D1","relative_to":"R17","side":"right","gap_mm":10.16})
spec['draw']=draw
json.dump(spec,open('spec1.json','w'),indent=1)
