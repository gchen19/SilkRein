"""Generate afe4ch.spec.json (arm E): the original parts/nets + my schematic layout (draw) + board size.
All layout numbers here are my decisions; the tool only does the mechanics."""
import json, sys
SRC = "../../../specs/afe4ch.spec.json"
spec = json.load(open(SRC))

# --- multi-unit expansion of U1 (same ref, one entry per unit) -------------
parts = []
for p in spec["parts"]:
    if p["ref"] == "U1":
        for u in (1, 2, 3, 4, 5):
            q = dict(p); q["unit"] = u; parts.append(q)
    else:
        parts.append(p)
spec["parts"] = parts

PITCH_GAP = 25.4          # ink-box gap between stacked op-amp units (row pitch 35.56)
# channel table: unit, +pin, -pin, out, Rin, Cin, Dclamp, Rf, Rg, Rout, Cout, J1 pin, U2 pin
CH = [
 (1, 3, 2, 1,  "R1",  "C1", "D2", "R2",  "R3",  "R4",  "C2", 1, 4),
 (2, 5, 6, 7,  "R5",  "C3", "D3", "R6",  "R7",  "R8",  "C4", 2, 5),
 (3, 10, 9, 8, "R9",  "C5", "D4", "R10", "R11", "R12", "C6", 3, 6),
 (4, 12, 13, 14, "R13", "C7", "D5", "R14", "R15", "R16", "C8", 4, 7),
]
IN_KNEE = {1: 5.08, 2: None, 3: 10.16, 4: 15.24}    # gap after Rin before the vertical leg to J1
OUT_KNEE = {1: 15.24, 2: None, 3: 10.16, 4: 15.24}   # gap after Cout before the vertical leg to U2
draw = []
CAP = "nocap" not in sys.argv
STUB = "stub" in sys.argv
CHCAP = "nochcap" not in sys.argv
# op-amp column
draw.append({"place": "U1#u2", "relative_to": "J1", "side": "right", "gap_mm": 55.88,
             "align": "pin:J1.2=U1.5"})
draw.append({"place": "U1#u1", "relative_to": "U1#u2", "side": "above", "gap_mm": PITCH_GAP})
for u in (3, 4):
    draw.append({"place": f"U1#u{u}", "relative_to": f"U1#u{u-1}", "side": "below", "gap_mm": PITCH_GAP})
# connectors / ADC
draw.append({"place": "J1", "relative_to": "sheet", "side": "left", "mirror": "y"})
draw.append({"place": "U2", "relative_to": "U1#u2", "side": "right", "gap_mm": 40.64,
             "align": "pin:U1.7=U2.5"})
draw.append({"place": "J2", "relative_to": "U2", "side": "right", "gap_mm": 40.64,
             "align": "pin:U2.10=J2.4", "mirror": "x"})
for (u, pp, pn, po, rin, cin, dcl, rf, rg, ro, co, jp, up) in CH:
    draw.append({"place": dcl, "relative_to": f"U1#u{u}", "side": "above", "gap_mm": 2.54,
                 "align": f"pin:U1.{pp}={dcl}.3"})
    draw.append({"place": rf, "relative_to": f"U1#u{u}", "side": "below", "gap_mm": 5.08, "rotation": 270})
    # input leg: clamp tap at the pin, then Cin shunt, Rin series, staircase to J1
    leg = [{"gap_mm": 22.86}, {"shunt_down": cin}, {"series": rin, "gap_mm": 5.08}]
    if IN_KNEE[u]: leg.append({"gap_mm": IN_KNEE[u]})
    leg.append({"to": f"J1.{jp}", "corner": "vh"})
    draw.append({"anchor": f"U1.{pp}", "override": True, "captions": CHCAP,
                 "chain": [{"branch": [leg, [{"to": f"{dcl}.3"}]]}]})
    # feedback: node 2.54 left of the - pin; Rf below the amp, Rg to ground further left
    draw.append({"anchor": f"U1.{pn}", "override": True, "captions": CHCAP,
                 "chain": [{"gap_mm": 2.54},
                           {"branch": [[{"gap_mm": 5.08}, {"shunt_down": rg}],
                                       [{"to": f"{rf}.2", "corner": "vh"}]]}]})
    # output: feedback tap, Rout series, Cout shunt, staircase to the ADC
    out = [{"series": ro, "gap_mm": 5.08}, {"gap_mm": 5.08}, {"shunt_down": co}]
    if OUT_KNEE[u]: out.append({"gap_mm": OUT_KNEE[u]})
    out.append({"to": f"U2.{up}", "corner": "vh"})
    draw.append({"anchor": f"U1.{po}", "override": True, "captions": CHCAP,
                 "chain": [{"gap_mm": 2.54},
                           {"branch": [out, [{"to": f"{rf}.1", "corner": "vh"}]]}]})
