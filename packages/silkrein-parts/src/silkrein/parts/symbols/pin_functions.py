"""What a pin's function word means, and which KiCad pin type it gets (#574).

One vocabulary, read by the extractor's prompt text, both symbol layouts, the
unit detector and the scorer. :func:`normalize_function` accepts every word that
was ever valid (old checkpoints, the ground-truth schema, the scorer) and returns
the canonical one.

:func:`electrical_type` is the only place a pin gets its type. A word that names
the direction (``digital_in``, ``open_drain``) decides it. A coarse word
(``digital_io`` from an old checkpoint, ``analog_io``, ``unclassified``) does not
say who drives the net, so the pin's NAME does: without that no generated symbol
ever had an output pin, and ERC could not see two shorted outputs.

One name corrects a stated direction: an SMBus alert that was read as an output. The
bus makes that line a wired AND, and the datasheets print the pin as plain "O" (#805).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property, lru_cache
from typing import Literal

from silkrein.core.authoring.sch.pin_roles import _normalize_segments

PinElectricalType = Literal[
    "input", "output", "bidirectional", "tri_state",
    "passive", "free", "unspecified",
    "power_in", "power_out", "open_collector", "open_emitter",
    "no_connect",
]

#: Canonical function word -> KiCad pin type. ``test``: a test pin is tied or
#: left open as the datasheet says, so nothing may be claimed about it.
FUNCTION_TO_ELECTRICAL: dict[str, PinElectricalType] = {
    "power_in": "power_in",
    "power_out": "power_out",
    "ground": "power_in",        # KiCad convention: GND pins are power_in.
    "digital_in": "input",
    "digital_out": "output",
    "digital_io": "bidirectional",
    "bidirectional": "bidirectional",
    "open_drain": "open_collector",
    "open_emitter": "open_emitter",
    "tri_state": "tri_state",
    "analog_in": "input",
    "analog_out": "output",
    "analog_io": "passive",
    "passive": "passive",
    "clock": "input",
    "clock_in": "input",
    "clock_out": "output",
    "reset": "input",
    "reset_in": "input",
    "reset_out": "output",
    "enable": "input",
    "exposed_pad": "passive",    # 85 of 139 stock pads; not every pad is ground.
    "reserved": "passive",       # Often must be tied; no_connect would warn then.
    "test": "passive",
    "nc": "no_connect",
    "unclassified": "passive",
}

#: Other spellings of the words above.
FUNCTION_ALIASES: dict[str, str] = {
    "digital_input": "digital_in", "input": "digital_in", "in": "digital_in",
    "digital_output": "digital_out", "output": "digital_out", "out": "digital_out",
    "push_pull": "digital_out",
    "digital": "digital_io", "io": "digital_io", "digital_bidirectional": "bidirectional",
    "inout": "bidirectional", "bidir": "bidirectional",
    "open_collector": "open_drain", "open_drain_output": "open_drain",
    "open_collector_output": "open_drain", "od": "open_drain", "oc": "open_drain",
    "tristate": "tri_state", "three_state": "tri_state", "tri_state_output": "tri_state",
    "analog_input": "analog_in", "sense": "analog_in",
    "analog_output": "analog_out", "analog": "analog_io",
    "clock_input": "clock_in", "clock_output": "clock_out",
    "reset_input": "reset_in", "reset_output": "reset_out",
    "power": "power_in", "power_input": "power_in", "supply": "power_in",
    "power_output": "power_out",
    "gnd": "ground", "thermal_pad": "exposed_pad", "ep": "exposed_pad",
    "no_connect": "nc", "not_connected": "nc", "n_c": "nc", "dnc": "nc",
    "rsvd": "reserved", "free": "passive", "unspecified": "unclassified", "unknown": "unclassified",
    "": "unclassified",
}

#: Words that do not say who drives the net; the pin's name is asked instead.
COARSE_FUNCTIONS = frozenset({"digital_io", "analog_io", "clock", "reset", "unclassified"})

#: Words only a direction-naming extractor uses. One of them on a part means its
#: ``digital_io`` pins really go both ways (see :func:`settle_vocabulary`).
_DIRECTED = frozenset({
    "digital_in", "digital_out", "open_drain", "open_emitter", "tri_state",
    "clock_in", "clock_out", "reset_in", "reset_out", "bidirectional",
})
_DIRECTED_ANALOG = frozenset({"analog_in", "analog_out"})


def is_known_function(function: str | None) -> bool:
    word = _word(function)
    return word in FUNCTION_TO_ELECTRICAL or word in FUNCTION_ALIASES


def normalize_function(function: str | None) -> str:
    """The canonical word for ``function``; ``unclassified`` when it is none."""
    word = _word(function)
    word = FUNCTION_ALIASES.get(word, word)
    return word if word in FUNCTION_TO_ELECTRICAL else "unclassified"


def _word(function: str | None) -> str:
    return re.sub(r"[\s\-/]+", "_", (function or "").strip().lower())


def settle_vocabulary(functions: Iterable[str | None], names: Iterable[str] = ()) -> list[str]:
    """Canonical words for one part's pins, in order; ``names`` are the same pins'.

    ``digital_io`` meant "any logic pin" in the old vocabulary and means "both
    ways" in the present one. A part whose other pins carry directions was read
    with the present one, so its ``digital_io`` becomes ``bidirectional`` and no
    name rule may turn it into an input. In the same way ``analog_io`` on both IN1
    and OUT1 of such a part is a switch and its two contacts (CD4066): an
    amplifier's would be analog_in and analog_out.
    """
    words = [normalize_function(f) for f in functions]
    directed = not _DIRECTED.isdisjoint(words)
    if directed or not _DIRECTED_ANALOG.isdisjoint(words):
        ends = [_THROUGH.fullmatch(name_segments(n)[0]) if w == "analog_io" else None
                for w, n in zip(words, names, strict=False)]
        if {m["end"] for m in ends if m} == {"IN", "OUT"}:
            words = ["passive" if m else w for w, m in zip(words, ends, strict=True)]
    return ["bidirectional" if w == "digital_io" and directed else w for w in words]


# --- names --------------------------------------------------------------------


def name_segments(name: str) -> list[str]:
    """Core's segments, with KiCad's ``V_{DD}`` / ``~{RST}`` markup and the ``#`` of an
    active-low ``RST#`` taken off."""
    plain = re.sub(r"[_^~]\{([^}]*)\}", r"\1", name or "")
    return [s.rstrip("# ") for s in _normalize_segments(plain)]


