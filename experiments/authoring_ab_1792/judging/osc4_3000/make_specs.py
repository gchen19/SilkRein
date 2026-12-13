"""SR-3000 — the unseen sheets: one real minimum circuit per chip, each on a four-pad crystal.

No spec in the repo outside the first round's has a four-pad crystal the oscillator
motif takes, so these were written for the second judge round, and committed before
any head render of them existed. Nets are written by the stock symbol's pin NAME;
the pin numbers come from KiCad's own library.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/authoring_ab_1792/judging/osc4_3000/make_specs.py
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

HERE = Path(__file__).resolve().parent
CAT = SymbolCatalog()
C04 = ("Device:C", "Capacitor_SMD:C_0402_1005Metric")
C06 = ("Device:C", "Capacitor_SMD:C_0603_1608Metric")
C08 = ("Device:C", "Capacitor_SMD:C_0805_2012Metric")
R04 = ("Device:R", "Resistor_SMD:R_0402_1005Metric")
FB = ("Device:FerriteBead", "Inductor_SMD:L_0603_1608Metric")
LED = ("Device:LED", "LED_SMD:LED_0603_1608Metric")
SW = ("Switch:SW_Push", "Button_Switch_SMD:SW_SPST_TL3342")
XTAL24 = ("Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm")
LDO = ("Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
USBB = ("Connector:USB_B", "Connector_USB:USB_B_OST_USB-B1HSxx_Horizontal")


class Spec:
    def __init__(self, name, comment):
        self.name, self.comment, self.parts, self.nets = name, comment, [], {}

    def part(self, ref, value, lib, **kw):
        sym, fp = lib
        self.parts.append({"ref": ref, "value": value, "symbol": sym, "footprint": fp, **kw})

    def hdr(self, ref, value, *nets):
        n = len(nets)
        self.part(ref, value, (f"Connector_Generic:Conn_01x{n:02d}",
                  f"Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical"), role="connector")
        for i, net in enumerate(nets, 1):
            self.net(net, f"{ref}.{i}")

    def net(self, name, *pins):
        self.nets.setdefault(name, []).extend(p.split(".", 1) for p in pins)

    def two(self, ref, value, lib, a, b, **kw):
        self.part(ref, value, lib, **kw)
        self.net(a, f"{ref}.1")
        self.net(b, f"{ref}.2")

    def chip(self, ref, value, lib, named):
        """``named``: {net: [pin names]} — every pin of that name joins the net."""
        self.part(ref, value, lib)
        by = {}
        for num in CAT.pin_numbers(lib[0]):
            by.setdefault(CAT.pin_name(lib[0], num), []).append(num)
        for net, names in named.items():
            for nm in names:
                for num in by[nm]:
                    self.net(net, f"{ref}.{num}")

    def decap(self, ref, net, pin, value="100nF", lib=C04):
        self.two(ref, value, lib, net, "GND", decouples=pin)

    def xtal(self, value, xin, xout, c1, c2, load, damp=None, swap=False):
        """Y1 pads 1/3 on the legs, 2/4 grounded; ``damp`` = (ref, value) in the out leg."""
        self.part("Y1", value, XTAL24)
        a, b = ("Y1.3", "Y1.1") if swap else ("Y1.1", "Y1.3")
        self.net("GND", "Y1.2", "Y1.4")
        self.net(xin, a)
        far = xout
        if damp:
            far = "XTAL_R"
            self.two(damp[0], damp[1], R04, xout, far)
        self.net(far, b)
        self.two(c1, load, C04, xin, "GND")
        self.two(c2, load, C04, far, "GND")

    def ldo(self, ref, cin, cout):
        self.part(ref, "AMS1117-3.3", LDO)
        self.net("GND", f"{ref}.1")
        self.net("+3V3", f"{ref}.2")
        self.net("+5V", f"{ref}.3")
        self.two(cin, "10uF", C08, "+5V", "GND")
        self.two(cout, "10uF", C08, "+3V3", "GND")

    def dump(self):
        doc = {"_comment": self.comment, "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
               "parts": self.parts, "nets": [{"name": k, "nodes": v} for k, v in self.nets.items()]}
        (HERE / "specs" / f"{self.name}.spec.json").write_text(json.dumps(doc, indent=1) + "\n")


def atmega328p():
    s = Spec("atmega328p", "ATmega328P-AU minimum board: 16 MHz crystal, AVCC ferrite, ISP and serial headers.")
    s.chip("U1", "ATmega328P-AU", ("MCU_Microchip_ATmega:ATmega328P-A", "Package_QFP:TQFP-32_7x7mm_P0.8mm"), {
        "+5V": ["VCC"], "AVCC": ["AVCC"], "GND": ["GND"], "AREF": ["AREF"], "XTAL1": ["XTAL1/PB6"],
        "XTAL2": ["XTAL2/PB7"], "RESET": ["~{RESET}/PC6"], "RXD": ["PD0"], "TXD": ["PD1"],
        "MOSI": ["PB3"], "MISO": ["PB4"], "SCK": ["PB5"], "SDA": ["PC4"], "SCL": ["PC5"], "A0": ["PC0"], "A1": ["PC1"]})
    s.xtal("16MHz", "XTAL1", "XTAL2", "C1", "C2", "22pF")
    s.decap("C3", "+5V", "U1.4")
    s.decap("C4", "+5V", "U1.6")
    s.two("L1", "600R@100MHz", FB, "+5V", "AVCC")
    s.decap("C5", "AVCC", "U1.18")
    s.two("C6", "100nF", C04, "AREF", "GND")
    s.two("R1", "10k", R04, "+5V", "RESET")
    s.two("SW1", "RESET", SW, "RESET", "GND")
    s.two("R2", "1k", R04, "SCK", "LED_A")
    s.part("D1", "GREEN", LED)
    s.net("LED_A", "D1.2")
    s.net("GND", "D1.1")
    s.hdr("J1", "ISP", "MISO", "+5V", "SCK", "MOSI", "RESET", "GND")
    s.hdr("J2", "UART", "+5V", "RXD", "TXD", "GND")
    s.hdr("J3", "I2C_ADC", "SDA", "SCL", "A0", "A1", "+5V", "GND")
    return s


def atmega32u4():
    s = Spec("atmega32u4", "ATmega32U4 USB board: 16 MHz crystal, 22R USB series pair, UCAP, HWB strap, ISP header.")
    s.chip("U1", "ATmega32U4-AU", ("MCU_Microchip_ATmega:ATmega32U4-A", "Package_QFP:TQFP-44_10x10mm_P0.8mm"), {
        "+5V": ["VCC", "UVCC", "AVCC", "VBUS"], "GND": ["GND", "UGND"], "UCAP": ["UCAP"], "AREF": ["AREF"],
        "XTAL1": ["XTAL1"], "XTAL2": ["XTAL2"], "RESET": ["~{RESET}"], "HWB": ["~{HWB}/PE2"], "DM": ["D-"], "DP": ["D+"],
        "SCK": ["PB1"], "MOSI": ["PB2"], "MISO": ["PB3"], "SCL": ["PD0"], "SDA": ["PD1"], "RXD": ["PD2"], "TXD": ["PD3"]})
    s.xtal("16MHz", "XTAL1", "XTAL2", "C1", "C2", "22pF")
    for i, pin in enumerate(("14", "34", "24", "2"), 3):
        s.decap(f"C{i}", "+5V", f"U1.{pin}")
    s.two("C7", "1uF", C04, "UCAP", "GND")
    s.two("C8", "100nF", C04, "AREF", "GND")
    s.two("R1", "22", R04, "USB_DM", "DM")
    s.two("R2", "22", R04, "USB_DP", "DP")
    s.two("R3", "10k", R04, "+5V", "RESET")
    s.two("R4", "10k", R04, "HWB", "GND")
    s.two("SW1", "RESET", SW, "RESET", "GND")
    s.part("J1", "USB_B", USBB, role="connector")
    s.net("+5V", "J1.1")
    s.net("USB_DM", "J1.2")
    s.net("USB_DP", "J1.3")
    s.net("GND", "J1.4", "J1.SH")
    s.hdr("J2", "ISP", "MISO", "+5V", "SCK", "MOSI", "RESET", "GND")
    s.hdr("J3", "IO", "SDA", "SCL", "RXD", "TXD", "GND")
    return s


def nrf52832():
    s = Spec("nrf52832", "nRF52832 QFN48 (LDO mode): 32 MHz crystal, DEC caps, pi-network antenna match, SWD header.")
    s.chip("U1", "nRF52832-QFAA", ("MCU_Nordic:nRF52832-QFxx", "Package_DFN_QFN:QFN-48-1EP_6x6mm_P0.4mm_EP4.6x4.6mm"), {
        "+3V3": ["VDD"], "GND": ["VSS"], "DEC1": ["DEC1"], "DEC2": ["DEC2"], "DEC3": ["DEC3"], "DEC4": ["DEC4"],
        "XC1": ["XC1"], "XC2": ["XC2"], "ANT_PIN": ["ANT"], "SWDIO": ["SWDIO"], "SWDCLK": ["SWDCLK"],
        "RESET": ["P0.21/~{RESET}"], "TXD": ["P0.06"], "RXD": ["P0.08"], "BTN": ["P0.13"], "LED": ["P0.17"]})
    s.xtal("32MHz", "XC1", "XC2", "C1", "C2", "12pF")
    for i, pin in enumerate(("13", "36", "48"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("C6", "4.7uF", C06, "+3V3", "GND")
    s.two("C7", "100nF", C04, "DEC1", "GND")
    s.two("C8", "100pF", C04, "DEC3", "GND")
    s.two("C11", "100pF", C04, "DEC2", "GND")
    s.two("C9", "1uF", C04, "DEC4", "GND")
    s.two("L1", "3.9nH", ("Device:L", "Inductor_SMD:L_0402_1005Metric"), "ANT_PIN", "ANT_F")
    s.two("C10", "0.8pF", C04, "ANT_F", "GND")
    s.part("AE1", "2.4GHz", ("Device:Antenna", "RF_Antenna:Texas_SWRA117D_2.4GHz_Right"), role="connector")
    s.net("ANT_F", "AE1.1")
    s.two("R1", "10k", R04, "+3V3", "RESET")
    s.two("SW1", "USER", SW, "BTN", "GND")
    s.two("R2", "1k", R04, "LED", "LED_A")
    s.part("D1", "BLUE", LED)
    s.net("LED_A", "D1.2")
    s.net("GND", "D1.1")
    s.hdr("J1", "SWD", "+3V3", "SWDIO", "SWDCLK", "RESET", "GND")
    s.hdr("J2", "UART", "TXD", "RXD", "GND")
    return s


def lan8720a():
    s = Spec("lan8720a", "LAN8720A RMII Ethernet PHY module: 25 MHz crystal, straps, 49.9R terminations, MagJack by header.")
    s.chip("U1", "LAN8720A", ("Interface_Ethernet:LAN8720A", "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm"), {
        "+3V3A": ["VDD1A", "VDD2A"], "+3V3": ["VDDIO"], "GND": ["VSS"], "VDDCR": ["VDDCR"], "XTAL1": ["XTAL1/CLKIN"],
        "XTAL2": ["XTAL2"], "RBIAS": ["RBIAS"], "RXD0": ["RXD0/MODE0"], "RXD1": ["RXD1/MODE1"], "CRS_DV": ["CRS_DV/MODE2"],
        "MDIO": ["MDIO"], "MDC": ["MDC"], "REFCLK": ["~{INT}/REFCLKO"], "PHY_RST": ["~{RST}"], "TXEN": ["TXEN"],
        "TXD0": ["TXD0"], "TXD1": ["TXD1"], "TXP": ["TXP"], "TXN": ["TXN"], "RXP": ["RXP"], "RXN": ["RXN"],
        "LED1": ["LED1/REGOFF"], "LED2": ["LED2/~{INTSEL}"]})
    s.xtal("25MHz", "XTAL1", "XTAL2", "C1", "C2", "18pF")
    s.decap("C3", "+3V3A", "U1.19")
    s.decap("C4", "+3V3A", "U1.1")
    s.decap("C5", "+3V3", "U1.9")
    s.two("C6", "1uF", C04, "VDDCR", "GND")
    s.two("L1", "600R@100MHz", FB, "+3V3", "+3V3A")
    s.two("R1", "12.1k", R04, "RBIAS", "GND")
    for i, n in enumerate(("TXP", "TXN", "RXP", "RXN"), 2):
        s.two(f"R{i}", "49.9", R04, "+3V3A", n)
    s.two("R6", "1.5k", R04, "+3V3", "MDIO")
    s.two("R7", "10k", R04, "+3V3", "PHY_RST")
    s.two("R8", "10k", R04, "LED1", "GND")
    s.two("R9", "10k", R04, "LED2", "GND")
    s.hdr("J1", "RMII", "+3V3", "GND", "TXD0", "TXD1", "TXEN", "RXD0", "RXD1", "CRS_DV", "REFCLK", "MDIO", "MDC", "PHY_RST")
    s.hdr("J2", "MDI", "TXP", "TXN", "+3V3A", "RXP", "RXN", "GND")
    return s


def usb2514b():
    s = Spec("usb2514b", "USB2514B four-port hub: 24 MHz crystal, RBIAS, CRFILT/PLLFILT, bus-powered straps, ports on headers.")
    s.chip("U1", "USB2514B", ("Interface_USB:USB2514B_Bi", "Package_DFN_QFN:QFN-36-1EP_6x6mm_P0.5mm_EP3.7x3.7mm"), {
        "+3V3": ["VDD33", "VDDA33", "OCS_N1", "OCS_N2", "OCS_N3", "OCS_N4"], "GND": ["VSS", "TEST"], "XIN": ["XTALIN/CLKIN"],
        "XOUT": ["XTALOUT"], "CRFILT": ["CRFILT"], "PLLFILT": ["PLLFILT"], "RBIAS": ["RBIAS"], "HUB_RST": ["RESET_N"],
        "VBUS_DET": ["VBUS_DET"], "UP_M": ["USBDM_UP"], "UP_P": ["USBDP_UP"],
        "D1_M": ["USBDM_DN1/PRT_DIS_M1"], "D1_P": ["USBDP_DN1/PRT_DIS_P1"], "D2_M": ["USBDM_DN2/PRT_DIS_M2"],
        "D2_P": ["USBDP_DN2/PRT_DIS_P2"], "D3_M": ["USBDM_DN3/PRT_DIS_M3"], "D3_P": ["USBDP_DN3/PRT_DIS_P3"],
        "D4_M": ["USBDM_DN4/PRT_DIS_M4"], "D4_P": ["USBDP_DN4/PRT_DIS_P4"]})
    s.xtal("24MHz", "XIN", "XOUT", "C1", "C2", "18pF")
    for i, pin in enumerate(("5", "15", "29", "36"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("C7", "1uF", C04, "CRFILT", "GND")
    s.two("C8", "1uF", C04, "PLLFILT", "GND")
    s.two("R1", "12k", R04, "RBIAS", "GND")
    s.two("R2", "10k", R04, "+3V3", "HUB_RST")
    s.two("C9", "1uF", C04, "HUB_RST", "GND")
    s.two("R3", "100k", R04, "+5V", "VBUS_DET")
    s.two("R4", "100k", R04, "VBUS_DET", "GND")
    s.ldo("U2", "C10", "C11")
    s.hdr("J1", "UP", "+5V", "UP_M", "UP_P", "GND")
    s.hdr("J2", "DN12", "+5V", "D1_M", "D1_P", "D2_M", "D2_P", "GND")
    s.hdr("J3", "DN34", "+5V", "D3_M", "D3_P", "D4_M", "D4_P", "GND")
    return s


def mcp2515():
    s = Spec("mcp2515", "MCP2515 CAN controller with SN65HVD230 transceiver: 16 MHz crystal, SPI header, 120R termination.")
    s.chip("U1", "MCP2515-I/ST", ("Interface_CAN_LIN:MCP2515-xST", "Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm"), {
        "+3V3": ["VDD"], "GND": ["VSS"], "OSC1": ["OSC1"], "OSC2": ["OSC2"], "CAN_TX": ["TXCAN"], "CAN_RX": ["RXCAN"],
        "INT": ["~{INT}"], "SCK": ["SCK"], "MOSI": ["SI"], "MISO": ["SO"], "CS": ["~{CS}"], "RESET": ["~{RESET}"]})
    s.chip("U2", "SN65HVD230", ("Interface_CAN_LIN:SN65HVD230", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"), {
        "+3V3": ["VCC"], "GND": ["GND"], "CAN_TX": ["D"], "CAN_RX": ["R"], "CANH": ["CANH"], "CANL": ["CANL"], "RS": ["Rs"]})
    s.xtal("16MHz", "OSC1", "OSC2", "C1", "C2", "22pF")
    s.decap("C3", "+3V3", "U1.20")
    s.decap("C4", "+3V3", "U2.3")
    s.two("R1", "10k", R04, "+3V3", "RESET")
    s.two("R2", "10k", R04, "RS", "GND")
    s.two("R3", "120", R04, "CANH", "CANL")
    s.two("R4", "10k", R04, "+3V3", "CS")
    s.hdr("J1", "SPI", "+3V3", "SCK", "MOSI", "MISO", "CS", "INT", "GND")
    s.hdr("J2", "CAN", "CANH", "CANL", "GND")
    return s


def ch340g():
    s = Spec("ch340g", "CH340G USB-serial adapter: 12 MHz crystal, V3 cap, USB-B, TTL header, TX/RX LEDs.")
    s.chip("U1", "CH340G", ("Interface_USB:CH340G", "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm"), {
        "+5V": ["VCC"], "GND": ["GND"], "V3": ["V3"], "USB_DP": ["UD+"], "USB_DM": ["UD-"], "XI": ["XI"], "XO": ["XO"],
        "TXD": ["TXD"], "RXD": ["RXD"], "DTR": ["~{DTR}"], "RTS": ["~{RTS}"], "CTS": ["~{CTS}"]})
    s.xtal("12MHz", "XI", "XO", "C1", "C2", "22pF")
    s.decap("C3", "+5V", "U1.16")
    s.two("C4", "10uF", C08, "+5V", "GND")
    s.two("C5", "100nF", C04, "V3", "GND")
    for i, (net, col) in enumerate((("TXD", "GREEN"), ("RXD", "AMBER")), 1):
        s.two(f"R{i}", "1k", R04, "+5V", f"LED{i}_A")
        s.part(f"D{i}", col, LED)
        s.net(f"LED{i}_A", f"D{i}.2")
        s.net(net, f"D{i}.1")
    s.part("J1", "USB_B", USBB, role="connector")
    s.net("+5V", "J1.1")
    s.net("USB_DM", "J1.2")
    s.net("USB_DP", "J1.3")
    s.net("GND", "J1.4", "J1.SH")
    s.hdr("J2", "TTL", "+5V", "TXD", "RXD", "DTR", "RTS", "CTS", "GND")
    return s


def ft2232hl():
    s = Spec("ft2232hl", "FT2232HL JTAG/UART adapter: 12 MHz crystal, VPHY/VPLL ferrites, REF resistor, both channels on headers.")
    s.chip("U1", "FT2232HL", ("Interface_USB:FT2232HL", "Package_QFP:LQFP-64_10x10mm_P0.5mm"), {
        "+3V3": ["VCCIO", "VREGIN"], "VPHY": ["VPHY"], "VPLL": ["VPLL"], "VCORE": ["VCORE", "VREGOUT"],
        "GND": ["GND", "AGND", "TEST"], "OSCI": ["OSCI"], "OSCO": ["OSCO"], "REF": ["REF"], "USB_DM": ["DM"], "USB_DP": ["DP"],
        "RESET": ["~{RESET}"], "TCK": ["ADBUS0"], "TDI": ["ADBUS1"], "TDO": ["ADBUS2"], "TMS": ["ADBUS3"],
        "TXD": ["BDBUS0"], "RXD": ["BDBUS1"], "RTS": ["BDBUS2"], "CTS": ["BDBUS3"]})
    s.xtal("12MHz", "OSCI", "OSCO", "C1", "C2", "27pF")
    for i, pin in enumerate(("20", "31", "42", "56"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("L1", "600R@100MHz", FB, "+3V3", "VPHY")
    s.two("C7", "4.7uF", C06, "VPHY", "GND")
    s.two("L2", "600R@100MHz", FB, "+3V3", "VPLL")
    s.two("C8", "4.7uF", C06, "VPLL", "GND")
    s.two("C9", "3.3uF", C06, "VCORE", "GND")
    s.two("R1", "12k", R04, "REF", "GND")
    s.two("R2", "10k", R04, "+3V3", "RESET")
    s.ldo("U2", "C10", "C11")
    s.hdr("J1", "USB", "+5V", "USB_DM", "USB_DP", "GND")
    s.hdr("J2", "JTAG", "+3V3", "TCK", "TDI", "TDO", "TMS", "GND")
    s.hdr("J3", "UART", "TXD", "RXD", "RTS", "CTS", "GND")
    return s


def w5500():
    s = Spec("w5500", "W5500 SPI Ethernet: 25 MHz crystal, EXRES1, TOCAP, 1V2O, MDI on a header, SPI header.")
    s.chip("U1", "W5500", ("Interface_Ethernet:W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm"), {
        "+3V3": ["VDD", "AVDD", "PMODE0", "PMODE1", "PMODE2"], "GND": ["GND", "AGND", "RSVD"], "XI": ["XI/CLKIN"], "XO": ["XO"],
        "EXRES": ["EXRES1"], "TOCAP": ["TOCAP"], "V1V2": ["1V2O"], "TXP": ["TXP"], "TXN": ["TXN"], "RXP": ["RXP"], "RXN": ["RXN"],
        "SCS": ["~{SCS}"], "SCLK": ["SCLK"], "MISO": ["MISO"], "MOSI": ["MOSI"], "INT": ["~{INT}"], "RST": ["~{RST}"],
        "LINK": ["LINKLED"], "ACT": ["ACTLED"]})
    s.xtal("25MHz", "XI", "XO", "C1", "C2", "18pF")
    for i, pin in enumerate(("28", "4", "11", "21"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("C7", "4.7uF", C06, "TOCAP", "GND")
    s.two("C8", "10nF", C04, "V1V2", "GND")
    s.two("R1", "12.4k", R04, "EXRES", "GND")
    s.two("R2", "10k", R04, "+3V3", "RST")
    s.two("R3", "10k", R04, "+3V3", "SCS")
    s.two("C9", "10uF", C08, "+3V3", "GND")
    s.hdr("J1", "SPI", "+3V3", "SCS", "SCLK", "MISO", "MOSI", "INT", "RST", "GND")
    s.hdr("J2", "MDI", "TXP", "TXN", "RXP", "RXN", "LINK", "ACT", "+3V3", "GND")
    return s


def lpc1768():
    s = Spec("lpc1768", "LPC1768 LQFP100 minimum board: 12 MHz crystal, VDDA ferrite, SWD, UART0, CAN pins on a header.")
    s.chip("U1", "LPC1768FBD100", ("MCU_NXP_LPC:LPC1768FBD100", "Package_QFP:LQFP-100_14x14mm_P0.5mm"), {
        "+3V3": ["VDD(3V3)", "VDD(REG)(3V3)", "VBAT"], "VDDA": ["VDDA", "VREFP"], "GND": ["VSS", "VSSA", "VREFN"],
        "XTAL1": ["XTAL1"], "XTAL2": ["XTAL2"], "RESET": ["~{RESET}"], "SWDIO": ["TMS/SWDIO"], "SWCLK": ["TCK/SWDCLK"],
        "SWO": ["TDO/SWO"], "TXD0": ["P0[2]"], "RXD0": ["P0[3]"], "ISP": ["P2[10]"], "RD1": ["P0[0]"], "TD1": ["P0[1]"],
        "SDA": ["P0[27]"], "SCL": ["P0[28]"]})
    s.xtal("12MHz", "XTAL1", "XTAL2", "C1", "C2", "18pF")
    for i, pin in enumerate(("28", "54", "71", "96", "42", "84"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("L1", "600R@100MHz", FB, "+3V3", "VDDA")
    s.decap("C9", "VDDA", "U1.10")
    s.two("R1", "10k", R04, "+3V3", "RESET")
    s.two("SW1", "RESET", SW, "RESET", "GND")
    s.two("R2", "10k", R04, "+3V3", "ISP")
    s.two("SW2", "ISP", SW, "ISP", "GND")
    s.hdr("J1", "SWD", "+3V3", "SWDIO", "SWCLK", "SWO", "RESET", "GND")
    s.hdr("J2", "UART", "TXD0", "RXD0", "GND")
    s.hdr("J3", "IO", "RD1", "TD1", "SDA", "SCL", "+3V3", "GND")
    return s


def rp2350a():
    s = Spec("rp2350a", "RP2350A core: 12 MHz crystal with the 1k damping R, QSPI flash, buck LX inductor, SWD, USB header.")
    s.chip("U1", "RP2350A", ("MCU_RaspberryPi:RP2350A", "Package_DFN_QFN:QFN-60-1EP_7x7mm_P0.4mm_EP3.4x3.4mm"), {
        "+3V3": ["IOVDD", "QSPI_IOVDD", "USB_OTP_VDD", "ADC_AVDD", "VREG_VIN"], "+1V1": ["DVDD", "VREG_FB"],
        "VREG_AVDD": ["VREG_AVDD"], "GND": ["GND", "VREG_PGND"], "LX": ["VREG_LX"], "XIN": ["XIN"], "XOUT": ["XOUT"],
        "SWCLK": ["SWCLK"], "SWDIO": ["SWDIO"], "RUN": ["RUN"], "USB_DM": ["USB_DM"], "USB_DP": ["USB_DP"],
        "QSPI_SS": ["~{QSPI_SS}"], "QSPI_CLK": ["QSPI_SCLK"], "QSPI_D0": ["QSPI_SD0"], "QSPI_D1": ["QSPI_SD1"],
        "QSPI_D2": ["QSPI_SD2"], "QSPI_D3": ["QSPI_SD3"], "GPIO0": ["GPIO0"], "GPIO1": ["GPIO1"], "GPIO2": ["GPIO2"]})
    s.chip("U2", "W25Q32JVSS", ("Memory_Flash:W25Q32JVSS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"), {
        "+3V3": ["VCC"], "GND": ["GND"], "QSPI_SS": ["~{CS}"], "QSPI_CLK": ["CLK"], "QSPI_D0": ["DI/IO_{0}"],
        "QSPI_D1": ["DO/IO_{1}"], "QSPI_D2": ["~{WP}/IO_{2}"], "QSPI_D3": ["~{HOLD}/~{RESET}/IO_{3}"]})
    s.xtal("12MHz", "XIN", "XOUT", "C1", "C2", "15pF", damp=("R1", "1k"))
    for i, pin in enumerate(("1", "20", "38"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.decap("C6", "+3V3", "U2.8")
    s.decap("C7", "+1V1", "U1.23")
    s.two("L1", "3.3uH", ("Device:L", "Inductor_SMD:L_0805_2012Metric"), "LX", "+1V1")
    s.two("C8", "4.7uF", C06, "+1V1", "GND")
    s.two("C9", "4.7uF", C06, "+3V3", "GND")
    s.two("R2", "33", R04, "+3V3", "VREG_AVDD")
    s.two("C10", "4.7uF", C06, "VREG_AVDD", "GND")
    s.two("R3", "10k", R04, "+3V3", "RUN")
    s.hdr("J1", "SWD", "SWCLK", "SWDIO", "RUN", "GND")
    s.hdr("J2", "IO", "+3V3", "USB_DM", "USB_DP", "GPIO0", "GPIO1", "GPIO2", "GND")
    return s


def usb3300():
    s = Spec("usb3300", "USB3300 ULPI PHY module: 24 MHz crystal, RBIAS, 1.8 V and 3.3 V caps, ULPI bus on a header.")
    s.chip("U1", "USB3300-EZK", ("Interface_USB:USB3300-EZK", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.3x3.3mm"), {
        "+3V3": ["VDD3.3", "REG_EN"], "V1V8": ["VDD1.8", "VDDA1.8"], "GND": ["GND"], "XI": ["XI"], "XO": ["XO"],
        "RBIAS": ["RBIAS"], "VBUS": ["VBUS"], "ID": ["ID"], "USB_DP": ["DP"], "USB_DM": ["DM"], "RESET": ["RESET"],
        "NXT": ["NXT"], "DIR": ["DIR"], "STP": ["STP"], "CLK60": ["CLKOUT"], "D0": ["DATA0"], "D1": ["DATA1"], "D2": ["DATA2"],
        "D3": ["DATA3"], "D4": ["DATA4"], "D5": ["DATA5"], "D6": ["DATA6"], "D7": ["DATA7"]})
    s.xtal("24MHz", "XI", "XO", "C1", "C2", "20pF")
    for i, pin in enumerate(("6", "16", "25", "30"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("C7", "4.7uF", C06, "V1V8", "GND")
    s.decap("C8", "V1V8", "U1.15")
    s.decap("C9", "V1V8", "U1.29")
    s.two("R1", "12k", R04, "RBIAS", "GND")
    s.two("R2", "10k", R04, "RESET", "GND")
    s.hdr("J1", "ULPI", "CLK60", "D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7", "DIR", "NXT", "STP")
    s.hdr("J2", "PWR", "+3V3", "RESET", "GND")
    s.hdr("J3", "USB", "VBUS", "USB_DM", "USB_DP", "ID", "GND")
    return s


if __name__ == "__main__":
    (HERE / "specs").mkdir(exist_ok=True)
    for make in (atmega328p, atmega32u4, nrf52832, lan8720a, usb2514b, mcp2515, ch340g, ft2232hl, w5500, lpc1768,
                 rp2350a, usb3300):
        make().dump()
