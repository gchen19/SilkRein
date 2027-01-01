"""#1255 — the search-drawn sheet puts a capacitor at the chip its ``decouples`` names, also
when the chip is a part placed one unit at a time. Both capacitors of two dual op-amps stood
at U1's supply unit, whatever the spec said."""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest
from silkrein.schematic.authoring.sch.multi_unit_instances import _expand_multi_unit_instances
from silkrein.schematic.authoring.sch.obstacle_pool_parser import build_pool_from_sch

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from tests.test_decouples_multi_unit_1176 import LISTED, NAMED, WANT, _spec

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")


def _aims(spec: dict) -> dict[str, str]:
    circuit, _alias = _expand_multi_unit_instances(parse_spec(spec), SymbolCatalog())
    return {p.ref: p.decouples for p in circuit.parts if p.ref.startswith("C")}


def _nearest_supply_pin(sch: Path) -> dict[str, str]:
    """``{capacitor: the op-amp whose pin 8 is nearest to it on the sheet}``."""
    tips = {o.name.split("] ", 1)[-1]: o.anchor for o in build_pool_from_sch(sch).iter_obstacles()
            if o.kind.name == "PIN_TIP"}
    return {c: min(("U1", "U2"), key=lambda u, c=c: math.dist(tips[f"{c}.1"], tips[f"{u}.8"]))
            for c in WANT}


@needs_cli
@LISTED
@NAMED
def test_each_capacitor_is_drawn_at_the_op_amp_it_names(tmp_path, units, pin):
    res = build_project(_spec(units, pin), tmp_path, project_name="p", sheet_layout="search",
                        sch_gd_levers={"wire_net_names": True})      # one layout, no search
    assert res["sheet_layout"]["drawn_by"] == "search" and res["netlist_partition"]["ok"]
    sch = tmp_path / "p.kicad_sch"
    assert _nearest_supply_pin(sch) == WANT
    text = sch.read_text()      # the field keeps the words of the spec
    assert all(f'"MCP_Decouples" "{u}{pin}"' in text for u in WANT.values())
    assert "#u" not in text


def test_the_target_is_the_unit_that_has_the_pin():
    assert _aims(_spec((1, 2, 3))) == {"C1": "U2#u3.8", "C2": "U1#u3.8"}
    assert _aims(_spec((1, 2, 3), pin="")) == {"C1": "U2#u3", "C2": "U1#u3"}        # #1303


def test_a_pin_off_the_rail_of_the_capacitor_still_means_the_chip():
    """Pin 3 is an input and pin 4 is ground: the sheet goes to the supply unit. The board goes
    to the pin named."""
    assert _aims(_spec((1, 2, 3), pin=".3")) == {"C1": "U2#u3.3", "C2": "U1#u3.3"}
    assert _aims(_spec((1, 2, 3), pin=".4")) == {"C1": "U2#u3.4", "C2": "U1#u3.4"}


def test_a_capacitor_that_shares_only_ground_with_the_chip_keeps_its_target():
    spec = _spec((1, 2, 3))
    next(n for n in spec["nets"] if n["name"] == "+5V")["nodes"].remove(["C1", "1"])
    spec["nets"].append({"name": "+3V3", "nodes": [["C1", "1"]]})
    assert _aims(spec) == {"C1": "U2.8", "C2": "U1#u3.8"}


def test_a_target_placed_as_one_body_is_left_alone():
    spec = _spec()
    circuit = parse_spec(spec)
    assert _expand_multi_unit_instances(circuit, SymbolCatalog())[0] is circuit
