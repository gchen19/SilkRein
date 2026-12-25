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

from .graph import NetGraph

#: Pin names of an output rail. SW/LX are switching nodes, not rails. CHG is not
#: here: on every part in KiCad's libraries it is a logic input, an open-drain
#: status output or a FET gate drive, never a supply output.
OUTPUT_NAME_RE = re.compile(r"^(V?OUT\d*|VO|SYS)$")

_SWITCH_NAME_RE = re.compile(r"^(SW|LX|PH|HS|VSW|L\d*$|LBUCK|LBOOST)")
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
