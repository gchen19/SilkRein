"""#366: small circuits the rule layout once drew badly, written short: ``circuit(name)`` is a spec.

A part is ``ref | value | symbol | footprint | purpose``; what is left out is a resistor, a
capacitor or a pin header, by the reference. A net is ``name: ref.pad ref.pad``. An indented line
goes on with the one before it.
"""
from __future__ import annotations

import copy
import re

_PASSIVE = {"R": ("Device:R", "Resistor_SMD:R_0402_1005Metric"),
            "C": ("Device:C", "Capacitor_SMD:C_0402_1005Metric")}

CIRCUITS = {
    "buck_strip": ("""
U1 | TPS54331 | Connector_Generic:Conn_01x08 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm | 3 A buck
  regulator. Pins: 1 BOOT, 2 VIN, 3 EN, 4 SS, 5 VSENSE, 6 COMP, 7 GND, 8 PH
C1 | 10uF
C2 | 100nF
C3 | 10nF
L1 | 10uH | Device:L | Inductor_SMD:L_1210_3225Metric
D1 | B340A | Device:D_Schottky | Diode_SMD:D_SMA
C4 | 47uF
R1 | 31.6k
R2 | 10k
R3 | 29.4k
C5 | 1nF
C6 | 47pF
J1 | VIN | x2
J2 | 5V | x2
""", """
VIN: J1.1 U1.2 C1.1
GND: J1.2 J2.2 U1.7 C1.2 C3.2 D1.2 C4.2 R2.2 C5.2 C6.2
BOOT: U1.1 C2.1
SW: U1.8 C2.2 L1.1 D1.1
SS: U1.4 C3.1
+5V: L1.2 C4.1 R1.1 J2.1
FB: U1.5 R1.2 R2.1
COMP: U1.6 R3.1 C6.1
COMP_RC: R3.2 C5.1
"""),
    "boost_tps61040": ("""
U1 | TPS61040DBV | Regulator_Switching:TPS61040DBV | Package_TO_SOT_SMD:SOT-23-5
L1 | 10uH | Device:L | Inductor_SMD:L_1210_3225Metric
D1 | MBR0540 | Device:D_Schottky | Diode_SMD:D_SOD-123
C1 | 4.7uF
C2 | 1uF
C3 | 22pF
R1 | 2.2M
R2 | 180k
J1 | VBAT | x2
J2 | 15V | x2
""", """
VBAT: J1.1 U1.5 U1.4 L1.1 C1.1
GND: J1.2 J2.2 U1.2 C1.2 C2.2 R2.2
SW: L1.2 U1.1 D1.2
+15V: D1.1 C2.1 C3.1 R1.1 J2.1
FB: U1.3 R1.2 R2.1 C3.2
"""),
    "highside_pfet_npn": ("""
Q1 | AO3401A | Transistor_FET:AO3401A | Package_TO_SOT_SMD:SOT-23
Q2 | MMBT3904 | Transistor_BJT:MMBT3904 | Package_TO_SOT_SMD:SOT-23
R1 | 10k
R2 | 4.7k
R3 | 47k
R4 | 1k
C1 | 10uF
C2 | 100nF
J1 | 12V IN | x2
J2 | SW OUT | x2
J3 | CTRL | x2
""", """
+12V: J1.1 Q1.2 R1.1 C1.1
GND: J1.2 J2.2 J3.2 Q2.2 R3.2 C1.2 C2.2
VOUT_SW: Q1.3 J2.1 C2.1
PGATE: Q1.1 R1.2 R4.1
NCOL: R4.2 Q2.3
BASE: Q2.1 R2.2 R3.1
EN: J3.1 R2.1
"""),
    "opamp_noninv_filter": ("""
U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
R1 | 10k
R2 | 100k
R3 | 10k
C1 | 10nF
C2 | 100nF
C3 | 100pF
J1 | SENSOR | x3
J2 | ADC | x2
""", """
+3V3: J1.1 U1.5 C2.1
GND: J1.3 J2.2 U1.2 C2.2 C1.2 R1.2
SENSE: J1.2 R3.1
IN_P: R3.2 C1.1 U1.3
FB: U1.4 R1.1 R2.1 C3.1
AMP_OUT: U1.1 R2.2 C3.2 J2.1
"""),
    "opamp_inverting_vref": ("""
U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
R1 | 10k
R2 | 47k
R3 | 100k
R4 | 100k
C1 | 1uF
C2 | 100nF
C3 | 1uF
J1 | AUDIO | x3
J2 | OUT | x2
""", """
+5V: J1.1 U1.5 C2.1 R3.1
GND: J1.3 J2.2 U1.2 C2.2 R4.2 C3.2
AIN: J1.2 C1.1
AC: C1.2 R1.1
INM: R1.2 R2.1 U1.4
VREF: R3.2 R4.1 C3.1 U1.3
AOUT: U1.1 R2.2 J2.1
"""),
    "qspi_flash": ("""
U1 | RP2040-ish MCU | Connector_Generic:Conn_01x10 | Package_SO:MSOP-10_3x3mm_P0.5mm |
  Microcontroller. Pin 1=3V3, 2=QSPI_SS, 3=QSPI_SD1, 4=QSPI_SD2, 5=GND, 6=QSPI_SD0, 7=QSPI_SCLK,
  8=QSPI_SD3, 9=RUN, 10=GPIO0
U2 | W25Q128JVS | Memory_Flash:W25Q128JVS | Package_SO:SOIC-8_5.3x5.3mm_P1.27mm
C1 | 100nF
C2 | 100nF
R1 | 10k
R2 | 1k
SW1 | BOOTSEL | Switch:SW_Push | Button_Switch_SMD:Panasonic_EVQPUL_EVQPUC
R3 | 10k
""", """
+3V3: U1.1 U2.8 C1.1 C2.1 R1.1 R3.1
GND: U1.5 U2.4 C1.2 C2.2 SW1.2
QSPI_SS: U1.2 U2.1 R1.2 R2.1
BOOT_SW: R2.2 SW1.1
QSPI_SD0: U1.6 U2.5
QSPI_SD1: U1.3 U2.2
QSPI_SD2: U1.4 U2.3
QSPI_SD3: U1.8 U2.7
QSPI_SCLK: U1.7 U2.6
RUN: U1.9 R3.2
"""),
    "ne555_blinker": ("""
U1 | NE555 | Timer:NE555D | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 10k
R2 | 68k
C1 | 10uF
C2 | 10nF
C3 | 100nF
R3 | 330
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
J1 | 9V | x2
""", """
+9V: J1.1 U1.8 U1.4 R1.1 C3.1
GND: J1.2 U1.1 C1.2 C2.2 C3.2 D1.1
DIS: U1.7 R1.2 R2.1
THR: U1.6 U1.2 R2.2 C1.1
CV: U1.5 C2.1
OUT: U1.3 R3.1
LED_A: R3.2 D1.2
"""),
    "level_shift_bss138": ("""
Q1 | BSS138 | Transistor_FET:BSS138 | Package_TO_SOT_SMD:SOT-23
Q2 | BSS138 | Transistor_FET:BSS138 | Package_TO_SOT_SMD:SOT-23
R1 | 10k
R2 | 10k
R3 | 10k
R4 | 10k
J1 | LV | x4
J2 | HV | x4
""", """
+3V3: J1.1 Q1.1 Q2.1 R1.1 R3.1
+5V: J2.1 R2.1 R4.1
GND: J1.4 J2.4
SDA_LV: J1.2 Q1.2 R1.2
SDA_HV: J2.2 Q1.3 R2.2
SCL_LV: J1.3 Q2.2 R3.2
SCL_HV: J2.3 Q2.3 R4.2
"""),
    "ldo_strip_sot223": ("""
U1 | AMS1117-3.3 | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-223-3_TabPin2
C1 | 10uF
C2 | 22uF
C3 | 100nF
U2 | LP5907-1.8 | Connector_Generic:Conn_01x05 | Package_TO_SOT_SMD:SOT-23-5 | 1.8 V LDO
  regulator. Pin 1=IN, 2=GND, 3=EN, 4=NC, 5=OUT
C4 | 1uF
C5 | 1uF
J1 | 5V | x2
J2 | RAILS | x3
""", """
+5V: J1.1 U1.3 C1.1
GND: J1.2 U1.1 C1.2 C2.2 C3.2 U2.2 C4.2 C5.2 J2.3
+3V3: U1.2 C2.1 C3.1 U2.1 U2.3 C4.1 J2.1
+1V8: U2.5 C5.1 J2.2
"""),
    "ldo_strip_by_purpose": ("""
U1 | AMS1117-3.3 | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-223-3_TabPin2
C1 | 10uF
C2 | 22uF |  |  | U1 output capacitor, sets the loop stability of the AMS1117
C3 | 100nF
U2 | LP5907-1.8 | Connector_Generic:Conn_01x05 | Package_TO_SOT_SMD:SOT-23-5 | 1.8 V LDO
  regulator. Pin 1=IN, 2=GND, 3=EN, 4=NC, 5=OUT
C4 | 1uF |  |  | U2 input capacitor
C5 | 1uF
J1 | 5V | x2
J2 | RAILS | x3
""", """
+5V: J1.1 U1.3 C1.1
GND: J1.2 U1.1 C1.2 C2.2 C3.2 U2.2 C4.2 C5.2 J2.3
+3V3: U1.2 C2.1 C3.1 U2.1 U2.3 C4.1 J2.1
+1V8: U2.5 C5.1 J2.2
"""),
    "ch340_usb_uart": ("""
U1 | CH340C | Interface_USB:CH340C | Package_SO:SOIC-16_3.9x9.9mm_P1.27mm
U2 | USBLC6-2SC6 | Power_Protection:USBLC6-2SC6 | Package_TO_SOT_SMD:SOT-23-6
J1 | USB | Connector:USB_C_Receptacle_USB2.0_16P |
  Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal
R1 | 5.1k
R2 | 5.1k
C1 | 10uF
C2 | 100nF
C3 | 100nF
J2 | UART | x4
""", """
VBUS: J1.A4 J1.A9 J1.B4 J1.B9 U1.16 U2.5 C1.1 C2.1 J2.1
GND: J1.A1 J1.A12 J1.B1 J1.B12 J1.SH U1.1 U2.2 R1.2 R2.2 C1.2 C2.2 C3.2 J2.4
CC1: J1.A5 R1.1
CC2: J1.B5 R2.1
USB_DP: J1.A6 J1.B6 U2.1
USB_DM: J1.A7 J1.B7 U2.3
D_P: U2.6 U1.5
D_N: U2.4 U1.6
V3: U1.4 C3.1
TXD: U1.2 J2.2
RXD: U1.3 J2.3
"""),
    "motor_driver_with_pad": ("""
U1 | DRV8837 | Connector_Generic:Conn_01x08 |
  Package_SON:Texas_DSG0008A_WSON-8-1EP_2x2mm_P0.5mm_EP0.9x1.6mm | Motor driver. Pin 1=VM, 2=OUT1,
  3=OUT2, 4=GND, 5=IN2, 6=IN1, 7=nSLEEP, 8=VCC
C1 | 10uF
C2 | 100nF
C3 | 100nF
R1 | 100k
J1 | MOTOR | x2
J2 | LOGIC | x5
J3 | VM | x2
""", """
VM: J3.1 U1.1 C1.1 C2.1
GND: J3.2 U1.4 C1.2 C2.2 C3.2 R1.2 J2.5 U1.9
+3V3: J2.1 U1.8 C3.1
MOT_A: U1.2 J1.1
MOT_B: U1.3 J1.2
IN1: J2.2 U1.6
IN2: J2.3 U1.5
NSLEEP: J2.4 U1.7 R1.1
"""),
    "eeprom_mcu_strips": ("""
U1 | MCU | Connector_Generic:Conn_01x08 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
U2 | 24LC256 | Connector_Generic:Conn_01x08 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
C1 | 100nF
C2 | 100nF
R1 | 4.7k
R2 | 4.7k
R3 | 10k
D1 | LED | Device:D | Diode_SMD:D_SOD-123
R4 | 330
""", """
VCC: U1.1 U2.8 C1.1 C2.1 R1.1 R2.1 R3.1
GND: U1.4 U2.4 U2.1 U2.2 U2.3 U2.7 C1.2 C2.2 D1.1
SDA: U1.5 U2.5 R1.2
SCL: U1.6 U2.6 R2.2
RST: U1.2 R3.2
LED: U1.7 R4.1
LED_A: R4.2 D1.2
"""),
    "audio_max98357": ("""
U1 | MAX98357A | Audio:MAX98357A | Package_DFN_QFN:TQFN-16-1EP_3x3mm_P0.5mm_EP1.23x1.23mm
C1 | 10uF
C2 | 100nF
R1 | 100k
R2 | 1M
J1 | I2S | x5
J2 | SPK | x2
""", """
+5V: J1.1 U1.7 U1.8 C1.1 C2.1 R2.1
GND: J1.5 U1.3 U1.11 U1.15 U1.17 C1.2 C2.2 R1.2
DIN: J1.2 U1.1
BCLK: J1.3 U1.16
LRCLK: J1.4 U1.14
SD_MODE: U1.4 R2.2
GAIN: U1.2 R1.1
SPK_P: U1.9 J2.1
SPK_N: U1.10 J2.2
"""),
    "lcd_bus": ("""
U1 | MCU | Connector_Generic:Conn_01x16 | Package_SO:SOIC-16_3.9x9.9mm_P1.27mm | Microcontroller.
  Pin 1=VDD, 2=PB0, 3=PB1, 4=PB2, 5=PB3, 6=PB4, 7=PB5, 8=GND, 9=PB6, 10=PB7, 11=PC0, 12=PC1,
  13=PC2, 14=PC3, 15=NRST, 16=PC4
DS1 | WC1602A | Display_Character:WC1602A | Display:WC1602A
RV1 | 10k | Device:R_Potentiometer | Potentiometer_THT:Potentiometer_Bourns_3296W_Vertical
R1 | 100
C1 | 100nF
C2 | 100nF
R2 | 10k
""", """
+5V: U1.1 DS1.2 C1.1 C2.1 RV1.1 R1.1 R2.1
GND: U1.8 DS1.1 DS1.16 C1.2 C2.2 RV1.3 DS1.5
VO: RV1.2 DS1.3
LCD_RS: U1.11 DS1.4
LCD_E: U1.12 DS1.6
LCD_D0: U1.2 DS1.7
LCD_D1: U1.3 DS1.8
LCD_D2: U1.4 DS1.9
LCD_D3: U1.5 DS1.10
LCD_D4: U1.6 DS1.11
LCD_D5: U1.7 DS1.12
LCD_D6: U1.9 DS1.13
LCD_D7: U1.10 DS1.14
BL_A: R1.2 DS1.15
NRST: U1.15 R2.2
"""),
    "buck_lm2596": ("""
U1 | LM2596S-ADJ | Regulator_Switching:LM2596S-ADJ | Package_TO_SOT_SMD:TO-263-5_TabPin3
C1 | 680uF | Device:C_Polarized | Capacitor_THT:CP_Radial_D10.0mm_P5.00mm
C2 | 220uF | Device:C_Polarized | Capacitor_THT:CP_Radial_D10.0mm_P5.00mm
D1 | SS34 | Device:D_Schottky | Diode_SMD:D_SMA
L1 | 33uH | Device:L | Inductor_SMD:L_1210_3225Metric
R1 | 1k
R2 | 3k
C3 | 100nF
J1 | 12V | x2
J2 | 5V | x2
R3 | 1k
D2 | PWR | Device:LED | LED_SMD:LED_0603_1608Metric
""", """
+12V: J1.1 U1.1 C1.1 C3.1
GND: J1.2 J2.2 U1.3 U1.5 C1.2 C2.2 C3.2 D1.2 R1.2 D2.1
SW: U1.2 D1.1 L1.1
+5V: L1.2 C2.1 R2.1 J2.1 R3.1
FB: U1.4 R1.1 R2.2
PWR_LED: R3.2 D2.2
"""),
    "can_sensor_node": ("""
U1 | STM32G030F6P6 | MCU_ST_STM32G0:STM32G030F6Px | Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm
U2 | ADS1115 | Analog_ADC:ADS1115IDGS | Package_SO:TSSOP-10_3x3mm_P0.5mm
U3 | MCP1700-3302E | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-23 | 3.3 V LDO. Pin
  1=GND, 2=VOUT, 3=VIN
C1 | 1uF
C2 | 1uF
C3 | 100nF
C4 | 100nF
R1 | 4.7k
R2 | 4.7k
J1 | 5V | x2
J2 | ANALOG | x5
""", """
+5V: J1.1 U3.3 C1.1
GND: J1.2 U3.1 C1.2 C2.2 C3.2 C4.2 U1.5 U2.3 U2.1 J2.5
+3V3: U3.2 C2.1 U1.4 C3.1 U2.8 C4.1 R1.1 R2.1
SDA: U1.17 U2.9 R1.2
SCL: U1.16 U2.10 R2.2
ALERT: U2.2 U1.7
AIN0: J2.1 U2.4
AIN1: J2.2 U2.5
AIN2: J2.3 U2.6
AIN3: J2.4 U2.7
"""),
    "buck_strip_named": ("""
U1 | TPS54331 | Connector_Generic:Conn_01x08 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm | 3 A buck
  regulator. Pin 1=BOOT, 2=VIN, 3=EN, 4=SS, 5=VSENSE, 6=COMP, 7=GND, 8=PH
C1 | 10uF
C2 | 100nF
C3 | 10nF
L1 | 10uH | Device:L | Inductor_SMD:L_1210_3225Metric
D1 | B340A | Device:D_Schottky | Diode_SMD:D_SMA
C4 | 47uF
R1 | 31.6k
R2 | 10k
R3 | 29.4k
C5 | 1nF
C6 | 47pF
J1 | VIN | x2
J2 | 5V | x2
""", """
VIN: J1.1 U1.2 C1.1
GND: J1.2 J2.2 U1.7 C1.2 C3.2 D1.2 C4.2 R2.2 C5.2 C6.2
BOOT: U1.1 C2.1
SW: U1.8 C2.2 L1.1 D1.1
SS: U1.4 C3.1
+5V: L1.2 C4.1 R1.1 J2.1
FB: U1.5 R1.2 R2.1
COMP: U1.6 R3.1 C6.1
COMP_RC: R3.2 C5.1
"""),
    "tia": ("""
U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
D1 | BPW34 | Device:D_Photo | Diode_SMD:D_SOD-123
R1 | 1M
C1 | 2.2pF
C9 | 100nF
R2 | 1k
R3 | 100k
J1 | PWR | x2
J2 | OUT | x2
""", """
+3V3: J1.1 U1.5 C9.1 R3.1
GND: J1.2 J2.2 U1.2 C9.2 D1.2 R2.2
VB: R3.2 R2.1 U1.3
INN: D1.1 R1.1 C1.1 U1.4
VO: U1.1 R1.2 C1.2 J2.1
"""),
    "atmega_xtal": ("""
U1 | ATmega328P | MCU_Microchip_ATmega:ATmega328P-A | Package_QFP:TQFP-32_7x7mm_P0.8mm
Y1 | 16MHz | Device:Crystal | Crystal:Crystal_HC49-4H_Vertical
C1 | 22pF
C2 | 22pF
C3 | 100nF
C4 | 100nF
C5 | 100nF
R1 | 10k
C6 | 100nF
R2 | 1k
D1 | LED | Device:LED | LED_SMD:LED_0603_1608Metric
J1 | FTDI | x6
""", """
+5V: U1.4 U1.6 U1.18 C3.1 C4.1 R1.1 J1.3
GND: U1.3 U1.5 U1.21 C1.2 C2.2 C3.2 C4.2 C5.2 D1.1 J1.1
AREF: U1.20 C5.1
XTAL1: U1.7 Y1.1 C1.1
XTAL2: U1.8 Y1.2 C2.1
RESET: U1.29 R1.2 C6.1
DTR: C6.2 J1.6
RXD: U1.30 J1.5
TXD: U1.31 J1.4
LED: U1.17 R2.1
LED_A: R2.2 D1.2
"""),
    "hbridge_discrete": ("""
Q1 | AO3401A | Transistor_FET:AO3401A | Package_TO_SOT_SMD:SOT-23
Q2 | AO3401A | Transistor_FET:AO3401A | Package_TO_SOT_SMD:SOT-23
Q3 | AO3400A | Transistor_FET:AO3400A | Package_TO_SOT_SMD:SOT-23
Q4 | AO3400A | Transistor_FET:AO3400A | Package_TO_SOT_SMD:SOT-23
R1 | 10k
R2 | 10k
R3 | 10k
R4 | 10k
C1 | 10uF
J1 | VM | x2
J2 | MOTOR | x2
J3 | CTRL | x4
""", """
VM: J1.1 Q1.2 Q2.2 C1.1 R1.1 R2.1
GND: J1.2 Q3.2 Q4.2 C1.2 R3.2 R4.2
MA: Q1.3 Q3.3 J2.1
MB: Q2.3 Q4.3 J2.2
AH: J3.1 Q1.1 R1.2
AL: J3.2 Q3.1 R3.1
BH: J3.3 Q2.1 R2.2
BL: J3.4 Q4.1 R4.1
"""),
    "mcu_latch_bus": ("""
U1 | MCU | Connector_Generic:Conn_01x20 | Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm | Microcontroller.
  Pin 1=VDD, 2=AD0, 3=AD1, 4=AD2, 5=AD3, 6=AD4, 7=AD5, 8=AD6, 9=AD7, 10=VSS, 11=ALE, 12=NRST,
  13=PC0, 14=PC1
U2 | 74HC573 | 74xx:74LS573 | Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm
C1 | 100nF
C2 | 100nF
R1 | 10k
J1 | ADDR | x8
""", """
+3V3: U1.1 U2.20 C1.1 C2.1 R1.1
GND: U1.10 U2.10 U2.1 C1.2 C2.2
AD0: U1.2 U2.2
AD1: U1.3 U2.3
AD2: U1.4 U2.4
AD3: U1.5 U2.5
AD4: U1.6 U2.6
AD5: U1.7 U2.7
AD6: U1.8 U2.8
AD7: U1.9 U2.9
ALE: U1.11 U2.11
NRST: U1.12 R1.2
A0: U2.19 J1.1
A1: U2.18 J1.2
A2: U2.17 J1.3
A3: U2.16 J1.4
A4: U2.15 J1.5
A5: U2.14 J1.6
A6: U2.13 J1.7
A7: U2.12 J1.8
"""),
    "rgb_led_fets": ("""
Q1 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23
Q2 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23
Q3 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
D2 | GREEN | Device:LED | LED_SMD:LED_0603_1608Metric
D3 | BLUE | Device:LED | LED_SMD:LED_0603_1608Metric
R1 | 330
R2 | 150
R3 | 150
R4 | 10k
R5 | 10k
R6 | 10k
J1 | CTRL | x5
""", """
+5V: J1.1 D1.2 D2.2 D3.2
GND: J1.5 Q1.2 Q2.2 Q3.2 R4.2 R5.2 R6.2
PWM_R: J1.2 Q1.1 R4.1
PWM_G: J1.3 Q2.1 R5.1
PWM_B: J1.4 Q3.1 R6.1
KR: D1.1 R1.1
KG: D2.1 R2.1
KB: D3.1 R3.1
DR: R1.2 Q1.3
DG: R2.2 Q2.3
DB: R3.2 Q3.3
"""),
    "usb_5v_ldo_mcu": ("""
U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5
U2 | ATtiny85 | MCU_Microchip_ATtiny:ATtiny85-20S | Package_SO:SOIC-8_5.3x5.3mm_P1.27mm
C1 | 1uF
C2 | 1uF
C3 | 100nF
R1 | 10k
Q1 | AO3400A | Transistor_FET:AO3400A | Package_TO_SOT_SMD:SOT-23
R2 | 100
R3 | 100k
D1 | 1N4148W | Diode:1N4148W | Diode_SMD:D_SOD-123
J1 | 5V | x2
J2 | FAN | x2
""", """
+5V: J1.1 U1.1 U1.3 C1.1 J2.1 D1.1
GND: J1.2 U1.2 C1.2 C2.2 C3.2 U2.4 Q1.2 R3.2
+3V3: U1.5 C2.1 U2.8 C3.1 R1.1
RST: U2.1 R1.2
FAN_PWM: U2.5 R2.1
GATE: R2.2 R3.1 Q1.1
FAN_N: Q1.3 J2.2 D1.2
"""),
    "si2302_strip": ("""
Q1 | SI2302 | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-23 | Low-side N-MOSFET. Pin
  1=G, 2=S, 3=D
R1 | 100
R2 | 10k
R3 | 330
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
J1 | CTRL | x3
""", """
+5V: J1.1 R3.1
IN: J1.2 R1.1
GATE: R1.2 R2.1 Q1.1
GND: J1.3 R2.2 Q1.2
LA: R3.2 D1.2
SW: D1.1 Q1.3
"""),
    "si2302_bare": ("""
Q1 | SI2302 | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-23
R1 | 100
R2 | 10k
R3 | 330
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
J1 | CTRL | x3
""", """
+5V: J1.1 R3.1
IN: J1.2 R1.1
GATE: R1.2 R2.1 Q1.1
GND: J1.3 R2.2 Q1.2
LA: R3.2 D1.2
SW: D1.1 Q1.3
"""),
    "opamp_unknown_named": ("""
U1 | GS8551 | Connector_Generic:Conn_01x05 | Package_TO_SOT_SMD:SOT-23-5 | Op-amp. Pin 1=OUT,
  2=V-, 3=+IN, 4=-IN, 5=V+
R1 | 1k
R2 | 10k
J1 | IN | x3
J2 | OUT | x2
C9 | 100nF
""", """
+5V: J1.1 U1.5 C9.1
GND: J1.3 J2.2 U1.2 C9.2 R1.2
SIG: J1.2 U1.3
FB: U1.4 R1.1 R2.1
VO: U1.1 R2.2 J2.1
"""),
    "pfet_named": ("""
Q1 | SI2301 | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-23 | High-side P-MOSFET. Pin
  1=G, 2=S, 3=D
Q2 | SI2302 | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-23 | N-MOSFET, pulls the gate
  down. Pin 1=G, 2=S, 3=D
R1 | 100k
R2 | 10k
C1 | 10uF
J1 | VBUS | x2
J2 | LOAD | x2
J3 | EN | x2
""", """
VBUS: J1.1 Q1.2 R1.1 C1.1
GND: J1.2 J2.2 J3.2 Q2.2 C1.2 R2.2
VLOAD: Q1.3 J2.1
PGATE: Q1.1 R1.2 Q2.3
EN: J3.1 R2.1 Q2.1
"""),
    "two_grounds": ("""
U1 | ADS1110 | Connector_Generic:Conn_01x06 | Package_TO_SOT_SMD:SOT-23-6 | ADC. Pin 1=VIN+,
  2=AGND, 3=SCL, 4=SDA, 5=VDD, 6=VIN-
R1 | 10k
R2 | 0
C1 | 100nF
C2 | 10nF
C3 | 10uF
J1 | HOST | x4
J2 | IN | x2
""", """
+5V: J1.1 U1.5 C1.1 C3.1
DGND: J1.2 R2.1 C3.2
AGND: U1.2 U1.6 C1.2 C2.2 J2.2 R2.2
SCL: J1.3 U1.3
SDA: J1.4 U1.4
SENSE: J2.1 R1.1
AIN: R1.2 U1.1 C2.1
"""),
    "reverse_protected_7805": ("""
U1 | LM7805 | Regulator_Linear:LM7805_TO220 | Package_TO_SOT_THT:TO-220-3_Vertical
D1 | 1N4007 | Diode:1N4007 | Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal
F1 | 500mA | Device:Fuse | Fuse:Fuse_1206_3216Metric
C1 | 470uF | Device:C_Polarized | Capacitor_THT:CP_Radial_D10.0mm_P5.00mm
C2 | 330nF
C3 | 100nF
C4 | 10uF
R1 | 1k
D2 | PWR | Device:LED | LED_SMD:LED_0603_1608Metric
J1 | 12V | x2
J2 | 5V | x2
""", """
VRAW: J1.1 F1.1
VFUSED: F1.2 D1.2
VIN: D1.1 C1.1 C2.1 U1.1
GND: J1.2 J2.2 C1.2 C2.2 C3.2 C4.2 U1.2 D2.1
+5V: U1.3 C3.1 C4.1 R1.1 J2.1
LED_A: R1.2 D2.2
"""),
    "can_transceiver": ("""
U1 | SN65HVD230 | Interface_CAN_LIN:SN65HVD230 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
C1 | 100nF
C2 | 10uF
R1 | 120
R2 | 10k
JP1 | TERM | Jumper:Jumper_2_Open | Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
J1 | MCU | x4
J2 | CAN | x3
""", """
+3V3: J1.1 U1.3 C1.1 C2.1
GND: J1.4 U1.2 C1.2 C2.2 R2.2 J2.3
CAN_TX: J1.2 U1.1
CAN_RX: J1.3 U1.4
RS: U1.8 R2.1
CANH: U1.7 R1.1 J2.1
CANL: U1.6 JP1.2 J2.2
TERM: R1.2 JP1.1
"""),
    "lowside_relay": ("""
Q1 | AO3400A | Transistor_FET:AO3400A | Package_TO_SOT_SMD:SOT-23
R1 | 100
R2 | 10k
D1 | 1N4148W | Diode:1N4148W | Diode_SMD:D_SOD-123
K1 | G5V-1 | Relay:G5V-1 | Relay_THT:Relay_SPDT_Omron_G5V-1
J1 | CTRL | x3
J2 | LOAD | x3
R3 | 1k
D2 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
""", """
+5V: J1.1 K1.2 D1.1 R3.1
RELAY_EN: J1.2 R1.1
GND: J1.3 Q1.2 R2.2
GATE: R1.2 R2.1 Q1.1
COIL_N: Q1.3 K1.9 D1.2 D2.1
LED_A: R3.2 D2.2
COM: K1.5 J2.1 K1.6
COM2: K1.10 J2.3
NO: K1.1 J2.2
"""),
    "bat54c_or": ("""
D1 | BAT54C | Connector_Generic:Conn_01x03 | Package_TO_SOT_SMD:SOT-23
C1 | 1uF
J1 | USB | x2
J2 | BAT | x2
J3 | OUT | x2
""", """
VUSB: J1.1 D1.1
VBAT: J2.1 D1.2
VSYS: D1.3 C1.1 J3.1
GND: J1.2 J2.2 J3.2 C1.2
"""),
}


