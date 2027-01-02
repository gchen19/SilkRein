"""SR-1862 — a multi-unit IC listed once is expanded to the per-unit form, and
``draw`` accepts the real ref for a pin of it.

A spec derived from a netlist names a dual/quad op-amp ONCE and wires pins of
every unit. ``build_project`` refused it (SR-968's gate) and described the fix;
every agent on the SR-1810 bench then made that edit by hand, and one of them
mis-referenced the units it had just created (``'place' 'U1' is not a part in
the spec``). The edit is mechanical, so the builder makes it.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.multi_unit_gate import (
    MultiUnitEmissionError,
    check_multi_unit_emission,
    expand_single_entry_multi_unit,
)
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.multi_unit_instances import _expand_multi_unit_instances
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.draw_unit_refs import resolve_draw_unit_refs


def _stock_lib_present() -> bool:
    try:
        SymbolCatalog().ensure("Amplifier_Operational:LM358")
    except Exception:
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _stock_lib_present(),
    reason="KiCad Amplifier_Operational library not installed")

_U1 = {"ref": "U1", "value": "LM358", "symbol": "Amplifier_Operational:LM358",
       "footprint": "SOIC-8"}


def _dual(**u1_keys) -> dict:
    """Both LM358 gates as followers-with-a-series-R, plus the supply unit."""
    return {
        "parts": [{**_U1, **u1_keys},
                  {"ref": "R1", "value": "1k", "footprint": "0402"},
                  {"ref": "R2", "value": "1k", "footprint": "0402"},
                  {"ref": "C1", "value": "100nF", "footprint": "0402"}],
        "nets": [
            {"name": "IN_A", "nodes": [["U1", "3"]]},
            {"name": "FB_A", "nodes": [["U1", "1"], ["U1", "2"], ["R1", "1"]]},
            {"name": "OUT_A", "nodes": [["R1", "2"]]},
            {"name": "IN_B", "nodes": [["U1", "5"]]},
            {"name": "FB_B", "nodes": [["U1", "7"], ["U1", "6"], ["R2", "1"]]},
            {"name": "OUT_B", "nodes": [["R2", "2"]]},
            {"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]},
        ],
    }


def _units(spec, ref="U1"):
    return [p.get("unit") for p in spec["parts"] if p["ref"] == ref]


# --- the expansion ------------------------------------------------------------

def test_a_single_entry_wiring_several_units_becomes_one_entry_per_unit():
    spec = _dual()
    with pytest.raises(MultiUnitEmissionError):
        check_multi_unit_emission(parse_spec(spec, strict=False), None, "sch_gd")
    new, warnings = expand_single_entry_multi_unit(spec)
    assert _units(new) == [1, 2, 3]
    assert new["nets"] is spec["nets"]            # nodes still say U1.<pin>
    assert _units(spec) == [None]                 # the caller's dict is not edited
    assert len(warnings) == 1 and warnings[0].startswith("multi-unit: U1 ")
    assert "'U1#u1', 'U1#u2', 'U1#u3'" in warnings[0]
    check_multi_unit_emission(parse_spec(new, strict=False), None, "sch_gd")


def test_expansion_is_idempotent():
    new, _ = expand_single_entry_multi_unit(_dual())
    again, warnings = expand_single_entry_multi_unit(new)
    assert again is new and warnings == []


def test_a_spec_the_gate_passes_comes_back_untouched():
    """One gate + the supply unit is the op-amp motifs' own shape: sch_gd emits
    the supply coincident, soundly. Expanding it would move every such sheet."""
    spec = _dual()
    spec["nets"] = [n for n in spec["nets"] if not n["name"].endswith("_B")]
    new, warnings = expand_single_entry_multi_unit(spec)
    assert new is spec and warnings == []


def test_a_declared_unit_is_kept_and_only_the_lowest_entry_keeps_its_position():
    spec = _dual(unit=2, at_mm=[10.0, 20.0])
    new, _ = expand_single_entry_multi_unit(spec)
    u1 = [p for p in new["parts"] if p["ref"] == "U1"]
    assert [p["unit"] for p in u1] == [1, 2, 3]
    assert ["at_mm" in p for p in u1] == [True, False, False]


@pytest.mark.parametrize("target", ["U1.8", "U1"])
def test_a_decoupled_part_is_expanded_like_any_other(target):
    """With a pin (#1176) and without one (#1303)."""
    spec = _dual()
    spec["parts"][3]["decouples"] = target
    new, warnings = expand_single_entry_multi_unit(spec)
    assert [p["unit"] for p in new["parts"] if p["ref"] == "U1"] and len(warnings) == 1
    parse_spec(new)


def test_a_spec_that_does_not_parse_is_left_for_the_real_parse():
    spec = _dual()
    spec["nets"].append({"name": "X", "nodes": [["NOPE", "1"]]})
    new, warnings = expand_single_entry_multi_unit(spec)
    assert new is spec and warnings == []


# --- draw: the real ref means the unit that owns the pin ------------------------

@pytest.fixture(scope="module")
def resolver():
    spec, _ = expand_single_entry_multi_unit(_dual())
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    circuit, mu_alias = _expand_multi_unit_instances(circuit, catalog)
    parts = {p.ref: p for p in circuit.parts}
    return lambda draw: resolve_draw_unit_refs(draw, mu_alias, parts, catalog)


def test_pin_tokens_resolve_to_the_owning_unit(resolver):
    got = resolver([
        {"anchor": "U1.7", "chain": [{"gap_mm": 2.54},
                                     {"branch": [[{"to": "U1.6"}], [{"series": "R2"}]]}]},
        {"anchor": "U1.8", "chain": [{"label": True}]},          # supply unit
    ])
    assert got[0]["anchor"] == "U1#u2.7"
    assert got[0]["chain"][1]["branch"][0] == [{"to": "U1#u2.6"}]
    assert got[0]["chain"][1]["branch"][1] == [{"series": "R2"}]
    assert got[1]["anchor"] == "U1#u3.8"


def test_a_bare_ref_takes_its_unit_from_the_entrys_align_pin(resolver):
    got = resolver([
        {"place": "U1", "relative_to": "R1", "side": "left", "align": "pin:R1.1=U1.1"},
        {"place": "R2", "relative_to": "U1", "side": "right", "align": "pin:U1.7=R2.1"},
    ])
    assert (got[0]["place"], got[0]["align"]) == ("U1#u1", "pin:R1.1=U1#u1.1")
    assert (got[1]["relative_to"], got[1]["align"]) == ("U1#u2", "pin:U1#u2.7=R2.1")


def test_a_bare_ref_with_no_pin_declines_and_names_the_units(resolver):
    (got,) = resolver([{"place": "U1", "relative_to": "sheet", "side": "left"}])
    assert got["place"] == "U1"
    assert "'U1#u1', 'U1#u2', 'U1#u3'" in got["_declined"]


def test_alias_spelling_and_other_parts_are_not_rewritten(resolver):
    draw = [{"anchor": "U1#u2.7", "chain": [{"series": "R2"}]},
            {"place": "R1", "relative_to": "U1#u1", "side": "right"},
            {"anchor": "U1.99", "chain": []}]                     # no such pin
    assert resolver(draw) is draw


def test_build_draws_the_same_sheet_for_either_spelling(tmp_path):
    """The netlist-style spec with ``U1.7`` in ``draw`` and the hand-expanded
    spec with ``U1#u2.7`` are one request; they must ship one schematic."""
    def _draw(a, b):
        return [{"anchor": a, "override": True, "chain": [{"series": "R1", "gap_mm": 5.08}]},
                {"anchor": b, "override": True, "chain": [{"series": "R2", "gap_mm": 5.08}]}]

    netlist_style = {**_dual(), "draw": _draw("U1.1", "U1.7")}
    by_hand, _ = expand_single_entry_multi_unit(_dual())
    by_hand = {**by_hand, "draw": _draw("U1#u1.1", "U1#u2.7")}

    a = build_project(netlist_style, tmp_path / "a", project_name="dual")
    b = build_project(by_hand, tmp_path / "b", project_name="dual")
    assert a["ok"] and b["ok"]
    assert any(w.startswith("multi-unit: U1 ") for w in a["warnings"])
    assert not any(w.startswith("multi-unit:") for w in b["warnings"])
    text_a = (tmp_path / "a" / "dual.kicad_sch").read_text()
    assert text_a == (tmp_path / "b" / "dual.kicad_sch").read_text()
    assert (tmp_path / "a" / "dual.kicad_pcb").read_text() == \
        (tmp_path / "b" / "dual.kicad_pcb").read_text()


def test_a_placement_plan_says_which_part_it_expanded(tmp_path):
    """#1353: ``plan_project_placement`` expanded the part as the build does and kept quiet."""
    from silkrein.authoring.authoring.placement_plan_project import plan_project_placement

    def plan(spec: dict) -> list[str]:
        out = plan_project_placement(spec, tmp_path, project_name="x", write=True,
                                     schematic=False)
        wrote = json.loads((tmp_path / "x.placement.json").read_text())
        assert wrote["build_warnings"] == out["build_warnings"]
        return [w for w in out["build_warnings"] if w.startswith("multi-unit")]

    once = _dual()
    _new, said = expand_single_entry_multi_unit(once)
    assert plan(once) == said and len(said) == 1
    per_unit, _ = expand_single_entry_multi_unit(once)
    assert plan(per_unit) == []
