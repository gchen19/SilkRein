import json
s=json.load(open('afe4ch.spec.json'))
s['board']['size_mm']=[88,62]
# channel table: n: (Rin,Cin,D,Rfb,Rg,Rout,Cout, plus_pin, minus_pin, out_pin, unit)
ch={1:('R1','C1','D2','R2','R3','R4','C2',3,2,1,'U1#u1'),
    2:('R5','C3','D3','R6','R7','R8','C4',5,6,7,'U1#u2'),
    3:('R9','C5','D4','R10','R11','R12','C6',10,9,8,'U1#u3'),
    4:('R13','C7','D5','R14','R15','R16','C8',12,13,14,'U1#u4')}
d=[]
d.append({"place":"J1","relative_to":"sheet","side":"left","rotation":0,"mirror":"y"})
d.append({"place":"U1#u1","relative_to":"J1","side":"right","gap_mm":48.26,"override":True})
prev='U1#u1'
for n in (2,3,4):
    d.append({"place":f"U1#u{n}","relative_to":prev,"side":"below","gap_mm":35.56,"override":True}); prev=f"U1#u{n}"
d.append({"place":"U1#u5","relative_to":"U1#u1","side":"right","gap_mm":35.56,"override":True})
for n,(ri,ci,dd,rf,rg,ro,co,pp,pm,po,u) in ch.items():
    d.append({"anchor":f"U1.{pp}","override":True,"chain":[{"gap_mm":10.16},{"shunt_down":ci},{"series":ri,"gap_mm":5.08},{"label":True}]})
    d.append({"anchor":f"U1.{pm}","override":True,"chain":[{"gap_mm":2.54},{"shunt_down":rg}]})
    d.append({"anchor":f"U1.{po}","override":True,"chain":[{"gap_mm":2.54},{"branch":[[{"series":ro,"gap_mm":5.08},{"shunt_down":co},{"label":True}],[{"shunt_down":rf}]]}]})
    d.append({"place":dd,"relative_to":u,"side":"above","gap_mm":7.62})
d.append({"place":"U2","relative_to":"U1#u2","side":"right","gap_mm":76.2,"rotation":0})
d.append({"place":"J2","relative_to":"U2","side":"right","gap_mm":30.48})
d.append({"place":"U3","relative_to":"U1#u5","side":"below","gap_mm":30.48})
d.append({"anchor":"U2.9","override":True,"chain":[{"gap_mm":2.54},{"shunt_up":"R18"}]})
d.append({"place":"R19","relative_to":"R18","side":"right","gap_mm":7.62})
d.append({"place":"R20","relative_to":"R19","side":"right","gap_mm":7.62})
d.append({"place":"C10","relative_to":"U2","side":"above","gap_mm":7.62})
d.append({"place":"C9","relative_to":"U1#u5","side":"below","gap_mm":7.62})
d.append({"place":"C11","relative_to":"U3","side":"left","gap_mm":10.16})
d.append({"place":"C12","relative_to":"U3","side":"right","gap_mm":10.16})
d.append({"place":"R17","relative_to":"U3","side":"below","gap_mm":15.24})
d.append({"place":"D1","relative_to":"R17","side":"right","gap_mm":7.62})
s['draw']=d
json.dump(s,open('spec.json','w'),indent=1)
# board
pos={'J1':(5,10,0),'U1':(38,30,0),'U2':(38,53,0),'J2':(83,8,0),'U3':(77,30,0),
'R1':(12,18,0),'C1':(18,22,90),'D2':(24,20,0),'R3':(30,23,90),'R2':(30,19,0),'R4':(24,14,0),'C2':(29,11,90),
'R5':(12,42,0),'C3':(18,38,90),'D3':(24,40,0),'R7':(30,37,90),'R6':(30,41,0),'R8':(24,46,0),'C4':(29,49,90),
'R9':(64,42,0),'C5':(58,38,90),'D4':(52,40,0),'R11':(46,37,90),'R10':(46,41,0),'R12':(52,46,0),'C6':(47,49,90),
'R13':(64,18,0),'C7':(58,22,90),'D5':(52,20,0),'R15':(46,23,90),'R14':(46,19,0),'R16':(52,14,0),'C8':(47,11,90),
'C9':(38,38,0),'C10':(38,60,0),'C11':(70,24,0),'C12':(84,38,0),'R17':(66,56,0),'D1':(72,56,0),
'R18':(46,53,0),'R19':(46,57,0),'R20':(32,57,0)}
refs={p['ref'] for p in s['parts']}
assert refs==set(pos),(refs^set(pos))
c={"version":1,"fixed":[{"ref":r,"x_mm":x,"y_mm":y,"rotation_deg":a,"lock":True} for r,(x,y,a) in pos.items()]}
json.dump(c,open('afe4ch.constraints.json','w'),indent=1)
