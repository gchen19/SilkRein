"""Core data structures for enhanced ERC.

``NetGraph`` owns the bipartite component↔net graph plus tag overlays.
``CausalityGraph`` is a derived ``networkx.DiGraph`` used for cycle detection
and the boot-sequence DAG.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import networkx as nx
from silkrein.core.authoring.net_constraints import for_graph_nets, net_constraints


def _is_dnp(comp: dict) -> bool:
    """Marked do-not-populate: on the schematic, not on the board."""
    props = comp.get("properties") or {}
    return ("dnp" in {str(k).lower() for k in props}
            or str(comp.get("value") or "").strip().upper() == "DNP")


@dataclass
class NetTags:
    kind: Optional[str] = None                # power | ground | signal | control | nc | unnamed
    voltage_nominal_v: Optional[float] = None
    source_component: Optional[str] = None    # ref of regulator/connector producing this rail
    signal_class: Optional[str] = None        # digital | diff_pair | i2c | spi | uart | usb | swd | ...
    # Phase 12a: effective logic voltage for open-drain / pulled signals.
    # When a signal net has a pull-resistor to a power rail, its logic swings
    # 0 ↔ that rail's voltage, regardless of the component's VDD. Used by the
    # voltage-mismatch check to avoid false positives on I²C/status buses.
    pull_up_rail: Optional[str] = None        # canonical (sorted-first) pull-up rail
    pull_up_rails: list[str] = field(default_factory=list)  # all pull-up rails found
    multiple_pull_ups: bool = False           # >1 distinct pull-up rail (rare, flag for review)
    pull_down_rail: Optional[str] = None      # rail name for pull-down (usually GND)
    effective_voltage_v: Optional[float] = None  # voltage of pull-up rail if present
    # Phase 12a: differential-pair partner. Set symmetrically on both members.
    diff_partner: Optional[str] = None
    # Phase 12a close-out: nets unified via series passives (R/L/FB). A signal
    # passing through a series resistor has two net names but is logically one
    # signal — ``logical_signal_group`` is the canonical (sorted-first) name
    # shared by every member of the group. Used to propagate signal_class and
    # effective_voltage_v through passive chains.
    logical_signal_group: Optional[str] = None
    # #702: declared in the spec, never inferred.
    impedance_ohm: float | None = None        # differential on a leg of a pair
    max_length_mm: float | None = None
    net_class: str | None = None
    sources: dict[str, str] = field(default_factory=dict)  # which tag came from where


@dataclass
class PinTags:
    function: Optional[str] = None            # power_in | power_out | ground | digital_io | enable | reset | power_good | ...
    voltage_range_v: Optional[tuple[float, float]] = None
    default_state: Optional[str] = None       # driven | pulled_up | pulled_down | floating
    sources: dict[str, str] = field(default_factory=dict)


@dataclass
class NetGraph:
    """Bipartite component↔net graph with annotation overlays.

    Instantiated via :meth:`from_describe` from a ``describe_project`` result.
    """
    components: dict[str, dict]                         # ref → component metadata
    nets: dict[str, list[dict]]                         # net_name → [{ref, pin, pinfunction, pintype}]
    pin_to_net: dict[tuple[str, str], str] = field(default_factory=dict)  # (ref, pin) → net_name
    net_tags: dict[str, NetTags] = field(default_factory=dict)
    pin_tags: dict[tuple[str, str], PinTags] = field(default_factory=dict)
    # #702: net → the fields the spec declared; ``annotate`` lets them replace its guesses.
    net_constraints: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def from_describe(cls, describe: dict) -> "NetGraph":
        components = {c["ref"]: c for c in describe["components"]}
        nets: dict[str, list[dict]] = {}
        pin_to_net: dict[tuple[str, str], str] = {}
        for net in describe["nets"]:
            name = net["name"] or f"<unnamed-net-{net['code']}>"
            nets[name] = net["nodes"]
            for node in net["nodes"]:
                pin_to_net[(node["ref"], str(node["pin"]))] = name
        declared = for_graph_nets(describe.get("net_constraints") or {}, nets)
        return cls(components=components, nets=nets, pin_to_net=pin_to_net,
                   net_constraints=declared)

    @classmethod
    def from_circuit(cls, circuit, catalog=None) -> "NetGraph":
        """Build the graph straight from an authoring ``CircuitSpec`` (duck-typed:
        ``.parts[]`` with ``ref/value/symbol/footprint``, ``.nets[]`` with
        ``.name``/``.nodes``) — the spec-side twin of :meth:`from_describe`, so
        netlist-level checks (strap-conflict lint, floating pins) run on a spec
        BEFORE anything is emitted. ``pinfunction`` comes from ``catalog``'s pin
        names when given; missing names resolve to ``None`` exactly like an
        unnamed netlist node (checks must treat that as "no information")."""
        components: dict[str, dict] = {}
        for p in getattr(circuit, "parts", []) or []:
            components[p.ref] = {
                "ref": p.ref,
                "value": getattr(p, "value", None),
                "footprint": getattr(p, "footprint", None),
                "lib_id": getattr(p, "symbol", None),
            }
        nets: dict[str, list[dict]] = {}
        pin_to_net: dict[tuple[str, str], str] = {}
        for net in getattr(circuit, "nets", []) or []:
            nodes = []
            for ref, pad in net.nodes:
                name = None
                if catalog is not None:
                    lib_id = components.get(ref, {}).get("lib_id")
                    try:
                        name = catalog.pin_name(lib_id, pad) if lib_id else None
                    except Exception:
                        name = None
                nodes.append({"ref": ref, "pin": str(pad),
                              "pinfunction": name, "pintype": None})
                pin_to_net[(ref, str(pad))] = net.name
            nets[net.name] = nodes
        return cls(components=components, nets=nets, pin_to_net=pin_to_net,
                   net_constraints=net_constraints(circuit))

    def nodes_on(self, net_name: str) -> list[dict]:
        return self.nets.get(net_name, [])

    def net_of(self, ref: str, pin: str | int) -> Optional[str]:
        return self.pin_to_net.get((ref, str(pin)))

    def pins_of(self, ref: str) -> list[tuple[str, str]]:
        """All (pin, net_name) pairs for a component."""
        return [
            (p, net_name)
            for (r, p), net_name in self.pin_to_net.items()
            if r == ref
        ]

    def pin_function(self, ref: str, pin: str | int) -> Optional[str]:
        tags = self.pin_tags.get((ref, str(pin)))
        return tags.function if tags else None

    def net_kind(self, net_name: str) -> Optional[str]:
        tags = self.net_tags.get(net_name)
        return tags.kind if tags else None


@dataclass
class CausalityGraph:
    """Directed dependency graph: edge A→B means "A must be alive for B to come up"."""
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)
    # Enable / reset pins no output drives, by verdict (see ``held_pins``).
    control_pins: dict[str, list[dict]] = field(default_factory=dict)
    # Enable / reset pins and what can release each (see ``power_cycles.record_gate``).
    gates: list[dict] = field(default_factory=list)

    def add_power_edge(self, rail: str, consumer: str) -> None:
        # ``power`` outlives a later pull from the same rail, which takes over ``kind``.
        self.graph.add_edge(rail, consumer, kind="power", power=True)

    def add_derive_edge(self, regulator: str, rail: str) -> None:
        self.graph.add_edge(regulator, rail, kind="derive")

    def add_enable_edge(self, driver: str, target: str, via_net: Optional[str] = None) -> None:
        self.graph.add_edge(driver, target, kind="enable", via_net=via_net)

    def add_external_entry(self, source: str, target: str, note: str = "") -> None:
        self.graph.add_edge(source, target, kind="external", note=note)

    def strongly_connected(self) -> list[set[str]]:
        """Return only real cycles (SCCs with more than one node)."""
        return [c for c in nx.strongly_connected_components(self.graph) if len(c) > 1]

    def external_entries_into(self, component_set: set[str]) -> list[dict]:
        """Edges from nodes outside ``component_set`` into nodes inside it.

        Filters to entries that are valid "startup" sources: external-kind edges,
        or power edges from rails that have external sources themselves.
        """
        entries = []
        for u, v, data in self.graph.edges(data=True):
            if v in component_set and u not in component_set:
                entries.append({"from": u, "to": v, "kind": data.get("kind", ""), "data": data})
        return entries
