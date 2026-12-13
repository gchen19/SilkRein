"""Arm E — build the spec copy with the agent-decided schematic layout (``draw``)
and the board outline. Parts/nets are copied verbatim from the given spec.

Sheet frame (screen, y down): U1 (RP2040) is the hub. J3 right of U1 with
GPIO0 level with J3.1; J4 below J3 (mirrored, labelled). U2 flash left,
mirrored, QSPI rows level. USB-C far left with ESD + CC pull-downs. Crystal
chain on XOUT/XIN. Bypass bank in a row above U1, buck above the bank's left
end, LEDs under U1. Analog: four op-amp bodies stacked right of J3, filters
chained off each + pin, output RC chained to the ADC with ``to``.
"""
import json, sys

SRC = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/daq_node.spec.json"

def place(ref, rel, side, gap, **kw):
    e = {"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, "override": True}
    e.update(kw)
    return e

def chain(anchor, steps, **kw):
    e = {"anchor": anchor, "chain": steps, "override": True}
    e.update(kw)
    return e

def gap(g): return {"gap_mm": g}
def series(r, g=None): return {"series": r} if g is None else {"series": r, "gap_mm": g}
def sd(r): return {"shunt_down": r}
def su(r): return {"shunt_up": r}
LABEL = {"label": True}
def to(pin, **kw):
    e = {"to": pin}; e.update(kw); return e

def stub_label(pin, g=2.54):
    return chain(pin, [gap(g), LABEL])

draw = []
# ---- MCU neighbourhood -----------------------------------------------------
draw += [
    place("J3", "U1", "right", 22.86, align="pin:U1.2=J3.1"),
    place("J4", "J3", "below", 3.81, mirror="y"),
    place("U2", "U1", "left", 22.86, align="pin:U1.56=U2.1", mirror="y"),
    # RUN: pull-up, then a label (J4.14 / SW2 are labelled)
    chain("U1.26", [gap(5.08), su("R8"), gap(5.08), LABEL]),
    # crystal: Y1 mirrored so pin 1 (XIN) faces U1; XIN run with C1, XOUT -> R1 -> C2 -> Y1.3
    place("Y1", "U1", "left", 15.24, align="pin:U1.20=Y1.1", mirror="y"),
    chain("U1.20", [gap(12.7), sd("C1"), gap(1.27), to("Y1.1")]),
    chain("U1.21", [gap(2.54), series("R1"), gap(12.7), sd("C2"), to("Y1.3")]),
    stub_label("U1.46", 1.27), stub_label("U1.47", 1.27),   # USB_DM / USB_DP
    stub_label("U1.24", 1.27), stub_label("U1.25", 1.27),   # SWCLK / SWDIO
    stub_label("U1.56", 2.54),                              # QSPI_SS (R6/R7 live in the button cluster)
]
# QSPI data/clock: straight wires into the mirrored flash
for u1pin, u2pin in (("52", "6"), ("53", "5"), ("55", "2"), ("54", "3"), ("51", "7")):
    draw.append(chain(f"U1.{u1pin}", [gap(2.54), to(f"U2.{u2pin}")]))
# GPIO_A: labelled at both ends (J3 pins get per-pin labels), like J4 — the
# promoted global labels on 2.54 mm-pitch wires came out vertical across neighbours
for u1pin in ("2","3","4","5","8","9","11","12","13","14","15","16","17","18"):
    draw.append(stub_label(f"U1.{u1pin}"))
# right-side labels: I2C, ALERT, PWR_GOOD, LED, and the J4 GPIOs
for pin in ("6", "7", "34", "35", "37", "27", "28", "29", "30", "31", "32", "36", "38", "39", "40", "41"):
    draw.append(stub_label(f"U1.{pin}"))
# buttons + BOOTSEL resistor cluster (top-left of U1)
draw += [
    place("SW2", "U2", "above", 5.08),
    place("SW1", "SW2", "left", 7.62),
    place("R6", "SW1", "below", 2.54),
    place("R7", "R6", "right", 2.54),
    chain("SW1.1", [gap(2.54), LABEL]), chain("SW1.2", [gap(2.54), LABEL]),
    chain("SW2.1", [gap(2.54), LABEL]), chain("SW2.2", [gap(2.54), LABEL]),
]
# LEDs under U1
draw += [
    place("D1", "U1", "below", 7.62),
    chain("D1.2", [series("R9", 5.08), gap(2.54), LABEL]),
    place("D2", "D1", "below", 5.08),
    chain("D2.2", [series("R10", 5.08), LABEL]),
]
# ---- bypass bank above U1 ---------------------------------------------------
bank_left = ["C10", "C9", "C8", "C7", "C6", "C5"]
bank_right = ["C15", "C16", "C17", "C11", "C12", "C13"]
draw.append(place("C14", "U1", "above", 10.16))
prev = "C14"
for c in bank_left:
    draw.append(place(c, prev, "left", 3.81)); prev = c
prev = "C14"
for c in bank_right:
    draw.append(place(c, prev, "right", 3.81)); prev = c
# ---- LDO at the bank's right end: +5V -> C3 -> U3 -> C4 -> +3V3
draw += [
    place("U3", "C13", "right", 20.32),
    chain("U3.3", [gap(5.08), sd("C3"), gap(2.54), LABEL]),
    chain("U3.2", [gap(5.08), sd("C4"), gap(2.54), LABEL]),
]
# ---- buck above the bank's left end ----------------------------------------
draw += [
    place("U5", "C5", "above", 12.7),
    place("J5", "U5", "left", 40.64, mirror="y"),
    chain("U5.2", [gap(15.24), sd("C20"), gap(7.62), sd("C21"), gap(5.08), LABEL]),
    chain("U5.6", [gap(2.54), sd("C23")]),
    chain("U5.8", [gap(5.08), su("C22"), gap(5.08), series("L1"), gap(5.08), sd("C24"),
                   gap(5.08), sd("C25"), gap(5.08), LABEL]),
    stub_label("U5.5"), stub_label("U5.4"),
    place("R20", "C25", "right", 10.16),
    place("R21", "R20", "below", 2.54),
    place("R22", "R21", "right", 5.08),
]
# ---- USB-C far left ---------------------------------------------------------
draw += [
    place("J1", "U1", "left", 106.68),
    place("U4", "J1", "right", 25.4, align="pin:J1.A6=U4.1"),
    place("D3", "U4", "above", 7.62, rotation=270),
    chain("U4.6", [gap(5.08), series("R4"), gap(2.54), LABEL]),
    chain("U4.4", [gap(5.08), series("R5"), gap(2.54), LABEL]),
    chain("J1.A5", [gap(12.7), series("R2"), LABEL]),
    chain("J1.B5", [gap(2.54), series("R3"), LABEL]),
    stub_label("J1.A4"),
    place("J2", "J1", "below", 12.7, mirror="y"),
]
# ---- analog front end right of J3 -----------------------------------------
draw += [
    place("U6#u1", "J3", "right", 60.96),
    place("U6#u2", "U6#u1", "below", 17.78),
    place("U6#u3", "U6#u2", "below", 17.78),
    place("U6#u4", "U6#u3", "below", 17.78),
    place("U7", "U6#u2", "right", 38.1, align="pin:U6.7=U7.5"),
    place("J6", "U6#u1", "left", 45.72, mirror="y"),
    place("C41", "U7", "above", 7.62),
    place("R50", "C41", "right", 5.08),
    place("R51", "R50", "right", 2.54),
    place("R52", "R51", "right", 2.54),
    place("U6#u5", "U7", "below", 12.7),
    place("C40", "U6#u5", "right", 5.08),
    stub_label("U7.10"), stub_label("U7.9"), stub_label("U7.2"),
]
CH = [  # (+pin, out pin, Rin, Cf, D, Rfb, Rg, Rout, Cout, ADC pin, end gap)
    ("U6.3",  "U6.1",  "R30", "C30", "D4", "R31", "R32", "R33", "C31", "U7.4", 7.62),
    ("U6.5",  "U6.7",  "R34", "C32", "D5", "R35", "R36", "R37", "C33", "U7.5", 2.54),
    ("U6.10", "U6.8",  "R38", "C34", "D6", "R39", "R40", "R41", "C35", "U7.6", 2.54),
    ("U6.12", "U6.14", "R42", "C36", "D7", "R43", "R44", "R45", "C37", "U7.7", 7.62),
]
for plus, out, rin, cf, d, rfb, rg, rout, cout, adc, g in CH:
    unit = "U6#u" + str(CH.index((plus, out, rin, cf, d, rfb, rg, rout, cout, adc, g)) + 1)
    draw += [
        place(d, unit, "left", 20.32, rotation=90),
        chain(f"{d}.3", [gap(2.54), {"branch": [[gap(5.08), sd(cf), gap(5.08), to(plus)], [su(rin)]]}]),
        chain(out, [gap(7.62), sd(rfb), gap(5.08), series(rout), gap(5.08), sd(cout), gap(g), to(adc)]),
        place(rg, rfb, "below", 2.54),
    ]

def main(out_path):
    spec = json.load(open(SRC))
    spec["board"]["size_mm"] = [76, 52]
    spec["board"]["origin_mm"] = [0, 0]
    spec["draw"] = draw
    # board side only: these decaps go on the back under U1 (iteration 5)
    back = {"C6", "C10", "C11", "C12", "C13", "C15", "C16", "C17"}
    for part in spec["parts"]:
        if part["ref"] in back:
            part["layer"] = "B.Cu"
    json.dump(spec, open(out_path, "w"), indent=1)
    print(f"{len(draw)} draw entries; wrote {out_path}")

if __name__ == "__main__":
    main(sys.argv[1])