def _part(line: str) -> dict:
    said = [f.strip() for f in line.split(" | ")]
    ref, value, symbol, footprint, purpose = [*said, "", "", ""][:5]
    strip = re.fullmatch(r"x(\d+)", symbol)
    if strip:
        n = int(strip[1])
        symbol = f"Connector_Generic:Conn_01x{n:02d}"
        footprint = f"Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical"
    elif not symbol:
        symbol, footprint = _PASSIVE[ref[0]]
    part = {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, "sheet": "main"}
    return {**part, "purpose": purpose} if purpose else part


def written(parts: str, nets: str) -> dict:
    """The spec of a circuit in the short form."""
    parts, nets = (re.sub(r"\n +", " ", text) for text in (parts, nets))
    named = [line.split(": ", 1) for line in nets.strip().splitlines()]
    return {"parts": [_part(line) for line in parts.strip().splitlines()],
            "nets": [{"name": name, "nodes": [q.rsplit(".", 1) for q in nodes.split()]}
                     for name, nodes in named]}


def circuit(name: str) -> dict:
    return written(*CIRCUITS[name])


def nobody_named(spec: dict, signals, *more: str) -> dict:
    """The same circuit with the names KiCad makes up for these ``signals``, and with ``more``
    headers on them. A bus is for signals without a name that more than two connectors share."""
    spec = copy.deepcopy(spec)
    nets = [n for n in spec["nets"] if n["name"] in signals]
    for net in nets:
        net["name"] = "Net-({}-Pin_{})".format(*net["nodes"][0])
    spec["parts"] += [_part(f"{ref} | {ref} | x{len(nets)}") for ref in more]
    for i, net in enumerate(nets, 1):
        net["nodes"] += [[ref, str(i)] for ref in more]
    return spec
