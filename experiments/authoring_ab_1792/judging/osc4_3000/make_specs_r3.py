"""SR-3000 round 3 — the fresh unseen sheets: real minimum circuits on chips and pin layouts
that no earlier round used, each on a four-pad crystal. Committed and frozen before any
round-3 variant exists.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/authoring_ab_1792/judging/osc4_3000/make_specs_r3.py
"""
from __future__ import annotations

import make_specs as base
from make_specs import C04, C06, C08, FB, HERE, LED, R04, SW, USBB, Spec

base.HERE = HERE / "r3"
IND = ("Device:L", "Inductor_SMD:L_0805_2012Metric")


def led(s, r, d, net, rail="+3V3", colour="GREEN", value="1k"):
    s.two(r, value, R04, rail, f"{d}_A")
    s.part(d, colour, LED)
    s.net(f"{d}_A", f"{d}.2")
    s.net(net, f"{d}.1")


def usbb(s, ref="J1", vbus="+5V", dm="USB_DM", dp="USB_DP"):
    s.part(ref, "USB_B", USBB, role="connector")
    s.net(vbus, f"{ref}.1")
    s.net(dm, f"{ref}.2")
    s.net(dp, f"{ref}.3")
    s.net("GND", f"{ref}.4", f"{ref}.SH")


def rp2350b():
    s = Spec("rp2350b", "RP2350B (QFN-80) core: 12 MHz crystal with the 1k damping R, QSPI flash, buck LX inductor, SWD, ADC header.")
    s.chip("U1", "RP2350B", ("MCU_RaspberryPi:RP2350B", "Package_DFN_QFN:QFN-80-1EP_10x10mm_P0.4mm_EP3.4x3.4mm"), {
        "+3V3": ["IOVDD", "QSPI_IOVDD", "USB_OTP_VDD", "ADC_AVDD", "VREG_VIN"], "+1V1": ["DVDD", "VREG_FB"],
        "VREG_AVDD": ["VREG_AVDD"], "GND": ["GND", "VREG_PGND"], "LX": ["VREG_LX"], "XIN": ["XIN"], "XOUT": ["XOUT"],
        "SWCLK": ["SWCLK"], "SWDIO": ["SWDIO"], "RUN": ["RUN"], "USB_DM": ["USB_DM"], "USB_DP": ["USB_DP"],
        "QSPI_SS": ["~{QSPI_SS}"], "QSPI_CLK": ["QSPI_SCLK"], "QSPI_D0": ["QSPI_SD0"], "QSPI_D1": ["QSPI_SD1"],
        "QSPI_D2": ["QSPI_SD2"], "QSPI_D3": ["QSPI_SD3"], "ADC0": ["GPIO40/ADC0"], "ADC1": ["GPIO41/ADC1"]})
    s.chip("U2", "W25Q128JVS", ("Memory_Flash:W25Q128JVS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"), {
        "+3V3": ["VCC"], "GND": ["GND"], "QSPI_SS": ["~{CS}"], "QSPI_CLK": ["CLK"], "QSPI_D0": ["DI/IO_{0}"],
        "QSPI_D1": ["DO/IO_{1}"], "QSPI_D2": ["~{WP}/IO_{2}"], "QSPI_D3": ["~{HOLD}/~{RESET}/IO_{3}"]})
    s.xtal("12MHz", "XIN", "XOUT", "C1", "C2", "15pF", damp=("R1", "1k"))
    s.decap("C3", "+3V3", "U1.5")
    s.decap("C4", "+3V3", "U1.29")
    s.decap("C5", "+3V3", "U1.60")
    s.decap("C6", "+3V3", "U2.8")
    s.decap("C7", "+1V1", "U1.32")
    s.two("L1", "3.3uH", IND, "LX", "+1V1")
    s.two("C8", "4.7uF", C06, "+1V1", "GND")
    s.two("C9", "4.7uF", C06, "+3V3", "GND")
    s.two("R2", "33", R04, "+3V3", "VREG_AVDD")
    s.two("C10", "4.7uF", C06, "VREG_AVDD", "GND")
    s.two("R3", "10k", R04, "+3V3", "RUN")
    s.two("SW1", "BOOT", SW, "QSPI_SS", "GND")
    s.hdr("J1", "SWD", "SWCLK", "SWDIO", "RUN", "GND")
    s.hdr("J2", "USB_ADC", "+3V3", "USB_DM", "USB_DP", "ADC0", "ADC1", "GND")
    return s