# I2C / ALERT pull-ups + host connector
draw.append({"anchor": "U2.2", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 5.08}, {"shunt_up": "R20", "drop_mm": 7.62}, {"gap_mm": 30.48},
                       {"to": "J2.5", "corner": "vh"}]})
draw.append({"anchor": "U2.10", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 12.7}, {"shunt_up": "R19", "drop_mm": 12.7}, {"to": "J2.4"}]})
draw.append({"anchor": "U2.9", "override": True, "captions": CAP,
             "chain": [{"gap_mm": 20.32}, {"shunt_up": "R18", "drop_mm": 15.24}, {"to": "J2.3"}]})
C11J2 = "c11u3" not in sys.argv
if C11J2:
    draw.append({"anchor": "J2.1", "override": True, "captions": CAP, "chain": [{"gap_mm": 12.7}, {"shunt_down": "C11", "drop_mm": 8.89}]})
# 3V3 LDO + power LED above the host connector; U1 supply unit + decouplers below the ADC
draw.append({"place": "U3", "relative_to": "J2", "side": "above", "gap_mm": 44.45, "align": "pin:J2.1=U3.3"})
if not C11J2: draw.append({"anchor": "U3.3", "override": True, "captions": CAP, "chain": [{"gap_mm": 5.08}, {"shunt_down": "C11"}]})
draw.append({"anchor": "U3.2", "override": True,
             "captions": CAP, "chain": [{"gap_mm": 10.16}, {"shunt_down": "C12"}, {"series": "R17", "gap_mm": 12.7},
                       {"series": "D1", "gap_mm": 5.08}]})
draw.append({"place": "U1#u5", "relative_to": "U2", "side": "below", "gap_mm": 20.32})
draw.append({"place": "C9", "relative_to": "U1#u5", "side": "right", "gap_mm": 22.86})
draw.append({"place": "C10", "relative_to": "C9", "side": "right", "gap_mm": 20.32})
spec["draw"] = draw
spec["board"]["size_mm"] = [75.5, 27.5]
spec["board"]["origin_mm"] = [100.0, 80.0]
TITLE = "4-channel analog front end: RC filter + BAT54S clamp -> x2 gain -> anti-alias RC -> ADS1115"
for p in spec["parts"]: p["subsystem"] = TITLE
if "subsys" in sys.argv:
    sub = {}
    for i, c in enumerate(CH, 1):
        for r in (c[4], c[5], c[6], c[7], c[8], c[9], c[10]): sub[r] = f"CH{i}: RC filter, rail clamp, x2 gain, anti-alias"
    for r in ("U2", "R18", "R19", "R20", "J2", "C10"): sub[r] = "ADC + host I2C"
    for r in ("U3", "C11", "C12", "R17", "D1", "C9"): sub[r] = "Power: 5V in, 3V3 LDO"
    for p in spec["parts"]:
        if p["ref"] == "U1":
            p["subsystem"] = "Power: 5V in, 3V3 LDO" if p["unit"] == 5 else f"CH{p['unit']}: RC filter, rail clamp, x2 gain, anti-alias"
        elif p["ref"] in sub: p["subsystem"] = sub[p["ref"]]
if len(sys.argv) > 1 and sys.argv[1] == "nodraw": spec.pop("draw")
json.dump(spec, open("afe4ch.spec.json", "w"), indent=1)
print("parts", len(spec["parts"]), "draw", len(spec.get("draw", [])))
# every place entry overrides the recognizers (the layout is mine)
if "draw" in spec:
    for e in spec["draw"]:
        if "place" in e: e["override"] = True
    json.dump(spec, open("afe4ch.spec.json", "w"), indent=1)
