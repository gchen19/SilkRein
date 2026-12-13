"""SR-2004 — the example circuit for the post-round-4 arm-E check: an RS-485 sensor node.

ATmega328P (TQFP-32) + MAX485E, 12 V in -> 5 V LDO -> 3V3 LDO, AVCC through a ferrite
bead, 16 MHz crystal, 2x3 ISP header, a 6-pin sensor header (3V3 / I2C / INT / GND / 5V),
a 5-pin analog header with two RC-filtered inputs, a 4-way screw terminal (12 V, GND,
RS-485 A/B) with termination, bias and TVS, reset button, three LEDs. 45 parts, 2-layer.
Stock KiCad 10 symbols/footprints only. Deterministic; same checks as ../../make_specs.py
(every referenced pin exists, no pin on two nets). Not one of the round-2..4 circuits and
not used to develop any fix.

usage: make_circuit.py   (writes ../../specs/rs485_node.spec.json)
"""
import json, re
from pathlib import Path

SYM = Path("/home/user/.local/opt/AppDir/share/kicad/symbols")
R, C, C0805, C1206 = ("Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric",
                      "Capacitor_SMD:C_0805_2012Metric", "Capacitor_SMD:C_1206_3216Metric")
LED = "LED_SMD:LED_0603_1608Metric"
HDR = "Connector_PinHeader_2.54mm:PinHeader_{}_P2.54mm_Vertical"


def pins_of(lib_id):
    lib, name = lib_id.split(":")
    t = (SYM / f"{lib}.kicad_symdir" / f"{name}.kicad_sym").read_text()
    pins = set(re.findall(r'\(pin \w+ \w+.*?\(number "([^"]*)"', t, re.S))
    m = re.search(r'\(extends "([^"]+)"\)', t)
    return pins or pins_of(f"{lib}:{m.group(1)}")


parts, nets = [], {}