def _rx(*alternatives: str) -> re.Pattern[str]:
    return re.compile("|".join(alternatives))


_NC = _rx(r"N\.?C\.?\d*", r"NOT?_?CONNECT(ED)?", r"NIC")
_DO_NOT_CONNECT = _rx(r"DNC\d*", r"DNU\d*", r"DO_NOT_CONNECT")
_RESERVED = _rx(r"RSVD?\w*", r"RESERVED\w*", r"RFU\d*")
_EXPOSED_PAD = _rx(r"EP(AD)?\d*", r"E_?PAD", r"(EXPOSED|THERMAL|POWER)[_ ]?PAD", r"PAD", r"TAB",
                   r"MB\d*", r"MOUNTING[_ ]?BASE")       # Nexperia; no stock part has a pin MB
_GROUND = _rx(r"([APDIOS]|PWR)?GND[A-Z0-9_]*", r"GROUND", r"RTN(PAD)?", r"VSS[A-Z0-9_]*",
              r"V-", r"VS-", r"-VS", r"-V", r"V(CC|DD)-", r"VEE\w*", r"VSN")
_SUPPLY = _rx(r"[APDS]?V(DD|CC|BAT|SYS|BUS|IO|LOGIC|BB|PP)[A-Z0-9_+]*",
              r"[APDS]?VIN(\d+|[A-D]|_\w+)?", r"V[MS](\d+|[A-C]|\+)?(_\w+)?",
              r"\+V[SDC]*", r"V\+", r"\dV\d[AD]?", r"VSP", r"V?REG_?IN", r"DCIN", r"VDRV")
# A supply's name plus what is done with it: a sense, a select, a status.
_ABOUT_A_SUPPLY = _rx(
    r"(?P<rail>([APD]?V|BUS|BAT|SYS|GND)[A-Z0-9_+]*?)(_|(?<=BUS|VCC|VDD|VPP|BAT|OUT))"
    r"(?P<what>DET|SEL|SNS|SENSE|MON|EN|DIS|CTRL|LO|OK|PG|GOOD|RATIO|FAULT|FLT)"
    r"(ECT|ITOR|ABLE)?(\d*|_?[NP]|[+\-])")
_CURRENT_OUTPUT_VOLTAGE = _rx(r"VIOUT\w*")      # ACS7xx: an analog output, not a rail
# A supply a chip makes for itself. VREGIN is the input of that regulator, and PVCC
# the power stage's supply (TPA3116): as outputs they hid a rail nobody drives.
_REGULATED = _rx(r"(INT|DR)VCC", r"VREG(?!_?IN)\w*", r"REGOUT\d*", r"LDO(OUT|\d)?", r"VCAP\w*",
                 r"L?DO_?OUT", r"V?REG_?OUT", r"OUT_LDO", r"\dV\dOUT", r"VL")
