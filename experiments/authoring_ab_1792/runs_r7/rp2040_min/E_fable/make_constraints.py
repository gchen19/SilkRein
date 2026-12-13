"""Arm E — agent-decided board floorplan. 64 x 54 mm, origin top-left, every footprint locked.
Frame: U1 (QFN-56) at (26,27) rot 270 => GPIO0-11 on its top edge (J3 along the top), GPIO18-29 on
its bottom edge (J4 along the bottom), GPIO12-17/XTAL/SWD/RUN on the left, QSPI/USB/VREG on the right."""
import json
F = []
def fix(ref, x, y, rot, why=""):
    F.append({"ref": ref, "x_mm": x, "y_mm": y, "rotation_deg": rot, "lock": True, "reason": why})
# headers on the long edges (0.1" rows, pin 1 of J3 at the right so GPIO0 sits over the MCU's GPIO0 corner)
fix("J3", 52.0, 3.0, 270, "GPIO0-15 header, top edge, pin 1 right")
fix("J4", 3.8, 51.0, 90, "GPIO16-29 header, bottom edge, pin 1 left")
fix("U1", 26.0, 27.0, 270, "RP2040: GPIO0-11 up, GPIO18-29 down, QSPI/USB right")
# top-edge decoupling (IOVDD pins 10 and 1 are on the top edge after the rotation)
fix("C5", 25.0, 20.6, 90, "100n IOVDD pin 10")
fix("C14", 30.4, 21.2, 0, "1u IOVDD pin 1 (corner)")
# left edge: crystal cluster on XIN/XOUT, then caps for IOVDD22 / DVDD23
fix("Y1", 16.6, 26.6, 180, "crystal: pin1 XIN top-right faces U1.20")
fix("C1", 17.9, 22.6, 90, "15p on XIN above the crystal")
fix("C2", 13.0, 29.4, 270, "15p on XTAL_R")
fix("R1", 16.6, 33.2, 180, "1k XOUT series, pad1 east")
fix("C6", 20.0, 29.4, 270, "100n IOVDD pin 22")
fix("C11", 17.4, 30.4, 270, "100n DVDD pin 23 (1V1)")
# bottom edge
fix("C7", 25.0, 33.4, 270, "100n IOVDD pin 33")
fix("C8", 31.0, 33.6, 0, "100n IOVDD pin 42 (corner)")
fix("R9", 30.6, 36.4, 270, "330R GPIO25 -> LED")
fix("D1", 30.6, 40.0, 90, "status LED, anode up")
# right edge: QSPI exits up-right to the flash, USB pair straight right, caps below the USB channel
fix("C9", 34.0, 26.2, 180, "100n IOVDD49/USB_VDD48")
fix("C10", 31.6, 30.6, 270, "100n VREG_VIN44/ADC_AVDD43")
fix("C13", 34.4, 30.8, 180, "1u VREG_VOUT45 (1V1)")
fix("C12", 34.6, 33.0, 180, "100n 1V1")
fix("R4", 38.0, 27.6, 0, "27R USB_DP series")
fix("R5", 38.0, 29.8, 0, "27R USB_DM series")
fix("U4", 44.0, 34.0, 0, "USBLC6 between R4/R5 and the receptacle")
fix("J1", 59.5, 36.0, 90, "USB-C on the right edge, opening flush")
fix("R2", 51.0, 39.0, 180, "5k1 CC1 pull-down")
fix("R3", 51.0, 33.0, 180, "5k1 CC2 pull-down")
# flash + BOOTSEL top-right
fix("U2", 39.5, 17.5, 0, "W25Q16 pins 1-4 face the MCU's QSPI edge")
fix("R7", 35.0, 12.2, 270, "10k QSPI_SS pull-up, pad2 toward U2.1")
fix("R6", 44.0, 12.6, 0, "1k QSPI_SS -> BOOTSEL")
fix("SW1", 52.5, 12.0, 0, "BOOTSEL button, pads on its left")
# LDO bottom-right under the receptacle
fix("U3", 57.0, 47.0, 270, "AMS1117 pins face up toward VBUS")
fix("C3", 50.5, 44.4, 270, "10u VBUS in")
fix("C4", 50.5, 49.2, 270, "10u 3V3 out")
fix("C15", 45.6, 17.0, 270, "100n at U2 VCC")
fix("C16", 11.36, 7.0, 270, "100n at J3 3V3 pin")
fix("C17", 39.36, 47.0, 90, "100n at J4 3V3 pin")
fix("R10", 57.5, 3.0, 0, "1k power LED")
fix("D2", 61.5, 3.0, 180, "power LED, anode west")
# SWD + RUN on the left
fix("J2", 3.0, 32.0, 0, "SWD header, left edge")
fix("R8", 12.0, 38.0, 90, "10k RUN pull-up")
fix("SW2", 9.0, 44.0, 0, "RUN button, pads on its left")
json.dump({"version": 1, "fixed": F}, open("rp2040_min.constraints.json", "w"), indent=1)
refs = {p["ref"] for p in json.load(open("rp2040_min.spec.json"))["parts"]}
have = {f["ref"] for f in F}
print(len(F), "fixed; missing:", sorted(refs - have), "extra:", sorted(have - refs))
