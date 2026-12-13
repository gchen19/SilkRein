"""Arm E — build rp2040_min.spec.json = original parts/nets verbatim + MY draw/board layout.

Schematic layout intent (sheet y grows DOWN; U1 is the reference, everything hangs off it
through `place` entries that never depend on a chain-posed part — v1 showed that a place
whose leader is itself chain-posed gets re-resolved AFTER chains anchored on it have run,
stranding those chains' parts):
  * U1 (RP2040) centre.  GPIO0..15 (right side, 16 consecutive rows) run STRAIGHT into J3,
    J3.1 aligned to GPIO0.  J4 sits under J3; GPIO16..29 reach it by a staircase bus
    (each net drops in its own column, outermost pin = outermost column, so nothing crosses).
  * Left of U1, top to bottom: RUN (R8 pull-up + SW2 hung up off the RUN row), USB series
    Rs R4/R5 ending on labels, QSPI flash U2 mirrored so its bus pins face U1 and all six
    QSPI nets are straight wires (CS aligned), with R6/SW1 (BOOTSEL) and R7 (pull-up) hung UP
    off the QSPI_SS row; crystal Y1 vertical between XIN/XOUT with C1/C2 to GND and R1 in
    series on XOUT; SWD header J2 under the crystal, label-connected.
  * Top-left block above U2: USB-C J1; the ESD array U4 label-connected under the LDO (above J1 it cost 16 mm of sheet height and pushed J4 into the title block; 'left of C17' was honoured on the wrong side by the follow logic),
    CC pull-downs R2/R3 hung up off the CC pins; LDO U3 + C3/C4 to the LEFT of J1 (keeps the
    sheet short enough for A4) with the power LED D2/R10 and status LED D1/R9 stacked above it.
    These chains are listed before the QSPI_SS chain on purpose: SW1 follows R6, and the
    follow is checked against whatever is already posed — in v2 an un-posed R3 blocked it.
  * Decoupling bank in one row above U1: 10 x 100nF on +3V3 centred on the IC, the three
    +1V1 caps as a separate group at the right end.
"""
import json, pathlib

HERE = pathlib.Path(__file__).resolve().parent
SRC = pathlib.Path("/home/user/SilkRoute/experiments/authoring_ab_1792/specs/rp2040_min.spec.json")

spec = json.loads(SRC.read_text())

draw = []
P = lambda **kw: draw.append({"override": True, **kw})          # place entry
C = lambda anchor, chain, **kw: draw.append({"anchor": anchor, "chain": chain, "override": True, **kw})

# ---------------- RIGHT: GPIO headers ----------------
P(place="J3", relative_to="U1", side="right", gap_mm=55.88, align="pin:U1.2=J3.1")
P(place="J4", relative_to="J3", side="below", gap_mm=5.08)
# GPIO0..15 straight into J3.1..16
for k, pin in enumerate([2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17, 18]):
    C(f"U1.{pin}", [{"to": f"J3.{k + 1}"}])
# GPIO16..24, 26..29 staircase into J4.1..13 — outermost (highest) pin drops furthest out
j4_pins = [27, 28, 29, 30, 31, 32, 34, 35, 36, 38, 39, 40, 41]
for i, pin in enumerate(j4_pins):
    C(f"U1.{pin}", [{"gap_mm": 2.54 * (14 - i)}, {"to": f"J4.{i + 1}"}])
# GPIO25 -> status LED lives elsewhere: label at the pin (it is boxed in by the bus)
C("U1.37", [{"label": True}])

# ---------------- LEFT: RUN ----------------
C("U1.26", [{"gap_mm": 10.16}, {"shunt_up": "R8"}, {"gap_mm": 7.62}, {"shunt_up": "SW2"}, {"label": True}])

# ---------------- LEFT: USB series resistors (the connector-side nets are 5-member: labels) --------
C("U1.47", [{"gap_mm": 10.16}, {"series": "R4"}, {"label": True}])   # USB_DP -> R4 -> USB_CONN_DP
C("U1.46", [{"gap_mm": 10.16}, {"series": "R5"}, {"label": True}])   # USB_DM -> R5 -> USB_CONN_DM

