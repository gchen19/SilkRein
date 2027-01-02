"""The wiring checks of #868 on a schematic and on a spec: the same rules on both.

:mod:`silkrein.analysis.analysis.bus_lines` and :mod:`~silkrein.analysis.analysis.part_wiring`
read a net graph. This module gives them what a netlist does not carry (the functions an MCU pin
can have), makes the graph of a spec, and runs the spec's polarity rules on a schematic.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from silkrein.analysis.analysis import annotate
from silkrein.analysis.analysis.bus_lines import check_bus_lines
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.part_wiring import check_part_wiring
from silkrein.authoring.authoring.spec_check_values import polarity_suspects
from silkrein.core import sexpr
from silkrein.firmware.firmware.rp2040_functions import rp2040_table
from silkrein.parts.firmware.pin_functions import symbol_alternates, symbol_pin_functions
from silkrein.schematic.authoring.part_identity import identify_parts
from silkrein.schematic.authoring.part_identity.kinds import TRANSISTORS

_RP2040 = re.compile(r"RP2040", re.IGNORECASE)
_ALTERNATE = "(alternate "


def _builtin(graph: NetGraph) -> dict[tuple[str, str], list[str]]:
    """The functions of the MCUs whose table is built in: the RP2040's."""
    out: dict[tuple[str, str], list[str]] = {}
    for ref, comp in graph.components.items():
        if not _RP2040.search(f"{comp.get('value') or ''} {comp.get('lib_id') or ''}"):
            continue
        table = rp2040_table()
        for pad, net in graph.pins_of(ref):
            name = next((n.get("pinfunction") or "" for n in graph.nodes_on(net)
                         if n["ref"] == ref and str(n["pin"]) == pad), "")
            if found := table.functions(pad, name.removesuffix(f"_{pad}")):
                out[ref, pad] = found
    return out


def schematic_pin_functions(sch: Path | str | None, graph: NetGraph
                            ) -> dict[tuple[str, str], list[str]]:
    """``{(ref, pad): functions}`` from the alternates of the symbols embedded in ``sch``."""
    out = _builtin(graph)
    if sch is None or not Path(sch).is_file():
        return out
    for slot in symbol_alternates(sch).values():
        out.update({(ref, p["number"]): p["functions"] for ref in slot["refs"]
                    for p in slot["pins"] if p["functions"]})
    return out


def _as_spec(graph: NetGraph) -> dict:
    """The parts and nets of ``graph`` in the shape of a spec."""
    return {"parts": [{"ref": ref, "symbol": c.get("lib_id"), "value": c.get("value") or "",
                       "footprint": c.get("footprint") or ""}
                      for ref, c in graph.components.items()],
            "nets": [{"name": name, "nodes": [(n["ref"], str(n["pin"])) for n in nodes]}
                     for name, nodes in graph.nets.items()]}


def _spec_rules(graph: NetGraph) -> list[dict]:
    """What the spec's own rules say of a schematic: an LED, a polarised capacitor or a
    transistor that is wired backwards. Their other findings are about the drawn symbol."""
    spec = _as_spec(graph)
    circuit = SimpleNamespace(**{k: [SimpleNamespace(**row) for row in spec[k]]
                                 for k in ("parts", "nets")})
    found = identify_parts(spec)
    rows = [("led_reversed", r["refs"][0], r["message"], "Swap the two nets of the LED.")
            for r in polarity_suspects(circuit, {})]
    rows += [("part_reversed", v.refs[0], v.message, "Swap the two nets of the part.")
             for v in found.violations
             if v.rule == "parts.symbol_wrong_polarity" and v.kind == "polarized_capacitor"]
    rows += [("transistor_pins_exchanged", ref, f"{ref} is wired backwards: {why}",
              "Exchange those two nets, after a look at the pinout in the datasheet.")
             for ref, part in found.parts.items() if part.kind in TRANSISTORS
             for why in part.against if " would be on " in why]
    return [{"kind": kind, "severity": "warning", "ref": ref,
             "nets": sorted({net for _pad, net in graph.pins_of(ref)}),
             "reason": why, "suggested_fix": fix} for kind, ref, why, fix in rows]


