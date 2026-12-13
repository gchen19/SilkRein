"""SR-3000 round 4 — the fresh unseen sheets: real minimum circuits on chips and pin layouts
that no earlier round used (rounds 1-3 are now all seen), each on a four-pad crystal.
Committed and frozen before any round-4 variant exists.

Cases the round-3 failures came from are written in on purpose: a series R on a crystal
leg (stm32g431, max14830, mcp2517fd), SPI / UART pins beside the crystal pins
(atmega1284p, esp32c3, mcp2517fd, max14830, sx1276) and Ethernet PHY / MAC parts
(dp83825i, enc424j600).

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/authoring_ab_1792/judging/osc4_3000/make_specs_r4.py
"""
from __future__ import annotations

import make_specs as base
from make_specs import C04, C06, C08, FB, HERE, LED, R04, SW, USBB, Spec

base.HERE = HERE / "r4"
IND = ("Device:L", "Inductor_SMD:L_0402_1005Metric")
COAX = ("Connector:Conn_Coaxial", "Connector_Coaxial:U.FL_Hirose_U.FL-R-SMT-1_Vertical")


def led(s, r, d, net, rail="+3V3", colour="GREEN", value="1k"):
    """Rail -> R -> LED -> ``net`` (the chip sinks it)."""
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


def coax(s, ref, net):
    s.part(ref, "U.FL", COAX, role="connector")
    s.net(net, f"{ref}.1")
    s.net("GND", f"{ref}.2")


def atsamd21e():
    s = Spec("atsamd21e", "ATSAMD21E18A (TQFP-32) USB board: 32.768 kHz crystal on PA00/PA01, VDDCORE cap, SWD, SPI and UART headers.")
    s.chip("U1", "ATSAMD21E18A-AU", ("MCU_Microchip_SAMD:ATSAMD21E18A-A", "Package_QFP:TQFP-32_7x7mm_P0.8mm"), {
        "+3V3": ["VDDANA", "VDDIN"], "VDDCORE": ["VDDCORE"], "GND": ["GND"], "XIN32": ["PA00"], "XOUT32": ["PA01"],
        "RESET": ["~{RESET}"], "SWCLK": ["PA30"], "SWDIO": ["PA31"], "USB_DM": ["PA24"], "USB_DP": ["PA25"],
        "A0": ["PA02"], "A1": ["PA03"], "MOSI": ["PA04"], "SCK": ["PA05"], "MISO": ["PA06"], "CS": ["PA07"],
        "TXD": ["PA10"], "RXD": ["PA11"], "LED": ["PA17"]})
    s.xtal("32.768kHz", "XIN32", "XOUT32", "C1", "C2", "12pF")
    s.decap("C3", "+3V3", "U1.30")
    s.decap("C4", "+3V3", "U1.9")
    s.two("C5", "1uF", C06, "VDDCORE", "GND")
    s.two("R1", "10k", R04, "+3V3", "RESET")
    s.two("C6", "100nF", C04, "RESET", "GND")
    s.two("SW1", "RESET", SW, "RESET", "GND")
    led(s, "R2", "D1", "LED")
    s.ldo("U2", "C7", "C8")
    usbb(s)
    s.hdr("J2", "SWD", "+3V3", "SWDIO", "SWCLK", "RESET", "GND")
    s.hdr("J3", "SPI", "MOSI", "MISO", "SCK", "CS", "GND")
    s.hdr("J4", "UART_ADC", "TXD", "RXD", "A0", "A1", "GND")
    return s


