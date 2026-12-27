"""Which of a regulator's pins make its output rail, and on what evidence.

Many symbols type a regulator's outputs as ``power_in``, so the pin's name has
to correct the type. A name alone must not turn an ``input`` pin into an
output: the pin-voltage check leaves outputs out, so a wrong answer here hides
an over-voltage on a real input. This module says what else has to hold.

A pin of another type (``passive``, ``unspecified``, ``bidirectional``,
``power_in``) keeps its output class on the name alone, because the power tree
needs it, but the pin-voltage check asks :func:`settled_evidence` and lists it
as undecided when there is none: the ``VO`` of an LM16255K display is its
contrast input.
"""
from __future__ import annotations

import re

from silkrein.core.component_values import parse_value

from .graph import NetGraph, _is_dnp

#: Pin names of an output rail. SW/LX are switching nodes, not rails. CHG is not
#: here: on every part in KiCad's libraries it is a logic input, an open-drain
#: status output or a FET gate drive, never a supply output.
OUTPUT_NAME_RE = re.compile(r"^(V?OUT\d*|VO|SYS)$")

_SWITCH_NAME_RE = re.compile(r"^(SW|LX|PH|HS|VSW|L\d*$|LBUCK|LBOOST)")
#: Supply pins that a converter feeds from its own output
_FED_BACK_RE = re.compile(r"^(V?BIAS|EXT_?VCC)$")
_OUTPUT_TYPES = {"power_out", "output", "tri_state", "open_collector", "open_emitter"}
_NUMBER_SUFFIX_RE = re.compile(r"_\d+$")


def _name(node: dict) -> str:
    return _NUMBER_SUFFIX_RE.sub("", node.get("pinfunction") or "").upper()


def _is_input(node: dict) -> bool:
    return (node.get("pintype") or "").lower() == "input"


def _own_inductor_feeds(graph: NetGraph, ref: str, net: str) -> bool:
    """True when an inductor joins ``net`` to one of ``ref``'s switching pins."""
    for node in graph.nodes_on(net):
        coil = node["ref"]
        if not re.match(r"L\d", coil):
            continue
        far = {n for _pin, n in graph.pins_of(coil) if n != net}
        if any(other["ref"] == ref and _SWITCH_NAME_RE.match(_name(other))
               for n in far for other in graph.nodes_on(n)):
            return True
    return False


def inductor_rails(graph: NetGraph, ref: str, inputs: set[str]) -> list[dict]:
    """``[{net_name, inductor, switch_net}]``: the nets behind ``ref``'s own inductors
    that it feeds. A boost's inductor runs the other way, so a net in ``inputs`` (or
    joined to one by a bead, a fuse or a 0 R link) is left out, and so is one with a
    battery on it, which is a supply of its own."""
    switching = {n for p, n in graph.pins_of(ref) if any(
        o["ref"] == ref and str(o["pin"]) == p and _SWITCH_NAME_RE.match(_name(o))
        for o in graph.nodes_on(n))}
    upstream = _joined(graph, inputs, switching)
    rows: list[dict] = []
    for net in sorted(switching):
        for coil in sorted({n["ref"] for n in graph.nodes_on(net)
                            if re.match(r"L\d", n["ref"])}):
            if _is_dnp(graph.components.get(coil, {})):
                continue
            far = {n for _pin, n in graph.pins_of(coil) if n != net and len(graph.nodes_on(n)) > 1}
            if len(far) != 1 or far <= switching | upstream:
                continue
            (out,) = far
            if graph.net_kind(out) != "ground" and not _has_battery(graph, out):
                rows.append({"net_name": out, "inductor": coil, "switch_net": net})
    return rows


def _has_battery(graph: NetGraph, net: str) -> bool:
    return any(re.match(r"BT\d", n["ref"]) or ":Battery" in str(
        graph.components.get(n["ref"], {}).get("lib_id")) for n in graph.nodes_on(net))


def _joined(graph: NetGraph, nets: set[str], stop: set[str]) -> set[str]:
    """``nets`` and those a bead, a filter inductor, a fuse or a 0 R link joins to them."""
    seen, ahead = set(nets), list(nets)
    while ahead:
        for node in graph.nodes_on(ahead.pop()):
            comp, pins = graph.components.get(node["ref"], {}), graph.pins_of(node["ref"])
            link = re.match(r"(L|FB|F)\d", node["ref"]) or (
                node["ref"].startswith("R") and parse_value(comp.get("value")) == 0)
            around = {n for _p, n in pins}
            if link and len(pins) == 2 and not _is_dnp(comp) and not around & stop:
                new = {n for n in around - seen if graph.net_kind(n) != "ground"}
                seen |= new
                ahead += new
    return seen


