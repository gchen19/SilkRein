"""Generate daq_node.spec.json from the original spec: add sheet assignment + draw list."""
import json,copy
orig=json.load(open('spec_orig.json'))
spec=copy.deepcopy(orig)
spec['board']['size_mm']=[120,96]

SH={}
for r in "U1 U2 U4 Y1 J1 J2 J3 J4 SW1 SW2 D1 D2 R1 R2 R3 R4 R5 R6 R7 R8 R9 R10 C1 C2 C5 C6 C7 C8 C9 C10 C11 C12 C13 C14 C15 C16 C17".split(): SH[r]='mcu'
for r in "J5 U5 D3 L1 C20 C21 C22 C23 C24 C25 R20 R21 R22 U3 C3 C4".split(): SH[r]='power'
for r in "U6 U7 J6 C40 C41 R50 R51 R52 R30 R31 R32 R33 C30 C31 D4 R34 R35 R36 R37 C32 C33 D5 R38 R39 R40 R41 C34 C35 D6 R42 R43 R44 R45 C36 C37 D7".split(): SH[r]='analog'
for p in spec['parts']:
    p['_sh']=SH[p['ref']]
assert len(SH)==len(spec['parts'])

draw=[]
def place(ref,rel,side,gap=None,align=None,rot=None,mirror=None,override=None):
    e={"place":ref,"relative_to":rel,"side":side}
    if gap is not None: e["gap_mm"]=gap
    if align: e["align"]=align
    if rot is not None: e["rotation"]=rot
    if mirror: e["mirror"]=mirror
    if override: e["override"]=True
    draw.append(e)
def chain(anchor,steps,**kw):
    e={"anchor":anchor,"override":True,"chain":steps}; e.update(kw); draw.append(e)

# ================= ANALOG sheet =================
# op-amp units stacked top->bottom: u1..u4 (u5 = supply unit), channel i
ch=[ # (unit, Rraw, Rser(R30), C30, Dclamp, R31 fb, R32, R33, C31, pins)
 dict(u=1,rf=31,rg=32,ro=33,rin=30,cin=30,cout=31,d=4,pin_p=3,pin_n=2,pin_o=1),
 dict(u=2,rf=35,rg=36,ro=37,rin=34,cin=32,cout=33,d=5,pin_p=5,pin_n=6,pin_o=7),
 dict(u=3,rf=39,rg=40,ro=41,rin=38,cin=34,cout=35,d=6,pin_p=10,pin_n=9,pin_o=8),
 dict(u=4,rf=43,rg=44,ro=45,rin=42,cin=36,cout=37,d=7,pin_p=12,pin_n=13,pin_o=14),
]
place("U6#u1","U5","right",gap=88.9,override=True)
place("U6#u2","U6#u1","right",gap=76.2,override=True)
place("U6#u3","U6#u1","below",gap=35.56,override=True)
place("U6#u4","U6#u3","right",gap=76.2,override=True)
place("U6#u5","U6#u2","below",gap=15.24)
for c in ch:
    chain(f"U6.{c['pin_p']}",[{"gap_mm":15.24},{"shunt_down":f"C{c['cin']}"},{"series":f"R{c['rin']}","gap_mm":6.35},{"label":True}])
    chain(f"U6.{c['pin_n']}",[{"gap_mm":5.08},{"shunt_down":f"R{c['rg']}"},{"label":True}])
    chain(f"U6.{c['pin_o']}",[{"gap_mm":5.08},{"shunt_up":f"R{c['rf']}"},{"gap_mm":5.08},{"series":f"R{c['ro']}","gap_mm":3.81},{"gap_mm":3.81},{"shunt_down":f"C{c['cout']}"},{"label":True}])
    place(f"D{c['d']}",f"C{c['cin']}","above",gap=5.08,override=True)
place("U7","U6#u2","right",gap=50.8)
place("J6","U6#u3","below",gap=20.32,mirror="y")
place("C40","U6#u5","right",gap=7.62)
place("C41","U7","below",gap=7.62)
place("R50","U7","above",gap=12.7)
place("R51","R50","right",gap=5.08)
place("R52","R51","right",gap=5.08)