def atmega1284p():
    s = Spec("atmega1284p", "ATmega1284P-AU board: 16 MHz crystal between ~RESET and the UART pins PD0/PD1, SPI on PB5-7, AVCC ferrite.")
    s.chip("U1", "ATmega1284P-AU", ("MCU_Microchip_ATmega:ATmega1284P-A", "Package_QFP:TQFP-44_10x10mm_P0.8mm"), {
        "+5V": ["VCC"], "AVCC": ["AVCC"], "GND": ["GND"], "AREF": ["AREF"], "XTAL1": ["XTAL1"], "XTAL2": ["XTAL2"],
        "RESET": ["~{RESET}"], "RXD": ["PD0"], "TXD": ["PD1"], "MOSI": ["PB5"], "MISO": ["PB6"], "SCK": ["PB7"],
        "CS": ["PB4"], "SCL": ["PC0"], "SDA": ["PC1"], "LED": ["PB0"], "A0": ["PA0"], "A1": ["PA1"]})
    s.xtal("16MHz", "XTAL1", "XTAL2", "C1", "C2", "22pF")
    s.decap("C3", "+5V", "U1.5")
    s.decap("C4", "+5V", "U1.17")
    s.decap("C5", "+5V", "U1.38")
    s.two("L1", "600R@100MHz", FB, "+5V", "AVCC")
    s.decap("C6", "AVCC", "U1.27")
    s.two("C7", "100nF", C04, "AREF", "GND")
    s.two("R1", "10k", R04, "+5V", "RESET")
    s.two("SW1", "RESET", SW, "RESET", "GND")
    led(s, "R2", "D1", "LED", rail="+5V")
    s.two("R3", "4.7k", R04, "+5V", "SCL")
    s.two("R4", "4.7k", R04, "+5V", "SDA")
    s.hdr("J1", "ISP", "MISO", "+5V", "SCK", "MOSI", "RESET", "GND")
    s.hdr("J2", "UART", "+5V", "RXD", "TXD", "GND")
    s.hdr("J3", "IO", "SDA", "SCL", "A0", "A1", "CS", "GND")
    return s


def esp32c3():
    s = Spec("esp32c3", "ESP32-C3 (QFN-32) core: 40 MHz crystal beside U0RXD/U0TXD, external SPI flash, CHIP_EN RC, BOOT strap, LNA_IN pi match.")
    s.chip("U1", "ESP32-C3", ("MCU_Espressif:ESP32-C3", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.7x3.7mm"), {
        "+3V3": ["VDD3P3", "VDDA", "VDD3P3_RTC", "VDD3P3_CPU"], "VDD_SPI": ["VDD_SPI"], "GND": ["GND"],
        "XTAL_P": ["XTAL_P"], "XTAL_N": ["XTAL_N"], "CHIP_EN": ["CHIP_EN"], "BOOT": ["GPIO9"], "GPIO8": ["GPIO8"],
        "U0RXD": ["U0RXD"], "U0TXD": ["U0TXD"], "USB_DM": ["GPIO18"], "USB_DP": ["GPIO19"], "RF_IN": ["LNA_IN"],
        "FL_CS": ["SPICS0"], "FL_CLK": ["SPICLK"], "FL_D": ["SPID"], "FL_Q": ["SPIQ"], "FL_WP": ["SPIWP"], "FL_HD": ["SPIHD"]})
    s.chip("U2", "W25Q32JVSS", ("Memory_Flash:W25Q32JVSS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"), {
        "VDD_SPI": ["VCC"], "GND": ["GND"], "FL_CS": ["~{CS}"], "FL_CLK": ["CLK"], "FL_D": ["DI/IO_{0}"],
        "FL_Q": ["DO/IO_{1}"], "FL_WP": ["~{WP}/IO_{2}"], "FL_HD": ["~{HOLD}/~{RESET}/IO_{3}"]})
    s.xtal("40MHz", "XTAL_P", "XTAL_N", "C1", "C2", "10pF")
    s.decap("C3", "+3V3", "U1.2")
    s.decap("C4", "+3V3", "U1.31")
    s.decap("C5", "+3V3", "U1.11")
    s.decap("C6", "+3V3", "U1.17")
    s.decap("C7", "VDD_SPI", "U1.18", value="1uF", lib=C06)
    s.two("C8", "10uF", C08, "+3V3", "GND")
    s.two("R1", "10k", R04, "+3V3", "CHIP_EN")
    s.two("C9", "1uF", C06, "CHIP_EN", "GND")
    s.two("SW1", "BOOT", SW, "BOOT", "GND")
    s.two("R2", "10k", R04, "+3V3", "GPIO8")
    s.two("C10", "1.2pF", C04, "RF_IN", "GND")
    s.two("L1", "2.7nH", IND, "RF_IN", "ANT")
    s.two("C11", "1.8pF", C04, "ANT", "GND")
    coax(s, "J1", "ANT")
    s.hdr("J2", "UART_USB", "+3V3", "U0TXD", "U0RXD", "USB_DM", "USB_DP", "GND")
    return s