def part(ref, value, symbol, footprint, **kw):
    parts.append({"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **kw})


def conn(net, *nodes):
    nets.setdefault(net, [])
    for n in nodes:
        nets[net].append(n.split("."))


part("U1", "ATmega328P-A", "MCU_Microchip_ATmega:ATmega328P-A", "Package_QFP:TQFP-32_7x7mm_P0.8mm")
part("U2", "MAX485E", "Interface_UART:MAX485E", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
part("U3", "NCP1117-5.0", "Regulator_Linear:NCP1117-5.0_SOT223", "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
part("U4", "MCP1700-3302E", "Regulator_Linear:MCP1700x-330xxTT", "Package_TO_SOT_SMD:SOT-23")
part("Y1", "16MHz", "Device:Crystal", "Crystal:Crystal_SMD_5032-2Pin_5.0x3.2mm")
part("L1", "600R@100MHz", "Device:FerriteBead", "Inductor_SMD:L_0805_2012Metric")
part("J1", "PWR_RS485", "Connector_Generic:Conn_01x04",
     "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MPT-0,5-4-2.54_1x04_P2.54mm_Horizontal", role="connector")
part("J2", "ISP", "Connector_Generic:Conn_02x03_Odd_Even", HDR.format("2x03"), role="connector")
part("J3", "SENSOR", "Connector_Generic:Conn_01x06", HDR.format("1x06"), role="connector")
part("J4", "ANALOG", "Connector_Generic:Conn_01x05", HDR.format("1x05"), role="connector")
part("SW1", "RESET", "Switch:SW_Push", "Button_Switch_SMD:SW_SPST_TL3342")
part("D1", "SS14", "Device:D_Schottky", "Diode_SMD:D_SMA")
part("D2", "SMF12A", "Device:D_TVS", "Diode_SMD:D_SOD-323")
part("D3", "SMF12A", "Device:D_TVS", "Diode_SMD:D_SOD-323")
part("D4", "PWR", "Device:LED", LED)
part("D5", "STAT", "Device:LED", LED)
part("D6", "TX", "Device:LED", LED)
for ref, val in [("R1", "10k"), ("R2", "4.7k"), ("R3", "4.7k"), ("R4", "10k"), ("R5", "120"), ("R6", "680"),
                 ("R7", "680"), ("R8", "1k"), ("R9", "1k"), ("R10", "1k"), ("R11", "10k"), ("R12", "1k"),
                 ("R13", "1k"), ("R14", "10k")]:
    part(ref, val, "Device:R", R)
for ref, val, fp in [("C1", "22pF", C), ("C2", "22pF", C), ("C3", "100nF", C), ("C4", "100nF", C),
                     ("C5", "100nF", C), ("C6", "100nF", C), ("C7", "100nF", C), ("C8", "10uF", C1206),
                     ("C9", "10uF", C0805), ("C10", "1uF", C), ("C11", "1uF", C), ("C12", "100nF", C),
                     ("C13", "100nF", C), ("C14", "100nF", C)]:
    part(ref, val, "Device:C", fp)

conn("+12V", "J1.1", "D1.2")
conn("VIN", "D1.1", "C8.1", "U3.3")
conn("+5V", "U3.2", "C9.1", "U1.4", "U1.6", "C3.1", "C4.1", "L1.1", "U2.8", "C7.1", "R1.1", "R6.1", "R14.1",
     "J2.2", "J3.6", "J4.1", "U4.3", "C10.1", "R8.1", "D6.2")
conn("+3V3", "U4.2", "C11.1", "R2.1", "R3.1", "R4.1", "J3.1")
conn("AVCC", "L1.2", "U1.18", "C5.1")
conn("AREF", "U1.20", "C6.1")
conn("GND", "J1.2", "C8.2", "U3.1", "C9.2", "U1.3", "U1.5", "U1.21", "C3.2", "C4.2", "C5.2", "C6.2", "U2.5",
     "C7.2", "R7.2", "R11.2", "J2.6", "J3.5", "J4.5", "U4.1", "C10.2", "C11.2", "D4.1", "D5.1", "C1.2", "C2.2",
     "C12.2", "SW1.2", "D2.2", "D3.2", "C13.2", "C14.2")
conn("XTAL1", "U1.7", "Y1.1", "C1.1")
conn("XTAL2", "U1.8", "Y1.2", "C2.1")
conn("RESET", "U1.29", "R1.2", "C12.1", "SW1.1", "J2.5")
conn("MOSI", "U1.15", "J2.4")
conn("MISO", "U1.16", "J2.1")
conn("SCK", "U1.17", "J2.3")
conn("SDA", "U1.27", "R2.2", "J3.2")
conn("SCL", "U1.28", "R3.2", "J3.3")
conn("SENS_INT", "U1.32", "R4.2", "J3.4")
conn("RXD", "U1.30", "U2.1", "R14.2")
conn("TXD", "U1.31", "U2.4", "R10.1")
conn("TX_LED", "R10.2", "D6.1")
conn("RS485_DE", "U1.2", "U2.2", "U2.3", "R11.1")
conn("RS485_A", "U2.6", "R5.1", "R6.2", "D2.1", "J1.3")
conn("RS485_B", "U2.7", "R5.2", "R7.1", "D3.1", "J1.4")
conn("STAT", "U1.13", "R9.1")
conn("STAT_LED", "R9.2", "D5.2")
conn("PWR_LED", "R8.2", "D4.2")
conn("AIN0", "J4.2", "R12.1")
conn("AIN0_F", "R12.2", "C13.1", "U1.23")
conn("AIN1", "J4.3", "R13.1")
conn("AIN1_F", "R13.2", "C14.1", "U1.24")
conn("AIN2", "J4.4", "U1.25")

seen, syms = {}, {p["ref"]: p["symbol"] for p in parts}
for net, nodes in nets.items():
    for ref, pin in nodes:
        assert ref in syms, (net, ref)
        assert pin in pins_of(syms[ref]), (net, ref, pin, syms[ref])
        assert (ref, pin) not in seen, ((ref, pin), net, seen.get((ref, pin)))
        seen[(ref, pin)] = net
d = {"_comment": "RS-485 sensor node: ATmega328P (TQFP-32) + MAX485E; 12 V in (Schottky) -> NCP1117-5.0 -> "
                 "MCP1700-3.3; AVCC via ferrite bead; 16 MHz crystal; 2x3 ISP header; 6-pin sensor header "
                 "(3V3/I2C/INT/GND/5V); 5-pin analog header with two RC-filtered inputs; 4-way terminal "
                 "(12V/GND/A/B) with termination, bias and TVS; reset button; three LEDs. 2-layer. SR-2004.",
     "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
     "parts": parts, "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}
out = Path(__file__).resolve().parents[2] / "specs" / "rs485_node.spec.json"
out.write_text(json.dumps(d, indent=1) + "\n")
print(out, len(parts), "parts", len(nets), "nets", len(seen), "pin-connections")
