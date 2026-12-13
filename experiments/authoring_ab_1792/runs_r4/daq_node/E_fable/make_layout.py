"""Arm E — agent-authored layout for daq_node.

Reads the pristine spec (parts/nets untouched), adds:
  * per-unit expansion of U6 (MCP6004: 4 gates + supply unit),
  * board config (size, 4-layer, fab profile, mounting holes),
  * a ``draw`` list that positions EVERY part on the one flat sheet
    (place entries for multi-pin parts and free passives, chains for the
    passives that hang off a pin),
and writes ``daq_node.constraints.json`` with a locked pose for EVERY footprint.

Usage: python make_layout.py  (writes daq_node.spec.json + daq_node.constraints.json)
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "daq_node.spec.orig.json"   # pristine copy of the brief's spec
if not SRC.exists():
    # first run: the copied spec IS the pristine one
    SRC.write_text((HERE / "daq_node.spec.json").read_text())

spec = json.loads(SRC.read_text())

# ---------------------------------------------------------------- parts: U6 per unit
parts = []
for p in spec["parts"]:
    if p["ref"] == "U6":
        for u in (1, 2, 3, 4, 5):
            parts.append({**p, "unit": u})
    else:
        parts.append(dict(p))
spec["parts"] = parts

# ---------------------------------------------------------------- board
spec["board"] = {
    "layers": 4,
    "fab_profile": "jlcpcb_4layer",
    "size_mm": [100, 65],
    "origin_mm": [0, 0],
    "mounting_holes": [
        {"at_mm": [3, 3], "diameter_mm": 3.2},
        {"at_mm": [3, 62], "diameter_mm": 3.2},
        {"at_mm": [90, 3], "diameter_mm": 3.2},
        {"at_mm": [93, 62], "diameter_mm": 3.2},
    ],
}

# ---------------------------------------------------------------- schematic layout
D = []


def place(ref, rel, side, gap=12.7, align=None, rotation=None, mirror=None, **kw):
    e = {"place": ref, "relative_to": rel, "side": side, "gap_mm": gap, "override": True}
    if align:
        e["align"] = align
    if rotation is not None:
        e["rotation"] = rotation
    if mirror:
        e["mirror"] = mirror
    e.update(kw)
    D.append(e)


def chain(anchor, steps, **kw):
    D.append({"anchor": anchor, "chain": steps, "override": True, **kw})


def label(anchor):
    chain(anchor, [{"label": True}])


# --- MCU core: U1 is the sheet's reference frame -------------------------------
# GPIO headers right of the MCU, J3 aligned pin-for-pin (GPIO0 = J3.1), J4 stacked below.
place("J3", "U1", "right", gap=17.78, align="pin:U1.2=J3.1")
place("J4", "J3", "below", gap=5.08, align="pin:J3.1=J4.1")
# QSPI flash left of the MCU, mirrored so its pins face the MCU; the six QSPI
# rows line up exactly (SCLK row = CLK row => SS/SD0..3 fall on their rows too).
place("U2", "U1", "left", gap=25.4, mirror="y", align="pin:U1.52=U2.6")
# Decoupling bank below the MCU (3V3 glyphs up toward the MCU, GND down), growing
# leftward so it stays clear of the J4 column; the 1V1 trio at the far end.
place("C5", "U1", "below", gap=15.24)
prev = "C5"
for c in ("C6", "C7", "C8", "C9", "C10", "C14", "C15", "C16", "C17"):
    place(c, prev, "left", gap=5.08)
    prev = c
place("C11", prev, "left", gap=12.7)
place("C12", "C11", "left", gap=5.08)
place("C13", "C12", "left", gap=5.08)
# Crystal: vertical, XIN pin on the XIN row; load caps + series R by chains.
place("Y1", "U1", "left", gap=12.7, rotation=270, align="pin:U1.20=Y1.1")
chain("U1.20", [{"gap_mm": 2.54}, {"shunt_up": "C1"}, {"to": "Y1.1"}])
chain("U1.21", [{"gap_mm": 2.54}, {"series": "R1"}, {"shunt_down": "C2"}, {"to": "Y1.3"}])
# RUN: pull-up hangs off the pin, button + J4.14 by name.
chain("U1.26", [{"gap_mm": 12.7}, {"shunt_up": "R8"}, {"gap_mm": 5.08}, {"label": True}])
# USB: series termination resistors at the MCU, the connector side by name.
chain("U1.47", [{"gap_mm": 10.16}, {"series": "R4"}, {"label": True}])
chain("U1.46", [{"gap_mm": 10.16}, {"series": "R5"}, {"label": True}])
# Debug / I2C / status pins that would run into the header column: by name.
for pin in ("U1.24", "U1.25", "U1.6", "U1.7", "U1.34", "U1.35", "U1.37"):
    label(pin)
# GPIO16-21, 24, 26-29 reach J4 (stacked below J3) by name as well.
for pin in ("U1.27", "U1.28", "U1.29", "U1.30", "U1.31", "U1.32", "U1.36",
            "U1.38", "U1.39", "U1.40", "U1.41"):
    label(pin)
# BOOTSEL group above the flash: pull-up, series R (BOOTSEL pad on top), button above it.
place("R7", "U2", "above", gap=10.16)
place("R6", "R7", "right", gap=10.16, rotation=180)
# SWD header + RUN button under the USB connector, pins facing right.
place("J2", "J1", "below", gap=10.16, mirror="y")
place("SW2", "J2", "right", gap=12.7, rotation=270)
place("SW1", "SW2", "right", gap=7.62, rotation=270)

# --- USB-C connector cluster, far left ------------------------------------------
place("J1", "U2", "left", gap=60.96)
place("U4", "J1", "right", gap=35.56, align="pin:J1.B6=U4.1")
chain("J1.A5", [{"gap_mm": 25.4}, {"series": "R2"}])
chain("J1.B5", [{"gap_mm": 17.78}, {"series": "R3"}])
chain("J1.A4", [{"gap_mm": 15.24}, {"series": "D3"}])

# --- Power: 12 V in -> buck -> 5 V -> LDO -> 3V3, one row above the USB cluster ----
place("J5", "J1", "above", gap=60.96, mirror="y")
place("U5", "J5", "right", gap=25.4, align="pin:J5.1=U5.2")
chain("J5.1", [{"gap_mm": 7.62}, {"shunt_down": "C20"}, {"gap_mm": 10.16},
               {"shunt_down": "C21"}, {"gap_mm": 5.08},
               {"branch": [[{"to": "U5.2"}], [{"to": "U5.3"}]]}])
chain("U5.6", [{"gap_mm": 2.54}, {"shunt_down": "C23"}])
chain("U5.4", [{"gap_mm": 5.08}, {"label": True}])
chain("U5.8", [{"gap_mm": 10.16}, {"shunt_up": "C22"}, {"series": "L1", "gap_mm": 5.08},
               {"gap_mm": 25.4}, {"shunt_down": "C24"}, {"gap_mm": 7.62},
               {"shunt_down": "C25"}])
chain("U5.7", [{"gap_mm": 2.54}, {"to": "C22.1", "corner": "vh"}])
chain("U5.5", [{"gap_mm": 22.86}, {"shunt_down": "R21"}, {"series": "R20", "gap_mm": 2.54}])
place("U3", "U5", "right", gap=76.2, align="pin:U5.2=U3.3")
chain("U3.3", [{"gap_mm": 5.08}, {"shunt_down": "C3"}])
place("C4", "U3", "right", gap=7.62)
chain("U3.2", [{"gap_mm": 20.32}, {"series": "R10"}, {"series": "D2", "gap_mm": 5.08}])
# Status LED pair under the power LED; GPIO25 arrives by name.
place("R9", "R10", "below", gap=10.16, rotation=270)
place("D1", "R9", "left", gap=5.08)

# --- Analog front end, right of the header column -------------------------------
place("U6#u1", "J3", "right", gap=76.2, align="pin:J3.1=U6#u1.3")
place("U6#u2", "U6#u1", "below", gap=20.32)
place("U6#u3", "U6#u2", "below", gap=20.32)
place("U6#u4", "U6#u3", "below", gap=20.32)
place("U6#u5", "U6#u4", "below", gap=12.7)
place("C40", "U6#u5", "right", gap=7.62)
place("J6", "U6#u1", "left", gap=60.96, mirror="y")
CH = [  # (unit, +in, -in, out, Rin, Cin, Dclamp, Rfb, Rgnd, Rout, Cout)
    ("U6#u1", "U6.3", "U6.2", "U6.1", "R30", "C30", "D4", "R31", "R32", "R33", "C31"),
    ("U6#u2", "U6.5", "U6.6", "U6.7", "R34", "C32", "D5", "R35", "R36", "R37", "C33"),
    ("U6#u3", "U6.10", "U6.9", "U6.8", "R38", "C34", "D6", "R39", "R40", "R41", "C35"),
    ("U6#u4", "U6.12", "U6.13", "U6.14", "R42", "C36", "D7", "R43", "R44", "R45", "C37"),
]
for unit, pin_p, pin_n, pin_o, rin, cin, dcl, rfb, rgnd, rout, cout in CH:
    # clamp diode stands above the input run, COM pin tip on the run
    place(dcl, unit, "left", gap=7.62, align=f"pin:{pin_p}={dcl}.3")
    chain(pin_p, [{"gap_mm": 10.16}, {"shunt_down": cin},
                  {"branch": [[{"series": rin, "gap_mm": 10.16}, {"label": True}],
                              [{"to": f"{dcl}.3"}]]}])
    chain(pin_n, [{"gap_mm": 2.54}, {"shunt_down": rgnd}, {"label": True}])
    chain(pin_o, [{"gap_mm": 2.54}, {"shunt_down": rfb}, {"series": rout, "gap_mm": 5.08},
                  {"shunt_down": cout}, {"label": True}])
place("U7", "U6#u2", "right", gap=45.72)
place("C41", "U7", "right", gap=12.7)
for pin in ("U7.2", "U7.9", "U7.10"):
    label(pin)
# 3V3 pull-up bank above the ADC: SDA, SCL, ALERT, PWR_GOOD.
place("R50", "U7", "above", gap=10.16)
place("R51", "R50", "right", gap=5.08)
place("R52", "R51", "right", gap=5.08)
place("R22", "R52", "right", gap=5.08)

spec["draw"] = D
(HERE / "daq_node.spec.json").write_text(json.dumps(spec, indent=1))

# ---------------------------------------------------------------- board layout
# Absolute footprint origins, board frame (0,0)=top-left, y down, 100 x 65 mm.
# KiCad rotation is CCW on screen: local (lx,ly) -> (ly,-lx) for 90 deg.
F = {
    # MCU + decoupling ring
    "U1": (50.0, 32.0, 0),
    "C5": (43.6, 29.0, 180), "C15": (43.6, 31.0, 180), "C6": (43.6, 33.0, 180),
    "C9": (56.4, 29.0, 0), "C16": (56.4, 31.0, 0), "C8": (56.4, 33.0, 0),
    "C12": (51.0, 25.6, 90), "C14": (53.2, 25.6, 90), "C13": (55.4, 25.6, 90),
    "C10": (57.6, 25.6, 90),
    "C11": (53.5, 38.4, 270), "C7": (55.7, 38.4, 270),
    # flash + its decap
    "U2": (46.5, 21.5, 90), "C17": (42.0, 16.0, 90),
    # crystal
    "Y1": (49.5, 40.5, 0), "C1": (45.0, 40.5, 180), "C2": (54.0, 41.5, 0), "R1": (49.5, 44.5, 0),
    # RUN / BOOTSEL
    "R8": (58.5, 38.5, 90), "SW2": (60.0, 44.5, 0),
    "R6": (41.0, 19.0, 0), "R7": (41.0, 21.5, 0), "SW1": (34.0, 15.0, 0),
    # USB
    "J1": (54.0, 5.0, 180), "U4": (53.5, 14.0, 0), "R4": (52.0, 20.0, 90), "R5": (54.5, 20.0, 90),
    "R2": (45.0, 10.5, 0), "R3": (45.0, 13.0, 0), "D3": (64.0, 12.0, 180),
    # power
    "J5": (3.5, 30.0, 0), "U5": (14.0, 31.0, 0), "C20": (8.0, 26.5, 90), "C21": (8.0, 31.0, 90),
    "R22": (10.0, 36.5, 0), "C23": (19.5, 36.0, 0), "C22": (19.5, 26.0, 0),
    "L1": (24.5, 31.5, 0), "R21": (14.0, 36.5, 0), "R20": (19.0, 38.5, 0),
    "C24": (30.5, 30.5, 90), "C25": (30.5, 35.5, 90),
    "C3": (25.5, 25.0, 180), "U3": (33.0, 23.5, 0), "C4": (40.5, 25.5, 0),
    # LEDs
    "R9": (60.0, 31.0, 0), "D1": (64.0, 31.0, 0), "R10": (60.0, 28.0, 0), "D2": (64.0, 28.0, 0),
    # headers (flush to the board edges)
    "J3": (12.0, 62.0, 90), "J4": (97.0, 5.0, 0), "J2": (66.0, 62.0, 90), "J6": (78.0, 62.0, 90),
    # ADC + I2C pull-ups
    "U7": (61.0, 51.5, 0), "C41": (61.0, 55.5, 0),
    "R50": (56.0, 51.0, 0), "R51": (56.0, 53.2, 0), "R52": (56.0, 55.4, 0),
    # op-amp + 4 channels (ch1/ch2 left columns, ch3/ch4 right columns)
    "U6": (78.0, 44.0, 0), "C40": (78.0, 36.5, 0),
    "R33": (71.0, 37.5, 0), "R31": (71.0, 39.7, 0), "R32": (71.0, 41.9, 0), "C30": (71.0, 44.1, 0),
    "C32": (71.0, 46.3, 0), "R36": (71.0, 48.5, 0), "R35": (71.0, 50.7, 0), "R37": (71.0, 52.9, 0),
    "C33": (71.0, 55.1, 0),
    "C31": (67.0, 37.5, 0), "D4": (67.0, 41.0, 0), "R30": (67.0, 44.5, 0), "D5": (67.0, 48.0, 0),
    "R34": (67.0, 51.5, 0),
    "R45": (85.0, 37.5, 0), "R43": (85.0, 39.7, 0), "R44": (85.0, 41.9, 0), "C36": (85.0, 44.1, 0),
    "C34": (85.0, 46.3, 0), "R40": (85.0, 48.5, 0), "R39": (85.0, 50.7, 0), "R41": (85.0, 52.9, 0),
    "C35": (85.0, 55.1, 0),
    "C37": (89.0, 37.5, 0), "D7": (89.0, 41.0, 0), "R42": (89.0, 44.5, 0), "D6": (89.0, 48.0, 0),
    "R38": (89.0, 51.5, 0),
}
refs = {p["ref"] for p in spec["parts"]}
missing = sorted(refs - set(F))
extra = sorted(set(F) - refs)
assert not missing and not extra, (missing, extra)
cons = {"version": 1, "fixed": [
    {"ref": r, "x_mm": x, "y_mm": y, "rotation_deg": rot, "layer": "F.Cu", "lock": True,
     "reason": "arm E agent layout"}
    for r, (x, y, rot) in F.items()]}
(HERE / "daq_node.constraints.json").write_text(json.dumps(cons, indent=1))
print(f"spec: {len(spec['parts'])} part entries, {len(D)} draw entries; constraints: {len(F)} fixed")
