"""E_fable: MY board floorplan -> afe4ch.constraints.json (every footprint locked).
Coordinates are KiCad board mm (y down), footprint origins; rotation = KiCad footprint rotation (CCW on screen).
Board 50 x 38 mm, origin (0,0). Signal flow: J1 (left edge) -> 4 input-filter blocks around U1 (centre) -> U2 (top centre) ;
J2 (right edge) with the LDO cluster at the top right."""
import json, sys
UX, UY = 26.0, 22.0        # U1 centre
W, H = 50.0, 38.0
fixed = []
def fix(ref, x, y, rot, why):
    fixed.append({"ref": ref, "x_mm": round(x, 3), "y_mm": round(y, 3), "rotation_deg": rot, "lock": True, "reason": why})

fix("U1", UX, UY, 0, "quad op-amp at board centre; gates A/B on the left column, C/D on the right")
fix("U2", UX, UY - 13.0, 0, "ADC above U1, AIN pins on the bottom of both columns facing the op-amp")
fix("C9", UX - 6.1, UY, 180, "U1 decap, pad 1 (+3V3) toward pin 4")
fix("C10", UX + 5.0, UY - 13.0, 0, "U2 decap beside VDD (pin 8)")
fix("R20", UX - 4.7, UY - 16.7, 270, "ALERT pull-up above U2 pin 2")
fix("R19", UX + 2.7, UY - 16.7, 270, "SCL pull-up above U2 pin 10")
fix("R18", UX + 5.0, UY - 16.7, 270, "SDA pull-up above U2 pin 9")
# four channel blocks: (s, v) = (side sign, vertical sign); gate A=(−,−) B=(−,+) C=(+,+) D=(+,−)
CH = {1: (-1, -1, "R1", "C1", "D2", "R2", "R3", "R4", "C2"),
      2: (-1, +1, "R5", "C3", "D3", "R6", "R7", "R8", "C4"),
      3: (+1, +1, "R9", "C5", "D4", "R10", "R11", "R12", "C6"),
      4: (+1, -1, "R13", "C7", "D5", "R14", "R15", "R16", "C8")}
for k, (s, v, rin, cin, d, rfb, rg, raa, caa) in CH.items():
    def at(dx, dy): return (UX + s * dx, UY + v * dy)
    # feedback R beside the out/-in pins; pad 1 (AMP) on the out row (|dy|=3.81), pad 2 on the -in row (2.54)
    rot_fb = 270 if v < 0 else 90
    fix(rfb, *at(6.2, 3.2), rot_fb, f"ch{k} feedback R next to the gate's out/-in pins")
    # gain-set R: pad 1 (FB) toward the gate, pad 2 (GND) outward
    fix(rg, *at(8.8, 4.0), 180 if s < 0 else 0, f"ch{k} gain R, GND pad outward")
    # input filter node is on the +in row (|dy| = 1.27); C_in hangs above/below it, R_in along the row, clamp outboard
    rot_cin = 90 if v < 0 else 270          # pad 1 (signal) on the node side, pad 2 (GND) outward
    fix(cin, *at(11.8, 5.4), rot_cin, f"ch{k} input filter C at the node")
    fix(rin, *at(15.0, 1.27), 0 if s < 0 else 180, f"ch{k} series input R on the +in row, pad 1 (RAW) toward J1 side")
    rot_d = (0 if v < 0 else 0) if s < 0 else 180
    fix(d, *at(15.3, 4.7), rot_d, f"ch{k} BAT54S clamp outboard of the node, COM toward it")
    # anti-alias RC between the gate output and U2: R vertical beside the output row, C outboard of its far pad
    fix(raa, *at(3.0, 6.5), 90 if v < 0 else 270, f"ch{k} anti-alias R, pad 1 (AMP) on the gate side")
    fix(caa, *at(5.8, 7.5), 0 if s < 0 else 180, f"ch{k} anti-alias C, pad 1 (ADC) toward R, GND outward")
# connectors on the edges
fix("J1", 2.5, 17.0, 0, "analog input header on the left edge, pins 1-4 facing the four filter blocks")
fix("J2", 47.5, 4.0, 0, "host header on the right edge, +5V pin at the top next to the LDO")
# LDO cluster top right
fix("U3", 40.5, 6.5, 180, "LDO: VI/VO/GND pins on the right toward J2, tab (VO) to the left")
fix("C11", 43.6, 1.6, 0, "LDO input 10u between J2 +5V and VI")
fix("C12", 34.0, 6.5, 0, "LDO output 10u at the tab")
fix("R17", 33.5, 1.8, 0, "LED series R on the +3V3 side")
fix("D1", 36.8, 1.8, 180, "power LED, anode toward R17")
out = {"version": 1, "fixed": fixed}
json.dump(out, open(sys.argv[1], "w"), indent=1)
print("wrote", sys.argv[1], len(fixed), "locked footprints; board", W, "x", H)
