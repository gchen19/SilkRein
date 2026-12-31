"""What KIND of part a symbol, a value, a footprint or a reference says it is (#366).

Each function reads one source and answers ``None`` when that source does not say; weighing
the sources is :mod:`.identify`'s work.
"""
from __future__ import annotations

import re
from collections.abc import Collection

from .pin_names import NAMED_BY_KIND, norm, split_index

#: ``kind: (words for a message, article included)``.
KINDS: dict[str, str] = {
    "linear_regulator": "a linear regulator", "switching_regulator": "a switching regulator",
    "charge_pump": "a charge pump", "voltage_reference": "a voltage reference",
    "shunt_reference": "a shunt reference",
    "nmos": "an N-channel MOSFET", "pmos": "a P-channel MOSFET",
    "npn": "an NPN transistor", "pnp": "a PNP transistor", "transistor": "a transistor",
    "thyristor": "a thyristor", "diode": "a diode", "led": "an LED",
    "opamp": "an op-amp", "comparator": "a comparator", "mcu": "a microcontroller",
    "ic": "a chip",
    "connector": "a connector", "test_point": "a test point",
    "resistor": "a resistor", "resistor_array": "a resistor array",
    "capacitor": "a capacitor", "polarized_capacitor": "a polarised capacitor",
    "inductor": "an inductor", "ferrite_bead": "a ferrite bead", "crystal": "a crystal",
    "switch": "a switch", "fuse": "a fuse", "transformer": "a transformer", "relay": "a relay",
    "battery": "a battery", "mechanical": "a mechanical part", "unknown": "an unknown part",
}
TRANSISTORS = frozenset({"nmos", "pmos", "npn", "pnp", "transistor"})
OPPOSITE = {"nmos": "pmos", "pmos": "nmos", "npn": "pnp", "pnp": "npn"}

#: The symbols that draw numbered pins in one or two columns: KiCad's generic ones, its pin
#: header, socket and plug forms, and its screw terminals.
STRIP = re.compile(r"^(?:Connector_Generic[A-Za-z_]*:Conn|Connector:(?:Conn|Screw_Terminal))"
                   r"_(\d+)x(\d+)(?:_|$)")

_LIBRARY = [(re.compile(rx), kind) for rx, kind in (
    (r"Regulator_Linear$", "linear_regulator"),
    (r"Regulator_SwitchedCapacitor$", "charge_pump"),
    (r"Regulator_(Switching|Controller)$|Converter_DCDC$", "switching_regulator"),
    (r"Amplifier_Operational$", "opamp"), (r"Comparator$", "comparator"),
    (r"(MCU|CPU|DSP)_", "mcu"), (r"CPU$", "mcu"),
    (r"Diode(_Laser)?$", "diode"), (r"LED$", "led"), (r"Switch$", "switch"), (r"Relay", "relay"),
    (r"Transformer$", "transformer"), (r"Triac_Thyristor$", "thyristor"),
    (r"Mechanical$|Graphic$", "mechanical"),
    ((r"(4xxx|74x|Amplifier_|Analog|Audio|Battery_Management|Buffer|CPLD|Diode_Bridge|Display|"
     r"Driver|FPGA|GPU|Interface|Isolator|Logic|Memory|Motor|Oscillator|Potentiometer_Digital|"
     r"Power_|RF|Reference_Current|Regulator_Current|Security|Sensor|Timer|Video)"), "ic"),
)]
_DEVICE = [(re.compile(rx), kind) for rx, kind in (
    (r"R_Pack|R_Network", "resistor_array"), (r"R(_|$)|Thermistor|Varistor", "resistor"),
    (r"C_Polarized", "polarized_capacitor"), (r"C(_|$)", "capacitor"),
    (r"L(_|$)", "inductor"), (r"FerriteBead", "ferrite_bead"),
    (r"D_Bridge", "ic"), (r"D(_|$)", "diode"), (r"LED", "led"), (r"Crystal|Resonator", "crystal"),
    (r"(Poly)?[Ff]use", "fuse"), (r"Battery", "battery"), (r"Transformer", "transformer"),
    (r"RotaryEncoder", "switch"), (r"VoltageDivider", "resistor_array"),
    (r"Q_(NMOS|NIGBT)|NMOS", "nmos"), (r"Q_PMOS|PMOS", "pmos"), (r"Q_NPN|NPN", "npn"),
    (r"Q_PNP|PNP", "pnp"), (r"Q_(SCR|Triac)", "thyristor"), (r"Q_", "transistor"),
)]
_NOT_ONE_TRANSISTOR = re.compile(r"IGBT|DARLINGTON ARRAY|JFET|DEPLETION")


