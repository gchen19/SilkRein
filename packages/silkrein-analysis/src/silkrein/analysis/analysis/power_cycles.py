"""Power / enable loops: can one of its members come up first? (#865)

Every regulator has an input rail, so "an edge enters the loop" proves nothing: an
LDO with +12V on its input still waits for the MCU that drives its EN. A part starts
when it is powered AND every enable and reset pin of it is released. Each such pin is
a *gate* with its alternatives, any of which will do: an output, a pull, a button to a
rail. :func:`record_gate` stores them on the causality graph,
:func:`check_power_cycles` walks a loop and asks whether anything in it can start with
everything outside alive.

* ``critical`` — a member of the loop can never start.
* ``info`` — they all can. ``confirmed`` is false where that rests on a guess: a part
  on the enable net that may or may not drive it, or a part with one supply from
  outside the loop and one from inside, which may or may not run on the first alone.
"""
from __future__ import annotations

from collections.abc import Callable

import networkx as nx

from .control_level import HIGH, LOW, control_level, has_internal_pull
from .graph import CausalityGraph, NetGraph
from .held_pins import _movers, _node, _other_nets

_INTERNAL_PULL = "internal pull"


def record_gate(causality: CausalityGraph | None, graph: NetGraph, ref: str, pin: str,
                function: str, *, drivers: list[dict] = (), pulls: list[dict] = (),
                tied: bool = False,
                is_driver: Callable[[NetGraph, dict], bool]) -> None:
    """Note what can release control pin ``ref.pin``. ``sources`` are nodes of the
    causality graph, any of which does it; ``unconfirmed`` are parts that might."""
    if causality is None:
        return
    net = graph.net_of(ref, pin) or ""
    name = _node(graph, ref, pin).get("pinfunction") or ""
    comp = graph.components.get(ref, {})
    run = control_level(name, comp).run
    sources, unconfirmed = [d["ref"] for d in drivers], []
    if tied:
        sources.append(net)
    for p in pulls:
        if (p["direction"] == "up") == (run != LOW):
            sources.append(p["pulled_to"])
        elif run is None:
            unconfirmed.append({"ref": p["resistor"], "net": net})
    if drivers:
        for m in _movers(graph, net, HIGH if run == LOW else LOW, (ref, pin), is_driver):
            found = _mover_sources(graph, causality, m)
            # With the active level unknown, a pull may just as well hold the part off.
            if found and (run is not None or m["kind"] == "output"):
                sources += found
            else:
                unconfirmed.append({k: m[k] for k in ("ref", "pin", "net") if m.get(k)})
    if has_internal_pull(comp, function):
        sources.append(_INTERNAL_PULL)
    causality.gates.append({
        "target": ref, "pin": pin, "pin_name": name, "function": function, "net": net,
        "how": "tied to" if tied else "driven only by" if drivers else "pulled only to",
        "sources": list(dict.fromkeys(sources)), "unconfirmed": unconfirmed})


def _mover_sources(graph: NetGraph, causality: CausalityGraph, mover: dict) -> list[str]:
    """What has to be alive for ``mover`` to move the pin; empty when nobody can say."""
    if mover["kind"] == "output":
        return [mover["ref"]]
    if mover["kind"] == "rail":
        return [mover["net"]]
    if mover["kind"] == "supply":       # a rail by another name
        return [mover["net"]] if mover["net"] in causality.graph else []
    # A button or a diode with its far end on a rail.
    far = _other_nets(graph, mover["ref"], mover["net"])
    return sorted(far) if len(far) == 1 and all(
        graph.net_kind(n) == "power" for n in far) else []


def _has(data: dict, kind: str) -> bool:
    return data.get("kind") == kind or (kind == "power" and bool(data.get("power")))


