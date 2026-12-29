"""Small circuits with the parts the owner's rules O16 to O20 are about: a clamp at a connector,
input filters, a crystal and a reset button. No circuit of the learning set has an input filter."""
from __future__ import annotations

from tests._circuits_366 import written

_MCU = "MCU_ST_STM32F0:STM32F030F4Px | Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm"
_USB = "Connector:USB_B_Micro | Connector_USB:USB_Micro-B_Molex-105017-0001"
_USB_C = ("Connector:USB_C_Receptacle_USB2.0_16P | "
          "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal")
_ARRAY = "USBLC6-2SC6 | Power_Protection:USBLC6-2SC6 | Package_TO_SOT_SMD:SOT-23-6"
_BUTTON = "SW_Push | Switch:SW_Push | Button_Switch_SMD:SW_SPST_TL3342"
_XTAL = "8MHz | Device:Crystal | Crystal:Crystal_HC49-4H_Vertical"
_TVS = "Device:D_TVS | Diode_SMD:D_SOD-323"
_HEAD = ("Connector_Generic:Conn_01x0{n} | "
         "Connector_PinHeader_2.54mm:PinHeader_1x0{n}_P2.54mm_Vertical")

_SPECS = {
    # an ESD array between a USB socket and a UART bridge
    "usb_array": (f"""
J1 | USB_B_Micro | {_USB}
U1 | {_ARRAY}
U2 | CH340G | Interface_USB:CH340G | Package_SO:SOIC-16_3.9x9.9mm_P1.27mm
J2 | UART | {_HEAD.format(n=3)}
C1 | 100nF
C2 | 100nF
""", """
VBUS: J1.1 U1.5 U2.16 C1.1
GND: J1.5 J1.SH U1.2 U2.1 C1.2 C2.2 J2.3
USB_DM: J1.2 U1.1 U1.6 U2.6
USB_DP: J1.3 U1.3 U1.4 U2.5
V3: U2.4 C2.1
TXD: U2.2 J2.1
RXD: U2.3 J2.2
"""),
    # the same for a USB-C socket with its two pull-downs
    "usb_c_array": (f"""
J1 | USB_C | {_USB_C}
U1 | {_ARRAY}
U2 | STM32F030F4P6 | {_MCU}
R1 | 5.1k
R2 | 5.1k
C1 | 100nF
""", """
VBUS: J1.A4 J1.A9 J1.B4 J1.B9 U1.5
GND: J1.A1 J1.A12 J1.B1 J1.B12 J1.SH U1.2 U2.15 U2.1 R1.2 R2.2 C1.2
CC1: J1.A5 R1.1
CC2: J1.B5 R2.1
USB_DM: J1.A7 J1.B7 U1.1 U1.6 U2.17
USB_DP: J1.A6 J1.B6 U1.3 U1.4 U2.18
+3V3: U2.16 U2.5 C1.1
"""),
    # one clamp on each line, and series resistors
    "usb_tvs": (f"""
J1 | USB_B_Micro | {_USB}
D1 | ESD9B5.0 | {_TVS}
D2 | ESD9B5.0 | {_TVS}
R1 | 22
R2 | 22
U1 | STM32F030F4P6 | {_MCU}
C1 | 100nF
""", """
VBUS: J1.1
GND: J1.5 J1.SH D1.2 D2.2 U1.15 U1.1 C1.2
USB_DM: J1.2 D1.1 R1.1
USB_DP: J1.3 D2.1 R2.1
MCU_DM: R1.2 U1.17
MCU_DP: R2.2 U1.18
+3V3: U1.16 U1.5 C1.1
"""),
    # three sensor inputs, each through its own low-pass
    "adc_filters": (f"""
J1 | SENSORS | {_HEAD.format(n=5)}
R1 | 1k
R2 | 1k
R3 | 1k
C1 | 10nF
C2 | 10nF
C3 | 10nF
U1 | STM32F030F4P6 | {_MCU}
C4 | 100nF
""", """
+3V3: J1.1 U1.16 U1.5 C4.1
AIN1: J1.2 R1.1
AIN2: J1.3 R2.1
AIN3: J1.4 R3.1
GND: J1.5 C1.2 C2.2 C3.2 U1.15 U1.1 C4.2
ADC1: R1.2 C1.1 U1.6
ADC2: R2.2 C2.1 U1.7
ADC3: R3.2 C3.1 U1.8
"""),
    # the resistor in the drive line of the crystal
    "crystal_series": (f"""
U1 | STM32F030F4P6 | {_MCU}
Y1 | {_XTAL}
R1 | 470
C1 | 18pF
C2 | 18pF
C3 | 100nF
""", """
+3V3: U1.16 U1.5 C3.1
GND: U1.15 U1.1 C1.2 C2.2 C3.2
OSC_IN: U1.2 Y1.1 C1.1
OSC_OUT: U1.3 R1.1
XTAL: R1.2 Y1.2 C2.1
"""),
    # button, pull-up and capacitor at the reset pin, the button behind a resistor
    "reset_button": (f"""
U1 | STM32F030F4P6 | {_MCU}
SW1 | {_BUTTON}
R1 | 10k
R2 | 100
C1 | 100nF
C2 | 100nF
""", """
+3V3: U1.16 U1.5 C2.1 R1.1
GND: U1.15 U1.1 SW1.2 C1.2 C2.2
NRST: U1.4 R1.2 C1.1 R2.1
BTN: R2.2 SW1.1
"""),
    "reset_button_plain": (f"""
U1 | STM32F030F4P6 | {_MCU}
SW1 | {_BUTTON}
R1 | 10k
C1 | 100nF
C2 | 100nF
""", """
+3V3: U1.16 U1.5 C2.1 R1.1
GND: U1.15 U1.1 SW1.2 C1.2 C2.2
NRST: U1.4 R1.2 C1.1 SW1.1
"""),
    # all of it round one controller, 15 parts
    "sensor_node": (f"""
J1 | USB_B_Micro | {_USB}
U1 | {_ARRAY}
U2 | STM32F030F4P6 | {_MCU}
J2 | SENSORS | {_HEAD.format(n=4)}
R1 | 1k
R2 | 1k
C1 | 10nF
C2 | 10nF
Y1 | {_XTAL}
C3 | 18pF
C4 | 18pF
SW1 | {_BUTTON}
R3 | 10k
C5 | 100nF
C6 | 100nF
""", """
VBUS: J1.1 U1.5
GND: J1.5 J1.SH U1.2 U2.15 U2.1 J2.4 C1.2 C2.2 C3.2 C4.2 SW1.2 C5.2 C6.2
USB_DM: J1.2 U1.1 U1.6 U2.17
USB_DP: J1.3 U1.3 U1.4 U2.18
+3V3: U2.16 U2.5 C6.1 R3.1 J2.1
AIN1: J2.2 R1.1
AIN2: J2.3 R2.1
ADC1: R1.2 C1.1 U2.6
ADC2: R2.2 C2.1 U2.7
OSC_IN: U2.2 Y1.1 C3.1
OSC_OUT: U2.3 Y1.2 C4.1
NRST: U2.4 R3.2 C5.1 SW1.1
"""),
}
NAMES = tuple(_SPECS)


def owner_circuit(name: str) -> dict:
    """The spec of one of :data:`NAMES`, a fresh copy."""
    return written(*_SPECS[name])