_VOUT = _rx(r"VOUT\w*", r"V?OUT\d?", r"VO\d?", r"OUTPUT")
_SWITCH = _rx(r"SW([ABNP]?\d*|\d?_\w+)", r"LX\w*", r"PH\d*", r"PHASE\d*")
# What names the switch node itself: no SW_EN, no SWP.
_SWITCH_NODE = _rx(r"(SW|LX|PH|PHASE)(\d*[AB]?|[AB]\d+)")
# What only a converter has beside one: a regulation loop, or a capacitor that lifts its
# high-side gate. Measured over KiCad's library: PH and PHASE are the direction inputs of a
# bridge (DRV8838, DRV8800), SW1 a strap of a prescaler or a row of an LED matrix.
_LOOP = _rx(r"\w*FB\w{0,2}", r"COMP\d*", r"ITH\d*", r"VOUT\d*", r"VSENSE\d*", r"VOS\d*")
_BOOTSTRAP = _rx(r"V?BO?O?ST\d*", r"BOOT\d*", r"BTST\d*")
_PWM_IN = _rx(r"PWM\d*")
# A controller's SW pin returns the gate drive; its external transistors drive the node.
_HIGH_SIDE_GATE = _rx(r"(HG|TG|UG|DH|GH|HO)\d*", r"DHI", r"TG[LS]", r"DRVH\d*", r"HI?DRV\d*",
                      r"[HU]GATE\d*")
_PORT = _rx(r"P[A-G]\d+")
_INPUT_RAIL = _rx(r"P?VIN\w*", r"IN\d?", r"INPUT")

# The SMBus alert line, by the names that can mean nothing else. A plain ALERT may be a
# push-pull output (AD7380).
_SMBUS_ALERT = _rx(r"N?[SP]MB(US)?_?(ALERT|ALRT)(\d*|[AB]|_?[NB])")
_OPEN_DRAIN = _rx(
    _SMBUS_ALERT.pattern,
    r"N?(INT|IRQ|ALERT|ALRT|FAULT|FLT|FLAG|FLG|ERR|PG|PGOOD|PWRGD|PWROK|POK|CHRG|CHG"
    r"|OCP?|OTW|THERM|RDY|READY|STAT)(\d*|[AB]|N|_?N)",
    r"OPEN_?DRAIN", r"DISCH", r"VBUS_LO", r"VCC_LO")
_DRIVEN_CLOCK = _rx(r"\w*(CLK(\d+[KM]?(HZ)?)?|OSC|RST|RESET|REF|TX|RX|CE)_?O(UT)?\w*",
                    r"X2", r"TXD_?OUT")
_BIDIRECTIONAL = _rx(
    r"SDA\w*", r"SDIO\w*", r"SWDIO\w*", r"IO_?\d+\w*", r"GP(IO)?_?[A-Z]?\w*\d*",
    r"P[A-K]_?\d+", r"P\d[._]?\d*", r"DQ\d*", r"DB?\d+", r"AD\d+", r"SIO\d", r"MDIO",
    r"D[+\-PM]", r"USB_?D?[MNP+\-]\w*", r"UD[+\-]", r"CAN[HL]\d?", r"B\d+", r"DATA?\d*",
    r"DQS\w*", r"I/O\w*", r"1-?WIRE", r"CC\d")
_PASSIVE = _rx(
    r"NR", r"BP", r"BYP\w*", r"SS", r"SS/TR", r"RSET\w*", r"ISET\w*",
    r"RT\d?", r"RT_?(CT|CLK|SYNC|SET|ADJ|OFF|ON|DEL)\w*",      # not RTS, a UART output
    r"BST\w*", r"BOOT", r"BOOST\w*", r"V(BST|BOOT)\d*", r"BTST", r"CB(OOT)?\w*",
    r"C\d[+\-PN]", r"CP[+\-PNHL12]?",
    r"CFLY\w*", r"CT", r"CX", r"RX", r"COSC", r"REXT", r"IREF", r"IP[+\-]", r"VREF\w*",
    r"REF\w*", r"COMP\d?", r"ITH", r"VC", r"SW\d*", r"LX\d*", r"L\d", r"FILT\w*", r"CEXT")
