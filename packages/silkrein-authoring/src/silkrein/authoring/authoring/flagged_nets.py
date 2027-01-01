"""``pwr_flags`` on a build result: every net the emitted sheets put a PWR_FLAG on (#854).

A PWR_FLAG tells KiCad that a net is supplied from somewhere the sheet does not show, and
ERC then says nothing about a rail nobody feeds. The flags are read off the sheets as they
were written, so a flag any stage of the writer adds is listed. Report only.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from silkrein.core import sexpr

_FLAG = "power:PWR_FLAG"


def flagged_nets(sheets: Iterable[Path | str]) -> list[str]:
    """The nets with a flag, each once, sorted. The writer gives a flag its net's name as
    Value."""
    nets = set()
    for sheet in sheets:
        for sym in sexpr.find_all(sexpr.loads(Path(sheet).read_text(encoding="utf-8")), "symbol"):
            if sexpr.value_of(sym, "lib_id") == _FLAG:
                nets.update(str(p[2]) for p in sexpr.find_all(sym, "property")
                            if str(p[1]) == "Value")
    return sorted(nets)


def flag_rows(names: list[str], circuit, sym) -> list[dict]:
    """``[{net, why, external_pin}]``. ``external_pin`` is the connector, battery or test point
    pin the supply can come in on, ``None`` when the net has none: no pin of a load, but for a
    ground, which returns there. ``sym`` is the :class:`~.spec_check_supply.SymbolPins` of
    ``circuit``."""
    from silkrein.authoring.authoring.spec_check_supply import (
        brings_power,
        is_connector,
        is_return,
    )
    nets = {n.name: n for n in circuit.nets}
    rows = []
    for name in names:
        net = nets.get(name)
        nodes = [(r, str(p)) for r, p in net.nodes] if net else []
        types = {sym.type_of(*n) for n in nodes}
        if net is not None and net.pwr_flag:
            why = "the spec marks it driven_external / pwr_flag"
        elif "power_in" in types:
            why = "it has power inputs and no power output pin"
        else:
            why = "nothing on it drives it"
        enters = is_connector if is_return(sym, nodes) else brings_power
        rows.append({"net": name, "why": why, "external_pin": next(
            (f"{r}.{p}" for r, p in nodes if enters(sym, r)), None)})
    return rows


def pwr_flags_report(root_sch: Path | str, spec, extra_lib_symbols: dict | None) -> list[dict]:
    """The rows of the project whose root sheet is ``root_sch``, sub-sheets included."""
    from silkrein.authoring.authoring import spec_check
    from silkrein.authoring.authoring.spec_check_supply import SymbolPins
    from silkrein.schematic.authoring.sch_to_spec import sheet_files
    root = Path(root_sch)
    files = dict.fromkeys(root.parent / f for f in sheet_files(root).values())
    names = flagged_nets(f for f in files if f.is_file())
    circuit, libs = spec, extra_lib_symbols
    if isinstance(spec, dict):
        circuit, _spec, libs = spec_check._parse(spec, extra_lib_symbols)
    return flag_rows(names, circuit, SymbolPins(circuit, libs))
