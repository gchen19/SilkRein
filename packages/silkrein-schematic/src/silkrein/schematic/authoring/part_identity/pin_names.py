"""What a pin's NAME says it does (#366): one lexicon for the part identity and the rule layout.

:func:`name_role` answers in the coarse words a layout groups pins by; :func:`pin_role`
answers in the words of :data:`ROLES`, which also know a transistor's gate from an op-amp's
inverting input. Related tables that answer other questions:
:mod:`silkrein.core.authoring.sch.pin_roles` (MCU functions a motif anchors on) and
:mod:`silkrein.core.authoring.sch.net_roles` (what a NET name means).
"""
from __future__ import annotations

import re

#: Every role a pin of an identified part can have. ``unknown`` is an answer, not a gap:
#: nothing says what the pin does, so nothing may be drawn as if something did.
ROLES: tuple[str, ...] = (
    "input", "output", "ground", "supply", "negative_supply", "enable", "control", "feedback",
    "switch", "bootstrap", "bias", "status", "reset", "clock", "bidirectional", "signal",
    "gate", "drain", "source", "base", "collector", "emitter", "anode", "cathode", "reference",
    "noninverting", "inverting", "positive", "negative", "passive", "nc", "unknown",
)

#: ``(regex on the normalised name, role, needs)``. needs ``reg``: only on a regulator;
#: ``sig``: only on a part that is not one. The first match wins.
_LEXICON = [(re.compile(rf"^(?:{rx})$"), role, need) for rx, role, need in (
    (r"[ADPSEC]?GND[ADSP]?\d*|GND(PWR|REF|DETECT)|VSSA?\d*|E?PAD|EP|SHIELD|MOUNTPIN|EARTH|0",
     "ground", ""),
    (r"N/?C\d*|DNC|TP|KEY", "nc", ""),
    (r"V?BOOST|BOOT|C?BOOT|V?BST|BTST|BS|HB", "bootstrap", "reg"),
    (r"SW[NP]?|LX|PH|PHASE|LL|VSW", "switch", "reg"),
    (r"PG|PGOOD|POK|RDY|INT|IRQ|ALERT|FAULT|FLT|STAT|FLAG|BUSY|LD_DET|UFP|POL|INACT|DISCH",
     "output", ""),
    (r"V?FB|PGFB|VSNS|VSENSE|SENSE|SNS|OUTS|VOSNS|GOSNS|ADJ|ISNS|CS[NP]", "feedback", "reg"),
    (r"N?(RST|RESET)N?|MR|MCLR|POR", "reset", ""),
    (r"XTAL\w*|XI|XO|XIN|XOUT|OSC\w*|HSE\w*|LSE\w*|CLK|CLKIN|CLKOUT|MCLK|S?CLK|SCK|SWCLK|DSCLK",
     "clock", ""),
    ((r"TR|SS|TRK|TRACK|COMP|ITH|VC|RT|FSW|FREQ|ILIM|IMON|ISET|VSET|SET|CV|CONT|TRIP|RSEL|"
      r"CAP[PM+-]?\d?|CP[+-]?|REF_RTN|CT|BIAS|TS|TS_BIAS|CC|LDOCAP|VREG|REGN|INTVCC|BP\d*|V7V|"
      r"V5FILT|VDRV|TRIM|QOD|PMID"), "bias", "reg"),
    (r"VCAP|DEC|V?REF[+]?|COMP|CT|TRIM|CV|CONT", "bias", ""),
    ((r"SDA|SCL|(PMB?_)?(CLK|DATA)|IO|GPIO|SWDIO|SWO|UPDI|I/O|DQ|D[+-]|DP|DM|US?B_D[PM+-]|"
      r"CC[12]|SBU\d|P[A-K]|QSPI|SD"), "bidirectional", ""),
    ((r"EN|ENABLE|UV|UVLO|CE|SHDN|ON|RUN|QON|MODE|SYNC|SEL|MSEL|PWM|CTRL|ADDR|TONSEL|WP|HOLD|"
      r"N?CS|CSN|BOOT0|BOOTSEL|FC|LV|CHG|CHG_HI|PWR_EN|AD0"), "control", ""),
    (r"SS|S0|LE|OE", "control", "sig"),
    (r"[PAS]?VIN|VI|IN|V5IN|VIN_PWR|VBUS|AUX", "supply_in", "reg"),
    ((r"A?VCC[AIOQ]*|A?VDD[AIOQF]*|[AD]VDD|IOVDD|VBUS|VBAT|VAA|VS|V[+]|V-|VEE|VTREF|[PAS]?VIN|"
      r"V5IN"), "supply_in", ""),
    (r"V?OUT|VO|SYS|LDO|BAT|DRV[HL]|GATE|[HL]O|GDR", "output", "reg"),
    (r"\w*OUT|Q|QN|Y|DOUT|SDO|MISO|TXD?|DSO|TDO", "output", ""),
    (r"[-+]|IN[NP+-]?|DIN|SDI|MOSI|RXD?|AIN|TRIG|THRE?S|DSI|TDI|SIG|THR|A|B|\w*IN|G", "input", ""),
)]

_FET = {"G": "gate", "GATE": "gate", "D": "drain", "DRAIN": "drain", "S": "source",
        "SOURCE": "source"}
_BJT = {"B": "base", "BASE": "base", "C": "collector", "COLLECTOR": "collector",
        "E": "emitter", "EMITTER": "emitter"}