_INPUT = _rx(
    # signals
    r"[DSA]?S?IN(PUT)?[A-H]?\d*[+\-PN]?", r"\d+IN[+\-PN]?", r"IN[+\-]?_?[A-H\d]?", r"[+\-]",
    r"AIN[A-Z0-9_+\-]*", r"AN\d+", r"ADC\w*", r"VIN[+\-PN]", r"V?FB\w*", r"ADJ", r"COMP[+\-]",
    r"V?(SNS|SENSE)\w*", r"VOS", r"[IS]SENSE\w*", r"IS[+\-NP]", r"CS[+\-PN]", r"SR[PN]", r"ILIM\w*",
    # selects, enables, resets
    r"\d*(CS|CE|OE|WE|RE|DE|LE|WR|RD|RAS|CAS|CKE|LD|CLR|PRE|LDAC|CLRN)[\dNB]*", r"SS\w?", r"N?SS",
    r"NCS", r"CSN", r"CSB", r"CSX", r"EN\w*", r"\w+_EN", r"SHDN\w*", r"SHUTDOWN", r"SD",
    r"N?SLEEP", r"STBY", r"STANDBY", r"N?RST\w*", r"N?RESET\w*", r"MCLR\w*", r"MR\d?", r"TRST",
    # clocks and serial
    r"SCLK\w*", r"SCK\w*", r"SCL\w*", r"CLK\w*", r"CLOCK", r"CK", r"CP\d?", r"MCLK", r"BCLK",
    r"LRCLK", r"XTAL1", r"XI", r"XIN\w*", r"PW?DN", r"OSC(1|I|_?IN)", r"XTAL_?IN",
    r"MOSI\w*", r"SDI\w*", r"SI", r"DI\d*", r"TDI", r"TCK", r"TMS", r"SWCLK", r"TXD?\d*",
    r"TXD_?IN", r"CTS\d?", r"DSR\d?", r"DCD\d?", r"RI\d?",
    # straps and controls
    r"A\d{1,2}", r"AD(DR|R)?\d*", r"ADDR\w*", r"BA\d", r"DIR\w*", r"\d+DIR", r"SEL\w*", r"S\d",
    r"MODE\d*", r"CFG\d*", r"CONF\w*", r"TEST\d*", r"WP\w*", r"HOLD", r"WDI", r"SYNC\w*",
    r"BOOT\d", r"PWM\w*", r"PH(ASE)?", r"STEP", r"\d+[A-D]\d*", r"I\d+", r"TRI?G\w*",
    r"THR\w*", r"CV", r"CONT", r"REFIN\w*", r"PROG\w*", r"HIN\d*", r"LIN\d*", r"R\dIN", r"T\dIN",
    r"ON", r"TACH\d*", r"VPP", r"DT", r"INH", r"UVLO", r"OVLO", r"OVP", r"UV", r"OV", r"LOAD",
    r"LAT(CH)?", r"STROBE", r"STB")
# One letter is a logic input on a gate and a transistor terminal elsewhere.
_LOGIC_LETTER = _rx(r"[A-HJ-NP]")
_OUTPUT = _rx(
    r"(D|S|A|DS|V|I)?OUT(PUT)?[A-H]?\d*[+\-PN]?", r"VOUT\w*", r"\d?OUT\d*", r"OUT[LR][NP]?",
    r"SDO\w*", r"MISO\w*", r"SO", r"DO", r"TDO", r"SWO", r"Q\d*", r"\d*Q[A-H]?\d*", r"\d*Y\d*",
    r"Y[A-H]", r"XTAL2", r"XO\w*", r"XOUT\w*", r"OSC(2|O|_?OUT)", r"\w*CLK_?OUT\w*", r"MCO\d*",
    r"[HL]O\d?", r"[HL]?GATE[A-H]?\d*", r"[TB]G\d?", r"DR[VH]\w*", r"[DU]G(ATE)?\d*", r"SEG_?\d+",
    r"COM\d+", r"LED\d+", r"RO", r"RXD\d*", r"RX_?OUT\d*", r"T\d_?OUT", r"RESET_?OUT",
    r"RST_?O(UT)?", r"RTS\d?", r"DTR\d?", r"TX[DEN]*[+\-PN]", r"TXEN", r"WDO", r"PFO", r"SQW",
    r"CEO", r"DAC_?OUT\w*", r"PWM_?OUT\w*", r"CO\d*", r"CARRY", r"BUSY", r"EOC",
    r"DRDY", r"DREQ", r"CLKO")

# A crystal has X1 and X2; a multiplexer also X0, and a multiplier Y1 and Y2.
_CHANNEL_X = _rx(r"X0", r"Y2")

# Logic-gate and strap names. On a pin read as analog they are a multiplexer's
# channels (Y0, S1A, COM1, 1A), and no side of a switch is the driver.
_CONTACT = _rx(r"\d*[SXYZ]\d*[AB]?", r"COM\d*", r"N[OC]\d*", r"[AB]\d{1,2}", r"\d+[A-D]\d*",
               r"[DI]\d+", r"D[AB]", r"Q\d*")

