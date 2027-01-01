"""SR-1889 — ``build_project(schematic=False)`` must not refuse a board for a
reason that only concerns the sheet.

The multi-unit emission gate (SR-968) exists because the SCHEMATIC would stack
congruent units and fuse nets. The board carries one footprint per ref however
the units are listed, so a board-only build (SR-1728) reports what the schematic
would have been refused for as a warning and builds the board.

SR-1862 already rewrites the commonest refusable spec — a dict that lists a
multi-unit IC once — into the per-unit form before the gate, so the issue's
literal repro builds on ``main``. Three shapes still reached a sheet-only
refusal with ``schematic=False``, and are pinned here (the second is refused nowhere
since #1303):

* a ``CircuitSpec`` input (nothing to rewrite — and a board-only build is the
  ONLY build that accepts one, SR-1729);
* a dict whose multi-unit part is some other part's bare ``decouples`` target
  (now rewritten like any other: the target means the supply pin);
* a multi-unit part whose units span sheets (``_plan_sheets``' SR-229-v1 limit,
  narrowed to the spanning ref by SR-2433).

Fixture: ``tests/datasets/board_only_1889/quad_opamp_single_entry.spec.json`` —
one ``Amplifier_Operational:MCP6004`` entry with nets on units 1–5 (the shape
of ``afe4ch`` in the SR-1792 A/B), cut down to 10 parts.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.project_builder_options import (
    _SHEET_ONLY_PREFIX,
    _BuildOptions,
    _sheet_only_gate_warnings,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

SPEC = json.loads((Path(__file__).parent / "datasets" / "board_only_1889"
                   / "quad_opamp_single_entry.spec.json").read_text())
_mcp_build_project = getattr(tools_authoring.build_project, "fn", tools_authoring.build_project)
_mcp_build_pcb = getattr(tools_authoring.build_pcb, "fn", tools_authoring.build_pcb)



def _stock_lib_present() -> bool:
    try:
        SymbolCatalog().ensure("Amplifier_Operational:MCP6004")
    except Exception:
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _stock_lib_present(),
    reason="KiCad Amplifier_Operational library not installed")


def _single() -> dict:
    return copy.deepcopy(SPEC)


def _per_unit() -> dict:
    """The same circuit in the SR-229 per-unit form."""
    spec = _single()
    u1, rest = spec["parts"][0], spec["parts"][1:]
    spec["parts"] = [{**u1, "unit": u} for u in (1, 2, 3, 4, 5)] + rest
    return spec


def _decoupled() -> dict:
    spec = _single()
    next(p for p in spec["parts"] if p["ref"] == "C1")["decouples"] = "U1"
    return spec


def _sheet_warnings(result: dict) -> list[str]:
    return [w for w in result["warnings"] if w.startswith(_SHEET_ONLY_PREFIX)]


def _bytes(out: Path) -> dict[str, bytes]:
    return {p.suffix: p.read_bytes() for p in sorted(out.glob("m.kicad_*"))}


# --- the three shapes that were refused ---------------------------------------

def test_a_circuit_spec_builds_board_only_and_says_the_sheet_would_be_refused(tmp_path):
    r = build_project(parse_spec(_single()), tmp_path / "a", project_name="m",
                      schematic=False)
    assert r["ok"] is True and r["schematic"] is False
    (w,) = _sheet_warnings(r)
    assert "U1 (Amplifier_Operational:MCP6004)" in w and "units [1, 2, 3, 4, 5]" in w
    assert "SR-968" not in w                                   # the gate's own reason, verbatim
    assert not list((tmp_path / "a").glob("*.kicad_sch"))


def test_that_board_is_byte_identical_to_the_per_unit_forms(tmp_path):
    """The gate was the only thing between the two spellings: same footprints,
    same pad nets, same project file."""
    build_project(parse_spec(_single()), tmp_path / "single", project_name="m",
                  schematic=False)
    r = build_project(_per_unit(), tmp_path / "per_unit", project_name="m",
                      schematic=False)
    assert _sheet_warnings(r) == []                      # nothing to refuse there
    a, b = _bytes(tmp_path / "single"), _bytes(tmp_path / "per_unit")
    assert sorted(a) == [".json", ".kicad_pcb", ".kicad_pro"]   # #251: the board record
    assert a == b


def test_a_decoupled_multi_unit_part_builds_board_only(tmp_path):
    spec = _decoupled()
    r = build_project(spec, tmp_path / "b", project_name="m", schematic=False)
    assert r["ok"] is True
    assert _sheet_warnings(r) == []                      # #1303: a full build draws it too
    assert r["placement"]["decouples_resolved"] == {"C1": "U1.4"}
    pcb = (tmp_path / "b" / "m.kicad_pcb").read_text()
    assert pcb.count('(property "Reference" "U1"') == 1  # one footprint per ref
    for net in ("IN1", "FB2", "OUT3", "OUT4", "+3V3", "GND"):
        assert f'"{net}")' in pcb


def test_multi_unit_on_a_multi_sheet_spec_builds_board_only(tmp_path):
    # SR-2433: units 1-3 on one sheet, 4-5 on the other — the shape the sheet
    # still refuses (a ref whose units all share a sheet builds since SR-2433).
    spec = _per_unit()
    for i, part in enumerate(spec["parts"]):
        part["sheet"] = "amp" if i < 3 else "bias"
    r = build_project(spec, tmp_path / "h", project_name="m", schematic=False)
    assert r["ok"] is True
    (w,) = _sheet_warnings(r)
    assert "multi-sheet" in w and "U1" in w
    assert w in r["auto_split"]["warnings"]
    flat = build_project(_per_unit(), tmp_path / "f", project_name="m", schematic=False)
    assert flat["ok"] is True
    assert (tmp_path / "h" / "m.kicad_pcb").read_bytes() == \
        (tmp_path / "f" / "m.kicad_pcb").read_bytes()


# --- a full build is unchanged -------------------------------------------------

def test_a_full_build_of_the_decoupled_spec_has_the_same_board(tmp_path):
    """#1303: it was refused; the bare target means the supply pin."""
    full = build_project(_decoupled(), tmp_path / "full", project_name="m", sheet_layout="search",
                         sch_gd_levers={"wire_net_names": True})     # one layout, no search
    assert full["ok"] is True and full["netlist_partition"]["ok"] is True
    build_project(_decoupled(), tmp_path / "board", project_name="m", schematic=False)
    assert (tmp_path / "full" / "m.kicad_pcb").read_bytes() == \
        (tmp_path / "board" / "m.kicad_pcb").read_bytes()


