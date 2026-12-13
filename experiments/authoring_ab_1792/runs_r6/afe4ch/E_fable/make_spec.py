"""Arm E — agent-authored layout. Rewrites afe4ch.spec.json (parts/nets untouched,
U1 expanded per-unit, `board.size_mm` + `draw` added) and writes afe4ch.constraints.json."""
import json, sys, os
D = os.path.dirname(os.path.abspath(__file__))
SRC = "/home/user/SilkRoute/experiments/authoring_ab_1792/specs/afe4ch.spec.json"
spec = json.load(open(SRC))

# --- U1 per-unit form (same ref, one entry per unit; unit 5 = supply pins 4/11)
parts = []
for p in spec["parts"]:
    if p["ref"] == "U1":
        for u in (1, 2, 3, 4, 5):
            parts.append({**p, "unit": u})
    else:
        parts.append(p)
spec["parts"] = parts
spec["board"] = {"layers": 2, "fab_profile": "jlcpcb_2layer", "size_mm": [50, 40], "origin_mm": [0, 0]}

# --- schematic: every part posed. Channel n: unit u, pins (+,-,out), parts
CH = [  # unit, p(+), m(-), o(out), Rin, Cin, D, Rfb, Rg, Rout, Cout
    (1, 3, 2, 1, "R1", "C1", "D2", "R2", "R3", "R4", "C2"),
    (2, 5, 6, 7, "R5", "C3", "D3", "R6", "R7", "R8", "C4"),
    (3, 10, 9, 8, "R9", "C5", "D4", "R10", "R11", "R12", "C6"),
    (4, 12, 13, 14, "R13", "C7", "D5", "R14", "R15", "R16", "C8"),
]
PITCH_GAP = 33.02
draw = []
# unit stack (u1 is the root; everything hangs off it)
for prev, u in ((1, 2), (2, 3), (3, 4)):
    draw.append({"place": f"U1#u{u}", "relative_to": f"U1#u{prev}", "side": "below",
                 "gap_mm": PITCH_GAP, "override": True})
for u, p, m, o, Rin, Cin, Dc, Rfb, Rg, Rout, Cout in CH:
    # clamp diode above the + input, COM pin on the + input's column
    draw.append({"place": Dc, "relative_to": f"U1#u{u}", "side": "above", "gap_mm": 5.08,
                 "align": f"pin:U1.{p}={Dc}.3", "rotation": 0, "override": True})
    # output leg: gap, then {series Rout -> shunt Cout -> label ADCn} and {Rfb hanging down}
    draw.append({"anchor": f"U1.{o}", "override": True, "captions": True, "chain": [
        {"gap_mm": 5.08},
        {"branch": [
            [{"series": Rout, "gap_mm": 5.08}, {"gap_mm": 5.08}, {"shunt_down": Cout}, {"label": True}],
            [{"shunt_down": Rfb}],
        ]}]})
    # feedback leg: gap, then {Rg to GND further left} and {wire back into Rfb.2}
    draw.append({"anchor": f"U1.{m}", "override": True, "captions": True, "chain": [
        {"gap_mm": 5.08},
        {"branch": [
            [{"gap_mm": 5.08}, {"shunt_down": Rg}],
            [{"to": f"{Rfb}.2"}],
        ]}]})
    # input leg: {long run left, Cin to GND, Rin, label AINn_RAW} and {straight up into the clamp COM}
    draw.append({"anchor": f"U1.{p}", "override": True, "captions": True, "chain": [
        {"branch": [
            [{"gap_mm": 15.24}, {"shunt_down": Cin}, {"gap_mm": 5.08},
             {"series": Rin, "gap_mm": 5.08}, {"label": True}],
            [{"to": f"{Dc}.3"}],
        ]}]})
# ADC right of the stack, SDA row level with J2's SDA pin; connectors on the sheet's flanks
draw.append({"place": "U2", "relative_to": "U1#u2", "side": "right", "gap_mm": 45.72,
             "align": "pin:U1.7=U2.8", "rotation": 0, "override": True})
draw.append({"place": "J1", "relative_to": "U1#u2", "side": "left", "gap_mm": 63.5,
             "align": "pin:U1.7=J1.1", "mirror": "y", "override": True})
draw.append({"place": "J2", "relative_to": "U2", "side": "right", "gap_mm": 50.8,
             "align": "pin:U2.9=J2.3", "override": True})
# I2C pull-ups: hang up off each bus line, staggered so no leg crosses another's run
draw.append({"anchor": "U2.2", "override": True, "chain": [{"gap_mm": 2.54}, {"shunt_up": "R20"}, {"label": True}]})
draw.append({"anchor": "U2.10", "override": True, "chain": [{"gap_mm": 12.7}, {"shunt_up": "R19"}, {"label": True}]})
draw.append({"anchor": "U2.9", "override": True, "chain": [{"gap_mm": 22.86}, {"shunt_up": "R18"}, {"label": True}]})
# power block above channel 1: LDO with its caps, LED, op-amp supply unit, decouplers
draw.append({"place": "U3", "relative_to": "U1#u1", "side": "above", "gap_mm": 27.94, "override": True})
draw.append({"anchor": "U3.3", "override": True, "chain": [{"gap_mm": 5.08}, {"shunt_down": "C11"}, {"label": True}]})
draw.append({"anchor": "U3.2", "override": True, "chain": [{"gap_mm": 5.08}, {"shunt_down": "C12"}, {"label": True}]})
draw.append({"place": "D1", "relative_to": "U3", "side": "right", "gap_mm": 30.48, "override": True})
draw.append({"anchor": "D1.2", "override": True, "chain": [{"series": "R17", "gap_mm": 5.08}, {"gap_mm": 2.54}, {"label": True}]})
draw.append({"place": "U1#u5", "relative_to": "D1", "side": "right", "gap_mm": 27.94, "override": True})
draw.append({"place": "C9", "relative_to": "U1#u5", "side": "right", "gap_mm": 22.86, "override": True})
draw.append({"place": "C10", "relative_to": "C9", "side": "right", "gap_mm": 15.24, "override": True})
spec["draw"] = draw
json.dump(spec, open(os.path.join(D, "afe4ch.spec.json"), "w"), indent=1)

