"""Generate afe4ch.spec.json (with my draw layout) from the original spec copy."""
import json, copy
base = json.load(open("afe4ch.spec.orig.json"))
spec = copy.deepcopy(base)

# channel: (unit, pin+, pin-, pinout, Rin, Cin, D, Rf, Rg, Rout, Cout)
CH = [
    (1, 3, 2, 1, "R1", "C1", "D2", "R2", "R3", "R4", "C2"),
    (2, 5, 6, 7, "R5", "C3", "D3", "R6", "R7", "R8", "C4"),
    (3, 10, 9, 8, "R9", "C5", "D4", "R10", "R11", "R12", "C6"),
    (4, 12, 13, 14, "R13", "C7", "D5", "R14", "R15", "R16", "C8"),
]
import os
LBL = os.environ.get("LBL","0")=="1"
CAP = os.environ.get("CAP","1")=="1"
draw = []
# op-amp column
for u in (2, 3, 4):
    draw.append({"place": f"U1#u{u}", "relative_to": f"U1#u{u-1}", "side": "below",
                 "gap_mm": 27.94, "override": True})
for (u, pp, pm, po, rin, cin, d, rf, rg, rout, cout) in CH:
    U = f"U1#u{u}"
    # clamp above the + input, COM straight down onto the + pin column
    draw.append({"place": d, "relative_to": U, "side": "above", "gap_mm": 2.54,
                 "align": f"pin:U1.{pp}={d}.3", "rotation": 0, "override": True})
    # feedback resistor horizontal under the op-amp, pin2 (FB) left, pin1 (AMP) right
    draw.append({"place": rf, "relative_to": U, "side": "below", "gap_mm": 2.54,
                 "rotation": 270, "override": True})
    # + input: tap up to the clamp, then RC filter + series R out to a label
    draw.append({"anchor": f"U1.{pp}", "override": True, "captions": CAP, "chain": [
        {"branch": [
            [{"gap_mm": 15.24}, {"shunt_down": cin}, {"series": rin, "gap_mm": 2.54}, {"label": True}],
            [{"to": f"{d}.3"}],
        ] + ([[{"gap_mm": 7.62}, {"label": True}]] if LBL else [])}]})
    # - input: down to the feedback resistor, ground leg to the left
    draw.append({"anchor": f"{rf}.2", "override": True, "captions": CAP, "chain": [
        {"gap_mm": 6.35},
        {"branch": [
            [{"shunt_down": rg}],
            [{"to": f"U1.{pm}", "corner": "vh"}],
        ]}]})
    # output: feedback back under the op-amp, anti-alias RC out to the ADC label
    draw.append({"anchor": f"U1.{po}", "override": True, "captions": CAP, "chain": [
        {"gap_mm": 2.54},
        {"branch": [
            [{"series": rout, "gap_mm": 5.08}, {"gap_mm": 2.54}, {"shunt_down": cout}, {"gap_mm": 2.54}, {"label": True}],
            [{"to": f"{rf}.1", "corner": "vh"}],
        ] + ([[{"label": True}]] if LBL else [])}]})

# op-amp supply unit + its decap below channel 4
draw.append({"place": "U1#u5", "relative_to": "U2", "side": "below", "gap_mm": 25.4, "override": True})
draw.append({"place": "C9", "relative_to": "U1#u5", "side": "right", "gap_mm": 12.7, "override": True})
# input connector, facing right, left of the column
draw.append({"place": "J1", "relative_to": "U1#u2", "side": "left", "gap_mm": 50.8, "mirror": "y", "align": "pin:U1.6=J1.1", "override": True})
if os.environ.get("J1CH","1")=="1":
    for pin in (1, 2, 3, 4):
        draw.append({"anchor": f"J1.{pin}", "override": True, "chain": [{"gap_mm": 5.08}, {"label": True}]})
# ADC right of the column
draw.append({"place": "U2", "relative_to": "U1#u2", "side": "right", "gap_mm": 38.1, "override": True})
draw.append({"place": "C10", "relative_to": "U2", "side": "above", "gap_mm": 2.54, "align": "pin:U2.4=C10.2", "override": True})
for pin in (2, 10, 9):
    draw.append({"anchor": f"U2.{pin}", "override": True, "chain": [{"gap_mm": 5.08}, {"label": True}]})
# host connector + pull-up bank
draw.append({"place": "J2", "relative_to": "U2", "side": "right", "gap_mm": 30.48, "override": True})
draw.append({"place": "R19", "relative_to": "J2", "side": "above", "gap_mm": 12.7, "override": True})
draw.append({"place": "R18", "relative_to": "R19", "side": "left", "gap_mm": 10.16, "override": True})
draw.append({"place": "R20", "relative_to": "R19", "side": "right", "gap_mm": 10.16, "override": True})
# regulator above the ADC
draw.append({"place": "U3", "relative_to": "U2", "side": "above", "gap_mm": 38.1, "override": True})
draw.append({"anchor": "U3.3", "override": True, "chain": [{"gap_mm": 5.08}, {"shunt_down": "C11"}, {"gap_mm": 2.54}, {"label": True}]})
draw.append({"anchor": "U3.2", "override": True, "chain": [{"gap_mm": 5.08}, {"shunt_down": "C12"}, {"gap_mm": 2.54}, {"label": True}]})
# power LED horizontal, right of the regulator
draw.append({"place": "R17", "relative_to": "U3", "side": "right", "gap_mm": 25.4, "rotation": 0, "override": True})
draw.append({"place": "D1", "relative_to": "R17", "side": "below", "gap_mm": 2.54, "rotation": 90, "align": "pin:R17.2=D1.2", "override": True})

spec["draw"] = draw

spec["board"]["size_mm"] = [76, 32]
json.dump(spec, open("afe4ch.spec.json", "w"), indent=1)
print(len(draw), "draw entries")
