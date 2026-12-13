"""My board floorplan: every footprint fixed + locked. Board 40 x 60 mm, origin (0,0) top-left."""
import json, sys
P = {
 # ref: (x, y, rot)
 "J1": (20, 3.1, 180),          # USB-C, mating face on the top edge
 "J3": (2.8, 5.0, 0),           # GPIO0-15 + power, left edge, pin1 top
 "J4": (37.2, 53.26, 180),      # GPIO16-29 + power, right edge, pin1 BOTTOM (matches U1 right-side order)
 "U3": (9.2, 10.0, 90),          # LDO top-left, VI toward the USB VBUS pins
 "C3": (14.6, 15.6, 90),        # LDO input
 "C4": (7.2, 16.4, 0),          # LDO output
 "R2": (15.6, 11.7, 90),        # CC1 pull-down
 "R3": (24.4, 11.7, 90),        # CC2 pull-down
 "U4": (20.0, 12.6, 0),         # USB ESD right below the receptacle
 "R4": (22.6, 18.0, 90),        # USB D+ series
 "R5": (24.8, 18.0, 90),        # USB D- series
 "U2": (11.5, 21.0, 0),         # QSPI flash, top-left of U1 (QSPI pins are top-left)
 "R7": (11.5, 16.6, 0),          # QSPI_SS pull-up
 "C17": (18.0, 18.6, 90),       # flash decap
 "U1": (20.0, 31.0, 0),         # RP2040 centre
 # decoupling ring
 "C10": (14.0, 25.4, 0), "C11": (20.4, 24.2, 90), "C13": (25.2, 23.0, 0), "C14": (25.2, 25.2, 0),
 "C9": (25.2, 20.8, 0), "C8": (28.8, 36.9, 0), "C16": (25.2, 36.9, 0),
 "C5": (10.2, 25.6, 0), "C6": (11.6, 38.6, 90),
 "C7": (14.4, 36.9, 0), "R1": (18.0, 36.9, 0), "C12": (21.6, 36.9, 0), "C15": (25.6, 39.8, 90),
 # crystal below U1 (XIN/XOUT are bottom-side pins)
 "Y1": (18.0, 40.6, 0), "C1": (14.2, 40.6, 90), "C2": (21.8, 40.6, 90),
 # buttons + their resistors
 "SW1": (11.0, 48.0, 0), "R6": (11.0, 43.5, 0),
 "SW2": (29.0, 48.0, 0), "R8": (29.0, 43.5, 0),
 # SWD header on the bottom edge
 "J2": (17.46, 57.2, 90),
 # LEDs
 "R10": (10.0, 52.6, 0), "D2": (10.0, 55.6, 0),
 "R9": (27.0, 52.6, 0), "D1": (27.0, 55.6, 0),
}
out = sys.argv[1]
json.dump({"version": 1, "fixed": [{"ref": r, "x_mm": x, "y_mm": y, "rotation_deg": rot, "lock": True}
                                    for r, (x, y, rot) in P.items()]}, open(out, "w"), indent=1)
print(len(P), "fixed")
