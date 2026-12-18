"""The boards the two PDN demos run on.

``ac_spec`` — an ESP32-C3 module (U2) on 3.3 V from an AMS1117 LDO (U1). Its
Wi-Fi bursts are the fast load step on +3V3; ``extra_caps`` adds the
decoupling the agent chooses, each cap bridging +3V3 to GND.

``dc_spec`` — a 5 V LED-strip splitter: power comes in on J1 and leaves on
three strip connectors (J2–J4), 1 A each, with a bulk cap on the input.
Connectors are JST XH SMD (3 A per contact).
"""
from __future__ import annotations

C0805 = "Capacitor_SMD:C_0805_2012Metric"
C0402 = "Capacitor_SMD:C_0402_1005Metric"
R0402 = "Resistor_SMD:R_0402_1005Metric"
XH3 = "Connector_JST:JST_XH_S3B-XH-SM4-TB_1x03-1MP_P2.50mm_Horizontal"

STRIPS = ("J2", "J3", "J4")
STRIP_A = 1.0


def ac_spec(extra_caps: list[tuple[str, str, str]] = ()) -> dict:
    """``extra_caps``: ``(ref, value, footprint)`` decoupling caps on +3V3."""
    parts = [
        {"ref": "J1", "value": "5V_IN", "symbol": "Connector_Generic:Conn_01x02",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "role": "connector"},
        {"ref": "U1", "value": "AMS1117-3.3", "symbol": "Regulator_Linear:AMS1117-3.3",
         "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2"},
        {"ref": "C1", "value": "10u", "symbol": "Device:C", "footprint": C0805},
        {"ref": "C2", "value": "10u", "symbol": "Device:C", "footprint": C0805},
        {"ref": "U2", "value": "ESP32-C3-WROOM-02", "symbol": "RF_Module:ESP32-C3-WROOM-02",
         "footprint": "RF_Module:ESP32-C3-WROOM-02"},
        {"ref": "R1", "value": "10k", "symbol": "Device:R", "footprint": R0402},
    ]
    v33 = [["U1", "2"], ["C2", "1"], ["U2", "1"], ["R1", "1"]]
    gnd = [["J1", "2"], ["U1", "1"], ["C1", "2"], ["C2", "2"], ["U2", "9"], ["U2", "19"]]
    for ref, value, fp in extra_caps:
        parts.append({"ref": ref, "value": value, "symbol": "Device:C", "footprint": fp})
        v33.append([ref, "1"])
        gnd.append([ref, "2"])
    return {"board": {"layers": 2, "size_mm": [50, 40]}, "parts": parts, "nets": [
        {"name": "+5V", "nodes": [["J1", "1"], ["U1", "3"], ["C1", "1"]]},
        {"name": "+3V3", "nodes": v33},
        {"name": "GND", "nodes": gnd},
        {"name": "EN", "nodes": [["R1", "2"], ["U2", "2"]]},
    ]}


def dc_spec(layers: int = 2) -> dict:
    conns = ("J1", *STRIPS)
    parts = [{"ref": r, "value": v, "symbol": "Connector_Generic:Conn_01x03", "footprint": XH3,
              "role": "connector"}
             for r, v in zip(conns, ("5V_IN", "STRIP_1", "STRIP_2", "STRIP_3"), strict=True)]
    parts.append({"ref": "C1", "value": "100u", "symbol": "Device:C_Polarized",
                  "footprint": "Capacitor_Tantalum_SMD:CP_EIA-7343-31_Kemet-D"})
    return {"board": {"layers": layers, "size_mm": [60, 25]}, "parts": parts, "nets": [
        {"name": "+5V", "nodes": [[r, "1"] for r in conns] + [["C1", "1"]]},
        {"name": "DATA", "nodes": [[r, "2"] for r in conns]},
        {"name": "GND", "nodes": [[r, "3"] for r in conns] + [["C1", "2"]]},
    ]}
