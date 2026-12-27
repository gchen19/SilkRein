"""FROZEN copies of the name rules that decide emitted bytes (#852, #853).

Checks read net names through :mod:`silkrein.core.analysis.diff_pairs` and
``silkrein.analysis.analysis.rail_names``. What a build WRITES (net classes, DRC rules,
pours, placement, the labels of a rule-drawn sheet, the pin order of a generated symbol)
still follows the rules below, exactly as they were before those two issues. They are known
to be wrong: ``3V3_EN`` is a power net here, ``VSS`` is no ground, ``USB_DP`` / ``USB_DN`` and
``CANH`` / ``CANL`` are no pair. Moving the emitters to the new rules changes files of boards
that exist, so it waits for the owner's decision and for the gates such a change needs.

Do not fix a rule here and do not call one from a check. When the decision is made, delete
this module and point its callers at the current rules.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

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


#: Polarity tokens, tried in this order.
_POLARITY_SUBS: tuple[tuple[str, str], ...] = (
    ("D+", "D-"), ("DP", "DM"), ("_DP", "_DM"),
    ("_P", "_N"), ("TX_P", "TX_N"), ("RX_P", "RX_N"),
)


def legacy_emit_diff_pairs(net_names: Iterable[str]) -> list[tuple[str, str]]:
    """The pairs an emitter finds by name in a net class or on a sheet. A check asks
    ``diff_pairs.find_diff_pairs``."""
    names = set(net_names)
    paired: set[str] = set()
    pairs: list[tuple[str, str]] = []
    for pos, neg in _POLARITY_SUBS:
        for name in sorted(names):
            if name in paired or pos not in name:
                continue
            partner = name.replace(pos, neg)
            if partner != name and partner in names and partner not in paired:
                pairs.append((name, partner))
                paired |= {name, partner}
    return pairs


def _partner_of(name: str, names: set[str]) -> str | None:
    """The first net of ``names`` that is ``name`` with one token swapped, first the first
    occurrence of the token and then its last."""
    for pos, neg in _POLARITY_SUBS:
        for at in dict.fromkeys((name.find(pos), name.rfind(pos))):
            if at >= 0 and (other := name[:at] + neg + name[at + len(pos):]) in names:
                return other
    return None


def legacy_emit_graph_pairs(net_names: Iterable[str]) -> list[tuple[str, str]]:
    """The pairs of a net graph, which sort its nets into net classes. The graph always
    swapped ONE token where :func:`legacy_emit_diff_pairs` swaps every one, so the two
    differ on a name with two of them (``PCIE_PET_P``)."""
    order = list(net_names)
    names, paired = set(order), set()
    pairs: list[tuple[str, str]] = []
    for name in order:
        if name not in paired and (partner := _partner_of(name, names)) is not None:
            pairs.append((name, partner))
            paired |= {name, partner}
    return pairs


_PIN_PAIR_RE = re.compile(r"(?P<base>.+?)(?P<pol>\+|-|_P|_N)", re.IGNORECASE)


def legacy_emit_pin_pair_key(name: str) -> tuple[str, int] | None:
    """``(base, polarity rank)`` of a pin that a generated symbol keeps beside its partner:
    ``+`` / ``-`` and ``_P`` / ``_N`` at the end of the name, nothing else."""
    m = _PIN_PAIR_RE.fullmatch(name)
    if not m:
        return None
    return m.group("base").upper(), 0 if m.group("pol").upper() in ("+", "_P") else 1
