import json
spec=json.load(open('/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json'))
# channel table: unit, +pin, -pin, out, Rin, Cin, D, Rfb, Rg, Rout, Cout
ch=[(1,3,2,1,'R1','C1','D2','R2','R3','R4','C2'),
    (2,5,6,7,'R5','C3','D3','R6','R7','R8','C4'),
    (3,10,9,8,'R9','C5','D4','R10','R11','R12','C6'),
    (4,12,13,14,'R13','C7','D5','R14','R15','R16','C8')]
draw=[]
for i,(u,pp,pn,po,rin,cin,d,rfb,rg,rout,cout) in enumerate(ch):
    U=f'U1#u{u}'
    if i>0:
        draw.append({"place":U,"relative_to":f'U1#u{ch[i-1][0]}',"side":"below","gap_mm":25.4})
    draw.append({"place":d,"relative_to":U,"side":"above","gap_mm":3.81,"align":f"pin:U1.{pp}={d}.3"})
    draw.append({"place":rfb,"relative_to":U,"side":"below","gap_mm":2.54,"rotation":270})
for i,(u,pp,pn,po,rin,cin,d,rfb,rg,rout,cout) in enumerate(ch):
    draw.append({"anchor":f"U1.{pp}","override":True,"chain":[{"branch":[
        [{"to":f"{d}.3"}],
        [{"gap_mm":22.86},{"branch":[[{"shunt_down":cin}],[{"series":rin,"gap_mm":5.08},{"label":True}]]}]]}]})
    draw.append({"anchor":f"U1.{pn}","override":True,"chain":[{"gap_mm":2.54},{"branch":[
        [{"to":f"{rfb}.2"}],
        [{"gap_mm":5.08},{"shunt_down":rg}]]}]})
    draw.append({"anchor":f"U1.{po}","override":True,"chain":[{"gap_mm":5.08},{"branch":[
        [{"to":f"{rfb}.1"}],
        [{"series":rout,"gap_mm":2.54},{"gap_mm":5.08},{"shunt_down":cout},{"gap_mm":5.08},{"label":True}]]}]})
draw += [
 {"place":"J1","relative_to":"U1#u2","side":"left","gap_mm":60.96,"mirror":"y","align":"pin:U1.5=J1.5"},
 {"place":"U2","relative_to":"U1#u2","side":"right","gap_mm":60.96},
 {"place":"J2","relative_to":"U2","side":"right","gap_mm":60.96},
 {"place":"C10","relative_to":"U2","side":"above","gap_mm":7.62,"align":"pin:U2.4=C10.1"},
 {"place":"U3","relative_to":"U2","side":"above","gap_mm":25.4},
 {"place":"U1#u5","relative_to":"U3","side":"right","gap_mm":45.72},
 {"place":"C9","relative_to":"U1#u5","side":"right","gap_mm":5.08},
 {"place":"D1","relative_to":"R17","side":"below","gap_mm":5.08,"rotation":90},
 {"anchor":"U3.3","override":True,"chain":[{"gap_mm":5.08},{"shunt_down":"C11"},{"gap_mm":5.08},{"label":True}]},
 {"anchor":"U3.2","override":True,"chain":[{"gap_mm":5.08},{"shunt_down":"C12"},{"gap_mm":7.62},{"shunt_down":"R17"},{"gap_mm":5.08},{"label":True}]},
 {"anchor":"U2.2","override":True,"chain":[{"gap_mm":5.08},{"branch":[[{"shunt_up":"R20"}],[{"gap_mm":2.54},{"label":True}]]}]},
 {"anchor":"U2.10","override":True,"chain":[{"gap_mm":17.78},{"branch":[[{"shunt_up":"R19"}],[{"gap_mm":2.54},{"label":True}]]}]},
 {"anchor":"U2.9","override":True,"chain":[{"gap_mm":30.48},{"branch":[[{"shunt_up":"R18"}],[{"gap_mm":2.54},{"label":True}]]}]},
]
import os
for e in draw:
    e["override"]=True
    if "chain" in e and os.environ.get("CAP"): e["captions"]=True
spec["draw"]=draw
spec['board']['size_mm']=[60,45]
json.dump(spec,open('afe4ch.spec.json','w'),indent=1)
print(len(draw))