_DIODE = {"A": "anode", "ANODE": "anode", "K": "cathode", "CATHODE": "cathode"}
_AMP = {"+": "noninverting", "IN+": "noninverting", "+IN": "noninverting", "INP": "noninverting",
        "-": "inverting", "IN-": "inverting", "-IN": "inverting", "INN": "inverting",
        "OUT": "output", "O": "output", "V+": "supply", "VCC": "supply", "VDD": "supply",
        "VCC+": "supply", "VS+": "supply", "V-": "negative_supply", "VEE": "negative_supply",
        "VCC-": "negative_supply", "VS-": "negative_supply"}
#: The pins that name one kind of part and no other, by kind.
NAMED_BY_KIND: dict[str, dict[str, str]] = {
    **dict.fromkeys(("nmos", "pmos"), _FET), **dict.fromkeys(("npn", "pnp"), _BJT),
    "transistor": {**_FET, **_BJT},
    **dict.fromkeys(("diode", "led"), _DIODE),
    **dict.fromkeys(("opamp", "comparator"), _AMP),
    "shunt_reference": {**_DIODE, "REF": "reference", "R": "reference", "ADJ": "reference"},
}
REGULATORS = frozenset({"linear_regulator", "switching_regulator", "charge_pump",
                        "voltage_reference"})
PASSIVES = frozenset({"resistor", "capacitor", "polarized_capacitor", "inductor",
                      "ferrite_bead", "crystal", "switch", "fuse", "resistor_array"})
_ENABLE = re.compile(r"N?(EN|ENABLE|CE|SHDN|SHUTDOWN|ON/?OFF|ON|RUN|UVLO|EN/UVLO)\d*")
_STATUS = re.compile(r"(PG|PGOOD|POK|RDY|INT|IRQ|ALERT|FAULT|FLT|STAT|FLAG|BUSY)N?\d*")
_BY_TYPE = {"input": "input", "output": "output", "open_collector": "output",
            "power_out": "output", "bidirectional": "bidirectional", "tri_state": "output",
            "no_connect": "nc"}


def norm(name: str | None) -> str:
    """``~{RESET}`` → ``RESET``: overbar, spaces and case removed."""
    return re.sub(r"[~{}\s]", "", str(name or "")).upper()


def split_index(name: str) -> tuple[str, int]:
    """``VOUT2`` → ``("VOUT", 2)``; ``GND`` → ``("GND", 0)``."""
    m = re.match(r"^(.*?[^\d])(\d+)$", name)
    return (m[1], int(m[2])) if m else (name, 0)


def name_role(name: str | None, reg: bool) -> tuple[str, float] | None:
    """``(role, exactness)`` of a pin-function name, or ``None``. Exactness is 1 for the whole
    name, .85 for one part of ``A/B`` and .6 for one word of ``A_B_C``. ``reg``: the part is
    a regulator, on which ``SS`` is a soft start and not a slave select."""
    u = norm(name)
    if not u:
        return None

    def one(t: str) -> str | None:
        for rx, role, need in _LEXICON:
            if (need == "reg" and not reg) or (need == "sig" and reg):
                continue
            if rx.match(t) or rx.match(split_index(t)[0]):
                return role
        return None
    r = one(u) or one(re.sub(r"(_N|N|#)$", "", u))
    if r:
        return r, 1.0
    for t in u.split("/"):
        if "/" in u and one(t):
            return one(t), .85
    words = [w for w in u.split("_") if w not in ("N", "P")]
    if "_" in u:
        for w in reversed(words):
            if one(w):
                return one(w), .6
    return None


def pin_role(name: str | None, pin_type: str, kind: str) -> str:
    """The role, one of :data:`ROLES`, of a pin called ``name`` with KiCad type ``pin_type``
    on a part of ``kind``; ``unknown`` when neither says."""
    u = norm(name)
    own = NAMED_BY_KIND.get(kind, {})
    if kind in PASSIVES:
        return "passive"
    if (role := own.get(u) or own.get(split_index(u)[0])):
        return role
    if kind in _TERMINALS_ONLY:
        return "nc" if pin_type == "no_connect" else "unknown"
    typed = _BY_TYPE.get(pin_type, "unknown")
    # port G, pin 14 of a microcontroller is no power-good
    if (kind in ("opamp", "comparator") and typed == "output") \
            or (kind == "mcu" and re.fullmatch(r"P[A-Z]\d+", u)):
        return "bidirectional" if kind == "mcu" else typed
    said = name_role(u, kind in REGULATORS)
    return typed if said is None or said[1] < .85 else _refined(said[0], u, typed, kind)


#: Kinds whose every pin has a name of its own in :data:`NAMED_BY_KIND`.
_TERMINALS_ONLY = frozenset({"nmos", "pmos", "npn", "pnp", "transistor", "diode", "led",
                             "shunt_reference"})


def _refined(role: str, name: str, typed: str, kind: str) -> str:
    """The lexicon's coarse ``role`` of a pin called ``name``, in the words of
    :data:`ROLES`; ``typed`` is what its KiCad type says."""
    if role == "supply_in":
        # a regulator's VCC runs the regulator; the power it converts comes in at VIN
        fed = kind in REGULATORS and not re.match(r"A?V(CC|DD)", name)
        return "negative_supply" if name in ("V-", "VEE") else "input" if fed else "supply"
    if role == "control":
        return "enable" if _ENABLE.fullmatch(name) else "control"
    if role == "output" and _STATUS.fullmatch(name):
        return "status"
    # ``DIN`` typed as an output is one
    return typed if role in ("input", "output") and typed not in ("unknown", "nc") else role
