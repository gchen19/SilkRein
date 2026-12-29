"""What goes between the sheets and the blocks of a project: the ports, and where a supply gets its
PWR_FLAG."""

from __future__ import annotations

import collections

from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from ..sch.hierarchy import _cross_sheet_nets, _cross_sheet_pwr_flag_overrides
from ..sch.port_direction import pin_type_lookup, sheet_port_shape
from ..sch.power_symbols import power_symbol_for


def ports_of_sheets(spec: dict) -> tuple[dict, dict, dict]:
    """``(sheet of each part, {sheet: {net: shape}}, {sheet: {net: pwr_flag}})``."""
    circuit = parse_spec(spec, strict=False)
    where = {p.ref: p.sheet for p in circuit.parts}
    libs = spec.get("_lib_symbols") or {}
    pin_type = pin_type_lookup(circuit, libs)
    ports = collections.defaultdict(dict)
    nets = {n.name: n for n in circuit.nets}
    for name, sheets in _cross_sheet_nets(circuit, where).items():
        for s in sheets:
            ports[s][name] = sheet_port_shape(
                nets[name], s, where, style="hierarchical", pin_type_of=pin_type
            )[0]
    return where, dict(ports), _cross_sheet_pwr_flag_overrides(circuit, where, libs)


def rail_flags(spec: dict, where: dict, net_class: dict, flags: dict, rank) -> dict:
    """``flags`` with one PWR_FLAG for each undriven rail of the project, on the first block by
    ``rank`` that draws it: a block drawn once comes first, a copy of it would bring the flag
    again."""
    circuit = parse_spec(spec, strict=False)
    pin_type = pin_type_lookup(circuit, spec.get("_lib_symbols") or {})
    out = {s: dict(f) for s, f in flags.items()}
    for net in circuit.nets:
        blocks = sorted({where[r] for r, _p in net.nodes if where.get(r)}, key=rank)
        signal = net_class.get(net.name, "S")[0] == "S" and power_symbol_for(net.name) is None
        if signal or len(blocks) < 2:
            continue
        driven = any(pin_type(r, str(p)) == "power_out" for r, p in net.nodes)
        for i, block in enumerate(blocks):
            wanted = net.pwr_flag is not False and not driven and i == 0
            out.setdefault(block, {})[net.name] = wanted
    return out
