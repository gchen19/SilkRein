#!/usr/bin/env python3
"""SR-2549 — write the three BGA fixture specs.

Every part is a stock KiCad symbol on the footprint that symbol names, so the
ball map is KiCad's, not ours. MCU nodes are written by PIN NAME and resolved
to ball numbers through ``symbol_lib``; a name the symbol does not carry is an
error here, not a silent open at build time.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python \
        ../experiments/bga_baseline_2549/make_specs.py

Writes ``kicad_mcp/tests/datasets/bga_2549/<name>.spec.json``.

Fixtures
--------
a. ``bga100_stm32f103``  STM32F103VBH6, LFBGA-100 10x10 mm, 0.8 mm, 4 layers.
b. ``bga216_stm32f429_sdram``  STM32F429NIH6, TFBGA-216 13x13 mm, 0.8 mm, with
   the FMC SDRAM bus of the STM32F429I-DISCO (38 signals) to an IS42S16400J
   in TSOP-II-54, 6 layers. No stock symbol names the 0.8 mm
   ``BGA-256_14.0x14.0mm_Layout16x16`` footprint, so the "BGA-256-class" part
   is the largest 0.8 mm MCU the stock library pairs with a footprint.
c. ``ufbga81_stm32u073_hdi``  STM32U073MCI6, UFBGA-81 5x5 mm, 0.5 mm, full
   9x9 matrix, on ``jlcpcb_hdi_6layer``.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from kicad_mcp.authoring import symbol_lib

OUT = Path(__file__).resolve().parents[2] / "kicad_mcp/tests/datasets/bga_2549"

C0402 = "Capacitor_SMD:C_0402_1005Metric"
C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"
R0402 = "Resistor_SMD:R_0402_1005Metric"
R0603 = "Resistor_SMD:R_0603_1608Metric"


class Spec:
    def __init__(self, comment: str, layers: int, fab: str):
        self.doc = {"_comment": comment,
                    "board": {"layers": layers, "fab_profile": fab},
                    "parts": [], "nets": []}
        self._nets: dict[str, list] = defaultdict(list)
        self._pins: dict[str, dict[str, list[str]]] = {}
        self._numbers: dict[str, set[str]] = {}
        self._n = defaultdict(int)

    def part(self, ref, value, symbol, footprint, role=None):
        p = {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint}
        if role:
            p["role"] = role
        self.doc["parts"].append(p)
        pins = symbol_lib.parse_pins_from_symbol_block(
            symbol_lib.extract_symbol_block(symbol))
        by_name: dict[str, list[str]] = defaultdict(list)
        for pin in pins:
            by_name[pin["name"].split("/")[0]].append(pin["number"])
        self._pins[ref] = by_name
        self._numbers[ref] = {pin["number"] for pin in pins}
        return ref

    def auto(self, prefix, value, symbol, footprint):
        self._n[prefix] += 1
        return self.part(f"{prefix}{self._n[prefix]}", value, symbol, footprint)

    def balls(self, ref, name) -> list[str]:
        got = self._pins[ref].get(name)
        if not got:
            raise KeyError(f"{ref} has no pin named {name!r}")
        return sorted(got)

    def net(self, name, *nodes):
        """A node is ``(ref, number)`` or ``(ref, "@NAME")`` — every pin of that name."""
        for ref, pin in nodes:
            if pin.startswith("@"):
                for b in self.balls(ref, pin[1:]):
                    self._nets[name].append([ref, b])
            else:
                if pin not in self._numbers[ref]:
                    raise KeyError(f"{ref} has no pin number {pin!r}")
                self._nets[name].append([ref, pin])

    def cap(self, value, a, b="GND", fp=C0402, at=None):
        """``at`` = ``"U1.F4"``: the ball this capacitor decouples (the spec's
        ``decouples`` field — on a rail a regulator also sits on, the placer
        does not infer it)."""
        c = self.auto("C", value, "Device:C", fp)
        if at:
            self.doc["parts"][-1]["decouples"] = at
        self.net(a, (c, "1"))
        self.net(b, (c, "2"))
        return c

    def res(self, value, a, b, fp=R0402):
        r = self.auto("R", value, "Device:R", fp)
        self.net(a, (r, "1"))
        self.net(b, (r, "2"))
        return r

    def write(self, name):
        seen = set()
        for net, nodes in self._nets.items():
            for ref, pin in nodes:
                if (ref, pin) in seen:
                    raise ValueError(f"{ref}.{pin} is on two nets (second: {net})")
                seen.add((ref, pin))
        self.doc["nets"] = [{"name": k, "nodes": v} for k, v in self._nets.items()]
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / f"{name}.spec.json"
        path.write_text(json.dumps(self.doc, indent=1) + "\n")
        print(f"{path}: {len(self.doc['parts'])} parts, {len(self.doc['nets'])} nets")


def _power_usb_swd(s: Spec, u: str, *, ldo: str, dp_pullup: bool,
                   swd=("PA13", "PA14"), nrst="NRST"):
    """5 V USB-C in, 3V3 LDO, ESD, the USB pair through 22R, a 5-pin SWD header."""
    s.part("J1", "USB_C", "Connector:USB_C_Receptacle_USB2.0_16P",
           "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
           role="connector")
    s.part("U3", "USBLC6-2SC6", "Power_Protection:USBLC6-2SC6",
           "Package_TO_SOT_SMD:SOT-23-6")
    if ldo == "AMS1117":
        s.part("U2", "AMS1117-3.3", "Regulator_Linear:AMS1117-3.3",
               "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
        s.net("VBUS", ("U2", "3"))
        s.net("+3V3", ("U2", "2"))
        s.net("GND", ("U2", "1"))
    else:
        s.part("U2", "AP2112K-3.3", "Regulator_Linear:AP2112K-3.3",
               "Package_TO_SOT_SMD:SOT-23-5")
        s.net("VBUS", ("U2", "1"), ("U2", "3"))
        s.net("+3V3", ("U2", "5"))
        s.net("GND", ("U2", "2"))
    s.cap("10uF", "VBUS", fp=C0805)
    s.cap("10uF", "+3V3", fp=C0805)
    s.net("VBUS", ("J1", "A4"), ("J1", "A9"), ("J1", "B4"), ("J1", "B9"), ("U3", "5"))
    s.net("GND", ("J1", "A1"), ("J1", "A12"), ("J1", "B1"), ("J1", "B12"),
          ("J1", "SH"), ("U3", "2"))
    s.net("USB_CONN_DP", ("J1", "A6"), ("J1", "B6"), ("U3", "1"), ("U3", "6"))
    s.net("USB_CONN_DM", ("J1", "A7"), ("J1", "B7"), ("U3", "3"), ("U3", "4"))
    s.net("CC1", ("J1", "A5"))
    s.net("CC2", ("J1", "B5"))
    s.res("5.1k", "CC1", "GND")
    s.res("5.1k", "CC2", "GND")
    s.res("22", "USB_CONN_DP", "USB_DP")
    s.res("22", "USB_CONN_DM", "USB_DM")
    s.net("USB_DP", (u, "@PA12"))
    s.net("USB_DM", (u, "@PA11"))
    if dp_pullup:
        s.res("1.5k", "USB_DP", "+3V3")
    s.part("J2", "SWD", "Connector_Generic:Conn_01x05",
           "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical",
           role="connector")
    s.net("+3V3", ("J2", "1"))
    s.net("SWDIO", ("J2", "2"), (u, "@" + swd[0]))
    s.net("SWCLK", ("J2", "3"), (u, "@" + swd[1]))
    s.net("NRST", ("J2", "4"), (u, "@" + nrst))
    s.net("GND", ("J2", "5"))
    s.cap("100nF", "NRST")


def _crystal(s: Spec, u: str, pin_in: str, pin_out: str, value="8MHz"):
    s.part("Y1", value, "Device:Crystal_GND24", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm")
    s.net("OSC_IN", ("Y1", "1"), (u, "@" + pin_in))
    s.net("OSC_OUT", ("Y1", "3"), (u, "@" + pin_out))
    s.net("GND", ("Y1", "2"), ("Y1", "4"))
    s.cap("20pF", "OSC_IN")
    s.cap("20pF", "OSC_OUT")


def _analog_supply(s: Spec, u: str, *, vref_minus: bool):
    s.auto("L", "600R@100MHz", "Device:FerriteBead", "Inductor_SMD:L_0603_1608Metric")
    s.net("+3V3", ("L1", "1"))
    s.net("VDDA", ("L1", "2"), (u, "@VDDA"), (u, "@VREF+"))
    s.cap("100nF", "VDDA")
    s.cap("1uF", "VDDA")
    s.net("GND", (u, "@VSSA"))
    if vref_minus:
        s.net("GND", (u, "@VREF-"))


def _gpio_header(s: Spec, u: str, ref: str, pins: list[str], prefix="GPIO"):
    n = len(pins) + 2
    s.part(ref, prefix, f"Connector_Generic:Conn_01x{n:02d}",
           f"Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical",
           role="connector")
    s.net("+3V3", (ref, "1"))
    for i, pin in enumerate(pins):
        s.net(pin, (ref, str(i + 2)), (u, "@" + pin))
    s.net("GND", (ref, str(n)))


def fixture_a():
    s = Spec("STM32F103VBH6 minimum system on the stock LFBGA-100 (10x10 mm, 0.8 mm "
             "pitch, full 10x10 matrix): one 100 nF per VDD ball, VDDA behind a "
             "ferrite, 8 MHz crystal, SWD header, USB FS through USBLC6 with the "
             "external 1.5k D+ pull-up the F103 needs, ten GPIO/UART balls to a "
             "header. 4 layers. First BGA fixture, SR-2549.",
             4, "jlcpcb_4layer")
    u = s.part("U1", "STM32F103VBHx", "MCU_ST_STM32F1:STM32F103VBHx",
               "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm")
    s.net("+3V3", (u, "@VDD"), (u, "@VBAT"))
    s.net("GND", (u, "@VSS"))
    for ball in s.balls(u, "VDD") + s.balls(u, "VBAT"):
        s.cap("100nF", "+3V3", at=f"{u}.{ball}")
    s.cap("4.7uF", "+3V3", fp=C0603)
    _analog_supply(s, u, vref_minus=True)
    _power_usb_swd(s, u, ldo="AMS1117", dp_pullup=True)
    _crystal(s, u, "OSC_IN", "OSC_OUT")
    s.net("BOOT0", (u, "@BOOT0"))
    s.res("10k", "BOOT0", "GND")
    s.net("BOOT1", (u, "@PB2"))
    s.res("10k", "BOOT1", "GND")
    s.part("SW1", "RESET", "Switch:SW_Push", "Button_Switch_SMD:SW_SPST_TL3342")
    s.net("NRST", ("SW1", "1"))
    s.net("GND", ("SW1", "2"))
    s.part("D1", "GREEN", "Device:LED", "LED_SMD:LED_0603_1608Metric")
    s.net("LED", (u, "@PC13"))
    s.res("1k", "LED", "LED_A", fp=R0603)
    s.net("LED_A", ("D1", "2"))
    s.net("GND", ("D1", "1"))
    # PA0..PA7 sit on rows 2 and 3 (two of them, PA4/PA5, are third-ring balls);
    # PA9/PA10 are the UART on the opposite edge.
    _gpio_header(s, u, "J3", ["PA0", "PA1", "PA2", "PA3", "PA4", "PA5", "PA6",
                              "PA7", "PA9", "PA10"])
    s.write("bga100_stm32f103")


# FMC SDRAM bank 2 as wired on the STM32F429I-DISCO (UM1670, table 7).
_FMC = {
    **{f"A{i}": p for i, p in enumerate(
        ["PF0", "PF1", "PF2", "PF3", "PF4", "PF5", "PF12", "PF13", "PF14", "PF15",
         "PG0", "PG1"])},
    "BA0": "PG4", "BA1": "PG5",
    **{f"DQ{i}": p for i, p in enumerate(
        ["PD14", "PD15", "PD0", "PD1", "PE7", "PE8", "PE9", "PE10", "PE11", "PE12",
         "PE13", "PE14", "PE15", "PD8", "PD9", "PD10"])},
    "CLK": "PG8", "CKE": "PB5", "~{CS}": "PB6", "~{RAS}": "PF11",
    "~{CAS}": "PG15", "~{WE}": "PC0", "LDQM": "PE0", "UDQM": "PE1",
}


def fixture_b():
    s = Spec("STM32F429NIH6 on the stock TFBGA-216 (13x13 mm, 0.8 mm pitch, 15x15 "
             "matrix) with the STM32F429I-DISCO's FMC SDRAM bus — 16 data, 12 "
             "address, 2 bank and 8 control = 38 signals — to an IS42S16400J in "
             "TSOP-II-54. One 100 nF per VDD ball, VCAP_1/2, VDDA behind a ferrite, "
             "8 MHz HSE, SWD, USB FS, eight GPIO to a header. 6 layers. The stock "
             "library pairs no symbol with a 0.8 mm BGA-256 footprint; this is its "
             "largest 0.8 mm MCU. SR-2549.",
             6, "jlcpcb_6layer")
    u = s.part("U1", "STM32F429NIHx", "MCU_ST_STM32F4:STM32F429NIHx",
               "Package_BGA:TFBGA-216_13x13mm_Layout15x15_P0.8mm")
    m = s.part("U4", "IS42S16400J", "Memory_RAM:IS42S16400J-xT",
               "Package_SO:TSOP-II-54_22.2x10.16mm_P0.8mm")
    s.net("+3V3", (u, "@VDD"), (u, "@VBAT"), (u, "@PDR_ON"),
          (m, "@VDD"), (m, "@VDDQ"))
    s.net("GND", (u, "@VSS"), (u, "@BYPASS_REG"), (m, "@GND"), (m, "@GNDQ"))
    for ball in s.balls(u, "VDD"):
        s.cap("100nF", "+3V3", at=f"{u}.{ball}")
    s.cap("4.7uF", "+3V3", fp=C0603)
    for pin in s.balls(m, "VDD") + s.balls(m, "VDDQ"):
        s.cap("100nF", "+3V3", at=f"{m}.{pin}")
    s.net("VCAP_1", (u, "@VCAP_1"))
    s.net("VCAP_2", (u, "@VCAP_2"))
    s.cap("2.2uF", "VCAP_1", fp=C0603)
    s.cap("2.2uF", "VCAP_2", fp=C0603)
    _analog_supply(s, u, vref_minus=True)
    _power_usb_swd(s, u, ldo="AMS1117", dp_pullup=False)
    _crystal(s, u, "PH0", "PH1")
    s.net("BOOT0", (u, "@BOOT0"))
    s.res("10k", "BOOT0", "GND")
    for sig, pin in _FMC.items():
        name = "SD_" + sig.replace("~{", "N").replace("}", "")
        s.net(name, (m, "@" + sig), (u, "@" + pin))
    _gpio_header(s, u, "J3", ["PA0", "PA1", "PA2", "PA3", "PA4", "PA5", "PA6", "PA7"])
    s.write("bga216_stm32f429_sdram")


def fixture_c():
    s = Spec("STM32U073MCI6 on the stock UFBGA-81 (5x5 mm, 0.5 mm pitch, full 9x9 "
             "matrix): decoupling per VDD ball, VDDA behind a ferrite, 8 MHz HSE, "
             "SWD, crystal-less-capable USB FS wired through USBLC6, and sixteen "
             "GPIO to two headers chosen to include balls of every ring down to the "
             "centre ball E5. HDI profile, 6 layers; expected to need via-in-pad. "
             "SR-2549.",
             6, "jlcpcb_hdi_6layer")
    u = s.part("U1", "STM32U073MCIx", "MCU_ST_STM32U0:STM32U073MCIx",
               "Package_BGA:ST_UFBGA-81_5x5mm_Layout9x9_P0.5mm")
    s.net("+3V3", (u, "@VDD"), (u, "@VBAT"), (u, "@VDDUSB"))
    s.net("GND", (u, "@VSS"))
    for ball in s.balls(u, "VDD") + s.balls(u, "VBAT") + s.balls(u, "VDDUSB"):
        s.cap("100nF", "+3V3", at=f"{u}.{ball}")
    s.cap("4.7uF", "+3V3", fp=C0603)
    _analog_supply(s, u, vref_minus=False)
    _power_usb_swd(s, u, ldo="AP2112K", dp_pullup=False, nrst="PF2")
    _crystal(s, u, "PF0", "PF1")
    # ring 1: PB8(A1) PC12(A7) PD12(F9) PB14(J9); ring 2: PB9(B2) PD1(B6) PA5(H3)
    # PB13(H8); ring 3: PE3(C3) PD2(C6) PC5(G4) PE8(G6); ring 4: PD3(D5) PA1(E4)
    # PC7(E6) PB0(F5); centre: PC8(E5) rides on the first header's spare pin.
    _gpio_header(s, u, "J3", ["PB8", "PC12", "PD12", "PB14", "PB9", "PD1", "PA5",
                              "PB13", "PC8"], prefix="GPIO_A")
    _gpio_header(s, u, "J4", ["PE3", "PD2", "PC5", "PE8", "PD3", "PA1", "PC7",
                              "PB0"], prefix="GPIO_B")
    s.write("ufbga81_stm32u073_hdi")


if __name__ == "__main__":
    fixture_a()
    fixture_b()
    fixture_c()