def part_wiring(graph: NetGraph, **limits: float) -> dict:
    """:func:`check_part_wiring`, with what the spec's polarity rules find on the schematic.
    ``limits`` are its ``led_min_a`` and ``led_max_a``."""
    report = check_part_wiring(graph, **limits)
    found = [*_spec_rules(graph), *report["violations"]]
    return {**report, "violation_count": len(found), "violations": found}


def spec_graph(circuit, lib_symbols: dict) -> tuple[NetGraph, dict[tuple[str, str], list[str]]]:
    """``(the annotated net graph of a spec, its pin functions)``, with the pin names and types
    of its symbols. A part whose symbol cannot be resolved has neither."""
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    from silkrein.schematic.authoring.sch_gd._util import _lib_id
    catalog = SymbolCatalog(preloaded=lib_symbols or {})
    graph = NetGraph.from_circuit(circuit)
    functions: dict[tuple[str, str], list[str]] = {}
    for part in circuit.parts:
        lib_id = _lib_id(part)
        graph.components[part.ref].update(
            lib_id=lib_id, properties=dict(getattr(part, "properties", None) or {}),
            ratings={"current_a": getattr(getattr(part, "ratings", None), "current_a", None)})
        try:
            block = catalog.block(lib_id)
            pads = {pad: (catalog.pin_name(lib_id, pad), catalog.pin_type(lib_id, pad))
                    for pad in catalog.pin_numbers(lib_id)}
        except (LookupError, ValueError, OSError):
            continue
        for pad, net in graph.pins_of(part.ref):
            for node in graph.nodes_on(net):
                if (node["ref"], str(node["pin"])) == (part.ref, pad) and pad in pads:
                    node["pinfunction"], node["pintype"] = pads[pad]
        if _ALTERNATE in block:
            functions.update({(part.ref, p["number"]): p["functions"]
                              for p in symbol_pin_functions(sexpr.loads(block)) if p["functions"]})
    annotate(graph)
    return graph, {**_builtin(graph), **functions}


#: finding -> the rule of ``check_spec``. A reversed LED has its own, ``parts.polarity_suspect``.
_RULE_OF = {"led_no_resistor": "parts.led_current", "led_current_high": "parts.led_current",
            "led_current_low": "parts.led_current",
            "flyback_diode_reversed": "parts.diode_reversed",
            "diode_shorts_rail": "parts.diode_reversed"}
WIRING_RULES = {"parts.led_current": "warning", "parts.diode_reversed": "warning",
                "parts.bus_lines_exchanged": "warning"}


def spec_wiring(circuit, lib_symbols: dict) -> tuple[list[dict], dict]:
    """``(rows of {rule, message, refs, nets}, what was looked at)`` for ``check_spec``."""
    graph, functions = spec_graph(circuit, lib_symbols)
    parts, buses = check_part_wiring(graph), check_bus_lines(graph, functions)
    rows = [{"rule": _RULE_OF[v["kind"]], "message": f"{v['reason']}. {v['suggested_fix']}",
             "refs": [v["ref"]], "nets": v["nets"]} for v in parts["violations"]]
    rows += [{"rule": "parts.bus_lines_exchanged",
              "message": f"{v['reason']}. {v['suggested_fix']}",
              "refs": v["refs"], "nets": v["nets"]} for v in buses["violations"]]
    seen = {"leds": parts["leds"], "load_diodes": parts["load_diodes"],
            "bus_pins": buses["bus_pins"], "bus_pins_compared": buses["compared"],
            "not_assessed": [*parts["not_assessed"], *buses["not_assessed"]]}
    return rows, seen


__all__ = ["WIRING_RULES", "part_wiring", "schematic_pin_functions", "spec_graph",
           "spec_wiring"]
