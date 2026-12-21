"""Pin FUNCTION from a pin name, for second-source comparison.

Two vendors name the same pin differently: TI's OPA188 has ``V-`` / ``IN+`` /
``IN-`` where Microchip's MCP6V51 has ``VSS`` / ``VIN+`` / ``VIN-``. Comparing
spellings calls that pair different; :func:`pin_function` maps a name to one
canonical role through a single synonym table, so the comparison is of what a
pin does.

The table is deliberately small: a name it does not hold gives ``None``, and
the caller reports that pin as ``unknown`` — the table never guesses a match.

Why not ``silkroute.analysis``'s ``classify_pin_function``: the package table
does not let ``parts`` import ``analysis``, and its classes are power-domain
roles (``power_in``, ``ground``, ``enable``...) with no inverting /
non-inverting input and ``VIN`` read as a supply, which is the wrong reading
for an op-amp's ``VIN+``.
"""
from __future__ import annotations

from typing import Any

#: role -> names, spelled as :func:`~silkroute.parts.footprints.alternates.pin_role`
#: folds them (upper case, no ``_`` or spaces, aliases applied: ``VCC``/``VDD``
#: → ``V+``, ``VSS`` → ``GND``, ``VEE`` → ``V-``, ``OUT``/``VO`` → ``VOUT``,
#: ``IN``/``VI`` → ``VIN``, ``CE``/``ON`` → ``EN``, ``ADJ`` → ``FB``, an
#: active-low name → ``~NAME``).
PIN_FUNCTION_SYNONYMS: dict[str, tuple[str, ...]] = {
    "supply_positive": ("V+",),
    # One role on purpose: a single-supply part's V- pin is its ground, and
    # vendors spell the same pin VSS, V- or GND.
    "supply_negative_or_ground": ("V-", "GND"),
    "input_noninverting": ("IN+", "+IN", "VIN+", "+VIN", "INP", "VINP"),
    "input_inverting": ("IN-", "-IN", "VIN-", "-VIN", "INN", "VINN"),
    "output": ("VOUT", "OUTPUT"),
    "power_input": ("VIN",),
    # An active-low shutdown is an active-high enable: low turns the part off.
    "enable": ("EN", "~SHDN"),
    "feedback": ("FB",),
    "bypass": ("BYP",),
    "exposed_pad": ("EP",),
    "no_connect": ("NC",),
}

_ROLE_OF: dict[str, str] = {
    name: role for role, names in PIN_FUNCTION_SYNONYMS.items()
    for name in names
}


def pin_function(folded_name: Any) -> str | None:
    """Canonical role for a folded pin name, or ``None`` if the table has none."""
    if folded_name is None:
        return None
    return _ROLE_OF.get(str(folded_name))