# Bare + and - are an amplifier's inputs. A bridge, an LED and a buzzer have them too.
_SIGNS = frozenset("+-")
_AMPLIFIED = _rx(r"V?OUT\w*", r"VO\d?", r"OUTPUT")
# A rail and nothing else, whatever else the part does.
_PLAIN_SUPPLY = _rx(r"V(CC|DD)[AD]?\d?", r"[ADP]V(CC|DD)\d?", r"VDD_?IO\d?", r"VBAT\d?")
_PLAIN_GROUND = _rx(r"[ADP]?GND[AD]?\d?", r"[AD]?VSS[AD]?\d?", r"GROUND")

_SWITCHED = _rx(r"COM\d*", r"N[OC]\d*", r"\d*[XYZ]\d*")
_THROUGH = _rx(r"\d*(?P<end>IN|OUT)(PUT)?_?[A-H]?\d*[+\-PN]?")
# "IN/OUT 1", "CH 0 IN/OUT", "COM OUT/IN": one pin that is both.
_BOTH_WAYS = re.compile(r"(?<![A-Z])(IN\d*\s*/\s*OUT|OUT\d*\s*/\s*IN)(?![A-Z])")

# A discrete part's terminals, by the letter KiCad uses; "T" is a triac's main one.
_TERMINAL_WORDS = {
    "ANODE": "A", "CATHODE": "K", "KATHODE": "K", "COLLECTOR": "C", "EMITTER": "E", "BASE": "B",
    "GATE": "G", "DRAIN": "D", "SOURCE": "S", "KS": "S", "SUB": "SUB", "SUBSTRATE": "SUB",
    "MT": "T", "T": "T", "GS": "S", "GD": "D", **{letter: letter for letter in "ABCDEGKS"}}
_TERMINAL_SETS = tuple(map(frozenset, ("GDS", "BCE", "AK", "CE", "TG", "AG", "AC")))
_SUPERVISOR = _rx(r"N?(RESET|RST)\w*", r"V(DD|CC|IN)\d?", r"IN", r"GND", r"VSS", r"N?MR", r"WDI",
                  r"WDO", r"C[TD]", r"SENSE\d?", r"PF[IO]", r"N\.?C\.?", r"SRT", r"VBAT", r"SET\d?")
_OSCILLATOR = _rx(r"CLK(OUT)?", r"OUT(PUT)?", r"V(DD|CC)", r"GND", r"VSS", r"EN(ABLE)?", r"OE",
                  r"ST(BY)?", r"N\.?C\.?", r"E/?D", r"TRI-?STATE")


def _name_rules(*table: tuple[re.Pattern[str], PinElectricalType]) -> tuple:
    return table


# First match wins. Passive before input: SS is a soft-start capacitor on a
# regulator, and calling it an input would flag every correct one as undriven.
_SIGNAL_RULES = _name_rules(
    (_OPEN_DRAIN, "open_collector"), (_PASSIVE, "passive"), (_INPUT, "input"),
    (_OUTPUT, "output"), (_BIDIRECTIONAL, "bidirectional"))


def _terminal(name: str) -> str | None:
    """The terminal letter ``name`` stands for: "G" for 1G, G2, GN and GATE (G)."""
    word = re.sub(r"\(.*\)|\s", "", name)
    word = re.sub(r"^\d(?=\D)|(?<=\D)_?\d$", "", word)       # a channel
    word = re.sub(r"^([GDS])\d?_?[NP]$", r"\1", word)         # a complementary pair
    return _TERMINAL_WORDS.get(word)


