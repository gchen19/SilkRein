"""#1176 — a ``decouples`` that names a pin of a dual op-amp is followed, however the part is
listed. It was refused either way, though the build asks for it. One that names no pin means the
supply pin, as it does on a part of one unit (#1303, owner's decision); that was refused too.
"""
from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

import pytest
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.layout.authoring.pcb.decap_supply import name_supply_pins
from silkrein.schematic.authoring.sch.multi_unit_instances import _expand_multi_unit_instances

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

NETS = {"+5V": [["U1", "8"], ["U2", "8"], ["C1", "1"], ["C2", "1"], ["J1", "1"]],
        "GND": [["U1", "4"], ["U2", "4"], ["C1", "2"], ["C2", "2"], ["J1", "2"]],
        "IN": [["U1", "3"], ["J1", "3"]],
        "A": [["U1", "1"], ["U1", "2"], ["U1", "5"]],
        "B": [["U1", "7"], ["U1", "6"], ["U2", "3"]],
        "D": [["U2", "1"], ["U2", "2"], ["U2", "5"]],
        "OUT": [["U2", "7"], ["U2", "6"], ["J1", "4"]]}
#: The other way round than the build guesses, so a build that drops the key does not pass.
WANT = {"C1": "U2", "C2": "U1"}
LISTED = pytest.mark.parametrize("units", [(), (1, 2, 3)], ids=["listed_once", "once_per_unit"])
NAMED = pytest.mark.parametrize("pin", [".8", ""], ids=["pin", "no_pin"])


def _spec(units=(), pin: str = ".8") -> dict:
    amps = [{"ref": r, "value": "LM358", "symbol": "Amplifier_Operational:LM358",
             "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"} for r in ("U1", "U2")]
    if units:
        amps = [{**a, "unit": u} for a in amps for u in units]
    caps = [{"ref": c, "value": "100nF", "symbol": "Device:C", "decouples": f"{u}{pin}",
             "footprint": "Capacitor_SMD:C_0603_1608Metric"} for c, u in WANT.items()]
    header = {"ref": "J1", "value": "IO", "symbol": "Connector:Conn_01x04_Pin",
              "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"}
    return {"parts": [*amps, *caps, header],
            "nets": [{"name": n, "nodes": [list(x) for x in p]} for n, p in NETS.items()]}


def _nearest_amp(pcb: Path) -> dict[str, str]:
    at = {}
    for block in pcb.read_text().split("\n\t(footprint ")[1:]:
        x, y = re.search(r"\n\t\t\(at ([-\d.]+) ([-\d.]+)", block).groups()
        at[re.search(r'"Reference" "([^"]+)"', block)[1]] = (float(x), float(y))
    return {c: min(("U1", "U2"), key=lambda u, c=c: math.dist(at[c], at[u])) for c in WANT}


@needs_cli
@LISTED
@NAMED
def test_the_build_puts_each_capacitor_by_the_op_amp_it_names(tmp_path, units, pin):
    spec = _spec(units, pin)
    assert check_spec(spec)["ok"]
    res = build_project(spec, tmp_path, project_name="p")
    assert res["ok"] and res["netlist_partition"]["ok"], res["netlist_partition"]
    assert _nearest_amp(tmp_path / "p.kicad_pcb") == WANT
    to = {c: row["to"] for c, row in res["placement"]["decoupler_distances"].items()}
    assert to == {"C1": "U2.8", "C2": "U1.8"}
    assert res["placement"]["decouples_resolved"] == ({} if pin else to)


@NAMED
def test_the_board_is_the_same_for_every_way_of_giving_the_circuit(tmp_path, pin):
    """A ``CircuitSpec`` has its own expansion of a part listed once."""
    boards = []
    for i, spec in enumerate(
            (_spec((), pin), _spec((1, 2, 3), pin), parse_spec(_spec((), pin)))):
        build_project(spec, tmp_path / str(i), project_name="p", schematic=False)
        boards.append((tmp_path / str(i) / "p.kicad_pcb").read_bytes())
    assert boards[0] == boards[1] == boards[2]
    assert _nearest_amp(tmp_path / "0" / "p.kicad_pcb") == WANT


def test_several_supply_pins_are_shared_out_as_on_a_part_of_one_unit():
    """An FPGA has a supply pin in the unit of each bank. The capacitors go round the pins, the
    smallest first, and on the sheet each stands at the unit that has its pin."""
    fpga = {"ref": "U1", "value": "ICE40UP5K", "symbol": "FPGA_Lattice:ICE40UP5K-SG48ITR",
            "footprint": "Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm"}
    caps = [{"ref": c, "value": v, "symbol": "Device:C", "decouples": "U1",
             "footprint": "Capacitor_SMD:C_0603_1608Metric"}
            for c, v in (("C1", "10uF"), ("C2", "100nF"), ("C3", "1uF"))]
    nets = [{"name": "+3V3", "nodes": [["U1", p] for p in ("33", "22", "1")]
             + [[c["ref"], "1"] for c in caps]},
            {"name": "GND", "nodes": [["U1", "49"], *([c["ref"], "2"] for c in caps)]}]
    per_unit = parse_spec({"parts": [*({**fpga, "unit": u} for u in (1, 2, 3, 4)), *caps],
                           "nets": nets})
    want = {"C2": "U1.33", "C3": "U1.22", "C1": "U1.1"}
    for circuit in (parse_spec({"parts": [fpga, *caps], "nets": nets}), per_unit):
        assert name_supply_pins(circuit.parts, circuit.nets) == want
    sheet, _alias = _expand_multi_unit_instances(per_unit, SymbolCatalog())
    assert {p.ref: p.decouples for p in sheet.parts if p.decouples} == {
        "C2": "U1#u1", "C3": "U1#u2", "C1": "U1#u3"}
