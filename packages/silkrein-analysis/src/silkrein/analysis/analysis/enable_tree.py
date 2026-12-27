"""Enable-tree extraction (algorithm B).

For each pin tagged ``enable`` or ``reset``, figure out who — if anyone — is
driving it. The outcomes per pin:

  - active-driven by a component's output pin (GPIO, PG output, etc.)
  - hardware-enabled by a pull-resistor to the level the part runs at
  - tied directly to a rail at that level (always-on when that rail is up)
  - held inactive by its pull or tie, waiting for a driver the net does not show
    as an output, or of undecided polarity (#697, ``held_pins``)
  - floating (no driver, no pull, no rail) → violation seed for algorithm C

Also flags the open-drain / wired-OR case when multiple drivers coexist.

Phase 12a close-out (logic-gate cascade): when the proximate driver is a
single-gate 74-family IC (NAND / NOR / AND / OR / BUFFER / INV), each enable
edge also carries an ``ultimate_drivers`` list — the drivers walking back
through the gate's inputs. Capped at 3 hops to avoid runaway on pathological
gate-chain designs. The proximate driver is still what causality uses so
boot-sequence analysis stays stable; ``ultimate_drivers`` is for humans
reviewing "who actually controls this enable."
"""
from __future__ import annotations

import re
from typing import Optional

from silkrein.analysis.analysis import held_pins
from silkrein.analysis.analysis.connector_protection import _is_dnp
from silkrein.analysis.analysis.graph import CausalityGraph, NetGraph
from silkrein.analysis.analysis.power_cycles import record_gate

# Single-gate 74-family ICs. Conservative match — looks for the "74" family
# prefix plus a known logic suffix, so we don't mis-treat microcontrollers
# or analog parts. Covers SN74LVC1G00 (NAND), 74HC1G08 (AND), 74LVC2G00
# (dual NAND), similar. Value patterns are from community symbol libraries.
_LOGIC_GATE_VALUE_RE = re.compile(
    r"(?:SN)?74(?:HC|HCT|LVC|AHC|AHCT|LS|AUP|AXP|AUC|AVC|ALVC|FCT)"
    r"\d+G\d+",
    re.IGNORECASE,
)

# Pin-types that can actively drive a net
_DRIVER_PIN_TYPES = {"output", "tri_state", "open_collector", "open_emitter", "bidirectional"}
# Pin-functions that indicate an output-style driver by function (not just pintype)
_DRIVER_FUNCTIONS = {"power_out", "power_good", "digital_io", "clock_out"}


def _fitted(graph: NetGraph, ref: str) -> bool:
    return not _is_dnp(graph.components.get(ref, {}))


def _not_fitted(graph: NetGraph, net_name: str, target: str) -> list[str]:
    """The do-not-populate parts on ``net_name`` that would hold or drive it."""
    return sorted({n["ref"] for n in graph.nodes_on(net_name)
                   if n["ref"] != target and not _fitted(graph, n["ref"])
                   and (n["ref"].startswith("R") or _node_is_driver(graph, n))})


def _node_is_driver(graph: NetGraph, node: dict) -> bool:
    pintype = (node.get("pintype") or "").lower()
    if pintype in _DRIVER_PIN_TYPES:
        return True
    fn = graph.pin_function(node["ref"], str(node["pin"]))
    return fn in _DRIVER_FUNCTIONS


def _is_passive_component(graph: NetGraph, ref: str) -> bool:
    """Resistors, capacitors, inductors — treat specially for pull detection."""
    return ref.startswith(("R", "C", "L", "FB"))


def _is_logic_gate(graph: NetGraph, ref: str) -> bool:
    """True when ``ref`` is a single/dual-gate 74-family logic IC."""
    value = graph.components.get(ref, {}).get("value") or ""
    return bool(_LOGIC_GATE_VALUE_RE.search(value))


