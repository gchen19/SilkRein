"""Generate daq_node.spec.json (layout-bearing) from the pristine spec.
Arm E: every schematic position is a `place` or a chain step written here."""
import json, copy, sys
src = json.load(open(sys.argv[1]))
s = copy.deepcopy(src)

# --- multi-unit expansion of U6 (MCP6004: 4 gates + power unit) ---
parts = []
for p in s["parts"]:
    if p["ref"] == "U6":
        for u in range(1, 6):
            q = dict(p); q["unit"] = u; parts.append(q)
    else:
        parts.append(p)
s["parts"] = parts

D = []
def place(ref, rel, side, gap=None, align=None, rotation=None, mirror=None):
    e = {"place": ref, "relative_to": rel, "side": side, "override": True}
    if gap is not None: e["gap_mm"] = gap
    if align: e["align"] = "pin:" + align
    if rotation is not None: e["rotation"] = rotation
    if mirror: e["mirror"] = mirror
    D.append(e)

# ================= MCU core =================
# QSPI flash left of U1, mirrored so its pins face U1: CS..IO3 land row-for-row
# on SS..SD3 -> six straight wires.
place("U2", "U1", "left", 33.02, "U1.56=U2.1", mirror="y")
# QSPI_SS pull-up (vertical, between U2 and U1 above the bus)
place("R7", "U2", "above", 5.08, "U2.1=R7.2")
# BOOTSEL: R6 + SW1 above-left of the flash
place("R6", "R7", "left", 12.7, "R7.1=R6.1")
place("SW1", "R6", "above", 2.54, "R6.1=SW1.1", rotation=90)
# Crystal: XOUT -> R1 -> XTAL_R node (C2 down) -> Y1 ; Y1.1/C1 = XIN
place("R1", "U1", "left", 5.08, "U1.21=R1.1", rotation=270)
place("C2", "R1", "left", 2.54, "R1.2=C2.1")
place("Y1", "C2", "left", 2.54, "C2.1=Y1.3")
place("C1", "Y1", "left", 2.54, "Y1.1=C1.1")
# SWD header below the crystal group
place("J2", "Y1", "below", 15.24, mirror="y")
# RUN: pull-up R8 + button SW2 on the RUN row, left of U1
place("R8", "U1", "left", 7.62, "U1.26=R8.2")
place("SW2", "R8", "left", 2.54, "R8.2=SW2.1", rotation=0, mirror="y")
# decoupling row above U1 (+3V3 bank then +1V1 bank)
place("C5", "U1", "above", 12.7, "U1.1=C5.1")
prev = "C5"
for c in ["C17", "C16", "C15", "C14"]:
    place(c, prev, "left", 6.35, f"{prev}.1={c}.1"); prev = c
prev = "C5"
for c in ["C6", "C7", "C8", "C9", "C10", "C11", "C12", "C13"]:
    place(c, prev, "right", 6.35, f"{prev}.1={c}.1"); prev = c
# GPIO headers right of U1: J3 pin n on the GPIO(n-1) row -> 16 straight wires
place("J3", "U1", "right", 40.64, "U1.2=J3.1")
place("J4", "J3", "below", 15.24)
# status LED on GPIO25
place("R9", "U1", "right", 7.62, "U1.37=R9.1", rotation=90)
place("D1", "R9", "right", 2.54, "R9.2=D1.2", mirror="y")

# ================= USB =================
place("J1", "U2", "left", 106.68)
place("U4", "J1", "right", 45.72, "J1.A6=U4.1", mirror="x")
place("R4", "U4", "right", 25.4, "U4.6=R4.2", rotation=270)
place("R5", "U4", "right", 25.4, "U4.4=R5.2", rotation=270)
place("R3", "J1", "right", 7.62, "J1.B5=R3.1", rotation=90)
place("R2", "J1", "right", 25.4, "J1.A5=R2.1", rotation=90)
place("D3", "J1", "right", 5.08, "J1.A4=D3.2", mirror="y")

