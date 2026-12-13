# ---------------- MCU sheet ----------------
draw += [
 P("J3","U1","right",30.48,align="pin:U1.2=J3.1"),
 P("J4","J3","below",7.62),
 P("U2","U1","left",45.72,mirror="y",align="pin:U1.56=U2.1"),
 P("J2","Y1","below",20.32,mirror="y",override=True),
 # decoupling row above U1
 P("C11","U1","above",12.7),
 P("C12","C11","right",7.62), P("C13","C12","right",7.62),
 P("C10","C11","left",7.62), P("C9","C10","left",7.62), P("C8","C9","left",7.62),
 P("C7","C8","left",7.62), P("C6","C7","left",7.62), P("C5","C6","left",7.62),
 P("C14","C5","above",7.62), P("C15","C14","right",7.62), P("C16","C15","right",7.62), P("C17","C16","right",7.62),
 # reset
 {"anchor":"U1.26","override":True,"chain":[{"gap_mm":7.62},{"shunt_up":"R8"},{"gap_mm":15.24},{"shunt_up":"SW2"}]},
 {"anchor":"U1.46","override":True,"chain":[{"series":"R5","gap_mm":5.08},{"label":True}]},
 {"anchor":"U1.47","override":True,"chain":[{"series":"R4","gap_mm":12.7},{"label":True}]},
 P("R7","U2","above",7.62,override=True), P("R6","R7","left",7.62,override=True), P("SW1","R6","left",7.62,override=True),
 P("Y1","U1","left",12.7,rotation=270,align="pin:U1.20=Y1.1"),
 P("R1","Y1","below",5.08), P("C1","Y1","left",5.08), P("C2","C1","below",5.08),
 P("R9","J3","right",15.24), P("D1","R9","right",5.08),
]

# ---------------- POWER sheet ----------------
draw += [
 P("U5","C14","above",40.64),
 P("J5","U5","left",30.48,mirror="y",align="pin:U5.2=J5.1"),
 {"anchor":"U5.2","override":True,"chain":[{"gap_mm":10.16},{"shunt_up":"C20"},{"gap_mm":7.62},{"shunt_up":"C21"}]},
 {"anchor":"U5.6","override":True,"chain":[{"gap_mm":7.62},{"shunt_down":"C23"}]},
 {"anchor":"U5.8","override":True,"chain":[{"gap_mm":7.62},{"series":"L1","gap_mm":6.35},{"label":True}]},
 P("C22","U5","right",20.32,rotation=90),
 P("R20","U5","right",30.48), P("R21","R20","below",7.62), P("R22","R21","below",7.62),
 P("J1","U5","left",76.2,mirror="y"),
 {"anchor":"J1.A4","override":True,"chain":[{"gap_mm":7.62},{"series":"D3","gap_mm":6.35},{"label":True}]},
 {"anchor":"J1.A5","override":True,"chain":[{"gap_mm":7.62},{"shunt_down":"R2"}]},
 {"anchor":"J1.B5","override":True,"chain":[{"gap_mm":15.24},{"shunt_down":"R3"}]},
 P("U4","J1","right",30.48,align="pin:J1.A6=U4.1"),
 P("U3","U4","right",30.48),
 P("C3","U3","left",7.62), P("C4","U3","below",12.7),
 P("C24","L1","right",15.24), P("C25","C24","right",7.62),
 P("R10","C4","right",15.24), P("D2","R10","right",7.62),
]
# ---------------- AFE sheet ----------------
draw += [
 P("J6","sheet","below",25.4,mirror="y"),
 P("U6#u1","J6","right",60.96,override=True),
 P("U6#u2","U6#u1","below",35.56,override=True), P("U6#u3","U6#u2","below",35.56,override=True), P("U6#u4","U6#u3","below",35.56,override=True),
 P("U6#u5","U6#u1","above",25.4,override=True),
 P("C40","U6#u5","right",10.16),
 P("U7","U6#u2","right",50.8),
 P("C41","U7","above",10.16), P("R50","U7","right",20.32), P("R51","R50","below",7.62), P("R52","R51","below",7.62),
]
