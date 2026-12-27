"""FROZEN copies of the rail-name rules that decide emitted bytes (#853).

Checks read a net's kind and voltage through ``silkrein.analysis.analysis.net_kinds`` and
``rail_names``. What a build WRITES (Power and Ground net classes, pours, stitching, placement,
the synthesised power supply) still follows the rules below, exactly as they were before that
issue. They are known to be wrong: ``3V3_EN`` is a power net here, ``VSS`` is no ground and
``VDD33`` states no voltage. Moving the emitters to the new rules changes files of boards that
exist, so it waits for the owner's decision and for the gates such a change needs.

Differential pairs are not in here: checks and emitters share
:mod:`silkrein.core.diff_pair_names` (#852).

Do not fix a rule here and do not call one from a check. When the decision is made, delete
this module and point its callers at the current rules.
"""
from __future__ import annotations

import re

_GROUND_NAMES = {"GND", "AGND", "DGND", "PGND", "EGND", "CGND", "GNDREF", "GNDA", "GNDD"}

_POWER_NAME_RE = re.compile(
    r"""^\+?(
        V(CC|DD|IN|OUT|BAT|BUS|SYS|DDIO|DDA|DDQ|ANA|REF|PP|CORE|IO|AA|AVDD|DVDD)?
        | A?VCC | A?VDD | DVDD | AVREF
        | BAT[^A-Z]? | BATT
        | \d+(?:\.\d+)?V\d*     # e.g. 3V3, 1V8, 5V, 12V, 3.3V, 12.0V
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


def legacy_emit_classify_net(name: str) -> str:
    """The ``kind`` an emitter gives a net: power | ground | signal | unnamed. A check asks
    ``rail_names.classify_net``."""
    if not name or name.startswith("<unnamed"):
        return "unnamed"
    bare = name.upper().rsplit("/", 1)[-1]
    if bare in _GROUND_NAMES:
        return "ground"
    if _POWER_NAME_RE.match(bare):
        return "power"
    return "signal"


_RAIL_VOLTAGE_RES = (
    re.compile(r"^\+?(\d+)\.(\d+)V(_\w+)?$", re.IGNORECASE),
    re.compile(r"^\+?(\d+)V(\d*)(_\w+)?$", re.IGNORECASE),
    re.compile(r"^\+?[A-Z][A-Z0-9]*_(\d+)V(\d*)(_[A-Z0-9]+)?$", re.IGNORECASE),
)


def legacy_emit_rail_voltage(name: str) -> float | None:
    """The voltage an emitter reads in a rail's name. A check asks
    ``rail_names.infer_rail_voltage``."""
    if not name:
        return None
    bare = name.rsplit("/", 1)[-1]
    if bare.upper() == "VBUS":
        return 5.0
    if bare.upper() in ("+BATT", "VBAT", "+BAT", "BATT"):
        return 3.7
    m = next((m for rx in _RAIL_VOLTAGE_RES if (m := rx.match(bare))), None)
    return None if m is None else float(f"{int(m.group(1))}.{m.group(2) or '0'}")