@dataclass(frozen=True)
class PartNames:
    """What the pin names of the whole part say about one pin."""
    names: frozenset[str]
    count: int

    def any(self, rx: re.Pattern[str]) -> bool:
        return any(rx.fullmatch(n) for n in self.names)

    def all(self, rx: re.Pattern[str]) -> bool:
        return bool(self.names) and all(rx.fullmatch(n) for n in self.names)

    @property
    def switcher(self) -> bool:
        return (self.any(_SWITCH) and self.any(_GROUND)
                and (self.any(_INPUT_RAIL) or self.any(_SUPPLY))
                and not self.any(_PORT))        # an MCU's PH1 is no phase node

    @cached_property
    def converter(self) -> bool:
        """A switching converter with its own switch: a loop or a bootstrap capacitor beside
        the switch node, and no gate pin for an external high side. A bridge driven by PWM
        inputs (MP6536) has the bootstrap capacitors too, and is none."""
        return (self.switcher and not self.any(_HIGH_SIDE_GATE)
                and (self.any(_LOOP) or (self.any(_BOOTSTRAP) and not self.any(_PWM_IN))))

    @property
    def discrete(self) -> bool:
        return bool(self.terminals)

    @property
    def linear_regulator(self) -> bool:
        """IN, GND and OUT with no other supply. An H-bridge has IN1 and OUT1 too, and
        a VM or VS beside them: its IN1 is a logic input."""
        return (self.count <= 12 and not self.any(_SWITCH) and self.any(_INPUT_RAIL)
                and self.any(_GROUND) and self.names.isdisjoint({"IN+", "IN-"})
                and all(_INPUT_RAIL.fullmatch(n) or not _SUPPLY.fullmatch(n)
                        for n in self.names))

    @property
    def analog_switch(self) -> bool:
        """COM1 between NO1 and NC1, Z among Y0..Y7 or X among X0..X7: contacts, which
        pass a signal either way."""
        return (self.any(_rx(r"COM\d*")) and self.any(_rx(r"NO\d*"))) or (
            self.any(_rx(r"\d*Y\d+")) and self.any(_rx(r"\d*Z\d*"))) or (
            {"X", "X0", "X1"} <= self.names)

    @property
    def amplifier(self) -> bool:
        """An output, a supply or a ground beside + and -."""
        return self.any(_AMPLIFIED) or self.any(_SUPPLY) or self.any(_GROUND)

    @cached_property
    def terminals(self) -> frozenset[str]:
        """The terminal letters of a transistor, diode, thyristor or optocoupler;
        empty when a pin of the part is no terminal. The metal tab, an unused pin and
        a placeholder named by its number do not count against it."""
        named = {n for n in self.names if not (
            _NC.fullmatch(n) or _EXPOSED_PAD.fullmatch(n) or n.isdigit())}
        letters = {_terminal(n) for n in named}
        if self.count > 16 or None in letters or not any(s <= letters for s in _TERMINAL_SETS):
            return frozenset()
        return frozenset(letters)

    def terminal_type(self, name: str) -> PinElectricalType:
        """A gate or a transistor's base is an input, as in KiCad's libraries, so ERC
        reports it left open. What the other terminals do is decided by the circuit,
        not by the part. ``B`` of a rotary encoder (A, B, C) is no base."""
        letter = _terminal(name_segments(name)[0])
        if letter == "B" and {"C", "E"} <= self.terminals and "D" not in self.terminals:
            return "input"
        return "input" if letter == "G" else "passive"

    @property
    def supervisor(self) -> bool:
        return 3 <= self.count <= 8 and self.any(_GROUND) and self.all(_SUPERVISOR)

    @property
    def oscillator(self) -> bool:
        return 3 <= self.count <= 6 and self.any(_GROUND) and self.all(_OSCILLATOR)

    def transceiver_port(self, name: str) -> bool:
        """``A3`` beside ``B3`` with a DIR pin or no outputs: a level shifter or
        bus transceiver, whose ports go both ways."""
        m = re.fullmatch(r"(\d*)([AB])(\d*)", name)
        if not m or not (m[1] or m[3]):
            return False
        twin = f"{m[1]}{'B' if m[2] == 'A' else 'A'}{m[3]}"
        if twin not in self.names:
            return False
        return any(re.fullmatch(r"\d*DIR\d*|T/R", n) for n in self.names) or not any(
            re.fullmatch(r"\d*[YQ]\d*|A[<>=]B\w*|\w*OUT\w*", n) for n in self.names)


@lru_cache(maxsize=512)
def _part(names: tuple[str, ...]) -> PartNames:
    return PartNames(frozenset(name_segments(n)[0] for n in names if n), len(names))


def part_names(names: Iterable[str]) -> PartNames:
    """The names of all pins of one part, ready to be asked about."""
    return _part(tuple(sorted(names)))


def is_ground_name(name: str) -> bool:
    """GND, VSS, V- and VEE: drawn at the bottom whatever word the pin carries."""
    return bool(_GROUND.fullmatch(name_segments(name)[0]))


def is_exposed_pad_name(name: str) -> bool:
    return bool(_EXPOSED_PAD.fullmatch(re.sub(r"[\s\-]+", "_", name_segments(name)[0])))


def is_terminal_name(name: str) -> bool:
    """G, 1S, ANODE2: a pin of a transistor, diode, thyristor or optocoupler."""
    return _terminal(name_segments(name)[0]) is not None


def is_logic_output_name(name: str) -> bool:
    """Q, ~{Q}, Q3, Y: no part has two of them on one node."""
    return re.fullmatch(r"[QY]\d*", name_segments(name)[0]) is not None


def is_reserved_name(name: str) -> bool:
    return bool(_RESERVED.fullmatch(name_segments(name)[0]))


def is_smbus_alert_name(name: str) -> bool:
    """Every function of the pin is an alert, and one is the SMBus one: ``ALERT/SMBALERT``
    but not ``GPIO3/SMBALERT``, which may drive its line."""
    segments = name_segments(name)
    return any(map(_SMBUS_ALERT.fullmatch, segments)) and all(
        map(_OPEN_DRAIN.fullmatch, segments))


