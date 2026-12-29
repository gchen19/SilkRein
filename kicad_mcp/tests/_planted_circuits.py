"""The clean circuits of the planted-fault table (#857), and the means to plant one fault.

``node`` is a USB-powered MCU with a sensor and a USB bridge, ``supply`` a 12 V buck with an
op-amp and a relay driver, ``esp`` an ESP32 with its boot straps. They come from the adversarial
review of 2026-12-25. :meth:`Circuit.write` draws one as a flat sheet with a global label on
every pin, in milliseconds: what is graded is the check, not the emitter.
"""
from __future__ import annotations

import copy
import functools
import json
import re
import uuid
from pathlib import Path

from silkrein.core.kicad_install import stock_symbol_roots

#: The footprint of a part whose row names none, by the first letter of its reference.
FOOTPRINTS = {
    "R": "Resistor_SMD:R_0603_1608Metric", "C": "Capacitor_SMD:C_0603_1608Metric",
    "L": "Inductor_SMD:L_0805_2012Metric", "D": "LED_SMD:LED_0603_1608Metric"}

#: Name -> (parts, nets). A part is "ref symbol value [footprint]", with ``=`` for a value that
#: is the symbol's name; a net is "name: ref.pin ref.pin ...", carried on by deeper lines.
CIRCUITS = {"node": ("""
    J1 Connector:USB_C_Receptacle_USB2.0_16P = Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12
    D2 Power_Protection:USBLC6-2SC6 = Package_TO_SOT_SMD:SOT-23-6
    R1 Device:R 5.1k
    R2 Device:R 5.1k
    U2 Regulator_Linear:AP2112K-3.3 = Package_TO_SOT_SMD:SOT-23-5
    C1 Device:C 1uF
    C2 Device:C 1uF
    U1 MCU_ST_STM32F0:STM32F030F4Px STM32F030F4P6 Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm
    C3 Device:C 100nF
    C4 Device:C 100nF
    C5 Device:C 100nF
    R3 Device:R 10k
    Y1 Device:Crystal 8MHz Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm
    C6 Device:C 20pF
    C7 Device:C 20pF
    U3 Sensor:BME280 = Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering
    C8 Device:C 100nF
    R4 Device:R 4.7k
    R5 Device:R 4.7k
    U4 Interface_USB:CH340C = Package_SO:SOIC-16_3.9x9.9mm_P1.27mm
    C9 Device:C 100nF
    R8 Device:R 0R
    D1 Device:LED RED
    R6 Device:R 330
    #FLG1 power:PWR_FLAG =
    #FLG2 power:PWR_FLAG =
""", """
    VBUS: J1.A4 J1.A9 J1.B4 J1.B9 U2.1 U2.3 C1.1 D2.5 #FLG1.1
    GND: J1.A1 J1.A12 J1.B1 J1.B12 J1.SH R1.2 R2.2 U2.2 C1.2 C2.2 U1.15 C3.2 C4.2 C5.2 R3.2
        C6.2 C7.2 U3.1 U3.7 U3.5 C8.2 U4.1 C9.2 D1.1 D2.2 #FLG2.1
    +3V3: U2.5 C2.1 U1.16 U1.5 C3.1 C4.1 U3.8 U3.6 U3.2 C8.1 R4.1 R5.1 U4.16 R8.1 C9.1
    V3: U4.4 R8.2
    CC1: J1.A5 R1.1
    CC2: J1.B5 R2.1
    USB_DP: J1.A6 J1.B6 D2.1 D2.6 U4.5
    USB_DM: J1.A7 J1.B7 D2.3 D2.4 U4.6
    NRST: U1.4 C5.1
    BOOT0: U1.1 R3.1
    OSC_IN: U1.2 Y1.1 C6.1
    OSC_OUT: U1.3 Y1.2 C7.1
    I2C1_SDA: U1.18 U3.3 R4.2
    I2C1_SCL: U1.17 U3.4 R5.2
    USART1_TX: U1.8 U4.3
    USART1_RX: U1.9 U4.2
    LED_DRV: U1.10 R6.1
    LED_A: R6.2 D1.2
"""), "supply": ("""
    J1 Connector_Generic:Conn_01x02 12V_IN
    J2 Connector_Generic:Conn_01x02 3V3_OUT
    U1 Regulator_Switching:TPS562200 = Package_TO_SOT_SMD:SOT-23-6
    C1 Device:C 10uF
    C2 Device:C 100nF
    L1 Device:L 2.2uH
    C3 Device:C 22uF
    C4 Device:C 22uF
    R1 Device:R 33.2k
    R2 Device:R 10.0k
    R3 Device:R 100k
    U2 Amplifier_Operational:MCP6001-OT = Package_TO_SOT_SMD:SOT-23-5
    C5 Device:C 100nF
    R4 Device:R 10k
    R5 Device:R 10k
    R6 Device:R 10k
    Q1 Transistor_FET:2N7002 = Package_TO_SOT_SMD:SOT-23
    R7 Device:R 100k
    K1 Device:L RELAY_COIL
    D1 Device:D 1N4148 Diode_SMD:D_SOD-123
    C6 Device:C_Polarized 100uF Capacitor_SMD:CP_Elec_6.3x7.7
    J3 Connector_Generic:Conn_01x04 IO
    #FLG1 power:PWR_FLAG =
    #FLG2 power:PWR_FLAG =
    #FLG3 power:PWR_FLAG =
""", """
    +12V: J1.1 U1.3 C1.1 R3.1 K1.1 D1.1 C6.1 #FLG1.1
    GND: J1.2 J2.2 U1.1 C1.2 C3.2 C4.2 R2.2 U2.2 C5.2 R5.2 Q1.2 R7.2 C6.2 J3.4 #FLG2.1
    +3V3: J2.1 L1.2 C3.1 C4.1 R1.1 U2.5 C5.1 #FLG3.1
    SW: U1.2 L1.1 C2.2
    BST: U1.6 C2.1
    FB: U1.4 R1.2 R2.1
    BUCK_EN: U1.5 R3.2
    SENSE_IN: J3.1 R4.1
    AMP_P: R4.2 U2.3
    AMP_N: U2.4 R5.1 R6.1
    SENSE_OUT: U2.1 R6.2 J3.2
    RELAY_CTL: J3.3 Q1.1 R7.1
    RELAY_D: Q1.3 K1.2 D1.2
"""), "esp": ("""
    J1 Connector_Generic:Conn_01x04 IO
    U1 RF_Module:ESP32-WROOM-32E = RF_Module:ESP32-WROOM-32E
    R1 Device:R 10k
    C1 Device:C 1uF
    R2 Device:R 10k
    #FLG1 power:PWR_FLAG =
    #FLG2 power:PWR_FLAG =
""", """
    +3V3: J1.1 U1.2 R1.1 R2.1 #FLG1.1
    GND: J1.2 U1.[1,15,38,39] C1.2 #FLG2.1
    EN: U1.3 R1.2 C1.1
    IO0: U1.25 R2.2
    TXD: U1.35 J1.3
    RXD: U1.34 J1.4
""")}


