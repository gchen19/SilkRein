"""Whether a net is a rail, a ground or a signal: its pins say it, its name breaks ties (#853).

The checks used to follow the name alone, so the same circuit read clean or faulty by how
its nets were spelt. What the pins can say here is limited to what a symbol library states:

* a net that supplies parts — supply pins (``power_in``) of two parts, or one and a
  ``power_out`` pin — is a rail, whatever it is called (``N3``);
* a net on the ground-named supply pins of two parts is a ground (``N2``);
* a name that says no more than "starts with V" is a signal's when an output drives the
  net and no supply pin is on it (``VALVE_A``).

A name that says "signal about a rail" (``3V3_EN``) is never overruled, and neither is a
real supply or ground name: a pin type is wrong in a library more often than such a name.
A net whose pins are all ``passive`` (a graph built from a spec) goes by its name.
"""
from __future__ import annotations

import re

from .graph import NetGraph
from .rail_names import classify_net, is_about_a_rail, is_weak_supply_name
from .regulator_outputs import OUTPUT_NAME_RE

_GROUND_PIN = re.compile(r"[ADPE]?GND\w*|VSS\w*|EP")
#: The lower supply of an op-amp: on the ground of a single-supply circuit as often as not.
_NEGATIVE_PIN = re.compile(r"V-|VEE|VS-|V-SUPPLY")
_DRIVES = {"output", "bidirectional", "tri_state", "open_collector", "open_emitter"}


def _pin(node: dict) -> tuple[str, str]:
    """``(type, bare name)``; kicad-cli writes ``power_in+no_connect`` on a flagged pin and
    appends the pad number to a name the symbol uses twice."""
    name = re.sub(r"_\d+$", "", node.get("pinfunction") or "").upper()
    return (node.get("pintype") or "").lower().split("+")[0], name


def _said_by_pins(nodes: list[dict], *, weak: bool) -> str | None:
    grounds, negative, loads, sources, driven = set(), set(), set(), set(), False
    for node in nodes:
        kind, name = _pin(node)
        if kind in ("power_in", "power_out") and _GROUND_PIN.fullmatch(name):
            grounds.add(node["ref"])
        elif kind == "power_in":
            (negative if _NEGATIVE_PIN.fullmatch(name) else loads).add(node["ref"])
        elif kind == "power_out" or (kind == "output" and OUTPUT_NAME_RE.match(name)):
            sources.add(node["ref"])
        driven |= kind in _DRIVES and not OUTPUT_NAME_RE.match(name)
    if not grounds:
        loads |= negative
    if weak:
        return "signal" if driven and not (loads or sources) else None
    if driven or (loads and grounds):
        return None
    if len(loads) > 1 or (loads and sources - loads):
        return "power"
    return "ground" if len(grounds) > 1 and not sources else None


def net_kind(graph: NetGraph, name: str) -> tuple[str, str]:
    """``(kind, basis)`` of a net: ``basis`` is ``"pins"`` where they decided against the
    name, else ``"rule"``."""
    kind = classify_net(name)
    weak = is_weak_supply_name(name)
    if (kind == "signal" and not is_about_a_rail(name)) or weak:
        said = _said_by_pins(graph.nodes_on(name), weak=weak)
        if said is not None and said != kind:
            return said, "pins"
    return kind, "rule"
