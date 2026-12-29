"""#719: a small product on two sheets, written for the tests: a USB-C input with a regulator, and a
controller with a display connector and two equal lamp drivers."""
from __future__ import annotations

import json
from pathlib import Path

from tests._circuits_366 import written

_PARTS = """
J1 | USB-C | Connector:USB_C_Receptacle_USB2.0_14P |
  Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal
R1 | 5.1k
R2 | 5.1k
U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5
C1 | 1uF
C2 | 1uF
U2 | ATtiny1616 | MCU_Microchip_ATtiny:ATtiny1616-S | Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm
C3 | 100nF
J2 | UPDI | x3
R3 | 4.7k
R4 | 4.7k
J3 | DISPLAY | x4
Q1 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23
R5 | 100k
R6 | 330
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
Q2 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23
R7 | 100k
R8 | 330
D2 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
"""
_NETS = """
VBUS: J1.A4 J1.A9 J1.B4 J1.B9 U1.1 U1.3 C1.1
GND: J1.A1 J1.A12 J1.B1 J1.B12 R1.2 R2.2 U1.2 C1.2 C2.2 U2.20 C3.2 J2.3 J3.4 Q1.2 R5.2 Q2.2 R7.2
CC1: J1.A5 R1.1
CC2: J1.B5 R2.1
+3V3: U1.5 C2.1 U2.1 C3.1 J2.2 R3.1 R4.1 J3.3 R6.1 R8.1
UPDI: U2.16 J2.1
SDA: U2.10 R3.2 J3.1
SCL: U2.11 R4.2 J3.2
LAMP1: U2.2 Q1.1 R5.1
LAMP2: U2.3 Q2.1 R7.1
LAMP1_K: Q1.3 D1.1
LAMP1_A: R6.2 D1.2
LAMP2_K: Q2.3 D2.1
LAMP2_A: R8.2 D2.2
"""
_POWER = {"J1", "R1", "R2", "U1", "C1", "C2"}
BLOCKS = {
    "usb": ("USB-C input", ["J1", "R1", "R2"]),
    "ldo": ("3.3 V regulator", ["U1", "C1", "C2"]),
    "mcu": ("Controller", ["U2", "C3", "J2"]),
    "display": ("Display connector", ["J3", "R3", "R4"]),
    "lamp1": ("Lamp 1", ["Q1", "R5", "R6", "D1"]),
    "lamp2": ("Lamp 2", ["Q2", "R7", "R8", "D2"]),
}


def two_sheets(*, clusters: bool = True) -> dict:
    """The spec with its sheets, and its blocks unless ``clusters`` is off."""
    spec = written(_PARTS, _NETS)
    for p in spec["parts"]:
        p["sheet"] = "power" if p["ref"] in _POWER else "control"
    spec["sheets"] = [{"name": "power", "title": "Power input"},
                      {"name": "control", "title": "Controller and lamps"}]
    if clusters:
        spec["clusters"] = [{"name": k, "title": t, "parts": list(refs)}
                            for k, (t, refs) in BLOCKS.items()]
    return spec


def saved(folder: Path, spec: dict) -> str:
    path = folder / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return str(path)
