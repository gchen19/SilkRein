"""Generate the SR-1798 40+ part A/B specs (stock KiCad 10 symbols/footprints only).

Deterministic: re-running rewrites byte-identical specs. Each spec is checked
against the stock symbol pin lists (every referenced pin exists, no pin on two nets).
"""
import json, re
from pathlib import Path

SYM = Path("/home/user/.local/opt/AppDir/share/kicad/symbols")
R0603, C0603, C0805 = "Resistor_SMD:R_0603_1608Metric", "Capacitor_SMD:C_0603_1608Metric", "Capacitor_SMD:C_0805_2012Metric"
LED0603 = "LED_SMD:LED_0603_1608Metric"
HDR = "Connector_PinHeader_2.54mm:PinHeader_1x{:02d}_P2.54mm_Vertical"


def pins_of(lib_id):
    lib, name = lib_id.split(":")
    t = (SYM / f"{lib}.kicad_symdir" / f"{name}.kicad_sym").read_text()
    pins = set(re.findall(r'\(pin \w+ \w+.*?\(number "([^"]*)"', t, re.S))
    m = re.search(r'\(extends "([^"]+)"\)', t)
    return pins or pins_of(f"{lib}:{m.group(1)}")


class Spec:
    def __init__(self, comment, layers=2):
        self.parts, self.nets = [], {}
        self.d = {"_comment": comment, "board": {"layers": layers, "fab_profile": "jlcpcb_2layer"}}

    def part(self, ref, value, symbol, footprint, **kw):
        self.parts.append({"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **kw})

    def conn(self, net, *nodes):
        self.nets.setdefault(net, [])
        for n in nodes:
            ref, pin = n.split(".")
            self.nets[net].append([ref, pin])

    def write(self, path):
        seen, syms = {}, {p["ref"]: p["symbol"] for p in self.parts}
        for net, nodes in self.nets.items():
            for ref, pin in nodes:
                assert ref in syms, (net, ref)
                assert pin in pins_of(syms[ref]), (net, ref, pin, syms[ref])
                assert (ref, pin) not in seen, ((ref, pin), net, seen.get((ref, pin)))
                seen[(ref, pin)] = net
        self.d["parts"] = self.parts
        self.d["nets"] = [{"name": k, "nodes": v} for k, v in self.nets.items()]
        Path(path).write_text(json.dumps(self.d, indent=1) + "\n")
        print(path, len(self.parts), "parts", len(self.nets), "nets", len(seen), "pin-connections")


def rp2040():
    s = Spec("RP2040 minimal board after the Raspberry Pi 'Hardware design with RP2040' minimal design: "
             "QSPI flash, 12 MHz crystal, USB-C device + USBLC6 ESD, 5V->3V3 LDO, internal 1V1 core regulator, "
             "BOOTSEL/RUN buttons, status+power LEDs, SWD and GPIO headers. 2-layer. SR-1798.")
    s.part("U1", "RP2040", "MCU_RaspberryPi:RP2040", "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm")
    s.part("U2", "W25Q16JVSS", "Memory_Flash:W25Q16JVSS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm")
    s.part("U3", "AMS1117-3.3", "Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    s.part("U4", "USBLC6-2SC6", "Power_Protection:USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6")
    s.part("Y1", "12MHz", "Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm")
    s.part("J1", "USB_C", "Connector:USB_C_Receptacle_USB2.0_16P", "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal", role="connector")
    s.part("J2", "SWD", "Connector_Generic:Conn_01x03", HDR.format(3), role="connector")
    s.part("J3", "GPIO_A", "Connector_Generic:Conn_01x20", HDR.format(20), role="connector")
    s.part("J4", "GPIO_B", "Connector_Generic:Conn_01x18", HDR.format(18), role="connector")
    s.part("SW1", "BOOTSEL", "Switch:SW_Push", "Button_Switch_SMD:SW_SPST_TL3342")
    s.part("SW2", "RUN", "Switch:SW_Push", "Button_Switch_SMD:SW_SPST_TL3342")
    s.part("D1", "GREEN", "Device:LED", LED0603)
    s.part("D2", "RED", "Device:LED", LED0603)
    for ref, val in [("R1", "1k"), ("R2", "5.1k"), ("R3", "5.1k"), ("R4", "27"), ("R5", "27"), ("R6", "1k"),
                     ("R7", "10k"), ("R8", "10k"), ("R9", "330"), ("R10", "1k")]:
        s.part(ref, val, "Device:R", R0603)
    caps = [("C1", "15pF"), ("C2", "15pF"), ("C3", "10uF"), ("C4", "10uF")] + \
           [(f"C{i}", "100nF") for i in range(5, 13)] + [("C13", "1uF"), ("C14", "1uF"), ("C15", "100nF"), ("C16", "100nF"), ("C17", "100nF")]
    for ref, val in caps:
        s.part(ref, val, "Device:C", C0805 if val == "10uF" else C0603)

    s.conn("VBUS", "J1.A4", "J1.A9", "J1.B4", "J1.B9", "U4.5", "U3.3", "C3.1", "J3.19", "J4.17")
    s.conn("GND", "J1.A1", "J1.A12", "J1.B1", "J1.B12", "J1.SH", "U4.2", "U3.1", "U1.57", "U1.19", "U2.4",
           "Y1.2", "Y1.4", "R2.2", "R3.2", "SW1.2", "SW2.2", "D1.1", "D2.1", "J2.2", "J3.18", "J3.20", "J4.16", "J4.18",
           *[f"C{i}.2" for i in range(1, 18)])
    s.conn("+3V3", "U3.2", "C4.1", "U1.1", "U1.10", "U1.22", "U1.33", "U1.42", "U1.49", "U1.43", "U1.44", "U1.48",
           "U2.8", "R7.1", "R8.1", "R10.1", "J3.17", "J4.15", *[f"C{i}.1" for i in (5, 6, 7, 8, 9, 10, 14, 15, 16, 17)])
    s.conn("+1V1", "U1.45", "U1.23", "U1.50", "C11.1", "C12.1", "C13.1")
    s.conn("QSPI_SS", "U1.56", "U2.1", "R7.2", "R6.1")
    s.conn("BOOTSEL", "R6.2", "SW1.1")
    s.conn("QSPI_SCLK", "U1.52", "U2.6")
    s.conn("QSPI_SD0", "U1.53", "U2.5")
    s.conn("QSPI_SD1", "U1.55", "U2.2")
    s.conn("QSPI_SD2", "U1.54", "U2.3")
    s.conn("QSPI_SD3", "U1.51", "U2.7")
    s.conn("XIN", "U1.20", "Y1.1", "C1.1")
    s.conn("XOUT", "U1.21", "R1.1")
    s.conn("XTAL_R", "R1.2", "Y1.3", "C2.1")
    s.conn("USB_DP", "U1.47", "R4.1")
    s.conn("USB_DM", "U1.46", "R5.1")
    s.conn("USB_CONN_DP", "R4.2", "J1.A6", "J1.B6", "U4.1", "U4.6")
    s.conn("USB_CONN_DM", "R5.2", "J1.A7", "J1.B7", "U4.3", "U4.4")
    s.conn("CC1", "J1.A5", "R2.1")
    s.conn("CC2", "J1.B5", "R3.1")
    s.conn("RUN", "U1.26", "R8.2", "SW2.1", "J4.14")
    s.conn("SWCLK", "U1.24", "J2.1")
    s.conn("SWDIO", "U1.25", "J2.3")
    s.conn("GPIO25", "U1.37", "R9.1")
    s.conn("LED_STAT", "R9.2", "D1.2")
    s.conn("LED_PWR", "R10.2", "D2.2")
    gpio_pin = {**{g: 2 + g for g in range(0, 8)}, **{g: 3 + g for g in range(8, 16)},
                **{g: 11 + g for g in range(16, 22)}, 22: 34, 23: 35, 24: 36, 26: 38, 27: 39, 28: 40, 29: 41}
    for i, g in enumerate(range(16)):
        s.conn(f"GPIO{g}", f"U1.{gpio_pin[g]}", f"J3.{i + 1}")
    for i, g in enumerate([16, 17, 18, 19, 20, 21, 22, 23, 24, 26, 27, 28, 29]):
        s.conn(f"GPIO{g}", f"U1.{gpio_pin[g]}", f"J4.{i + 1}")
    s.write("specs/rp2040_min.spec.json")


def afe4ch():
    s = Spec("4-channel analog front end: per channel RC input filter + BAT54S rail clamp -> MCP6004 non-inverting "
             "gain-of-2 stage -> anti-alias RC -> ADS1115 (I2C). 5 V in, 3V3 LDO, power LED. 2-layer. SR-1798.")
    s.part("U1", "MCP6004", "Amplifier_Operational:MCP6004", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm")
    s.part("U2", "ADS1115", "Analog_ADC:ADS1115IDGS", "Package_SO:TSSOP-10_3x3mm_P0.5mm")
    s.part("U3", "AMS1117-3.3", "Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    s.part("J1", "ANALOG_IN", "Connector_Generic:Conn_01x05", HDR.format(5), role="connector")
    s.part("J2", "HOST", "Connector_Generic:Conn_01x05", HDR.format(5), role="connector")
    s.part("D1", "PWR", "Device:LED", LED0603)
    s.part("R17", "1k", "Device:R", R0603)          # power LED
    s.part("R18", "4.7k", "Device:R", R0603)        # SDA pull-up
    s.part("R19", "4.7k", "Device:R", R0603)        # SCL pull-up
    s.part("R20", "10k", "Device:R", R0603)         # ALERT pull-up
    s.part("C9", "100nF", "Device:C", C0603)        # op-amp decoupling
    s.part("C10", "100nF", "Device:C", C0603)       # ADC decoupling
    s.part("C11", "10uF", "Device:C", C0805)        # LDO in
    s.part("C12", "10uF", "Device:C", C0805)        # LDO out
    # MCP6004 units: A out1 -2 +3 | B +5 -6 out7 | C out8 -9 +10 | D +12 -13 out14 ; V+ 4, V- 11
    unit = {0: ("3", "2", "1"), 1: ("5", "6", "7"), 2: ("10", "9", "8"), 3: ("12", "13", "14")}
    for ch in range(4):
        n = ch + 1
        rin, rf, rg, rout = f"R{4 * ch + 1}", f"R{4 * ch + 2}", f"R{4 * ch + 3}", f"R{4 * ch + 4}"
        cin, caa, dcl = f"C{2 * ch + 1}", f"C{2 * ch + 2}", f"D{ch + 2}"
        for ref, val in [(rin, "10k"), (rf, "10k"), (rg, "10k"), (rout, "1k")]:
            s.part(ref, val, "Device:R", R0603)
        s.part(cin, "100nF", "Device:C", C0603)
        s.part(caa, "10nF", "Device:C", C0603)
        s.part(dcl, "BAT54S", "Diode:BAT54S", "Package_TO_SOT_SMD:SOT-23")
        pos, neg, out = unit[ch]
        s.conn(f"AIN{n}_RAW", f"J1.{n}", f"{rin}.1")
        s.conn(f"AIN{n}_F", f"{rin}.2", f"{cin}.1", f"U1.{pos}", f"{dcl}.3")
        s.conn(f"FB{n}", f"U1.{neg}", f"{rf}.2", f"{rg}.1")
        s.conn(f"AMP{n}", f"U1.{out}", f"{rf}.1", f"{rout}.1")
        s.conn(f"ADC{n}", f"{rout}.2", f"{caa}.1", f"U2.{4 + ch}")
    s.conn("+5V", "J2.1", "U3.3", "C11.1")
    s.conn("+3V3", "U3.2", "C12.1", "U1.4", "C9.1", "U2.8", "C10.1", "R17.1", "R18.1", "R19.1", "R20.1",
           *[f"D{ch + 2}.2" for ch in range(4)])
    s.conn("GND", "J1.5", "J2.2", "U3.1", "U1.11", "U2.3", "U2.1", "D1.1", "C9.2", "C10.2", "C11.2", "C12.2",
           *[f"R{4 * ch + 3}.2" for ch in range(4)], *[f"C{2 * ch + 1}.2" for ch in range(4)],
           *[f"C{2 * ch + 2}.2" for ch in range(4)], *[f"D{ch + 2}.1" for ch in range(4)])
    s.conn("LED_PWR", "R17.2", "D1.2")
    s.conn("SDA", "U2.9", "R18.2", "J2.3")
    s.conn("SCL", "U2.10", "R19.2", "J2.4")
    s.conn("ALERT", "U2.2", "R20.2", "J2.5")
    s.write("specs/afe4ch.spec.json")


def daq_node():
    """SR-1810: ~89-part 4-layer system board — RP2040 core (as rp2040_min) + LMR33630 12->5 V buck
    + diode-ORed USB VBUS + one 4-channel AFE / ADS1115 on the MCU's I2C (GPIO4/5), ALERT on GPIO22,
    buck power-good on GPIO23. One 3V3 LDO feeds everything."""
    s = Spec("DAQ node: RP2040 core + LMR33630 12V->5V buck (USB VBUS diode-ORed onto +5V) + 4-channel "
             "analog front end (MCP6004 + ADS1115 on I2C). 4-layer. SR-1810.", layers=4)
    s.d["board"]["fab_profile"] = "jlcpcb_4layer"
    # ---- MCU core (refs as rp2040_min) ----
    s.part("U1", "RP2040", "MCU_RaspberryPi:RP2040", "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm")
    s.part("U2", "W25Q16JVSS", "Memory_Flash:W25Q16JVSS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm")
    s.part("U3", "AMS1117-3.3", "Regulator_Linear:AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    s.part("U4", "USBLC6-2SC6", "Power_Protection:USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6")
    s.part("Y1", "12MHz", "Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm")
    s.part("J1", "USB_C", "Connector:USB_C_Receptacle_USB2.0_16P", "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal", role="connector")
    s.part("J2", "SWD", "Connector_Generic:Conn_01x03", HDR.format(3), role="connector")
    s.part("J3", "GPIO_A", "Connector_Generic:Conn_01x20", HDR.format(20), role="connector")
    s.part("J4", "GPIO_B", "Connector_Generic:Conn_01x18", HDR.format(18), role="connector")
    s.part("SW1", "BOOTSEL", "Switch:SW_Push", "Button_Switch_SMD:SW_SPST_TL3342")
    s.part("SW2", "RUN", "Switch:SW_Push", "Button_Switch_SMD:SW_SPST_TL3342")
    s.part("D1", "GREEN", "Device:LED", LED0603)
    s.part("D2", "RED", "Device:LED", LED0603)
    for ref, val in [("R1", "1k"), ("R2", "5.1k"), ("R3", "5.1k"), ("R4", "27"), ("R5", "27"), ("R6", "1k"),
                     ("R7", "10k"), ("R8", "10k"), ("R9", "330"), ("R10", "1k")]:
        s.part(ref, val, "Device:R", R0603)
    caps = [("C1", "15pF"), ("C2", "15pF"), ("C3", "10uF"), ("C4", "10uF")] + \
           [(f"C{i}", "100nF") for i in range(5, 13)] + [("C13", "1uF"), ("C14", "1uF"), ("C15", "100nF"), ("C16", "100nF"), ("C17", "100nF")]
    for ref, val in caps:
        s.part(ref, val, "Device:C", C0805 if val == "10uF" else C0603)
    # ---- power: 12 V buck + VBUS OR-ing ----
    s.part("J5", "VIN_12V", "Connector_Generic:Conn_01x02", HDR.format(2), role="connector")
    s.part("U5", "LMR33630ADDA", "Regulator_Switching:LMR33630ADDA", "Package_SO:Texas_HSOP-8-1EP_3.9x4.9mm_P1.27mm_ThermalVias")
    s.part("D3", "SS34", "Diode:SS34", "Diode_SMD:D_SMA")
    s.part("L1", "8.2uH", "Device:L", "Inductor_SMD:L_Bourns_SRN6045TA")
    for ref, val, fp in [("C20", "10uF/25V", "Capacitor_SMD:C_1206_3216Metric"), ("C21", "220nF", C0603),
                         ("C22", "100nF", C0603), ("C23", "1uF", C0603),
                         ("C24", "22uF", "Capacitor_SMD:C_1206_3216Metric"), ("C25", "22uF", "Capacitor_SMD:C_1206_3216Metric")]:
        s.part(ref, val, "Device:C", fp)
    for ref, val in [("R20", "100k"), ("R21", "24.9k"), ("R22", "100k")]:
        s.part(ref, val, "Device:R", R0603)
    # ---- AFE (as afe4ch, refs offset) ----
    s.part("U6", "MCP6004", "Amplifier_Operational:MCP6004", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm")
    s.part("U7", "ADS1115", "Analog_ADC:ADS1115IDGS", "Package_SO:TSSOP-10_3x3mm_P0.5mm")
    s.part("J6", "ANALOG_IN", "Connector_Generic:Conn_01x05", HDR.format(5), role="connector")
    s.part("C40", "100nF", "Device:C", C0603)
    s.part("C41", "100nF", "Device:C", C0603)
    for ref, val in [("R50", "4.7k"), ("R51", "4.7k"), ("R52", "10k")]:
        s.part(ref, val, "Device:R", R0603)
    unit = {0: ("3", "2", "1"), 1: ("5", "6", "7"), 2: ("10", "9", "8"), 3: ("12", "13", "14")}
    afe_gnd, afe_3v3 = [], []
    for ch in range(4):
        n = ch + 1
        rin, rf, rg, rout = f"R{30 + 4 * ch}", f"R{31 + 4 * ch}", f"R{32 + 4 * ch}", f"R{33 + 4 * ch}"
        cin, caa, dcl = f"C{30 + 2 * ch}", f"C{31 + 2 * ch}", f"D{4 + ch}"
        for ref, val in [(rin, "10k"), (rf, "10k"), (rg, "10k"), (rout, "1k")]:
            s.part(ref, val, "Device:R", R0603)
        s.part(cin, "100nF", "Device:C", C0603)
        s.part(caa, "10nF", "Device:C", C0603)
        s.part(dcl, "BAT54S", "Diode:BAT54S", "Package_TO_SOT_SMD:SOT-23")
        pos, neg, out = unit[ch]
        s.conn(f"AIN{n}_RAW", f"J6.{n}", f"{rin}.1")
        s.conn(f"AIN{n}_F", f"{rin}.2", f"{cin}.1", f"U6.{pos}", f"{dcl}.3")
        s.conn(f"FB{n}", f"U6.{neg}", f"{rf}.2", f"{rg}.1")
        s.conn(f"AMP{n}", f"U6.{out}", f"{rf}.1", f"{rout}.1")
        s.conn(f"ADC{n}", f"{rout}.2", f"{caa}.1", f"U7.{4 + ch}")
        afe_gnd += [f"{rg}.2", f"{cin}.2", f"{caa}.2", f"{dcl}.1"]
        afe_3v3 += [f"{dcl}.2"]
    # ---- nets ----
    s.conn("VBUS", "J1.A4", "J1.A9", "J1.B4", "J1.B9", "U4.5", "D3.2")
    s.conn("+5V", "D3.1", "U3.3", "C3.1", "J3.19", "J4.17", "L1.2", "C24.1", "C25.1", "R20.1")
    s.conn("VIN_12V", "J5.1", "U5.2", "U5.3", "C20.1", "C21.1")
    s.conn("SW", "U5.8", "C22.2", "L1.1")
    s.conn("BOOT", "U5.7", "C22.1")
    s.conn("BUCK_VCC", "U5.6", "C23.1")
    s.conn("BUCK_FB", "U5.5", "R20.2", "R21.1")
    s.conn("PWR_GOOD", "U5.4", "R22.2", "U1.35")
    s.conn("GND", "J1.A1", "J1.A12", "J1.B1", "J1.B12", "J1.SH", "U4.2", "U3.1", "U1.57", "U1.19", "U2.4",
           "Y1.2", "Y1.4", "R2.2", "R3.2", "SW1.2", "SW2.2", "D1.1", "D2.1", "J2.2", "J3.18", "J3.20", "J4.16", "J4.18",
           *[f"C{i}.2" for i in range(1, 18)],
           "J5.2", "U5.1", "U5.9", "C20.2", "C21.2", "C23.2", "C24.2", "C25.2", "R21.2",
           "J6.5", "U6.11", "U7.3", "U7.1", "C40.2", "C41.2", *afe_gnd)
    s.conn("+3V3", "U3.2", "C4.1", "U1.1", "U1.10", "U1.22", "U1.33", "U1.42", "U1.49", "U1.43", "U1.44", "U1.48",
           "U2.8", "R7.1", "R8.1", "R10.1", "J3.17", "J4.15", *[f"C{i}.1" for i in (5, 6, 7, 8, 9, 10, 14, 15, 16, 17)],
           "R22.1", "U6.4", "C40.1", "U7.8", "C41.1", "R50.1", "R51.1", "R52.1", *afe_3v3)
    s.conn("+1V1", "U1.45", "U1.23", "U1.50", "C11.1", "C12.1", "C13.1")
    s.conn("QSPI_SS", "U1.56", "U2.1", "R7.2", "R6.1")
    s.conn("BOOTSEL", "R6.2", "SW1.1")
    s.conn("QSPI_SCLK", "U1.52", "U2.6")
    s.conn("QSPI_SD0", "U1.53", "U2.5")
    s.conn("QSPI_SD1", "U1.55", "U2.2")
    s.conn("QSPI_SD2", "U1.54", "U2.3")
    s.conn("QSPI_SD3", "U1.51", "U2.7")
    s.conn("XIN", "U1.20", "Y1.1", "C1.1")
    s.conn("XOUT", "U1.21", "R1.1")
    s.conn("XTAL_R", "R1.2", "Y1.3", "C2.1")
    s.conn("USB_DP", "U1.47", "R4.1")
    s.conn("USB_DM", "U1.46", "R5.1")
    s.conn("USB_CONN_DP", "R4.2", "J1.A6", "J1.B6", "U4.1", "U4.6")
    s.conn("USB_CONN_DM", "R5.2", "J1.A7", "J1.B7", "U4.3", "U4.4")
    s.conn("CC1", "J1.A5", "R2.1")
    s.conn("CC2", "J1.B5", "R3.1")
    s.conn("RUN", "U1.26", "R8.2", "SW2.1", "J4.14")
    s.conn("SWCLK", "U1.24", "J2.1")
    s.conn("SWDIO", "U1.25", "J2.3")
    s.conn("GPIO25", "U1.37", "R9.1")
    s.conn("LED_STAT", "R9.2", "D1.2")
    s.conn("LED_PWR", "R10.2", "D2.2")
    s.conn("SDA", "U1.6", "U7.9", "R50.2")
    s.conn("SCL", "U1.7", "U7.10", "R51.2")
    s.conn("ALERT", "U1.34", "U7.2", "R52.2")
    gpio_pin = {**{g: 2 + g for g in range(0, 8)}, **{g: 3 + g for g in range(8, 16)},
                **{g: 11 + g for g in range(16, 22)}, 24: 36, 26: 38, 27: 39, 28: 40, 29: 41}
    for i, g in enumerate(range(16)):
        if g not in (4, 5):             # GPIO4/5 are the on-board I2C; J3.5/J3.6 stay unconnected
            s.conn(f"GPIO{g}", f"U1.{gpio_pin[g]}", f"J3.{i + 1}")
    for i, g in enumerate([16, 17, 18, 19, 20, 21, 22, 23, 24, 26, 27, 28, 29]):
        if g not in (22, 23):           # GPIO22 = ALERT, GPIO23 = PWR_GOOD; J4.7/J4.8 stay unconnected
            s.conn(f"GPIO{g}", f"U1.{gpio_pin[g]}", f"J4.{i + 1}")
    s.write("specs/daq_node.spec.json")


if __name__ == "__main__":
    rp2040()
    afe4ch()
    daq_node()
