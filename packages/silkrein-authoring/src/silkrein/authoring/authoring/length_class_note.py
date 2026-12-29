"""Say what ``nets[].length_class: "matched"`` does not do (#688).

The field names no group: two buses and a differential pair all read
``"matched"``, so it cannot say which nets match which. It reaches the schematic
flag and a name-only net class, and no skew rule, router or check reads it. A
build that carries it says so and names what does act: ``length_match`` with
``bus_groups``, ``route_length_matched`` and ``analyze_length_match_tool``.
"""
from __future__ import annotations


def _nets_with_a_skew_rule(circuit, bus_groups) -> set[str]:
    """The nets ``length_match=True`` writes a ``.kicad_dru`` skew rule for."""
    from silkrein.analysis.analysis.annotate import legacy_emit_annotate
    from silkrein.analysis.analysis.layout_rules import derive_length_match_rules
    from silkrein.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
    graph = circuit_to_netgraph(circuit)
    legacy_emit_annotate(graph)
    return {net for rule in derive_length_match_rules(graph, bus_groups=bus_groups)
            for net in rule.nets}


def length_class_warnings(circuit, *, length_match: bool, bus_groups) -> list[str]:
    """One warning naming every ``matched`` net this build writes no skew rule for."""
    matched = [n.name for n in circuit.nets if n.length_class == "matched"]
    if matched and length_match and circuit.board is not None:   # no board, no .kicad_dru
        ruled = _nets_with_a_skew_rule(circuit, bus_groups)
        matched = [n for n in matched if n not in ruled]
    if not matched:
        return []
    return [(f"length_class 'matched' on {', '.join(matched)} is documentation only: it does "
            f"not say which nets match which, so no skew rule was written and no router or "
            f"check reads it. For a DRC skew rule build with length_match=True and "
            f"bus_groups={{name: [nets]}} (differential pairs are grouped by name); route "
            f"with route_length_matched and measure with analyze_length_match_tool")]
