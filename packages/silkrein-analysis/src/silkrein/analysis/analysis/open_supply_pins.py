"""Supply and ground pins a finished schematic leaves open (#854).

A no-connect mark on a supply pin silences ERC, whoever set it: KiCad then lists the pin as
``power_in+no_connect`` on a net of its own, ``unconnected-(U1-VDD-Pad8)``. The mark does not
say whether it was meant, so every such pin is named here.
"""
from __future__ import annotations

from silkrein.analysis.analysis.checks import _strip_pad_suffix
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.core.authoring.sch.supply_pins import (
    CONNECTOR_REF,
    NEEDED,
    is_ground_pin,
    judge_open_pin,
)


def _is_connector(ref: str, comp: dict) -> bool:
    ids = (str(comp.get("lib_id") or ""), str(comp.get("footprint") or ""))
    return any(i.startswith("Connector") for i in ids) or bool(
        CONNECTOR_REF.match(ref))


def _is_open(net: str) -> bool:
    return net.rpartition("/")[2].startswith("unconnected-(") or net.startswith("unconnected-(")


def check_open_supply_pins(graph: NetGraph) -> dict:
    """``violations``: each pin typed ``power_in`` that is on no net. ``undecided``: the ones
    that may be meant (:func:`~silkrein.core.authoring.sch.supply_pins.judge_open_pin`).
    ``supply_pins`` counts the ``power_in`` pins looked at."""
    pins: dict[str, list[tuple[str, str, str, str]]] = {}
    for net, nodes in graph.nets.items():
        for n in nodes:
            pad = str(n["pin"])
            name = _strip_pad_suffix(n.get("pinfunction") or "", pad)
            kind = (n.get("pintype") or "").partition("+")[0]
            pins.setdefault(n["ref"], []).append((pad, name, kind, net))
    violations: list[dict] = []
    undecided: list[dict] = []
    for ref, of in sorted(pins.items()):
        connector = _is_connector(ref, graph.components.get(ref, {}))
        grounded = any(is_ground_pin(name) and not _is_open(net) for _p, name, _k, net in of)
        for pad, name, kind, net in of:
            if not _is_open(net):
                continue
            said = judge_open_pin(name, kind, connector=connector, grounded=grounded)
            if said:
                (violations if said == NEEDED else undecided).append({
                    "kind": "supply_pin_open", "ref": ref, "pin": pad, "pin_name": name,
                    "pintype": kind, "net": net,
                    "reason": "on no net, so the part has no power or no return there"
                              if said == NEEDED else "looks like a supply or ground, on no net"})
    typed = sum(k == "power_in" for of in pins.values() for _p, _n, k, _t in of)
    out = {"supply_pins": typed, "violations": violations,
           "violation_count": len(violations), "undecided": undecided}
    if not typed and not violations and not undecided:
        # nothing was looked at: said, so that an empty list is not read as a pass
        out |= {"none_found": True,
                "reason": "no pin on this schematic is typed as a power input"}
    return out
