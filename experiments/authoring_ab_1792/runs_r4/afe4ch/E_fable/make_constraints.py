"""Arm E — the agent's BOARD layout: every footprint pinned (x_mm, y_mm = footprint origin, KiCad y-down).
Board 60 x 42 mm, origin (0,0). U1 (SOIC-14) rot 270 => top row pins 7..1 L->R, bottom row 8..14 L->R:
channels A/B above U1 (right/left), C/D below (left/right). U2 (TSSOP-10) rot 270 => AIN0/1 on its
top row (toward A/B), AIN2/3 bottom row (toward C/D), I2C on the right toward J2. LDO + LED bottom-right."""
import json, sys
F = []
def fix(ref, x, y, rot, why=""):
    F.append({"ref": ref, "x_mm": round(x, 3), "y_mm": round(y, 3), "rotation_deg": float(rot), "lock": True, "reason": why})

# connectors + ICs
fix("J1", 3.0, 14.92, 0, "analog input header on the left edge, pin 1 at top")
fix("U1", 24.0, 20.0, 270, "quad op-amp, long axis horizontal; A/B pins on top, C/D on bottom")
fix("U2", 46.0, 20.0, 270, "ADC: analog pins face U1, I2C faces J2")
fix("J2", 57.0, 30.58, 180, "host header on the right edge, pin 1 (+5V) at bottom near the LDO")
fix("U3", 50.0, 37.8, 180, "LDO bottom-right; VI faces J2.1, tab (3V3) faces the board")
# input series resistors next to J1 (one per header pin row)
for ref, y in (("R1", 14.92), ("R5", 17.46), ("R9", 20.0), ("R13", 22.54)):
    fix(ref, 7.5, y, 0, "input series R on its J1 pin row")
# U1 decoupling at V+ (top row centre)
fix("C9", 24.0, 14.2, 90, "U1 decap, pad 1 (+3V3) at V+")
# channel A (top-right) -- pins OUT 27.81 / IN- 26.54 / IN+ 25.27 at y 17.53
fix("C1", 25.27, 9.5, 90);  fix("D2", 28.7, 9.5, 180)
fix("R2", 27.81, 14.2, 90); fix("R3", 30.7, 13.375, 0)
fix("R4", 30.8, 16.9, 0);   fix("C2", 34.4, 16.9, 0)
# channel B (top-left) -- mirror of A about x=24
fix("C3", 22.73, 9.5, 90);  fix("D3", 19.3, 9.5, 0)
fix("R6", 20.19, 14.2, 90); fix("R7", 17.3, 13.375, 180)
fix("R8", 17.2, 16.9, 180); fix("C4", 13.6, 16.9, 180)
# channel C (bottom-left) -- mirror of B about y=20
fix("C5", 22.73, 30.5, 270); fix("D4", 19.3, 30.5, 0)
fix("R10", 20.19, 25.8, 270); fix("R11", 17.3, 26.625, 180)
fix("R12", 17.2, 23.1, 180);  fix("C6", 13.6, 23.1, 180)
# channel D (bottom-right) -- mirror of A about y=20
fix("C7", 25.27, 30.5, 270); fix("D5", 28.7, 30.5, 180)
fix("R14", 27.81, 25.8, 270); fix("R15", 30.7, 26.625, 0)
fix("R16", 30.8, 23.1, 0);    fix("C8", 34.4, 23.1, 0)
# ADC decap + I2C pull-ups (column between U2 and J2)
fix("C10", 46.0, 26.0, 270, "U2 decap, pad 1 (+3V3) toward VDD")
fix("R20", 51.5, 19.4, 270, "ALERT pull-up on the ALERT row")
fix("R19", 51.5, 23.0, 270, "SCL pull-up")
fix("R18", 51.5, 26.6, 270, "SDA pull-up")
# power
fix("C11", 53.5, 30.5, 90, "5V input cap by VI")
fix("C12", 43.2, 37.8, 180, "3V3 output cap by the tab")
fix("D1", 39.4, 37.8, 180, "power LED")
fix("R17", 35.8, 37.8, 0, "LED resistor")
out = sys.argv[1] if len(sys.argv) > 1 else "afe4ch.constraints.json"
json.dump({"version": 1, "fixed": F}, open(out, "w"), indent=1)
print(len(F), "fixed refs ->", out)
