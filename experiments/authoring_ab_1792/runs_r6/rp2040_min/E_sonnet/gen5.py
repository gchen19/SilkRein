import json
base=json.load(open('rp2040_min.spec.json'))
spec=json.loads(json.dumps(base))
spec['board']={"layers":2,"fab_profile":"jlcpcb_2layer","size_mm":[84,64],"origin_mm":[0,0]}
P=lambda **k:k
draw=[
 # --- schematic layout: all decisions mine ---
 P(place="U2",relative_to="U1",side="left",gap_mm=38.1,mirror="y",align="pin:U1.56=U2.1"),
 P(place="J3",relative_to="U1",side="right",gap_mm=38.1,align="pin:U1.2=J3.1"),
 P(place="J4",relative_to="J3",side="below",gap_mm=7.62),
 P(place="J1",relative_to="U1",side="left",gap_mm=88.9,align="pin:U1.46=J1.A7"),
 P(place="U4",relative_to="J1",side="below",gap_mm=15.24),
 P(place="U3",relative_to="J1",side="above",gap_mm=12.7),
 P(place="Y1",relative_to="U2",side="below",gap_mm=25.4),
 P(place="J2",relative_to="U1",side="left",gap_mm=63.5,mirror="y",align="pin:U1.24=J2.1"),
 P(place="C5",relative_to="U2",side="above",gap_mm=7.62),
 P(place="R6",relative_to="U2",side="left",gap_mm=7.62,rotation=90,override=True),
 P(place="R7",relative_to="R6",side="below",gap_mm=7.62,override=True),
 P(place="R9",relative_to="J2",side="below",gap_mm=12.7,rotation=90),
 P(place="R10",relative_to="R9",side="below",gap_mm=7.62,rotation=90),
 # decoupling row above U1
 P(place="C6",relative_to="U1",side="above",gap_mm=10.16),
 P(place="C7",relative_to="C6",side="right",gap_mm=2.54),
 P(place="C8",relative_to="C7",side="right",gap_mm=2.54),
 P(place="C9",relative_to="C8",side="right",gap_mm=2.54),
 P(place="C10",relative_to="C9",side="right",gap_mm=2.54),
 P(place="C14",relative_to="C10",side="right",gap_mm=2.54),
 P(place="C15",relative_to="C14",side="right",gap_mm=2.54),
 P(place="C16",relative_to="C15",side="right",gap_mm=2.54),
 P(place="C17",relative_to="C6",side="left",gap_mm=2.54),
 P(place="C11",relative_to="C16",side="right",gap_mm=7.62),
 P(place="C12",relative_to="C11",side="right",gap_mm=2.54),
 P(place="C13",relative_to="C12",side="right",gap_mm=2.54),
 # chains
 {"anchor":"U1.24","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.25","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.27","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.28","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.29","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.30","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.31","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.32","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.34","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.35","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.36","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.38","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.39","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.40","override":True,"chain":[{"label":True}]},
 {"anchor":"U1.41","override":True,"chain":[{"label":True}]},

 {"anchor":"U1.47","override":True,"chain":[{"series":"R4","gap_mm":10.16},{"label":True}]},
 {"anchor":"U1.46","override":True,"chain":[{"series":"R5","gap_mm":10.16},{"label":True}]},
 {"anchor":"U1.20","override":True,"chain":[{"gap_mm":7.62},{"shunt_down":"C1"},{"label":True}]},
 {"anchor":"U1.21","override":True,"chain":[{"series":"R1","gap_mm":7.62},{"shunt_down":"C2"},{"label":True}]},
 {"anchor":"U1.26","override":True,"chain":[{"gap_mm":7.62},{"shunt_up":"R8"},{"gap_mm":12.7},{"shunt_up":"SW2"},{"label":True}]},
 {"anchor":"R6.2","override":True,"chain":[{"series":"SW1"}]},
 {"anchor":"R9.2","override":True,"chain":[{"series":"D1"}]},
 {"anchor":"R10.2","override":True,"chain":[{"series":"D2"}]},
 {"anchor":"J1.A5","override":True,"chain":[{"series":"R2","gap_mm":7.62}]},
 {"anchor":"J1.B5","override":True,"chain":[{"series":"R3","gap_mm":20.32}]},
 {"anchor":"U3.3","override":True,"chain":[{"gap_mm":6.35},{"shunt_down":"C3"}]},
 {"anchor":"U3.2","override":True,"chain":[{"gap_mm":6.35},{"shunt_down":"C4"}]},
]
spec['draw']=draw
json.dump(spec,open('spec_v5.json','w'),indent=1)
# board layout (mm, rot)
L={
'U1':(40,34,0),'U2':(40.5,21.2,270),'C5':(45.2,22.0,90),'R7':(33.5,25.4,0),
'R6':(30,14.5,90),'SW1':(30,8.5,0),
'C6':(32.0,29.6,90),'C17':(29.4,29.4,90),'C7':(34.4,38.6,90),'C12':(34.4,27.8,90),
'C10':(44.0,27.0,90),'C13':(47.4,23.4,0),'C14':(51.2,23.4,0),'C15':(55.0,23.4,0),'C16':(52.4,28.8,0),
'C8':(45.6,39.0,90),'C9':(45.8,30.4,90),'C11':(36.4,41.0,90),
'R4':(48.4,28.6,0),'R5':(48.4,26.6,0),'U4':(55.5,14.0,0),
'J1':(58,4.6,180),'R3':(51.5,13.5,90),'R2':(63.4,13.2,90),
'U3':(71.5,11.5,0),'C3':(66.0,19.0,90),'C4':(76.0,19.5,90),
'R9':(50.0,41.8,0),'D1':(53.5,41.8,0),'R10':(50.0,45.0,0),'D2':(53.5,45.0,0),
'R8':(47.5,49.5,0),'SW2':(60,47,0),'J2':(52,59,90),
'Y1':(40.8,44.2,0),'C1':(35.6,46.0,90),'R1':(44.6,42.0,0),'C2':(46.2,44.8,90),
'J3':(4,8,0),'J4':(80,56,180),
}
refs=[p['ref'] for p in base['parts']]
assert set(refs)==set(L),set(refs)^set(L)
json.dump({"version":1,"fixed":[{"ref":r,"x_mm":L[r][0],"y_mm":L[r][1],"rotation_deg":L[r][2],"lock":True} for r in refs]},open('rp2040_min.constraints.json','w'),indent=1)
