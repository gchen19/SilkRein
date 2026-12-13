"""Agent-authored schematic layout for daq_node (single sheet; multi-unit U6 forbids hierarchy)."""
def place(ref, rel, side, gap=12.7, **kw):
    d={"place":ref,"relative_to":rel,"side":side,"gap_mm":gap,"override":True}; d.update(kw); return d
def chain(anchor, steps, **kw):
    d={"anchor":anchor,"chain":steps,"override":True}; d.update(kw); return d

DRAW=[]
# ---------------- MCU core: U1 is the root ----------------
DRAW += [
 place("U2","U1","left",25.4,mirror="y",align="pin:U1.56=U2.1"),
 place("J3","U1","right",50.8,align="pin:U1.2=J3.1"),
 place("J4","J3","below",12.7),
 chain("U1.56",[{"label":True}]),
 place("R7","U2","left",12.7),
 place("R6","R7","below",2.54),
 place("SW1","R6","below",2.54,rotation=90),
 place("R8","R7","left",12.7),
 place("SW2","R8","below",2.54,rotation=90),
 # USB data: series resistors then named labels
 chain("U1.47",[{"gap_mm":2.54},{"series":"R4"},{"label":True}]),
 chain("U1.46",[{"gap_mm":12.7},{"series":"R5"},{"label":True}]),
 place("J1","R8","left",25.4),
 place("U4","J1","below",12.7),
 place("R2","J1","right",7.62),
 place("R3","R2","right",5.08),
 # SWD + crystal
 place("J2","U1","left",25.4,mirror="y",align="pin:U1.24=J2.1"),
 place("Y1","J2","below",25.4),
 place("C1","Y1","left",7.62),
 place("C2","Y1","right",7.62),
 place("R1","Y1","above",7.62,rotation=90),
 # LEDs
 chain("U1.37",[{"gap_mm":2.54},{"series":"R9"},{"gap_mm":2.54},{"series":"D1"}]),
 place("R10","J4","right",25.4),
 place("D2","R10","below",2.54,rotation=90),
]
# decoupling rows above U1
DRAW += [
 place("C8","U1","above",15.24),
 place("C7","C8","left",5.08), place("C6","C7","left",5.08), place("C5","C6","left",5.08),
 place("C9","C8","right",5.08), place("C10","C9","right",5.08),
 place("C16","C8","above",5.08),
 place("C15","C16","left",5.08), place("C14","C15","left",5.08),
 place("C17","C16","right",5.08), place("C11","C17","right",5.08),
 place("C12","C11","right",5.08), place("C13","C12","right",5.08),
]
# ---------------- Power: buck + LDO ----------------
DRAW += [
 place("U5","U1","below",38.1),
 place("J5","U5","left",38.1,mirror="y"),
 chain("U5.3",[{"gap_mm":3.81},{"to":"U5.2"}]),
 chain("U5.2",[{"gap_mm":7.62},{"shunt_down":"C21"},{"gap_mm":7.62},{"shunt_down":"C20"},{"gap_mm":7.62},{"to":"J5.1"}]),
 chain("U5.6",[{"gap_mm":7.62},{"shunt_down":"C23"}]),
 chain("U5.7",[{"gap_mm":7.62},{"series":"C22"},{"to":"U5.8"}]),
 chain("U5.8",[{"gap_mm":22.86},{"series":"L1"},{"gap_mm":5.08},{"shunt_down":"C24"},{"gap_mm":7.62},{"shunt_down":"C25"},{"gap_mm":7.62},{"series":"D3"},{"label":True}]),
 place("R20","U5","below",12.7),
 place("R21","R20","below",2.54),
 place("R22","R20","right",7.62),
 place("U3","R22","right",38.1),
 chain("U3.3",[{"gap_mm":5.08},{"shunt_down":"C3"}]),
 chain("U3.2",[{"gap_mm":5.08},{"shunt_down":"C4"}]),
]
# ---------------- Analog front end ----------------
DRAW += [
 place("U6#u1","U5","below",50.8),
 place("U6#u2","U6#u1","below",38.1),
 place("U6#u3","U6#u2","below",38.1),
 place("U6#u4","U6#u3","below",38.1),
 place("U6#u5","U6#u1","left",25.4),
 place("C40","U6#u5","above",10.16),
 place("J6","U6#u1","left",63.5),
 place("U7","U6#u1","right",63.5),
 place("C41","U7","above",10.16),
 chain("U7.2",[{"gap_mm":7.62},{"shunt_up":"R52"}]),
 place("R50","U7","right",25.4),
 place("R51","R50","right",5.08),
]
CH=[(1,3,2,1,"R30","R31","R32","R33","C30","C31","D4"),
    (2,5,6,7,"R34","R35","R36","R37","C32","C33","D5"),
    (3,10,9,8,"R38","R39","R40","R41","C34","C35","D6"),
    (4,12,13,14,"R42","R43","R44","R45","C36","C37","D7")]
for n,inp,inn,out,Rin,Rfa,Rfb,Rout,Cin,Cout,D in CH:
    u=f"U6#u{n}"
    DRAW += [
     chain(f"U6.{inp}",[{"gap_mm":7.62},{"shunt_down":Cin},{"gap_mm":10.16},{"series":Rin},{"label":True}]),
     chain(f"U6.{inn}",[{"gap_mm":2.54},{"shunt_down":Rfb}]),
     chain(f"U6.{out}",[{"gap_mm":5.08},{"series":Rout},{"gap_mm":5.08},{"shunt_down":Cout},{"gap_mm":5.08},{"label":True}]),
     place(Rfa,u,"above",7.62,rotation=90),
     place(D,Rin,"above",7.62),
    ]
