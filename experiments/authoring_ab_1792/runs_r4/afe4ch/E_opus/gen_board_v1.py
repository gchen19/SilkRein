"""Board layout (arm E): every footprint's x/y/rotation is my decision. Writes afe4ch.constraints.json."""
import json, sys
DY = -1.2   # global shift applied to the worked-out coordinates
P = {
 "J1": (3.0, 10.73, 0),      # analog in, left edge; pins 1/2 level with U1 +A / +B rows
 "U1": (22.0, 12.0, 0),
 # channel A (U1 pins 1-3, top-left)
 "R2": (17.2, 8.82, 270), "R3": (15.3, 8.82, 90), "R4": (17.2, 5.6, 90),
 "C1": (12.6, 10.0, 90), "D2": (10.0, 9.8, 270), "R1": (6.6, 10.73, 0),
 # channel B (pins 5-7, bottom-left) = A mirrored about the V+ row
 "R6": (17.2, 15.18, 90), "R7": (15.3, 15.18, 270), "R8": (17.2, 18.4, 270),
 "C3": (12.6, 14.0, 270), "D3": (10.0, 14.2, 90), "R5": (6.6, 13.27, 0),
 "C9": (16.8, 12.0, 180),    # U1 decoupler at V+ (pin 4)
 # channel D (pins 12-14, top-right)
 "R14": (26.8, 8.82, 270), "R15": (28.7, 8.82, 90), "R16": (26.8, 5.6, 90),
 "C7": (31.4, 10.0, 90), "D5": (34.0, 9.8, 270), "R13": (37.4, 10.73, 180),
 # channel C (pins 8-10, bottom-right)
 "R10": (26.8, 15.18, 90), "R11": (28.7, 15.18, 270), "R12": (26.8, 18.4, 270),
 "C5": (31.4, 14.0, 270), "D4": (34.0, 14.2, 90), "R9": (37.4, 13.27, 180),
 # ADC: AIN pins face U1, I2C pins face the host header
 "U2": (45.5, 12.0, 270),
 "C4": (42.0, 9.8, 180), "C2": (45.0, 6.9, 90), "C6": (42.0, 14.2, 180), "C8": (43.3, 17.4, 270),
 "C10": (45.5, 17.6, 270),
 "R20": (50.0, 8.0, 270), "R19": (52.0, 11.3, 0), "R18": (52.0, 16.2, 90),
 "J2": (56.5, 20.16, 180),   # host header, right edge; pin 5 (ALERT) at top
 # 3V3 LDO next to the +5V pin
 "U3": (49.5, 23.5, 90), "C11": (54.4, 25.4, 90), "C12": (44.8, 21.6, 270),
 "R17": (42.6, 24.6, 270), "D1": (39.8, 26.2, 0),
}
if len(sys.argv) > 1: P.update(json.load(open(sys.argv[1])))
OX, OY = 100.0, 80.0   # board.origin_mm
fixed = [{"ref": r, "x_mm": round(x + OX, 3), "y_mm": round(y + DY + OY, 3), "rotation_deg": rot, "lock": True}
         for r, (x, y, rot) in P.items()]
json.dump({"version": 1, "fixed": fixed}, open("afe4ch.constraints.json", "w"), indent=1)
print(len(fixed), "fixed")