def stm32f072():
    s = Spec("stm32f072", "STM32F072C8 USB board: 8 MHz HSE with a 220R series R on OSC_OUT, BOOT0 strap, VDDA ferrite, SWD.")
    s.chip("U1", "STM32F072C8Ux", ("MCU_ST_STM32F0:STM32F072C8Ux", "Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm"), {
        "+3V3": ["VDD", "VDDIO2", "VBAT"], "VDDA": ["VDDA"], "GND": ["VSS", "VSSA"], "OSC_IN": ["PF0"], "OSC_OUT": ["PF1"],
        "NRST": ["NRST"], "BOOT0": ["BOOT0"], "SWDIO": ["PA13"], "SWCLK": ["PA14"], "USB_DM": ["PA11"], "USB_DP": ["PA12"],
        "TXD": ["PA9"], "RXD": ["PA10"], "LED": ["PC13"], "SCL": ["PB6"], "SDA": ["PB7"]})
    s.xtal("8MHz", "OSC_IN", "OSC_OUT", "C1", "C2", "12pF", damp=("R1", "220"))
    for i, pin in enumerate(("24", "48", "36"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("L1", "600R@100MHz", FB, "+3V3", "VDDA")
    s.decap("C6", "VDDA", "U1.9")
    s.two("R2", "10k", R04, "BOOT0", "GND")
    s.two("C7", "100nF", C04, "NRST", "GND")
    s.two("SW1", "RESET", SW, "NRST", "GND")
    led(s, "R3", "D1", "LED")
    s.two("R4", "4.7k", R04, "+3V3", "SCL")
    s.two("R5", "4.7k", R04, "+3V3", "SDA")
    s.hdr("J1", "SWD", "+3V3", "SWDIO", "SWCLK", "NRST", "GND")
    s.hdr("J2", "USB", "USB_DM", "USB_DP", "GND")
    s.hdr("J3", "IO", "TXD", "RXD", "SCL", "SDA", "GND")
    return s


def pic18f45k50():
    s = Spec("pic18f45k50", "PIC18F45K50 USB board: 12 MHz crystal with a 330R series R on OSC2, MCLR network, VUSB3V3 cap, ICSP.")
    s.chip("U1", "PIC18F45K50-I/PT", ("MCU_Microchip_PIC18:PIC18F45K50_QFP", "Package_QFP:TQFP-44_10x10mm_P0.8mm"), {
        "+5V": ["VDD"], "GND": ["VSS"], "OSC1": ["OSC1/CLKI/RA7"], "OSC2": ["OSC2/CLKO/RA6"], "MCLR": ["~{MCLR}/VPP/RE3"],
        "VUSB": ["VUSB3V3/VDDCORE"], "USB_DM": ["D-/IOCC4"], "USB_DP": ["D+/IOCC5"], "PGC": ["PGC/IOCB6/RB6"],
        "PGD": ["PGD/IOCB7/RB7"], "TXD": ["RC6/AN18/TX/CK/IOCC6"], "RXD": ["RC7/AN19/RX/DT/IOCC7"], "LED": ["RD0/AN20"],
        "BTN": ["RD1/AN21"], "AN0": ["AN0/C12IN0-/RA0"], "AN1": ["AN1/C12IN1-/CTCMP/RA1"]})
    s.xtal("12MHz", "OSC1", "OSC2", "C1", "C2", "18pF", damp=("R1", "330"))
    s.decap("C3", "+5V", "U1.28")
    s.decap("C4", "+5V", "U1.7")
    s.two("C5", "470nF", C06, "VUSB", "GND")
    s.two("C6", "10uF", C08, "+5V", "GND")
    s.two("R2", "10k", R04, "+5V", "MCLR_R")
    s.two("R3", "470", R04, "MCLR_R", "MCLR")
    s.two("C7", "100nF", C04, "MCLR_R", "GND")
    led(s, "R4", "D1", "LED", rail="+5V")
    s.two("R5", "10k", R04, "+5V", "BTN")
    s.two("SW1", "USER", SW, "BTN", "GND")
    usbb(s)
    s.hdr("J2", "ICSP", "MCLR", "+5V", "GND", "PGD", "PGC")
    s.hdr("J3", "IO", "TXD", "RXD", "AN0", "AN1", "GND")
    return s


def sc16is752():
    s = Spec("sc16is752", "SC16IS752 I2C dual UART: 14.7456 MHz crystal with a 100R series R on XTAL2, address straps, two UART headers.")
    s.chip("U1", "SC16IS752IPW", ("Interface_UART:SC16IS752IPW", "Package_SO:TSSOP-28_4.4x9.7mm_P0.65mm"), {
        "+3V3": ["VDD", "I2C/~{SPI}", "A0/~{CS}"], "GND": ["VSS"], "XTAL1": ["XTAL1"], "XTAL2": ["XTAL2"], "RESET": ["~{RESET}"],
        "IRQ": ["~{IRQ}"], "A1_STRAP": ["A1/SI"], "SCL": ["SCL/SCLK"], "SDA": ["SDA/VSS"], "TXA": ["TXA"], "RXA": ["RXA"],
        "RTSA": ["~{RTSA}"], "CTSA": ["~{CTSA}"], "TXB": ["TXB"], "RXB": ["RXB"], "RTSB": ["~{RTSB}"], "CTSB": ["~{CTSB}"],
        "LED0": ["GPIO0/~{DSRB}"]})
    s.xtal("14.7456MHz", "XTAL1", "XTAL2", "C1", "C2", "22pF", damp=("R1", "100"))
    s.decap("C3", "+3V3", "U1.8")
    s.two("C4", "4.7uF", C06, "+3V3", "GND")
    s.two("R2", "10k", R04, "+3V3", "RESET")
    s.two("C5", "100nF", C04, "RESET", "GND")
    s.two("R3", "10k", R04, "+3V3", "IRQ")
    s.two("R4", "4.7k", R04, "+3V3", "SCL")
    s.two("R5", "4.7k", R04, "+3V3", "SDA")
    s.two("R6", "10k", R04, "A1_STRAP", "GND")
    led(s, "R7", "D1", "LED0")
    s.hdr("J1", "I2C", "+3V3", "SCL", "SDA", "IRQ", "RESET", "GND")
    s.hdr("J2", "UARTA", "TXA", "RXA", "RTSA", "CTSA", "GND")
    s.hdr("J3", "UARTB", "TXB", "RXB", "RTSB", "CTSB", "GND")
    return s


def enc28j60():
    s = Spec("enc28j60", "ENC28J60 SPI Ethernet: 25 MHz crystal, RBIAS, VCAP, oscillator supply pins beside OSC1/OSC2, 49.9R terminations.")
    s.chip("U1", "ENC28J60-I/SO", ("Interface_Ethernet:ENC28J60x-SO", "Package_SO:SOIC-28W_7.5x17.9mm_P1.27mm"), {
        "+3V3": ["VDD", "VDDPLL", "VDDRX", "VDDTX", "VDDOSC"], "GND": ["VSS", "VSSPLL", "VSSRX", "VSSTX", "VSSOSC"],
        "OSC1": ["OSC1"], "OSC2": ["OSC2"], "RBIAS": ["RBIAS"], "VCAP": ["VCAP"], "RESET": ["~{RESET}"], "SI": ["SI"],
        "SO": ["SO"], "SCK": ["SCK"], "CS": ["~{CS}"], "INT": ["~{INT}"], "TPINP": ["TPIN+"], "TPINM": ["TPIN-"],
        "TPOUTP": ["TPOUT+"], "TPOUTM": ["TPOUT-"], "LEDA": ["LEDA"], "LEDB": ["LEDB"]})
    s.xtal("25MHz", "OSC1", "OSC2", "C1", "C2", "18pF")
    s.decap("C3", "+3V3", "U1.25")
    s.decap("C4", "+3V3", "U1.28")
    s.decap("C5", "+3V3", "U1.20")
    s.two("C6", "10uF", C08, "VCAP", "GND")
    s.two("R1", "2.32k", R04, "RBIAS", "GND")
    s.two("R2", "10k", R04, "+3V3", "RESET")
    s.two("R3", "10k", R04, "+3V3", "CS")
    s.two("R4", "49.9", R04, "TPOUTP", "TX_CT")
    s.two("R5", "49.9", R04, "TPOUTM", "TX_CT")
    s.two("L1", "600R@100MHz", FB, "+3V3", "TX_CT")
    s.two("R6", "49.9", R04, "TPINP", "RX_CT")
    s.two("R7", "49.9", R04, "TPINM", "RX_CT")
    s.two("C7", "10nF", C04, "RX_CT", "GND")
    s.hdr("J1", "SPI", "+3V3", "SCK", "SI", "SO", "CS", "INT", "RESET", "GND")
    s.hdr("J2", "MDI", "TPOUTP", "TPOUTM", "TPINP", "TPINM", "LEDA", "LEDB", "GND")
    return s


def ksz8081():
    s = Spec("ksz8081", "KSZ8081RNA RMII PHY module: 25 MHz crystal (XO above XI), REXT, 1.2 V cap, straps on headers.")
    s.chip("U1", "KSZ8081RNA", ("Interface_Ethernet:KSZ8081RNA", "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.5x2.5mm"), {
        "+3V3A": ["VDDA_3.3"], "+3V3": ["VDDIO"], "V1V2": ["VDD_1.2"], "GND": ["GND"], "XI": ["XI"], "XO": ["XO"],
        "REXT": ["REXT"], "TXEN": ["TXEN"], "TXD0": ["TXD0"], "TXD1": ["TXD1"], "RXD0": ["RXD0"], "RXD1": ["RXD1"],
        "CRS_DV": ["CRS_DV/PHYAD[1:0]"], "REF_CLK": ["REF_CLK"], "RXER": ["RXER"], "MDIO": ["MDIO"], "MDC": ["MDC"],
        "INTRP": ["INTRP"], "PHY_RST": ["~{RST}"], "TXP": ["TXP"], "TXM": ["TXM"], "RXP": ["RXP"], "RXM": ["RXM"],
        "LED0": ["LED0/ANEN_SPEED"]})
    s.xtal("25MHz", "XI", "XO", "C1", "C2", "22pF")
    s.two("L1", "600R@100MHz", FB, "+3V3", "+3V3A")
    s.decap("C3", "+3V3A", "U1.2")
    s.decap("C4", "+3V3", "U1.14")
    s.two("C5", "2.2uF", C06, "V1V2", "GND")
    s.two("C6", "22uF", C08, "+3V3A", "GND")
    s.two("R1", "6.49k", R04, "REXT", "GND")
    s.two("R2", "1k", R04, "+3V3", "MDIO")
    s.two("R3", "10k", R04, "+3V3", "PHY_RST")
    s.two("C7", "10uF", C08, "PHY_RST", "GND")
    s.two("R4", "1k", R04, "+3V3", "INTRP")
    led(s, "R5", "D1", "LED0")
    s.hdr("J1", "RMII", "+3V3", "GND", "TXD0", "TXD1", "TXEN", "RXD0", "RXD1", "CRS_DV", "RXER", "REF_CLK")
    s.hdr("J2", "MGMT", "MDIO", "MDC", "INTRP", "PHY_RST", "GND")
    s.hdr("J3", "MDI", "TXP", "TXM", "RXP", "RXM", "GND")
    return s


def fe1_1s():
    s = Spec("fe1_1s", "FE1.1s USB 2.0 hub: 12 MHz crystal (XOUT above XIN), REXT beside it, 3.3 V and 1.8 V caps, ports on headers.")
    s.chip("U1", "FE1.1s", ("Interface_USB:FE1.1s", "Package_SO:SSOP-28_3.9x9.9mm_P0.635mm"), {
        "+5V": ["VDD5"], "VD33": ["VD33_O", "VD33"], "VD18": ["VD18_O", "VD18"], "GND": ["VSS"], "XIN": ["XIN"],
        "XOUT": ["XOUT"], "REXT": ["REXT"], "UP_P": ["DPU"], "UP_M": ["DMU"], "VBUSM": ["VBUSM"], "XRST": ["~{XRSTJ}"],
        "BUSJ": ["BUSJ"], "OVCJ": ["OVCJ"], "D1_P": ["DP1"], "D1_M": ["DM1"], "D2_P": ["DP2"], "D2_M": ["DM2"], "D3_P": ["DP3"],
        "D3_M": ["DM3"], "D4_P": ["DP4"], "D4_M": ["DM4"], "LED1": ["LED1/EESCL"], "DRV": ["DRV"]})
    s.xtal("12MHz", "XIN", "XOUT", "C1", "C2", "20pF")
    s.decap("C3", "+5V", "U1.20")
    s.two("C4", "10uF", C08, "VD33", "GND")
    s.decap("C5", "VD33", "U1.13")
    s.two("C6", "10uF", C08, "VD18", "GND")
    s.decap("C7", "VD18", "U1.28")
    s.two("R1", "2.7k", R04, "REXT", "GND")
    s.two("R2", "100k", R04, "+5V", "VBUSM")
    s.two("R3", "100k", R04, "VBUSM", "GND")
    s.two("R4", "10k", R04, "VD33", "XRST")
    s.two("C8", "1uF", C04, "XRST", "GND")
    s.two("R5", "10k", R04, "VD33", "OVCJ")
    s.two("R6", "10k", R04, "BUSJ", "GND")
    s.two("R7", "330", R04, "LED1", "LED_A")
    s.part("D1", "GREEN", LED)
    s.net("LED_A", "D1.2")
    s.net("DRV", "D1.1")
    s.hdr("J1", "UP", "+5V", "UP_M", "UP_P", "GND")
    s.hdr("J2", "DN12", "+5V", "D1_M", "D1_P", "D2_M", "D2_P", "GND")
    s.hdr("J3", "DN34", "+5V", "D3_M", "D3_P", "D4_M", "D4_P", "GND")
    return s


def cc2500():
    s = Spec("cc2500", "CC2500 2.4 GHz transceiver: 26 MHz crystal, 56k RBIAS under it, discrete balun, SPI header, U.FL.")
    s.chip("U1", "CC2500", ("RF:CC2500", "Package_DFN_QFN:QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm"), {
        "+3V3": ["DVDD", "VDD_GUARD", "AVDD"], "GND": ["GND"], "XQ1": ["XOSC_Q1"], "XQ2": ["XOSC_Q2"], "RBIAS": ["RBIAS"],
        "DCOUPL": ["DCOUPL"], "SCLK": ["SCLK"], "SO": ["SO(GDO1)"], "CSN": ["~{CS}"], "SI": ["SI"], "GDO2": ["GDO2"],
        "GDO0": ["GDO0(ATEST)"], "RF_P": ["RF_P"], "RF_N": ["RF_N"]})
    s.xtal("26MHz", "XQ1", "XQ2", "C1", "C2", "27pF")
    s.decap("C3", "+3V3", "U1.4")
    s.decap("C4", "+3V3", "U1.9")
    s.decap("C5", "+3V3", "U1.18")
    s.two("C6", "100nF", C04, "DCOUPL", "GND")
    s.two("R1", "56k", R04, "RBIAS", "GND")
    s.two("C7", "100pF", C04, "RF_P", "BAL_P")
    s.two("C8", "100pF", C04, "RF_N", "BAL_N")
    s.two("L1", "1.2nH", ("Device:L", "Inductor_SMD:L_0402_1005Metric"), "BAL_P", "GND")
    s.two("L2", "1.2nH", ("Device:L", "Inductor_SMD:L_0402_1005Metric"), "BAL_N", "RF_OUT")
    s.two("C9", "1pF", C04, "BAL_P", "RF_OUT")
    s.two("C10", "1.8pF", C04, "RF_OUT", "GND")
    s.part("J2", "U.FL", ("Connector:Conn_Coaxial", "Connector_Coaxial:U.FL_Hirose_U.FL-R-SMT-1_Vertical"), role="connector")
    s.net("RF_OUT", "J2.1")
    s.net("GND", "J2.2")
    s.two("R2", "10k", R04, "+3V3", "CSN")
    s.hdr("J1", "SPI", "+3V3", "SCLK", "SI", "SO", "CSN", "GDO0", "GDO2", "GND")
    return s


def ft4232h():
    s = Spec("ft4232h", "FT4232H quad UART: 12 MHz crystal (pins 10 mm apart), REF, VREGOUT/VCORE cap, VPHY/VPLL ferrites, EEPROM pull.")
    s.chip("U1", "FT4232HL", ("Interface_USB:FT4232H", "Package_QFP:LQFP-64_10x10mm_P0.5mm"), {
        "+3V3": ["VCCIO", "VREGIN"], "VPHY": ["VPHY"], "VPLL": ["VPLL"], "VCORE": ["VCORE", "VREGOUT"],
        "GND": ["GND", "AGND", "TEST"], "OSCI": ["OSCI"], "OSCO": ["OSCO"], "REF": ["REF"], "USB_DM": ["DM"], "USB_DP": ["DP"],
        "RESET": ["~{RESET}"], "EEDATA": ["EEDATA"], "TXDA": ["ADBUS0"], "RXDA": ["ADBUS1"], "TXDB": ["BDBUS0"],
        "RXDB": ["BDBUS1"], "TXDC": ["CDBUS0"], "RXDC": ["CDBUS1"], "TXDD": ["DDBUS0"], "RXDD": ["DDBUS1"]})
    s.xtal("12MHz", "OSCI", "OSCO", "C1", "C2", "27pF")
    s.decap("C3", "+3V3", "U1.20")
    s.decap("C4", "+3V3", "U1.56")
    s.two("L1", "600R@100MHz", FB, "+3V3", "VPHY")
    s.two("C5", "4.7uF", C06, "VPHY", "GND")
    s.two("L2", "600R@100MHz", FB, "+3V3", "VPLL")
    s.two("C6", "4.7uF", C06, "VPLL", "GND")
    s.two("C7", "3.3uF", C06, "VCORE", "GND")
    s.decap("C8", "VCORE", "U1.37")
    s.two("R1", "12k", R04, "REF", "GND")
    s.two("R2", "10k", R04, "+3V3", "RESET")
    s.two("R3", "10k", R04, "+3V3", "EEDATA")
    s.hdr("J1", "USB", "+3V3", "USB_DM", "USB_DP", "GND")
    s.hdr("J2", "AB", "TXDA", "RXDA", "TXDB", "RXDB", "GND")
    s.hdr("J3", "CD", "TXDC", "RXDC", "TXDD", "RXDD", "GND")
    return s


def mcp25625():
    s = Spec("mcp25625", "MCP25625 CAN controller + transceiver: 20 MHz crystal on the right edge, SPI pulls, 120R termination, 3.3 V VIO.")
    s.chip("U1", "MCP25625-E/SS", ("Interface_CAN_LIN:MCP25625x-x-SS", "Package_SO:SSOP-28_5.3x10.2mm_P0.65mm"), {
        "+3V3": ["V_{DD}", "V_{IO}"], "+5V": ["V_{DDA}"], "GND": ["GND", "V_{SS}", "STBY"], "OSC1": ["OSC1"], "OSC2": ["OSC2"],
        "SCK": ["SCK"], "MOSI": ["SI"], "MISO": ["SO"], "CS": ["~{CS}"], "INT": ["~{INT}"], "RESET": ["~{RESET}"],
        "TX0RTS": ["~{Tx0RTS}"], "CANH": ["CANH"], "CANL": ["CANL"], "CAN_RX": ["R_{XD}", "RxCAN"], "CAN_TX": ["T_{XD}", "TxCAN"]})
    s.xtal("20MHz", "OSC1", "OSC2", "C1", "C2", "18pF")
    s.decap("C3", "+3V3", "U1.19")
    s.decap("C4", "+3V3", "U1.1")
    s.decap("C5", "+5V", "U1.27")
    s.two("R1", "10k", R04, "+3V3", "CS")
    s.two("R2", "10k", R04, "+3V3", "RESET")
    s.two("R3", "10k", R04, "+3V3", "TX0RTS")
    s.two("R4", "60.4", R04, "CANH", "SPLIT")
    s.two("R5", "60.4", R04, "SPLIT", "CANL")
    s.two("C6", "4.7nF", C04, "SPLIT", "GND")
    s.two("C7", "10uF", C08, "+5V", "GND")
    led(s, "R6", "D1", "INT")
    s.hdr("J1", "SPI", "+3V3", "+5V", "SCK", "MOSI", "MISO", "CS", "INT", "RESET", "GND")
    s.hdr("J2", "CAN", "CANH", "CANL", "GND")
    return s


def pcm2902():
    s = Spec("pcm2902", "PCM2902 USB audio codec: 12 MHz crystal above five internal-supply caps on the same edge, line in/out, USB-B.")
    s.chip("U1", "PCM2902", ("Audio:PCM2902", "Package_SO:SSOP-28_5.3x10.2mm_P0.65mm"), {
        "+5V": ["VBUS"], "VDDI": ["VDDI"], "GND": ["DGND", "DGNDU", "AGNDC", "AGNDP", "AGNDX"], "XTI": ["XTI"], "XTO": ["XTO"],
        "VCCCI": ["VCCCI"], "VCOM": ["VCOM"], "VCCP1": ["VCCP1I"], "VCCP2": ["VCCP2I"], "VCCX": ["VCCXI"], "USB_DP_C": ["D+"],
        "USB_DM_C": ["D-"], "VINL": ["VINL"], "VINR": ["VINR"], "VOUTL": ["VOUTL"], "VOUTR": ["VOUTR"], "SSPND": ["~{SSPND}"]})
    s.net("VDDI", "U1.8", "U1.9")
    s.xtal("12MHz", "XTI", "XTO", "C1", "C2", "22pF")
    s.decap("C3", "+5V", "U1.3")
    for i, net in enumerate(("VDDI", "VCCCI", "VCOM", "VCCP1", "VCCP2", "VCCX"), 4):
        s.two(f"C{i}", "1uF" if net != "VCOM" else "10uF", C06, net, "GND")
    s.two("R1", "22", R04, "USB_DP", "USB_DP_C")
    s.two("R2", "22", R04, "USB_DM", "USB_DM_C")
    s.two("R3", "1.5k", R04, "VDDI", "USB_DP_C")
    s.two("C10", "1uF", C06, "LINE_L", "VINL")
    s.two("C11", "1uF", C06, "LINE_R", "VINR")
    s.two("C12", "10uF", C08, "VOUTL", "OUT_L")
    s.two("C13", "10uF", C08, "VOUTR", "OUT_R")
    usbb(s)
    s.hdr("J2", "LINE", "LINE_L", "LINE_R", "OUT_L", "OUT_R", "SSPND", "GND")
    return s


def lpc11u24():
    s = Spec("lpc11u24", "LPC11U24 USB MCU: 12 MHz crystal on the bottom right edge, USB series pair, ISP strap, SWD, I2C header.")
    s.chip("U1", "LPC11U24FBD48", ("MCU_NXP_LPC:LPC11U24FBD48-401", "Package_QFP:LQFP-48_7x7mm_P0.5mm"), {
        "+3V3": ["VDD"], "GND": ["VSS"], "XTALIN": ["XTALIN"], "XTALOUT": ["XTALOUT"], "RESET": ["PIO0_0"], "ISP": ["PIO0_1"],
        "USB_VBUS": ["PIO0_3"], "SCL": ["PIO0_4"], "SDA": ["PIO0_5"], "USB_CONN": ["PIO0_6"], "LED": ["PIO0_7"],
        "SWCLK": ["PIO0_10"], "SWDIO": ["PIO0_15"], "RXD": ["PIO0_18"], "TXD": ["PIO0_19"], "DP": ["USB_DP"], "DM": ["USB_DM"]})
    s.xtal("12MHz", "XTALIN", "XTALOUT", "C1", "C2", "18pF")
    s.decap("C3", "+3V3", "U1.8")
    s.decap("C4", "+3V3", "U1.44")
    s.two("R1", "33", R04, "USB_DP", "DP")
    s.two("R2", "33", R04, "USB_DM", "DM")
    s.two("R3", "1.5k", R04, "USB_CONN", "USB_DP")
    s.two("R4", "10k", R04, "+3V3", "ISP")
    s.two("SW1", "ISP", SW, "ISP", "GND")
    s.two("R5", "10k", R04, "+3V3", "RESET")
    s.two("R6", "4.7k", R04, "+3V3", "SCL")
    s.two("R7", "4.7k", R04, "+3V3", "SDA")
    led(s, "R8", "D1", "LED")
    usbb(s, vbus="USB_VBUS")
    s.hdr("J2", "SWD", "+3V3", "SWDIO", "SWCLK", "RESET", "GND")
    s.hdr("J3", "IO", "SCL", "SDA", "RXD", "TXD", "GND")
    return s


def ch32v305():
    s = Spec("ch32v305", "CH32V30x LQFP48 board: 8 MHz crystal on the bottom right edge, BOOT0 strap, VDDA ferrite, NRST button, SWD.")
    s.chip("U1", "CH32V303CBT6", ("MCU_WCH_RiscV:CH32V30xCxTx", "Package_QFP:LQFP-48_7x7mm_P0.5mm"), {
        "+3V3": ["VDD", "VBAT"], "VDDA": ["VDDA"], "GND": ["VSS", "VSSA"], "OSC_IN": ["OSC_IN"], "OSC_OUT": ["OSC_OUT"],
        "NRST": ["~{RST}"], "BOOT0": ["BOOT0"], "SWDIO": ["SWDIO"], "SWCLK": ["SWCLK"], "TXD": ["PA9"], "RXD": ["PA10"],
        "SCL": ["PB6"], "SDA": ["PB7"], "LED": ["PB15"], "BTN": ["PB14"], "MOSI": ["PA7"], "MISO": ["PA6"], "SCK": ["PA5"]})
    s.xtal("8MHz", "OSC_IN", "OSC_OUT", "C1", "C2", "20pF")
    for i, pin in enumerate(("24", "36", "48"), 3):
        s.decap(f"C{i}", "+3V3", f"U1.{pin}")
    s.two("L1", "600R@100MHz", FB, "+3V3", "VDDA")
    s.decap("C6", "VDDA", "U1.9")
    s.two("R1", "10k", R04, "BOOT0", "GND")
    s.two("R2", "10k", R04, "+3V3", "NRST")
    s.two("C7", "100nF", C04, "NRST", "GND")
    s.two("SW1", "USER", SW, "BTN", "GND")
    s.two("R3", "10k", R04, "+3V3", "BTN")
    led(s, "R4", "D1", "LED")
    s.hdr("J1", "SWD", "+3V3", "SWDIO", "SWCLK", "NRST", "GND")
    s.hdr("J2", "SPI", "+3V3", "SCK", "MISO", "MOSI", "GND")
    s.hdr("J3", "IO", "TXD", "RXD", "SCL", "SDA", "GND")
    return s


def dp83848():
    s = Spec("dp83848", "DP83848C RMII PHY: 25 MHz crystal at the foot of a 22-pin edge, RBIAS and PFB caps, 49.9R terminations.")
    s.chip("U1", "DP83848C", ("Interface_Ethernet:DP83848C", "Package_QFP:LQFP-48_7x7mm_P0.5mm"), {
        "+3V3": ["IOVDD33", "AVDD33"], "GND": ["IOGND", "DGND", "AGND"], "X1": ["X1"], "X2": ["X2"], "RBIAS": ["RBIAS"],
        "PFB": ["PFBOUT", "PFBIN1", "PFBIN2"], "TXD0": ["TXD_0"], "TXD1": ["TXD_1"], "TX_EN": ["TX_EN"], "RXD0": ["RXD_0/PHY_AD1"],
        "RXD1": ["RXD_1/PHY_AD2"], "CRS_DV": ["CRS/CRS_DV/LED_CFG"], "MII_MODE": ["RX_DV/MII_MODE"], "MDC": ["MDC"],
        "MDIO": ["MDIO"], "PHY_RST": ["~{RESET}"], "CLK25": ["25M_OUT"], "TDP": ["TD+"], "TDM": ["TD-"], "RDP": ["RD+"],
        "RDM": ["RD-"]})
    s.xtal("25MHz", "X1", "X2", "C1", "C2", "22pF")
    s.decap("C3", "+3V3", "U1.32")
    s.decap("C4", "+3V3", "U1.22")
    s.two("C5", "10uF", C08, "PFB", "GND")
    s.decap("C6", "PFB", "U1.18")
    s.two("R1", "4.87k", R04, "RBIAS", "GND")
    s.two("R2", "2.2k", R04, "+3V3", "MII_MODE")
    s.two("R3", "1.5k", R04, "+3V3", "MDIO")
    s.two("R4", "10k", R04, "+3V3", "PHY_RST")
    for i, n in enumerate(("TDP", "TDM", "RDP", "RDM"), 5):
        s.two(f"R{i}", "49.9", R04, "+3V3", n)
    s.hdr("J1", "RMII", "+3V3", "GND", "TXD0", "TXD1", "TX_EN", "RXD0", "RXD1", "CRS_DV", "CLK25")
    s.hdr("J2", "MGMT", "MDIO", "MDC", "PHY_RST", "GND")
    s.hdr("J3", "MDI", "TDP", "TDM", "RDP", "RDM", "GND")
    return s


if __name__ == "__main__":
    (base.HERE / "specs").mkdir(parents=True, exist_ok=True)
    for make in (rp2350b, stm32f072, pic18f45k50, sc16is752, enc28j60, ksz8081, fe1_1s, cc2500, ft4232h, mcp25625,
                 pcm2902, lpc11u24, ch32v305, dp83848):
        make().dump()
