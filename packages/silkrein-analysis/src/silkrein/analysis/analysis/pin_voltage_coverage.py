"""What the pin-voltage check compared, and what it could not.

"0 violations" reads as a pass. Most pins of a board are never compared: the
voltage on the net is unknown, the pin is an output, or the only limit at hand
was made from the very rail it would judge (rail + 10 %), so it holds at any
voltage. This module names those pins and says which reason applies.
"""
from __future__ import annotations

import re
from typing import Any

from .graph import NetGraph
from .regulator_outputs import settled_evidence

#: Why a pin was not compared.
REASONS = {
    "limit_from_own_rail": (
        "no rating is known: the limit is this rail's own voltage + 10 %, which no "
        "voltage can exceed"),
    "no_known_voltage": (
        "the voltage on the net is unknown: its name gives none and no resistor pulls "
        "it to a known rail"),
    "no_limit": "no upper limit is known for the pin",
    "ground": "ground pin",
    "output": "the part drives this pin itself",
    "undecided_output": "an output by name only; see undecided_outputs",
    "unclassified": "the pin's name says it is not connected",
    "passive": (
        "resistor, capacitor, inductor, switch, test point or the like: no limit is known "
        "here (a capacitor's rating is the derating check's subject)"),
    "connector": "connector pin: the check has no limits for connectors",
}
_PASSIVE_RE = re.compile(r"(R|RN|RV|C|CP|L|FB|F|TP|SW|JP)\d")
_CLASS_REASON = {"ground": "ground", "power_out": "output", "other": "unclassified"}


def is_name_only_output(graph: NetGraph, ref: str, pin: str, entry: dict) -> bool:
    """True when ``entry`` is an output for no better reason than the pin's name.

    A curated table or a caller's override that names the class settles it."""
    if entry.get("kind") != "power_out" or entry.get("source") not in ("structural", "datasheet"):
        return False
    net = graph.net_of(ref, pin)
    node = next((n for n in graph.nodes_on(net or "")
                 if n["ref"] == ref and str(n["pin"]) == pin), None)
    return node is not None and settled_evidence(graph, ref, node, net) is None


class Coverage:
    """Tally of one run of the check. Every overlay pin lands in it once."""

    def __init__(self, graph: NetGraph) -> None:
        self.graph = graph
        self.compared = 0
        self.by_reason: dict[str, int] = {}
        self.not_assessed: list[dict[str, Any]] = []
        self.undecided: list[dict[str, Any]] = []

    def _count(self, reason: str) -> None:
        self.by_reason[reason] = self.by_reason.get(reason, 0) + 1

    def skipped_class(self, record: dict, entry: dict) -> bool:
        """Note a pin left out because of its class; ``record`` is its
        ``skipped_by_class`` row. True when a datasheet limit is exceeded on a pin
        that is an output by name only."""
        if not is_name_only_output(self.graph, record["ref"], record["pin"], entry):
            self._count(_CLASS_REASON[record["kind"]])
            return False
        self._count("undecided_output")
        rated = entry.get("source") == "datasheet"
        volts, limit = record["driving_v"], record["v_max"]
        over = rated and None not in (volts, limit) and volts > limit + 1e-9
        self.undecided.append({
            **{k: record[k] for k in ("ref", "pin", "net", "driving_v")},
            "v_max": limit if rated else None,
            "reason": ("named like an output, but the symbol does not type it as one and "
                       "nothing on the net shows it"),
            "suggested_fix": (
                f'Check the datasheet, then pass overrides {{"{record["ref"]},{record["pin"]}": '
                '{"kind": "power_in", "v_max": <rating>}} for an input, or '
                '{"kind": "power_out"} for an output.'),
        })
        return over

    def pin(self, ref: str, pin: str, entry: dict, driving_v: float | None) -> bool:
        """Note a pin of a checked class; True when its upper limit is compared."""
        if driving_v is None:
            reason = "no_known_voltage"
        elif entry.get("v_max") is None:
            reason = "no_limit"
        elif "v_max" in entry.get("own_rail_bounds", ()):
            reason = "limit_from_own_rail"
        else:
            self.compared += 1
            return True
        if _PASSIVE_RE.match(ref):
            self._count("passive")
            return False
        self._count(reason)
        self.not_assessed.append({
            "ref": ref, "pin": pin, "net": self.graph.net_of(ref, pin),
            "kind": entry.get("kind", "other"), "driving_v": driving_v, "reason": reason})
        return False

    def result(self, overlay: dict) -> dict:
        """The keys the check adds to its result."""
        connectors = sum((n["ref"], str(n["pin"])) not in overlay and n["ref"].startswith("J")
                         for nodes in self.graph.nets.values() for n in nodes)
        if connectors:
            self.by_reason["connector"] = connectors
        return {
            "compared": self.compared,
            "not_compared": sum(self.by_reason.values()),
            "not_compared_by_reason": {
                r: {"count": self.by_reason[r], "meaning": REASONS[r]}
                for r in REASONS if r in self.by_reason},
            "self_referential": self.by_reason.get("limit_from_own_rail", 0),
            # The pins of the parts that have ratings; passives are counted only.
            "not_assessed": self.not_assessed,
            "undecided_outputs": self.undecided,
        }