def is_about_a_supply(name: str) -> bool:
    """VBUS_DET, VCCSEL, VOUT_SNS: named after a rail, not one."""
    first = name_segments(name)[0]
    return bool(_ABOUT_A_SUPPLY.fullmatch(first) or _CURRENT_OUTPUT_VOLTAGE.fullmatch(first))


# What is done with a rail, and what that makes the pin.
_ABOUT_TYPES: dict[str, PinElectricalType] = {
    **dict.fromkeys(("LO", "OK", "PG", "GOOD", "FAULT", "FLT"), "open_collector"),
    "CTRL": "output", "RATIO": "output"}
_SENSED = frozenset({"SNS", "SENSE", "DET", "MON"})


def _supply_type(name: str, function: str, part: PartNames) -> PinElectricalType | None:
    """The type of a pin whose name is, or resembles, a rail's."""
    about = _ABOUT_A_SUPPLY.fullmatch(name)
    ground = _GROUND.fullmatch(name)
    if about and (not ground or about["what"] in _SENSED):
        return _ABOUT_TYPES.get(about["what"], "input")
    if ground:
        return "power_in"
    if _CURRENT_OUTPUT_VOLTAGE.fullmatch(name):
        return "output"
    return _rail_type(name, part) if function == "unclassified" else _declared_analog(name, part)


def _declared_analog(name: str, part: PartNames) -> PinElectricalType | None:
    """A rail's name on a pin the extractor calls a signal: a converter's VOUT is
    then its sense pin, and VREG a node with a capacitor on it."""
    if part.switcher and name.startswith("V") and _VOUT.fullmatch(name):
        return "input"
    return "passive" if _REGULATED.fullmatch(name) and not _VOUT.fullmatch(name) else None


def _rail_type(name: str, part: PartNames) -> PinElectricalType | None:
    if _VOUT.fullmatch(name):
        drives = part.linear_regulator or (part.switcher and name.startswith("V"))
        return "power_out" if drives else None
    if _INPUT_RAIL.fullmatch(name) and not name.startswith(("VIN", "PVIN")):
        outputs = {"OUT", "VOUT", "OUTPUT", "OUT1", "VOUT1"} & part.names
        return "power_in" if outputs and part.linear_regulator else None
    if name == "VL":            # a switcher's own 5 V, an analog switch's logic supply
        return "power_out" if part.switcher else "power_in"
    if _REGULATED.fullmatch(name):
        return "power_out"
    return "power_in" if _SUPPLY.fullmatch(name) else None


def _type_of_segment(name: str, function: str, part: PartNames) -> PinElectricalType | None:
    supply = _supply_type(name, function, part)
    if supply is not None:
        return supply
    if (part.switcher and _SWITCH.fullmatch(name)) or (
            _DRIVEN_CLOCK.fullmatch(name) and not re.fullmatch(r"RXD_?IN", name)
            and not (name == "X2" and part.any(_CHANNEL_X))):
        return "output"
    contact = (_CONTACT if function == "analog_io" else _SWITCHED).fullmatch(name) and (
        function == "analog_io" or part.analog_switch)
    if contact or (name in _SIGNS and not part.amplifier):
        return "passive"
    if function != "analog_io":
        if part.transceiver_port(name) or _BIDIRECTIONAL.fullmatch(name):
            return "bidirectional"
        # SS and RX are a select and a receive line here, not capacitors.
        if _LOGIC_LETTER.fullmatch(name) or (
                function == "digital_io" and name in ("SS", "RX", "CT")):
            return "input"
    return next((t for rx, t in _SIGNAL_RULES if rx.fullmatch(name)), None)


def _unused_type(name: str, segments: list[str], part: PartNames) -> PinElectricalType | None:
    """The type of a pin named as unconnected or as the exposed pad."""
    if _DO_NOT_CONNECT.fullmatch(segments[0]):
        return "no_connect"
    if _NC.fullmatch(segments[0]):
        # "NC/GND" may be grounded, and a relay's or switch's NC is a contact.
        contact = any(re.fullmatch(r"NO\d*", n) for n in part.names)
        return "passive" if len(segments) > 1 or contact else "no_connect"
    return "passive" if is_exposed_pad_name(name) else None


def _type_by_name(name: str, function: str, part: PartNames) -> PinElectricalType | None:
    segments = name_segments(name)
    unused = _unused_type(name, segments, part) if function == "unclassified" else None
    if unused is not None:
        return unused
    if is_reserved_name(name):
        return "passive"        # often tied to ground; a guess at a driver would warn
    if _BOTH_WAYS.search(name.upper()):
        return "bidirectional" if function == "digital_io" else "passive"
    if (part.supervisor and re.fullmatch(r"N?(RESET|RST)\w*", segments[0])) or (
            part.oscillator and re.fullmatch(r"CLK|OUT(PUT)?", segments[0])):
        return "output"
    return next((t for s in segments if (t := _type_of_segment(s, function, part))), None)