def mcp2517fd():
    s = Spec("mcp2517fd", "MCP2517FD SPI CAN-FD controller + MCP2562 transceiver: 40 MHz crystal with a 100R series R on OSC2, next to ~INT; split termination.")
    s.chip("U1", "MCP2517FD-H/SL", ("Interface_CAN_LIN:MCP2517FD-xSL", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"), {
        "+3V3": ["VDD"], "GND": ["VSS"], "OSC1": ["OSC1"], "OSC2": ["OSC2"], "TXCAN": ["TXCAN"], "RXCAN": ["RXCAN"],
        "INT": ["~{INT}"], "INT1": ["~{INT1}/GPIO1"], "STBY": ["~{INT0}/GPIO0/XSTBY"], "SCK": ["SCK"], "SDI": ["SDI"],
        "SDO": ["SDO"], "CS": ["~{CS}"]})
    s.chip("U2", "MCP2562-E/SN", ("Interface_CAN_LIN:MCP2562-E-SN", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"), {
        "TXCAN": ["TXD"], "RXCAN": ["RXD"], "GND": ["VSS"], "+5V": ["VDD"], "+3V3": ["Vio"], "CANL": ["CANL"],
        "CANH": ["CANH"], "STBY": ["STBY"]})
    s.xtal("40MHz", "OSC1", "OSC2", "C1", "C2", "8pF", damp=("R1", "100"))
    s.decap("C3", "+3V3", "U1.14")
    s.decap("C4", "+5V", "U2.3")
    s.decap("C5", "+3V3", "U2.5")
    s.two("C6", "10uF", C08, "+3V3", "GND")
    s.two("R2", "10k", R04, "+3V3", "INT")
    s.two("R3", "10k", R04, "+3V3", "INT1")
    s.two("R4", "10k", R04, "STBY", "GND")
    s.two("R5", "60.4", R04, "CANH", "CAN_MID")
    s.two("R6", "60.4", R04, "CAN_MID", "CANL")
    s.two("C7", "4.7nF", C04, "CAN_MID", "GND")
    s.hdr("J1", "SPI", "+3V3", "SCK", "SDI", "SDO", "CS", "INT", "INT1", "GND")
    s.hdr("J2", "CAN", "CANH", "CANL", "GND")
    s.hdr("J3", "PWR", "+5V", "+3V3", "GND")
    return s


def dp83825i():
    s = Spec("dp83825i", "DP83825I RMII PHY (WQFN-24): 25 MHz crystal on XO/XI between TD+ and RBIAS/MDIO, AVDD ferrite, straps, LED.")
    s.chip("U1", "DP83825IRMQR", ("Interface_Ethernet:DP83825I", "Package_DFN_QFN:Texas_RMQ0024A_WQFN-24-1EP_3x3mm_P0.4mm_EP1.9x1.9mm"), {
        "AVDD": ["VDDA3V3"], "+3V3": ["VDDIO"], "GND": ["GND"], "XO": ["XO"], "XI": ["XI/50MHzIn"], "RBIAS": ["RBIAS"],
        "MDIO": ["MDIO"], "MDC": ["MDC"], "RST": ["~{RST}"], "TX_EN": ["TX_EN"], "TX_D0": ["TX_D0"], "TX_D1": ["TX_D1"],
        "RX_D0": ["RX_D0/S(PhyAdd[0])"], "RX_D1": ["RX_D1/S(Master/Slave)"], "CRS_DV": ["CRS_DV/S(PhyAdd[1])"],
        "RX_ER": ["RX_ER/S(A-MDIX)"], "LED0": ["LED0/S(ANEG_Dis)"], "INTR": ["INTR/~{PWRDN}"],
        "TDP": ["TD+"], "TDM": ["TD-"], "RDP": ["RD+"], "RDM": ["RD-"]})
    s.xtal("25MHz", "XI", "XO", "C1", "C2", "18pF")
    s.two("L1", "600R@100MHz", FB, "+3V3", "AVDD")
    s.decap("C3", "AVDD", "U1.6")
    s.two("C4", "10uF", C08, "AVDD", "GND")
    s.decap("C5", "+3V3", "U1.19")
    s.two("C6", "10uF", C08, "+3V3", "GND")
    s.two("R1", "4.87k", R04, "RBIAS", "GND")
    s.two("R2", "2.2k", R04, "+3V3", "MDIO")
    s.two("R3", "10k", R04, "+3V3", "RST")
    s.two("C7", "100nF", C04, "RST", "GND")
    s.two("R4", "2.49k", R04, "RX_D0", "GND")
    s.two("R5", "2.49k", R04, "CRS_DV", "GND")
    led(s, "R6", "D1", "LED0")
    s.hdr("J1", "RMII", "TX_EN", "TX_D0", "TX_D1", "RX_D0", "RX_D1", "CRS_DV", "RX_ER", "MDIO", "MDC", "INTR", "RST", "GND")
    s.hdr("J2", "MDI", "TDP", "TDM", "RDP", "RDM", "GND")
    return s


