"""My schematic layout, expressed as spec['draw'] entries. Writes rp2040_min.spec.json in place."""
import json
D = []
def place(ref, rel, side, gap=None, align=None, rotation=None, mirror=None):
    e = {"place": ref, "relative_to": rel, "side": side, "override": True}
    if gap is not None: e["gap_mm"] = gap
    if align: e["align"] = align
    if rotation is not None: e["rotation"] = rotation
    if mirror: e["mirror"] = mirror
    D.append(e)
def chain(anchor, steps, **kw):
    e = {"anchor": anchor, "override": True, "chain": steps}; e.update(kw); D.append(e)

# --- MCU-centred skeleton -------------------------------------------------
# flash left of U1, mirrored so its pins face U1; CS row level with QSPI_SS
place("U2", "U1", "left", 45.72, "pin:U1.56=U2.1", mirror="y")
# GPIO0-15 header right of U1, pin 1 level with GPIO0 -> 16 straight wires
place("J3", "U1", "right", 30.48, "pin:U1.2=J3.1")
# GPIO16-29 header further right, top-aligned with J3 (connected by labels)
place("J4", "J3", "right", 25.4, "pin:J3.1=J4.1")
# crystal left of U1 on the XOUT row, right pin (XTAL_R) facing U1
place("Y1", "U1", "left", 22.86, "pin:U1.21=Y1.3")
# SWD header + RUN button below U1
place("J2", "U1", "below", 15.24)
place("SW2", "J2", "right", 12.7, rotation=270)
# power entry column, far left: USB-C, ESD below it, LDO above it
place("J1", "U2", "left", 38.1)
place("U4", "J1", "below", 12.7)
place("U3", "J1", "above", 15.24)
place("R10", "U3", "right", 30.48)
place("D2", "R10", "below", 2.54, "pin:R10.2=D2.2", rotation=90)
# USB series resistors beside the ESD part, named on both sides
place("R4", "U4", "right", 30.48, rotation=270)
place("R5", "R4", "below", 5.08, rotation=270)
# decoupling row above U1: 3V3 caps leftwards from the IOVDD column, 1V1 caps on the VREG/DVDD side
place("C5", "U1", "above", 25.4, "pin:U1.1=C5.1")
prev = "C5"
for c in ["C6", "C7", "C8", "C9", "C10", "C14", "C15", "C16", "C17"]:
    place(c, prev, "left", 7.62); prev = c
place("C11", "C5", "right", 17.78)
place("C12", "C11", "right", 10.16)
place("C13", "C12", "right", 10.16)
# BOOTSEL button right of R6's top
place("SW1", "R6", "right", 2.54, "pin:R6.2=SW1.1")

# --- chains ---------------------------------------------------------------
# QSPI_SS: flash CS -> pull-up R7 -> BOOTSEL series R6 -> U1 SS (all 4 members => drawn)
chain("U2.1", [{"gap_mm": 5.08}, {"shunt_up": "R7"}, {"gap_mm": 7.62}, {"shunt_up": "R6"}, {"to": "U1.56"}])
for f, u in [("U2.6", "U1.52"), ("U2.5", "U1.53"), ("U2.2", "U1.55"), ("U2.3", "U1.54"), ("U2.7", "U1.51")]:
    chain(f, [{"to": u}])
# crystal: XOUT -> R1 -> XTAL_R (C2 shunt) -> Y1.3 ; Y1.1 -> XIN (C1 shunt) -> U1.20
chain("U1.21", [{"gap_mm": 5.08}, {"series": "R1"}, {"gap_mm": 2.54}, {"shunt_down": "C2"}, {"to": "Y1.3"}])
chain("Y1.1", [{"gap_mm": 2.54}, {"shunt_down": "C1"}, {"to": "U1.20"}])
# RUN pull-up, then name the net (SW2 + J4.14 connect by label)
chain("U1.26", [{"gap_mm": 10.16}, {"shunt_up": "R8"}, {"gap_mm": 5.08}, {"label": True}])
# status LED off GPIO25
chain("U1.37", [{"gap_mm": 5.08}, {"series": "R9"}, {"gap_mm": 2.54}, {"series": "D1"}])
# GPIO0..29 by name: a short stub + label on each MCU pin; the header pins (rows aligned
# with the MCU's for J3) get their own labels. (Straight wires were tried first: the
# one-global-label-per-net pass then stood a label vertically across neighbouring wires.)
for pin in [2,3,4,5,6,7,8,9,11,12,13,14,15,16,17,18, 27,28,29,30,31,32,34,35,36,38,39,40,41]:
    chain(f"U1.{pin}", [{"gap_mm": 2.54}, {"label": True}])
# USB-C CC pull-downs, staggered so neither crosses the other's wire
chain("J1.A5", [{"gap_mm": 27.94}, {"shunt_down": "R2"}])
chain("J1.B5", [{"gap_mm": 22.86}, {"shunt_down": "R3"}])
# ESD -> series 27R -> name the MCU side
for r in ("R4", "R5"):
    chain(f"{r}.1", [{"gap_mm": 2.54}, {"label": True}])
    chain(f"{r}.2", [{"gap_mm": 2.54}, {"label": True}])
# SWD by name
chain("U1.24", [{"gap_mm": 2.54}, {"label": True}])
chain("U1.25", [{"gap_mm": 2.54}, {"label": True}])
# header rail pins: explicit stubs so glyphs do not land on neighbouring rows
chain("J3.20", [{"gap_mm": 2.54}, {"label": True}])
chain("J3.18", [{"gap_mm": 17.78}, {"label": True}])
chain("J2.1", [{"gap_mm": 2.54}, {"label": True}])
chain("J2.3", [{"gap_mm": 2.54}, {"label": True}])
chain("J2.2", [{"gap_mm": 15.24}, {"label": True}])
chain("J4.14", [{"gap_mm": 2.54}, {"label": True}])
chain("J4.15", [{"gap_mm": 12.7}, {"label": True}])
chain("J4.16", [{"gap_mm": 12.7}, {"label": True}])
chain("J4.17", [{"gap_mm": 2.54}, {"label": True}])
chain("J4.18", [{"gap_mm": 2.54}, {"label": True}])
# LDO in/out caps
chain("U3.3", [{"gap_mm": 5.08}, {"shunt_down": "C3"}, {"gap_mm": 5.08}, {"label": True}])
chain("U3.2", [{"gap_mm": 5.08}, {"shunt_down": "C4"}, {"gap_mm": 5.08}, {"label": True}])

if __name__ == "__main__":
    s = json.load(open("rp2040_min.spec.json"))
    s["draw"] = D
    json.dump(s, open("rp2040_min.spec.json", "w"), indent=1)
    print(len(D), "draw entries")