def _walk_gate_inputs(
    graph: NetGraph, gate_ref: str, max_depth: int = 3,
    _seen: Optional[set[str]] = None,
) -> list[dict]:
    """Trace back through a logic gate's input pins to find ultimate drivers.

    For each input pin on the gate, look at the attached net; if something
    actively drives that net (non-passive output pin), record it as an
    ultimate driver. If the driver is itself a logic gate, recurse up to
    ``max_depth`` hops. Pull-resistors (hw-default) are recorded as well so
    a cascade whose inputs are all pulled surfaces as hw-drivers, not as
    "no driver found."
    """
    _seen = _seen or set()
    if gate_ref in _seen or max_depth <= 0:
        return []
    _seen = _seen | {gate_ref}

    ultimates: list[dict] = []
    for node in graph.nodes_on_component(gate_ref) if hasattr(graph, "nodes_on_component") else _nodes_of(graph, gate_ref):
        pintype = (node.get("pintype") or "").lower()
        if pintype != "input":
            continue
        via_net = graph.net_of(gate_ref, node["pin"])
        if via_net is None:
            continue
        # Look for drivers on this input net, excluding the gate itself.
        active_drivers = [
            n for n in graph.nodes_on(via_net)
            if (n["ref"], str(n["pin"])) != (gate_ref, str(node["pin"]))
            and not _is_passive_component(graph, n["ref"])
            and _node_is_driver(graph, n)
        ]
        if active_drivers:
            for d in active_drivers:
                if _is_logic_gate(graph, d["ref"]):
                    # Recurse one more hop back.
                    ultimates.extend(
                        _walk_gate_inputs(graph, d["ref"], max_depth - 1, _seen)
                    )
                else:
                    ultimates.append({
                        "ref": d["ref"], "pin": d["pin"],
                        "via_net": via_net,
                        "via_gate": gate_ref,
                        "kind": "active",
                    })
        else:
            # No active driver → check pull rails on this input.
            pulls = _find_pull_rails(graph, via_net, exclude_refs={gate_ref})
            for p in pulls:
                ultimates.append({
                    "ref": p["resistor"], "pin": None,
                    "via_net": via_net,
                    "via_gate": gate_ref,
                    "kind": f"pull_{p['direction']}",
                    "rail": p["pulled_to"],
                })
    return ultimates


def _nodes_of(graph: NetGraph, ref: str) -> list[dict]:
    """All node records belonging to ``ref`` across every net."""
    out = []
    for _name, nodes in graph.nets.items():
        for n in nodes:
            if n["ref"] == ref:
                out.append(n)
    return out


def _find_pull_rails(graph: NetGraph, net_name: str, exclude_refs: set[str]) -> list[dict]:
    """Identify pull-resistor connections from ``net_name`` to a power rail.

    Heuristic: find resistors on this net, look at their *other* pin; if that
    pin is on a known power net, this is a pull-up (or pull-down to GND). One marked
    do-not-populate pulls nothing (#865).
    """
    pulls: list[dict] = []
    for node in graph.nodes_on(net_name):
        if node["ref"] in exclude_refs:
            continue
        if not node["ref"].startswith("R") or not _fitted(graph, node["ref"]):
            continue
        # Resistor has two pins; find the other one.
        other_pins = [p for p, n in graph.pins_of(node["ref"]) if n != net_name]
        for other in other_pins:
            other_net = graph.net_of(node["ref"], other)
            if other_net is None:
                continue
            other_kind = graph.net_kind(other_net)
            if other_kind == "power":
                pulls.append({"resistor": node["ref"], "pulled_to": other_net, "direction": "up"})
            elif other_kind == "ground":
                pulls.append({"resistor": node["ref"], "pulled_to": other_net, "direction": "down"})
    return pulls


def _active_edge(graph: NetGraph, driver: dict, ref: str, pin: str, net_name: str,
                 function: str) -> dict:
    edge = {
        "driver": driver["ref"], "driver_pin": driver["pin"],
        "target": ref, "target_pin": pin,
        "via_net": net_name,
        "function": function,
    }
    # If the proximate driver is a logic gate, walk back through its inputs and
    # record who ultimately controls this enable. Causality still uses the
    # proximate driver so boot sequencing stays consistent with the emitted
    # schematic topology.
    if _is_logic_gate(graph, driver["ref"]) and (
            ultimates := _walk_gate_inputs(graph, driver["ref"])):
        edge["ultimate_drivers"] = ultimates
    return edge


