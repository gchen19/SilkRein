"""Arm E — the agent's layout, written into the spec's `draw` list and the
constraints sidecar. Parts/nets are copied verbatim from the given spec."""
import json, sys
SRC = '/home/user/SilkRoute/experiments/authoring_ab_1792/specs/rp2040_min.spec.json'
HERE = '/home/user/SilkRoute/experiments/authoring_ab_1792/runs_r6/rp2040_min/E_fable'
spec = json.load(open(SRC))

# ---------------- schematic: every part placed by me ----------------
O = {"override": True}
def place(ref, rel, side, gap, **kw):
    d = {"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, **O}; d.update(kw); return d
def chain(anchor, steps, **kw):
    d = {"anchor": anchor, "chain": steps, **O}; d.update(kw); return d

draw = []
# --- MCU + GPIO headers on the right: J3 level with GPIO0 (its labels face the MCU's), J4 below it.
#     GPIO nets are drawn BY NAME (Pico-style): the engine's one-global-label-per-net flag lands on a
#     bare wire otherwise (iter1: vertical flags across neighbouring wires).
draw.append(place("J3", "U1", "right", 25.4, align="pin:U1.2=J3.1"))
draw.append(place("J4", "J3", "below", 5.08))
for u in [2,3,4,5,6,7,8,9,11,12,13,14,15,16,17,18, 27,28,29,30,31,32,34,35,36,38,39,40,41]:
    draw.append(chain(f"U1.{u}", [{"label": True}]))

# --- QSPI flash on the left, mirrored so its pins face the MCU, rows level; lines by name
draw.append(place("U2", "U1", "left", 45.72, mirror="y", align="pin:U1.56=U2.1"))
for u in [52,53,55,54,51]:
    draw.append(chain(f"U1.{u}", [{"label": True}]))
draw.append(chain("U1.56", [{"gap_mm": 12.7}, {"shunt_up": "R7"}, {"gap_mm": 7.62}, {"shunt_up": "R6"}, {"gap_mm": 2.54}, {"label": True}]))
draw.append(place("SW1", "R6", "left", 1.27, rotation=180, align="pin:R6.2=SW1.1"))

# --- RUN: pull-up + button hang up off the RUN pin, label carries the net to J4
draw.append(chain("U1.26", [{"gap_mm": 3.81}, {"shunt_up": "R8"}, {"gap_mm": 5.08}, {"shunt_up": "SW2"}, {"gap_mm": 2.54}, {"label": True}]))
# --- USB data pins: by name (the USB block lives upper-left)
draw.append(chain("U1.46", [{"label": True}]))
draw.append(chain("U1.47", [{"label": True}]))

# --- crystal: textbook Pierce drawing on the XOUT row, left of the MCU
draw.append(place("Y1", "U1", "left", 33.02, align="pin:U1.21=Y1.3"))
draw.append(chain("Y1.1", [{"gap_mm": 2.54}, {"shunt_down": "C1"}, {"gap_mm": 2.54}, {"label": True}]))
draw.append(chain("Y1.3", [{"gap_mm": 2.54}, {"shunt_down": "C2"}, {"series": "R1", "gap_mm": 2.54}, {"label": True}]))

# --- SWD header left of the MCU, by name
draw.append(place("J2", "U1", "left", 25.4, mirror="y", align="pin:U1.24=J2.1"))
draw.append(chain("U1.24", [{"label": True}]))
draw.append(chain("U1.25", [{"label": True}]))

# --- USB block upper-left: receptacle, ESD array to its right (room for both label columns),
#     series resistors to labels, CC pull-downs along their rows
draw.append(place("J1", "U2", "above", 25.4))
draw.append(place("U4", "J1", "right", 33.02, align="pin:J1.A6=U4.1"))
draw.append(chain("U4.6", [{"gap_mm": 30.48}, {"series": "R4"}, {"label": True}]))
draw.append(chain("U4.4", [{"gap_mm": 30.48}, {"series": "R5"}, {"label": True}]))
draw.append(chain("J1.A5", [{"series": "R2", "gap_mm": 20.32}]))
draw.append(chain("J1.B5", [{"series": "R3", "gap_mm": 10.16}]))

# --- LDO above the USB block, LEDs to its right
draw.append(place("U3", "J1", "above", 12.7))
draw.append(chain("U3.3", [{"gap_mm": 5.08}, {"shunt_down": "C3"}, {"label": True}]))
draw.append(chain("U3.2", [{"gap_mm": 5.08}, {"shunt_down": "C4"}, {"label": True}]))
draw.append(place("D2", "U3", "right", 38.1))
draw.append(chain("D2.2", [{"gap_mm": 12.7}, {"series": "R10"}, {"label": True}], face="left"))
draw.append(place("D1", "D2", "below", 7.62))
draw.append(chain("D1.2", [{"gap_mm": 12.7}, {"series": "R9"}, {"label": True}], face="left"))

# --- bypass bank above the MCU: 3V3 caps then the 1V1 caps, one row
bank = ["C5","C6","C7","C8","C9","C10","C14","C15","C16","C17","C11","C12","C13"]
draw.append(place(bank[0], "U1", "above", 20.32, align="pin:U1.23=C5.1"))
for a, b in zip(bank, bank[1:]):
    draw.append(place(b, a, "right", 2.54))

spec["draw"] = draw
spec["board"] = {"layers": 2, "fab_profile": "jlcpcb_2layer", "size_mm": [46, 60], "origin_mm": [0, 0]}
json.dump(spec, open(f"{HERE}/rp2040_min.spec.json", "w"), indent=1)

# ---------------- board: every footprint fixed by me (mm, y-down, 46 x 60) ----------------
# U1 at (23,28) rot 0: left edge x=19.56 pins 1-14 (y 25.4..30.6), bottom y=31.44 pins 15-28 (x 20.4..25.6),
# right x=26.44 pins 29-42 (y 30.6..25.4), top y=24.56 pins 43-56 (x 25.6..20.4).
fixed = {
 "U1": (23.0, 28.0, 0),
 "J3": (2.1, 5.0, 0),        # GPIO0-15 header down the left edge, pin 1 at the top
 "J4": (43.9, 50.18, 180),   # GPIO16-29 header down the right edge, pin 1 at the bottom
 "J1": (23.0, 3.1, 180),     # USB-C on the top edge, opening flush with y=0
 "R3": (19.2, 11.4, 0), "R2": (31.0, 7.6, 0),      # CC pull-downs either side of the D+/D- run
 "R4": (22.4, 15.5, 90), "R5": (25.0, 15.5, 90),   # USB series resistors in the D+/D- run
 "U4": (29.0, 13.0, 0),      # ESD array beside the D+/D- run
 "U3": (36.0, 14.0, 90),     # LDO, pins toward the MCU, tab up
 "C3": (37.3, 21.5, 0), "C4": (37.3, 24.7, 0),
 "D1": (35.3, 4.3, 0), "R9": (35.3, 6.9, 0),
 "D2": (39.4, 4.3, 0), "R10": (39.4, 6.9, 0),
 "U2": (17.0, 17.8, 90),     # flash above-left of the QSPI corner, one pin row facing the MCU
 "C17": (15.0, 11.0, 0),
 "SW1": (8.5, 8.0, 90), "R6": (15.0, 4.5, 0), "R7": (15.0, 7.2, 0),
 "C5": (16.2, 25.4, 180), "C6": (16.2, 29.4, 180),
 "C7": (23.6, 34.8, 270), "C11": (26.2, 34.8, 270), "C12": (28.8, 34.8, 270), "R8": (31.4, 34.8, 90),
 "C8": (29.8, 29.4, 0), "C9": (29.8, 25.4, 0),
 "C14": (22.5, 19.4, 180),
 "C13": (25.9, 21.2, 90), "C16": (28.5, 21.2, 90), "C15": (31.1, 21.2, 90), "C10": (33.7, 21.2, 90),
 "Y1": (21.0, 39.5, 0), "C1": (16.2, 39.5, 180), "R1": (26.0, 38.3, 0), "C2": (26.0, 41.3, 0),
 "J2": (23.0, 57.0, 90), "SW2": (36.5, 55.8, 0),
}
assert set(fixed) == {p["ref"] for p in spec["parts"]}, set(fixed) ^ {p["ref"] for p in spec["parts"]}
cons = {"version": 1, "fixed": [{"ref": r, "x_mm": x, "y_mm": y, "rotation_deg": rot, "lock": True} for r, (x, y, rot) in fixed.items()]}
json.dump(cons, open(f"{HERE}/rp2040_min.constraints.json", "w"), indent=1)
print("draw entries:", len(draw), "fixed:", len(fixed))