def own_inductor_pads(graph: NetGraph, ref: str) -> list[tuple[str, str, str]]:
    """``(inductor, its pad, net)`` where a rail that the converter ``ref`` makes leaves
    its inductor: the far side of each inductor on one of its switching pins.

    A boost's inductor is on its input, so a net is left out when the part takes its
    supply there, when the part has an output pin and it is on another net, or when a
    diode leads from the switching node to anything but ground.
    """
    pins = [(node, net) for net, nodes in graph.nets.items()
            for node in nodes if node["ref"] == ref]
    switching = {net for node, net in pins if _SWITCH_NAME_RE.match(_name(node))}
    outputs = {net for node, net in pins if OUTPUT_NAME_RE.match(_name(node))}
    supplies = {net for node, net in pins if not _FED_BACK_RE.match(_name(node))
                and _is_supply_pin(graph, ref, node["pin"])}
    found = set()
    for switch in switching:
        if _diode_feeds_a_rail(graph, switch):
            continue
        for coil in {n["ref"] for n in graph.nodes_on(switch) if re.match(r"L\d", n["ref"])}:
            found |= {(coil, pad, net) for pad, net in graph.pins_of(coil)
                      if net not in switching | supplies and graph.net_kind(net) != "ground"
                      and (not outputs or net in outputs)}
    return sorted(found)


def _is_supply_pin(graph: NetGraph, ref: str, pin: str) -> bool:
    """A supply pin by its own name or type. One that ``annotate`` only calls so because
    its net is a rail is not: a feedback pin tied to the output is such a pin."""
    tags = graph.pin_tags.get((ref, str(pin)))
    return (tags is not None and tags.function == "power_in"
            and tags.sources.get("function") != "net_membership")


def _diode_feeds_a_rail(graph: NetGraph, switch: str) -> bool:
    diodes = {n["ref"] for n in graph.nodes_on(switch) if re.match(r"D\d", n["ref"])}
    return any(net != switch and graph.net_kind(net) != "ground"
               for ref in diodes for _pad, net in graph.pins_of(ref))


def output_evidence(graph: NetGraph, ref: str, node: dict, net: str) -> str | None:
    """Why ``node`` (a pin of the regulator ``ref``, on ``net``) is on the
    output rail that ``ref`` makes, or ``None`` when nothing says so.

    * ``name`` — an output name, and the symbol does not type the pin ``input``.
    * ``output_pin_on_net`` — typed ``input`` (a sense pin), and another output
      pin of the same part is on the net.
    * ``own_inductor`` — typed ``input``, and an inductor joins the net to the
      part's own switching node.
    """
    if not OUTPUT_NAME_RE.match(_name(node)):
        return None
    if not _is_input(node):
        return "name"
    if any(other["ref"] == ref and not _is_input(other) and OUTPUT_NAME_RE.match(_name(other))
           for other in graph.nodes_on(net)):
        return "output_pin_on_net"
    return "own_inductor" if _own_inductor_feeds(graph, ref, net) else None


def _is_output(node: dict) -> bool:
    """Typed as an output; kicad-cli writes ``power_out+no_connect`` on a flagged pin."""
    return (node.get("pintype") or "").lower().split("+")[0] in _OUTPUT_TYPES


def settled_evidence(graph: NetGraph, ref: str, node: dict, net: str) -> str | None:
    """Why ``node`` is an output of ``ref``, beyond its name, or ``None``.

    * ``pin_type`` — the symbol types it as an output.
    * ``output_pin_on_net`` — another pin of the part, typed as an output, is on
      the net. KiCad's libraries draw stacked output pads this way: one typed
      ``power_out``, the rest ``passive``.
    * ``own_inductor`` — an inductor joins the net to the part's switching node,
      or the pin is a switching node with an inductor on it.
    """
    if _is_output(node):
        return "pin_type"
    if any(other["ref"] == ref and _is_output(other) for other in graph.nodes_on(net)):
        return "output_pin_on_net"
    coil_here = any(re.match(r"L\d", other["ref"]) for other in graph.nodes_on(net))
    if (_SWITCH_NAME_RE.match(_name(node)) and coil_here) or _own_inductor_feeds(graph, ref, net):
        return "own_inductor"
    return None
