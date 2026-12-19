"""Spec -> :class:`NetGraph` for the connector-protection check.

Moved out of :mod:`kicad_mcp.analysis.connector_protection` in SR-3092 (epic
SR-3084): building the graph parses an authoring spec and resolves pin names
from the symbol catalog, which are parts-package code, and analysis may import
only core. The check itself stays in analysis and takes the graph.
"""

from __future__ import annotations

from silkroute.analysis.analysis.graph import NetGraph
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

__all__ = ["graph_from_spec"]


def graph_from_spec(spec: dict) -> NetGraph:
    """A :class:`NetGraph` for an authoring spec, carrying what the connector-protection
    check reads beyond connectivity: each part's ``role``, ``properties``
    and declared working voltage (``ratings``), and pin names from the symbol
    library where the symbol resolves. A symbol that does not resolve leaves
    its pin names ``None`` — pins are then classified by net name alone.
    ``purpose`` is free prose and is deliberately NOT read:
    "series R ahead of the ESD array" must not make R1 a clamp."""
    circuit = parse_spec(spec, strict=False)
    catalog = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})

    class _Lenient:
        @staticmethod
        def pin_name(lib_id, pad):
            return catalog.pin_name(lib_id, str(pad)) or None

    g = NetGraph.from_circuit(circuit, _Lenient)
    for part in circuit.parts:
        comp = g.components[part.ref]
        comp["role"] = getattr(part, "role", None)
        comp["properties"] = dict(getattr(part, "properties", None) or {})
        ratings = getattr(part, "ratings", None)
        comp["ratings"] = {"voltage_v": getattr(ratings, "voltage_v", None)}
    return g