def test_a_full_build_of_a_multi_sheet_multi_unit_spec_is_still_refused(tmp_path):
    spec = _per_unit()
    for i, part in enumerate(spec["parts"]):
        part["sheet"] = "amp" if i < 3 else "bias"          # units span sheets (SR-2433)
    with pytest.raises(NotImplementedError, match="multi-sheet") as exc:
        build_project(spec, tmp_path, project_name="m")
    assert "U1 spans ['amp', 'bias']" in str(exc.value)


def test_the_warning_helper_is_inert_on_a_full_build_and_on_a_sound_spec():
    refusable = parse_spec(_single())
    assert _sheet_only_gate_warnings(_BuildOptions(engine="sch_gd"), refusable) == []
    (w,) = _sheet_only_gate_warnings(
        _BuildOptions(engine="sch_gd", schematic=False), refusable)
    assert w.startswith(_SHEET_ONLY_PREFIX)
    sound = parse_spec(_per_unit())
    assert _sheet_only_gate_warnings(
        _BuildOptions(engine="sch_gd", schematic=False), sound) == []


# --- the gates that protect the BOARD still fire board-only ---------------------

def test_an_unregistered_footprint_is_still_refused_board_only(tmp_path):
    from kicad_mcp.authoring.pcb_writer import UnregisteredFootprintError
    spec = _single()
    spec["parts"][1]["footprint"] = "NO_SUCH_FP_1889"
    with pytest.raises(UnregisteredFootprintError):
        build_project(spec, tmp_path, project_name="m", schematic=False)
    assert not list(tmp_path.glob("m.*"))


# --- the MCP seams --------------------------------------------------------------

def test_the_mcp_build_project_tool_builds_it_board_only(tmp_path):
    r = _mcp_build_project(_decoupled(), str(tmp_path / "mcp"), project_name="m",
                           schematic=False)
    assert r["ok"] is True and _sheet_warnings(r) == []


def test_the_mcp_build_pcb_tool_never_ran_the_sheet_gate(tmp_path):
    """``build_pcb`` has no schematic in its call path; pinned so it stays so."""
    r = _mcp_build_pcb(_decoupled(), str(tmp_path / "m.kicad_pcb"))
    assert Path(r["path"]).exists()
    assert Path(r["path"]).read_text().count('(property "Reference" "U1"') == 1