def cy7c68013a():
    s = Spec("cy7c68013a", "CY7C68013A FX2LP (QFN-56): 24 MHz crystal between AVCC/AGND pins and RDY1, boot EEPROM, slave-FIFO headers.")
    s.chip("U1", "CY7C68013A-56LTXC", ("MCU_Cypress:CY7C68013A-56LTX", "Package_DFN_QFN:QFN-56-1EP_8x8mm_P0.5mm_EP4.5x5.2mm_ThermalVias_TopTented"), {
        "+3V3": ["VCC"], "AVCC": ["AVCC"], "GND": ["GND", "AGND", "EP"], "XTALIN": ["XTALIN"], "XTALOUT": ["XTALOUT"],
        "USB_DP": ["D+"], "USB_DM": ["D-"], "SCL": ["SCL"], "SDA": ["SDA"], "RESET": ["~{RESET}"],
        "IFCLK": ["IFCLK"], "SLRD": ["RDY0/SLRD"], "SLWR": ["RDY1/SLWR"], "FLAGA": ["CTL0/FLAGA"], "FLAGB": ["CTL1/FLAGB"],
        "FD0": ["PB0/FD0"], "FD1": ["PB1/FD1"], "FD2": ["PB2/FD2"], "FD3": ["PB3/FD3"]})
    s.chip("U2", "24LC128", ("Memory_EEPROM:24LC128", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"), {
        "GND": ["A0", "A1", "A2", "GND", "WP"], "SDA": ["SDA"], "SCL": ["SCL"], "+3V3": ["VCC"]})
    s.xtal("24MHz", "XTALIN", "XTALOUT", "C1", "C2", "12pF")
    s.decap("C3", "+3V3", "U1.11")
    s.decap("C4", "+3V3", "U1.27")
    s.decap("C5", "+3V3", "U1.43")
    s.two("C6", "10uF", C08, "+3V3", "GND")
    s.two("L1", "600R@100MHz", FB, "+3V3", "AVCC")
    s.decap("C7", "AVCC", "U1.3")
    s.decap("C8", "+3V3", "U2.8")
    s.two("R1", "2.2k", R04, "+3V3", "SCL")
    s.two("R2", "2.2k", R04, "+3V3", "SDA")
    s.two("R3", "10k", R04, "+3V3", "RESET")
    s.two("C9", "100nF", C04, "RESET", "GND")
    usbb(s)
    s.hdr("J2", "FIFO", "FD0", "FD1", "FD2", "FD3", "GND")
    s.hdr("J3", "CTRL", "+3V3", "IFCLK", "SLRD", "SLWR", "FLAGA", "FLAGB", "GND")
    return s