def is_strip(lib_id: str) -> bool:
    """A pin-header symbol: one or two columns of numbered pins. It says of no part what it is,
    a header or a chip somebody had no symbol for."""
    return bool(STRIP.match(lib_id or ""))


def strip_pads(lib_id: str) -> list[str]:
    m = STRIP.match(lib_id or "")
    return [str(i) for i in range(1, int(m[1]) * int(m[2]) + 1)] if m else []


def transistor_kind(text: str) -> str | None:
    """The polarity a symbol's name or description states; ``transistor`` when it states
    two, or a type this module has no drawing rule for."""
    u = text.upper()
    if not re.search(r"MOSFET|MOS\b|[NP]-?FET\b|[NP][- ]?CH(ANNEL)?\b|NPN|PNP|TRANSISTOR|IGBT"
                     r"|JFET", u):
        return None
    said = {k for k, rx in (("nmos", r"\bN[- ]?CH(ANNEL)?\b|\bN[- ]?(MOS|FET)"),
                            ("pmos", r"\bP[- ]?CH(ANNEL)?\b|\bP[- ]?(MOS|FET)"),
                            ("npn", r"NPN"), ("pnp", r"PNP")) if re.search(rx, u)}
    if len(said) == 1 and not _NOT_ONE_TRANSISTOR.search(u):
        return said.pop()
    return "transistor"


def symbol_kind(lib_id: str, text: str = "", pin_names: Collection[str] = ()) -> str | None:
    """The kind a symbol draws: from its library, then its name and description (``text``),
    then the names of its pins. ``None`` for a generic strip, which draws no kind of part."""
    lib, _, name = lib_id.partition(":")
    said = f"{name} {text}"
    if lib in ("Connector", "Jumper") or lib.startswith("Connector_"):
        test_point = name.startswith("TestPoint")
        return None if is_strip(lib_id) else "test_point" if test_point else "connector"
    if lib == "Reference_Voltage":
        shunt = re.search("SHUNT|TL431|LM431", said.upper())
        return "shunt_reference" if shunt else "voltage_reference"
    if lib.startswith("Transistor_"):
        return transistor_kind(text) or "transistor"
    if lib == "Device":
        return next((k for rx, k in _DEVICE if rx.match(name)), None)
    known = next((k for rx, k in _LIBRARY if rx.match(lib)), None)
    return known or kind_of_pins(pin_names, said)


def kind_of_pins(names: Collection[str], text: str = "") -> str | None:
    """A kind that a set of pin names leaves no doubt about, the polarity of a transistor
    from ``text``; ``None`` for anything else."""
    said = {split_index(norm(n))[0] for n in names if norm(n)} - {"NC", "EP", "PAD"}
    fet, bjt = NAMED_BY_KIND["nmos"], NAMED_BY_KIND["npn"]
    for table in (fet, bjt):
        if said and {table.get(n) for n in said} >= set(table.values()) and said <= set(table):
            stated = transistor_kind(text)
            fits = ("nmos", "pmos") if table is fet else ("npn", "pnp")
            return stated if stated in fits else "transistor"
    if said and said <= {"A", "K", "ANODE", "CATHODE"} and len(said) == 2:
        return "led" if re.search(r"(?<![A-Z])LED(?![A-Z])", text.upper()) else "diode"
    if {"+", "-"} <= {norm(n) for n in names}:
        return None                     # an op-amp or a comparator: the drawing is the same
    if _LDO_IN & said and _LDO_OUT & said and "GND" in said and said <= _LDO_ANY:
        return "linear_regulator"
    return None


_LDO_IN = {"VIN", "IN", "VI"}
_LDO_OUT = {"VOUT", "OUT", "VO"}
_LDO_ANY = _LDO_IN | _LDO_OUT | {"GND", "EN", "ADJ", "FB", "PG", "BYP", "NR", "SENSE"}

_WORDS = {"LDO": "linear_regulator", "OPAMP": "opamp", "OPA": "opamp",
          "BUCK": "switching_regulator", "BOOST": "switching_regulator",
          "COMPARATOR": "comparator", "NMOS": "nmos", "PMOS": "pmos", "NPN": "npn", "PNP": "pnp",
          "MCU": "mcu"}