def _is_switch_pin(name: str, function: str, part: PartNames) -> bool:
    """The switch pin of a switching converter, whatever its datasheet calls it: the I/O
    column says P, O, I/O and I for the same node (#1361). A pin read as no signal at all
    stays what it was read as."""
    return (function not in ("nc", "ground", "exposed_pad", "reserved", "test")
            and all(map(_SWITCH_NODE.fullmatch, name_segments(name))) and part.converter)


def electrical_type(
    name: str, function: str | None, all_names: Iterable[str] = (),
) -> PinElectricalType:
    """The KiCad type of one pin.

    ``all_names`` are the names of every pin of the part; they tell a regulator's
    OUT from a gate's and a transistor's ``B`` from a logic input. A function that
    names a direction wins over the name, but for an SMBus alert read as an output: it is
    ``open_collector``, so that two of them on one line are no ERC error. An alert read
    as an input is the host's side of the line and stays one. The switch pin of a switching
    converter is ``power_out`` under every function: its own transistors drive the net.
    """
    fn = normalize_function(function)
    part = part_names(all_names)
    if part.discrete and fn not in ("nc", "exposed_pad") and is_terminal_name(name):
        return part.terminal_type(name)
    if fn == "nc" and is_reserved_name(name):
        return "passive"        # the old prompt told the model to answer nc for these
    if _is_switch_pin(name, fn, part):
        return "power_out"
    if fn not in COARSE_FUNCTIONS:
        stated = FUNCTION_TO_ELECTRICAL[fn]
        return "open_collector" if stated == "output" and is_smbus_alert_name(name) else stated
    return _type_by_name(name, fn, part) or FUNCTION_TO_ELECTRICAL[fn]


def misread_rail(name: str, function: str | None, all_names: Iterable[str]) -> str | None:
    """``"supply"`` or ``"ground"`` when ``name`` is plainly that rail and ``function``
    says something else, so that ERC does not check the pin as one. The type stays as
    the function has it: which of the two was misread is for a person to say."""
    word = name_segments(name)[0]
    ground = _PLAIN_GROUND.fullmatch(word) is not None
    if not ground and not _PLAIN_SUPPLY.fullmatch(word):
        return None
    fn = normalize_function(function)
    fits = ("power_in", "power_out") if not ground else ("power_in",)
    if fn == "exposed_pad" or (electrical_type(name, function, all_names) in fits
                               and (ground or fn != "ground")):
        return None
    return "ground" if ground else "supply"


# --- parts known to pull down only --------------------------------------------

#: Comparators with an open-collector / open-drain output, and TTL gates of the
#: same kind. Nothing in a pin table tells them from the push-pull parts, and a
#: wired-OR of them is correct.
_OPEN_COLLECTOR_FAMILIES = _rx(
    r"(LM|KA|AZ|AS|TS|NJM)[123](93|39)(?!\d).*", r"(LMV|TSV?)3(31|91|93|39)(?!\d).*",
    r"(LM|NJM|KA|AZ|AS|SA|UPC|SGM)29(01|03)(?!\d).*", r"LM[123]1[19](?!\d).*", r"LM397(?!\d).*",
    r"MCP65(4[6-9]|6[6-9]|R46)(?!\d).*", r"TLV170[124](?!\d).*", r"TLV70[24][1-4](?!\d).*",
    r"(SN|MC|MM|CD|DM|M)?(54|74)[A-Z]*(01|03|05|06|07|09|12|15|22|26|33|38|136)(?!\d).*",
    r"(SN|DM)?(54|74)(LS)?1[67](?!\d).*",       # 74HC17 is a push-pull Schmitt buffer
    r"(SN|MC|NL)?74[A-Z]*[123]G(05|06|07|38)(?!\d).*")


def is_open_collector_family(part_number: str) -> bool:
    return bool(_OPEN_COLLECTOR_FAMILIES.fullmatch((part_number or "").strip().upper()))


__all__ = [
    "COARSE_FUNCTIONS",
    "FUNCTION_ALIASES",
    "FUNCTION_TO_ELECTRICAL",
    "PartNames",
    "PinElectricalType",
    "electrical_type",
    "is_about_a_supply",
    "is_exposed_pad_name",
    "is_ground_name",
    "is_known_function",
    "is_logic_output_name",
    "is_open_collector_family",
    "is_reserved_name",
    "is_smbus_alert_name",
    "is_terminal_name",
    "misread_rail",
    "name_segments",
    "normalize_function",
    "part_names",
    "settle_vocabulary",
]