class _Loop:
    """One strongly connected component and what its members wait for."""

    def __init__(self, graph: NetGraph, causality: CausalityGraph, members: set[str]):
        self.graph, self.members = graph, members
        self.g = causality.graph
        self.gates = {m: [g for g in causality.gates if g["target"] == m] for m in members}

    def _powered(self, ref: str, alive: Callable[[str], bool], *, strict: bool) -> bool:
        rails = [u for u, _, d in self.g.in_edges(ref, data=True) if _has(d, "power")]
        # An output sense or bias pin on the part's own rail is no supply of it.
        own = [r for r in rails if self.g.has_edge(ref, r)]
        needed = [r for r in rails if r not in own] or rails
        return (all if strict else any)(map(alive, needed)) if needed else True

    def _ungated(self, ref: str) -> list[str]:
        """Drivers and pulls no recorded gate accounts for."""
        known = {s for g in self.gates[ref] for s in g["sources"]}
        return [u for u, _, d in self.g.in_edges(ref, data=True)
                if d.get("kind") in ("enable", "external") and u not in known
                and not d.get("power")]

    def started(self, *, strict: bool) -> set[str]:
        """The members that come up with everything outside the loop alive."""
        up: set[str] = set()

        def alive(node: str) -> bool:
            return node not in self.members or node in up

        def starts(node: str) -> bool:
            if node not in self.graph.components:       # a rail: one source is enough
                return any(map(alive, self.g.predecessors(node)))
            loose = self._ungated(node)
            return (self._powered(node, alive, strict=strict)
                    and all(any(map(alive, g["sources"])) or (not strict and g["unconfirmed"])
                            for g in self.gates[node])
                    and (not loose or any(map(alive, loose))))

        while new := {m for m in self.members - up if starts(m)}:
            up |= new
        return up

    def entries(self) -> list[dict]:
        """Edges from outside that can stand in for one from inside the loop."""
        rows = []
        for ref in sorted(self.members):
            for gate in self.gates[ref]:
                if self.members & set(gate["sources"]):
                    rows += [{"from": s, "to": ref, "kind": "enable",
                              "note": f"releases {gate['pin_name']} (net {gate['net']})"}
                             for s in gate["sources"] if s not in self.members]
            for u, _, d in self.g.in_edges(ref, data=True):
                loose = ref in self.graph.components and u in self._ungated(ref)
                if u not in self.members and (loose or ref not in self.graph.components):
                    rows.append({"from": u, "to": ref, "kind": d.get("kind", ""),
                                 "note": d.get("note", "")})
        return rows

    def guesses(self) -> list[dict]:
        """What the loop's start rests on when no entry settles it."""
        rows = [{"to": ref, **u} for ref in sorted(self.members) for g in self.gates[ref]
                if self.members & set(g["sources"]) for u in g["unconfirmed"]]
        for ref in sorted(self.members & set(self.graph.components)):
            rails = {u for u, _, d in self.g.in_edges(ref, data=True)
                     if _has(d, "power") and not self.g.has_edge(ref, u)}
            if rails & self.members and rails - self.members:
                rows.append({"to": ref, "supplies_outside": sorted(rails - self.members),
                             "supplies_in_loop": sorted(rails & self.members)})
        return rows

    # -- what to say ---------------------------------------------------------
    def _depends(self, ref: str, source: str) -> str:
        """How ``source``, which holds ``ref``'s pin, itself waits for ``ref``."""
        if source == ref:
            return "itself"
        path = nx.shortest_path(self.g.subgraph(self.members), ref, source)
        if source not in self.graph.components:
            return f"{source}, which {ref} itself makes" if len(path) == 2 else (
                f"{source}, which depends on {ref} ({' > '.join(path)})")
        if len(path) == 3 and path[1] not in self.graph.components:
            return f"{source}, which {ref} powers through {path[1]}"
        return f"{source}, which depends on {ref} ({' > '.join(path)})"

    def blocked(self) -> list[dict]:
        """The control pins that nothing alive can release."""
        up = self.started(strict=False)
        return [g for ref in sorted(self.members - up) for g in self.gates[ref]
                if g["sources"] and not g["unconfirmed"] and set(g["sources"]) <= self.members - up]

    def reason(self) -> tuple[str, str]:
        """``(reason, suggested fix)`` of a loop that cannot start."""
        if pins := self.blocked():
            said = [f"{g['target']} cannot start: its {g['pin_name']} (net {g['net']}) is "
                    f"{g['how']} " + " and ".join(self._depends(g["target"], s)
                                                  for s in g["sources"]) + "."
                    for g in pins]
            return " ".join(said), (
                f"Hold {pins[0]['pin_name']} of {pins[0]['target']} at its active level from "
                "its input rail with a pull resistor, or drive it from an always-on part.")
        why = ("Power/enable cycle has no external entry point — no member "
               "of this set can come up without another already being powered.")
        return why, "Feed one member from a supply outside the loop."


def check_power_cycles(graph: NetGraph, causality: CausalityGraph) -> dict:
    """Detect chicken-and-egg / circular power-up dependencies.

    Returns a dict with:
      - ``cycles``:    every non-trivial SCC, as a list of component/rail names.
      - ``critical``:  cycles with a member that can never start.
      - ``info``:      cycles whose members all can. ``entries`` says through what;
        a supply rail that the member needs anyway is not listed. ``confirmed`` false
        means it rests on ``unconfirmed``, which the netlist does not settle.
    """
    critical: list[dict] = []
    info: list[dict] = []
    sccs = [set(c) for c in nx.strongly_connected_components(causality.graph) if len(c) > 1]
    for members in sccs:
        loop = _Loop(graph, causality, members)
        record = {
            "cycle": sorted(members),
            "size": len(members),
            "member_kinds": _member_kinds(graph, members),
        }
        # A member still down once the others are up never comes up.
        if loop.started(strict=False) != members:
            reason, fix = loop.reason()
            critical.append({**record, "entries": [], "severity": "critical",
                             "reason": reason, "suggested_fix": fix})
            continue
        confirmed = loop.started(strict=True) == members
        info.append({**record, "entries": loop.entries(), "confirmed": confirmed,
                     **({} if confirmed else {"unconfirmed": loop.guesses()})})
    return {
        "cycle_count": len(sccs),
        "critical": critical,
        "info": info,
        "cycles": [sorted(c) for c in sccs],
    }


def _member_kinds(graph: NetGraph, scc: set[str]) -> dict[str, list[str]]:
    """Split SCC members into components vs rails for reporting."""
    components = scc & set(graph.components)
    rails = (scc & set(graph.nets)) - components
    return {"components": sorted(components), "rails": sorted(rails),
            "other": sorted(scc - components - rails)}