def stm32g431():
    s = Spec("stm32g431", "STM32G431CB (UFQFPN-48): 8 MHz HSE with a 220R series R on PF1, NRST next to it, SPI1 on PA4-7, VDDA/VREF+ ferrite.")
    s.chip("U1", "STM32G431CBU6", ("MCU_ST_STM32G4:STM32G431CBUx", "Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm"), {
        "+3V3": ["VDD", "VBAT"], "VDDA": ["VDDA", "VREF+"], "GND": ["VSS"], "OSC_IN": ["PF0"], "OSC_OUT": ["PF1"],
        "NRST": ["PG10"], "BOOT0": ["PB8"], "SWDIO": ["PA13"], "SWCLK": ["PA14"], "USB_DM": ["PA11"], "USB_DP": ["PA12"],
        "TXD": ["PA2"], "RXD": ["PA3"], "CS": ["PA4"], "SCK": ["PA5"], "MISO": ["PA6"], "MOSI": ["PA7"], "LED": ["PC13"]})
    s.xtal("8MHz", "OSC_IN", "OSC_OUT", "C1", "C2", "10pF", damp=("R1", "220"))
    s.decap("C3", "+3V3", "U1.23")
    s.decap("C4", "+3V3", "U1.35")
    s.decap("C5", "+3V3", "U1.48")
    s.two("L1", "600R@100MHz", FB, "+3V3", "VDDA")
    s.decap("C6", "VDDA", "U1.21")
    s.two("C7", "1uF", C06, "VDDA", "GND")
    s.two("R2", "10k", R04, "BOOT0", "GND")
    s.two("C8", "100nF", C04, "NRST", "GND")
    s.two("SW1", "RESET", SW, "NRST", "GND")
    led(s, "R3", "D1", "LED")
    s.hdr("J1", "SWD", "+3V3", "SWDIO", "SWCLK", "NRST", "GND")
    s.hdr("J2", "USB_UART", "USB_DM", "USB_DP", "TXD", "RXD", "GND")
    s.hdr("J3", "SPI", "+3V3", "SCK", "MISO", "MOSI", "CS", "GND")
    return s


def nrf52810():
    s = Spec("nrf52810", "nRF52810 (QFN-32) BLE core: 32 MHz crystal on XC1/XC2 beside DEC3/VDD, LDO mode, DEC caps, ANT pi match, SWD.")
    s.chip("U1", "nRF52810-QCAA", ("MCU_Nordic:nRF52810-QCxx", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.6x3.6mm"), {
        "+3V3": ["VDD"], "GND": ["VSS"], "DEC1": ["DEC1"], "DEC4": ["DEC4"], "XC1": ["XC1"], "XC2": ["XC2"],
        "RF": ["ANT"], "RESET": ["P0.21/~{RESET}"], "SWCLK": ["SWDCLK"], "SWDIO": ["SWDIO"], "TXD": ["P0.06"],
        "RXD": ["P0.09"], "LED": ["P0.14"], "BTN": ["P0.16"], "SDA": ["P0.12"], "SCL": ["P0.15"]})
    s.xtal("32MHz", "XC1", "XC2", "C1", "C2", "12pF")
    s.two("C3", "100nF", C04, "DEC1", "GND")
    s.two("C4", "1uF", C06, "DEC4", "GND")
    s.decap("C5", "+3V3", "U1.9")
    s.decap("C6", "+3V3", "U1.25")
    s.decap("C7", "+3V3", "U1.32")
    s.two("C8", "4.7uF", C06, "+3V3", "GND")
    s.two("L1", "3.9nH", IND, "RF", "ANT")
    s.two("C9", "0.8pF", C04, "RF", "GND")
    s.two("C10", "1.5pF", C04, "ANT", "GND")
    coax(s, "J1", "ANT")
    led(s, "R1", "D1", "LED")
    s.two("SW1", "USER", SW, "BTN", "GND")
    s.hdr("J2", "SWD", "+3V3", "SWDIO", "SWCLK", "RESET", "GND")
    s.hdr("J3", "UART_I2C", "TXD", "RXD", "SDA", "SCL", "GND")
    return s


