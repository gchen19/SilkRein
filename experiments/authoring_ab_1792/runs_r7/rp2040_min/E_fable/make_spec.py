"""Arm E — agent-authored schematic layout as spec['draw'] (no hand edits to KiCad files)."""
import json, sys
spec = json.load(open("rp2040_min.spec.json"))
spec["board"] = {"layers": 2, "fab_profile": "jlcpcb_2layer", "size_mm": [64, 54], "origin_mm": [0, 0]}
D = []
P = lambda ref, rel, side, gap, **kw: D.append({"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, "override": True, **kw})
C = lambda anchor, chain, **kw: D.append({"anchor": anchor, "chain": chain, "override": True, **kw})
# ---- parts (every multi-pin part placed by hand, relative to U1) ----
P("U2", "U1", "left", 50.8, mirror="y", align="pin:U1.56=U2.1")       # flash: QSPI rows line up -> 6 straight wires
P("Y1", "U1", "left", 20.32, mirror="y", align="pin:U1.20=Y1.1")      # crystal on the XIN row, pin 1 facing U1
P("J3", "U1", "right", 25.4, align="pin:U1.2=J3.1")                   # GPIO0..15 -> 16 straight wires
P("J4", "J3", "below", 10.16)                                         # GPIO16..29 staircase below J3
P("U3", "U1", "above", 20.32, align="pin:U1.48=U3.3")                 # LDO above the MCU, 3V3 bank runs right
P("J2", "U2", "below", 15.24)                                         # SWD header under the flash
P("J1", "J2", "below", 12.7)                                          # USB-C bottom-left
P("U4", "J1", "right", 43.18)                                         # ESD array right of the receptacle
P("R9", "J4", "right", 25.4, rotation=90)    # status LED: GPIO25 label left, D1 to the right
P("R10", "R9", "below", 5.08, rotation=90)    # power LED under it
C("R9.2", [{"series": "D1", "gap_mm": 2.54}]); C("R9.1", [{"gap_mm": 2.54}, {"label": True}])
C("R10.2", [{"series": "D2", "gap_mm": 2.54}])
P("C11", "C17", "right", 12.7); P("C12", "C11", "right", 5.08); P("C13", "C12", "right", 5.08)  # 1V1 caps end the top row
# ---- QSPI bus: SS carries pull-up + BOOTSEL branch, the other five are straight wires ----
C("U1.56", [{"gap_mm": 12.7}, {"shunt_up": "R7"}, {"gap_mm": 25.4},
            {"branch": [[{"to": "U2.1"}],
                        [{"shunt_up": "R6"}]]}])
P("SW1", "R6", "above", 1.27, rotation=90)   # BOOTSEL button standing on R6 (pin 1 at the bottom at rot 90)
for a, b in (("52", "6"), ("53", "5"), ("55", "2"), ("54", "3"), ("51", "7")):
    C(f"U1.{a}", [{"to": f"U2.{b}"}])
# ---- RUN: pull-up, reset button, label to the header ----
C("U1.26", [{"gap_mm": 10.16}, {"shunt_up": "R8"}, {"gap_mm": 10.16}, {"shunt_down": "SW2"},
            {"gap_mm": 5.08}, {"label": True}])
# ---- SWD + GPIO25 leave U1 as labels ----
for p in ("24", "25", "37"):
    C(f"U1.{p}", [{"gap_mm": 2.54}, {"label": True}])
# ---- crystal: XIN wired with C1, XTAL_R side C2 + R1 then XOUT label ----
C("U1.20", [{"gap_mm": 12.7}, {"shunt_down": "C1"}, {"to": "Y1.1"}])
C("Y1.3", [{"gap_mm": 2.54}, {"shunt_down": "C2"}, {"series": "R1", "gap_mm": 2.54}, {"gap_mm": 2.54}, {"label": True}])
# ---- GPIO0..15 straight into J3 ----
for i, p in enumerate((2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17, 18), start=1):
    C(f"U1.{p}", [{"to": f"J3.{i}"}])
# ---- GPIO16..29: labels at the MCU (J4 gets per-pin labels); the v1 staircase drew fine but the
#      one_global_label parity flags landed across its legs, so names are the legible form here ----
for p in (27, 28, 29, 30, 31, 32, 34, 35, 36, 38, 39, 40, 41):
    C(f"U1.{p}", [{"gap_mm": 2.54}, {"label": True}])
# ---- USB: series resistors off the ESD array, labels to the MCU; CC pull-downs off the receptacle ----
C("U4.6", [{"series": "R4", "gap_mm": 17.78}, {"gap_mm": 2.54}, {"label": True}])
C("U4.4", [{"series": "R5", "gap_mm": 40.64}, {"gap_mm": 2.54}, {"label": True}])
C("J1.A5", [{"gap_mm": 22.86}, {"shunt_down": "R2"}])
C("J1.B5", [{"gap_mm": 17.78}, {"shunt_down": "R3"}])
# ---- LDO: input cap + VBUS glyph on the left, 3V3 decoupling bank on the right ----
C("U3.3", [{"gap_mm": 5.08}, {"shunt_down": "C3"}])
bank = [{"gap_mm": 5.08}, {"shunt_down": "C4"}]
for c in ("C5", "C6", "C7", "C8", "C9", "C10", "C14", "C15", "C16", "C17"):
    bank += [{"gap_mm": 7.62}, {"shunt_down": c}]
bank += [{"gap_mm": 2.54}, {"label": True}]
C("U3.2", bank)
spec["draw"] = D
json.dump(spec, open("rp2040_min.spec.json", "w"), indent=1)
print(len(D), "draw entries")
