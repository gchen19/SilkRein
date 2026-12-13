"""My board floorplan v2: 60x40 mm, USB-C on the right edge, GPIO headers along both long edges.
v1 (60x34, scratch/mkcons_v1.py) routed with 9 unconnected: decaps + status LED walled off the
GPIO18-29 fan below U1, and a VBUS track ran above J3 along the edge. v2 opens the corridors."""
import json, sys
V1 = {
 "J1": (56.3, 17.0, 90), "J2": (2.4, 13.0, 0),
 "U1": (29.0, 16.5, 270), "U2": (40.8, 11.0, 0),
 "R7": (47.4, 8.8, 90), "R6": (47.4, 12.3, 90), "C17": (47.4, 6.0, 0),
 "R4": (38.4, 17.4, 0), "R5": (38.4, 19.2, 0), "U4": (46.8, 17.0, 0),
 "R3": (50.0, 12.2, 90), "R2": (50.4, 22.2, 90),
 "U3": (45.0, 25.0, 180), "C3": (52.5, 25.0, 90), "C4": (39.0, 25.6, 90),
 "R10": (52.6, 28.4, 0), "D2": (56.2, 28.4, 0),
 "C5": (32.0, 10.4, 90), "C6": (27.6, 10.4, 90), "C16": (34.4, 12.4, 90),
 "C10": (34.8, 19.6, 0), "C14": (34.8, 21.4, 0), "C13": (34.8, 23.2, 0),
 "C9": (37.8, 21.4, 0), "C12": (37.8, 23.2, 0), "C15": (35.6, 13.0, 90),
 "C8": (24.6, 22.0, 0), "C7": (23.4, 21.6, 90), "C11": (21.8, 21.6, 90),
 "Y1": (21.0, 17.0, 180), "C1": (17.0, 14.8, 0), "C2": (17.0, 19.6, 0), "R1": (23.9, 19.8, 90),
 "SW1": (9.6, 10.0, 0), "SW2": (9.6, 23.5, 0), "R8": (15.0, 22.6, 90),
}
F = {}
for r, (x, y, a) in V1.items():
    dy = 2.5 if y <= 16.5 else 3.5          # spread the rows away from U1's centre line
    if r in ("U3", "C3", "C4", "R10", "D2", "SW2", "R8", "R2"): dy = 5.5   # power strip / RUN button toward J4
    F[r] = (x, round(y + dy, 2), a)
F["C15"] = (34.8, 21.3, 0)       # v2 spot fixes, absolute (post-shift) coordinates
F["C16"] = (34.2, 12.6, 0)
F["C5"] = (31.4, 12.6, 90)
F["R1"] = (22.6, 23.4, 0)
F["C11"] = (20.0, 25.4, 0)
F["C7"] = (23.2, 25.4, 0)
F["C8"] = (26.4, 25.6, 0)
F["J3"] = (53.0, 1.4, 270)      # pads 0.55 mm from the top edge: no channel for a track above them
F["J4"] = (12.0, 38.6, 90)
F["R9"] = (2.4, 25.6, 90)       # status LED out of the GPIO fan, on the free left edge
F["D1"] = (2.4, 28.8, 90)
out = {"version": 1, "fixed": [{"ref": r, "x_mm": x, "y_mm": y, "rotation_deg": float(a), "lock": True}
                               for r, (x, y, a) in F.items()]}
json.dump(out, open(sys.argv[1], 'w'), indent=1)
print(len(F), 'fixed')
