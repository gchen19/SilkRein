"""My board floorplan: every footprint fixed + locked."""
import json, sys
U1 = (35.0, 20.0)
# cluster A (U1-relative, left-top quadrant); mirrored for B (y), D (x), C (x+y)
A = {"Rf": (-5.2, -3.2, 270), "Rg": (-8.0, -2.375, 180), "Ro": (-3.0, -6.6, 0),
     "Cf": (-11.0, -2.1, 90), "D": (-14.0, -3.3, 270), "Ri": (-17.6, -1.27, 0)}
CH = {"A": dict(Ri="R1", Cf="C1", D="D2", Rf="R2", Rg="R3", Ro="R4"),
      "B": dict(Ri="R5", Cf="C3", D="D3", Rf="R6", Rg="R7", Ro="R8"),
      "C": dict(Ri="R9", Cf="C5", D="D4", Rf="R10", Rg="R11", Ro="R12"),
      "D": dict(Ri="R13", Cf="C7", D="D5", Rf="R14", Rg="R15", Ro="R16")}
pos = {}
def put(ref, x, y, r): pos[ref] = (round(x, 3), round(y, 3), r % 360)
for ch, refs in CH.items():
    mx = ch in ("C", "D"); my = ch in ("B", "C")
    for role, (x, y, r) in A.items():
        if my: y, r = -y, (360 - r)
        if mx: x, r = -x, (180 - r)
        if role == "Ro": r = 0          # series out-R: AMP pad left, ADC pad toward U2
        put(refs[role], U1[0] + x, U1[1] + y, r)
put("U1", U1[0], U1[1], 0)
put("C9", U1[0] - 5.4, U1[1], 180)          # V+ decap beside pin 4
put("J1", 6.0, U1[1] - 5.08, 0)             # pins 1..5 straddle the U1 rows
U2 = (62.0, U1[1]); put("U2", *U2, 270)     # AIN pins face U1, I2C faces J2
put("C2", U2[0] - 0.5, U2[1] - 5.4, 90)     # anti-alias caps at the AIN pins
put("C4", U2[0] - 2.6, U2[1] - 5.4, 90)
put("C6", U2[0] - 2.6, U2[1] + 5.4, 270)
put("C8", U2[0] - 0.5, U2[1] + 5.4, 270)
put("C10", U2[0] + 1.6, U2[1] + 5.4, 270)   # VDD decap under pin 8
J2y = U1[1] - 5.08; put("J2", 72.0, J2y, 0)  # +5V, GND, SDA, SCL, ALERT
put("R18", 67.5, J2y + 5.08, 0)             # pull-ups in line with their J2 pins
put("R19", 67.5, J2y + 7.62, 0)
put("R20", 67.5, J2y + 10.16, 0)
put("U3", 66.0, 6.0, 90)                    # LDO top-right, pins down
put("C11", 68.6, 12.4, 270)
put("C12", 64.0, 12.4, 270)
put("R17", 55.0, 5.0, 0)                    # power LED, top edge
put("D1", 58.6, 5.0, 180)
fixed = [{"ref": k, "x_mm": v[0], "y_mm": v[1], "rotation_deg": float(v[2]), "lock": True,
          "reason": "agent floorplan (arm E)"} for k, v in sorted(pos.items())]
out = sys.argv[1] if len(sys.argv) > 1 else "afe4ch.constraints.json"
json.dump({"version": 1, "fixed": fixed}, open(out, "w"), indent=1)
print(len(fixed), "fixed")