def sx1276():
    s = Spec("sx1276", "SX1276 LoRa (QFN-28): 32 MHz crystal on XTA/XTB between VR_DIG and ~RESET/DIO0, SPI header, PA_BOOST/RFI_LF to one U.FL.")
    s.chip("U1", "SX1276IMLTRT", ("RF:SX1276", "Package_DFN_QFN:QFN-28-1EP_6x6mm_P0.65mm_EP4.8x4.8mm"), {
        "+3V3": ["VBAT_ANA", "VBAT_DIG", "VBAT_RF"], "GND": ["GND"], "VR_ANA": ["VR_ANA"], "VR_DIG": ["VR_DIG"],
        "VR_PA": ["VR_PA"], "XTA": ["XTA"], "XTB": ["XTB"], "RESET": ["~{RESET}"], "DIO0": ["DIO0"], "DIO1": ["DIO1"],
        "DIO2": ["DIO2"], "DIO3": ["DIO3"], "DIO5": ["DIO5"], "SCK": ["SCK"], "MISO": ["MISO"], "MOSI": ["MOSI"],
        "NSS": ["NSS"], "PA_BOOST": ["PA_BOOST"], "RFI_LF": ["RFI_LF"]})
    s.xtal("32MHz", "XTA", "XTB", "C1", "C2", "10pF")
    s.decap("C3", "+3V3", "U1.3")
    s.decap("C4", "+3V3", "U1.14")
    s.decap("C5", "+3V3", "U1.24")
    s.two("C6", "10uF", C08, "+3V3", "GND")
    s.two("C7", "100nF", C04, "VR_ANA", "GND")
    s.two("C8", "100nF", C04, "VR_DIG", "GND")
    s.two("L1", "47nH", IND, "VR_PA", "PA_BOOST")
    s.two("C9", "100pF", C04, "PA_BOOST", "ANT")
    s.two("C10", "100pF", C04, "RFI_LF", "ANT")
    coax(s, "J1", "ANT")
    s.two("R1", "10k", R04, "+3V3", "NSS")
    led(s, "R2", "D1", "DIO5")
    s.hdr("J2", "SPI", "+3V3", "SCK", "MISO", "MOSI", "NSS", "RESET", "DIO0", "DIO1", "GND")
    s.hdr("J3", "DIO", "DIO2", "DIO3", "GND")
    return s


def max14830():
    s = Spec("max14830", "MAX14830 quad SPI UART (TQFN-48): 3.6864 MHz crystal with a 100R series R on XOUT, beside TX3 and VEXT; V18 cap, two UART headers.")
    s.chip("U1", "MAX14830ETM+", ("Interface_UART:MAX14830", "Package_DFN_QFN:TQFN-48-1EP_7x7mm_P0.5mm_EP5.1x5.1mm"), {
        "+3V3": ["SPI/~{I2C}", "LDOEN", "VL", "VEXT", "VA"], "GND": ["DGND", "AGND"], "V18": ["V18"],
        "XIN": ["XIN"], "XOUT": ["XOUT"], "MISO": ["MISO/SDA"], "SCLK": ["SCLK/SCL"], "CS": ["~{CS}/A0"],
        "MOSI": ["MOSI/A1"], "IRQ": ["~{IRQ}"], "RST": ["~{RST}"], "LED0": ["GPIO0"],
        "TX0": ["TX0"], "RX0": ["RX0"], "RTS0": ["~{RTS0}"], "CTS0": ["~{CTS0}"], "TX1": ["TX1"], "RX1": ["RX1"],
        "TX2": ["TX2"], "RX2": ["RX2"], "TX3": ["TX3"], "RX3": ["RX3"]})
    s.xtal("3.6864MHz", "XIN", "XOUT", "C1", "C2", "18pF", damp=("R1", "100"))
    s.decap("C3", "+3V3", "U1.47")
    s.decap("C4", "+3V3", "U1.9")
    s.decap("C5", "+3V3", "U1.43")
    s.two("C6", "1uF", C06, "V18", "GND")
    s.two("C7", "10uF", C08, "+3V3", "GND")
    s.two("R2", "10k", R04, "+3V3", "IRQ")
    s.two("R3", "10k", R04, "+3V3", "RST")
    s.two("C8", "100nF", C04, "RST", "GND")
    led(s, "R4", "D1", "LED0")
    s.hdr("J1", "SPI", "+3V3", "SCLK", "MOSI", "MISO", "CS", "IRQ", "RST", "GND")
    s.hdr("J2", "UART0", "TX0", "RX0", "RTS0", "CTS0", "GND")
    s.hdr("J3", "UART123", "TX1", "RX1", "TX2", "RX2", "TX3", "RX3", "GND")
    return s


