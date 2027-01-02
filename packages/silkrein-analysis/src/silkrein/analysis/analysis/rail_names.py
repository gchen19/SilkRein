"""What the NAME of a net says about it: a rail, a ground or a signal, and which voltage (#853).

The name is the weaker witness: :mod:`.net_kinds` asks the pins too and uses the name to
break ties. Three answers, in this order:

1. A word that watches or commands a rail makes the name a signal whatever stands in front
   of it: ``3V3_EN``, ``VBUS_DET``, ``VCP_TX``, ``+5V_PG``.
2. A ground: ``GND``, ``AGND2``, ``GNDPWR``, ``GND_ISO``, ``VSS``, ``VSSA``, ``0V``.
3. A supply: a supply word (``VCC``, ``AVDD``, ``VBUS`` …) or a voltage (``3V3``, ``+5V``).
   Another name that starts with ``V`` (``VMOTOR``, but ``VALVE_A`` as well) is taken for
   one with less conviction: :func:`is_weak_supply_name`.

A ground named behind its block is one too: ``PWR_GND``, ``USB_GND``, ``PSADC_AGND`` (#1353). Not
``SENSE_GND``, the return of a measurement, nor ``VIRTUAL_GND``, a midpoint.
"""
from __future__ import annotations

import re

from silkrein.core.authoring.sch.net_roles import is_ground_net

#: Words behind a rail's name that make the net a signal about the rail.
_SIGNAL_WORDS = re.compile(
    r"N?(?:EN|ENA|ENABLE|INHIBIT|SHDN|PG|PGOOD|PWRGD|POK|OK|GOOD|READY|RDY|FAULT|FLT|ALERT|STAT"
    r"|STATUS|IRQ|RST|RESET|TRIP|OVP|UVLO|OCP)"
    r"|RTS|CTS|SDA|SCL|MISO|MOSI"
    r"|DET|DETECT|PRESENT|SENSE|SENS|SNS|VSNS|VSENSE|MON|MEAS|DIV|FB|VFB|SEL|SET|CTRL|CTL|ON|OFF")
#: Words that are a signal behind any name (``VCP_TX``, ``VBAT_ADC``) but a chip's supply pin:
#: ``VDD_TX`` and ``AVDD_ADC`` feed the block they name. ``SW`` and ``INT`` are in neither list:
#: ``3V3_SW`` is a switched rail as often as a switching node, ``3V3_INT`` an internal one.
_BLOCK_WORDS = re.compile(r"TX|RX|TXD|RXD|SCLK|SCK|CLK|CS|GPIO|PWM|ADC")
_CHIP_SUPPLY = re.compile(r"\+?[AD]?V(?:CC|DD|REF)[A-Z0-9]*")
#: Words that may stand behind such a word and change nothing: a polarity, a channel, a voltage.
_TRAILER = re.compile(r"[NPBLH]|\d+|\d+V\d*")
#: Names that start with ``V`` and are no supply.
_SIGNAL_NAMES = re.compile(r"(?:VSYNC|VCLK|VALID|VALVE|VIDEO|VCO|VTUNE|VOL|VOLUME|VIB\w*|VCOMP)\d*")

_GROUND = re.compile(r"[ADPECS]?GND[A-Z0-9]*|VSS[A-Z0-9]*|0+(?:\.0+)?V0*")