# ================= Power =================
place("U5", "C5", "above", 25.4)
place("J5", "U5", "left", 33.02, "U5.2=J5.1", mirror="y")
place("C23", "U5", "left", 2.54, "U5.6=C23.1")
place("C21", "U5", "left", 12.7, "U5.2=C21.1")
place("C20", "C21", "left", 6.35, "C21.1=C20.1")
place("C22", "U5", "right", 2.54, "U5.7=C22.1", rotation=90)
place("L1", "U5", "right", 17.78, "U5.8=L1.1", rotation=90)
place("C24", "L1", "right", 7.62, "L1.2=C24.1")
place("C25", "C24", "right", 6.35, "C24.1=C25.1")
place("R20", "L1", "below", 5.08, "L1.2=R20.1")
place("R21", "R20", "below", 2.54, "R20.2=R21.1")
place("R22", "U5", "right", 2.54, "U5.4=R22.2", rotation=270)
place("U3", "C25", "right", 22.86, "C25.1=U3.3")
place("C3", "U3", "left", 6.35, "U3.3=C3.1")
place("C4", "U3", "right", 7.62, "U3.2=C4.1")
place("R10", "C4", "right", 15.24, "C4.1=R10.1")
place("D2", "R10", "below", 2.54, "R10.2=D2.2", rotation=90)

# ================= Analog front end =================
place("U6#u1", "U1", "below", 38.1)
place("U6#u2", "U6#u1", "below", 33.02)
place("U6#u3", "U6#u2", "below", 33.02)
place("U6#u4", "U6#u3", "below", 33.02)
CH = [  # host, +, -, out, clamp, Rin, Cf, Rfb, Rg, Rout, Cadc
    ("U6#u1", 3, 2, 1, "D4", "R30", "C30", "R31", "R32", "R33", "C31"),
    ("U6#u2", 5, 6, 7, "D5", "R34", "C32", "R35", "R36", "R37", "C33"),
    ("U6#u3", 10, 9, 8, "D6", "R38", "C34", "R39", "R40", "R41", "C35"),
    ("U6#u4", 12, 13, 14, "D7", "R42", "C36", "R43", "R44", "R45", "C37"),
]
for h, pp, pm, po, d, rin, cf, rfb, rg, rout, cadc in CH:
    place(d, h, "left", 10.16, f"U6.{pp}={d}.3")
    place(rin, d, "left", 5.08, f"{d}.3={rin}.2", rotation=90)
    place(cf, d, "below", 2.54, f"{d}.3={cf}.1")
    place(rfb, h, "below", 5.08, rotation=270)
    place(rg, rfb, "below", 2.54, f"{rfb}.2={rg}.1")
    place(rout, h, "right", 5.08, f"U6.{po}={rout}.1", rotation=90)
    place(cadc, rout, "right", 2.54, f"{rout}.2={cadc}.1")
place("J6", "R30", "left", 15.24, "R30.1=J6.1", mirror="y")
place("U7", "U6#u2", "right", 35.56)
place("R52", "U7", "right", 7.62, "U7.2=R52.2")
place("R51", "U7", "right", 17.78, "U7.10=R51.2")
place("R50", "U7", "right", 27.94, "U7.9=R50.2")
place("C41", "U7", "right", 38.1, "U7.8=C41.1")
place("U6#u5", "U7", "below", 15.24)
place("C40", "U6#u5", "right", 5.08, "U6.4=C40.1")

s["draw"] = D
board = s.setdefault("board", {})
board["size_mm"] = [100, 62]
json.dump(s, open(sys.argv[2], "w"), indent=1)
placed = {e["place"] for e in D}
allrefs = {p["ref"] if p["ref"] != "U6" else f"U6#u{p['unit']}" for p in parts}
print("entries", len(D), "unplaced:", sorted(allrefs - placed - {"U1"}))