def tusb2036():
    s = Spec("tusb2036", "TUSB2036 3-port USB hub (LQFP-32): 6 MHz crystal between DP0PUR/GND and MODE/SUSPND, 27R upstream series Rs, 1.5k pull-up.")
    s.chip("U1", "TUSB2036VF", ("Interface_USB:TUSB2036", "Package_QFP:LQFP-32_7x7mm_P0.8mm"), {
        "+3V3": ["VCC", "~{EXTMEM}"], "GND": ["GND", "MODE", "~{BUSPWR}"], "XTAL1": ["XTAL1/CLK48"], "XTAL2": ["XTAL2"],
        "DP0": ["DP0"], "DM0": ["DM0"], "DP0PUR": ["DP0PUR"], "RESET": ["~{RESET}"], "OVRCUR": ["~{OVRCUR1}", "~{OVRCUR2}", "~{OVRCUR3}"],
        "PWRON": ["~{PWRON1}"], "DM1": ["DM1"], "DP1": ["DP1"], "DM2": ["DM2"], "DP2": ["DP2"], "DM3": ["DM3"], "DP3": ["DP3"]})
    s.xtal("6MHz", "XTAL1", "XTAL2", "C1", "C2", "22pF")
    s.decap("C3", "+3V3", "U1.3")
    s.decap("C4", "+3V3", "U1.25")
    s.two("R1", "1.5k", R04, "DP0PUR", "DP0")
    s.two("R2", "27", R04, "USB_DP", "DP0")
    s.two("R3", "27", R04, "USB_DM", "DM0")
    s.two("R4", "10k", R04, "+3V3", "RESET")
    s.two("C5", "1uF", C06, "RESET", "GND")
    s.two("R5", "10k", R04, "+3V3", "OVRCUR")
    s.two("R6", "10k", R04, "+3V3", "PWRON")
    s.two("C8", "4.7uF", C06, "+5V", "GND")
    usbb(s)
    s.ldo("U2", "C6", "C7")
    s.hdr("J2", "DOWN", "DM1", "DP1", "DM2", "DP2", "DM3", "DP3", "PWRON", "OVRCUR", "+5V", "GND")
    return s


def enc424j600():
    s = Spec("enc424j600", "ENC424J600 10/100 Ethernet controller (TQFP-44, SPI): 25 MHz crystal on OSC1/OSC2 between VSSOSC and VDDOSC, RBIAS, VCAP, two LEDs.")
    s.chip("U1", "ENC424J600-I/PT", ("Interface_Ethernet:ENC424J600-PT", "Package_QFP:TQFP-44_10x10mm_P0.8mm"), {
        "+3V3": ["VDD", "VDDOSC", "VDDPLL", "VDDRX", "VDDTX"], "GND": ["VSS", "VSSOSC", "VSSPLL", "VSSRX", "VSSTX", "PSPCFG0"],
        "OSC1": ["OSC1"], "OSC2": ["OSC2"], "RBIAS": ["RBIAS"], "VCAP": ["VCAP"], "INT": ["~{INT}/SPISEL"], "CS": ["~{CS}/CS"],
        "SO": ["SO/WR/EN"], "SI": ["SI/RD/R~{W}"], "SCK": ["SCK/AL"], "LEDA": ["LEDA"], "LEDB": ["LEDB"],
        "TPINP": ["TPIN+"], "TPINM": ["TPIN-"], "TPOUTP": ["TPOUT+"], "TPOUTM": ["TPOUT-"], "CLKOUT": ["CLKOUT"]})
    s.xtal("25MHz", "OSC1", "OSC2", "C1", "C2", "18pF")
    s.decap("C3", "+3V3", "U1.44")
    s.decap("C4", "+3V3", "U1.4")
    s.decap("C5", "+3V3", "U1.12")
    s.decap("C6", "+3V3", "U1.15")
    s.decap("C7", "+3V3", "U1.18")
    s.two("C8", "10uF", C08, "VCAP", "GND")
    s.two("C9", "10uF", C08, "+3V3", "GND")
    s.two("R1", "12.4k", R04, "RBIAS", "GND")
    s.two("R2", "10k", R04, "+3V3", "INT")
    led(s, "R3", "D1", "LEDA")
    led(s, "R4", "D2", "LEDB", colour="YELLOW")
    s.hdr("J1", "SPI", "+3V3", "CS", "SO", "SI", "SCK", "INT", "CLKOUT", "GND")
    s.hdr("J2", "MDI", "TPOUTP", "TPOUTM", "TPINP", "TPINM", "GND")
    return s


if __name__ == "__main__":
    (base.HERE / "specs").mkdir(parents=True, exist_ok=True)
    for make in (atsamd21e, atmega1284p, esp32c3, mcp2517fd, dp83825i, cy7c68013a, stm32g431, nrf52810, sx1276,
                 max14830, tusb2036, enc424j600):
        make().dump()