# ---------------- TOP-LEFT: USB-C + ESD + CC pull-downs (posed FIRST: see docstring) ----------------
P(place="J1", relative_to="U2", side="above", gap_mm=12.7)
# U4 stands alone above J1, label-connected on its four I/O pins (the USB_CONN nets have five
# members each, so they are label nets whatever I do; wiring J1->U4 directly in v3-v5 only
# piled four labels onto the tiny SOT-23-6 symbol and needed a vertical mirror that put its
# GND glyph into its own body).
P(place="U4", relative_to="U3", side="below", gap_mm=12.7)   # under the LDO: adds no sheet height
C("J1.A5", [{"gap_mm": 5.08}, {"shunt_up": "R2"}])     # CC1 -> 5k1 -> GND
C("J1.B5", [{"gap_mm": 10.16}, {"shunt_up": "R3"}])    # CC2 -> 5k1 -> GND

# ---------------- LEFT of J1: LDO + LEDs (left so the sheet stays short) ----------------
# U3 stands alone with its rail glyphs on VI/VO; C3/C4 are placed beside it (a cap hung as a
# shunt on a rail run got its rail glyph stacked onto the run in v3).  The LEDs sit above U3,
# mirrored so their resistor chains run LEFT, away from J1.
P(place="U3", relative_to="J1", side="left", gap_mm=22.86)
P(place="C4", relative_to="U3", side="right", gap_mm=7.62, align="pin:U3.2=C4.1")
P(place="C3", relative_to="U3", side="left", gap_mm=7.62, align="pin:U3.3=C3.1")
P(place="D2", relative_to="U3", side="above", gap_mm=10.16, mirror="y")
C("D2.2", [{"gap_mm": 7.62}, {"series": "R10"}])
P(place="D1", relative_to="D2", side="above", gap_mm=7.62, mirror="y")
C("D1.2", [{"gap_mm": 7.62}, {"series": "R9"}, {"label": True}])

# ---------------- LEFT: QSPI flash + BOOTSEL ----------------
P(place="U2", relative_to="U1", side="left", gap_mm=45.72, mirror="y", align="pin:U1.56=U2.1")
C("U1.56", [{"gap_mm": 35.56}, {"shunt_up": "R6"}, {"gap_mm": 5.08}, {"shunt_up": "R7"}, {"to": "U2.1"}])
P(place="SW1", relative_to="R6", side="above", gap_mm=7.62, rotation=90, align="pin:R6.2=SW1.1")
for u1pin, u2pin in [(52, 6), (53, 5), (55, 2), (54, 3), (51, 7)]:
    C(f"U1.{u1pin}", [{"to": f"U2.{u2pin}"}])

# ---------------- LEFT: crystal ----------------
P(place="Y1", relative_to="U1", side="left", gap_mm=17.78, rotation=270, align="pin:U1.21=Y1.3")
C("U1.21", [{"gap_mm": 5.08}, {"series": "R1"}, {"shunt_down": "C2"}, {"to": "Y1.3"}])
C("U1.20", [{"gap_mm": 33.02}, {"shunt_down": "C1"}, {"to": "Y1.1"}])

# ---------------- LEFT: SWD ----------------
P(place="J2", relative_to="Y1", side="below", gap_mm=12.7, mirror="y")
C("U1.24", [{"label": True}])
C("U1.25", [{"label": True}])

# ---------------- TOP: decoupling bank ----------------
P(place="C10", relative_to="U1", side="above", gap_mm=15.24)
for a, b in [("C10", "C9"), ("C9", "C8"), ("C8", "C7"), ("C7", "C6"), ("C6", "C5")]:
    P(place=b, relative_to=a, side="right", gap_mm=5.08)
for a, b in [("C10", "C14"), ("C14", "C15"), ("C15", "C16"), ("C16", "C17")]:
    P(place=b, relative_to=a, side="left", gap_mm=5.08)
P(place="C11", relative_to="C5", side="right", gap_mm=12.7)
P(place="C12", relative_to="C11", side="right", gap_mm=5.08)
P(place="C13", relative_to="C12", side="right", gap_mm=5.08)

spec["draw"] = draw
spec["board"] = {"layers": 2, "fab_profile": "jlcpcb_2layer", "size_mm": [52, 62], "origin_mm": [0, 0]}

out = HERE / "rp2040_min.spec.json"
out.write_text(json.dumps(spec, indent=1))
print(f"wrote {out}: {len(spec['parts'])} parts, {len(spec['nets'])} nets, {len(draw)} draw entries")
