"""Phase 14d, Thread C — bridge an authored ``CircuitSpec`` to a ``NetGraph``.

The analysis stack (:mod:`kicad_mcp.analysis`) already knows how to turn a
``NetGraph`` into per-net-class layout rules: :func:`annotate` tags every net
(power / ground / signal, diff-pair partner, rail voltage) and
:func:`derive_layout_rules` walks those tags into a ``LayoutRulesPatch`` of
KiCad net classes. That machinery was built for *extractor*-sourced graphs
(``NetGraph.from_describe``), whose nodes carry ``pinfunction`` / ``pintype``.

An **authored** ``CircuitSpec`` doesn't carry pin-function metadata — the
emitter hardcodes ``(pintype "passive")`` per pad. The key observation that
makes this bridge a thin one: the net-class ladder in ``derive_layout_rules``
reads **only name-derived tags** (``kind`` / ``signal_class`` / ``diff_partner``
/ ``voltage_nominal_v``), and ``annotate`` derives all of those from net
**names**. So classifying an authored spec's nets needs no pin functions at
all — we just rebuild the bipartite graph from the spec and run the existing,
well-tested classifier.

(Pin functions would only add value to the *pin-level* passes —
switcher-keepout detection, power-pin inference — which this V1 deliberately
leaves out; those stay extractor-only. See the kickoff's option ladder.)
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from silkrein.analysis.analysis.annotate import legacy_emit_annotate
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.core.authoring.net_constraints import net_constraints

from ..analysis.layout_rules import LayoutRulesPatch, derive_layout_rules

if TYPE_CHECKING:  # the spec model lives in core (SR-3087): no layout import (SR-3091)
    from silkrein.core.authoring.pcb.spec_model import CircuitSpec


def circuit_to_netgraph(circuit: "CircuitSpec") -> NetGraph:
    """Build a bipartite component↔net :class:`NetGraph` from a ``CircuitSpec``.

    Nodes carry ``pinfunction=None`` / ``pintype="passive"`` (authored specs
    have no pin-function metadata); this is sufficient for the name-based net
    classifier. The graph is *un-annotated* — call :func:`annotate` (or use
    :func:`derive_circuit_layout_rules`) to populate ``net_tags``.
    """
    components: dict[str, dict] = {
        p.ref: {"ref": p.ref, "value": p.value or "", "footprint": p.footprint}
        for p in circuit.parts
    }
    nets: dict[str, list[dict]] = {}
    pin_to_net: dict[tuple[str, str], str] = {}
    for net in circuit.nets:
        name = net.name or ""
        node_list: list[dict] = []
        for (ref, pad) in net.nodes:
            node_list.append({
                "ref": ref, "pin": pad,
                "pinfunction": None, "pintype": "passive",
            })
            pin_to_net[(ref, str(pad))] = name
        nets[name] = node_list
    return NetGraph(components=components, nets=nets, pin_to_net=pin_to_net,
                    net_constraints=net_constraints(circuit))


def derive_circuit_layout_rules(
    circuit: "CircuitSpec",
    *,
    currents: "dict[str, float] | None" = None,
    copper_thickness_m: float = 35e-6,
    external: bool = True,
    allowed_temp_rise_c: float = 10.0,
    ampacity_model: str = "ipc2221",
    fab_floor_mm: float = 0.0,
    held_pairs: frozenset[str] = frozenset(),
) -> LayoutRulesPatch:
    """Classify an authored circuit's nets and derive per-net-class rules.

    Convenience pipeline: ``circuit_to_netgraph`` → ``annotate`` →
    ``derive_layout_rules``. Returns a :class:`LayoutRulesPatch` whose
    ``classes`` include the derived Power / Ground / DiffPair classes (plus the
    baseline ``Default``) and whose ``assignments`` map each classified net to
    its class by literal name. Deterministic for a given spec.

    Phase 16 B′.1: when ``currents`` is ``None`` the per-net currents are read
    from each ``NetSpec.current_a`` (explicit annotation); pass a dict to
    override. Any net with a current is sized by the ampacity curve rather than
    its name (see :func:`derive_layout_rules`). No current annotations ⇒
    byte-identical to the name-based derivation.
    """
    if currents is None:
        currents = {
            n.name: float(n.current_a)
            for n in circuit.nets
            if getattr(n, "current_a", None) and n.name
        }
    graph = circuit_to_netgraph(circuit)
    legacy_emit_annotate(graph)
    return derive_layout_rules(
        graph, currents=currents, copper_thickness_m=copper_thickness_m,
        external=external, allowed_temp_rise_c=allowed_temp_rise_c,
        ampacity_model=ampacity_model, fab_floor_mm=fab_floor_mm, held_pairs=held_pairs)
