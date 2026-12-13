"""Arm E schematic layout: writes spec['draw'] into daq_node.spec.json."""
import json
D = []
def place(ref, rel, side, gap=12.7, **kw):
    e = {"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, "override": True}; e.update(kw); D.append(e)
def chain(anchor, steps, **kw):
    e = {"anchor": anchor, "chain": steps, "override": True}; e.update(kw); D.append(e)

# ---- MCU core + GPIO connectors (straight GPIO wires) ----
place("J3", "U1", "right", 12.7, align="pin:U1.2=J3.1")
place("J4", "J3", "below", 30.48)
# ---- QSPI flash: mirrored so its pins face U1, six straight wires ----
place("U2", "U1", "left", 25.4, align="pin:U1.56=U2.1", mirror="y")
place("R7", "U2", "left", 7.62)
place("R6", "R7", "below", 2.54)
place("SW1", "R6", "left", 5.08)
# ---- USB data series resistors off U1, labelled to the connector ----
chain("U1.47", [{"series": "R4", "gap_mm": 2.54}, {"label": True}])
chain("U1.46", [{"series": "R5", "gap_mm": 2.54}, {"label": True}])
# ---- USB-C connector cluster (upper left) ----
place("J1", "U2", "above", 30.48)
chain("J1.A5", [{"series": "R2", "gap_mm": 17.78}, {"gap_mm": 2.54}, {"label": True}])
chain("J1.B5", [{"series": "R3", "gap_mm": 7.62}, {"gap_mm": 2.54}, {"label": True}])
chain("J1.A4", [{"series": "D3", "gap_mm": 30.48}, {"gap_mm": 2.54}, {"label": True}])
place("U4", "J1", "left", 10.16)
# ---- buck converter (top) ----
place("U5", "J1", "above", 22.86)
place("J5", "U5", "left", 22.86, align="pin:U5.2=J5.1", mirror="y")
chain("U5.2", [{"gap_mm": 2.54}, {"branch": [
    [{"gap_mm": 7.62}, {"shunt_down": "C21"}, {"gap_mm": 5.08}, {"shunt_down": "C20"},
     {"gap_mm": 2.54}, {"to": "J5.1"}],
    [{"to": "U5.3"}]]}])
chain("U5.6", [{"gap_mm": 2.54}, {"shunt_down": "C23"}])
place("L1", "U5", "right", 7.62, align="pin:U5.8=L1.1", rotation=90)
place("C22", "U5", "above", 2.54, rotation=90)
chain("U5.5", [{"gap_mm": 22.86}, {"branch": [[{"shunt_down": "R21"}], [{"shunt_up": "R20"}]]}])
chain("U5.4", [{"gap_mm": 5.08}, {"shunt_down": "R22"}, {"gap_mm": 2.54}, {"label": True}])
place("C24", "L1", "right", 22.86)
place("C25", "C24", "right", 2.54)
# ---- LDO + power LED ----
place("U3", "C25", "right", 25.4)
chain("U3.3", [{"gap_mm": 5.08}, {"shunt_down": "C3"}, {"gap_mm": 2.54}, {"label": True}])
chain("U3.2", [{"gap_mm": 5.08}, {"shunt_down": "C4"}, {"gap_mm": 2.54}, {"label": True}])
place("R10", "U3", "right", 20.32)
place("D2", "R10", "below", 2.54, rotation=270)
# ---- RUN / SWD / crystal / status LED ----
chain("U1.26", [{"gap_mm": 7.62}, {"shunt_up": "R8"}])
place("SW2", "U1", "left", 20.32, align="pin:U1.26=SW2.1", mirror="y")
place("J2", "U1", "below", 12.7)
place("Y1", "U1", "left", 22.86, align="pin:U1.21=Y1.3")
place("C1", "Y1", "left", 2.54, align="pin:Y1.1=C1.1")
chain("U1.21", [{"series": "R1", "gap_mm": 2.54}, {"gap_mm": 7.62}, {"shunt_down": "C2"}, {"gap_mm": 2.54}, {"to": "Y1.3"}])
place("R9", "J2", "right", 10.16)
place("D1", "R9", "right", 5.08, rotation=90)
# ---- U1 decoupling row above the chip ----
place("C5", "U1", "above", 15.24, align="pin:U1.48=C5.1")
prev = "C5"
for c in ["C6", "C7", "C8", "C9", "C10", "C14", "C15", "C16", "C17"]:
    place(c, prev, "right", 2.54); prev = c
place("C11", "C17", "right", 7.62)
place("C12", "C11", "right", 2.54)
place("C13", "C12", "right", 2.54)
# ---- analog front end: 4 stacked channels below the MCU ----
place("U6#u1", "U1", "below", 30.48)
place("U6#u2", "U6#u1", "below", 20.32)
place("U6#u3", "U6#u2", "below", 20.32)
place("U6#u4", "U6#u3", "below", 20.32)
place("U6#u5", "U6#u1", "right", 50.8)
place("C40", "U6#u5", "right", 5.08)
place("J6", "U6#u2", "left", 45.72, mirror="y")
CH = [  # +in, -in, out, Rser, Cflt, Dclamp, Rfb, Rgnd, Rout, Cout
    ("3", "2", "1", "R30", "C30", "D4", "R31", "R32", "R33", "C31"),
    ("5", "6", "7", "R34", "C32", "D5", "R35", "R36", "R37", "C33"),
    ("10", "9", "8", "R38", "C34", "D6", "R39", "R40", "R41", "C35"),
    ("12", "13", "14", "R42", "C36", "D7", "R43", "R44", "R45", "C37"),
]
for pin_p, pin_n, pin_o, rs, cf, dc, rfb, rg, ro, co in CH:
    chain(f"U6.{pin_o}", [{"gap_mm": 2.54}, {"branch": [
        [{"series": ro, "gap_mm": 2.54}, {"gap_mm": 2.54}, {"shunt_down": co}, {"gap_mm": 2.54}, {"label": True}],
        [{"shunt_down": rfb}]]}])
    chain(f"U6.{pin_n}", [{"gap_mm": 2.54}, {"shunt_down": rg}])
    chain(f"U6.{pin_p}", [{"gap_mm": 10.16}, {"shunt_down": cf}, {"gap_mm": 5.08}, {"series": rs}, {"label": True}])
    place(dc, cf, "above", 5.08, rotation=180)
# ---- ADC ----
place("U7", "U6#u2", "right", 45.72)
place("C41", "U7", "left", 7.62)
place("R50", "U7", "right", 10.16)
place("R51", "R50", "right", 2.54)
place("R52", "R51", "right", 2.54)

if __name__ == "__main__":
    s = json.load(open("daq_node.spec.json"))
    s["draw"] = D
    json.dump(s, open("daq_node.spec.json", "w"), indent=1)
    refs = {p["ref"] for p in s["parts"]}
    touched = set()
    for e in D:
        if "place" in e: touched.add(e["place"].split("#")[0])
        def walk(steps):
            for st in steps:
                for k in ("series", "shunt_down", "shunt_up"):
                    if k in st: touched.add(st[k])
                if "branch" in st:
                    for b in st["branch"]: walk(b)
        if "chain" in e: walk(e["chain"]); touched.add(e["anchor"].split(".")[0])
    print(len(D), "entries; untouched:", sorted(refs - touched))