def build_enable_tree(graph: NetGraph, causality: Optional[CausalityGraph] = None) -> dict:
    """Walk all enable/reset pins and characterize their drivers.

    If a ``CausalityGraph`` is passed in, enable edges are added to it so the
    same graph can be used downstream by :func:`check_power_cycles`.
    """
    edges: list[dict] = []
    floating: list[dict] = []
    hw_enabled: list[dict] = []
    rail_tied: list[dict] = []
    contention: list[dict] = []  # open-drain bus or multiple drivers
    judged: dict[str, list[dict]] = {k: [] for k in held_pins.BUCKETS}

    for (ref, pin), tags in graph.pin_tags.items():
        if tags.function not in ("enable", "reset"):
            continue
        net_name = graph.net_of(ref, pin)
        if net_name is None:
            continue
        net_kind = graph.net_kind(net_name)

        # Case 1: pin tied directly to a rail → always-on when rail present, if that
        # is the level the part runs at.
        if net_kind in ("power", "ground"):
            held = held_pins.assess(graph, ref, pin, tags.function, [], _node_is_driver)
            if held:
                judged[held[0]].append(held[1])
                continue
            rail_tied.append({
                "target": ref, "target_pin": pin, "function": tags.function,
                "rail": net_name,
            })
            if causality is not None and net_kind == "power":
                causality.add_power_edge(net_name, ref)
                record_gate(causality, graph, ref, pin, tags.function, tied=True,
                            is_driver=_node_is_driver)
            continue

        # Case 2: find active drivers on the net (excluding self + passives).
        drivers = [
            node for node in graph.nodes_on(net_name)
            if (node["ref"], str(node["pin"])) != (ref, pin)
            and not _is_passive_component(graph, node["ref"])
            and _fitted(graph, node["ref"])
            and _node_is_driver(graph, node)
        ]
        if drivers:
            record_gate(causality, graph, ref, pin, tags.function, drivers=drivers,
                        is_driver=_node_is_driver)

        if len(drivers) == 1:
            edges.append(_active_edge(graph, drivers[0], ref, pin, net_name, tags.function))
            if causality is not None:
                causality.add_enable_edge(drivers[0]["ref"], ref, via_net=net_name)
        elif len(drivers) > 1:
            contention.append({
                "net": net_name, "target": ref, "target_pin": pin,
                "drivers": [{"ref": d["ref"], "pin": d["pin"]} for d in drivers],
            })
            # Add edges from each driver anyway — algorithm C will flag as needed.
            if causality is not None:
                for d in drivers:
                    causality.add_enable_edge(d["ref"], ref, via_net=net_name)
        else:
            # Case 3: no active driver. Check for pull resistors.
            pulls = _find_pull_rails(graph, net_name, exclude_refs={ref})
            held = held_pins.assess(graph, ref, pin, tags.function, pulls, _node_is_driver)
            if held:
                judged[held[0]].append(held[1])
            elif pulls:
                hw_enabled.append({
                    "target": ref, "target_pin": pin, "function": tags.function,
                    "net": net_name, "pulls": pulls,
                })
                record_gate(causality, graph, ref, pin, tags.function, pulls=pulls,
                            is_driver=_node_is_driver)
                if causality is not None:
                    for p in pulls:
                        causality.add_external_entry(p["pulled_to"], ref, note=f"pull via {p['resistor']}")
            elif _fitted(graph, ref):
                absent = _not_fitted(graph, net_name, ref)
                floating.append({
                    "target": ref, "target_pin": pin, "function": tags.function,
                    "net": net_name, **({"not_fitted": absent} if absent else {}),
                })

    held_pins.assess_marked_pins(graph, judged, _find_pull_rails, _node_is_driver)
    held_pins.record(causality, judged)
    return {
        "active_edges": edges,
        "hw_enabled": hw_enabled,
        "rail_tied": rail_tied,
        "contention": contention,
        "floating": floating,
        **judged,
    }
