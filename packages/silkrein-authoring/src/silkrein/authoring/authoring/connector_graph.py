"""Spec -> :class:`NetGraph` for the connector-protection check.

Moved out of :mod:`kicad_mcp.analysis.connector_protection` in SR-3092 (epic
SR-3084): building the graph parses an authoring spec and resolves pin names
from the symbol catalog, which are parts-package code, and analysis may import
only core. The check itself stays in analysis and takes the graph.
"""

from __future__ import annotations

from silkrein.analysis.analysis.graph import NetGraph
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

__all__ = ["graph_from_spec"]


def _pin_names(catalog: SymbolCatalog, lib_id: str | None) -> dict[str, str | None]:
    if not lib_id:
        return {}
    try:
        return {str(p): catalog.pin_name(lib_id, str(p)) or None
                for p in catalog.pin_numbers(lib_id)}
    except (KeyError, ValueError, OSError):       # the symbol does not resolve
        return {}


def graph_from_spec(spec: dict) -> NetGraph:
    """A :class:`NetGraph` for an authoring spec, carrying what the connector-protection
    check reads beyond connectivity: each part's ``role``, ``properties``
    and declared working voltage (``ratings``), and pin names from the symbol
    library where the symbol resolves (``pin_names`` has all of the symbol's pins:
    one the spec left open is on no net). A symbol that does not resolve leaves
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
        comp["pin_names"] = _pin_names(catalog, comp["lib_id"])
        comp["properties"] = dict(getattr(part, "properties", None) or {})
        ratings = getattr(part, "ratings", None)
        comp["ratings"] = {"voltage_v": getattr(ratings, "voltage_v", None)}
    return g