# --- board: every footprint fixed. Origin top-left, y down, 50 x 40 mm.
# U1 centre (24.7, 27) rot 0: left pads x=22.225 (pins 1..7 at y 23.19..30.81), right x=27.175 (14..8).
# U2 centre (24.7, 13.5) rot 0 above U1; J1 bottom edge horizontal (pins 1..5 -> +x); J2 right edge.
# Rotation convention (KiCad, CCW positive, y-down): local (px,py) -> (x + px cos + py sin, y - px sin + py cos).
F = {}
def fix(ref, x, y, rot=0):
    F[ref] = {"ref": ref, "x_mm": x, "y_mm": y, "rotation_deg": rot, "lock": True}
fix("U1", 24.7, 27.0, 0)
fix("U2", 24.7, 13.5, 0)
fix("J1", 20.92, 37.0, 90)      # pins at x 20.92 .. 31.08, y 37
fix("J2", 47.0, 5.0, 0)         # pins at x 46.5, y 5.0 .. 15.16
# left bank: column A x=17.9 (0603, pad1 right when rot 180), column B x=13.9
A, B = 17.9, 13.9
fix("R2", A, 20.7, 180); fix("R3", A, 22.8, 180); fix("C1", A, 24.9, 180)      # ch1 (pins 1,2,3)
fix("C9", A, 27.0, 180)                                                        # V+ decoupler at pin 4
fix("C3", A, 29.1, 180); fix("R7", A, 31.2, 180); fix("R6", A, 33.3, 180)      # ch2 (pins 5,6,7)
fix("D2", B, 22.3, 0); fix("R1", B, 25.5, 0)                                   # ch1 input filter, COM faces right
fix("R5", B, 29.5, 0); fix("D3", B, 32.7, 0)                                   # ch2 input filter
# right bank (mirror): column A' x=31.5 (pad1 left when rot 0), column B' x=35.5
Ap, Bp = 31.5, 35.5
fix("R14", Ap, 20.7, 0); fix("R15", Ap, 22.8, 0); fix("C7", Ap, 24.9, 0)      # ch4 (pins 14,13,12)
fix("C5", Ap, 29.1, 0); fix("R11", Ap, 31.2, 0); fix("R10", Ap, 33.3, 0)      # ch3 (pins 10,9,8)
fix("D5", Bp, 22.3, 180); fix("R13", Bp, 25.5, 180)                            # ch4 input filter, COM faces left
fix("R9", Bp, 29.5, 180); fix("D4", Bp, 32.7, 180)                             # ch3 input filter
# anti-alias RCs: ch1/ch4 between U1 and U2 (vertical), ch2/ch3 beside J1 and up the board flanks
fix("R4", 20.2, 17.9, 90); fix("C2", 20.2, 14.3, 90)                           # ch1 -> U2.4
fix("R16", 29.2, 17.9, 90); fix("C8", 29.2, 14.3, 90)                          # ch4 -> U2.7
fix("R8", 13.9, 35.8, 180); fix("C4", 10.0, 35.8, 180)                         # ch2 -> up the left flank to U2.5
fix("R12", 35.5, 35.8, 0); fix("C6", 39.5, 35.8, 0)                            # ch3 -> up the right flank to U2.6
# power corner (top right): LDO pins face J2, tab (VO) left; input cap above, output cap left of tab
fix("U3", 39.5, 7.8, 180)       # VI (42.65,4.7) VO (42.65,7.0) GND (42.65,9.3), tab (36.35,7.0)
fix("C11", 42.0, 2.6, 0)        # +5V left pad, GND right
fix("C12", 32.8, 4.5, 180)      # +3V3 right pad toward the tab, GND left
fix("R17", 39.0, 13.0, 0); fix("D1", 42.7, 13.0, 180)                          # +3V3 -> R17 -> LED -> GND
fix("R20", 29.4, 8.0, 270); fix("R19", 31.5, 8.0, 270); fix("R18", 33.6, 8.0, 270)  # pull-ups: +3V3 top pad, bus bottom
fix("C10", 26.5, 10.0, 0)       # U2 VDD decoupler above U2: +3V3 left pad, GND right
assert len(F) == 42, len(F)
json.dump({"version": 1, "fixed": list(F.values())}, open(os.path.join(D, "afe4ch.constraints.json"), "w"), indent=1)
print("spec parts", len(spec["parts"]), "draw entries", len(draw), "fixed", len(F))
