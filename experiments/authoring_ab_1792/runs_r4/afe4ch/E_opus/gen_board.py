"""Board layout v2 (arm E): every footprint's x/y/rotation is my decision. Writes afe4ch.constraints.json.
v1 (gen_board_v1.py, 59x28) routed clean but the tool's fixed reference/value text positions collided
everywhere; v2 spaces parts on a ~4 mm row grid, passives horizontal, so the fixed text lands in free space."""
import json, sys
BOARD = (75.5, 27.5)
DY = -4.0    # global shift applied to the worked-out coordinates
FB_A, IN_A, MID, IN_B, FB_B = 7.0, 12.0, 15.0, 18.0, 23.0   # rows: feedback A/D, input A/D, U1 centre, input B/C, feedback B/C
P = {
 "J1": (4.3, IN_A, 0),                 # analog in, left edge, pin 1 level with channel-A input row
 "U1": (28.3, MID, 0),
 # channel A (pins 1-3): feedback row above, input row R1 -> D2 -> C1 -> pin 3
 "R2": (22.3, FB_A, 0), "R3": (18.4, FB_A, 180),
 "R1": (9.7, IN_A, 0), "D2": (13.3, IN_A, 0), "C1": (17.6, IN_A, 0),
 "C9": (22.3, MID, 180),               # U1 decoupler on the V+ pin row
 # channel B (pins 5-7): mirror of A about the V+ row
 "R6": (22.3, FB_B, 0), "R7": (18.4, FB_B, 180),
 "R5": (9.7, IN_B, 0), "D3": (13.3, IN_B, 0), "C3": (17.6, IN_B, 0),
 # channel D (pins 12-14): mirror of A about U1
 "R14": (34.3, FB_A, 180), "R15": (38.2, FB_A, 0),
 "C7": (35.3, IN_A, 180), "D5": (39.6, IN_A, 180), "R13": (43.2, IN_A, 180),
 # channel C (pins 8-10)
 "R10": (34.3, FB_B, 180), "R11": (38.2, FB_B, 0),
 "C5": (35.3, IN_B, 180), "D4": (39.6, IN_B, 180), "R9": (43.2, IN_B, 180),
 # anti-alias RC grid in front of the ADC, one row per channel: R then C, all horizontal
 "R4": (49.4, 8.8, 0),   "C2": (53.4, 8.8, 0),
 "R8": (49.4, 12.8, 0),  "C4": (53.4, 12.8, 0),
 "R12": (49.4, 17.2, 0), "C6": (53.4, 17.2, 0),
 "R16": (49.4, 21.2, 0), "C8": (53.4, 21.2, 0),
 # ADC: AIN pins face the RC grid, I2C pins face the host header
 "U2": (60.3, 15.0, 270), "C10": (59.475, 20.3, 180),
 "R20": (65.8, 8.0, 180), "R19": (68.8, 11.27, 0), "R18": (66.5, 16.4, 180),
 "J2": (73.1, 20.16, 180),             # host header, right edge; pin 5 (ALERT) at top, pin 1 (+5V) at bottom
 # 3V3 LDO under the host header (VI pin next to +5V), tab/output towards the ADC; LED along the bottom edge
 "U3": (66.0, 26.0, 180), "C11": (72.6, 26.6, 0), "C12": (59.0, 26.0, 180),
 "R17": (55.0, 28.6, 180), "D1": (50.6, 28.6, 0),
}
if len(sys.argv) > 1 and sys.argv[1].endswith(".json"): P.update(json.load(open(sys.argv[1])))
OX, OY = 100.0, 80.0   # board.origin_mm
fixed = [{"ref": r, "x_mm": round(x + OX, 3), "y_mm": round(y + DY + OY, 3), "rotation_deg": rot, "lock": True}
         for r, (x, y, rot) in P.items()]
json.dump({"version": 1, "fixed": fixed}, open("afe4ch.constraints.json", "w"), indent=1)
print(len(fixed), "fixed")