class Circuit:
    """Parts and nets as plain data, with one method for each way to spoil them."""

    def __init__(self, name: str):
        parts, nets = CIRCUITS[name]
        self.parts: dict[str, dict] = {}
        for row in parts.split("\n"):
            if row.strip():
                self.add(*row.split())
        self.nets: dict[str, list[str]] = {}
        for word in nets.split():
            if word.endswith(":"):
                pins = self.nets[word[:-1]] = []
            else:
                pins.append(word)

    def add(self, ref: str, symbol: str, value: str, footprint: str = "", **pins: str) -> None:
        """A part, with ``p1="NET"`` for each pin."""
        value = symbol.split(":")[1] if value == "=" else value
        self.parts[ref] = {"symbol": symbol, "value": value, "dnp": False,
                           "footprint": footprint or FOOTPRINTS.get(ref[0], "")}
        for pin, net in pins.items():
            self.move(f"{ref}.{pin[1:]}", net)

    def move(self, pin: str, net: str | None) -> None:
        """``pin`` onto ``net``; ``None`` leaves it marked no-connect."""
        for pins in self.nets.values():
            if pin in pins:
                pins.remove(pin)
        if net:
            self.nets.setdefault(net, []).append(pin)

    def swap(self, a: str, b: str) -> None:
        on = {pin: next(n for n, pins in self.nets.items() if pin in pins) for pin in (a, b)}
        self.move(a, on[b])
        self.move(b, on[a])

    def drop(self, *refs: str) -> None:
        for ref in refs:
            del self.parts[ref]
        for pins in self.nets.values():
            pins[:] = [p for p in pins if p.split(".")[0] not in refs]

    def value(self, ref: str, value: str) -> None:
        self.parts[ref]["value"] = value

    def unfit(self, *refs: str) -> None:
        for ref in refs:
            self.parts[ref]["dnp"] = True

    def respell(self, names: dict[str, str]) -> None:
        self.nets = {names.get(n, n): pins for n, pins in self.nets.items()}

    def tidy(self) -> Circuit:
        self.nets = {n: pins for n, pins in self.nets.items() if pins}
        return self

    def state(self) -> dict[str, tuple]:
        """Reference -> everything a plant can change about it."""
        on = {pin: net for net, pins in self.nets.items() for pin in pins}
        return {ref: (*part.values(), *sorted((p, n) for p, n in on.items()
                                              if p.split(".")[0] == ref))
                for ref, part in self.parts.items()}

    def spec(self) -> dict:
        """The form ``check_spec`` and ``build_project`` take."""
        real = [r for r in self.parts if r[0] != "#"]
        return {"board": {"layers": 2, "size_mm": [60, 40]},
                "parts": [{"ref": r, **{k: v for k, v in self.parts[r].items() if k != "dnp"}}
                          for r in real],
                "nets": [{"name": n, "nodes": [p.split(".") for p in pins if p[0] != "#"]}
                         for n, pins in self.nets.items()]}

    def write(self, folder: Path) -> Path:
        """The circuit as ``folder/p.kicad_sch`` with its project file."""
        root = _uid("root")
        on = {pin: net for net, pins in self.nets.items() for pin in pins}
        libs: dict[str, str] = {}
        body: list[str] = []
        for i, (ref, part) in enumerate(self.parts.items()):
            libs[part["symbol"]], pins = _library_symbol(part["symbol"])
            x, y = 50.8 + 101.6 * (i % 6), 50.8 + 101.6 * (i // 6)
            body += _draw(ref, part, pins, on, root, x, y)
        folder.mkdir(parents=True, exist_ok=True)
        sch = folder / "p.kicad_sch"
        sch.write_text(
            f'(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") '
            f'(uuid "{root}") (paper "A0") (lib_symbols {" ".join(libs.values())}) '
            f'{" ".join(body)} (sheet_instances (path "/" (page "1"))) (embedded_fonts no))')
        sch.with_suffix(".kicad_pro").write_text(json.dumps(
            {"meta": {"filename": "p.kicad_pro", "version": 3}, "sheets": [[root, "Root"]]}))
        return sch


def clean(name: str) -> Circuit:
    return copy.deepcopy(_parsed(name))


@functools.cache
def _parsed(name: str) -> Circuit:
    return Circuit(name)


def _uid(key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, key))


