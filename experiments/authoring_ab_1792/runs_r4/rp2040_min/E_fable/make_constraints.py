"""Arm E — the BOARD layout: every footprint locked at a pose I chose.

Board 52 x 62 mm, origin top-left, KiCad y grows DOWN.  Floorplan (a Pico-style
double-row-header board):
  * J3 (GPIO0..15 + power) down the LEFT edge, pin 1 at the top; J4 (GPIO16..29 + RUN +
    power) down the RIGHT edge rotated 180 so pin 1 (GPIO16) is at the bottom — that matches
    the RP2040's pad order (GPIO0..11 on its left side, GPIO18..29 climbing its right side).
  * Top strip: USB-C J1 on the top edge (mating face at the edge), ESD array U4 and the
    27 R series resistors R4/R5 between J1 and U1's USB pads (top side of the QFN), CC
    pull-downs R2/R3 beside the CC pads; QSPI flash U2 top-left of U1 rotated so its
    SS/SD1/SD2 pins face the QFN's QSPI pads with BOOTSEL SW1 + R6 + pull-up R7 beside it;
    LDO U3 + C3/C4 in the top-right corner (its tab = 3V3 faces J4's 3V3 pin), power LED
    D2/R10 under it.
  * U1 centred at (25, 25). Board v2 (after the first route left 5 nets unconnected): the
    100 nF decaps sit ABOVE and BELOW the QFN's pad rows at the four corners, never beside the
    side pads, so the 14 pads per side escape straight left/right to J3/J4 through an empty
    channel; D1/R9 moved next to J4 for the same reason. The top corridor stays clear for the
    QSPI + USB escapes.
  * Crystal Y1 directly under XIN/XOUT with C1/C2 flanking it and R1 inline on XOUT;
    the three +1V1 caps under that; RUN pull-up R8 + SW2 lower right; status LED D1/R9
    off GPIO25 on the right; SWD header J2 centred on the bottom edge.
"""
import json, pathlib

HERE = pathlib.Path(__file__).resolve().parent
fixed = []
def F(ref, x, y, rot=0.0, reason=""):
    fixed.append({"ref": ref, "x_mm": x, "y_mm": y, "rotation_deg": float(rot), "lock": True,
                  "layer": "F.Cu", "reason": reason})

# edges / connectors
F("J3", 2.54, 6.0, 0, "GPIO_A header, left edge, pin 1 top")
F("J4", 49.46, 56.0, 180, "GPIO_B header, right edge, pin 1 bottom (matches QFN pad order)")
F("J1", 29.0, 3.1, 180, "USB-C on the top edge, mating face at the edge")
F("J2", 22.0, 59.5, 90, "SWD header along the bottom edge")
# MCU + flash + crystal
F("U1", 25.0, 25.0, 0, "RP2040 centre")
F("U2", 17.3, 9.5, 90, "QSPI flash: pins 1-4 (SS/SD1/SD2/GND) face the QFN's QSPI pads")
F("R7", 14.0, 16.0, 0, "QSPI_SS pull-up beside U2 pin 1")
F("SW1", 9.4, 8.0, 0, "BOOTSEL beside the flash")
F("R6", 10.0, 14.0, 0, "BOOTSEL 1k between SW1 and the SS net")
F("Y1", 25.5, 33.0, 0, "12 MHz crystal under XIN/XOUT")
F("C1", 21.5, 33.5, 90, "XIN load cap")
F("C2", 29.5, 34.5, 90, "XTAL_R load cap")
F("R1", 31.5, 31.0, 0, "1k series on XOUT")
# USB front end
F("R4", 26.5, 14.0, 0, "27 R on D+ between J1 and U1")
F("R5", 26.5, 16.5, 0, "27 R on D- between J1 and U1")
F("U4", 31.5, 13.0, 0, "USBLC6 ESD at the connector D+/D- pads")
F("R2", 33.5, 16.5, 0, "CC1 5k1")
F("R3", 37.5, 16.5, 0, "CC2 5k1")
# power
F("U3", 40.5, 5.5, 0, "AMS1117 LDO top-right; tab (3V3) toward J4")
F("C3", 39.0, 12.5, 0, "10 uF on VBUS at the LDO input")
F("C4", 43.5, 12.5, 0, "10 uF on 3V3 at the LDO output")
F("D2", 42.5, 16.5, 0, "power LED")
F("R10", 42.5, 19.5, 0, "power LED resistor")
# decoupling ring (+3V3)
F("C5", 18.5, 18.5, 0, "IOVDD pin 1 decap")
F("C6", 18.5, 31.0, 0, "IOVDD pin 10 decap")
F("C7", 30.5, 19.0, 0, "IOVDD pin 42 decap")
F("C8", 35.5, 31.0, 0, "IOVDD pin 33 decap")
F("C9", 18.5, 34.5, 0, "decap, left-bottom")
F("C10", 36.5, 34.0, 90, "decap, right-bottom")
F("C14", 14.0, 34.5, 0, "IOVDD pin 22 decap")
F("C15", 35.0, 19.0, 0, "decap")
F("C16", 39.5, 31.0, 0, "decap (USB_VDD/ADC_AVDD side)")
F("C17", 14.0, 38.0, 0, "decap")
# +1V1
F("C13", 33.5, 34.0, 90, "1 uF on +1V1 (VREG_VOUT)")
F("C11", 25.5, 37.0, 0, "100 nF on +1V1 (DVDD)")
F("C12", 21.5, 37.0, 0, "100 nF on +1V1 (DVDD)")
# RUN / status LED
F("R8", 29.5, 38.5, 90, "RUN pull-up")
F("SW2", 36.0, 40.0, 0, "RUN button")
F("D1", 41.0, 25.0, 0, "status LED off GPIO25 (right side of U1)")
F("R9", 45.0, 25.0, 0, "status LED resistor")

doc = {"version": 1, "fixed": fixed}
out = HERE / "rp2040_min.constraints.json"
out.write_text(json.dumps(doc, indent=1))
print(f"wrote {out}: {len(fixed)} fixed refs")