# ================= POWER sheet =================
# U5 buck at centre
place("U5","J3","right",gap=60.96)
place("J5","U5","left",gap=30.48,align="pin:U5.2=J5.1",mirror="y")
place("C20","J5","above",gap=10.16)
place("C21","C20","right",gap=3.81)
chain("U5.6",[{"gap_mm":7.62},{"shunt_down":"C23"}])
chain("U5.8",[{"gap_mm":3.81},{"series":"L1","gap_mm":3.81}])
place("C22","U5","above",gap=7.62,override=True)
place("C24","L1","above",gap=10.16)
place("C25","C24","right",gap=3.81)
chain("U5.5",[{"gap_mm":40.64},{"shunt_up":"R20"},{"shunt_down":"R21"},{"label":True}])
chain("U5.4",[{"gap_mm":22.86},{"shunt_down":"R22"},{"label":True}])
place("U3","U5","below",gap=30.48)
chain("U3.3",[{"gap_mm":7.62},{"shunt_down":"C3"}])
chain("U3.2",[{"gap_mm":7.62},{"shunt_down":"C4"}])
place("D3","U3","left",gap=33.02)

# ================= MCU sheet =================
place("J3","U1","right",gap=40.64,align="pin:U1.2=J3.1")
place("J4","J3","below",gap=7.62)
chain("U1.37",[{"series":"R9","gap_mm":5.08},{"series":"D1"}])
place("U2","U1","left",gap=45.72,align="pin:U1.56=U2.1",mirror="y")
chain("U1.26",[{"gap_mm":10.16},{"shunt_up":"R8"},{"label":True}])
place("SW2","R8","left",gap=7.62)
chain("U1.20",[{"gap_mm":7.62},{"shunt_down":"C1"},{"to":"Y1.1"}])
place("Y1","U1","left",gap=25.4,align="pin:U1.20=Y1.1",mirror="y")
chain("U1.21",[{"series":"R1","gap_mm":5.08},{"label":True}])
chain("Y1.3",[{"gap_mm":7.62},{"shunt_down":"C2"},{"label":True}])
chain("U1.47",[{"series":"R4","gap_mm":15.24},{"label":True}])
chain("U1.46",[{"series":"R5","gap_mm":15.24},{"label":True}])
place("J1","U4","left",gap=33.02)
place("U4","U2","left",gap=45.72,mirror="x")
chain("J1.A5",[{"series":"R2","gap_mm":10.16}])
chain("J1.B5",[{"series":"R3","gap_mm":10.16}])
place("J2","U1","left",gap=25.4,align="pin:U1.24=J2.1",mirror="y")
place("SW1","U2","below",gap=15.24,override=True)
place("R6","SW1","left",gap=5.08,rot=90,override=True)
place("R7","U2","above",gap=7.62,override=True)
place("D2","J5","above",gap=7.62) if False else None
place("R10","U2","above",gap=30.48)
place("D2","R10","right",gap=5.08)
# decoupling: 3V3 caps in a row above U1; 1V1 caps right of it
prev=None
for r in ["C5","C6","C7","C8","C9","C10","C14","C15","C16","C17"]:
    if prev is None: place(r,"U1","above",gap=12.7)
    else: place(r,prev,"right",gap=2.54)
    prev=r
prev=None
for r in ["C11","C12","C13"]:
    if prev is None: place(r,"C17","right",gap=12.7)
    else: place(r,prev,"right",gap=2.54)
    prev=r

import copy
full=copy.deepcopy(spec); fulldraw=draw
for sh in ('mcu','power','analog'):
    q=copy.deepcopy(spec)
    q['parts']=[copy.deepcopy(p) for p in spec['parts'] if p['_sh']==sh]
    refs={p['ref'] for p in q['parts']}
    q['nets']=[{**n,'nodes':[x for x in n['nodes'] if x[0] in refs]} for n in spec['nets'] if any(x[0] in refs for x in n['nodes'])]
    for p in q['parts']: p.pop('_sh')
    q['draw']=draw
    json.dump(q,open(f'sub_{sh}.spec.json','w'),indent=1)
for p in spec['parts']: p.pop('_sh')
spec['draw']=draw
json.dump(spec,open('daq_node.spec.json','w'),indent=1)
print(len(draw),'draw entries')
