"""Regulators recognised by their KiCad symbol library.

The value patterns in :mod:`power_tree` know part-number families (TPS7xxxx,
LM317, ...). A part from KiCad's own regulator libraries is a regulator
whatever its value says: ``Regulator_Linear:AMS1117-3.3`` is a three-terminal
LDO although no value pattern names AMS. So the library is read as well.
"""
from __future__ import annotations

#: KiCad symbol libraries whose every part makes a rail from another
REGULATOR_LIBRARIES = ("Regulator_Linear", "Regulator_Switching",
                       "Regulator_SwitchedCapacitor", "Regulator_Controller")


def in_regulator_library(component: dict) -> bool:
    """True when ``component``'s ``lib_id`` is in one of :data:`REGULATOR_LIBRARIES`."""
    lib = str(component.get("lib_id") or "").partition(":")
    return bool(lib[1]) and lib[0] in REGULATOR_LIBRARIES
