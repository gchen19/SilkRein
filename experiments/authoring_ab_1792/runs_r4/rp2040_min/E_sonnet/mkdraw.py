import json
s=json.load(open('rp2040_min.spec.json'))
def pl(r,rel,side,gap,**k): d={"place":r,"relative_to":rel,"side":side,"gap_mm":gap}; d.update(k); return d
D=[
 pl("U2","U1","left",35,mirror="y",align="pin:U1.56=U2.1"),
 pl("J3","U1","right",35,align="pin:U1.2=J3.1"),
 pl("J4","J3","right",20),
 pl("C5","U1","above",15),
 pl("C6","C5","right",6),pl("C7","C6","right",6),pl("C8","C7","right",6),pl("C9","C8","right",6),pl("C10","C9","right",6),
 pl("C11","C5","above",8),pl("C12","C11","right",6),pl("C13","C12","right",6),pl("C14","C13","right",6),
 pl("C15","C14","right",6),pl("C16","C15","right",6),pl("C17","C16","right",6),
 pl("R7","U2","above",12),pl("R6","R7","left",8),pl("SW1","R6","left",10),
 pl("Y1","U2","below",30),pl("C1","Y1","below",10),pl("C2","C1","right",8),pl("R1","C2","right",8),
 {"anchor":"U1.46","chain":[{"series":"R5","gap_mm":6.35},{"label":True}]},
 {"anchor":"U1.47","chain":[{"series":"R4","gap_mm":6.35},{"label":True}]},
 pl("J1","U1","below",50),pl("U4","J1","right",25),pl("U3","U4","right",25),
 pl("C3","U3","left",12),pl("C4","U3","right",12),
 pl("R2","J1","below",12),pl("R3","R2","right",8),
 pl("SW2","J1","left",25),pl("R8","SW2","left",10),pl("J2","SW2","below",12),
 pl("R9","U3","below",20),pl("D1","R9","right",8),pl("R10","D1","right",12),pl("D2","R10","right",8),
]
for d in D: d["override"]=True
s["draw"]=D
json.dump(s,open('rp2040_min.spec.json','w'),indent=1)
