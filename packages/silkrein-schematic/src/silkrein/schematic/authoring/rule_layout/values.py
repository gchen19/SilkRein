"""The kinds of part the layout tells apart, and what a value says."""

from __future__ import annotations

import re

from ..part_identity.kinds import TRANSISTORS

REGULATORS = frozenset(
    {"linear_regulator", "switching_regulator", "charge_pump", "voltage_reference"}
)
AMPLIFIERS = frozenset({"opamp", "comparator"})
CHIPS = REGULATORS | AMPLIFIERS | {"shunt_reference", "mcu", "ic"}
PLUGS = frozenset({"connector", "test_point"})
CONSUMERS = CHIPS | TRANSISTORS | {"connector"}  # parts a capacitor may be there for
_LETTER = {
    "resistor": "R", "capacitor": "C", "polarized_capacitor": "C", "inductor": "L", "led": "LED",
    "ferrite_bead": "FB", "crystal": "Y", "fuse": "F", "diode": "D", "switch": "SW",
}  # fmt: skip
PASSIVE2 = frozenset(_LETTER.values())  # two-pin parts that lie or hang in a line
SERIES_KINDS = {"L", "FB", "F", "D", "Y", "SW"}  # rail <-> signal parts that lie in the path


def letter(kind):
    """The short name of a two-pin kind (``R``, ``LED``), or the kind itself."""
    return _LETTER.get(kind, kind)


def value_num(v):
    m = re.match(r"\s*([\d.]+)\s*([pnuµmkKMG]?)(?:[RFHΩ]?(\d+)?)", v or "")
    if not m:
        return 0.0
    mul = {
        "p": 1e-12,
        "n": 1e-9,
        "u": 1e-6,
        "µ": 1e-6,
        "m": 1e-3,
        "k": 1e3,
        "K": 1e3,
        "M": 1e6,
        "G": 1e9,
    }
    try:
        return float(m[1]) * mul.get(m[2], 1.0)
    except ValueError:
        return 0.0


def _padkey(p):
    return [(0, int(t)) if t.isdigit() else (1, t) for t in re.split(r"(\d+)", str(p)) if t]


def natural(x):
    """A key that sorts D2 before D10."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x)]