def _draw(ref: str, part: dict, pins: list, on: dict, root: str, x: float, y: float) -> list[str]:
    """The symbol at (x, y), and on each pin a label or a no-connect mark."""
    font = "(effects (font (size 1.27 1.27)))"
    texts = "".join(f'(property "{k}" "{v}" (at {x} {y} 0) {font})' for k, v in (
        ("Reference", ref), ("Value", part["value"]), ("Footprint", part["footprint"]),
        ("Datasheet", "~")))
    ids = "".join(f'(pin "{n}" (uuid "{_uid(ref + "." + n)}"))' for n, _, _ in pins)
    out = [(f'(symbol (lib_id "{part["symbol"]}") (at {x} {y} 0) (unit 1) (exclude_from_sim no) '
            f'(in_bom yes) (on_board yes) (dnp {"yes" if part["dnp"] else "no"}) '
            f'(uuid "{_uid(ref)}") {texts} {ids} (instances (project "p" (path "/{root}" '
            f'(reference "{ref}") (unit 1)))))')]
    for number, px, py in pins:
        at, net = f"(at {round(x + px, 4)} {round(y - py, 4)}", on.get(f"{ref}.{number}")
        uid = f'(uuid "{_uid(f"label {ref}.{number}")}")'
        out.append(f'(global_label "{net}" (shape input) {at} 0) {font} {uid})' if net
                   else f"(no_connect {at}) {uid})")
    return out


@functools.cache
def _library_symbol(lib_id: str) -> tuple[str, list[tuple[str, float, float]]]:
    """KiCad's own one-unit symbol, renamed to its library id, and its pins' positions."""
    lib, name = lib_id.split(":")
    text = next(p for r in stock_symbol_roots() if (p := r / f"{lib}.kicad_sym").is_file()
                ).read_text(encoding="utf-8")

    def block(symbol: str) -> str:
        return re.search(rf'(?ms)^\t\(symbol "{re.escape(symbol)}"$.*?^\t\)$', text)[0]

    drawn, source = block(name), name
    if parent := re.search(r'\(extends "([^"]+)"\)', drawn):
        source = parent[1]
        drawn = block(source)
    assert not re.search(rf'\(symbol "{re.escape(source)}_[2-9]_', drawn), f"{lib_id}: units"
    pins = [(re.search(r'\(number "([^"]*)"', pin)[1],
             *map(float, re.search(r"\(at (\S+) (\S+)", pin).groups()))
            for pin in re.findall(r"(?ms)^\t\t\t\(pin .*?^\t\t\t\)$", drawn)]
    drawn = drawn.replace(f'(symbol "{source}"', f'(symbol "{lib_id}"', 1)
    return drawn.replace(f'(symbol "{source}_', f'(symbol "{name}_'), pins