def purpose_kind(purpose: str | None, by_reference: str | None) -> str | None:
    """The kind the opening words of a part's ``purpose`` give it (``Low-side N-MOSFET. …``),
    when they fit its reference: what follows may speak of the parts around it."""
    opening = re.split(r"[.,;:(]", str(purpose or ""), maxsplit=1)[0]
    if re.search(r"stand-?in|placeholder", opening, re.IGNORECASE):
        return None
    if by_reference == "transistor":
        said = transistor_kind(opening)
        return said if said in OPPOSITE else None
    return value_words_kind(opening) if by_reference in ("ic", None) else None


def value_words_kind(value: str | None) -> str | None:
    """The kind a part's VALUE spells as a word of its own: ``LDO_3V3``, ``MCU``."""
    words = re.split(r"[^A-Z]+", re.sub(r"OP[- ]AMP", "OPAMP", str(value or "").upper()))
    said = {_WORDS[w] for w in words if w in _WORDS}
    return said.pop() if len(said) == 1 else None


#: Words that describe an LED and nothing else, so ``"LED OVP 24V"`` is not one.
_LED_WORDS = frozenset({
    "LED", "RED", "GREEN", "BLUE", "YELLOW", "AMBER", "ORANGE", "WHITE", "PINK", "GRN",
    "BLU", "YEL", "WHT", "SMD", "THT", "STATUS", "STAT", "POWER", "PWR", "INDICATOR",
})


def says_led(symbol_name: str, value: str, footprint: str) -> bool:
    """A symbol, value or footprint that says "LED" as a word of its own: one a rectifier
    or a clamp has no reason to carry (``B340A SEALED``, ``TVS VLED``, ``LED OVP``)."""
    words = {w for w in re.split(r"[^A-Z0-9]+", str(value).upper()) if w}
    if "LED" in words and all(w in _LED_WORDS or w.isdigit() for w in words):
        return True
    package = str(footprint or "").rpartition(":")[2]
    return any(re.match(r"LED(?![A-Z])", s.upper()) for s in (symbol_name, package))


#: What a footprint is made for, matched on ``LIBRARY:NAME`` in capitals; the first wins.
_FOOTPRINTS = [(re.compile(rx), kind) for rx, kind in (
    ((r"^(CONNECTOR|TERMINALBLOCK)[^:]*:|:.*(PIN_?(HEADER|SOCKET)|(^|[^A-Z])CONN|TERMINAL_?BLOCK"
      r"|DSUB|D-SUB|RJ\d\d|IDC|USB_|TYPE-?C[-_]|BARREL_?JACK|JST|MOLEX|PHOENIX|HIROSE|SAMTEC"
      r"|SMA_|U\.?FL|HDR|TAG-CONNECT|CARD_?SLOT|SOCKET_STRIP)"), "connector"),
    (r"^CAPACITOR_TANTALUM|:(CP_|CP$|C_ELEC|TANTALUM)", "polarized_capacitor"),
    (r"^OSCILLATOR:|:OSCILLATOR", "ic"), (r":CRYSTAL|:RESONATOR", "crystal"), (r":SW_", "switch"),
    (r":R_ARRAY", "resistor_array"),
    (r":MOUNTINGHOLE", "mechanical"),
)]


def footprint_kind(footprint: str | None) -> str | None:
    """The kind a footprint is made for: a connector, or a capacitor whose land pattern marks
    the positive pad (KiCad's ``CP_*``). A chip package says nothing."""
    lib, _, name = str(footprint or "").upper().rpartition(":")
    return next((kind for rx, kind in _FOOTPRINTS if rx.search(f"{lib}:{name}")), None)


_PREFIX = {"R": "resistor", "C": "capacitor", "L": "inductor", "D": "diode", "Q": "transistor",
           "U": "ic", "IC": "ic", "VR": "ic", "RN": "resistor_array", "FB": "ferrite_bead",
           "F": "fuse", "Y": "crystal", "XTAL": "crystal", "SW": "switch", "S": "switch",
           "K": "relay", "BT": "battery", "LED": "led", "J": "connector", "P": "connector",
           "JP": "connector", "CN": "connector", "CON": "connector", "X": "connector",
           "TB": "connector", "USB": "connector", "TP": "test_point", "H": "mechanical",
           "FID": "mechanical", "MH": "mechanical", "CR": "diode", "ZD": "diode"}


def reference_kind(ref: str) -> str | None:
    """The kind a reference designator's letters stand for: ``Q3`` a transistor, ``Rg`` a
    resistor, ``Cmcu`` a capacitor."""
    letters = re.match(r"[A-Z]*", ref)
    return _PREFIX.get(letters.group(0)) if letters else None
