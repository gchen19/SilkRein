import json, copy
s = json.load(open('daq_node.spec.orig.json'))
# expand U6 into per-unit form
parts = []
for p in s['parts']:
    if p['ref'] == 'U6':
        for u in range(1, 6):
            q = dict(p); q['unit'] = u; parts.append(q)
    else:
        parts.append(p)
s['parts'] = parts
D = []
def place(ref, rel, side, gap, align=None, rot=None, mirror=None):
    e = {"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, "override": True}
    if align: e["align"] = align
    if rot is not None: e["rotation"] = rot
    if mirror: e["mirror"] = mirror
    D.append(e)
def chain(anchor, steps, **kw):
    e = {"anchor": anchor, "override": True, "chain": steps}; e.update(kw); D.append(e)
def lab(anchor):
    chain(anchor, [{"label": True}])

# ---------------- MCU core ----------------
place("J3", "U1", "right", 25.4, "pin:U1.2=J3.1")
place("J4", "J3", "right", 22.86, "pin:J3.1=J4.1")
for n in [1,2,3,4,5,6,9,10,11,12,13,14]:
    lab(f"J4.{n}")
for n in [1,2,3,4,7,8,9,10,11,12,13,14,15,16]:
    lab(f"J3.{n}")
place("U2", "U1", "left", 45.72, "pin:U1.56=U2.1", mirror="y")
chain("U1.56", [{"gap_mm": 15.24}, {"shunt_up": "R7"}, {"gap_mm": 5.08}, {"shunt_up": "R6"}, {"to": "U2.1"}])
lab("SW1.1")
for a, b in [("U1.52","U2.6"),("U1.53","U2.5"),("U1.55","U2.2"),("U1.54","U2.3"),("U1.51","U2.7")]:
    chain(a, [{"to": b}])
# crystal
place("Y1", "U1", "left", 27.94, "pin:U1.21=Y1.3", rot=270)
chain("U1.21", [{"gap_mm": 2.54}, {"series": "R1"}, {"gap_mm": 10.16}, {"shunt_down": "C2"}, {"to": "Y1.3"}])
chain("U1.20", [{"gap_mm": 30.48}, {"branch": [[{"to": "Y1.1"}], [{"gap_mm": 10.16}, {"shunt_down": "C1"}]]}])
# SWD
place("J2", "U2", "below", 30.48, mirror="y")
lab("J2.1"); lab("J2.3")
# LEDs
chain("U1.37", [{"gap_mm": 2.54}, {"series": "R9"}, {"gap_mm": 2.54}, {"series": "D1"}])
place("D2", "D1", "below", 7.62)
chain("D2.2", [{"gap_mm": 2.54}, {"series": "R10"}])
# buttons + RUN pullup below U1
place("SW1", "U1", "below", 12.7)
place("SW2", "SW1", "left", 12.7)
place("R8", "SW2", "left", 10.16)
# decoupling bank above U1
place("C9", "U1", "above", 17.78)
prev = "C9"
for r in ["C8", "C7", "C6", "C5"]:
    place(r, prev, "left", 5.08); prev = r
prev = "C9"
for r in ["C10", "C14", "C15", "C16", "C17", "C11", "C12", "C13"]:
    place(r, prev, "right", 5.08); prev = r

# ---------------- Power ----------------
place("U5", "U1", "above", 63.5)
place("J5", "U5", "left", 30.48, "pin:U5.2=J5.1", mirror="y")
chain("U5.2", [{"gap_mm": 5.08}, {"branch": [[{"gap_mm": 5.08}, {"shunt_down": "C21"}, {"gap_mm": 5.08}, {"shunt_down": "C20"}, {"gap_mm": 5.08}, {"to": "J5.1"}], [{"to": "U5.3"}]]}])
chain("U5.6", [{"gap_mm": 2.54}, {"shunt_down": "C23"}])
chain("U5.7", [{"gap_mm": 5.08}, {"shunt_up": "C22"}])
chain("U5.8", [{"gap_mm": 10.16}, {"branch": [[{"gap_mm": 2.54}, {"series": "L1"}], [{"to": "C22.2"}]]}])
chain("U5.5", [{"gap_mm": 38.1}, {"shunt_up": "R20"}, {"shunt_down": "R21"}])
lab("U5.4")
place("U3", "U5", "right", 88.9)
place("C3", "U3", "left", 5.08)
place("C4", "U3", "right", 5.08)
place("C25", "C3", "left", 5.08)
place("C24", "C25", "left", 5.08)

# ---------------- USB ----------------
place("J1", "J5", "left", 114.3, "pin:J5.1=J1.A4")
chain("J1.A5", [{"gap_mm": 12.7}, {"series": "R2"}])
chain("J1.B5", [{"gap_mm": 2.54}, {"series": "R3"}])
place("U4", "J1", "right", 40.64, "pin:J1.A6=U4.1")
chain("J1.A4", [{"gap_mm": 45.72}, {"branch": [[{"to": "U4.5"}], [{"gap_mm": 5.08}, {"series": "D3"}]]}])
chain("U4.6", [{"gap_mm": 20.32}, {"series": "R4"}, {"label": True}])
chain("U4.4", [{"gap_mm": 30.48}, {"series": "R5"}, {"label": True}])

# ---------------- AFE ----------------
CH = [  # (unit, plus, minus, out, D, Cin, Rin, Rf, Rg, Rout, Cout, jpin)
    (1, 3, 2, 1, "D4", "C30", "R30", "R31", "R32", "R33", "C31", 1),
    (2, 5, 6, 7, "D5", "C32", "R34", "R35", "R36", "R37", "C33", 2),
    (3, 10, 9, 8, "D6", "C34", "R38", "R39", "R40", "R41", "C35", 3),
    (4, 12, 13, 14, "D7", "C36", "R42", "R43", "R44", "R45", "C37", 4),
]
place("U6#u1", "J4", "right", 91.44, "pin:J4.1=U6.3")
for k in (2, 3, 4):
    place(f"U6#u{k}", f"U6#u{k-1}", "below", 20.32)
place("U6#u5", "U6#u4", "below", 15.24)
place("C40", "U6#u5", "right", 7.62)
for (u, pl, mi, out, Dk, Ci, Ri, Rf, Rg, Ro, Co, jp) in CH:
    place(Dk, f"U6#u{u}", "left", 17.78, f"pin:U6.{pl}={Dk}.3", rot=90)
for (u, pl, mi, out, Dk, Ci, Ri, Rf, Rg, Ro, Co, jp) in CH:
    chain(f"{Dk}.3", [{"gap_mm": 2.54}, {"shunt_down": Ci}, {"gap_mm": 5.08}, {"shunt_up": Ri}, {"gap_mm": 2.54}, {"to": f"U6.{pl}"}])
    chain(f"U6.{out}", [{"gap_mm": 2.54}, {"shunt_down": Rf}, {"gap_mm": 2.54}, {"series": Ro}, {"gap_mm": 2.54}, {"shunt_down": Co}, {"label": True}])
    chain(f"U6.{mi}", [{"gap_mm": 2.54}, {"branch": [[{"gap_mm": 2.54}, {"shunt_down": Rg}], [{"to": f"{Rf}.2", "corner": "vh"}]]}])
place("J6", "U6#u1", "left", 50.8, "pin:U6.3=J6.1", mirror="y")
for n in (1, 2, 3, 4):
    lab(f"J6.{n}")
place("U7", "U6#u2", "right", 38.1)
place("C41", "U7", "right", 25.4)
place("R50", "U7", "above", 10.16)
place("R51", "R50", "right", 5.08)
place("R52", "R51", "right", 5.08)
place("R22", "R52", "right", 5.08)
lab("U7.9"); lab("U7.10"); lab("U7.2")

s['board']['size_mm'] = [90, 70]
s['board']['origin_mm'] = [100, 50]
s['draw'] = D
json.dump(s, open('daq_node.spec.json', 'w'), indent=1)
refs = {p['ref'] for p in s['parts']}
import re
mentioned = set()
for e in D:
    for v in json.dumps(e).split('"'):
        m = re.match(r'^([A-Z]+\d+)(#u\d)?(\.\w+)?$', v)
        if m: mentioned.add(m.group(1))
print(len(D), 'entries; unmentioned:', sorted(refs - mentioned))