# Matches common power-rail name conventions. Permissive by design: a net's pins
# correct it (``net_kinds``).
_POWER = re.compile(
    r"""^\+?(
        V(CC|DD|IN|OUT|BAT|BUS|SYS|DDIO|DDA|DDQ|ANA|REF|PP|CORE|IO|AA|AVDD|DVDD)?
        | A?VCC | A?VDD | DVDD | AVREF
        | BAT[^A-Z]? | BATT
        | \d+(?:\.\d+)?V\d*     # e.g. 3V3, 1V8, 5V, 12V, 3.3V, 12.0V
        | PP?\d+V\d*(?![A-Z0-9])   # e.g. P3V3, P12V
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)
#: Of the names :data:`_POWER` takes, those that say "supply" and not only "V".
_SUPPLY_WORD = re.compile(
    r"\+|[AD]?V(?:CC|DD|EE|BAT|BUS|SYS)|A?V(?:IN|OUT|REF|PP|CORE|IO|ANA|AA)(?![A-Z])|V?\d"
    r"|BAT|PP?\d|V(?![A-Z])")
#: A ground with its block in front: ``USB_GND``, ``MOTOR_PGND2``, ``PWR_GND_1``. Only ``_``
#: joins, so KiCad's ``Net-(U1-GND)``, named after a pin, is none (#1353).
_BLOCK_GROUND = re.compile(r"\+?((?:[A-Z0-9.]+_)+)[ADPECS]?GND\d*(?:_\d+)?")
#: Words in front that make it another net: a measurement's own return (``ISNS1_GND``), a
#: midpoint (``VIRTUAL_GND``), a statement (``SHORT_TO_GND``).
_NOT_A_BLOCK = re.compile(
    r"[A-Z]?(?:SENSE|SENS|SNS)|KELVIN|CS[NP]?|VIRT|VIRTUAL|V|MID|HALF|REF|VREF|TO|NO|NOT|NON")


def _bare(name: str) -> str:
    """The name without its sheet path (``/MCU_Touch_Display/+3V0``), in upper case."""
    return name.upper().rsplit("/", 1)[-1]


def is_about_a_rail(name: str) -> bool:
    """The name is a signal's although it starts like a rail's: ``3V3_EN``, ``VDD_PG_N``,
    ``VCP_TX``, ``VSYNC``."""
    words = [w for w in re.split(r"[^A-Z0-9.+]+", _bare(name)) if w]
    if not words:
        return False
    if _SIGNAL_NAMES.fullmatch(words[0]):
        return True
    behind = words[1:]
    while behind and _TRAILER.fullmatch(behind[-1]):
        behind.pop()
    if not behind or behind[-2:] == ["ALWAYS", "ON"]:
        return False
    last = behind[-1].rstrip("0123456789")
    return bool(_SIGNAL_WORDS.fullmatch(last)) or (
        bool(_BLOCK_WORDS.fullmatch(last)) and not _CHIP_SUPPLY.fullmatch(words[0]))


def _is_block_ground(bare: str) -> bool:
    """``PWR_GND``: a ground word behind words that name a part of the circuit."""
    m = _BLOCK_GROUND.fullmatch(bare)
    return m is not None and not any(
        _NOT_A_BLOCK.fullmatch(w) or _SIGNAL_WORDS.fullmatch(w)
        for word in m.group(1).split("_") if (w := word.rstrip("0123456789")))


def is_ground_name(name: str) -> bool:
    """The name is a current-return net's: ``GND1``, ``GNDPWR``, ``GND_ISO``, ``VSSA``, ``0V``,
    ``USB_GND``."""
    bare = _bare(name or "")
    if is_ground_net(bare) or _is_block_ground(bare):
        return True
    head = re.split(r"[^A-Z0-9.]", bare, maxsplit=1)[0]
    return bool(_GROUND.fullmatch(head)) and not is_about_a_rail(bare)


def classify_net(name: str) -> str:
    """The ``kind`` a net's name says: power | ground | signal | unnamed."""
    if not name or name.startswith("<unnamed"):
        return "unnamed"
    if is_ground_name(name):
        return "ground"
    if _POWER.match(_bare(name)) and not is_about_a_rail(name):
        return "power"
    return "signal"


def is_weak_supply_name(name: str) -> bool:
    """:func:`classify_net` calls the net power only because it starts with ``V``."""
    return classify_net(name) == "power" and not _SUPPLY_WORD.match(_bare(name))


# --- voltage inference for power rails ---

#: What may follow the voltage without a separator: ``+3.3VA``, ``3V3D``, ``5VSB``.
_DOMAIN = r"(?:A|D|P|IO|SB|AUX|USB|SYS|OUT|IN|BUS)?"
_SUFFIX = r"(_\w+)?"
_VOLTAGE_RES = (
    # Decimal-dot notation: +3.3V → 3.3, 12.0V → 12.0, +3.3VA → 3.3. Before the
    # V-as-decimal-point one, so "3.3V" isn't mis-read by it.
    re.compile(rf"^\+?(\d+)\.(\d+)V{_DOMAIN}{_SUFFIX}$", re.IGNORECASE),
    # "V-as-decimal-point" notation: +3V3 → 3.3, +5V → 5.0, +3V0_Display → 3.0,
    # +3V3A → 3.3, P3V3 → 3.3.
    re.compile(rf"^(?:\+|PP?)?(\d+)V(\d*){_DOMAIN}{_SUFFIX}$", re.IGNORECASE),
    # Named rail carrying an embedded voltage suffix: VDD_3V3 → 3.3, IOVDD_1V8 → 1.8,
    # VCC_5V → 5.0, AVDD_3V3_MCU → 3.3. The alpha prefix must end in an underscore
    # *before* the voltage digits, so tolerance markers like ``GPIO5V_TOL`` (no
    # underscore between "GPIO" and "5V") stay unparsed.
    re.compile(r"^\+?[A-Z][A-Z0-9]*_(\d+)V(\d*)(_[A-Z0-9]+)?$", re.IGNORECASE),
    re.compile(r"^\+?[A-Z][A-Z0-9]*_(\d+)\.(\d+)V?(_[A-Z0-9]+)?$", re.IGNORECASE),
    # No underscore needed behind a supply word: VCC3V3 → 3.3, VDDIO1V8 → 1.8.
    re.compile(rf"^\+?[AD]?V(?:CC|DD|OUT|SYS)(?:IO|A)?(\d+)V(\d*){_SUFFIX}$", re.IGNORECASE),
    # Two digits without a V, only where they can be read one way: VDD33 → 3.3. VDD12
    # is 1.2 V on one board and 12 V on another, and VDD5 may be the fifth supply.
    re.compile(rf"^\+?[AD]?V(?:CC|DD)(?:IO|A)?_?(?:(?=33|18|25|28)(\d)(\d)){_SUFFIX}$",
               re.IGNORECASE),
)


def infer_rail_voltage(name: str) -> float | None:
    """Parse a rail name into a nominal voltage.

    Handles the common rail-name conventions:
      * V-as-decimal-point — ``+3V3``, ``+5V``, ``+1V8``, ``+3V0_Display``, ``+3V3A``, ``P3V3``
      * decimal-dot        — ``+3.3V``, ``3.3V``, ``12.0V``, ``+3.3VA``
      * embedded suffix    — ``VDD_3V3``, ``IOVDD_1V8``, ``VCC_5V``, ``VCC3V3``, ``VDD33``

    Returns None for rails whose voltage can't be inferred from the name
    (e.g. ``+VSYS``, ``+VDC`` — varies with battery/input, requires annotation;
    ``VDD12`` — 1.2 V or 12 V) and for names that are no rail's (``GPIO5V_TOL``, ``3V3_EN``).
    """
    if not name or is_about_a_rail(name):
        return None
    bare = name.rsplit("/", 1)[-1]

    # Special cases first.
    if bare.upper() == "VBUS":
        return 5.0
    if bare.upper() in ("+BATT", "VBAT", "+BAT", "BATT"):
        return 3.7  # Li-ion nominal; real voltage varies 3.0–4.2V

    m = next((m for rx in _VOLTAGE_RES if (m := rx.match(bare))), None)
    return None if m is None else float(f"{int(m.group(1))}.{m.group(2) or '0'}")
