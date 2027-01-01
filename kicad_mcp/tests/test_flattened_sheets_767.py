"""#767 — a spec that names sheets on some parts and none on others builds as a hierarchy:
the parts with no sheet go on one generated sub-sheet.

What this file locks:

1. the rule (``seat_root_parts``): at least one named sheet and at least one part with
   none; the generated name is ``root`` unless a sheet or the project file has it. A flat
   spec and an all-named spec come back as the same object;
2. the plan: a mixed spec plans exactly as the same spec with the name written on the parts,
   the SR-2460 split gate and ``schematic=False`` included. A spec that also spreads one
   multi-unit part over two named sheets cannot be a hierarchy: it stays flat and says so;
3. ``build_project`` writes the sub-sheets, KiCad's netlist is the spec's, and ``warnings``
   names the generated sheet;
4. the committed DEV specs of ``experiments/hier_corpus_157`` (the shape the issue was
   found on) all plan as hierarchies. Only DEV specs are opened, by the names in
   ``split.json``;
5. ``schematic_to_spec``, ``check_spec`` and ``plan_spec`` say the same.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from silkrein.authoring.authoring.flattened_sheets import (
    mixed_sheet_warnings,
    seat_root_parts,
)
from silkrein.authoring.authoring.project_builder_options import _BuildOptions
from silkrein.authoring.authoring.project_builder_stages import _plan_sheets
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.authoring.authoring.spec_plan import plan_spec
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch_to_spec import root_sheet_warnings

from kicad_mcp.authoring import build_project

_REPO = Path(__file__).resolve().parents[2]
_HIER = _REPO / "experiments" / "hier_corpus_157"
_RAIL = Path(__file__).resolve().parent / "datasets" / "cross_sheet" / \
    "multi_sheet_power_rail.spec.json"       # three sheets, one part each

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@dataclass(frozen=True)
class _Part:
    ref: str
    sheet: str | None
    sheet_generated: bool = False


def _p(ref: str, sheet: str | None) -> _Part:
    return _Part(ref, sheet)


def _mixed() -> dict:
    """The three-sheet rail fixture with U1 left on the root: ``sheet`` removed."""
    spec = json.loads(_RAIL.read_text())
    spec["parts"][0].pop("sheet")
    return spec


def _flat() -> dict:
    spec = json.loads(_RAIL.read_text())
    for part in spec["parts"]:
        part.pop("sheet")
    return spec


def _flattened(warnings) -> list[str]:
    return [w for w in warnings if w.startswith("sheets flattened")]


def _rooted(spec: dict, name: str = "root") -> dict:
    """``spec`` with the name written by hand on every part that has none."""
    for part in spec["parts"]:
        if part.get("sheet") is None:
            part["sheet"] = name
    return spec


def _spread_unit() -> dict:
    """U2's units on two named sheets, R1 on none: no hierarchy can draw U2."""
    unit = {"ref": "U2", "value": "LM358", "footprint": "SOIC-8",
            "symbol": "Amplifier_Operational:LM358"}
    return {"parts": [{"ref": "R1", "value": "1k", "footprint": "R_0402"},
                      {**unit, "unit": 1, "sheet": "a"}, {**unit, "unit": 2, "sheet": "b"}],
            "nets": [{"name": "N1", "nodes": [["R1", "1"], ["U2", "1"]]},
                     {"name": "N2", "nodes": [["R1", "2"], ["U2", "7"]]}]}


def _plan(spec: dict, **opts):
    return _plan_sheets(_BuildOptions(**opts), parse_spec(spec, strict=False), None)


# -- 1. the rule --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Circuit:
    parts: list


def _seated(parts, **kw) -> list:
    return [p.sheet for p in seat_root_parts(_Circuit(parts), **kw).parts]


def test_parts_with_no_sheet_go_on_one_generated_sheet():
    parts = [_p("R1", None), _p("U1", "io"), _p("U3", "cpu"), _p("R2", None)]
    assert _seated(parts) == ["root", "io", "cpu", "root"]


@pytest.mark.parametrize("parts", [
    [_p("R1", None), _p("R2", None)],                 # a flat spec
    [_p("R1", "a"), _p("R2", "b")],                   # every part named
    [_p("R1", "a"), _p("R2", "a")],                   # one authored sheet (SR-338)
    [],
])
def test_a_flat_or_fully_named_spec_is_untouched_and_silent(parts):
    circuit = _Circuit(parts)
    assert seat_root_parts(circuit) is circuit
    assert mixed_sheet_warnings(parts) == []


def test_the_generated_name_takes_no_file_that_is_already_named():
    """Sheets and the project are files in one directory, and some file systems ignore case."""
    assert _seated([_p("R1", None), _p("U1", "Root")]) == ["root_sheet", "Root"]
    assert _seated([_p("R1", None), _p("U1", "io")], project_name="root") == ["root_sheet", "io"]
    assert _seated([_p("R1", None), _p("U1", "root"), _p("U2", "root_sheet")])[0] == "root_sheet_2"


def test_the_warning_names_the_generated_sheet_counts_a_ref_once_and_cuts_a_long_list():
    parts = [_p("U1", None), _p("U1", None), _p("U2", "io")]
    (w,) = mixed_sheet_warnings(parts)
    assert w.startswith("sheets: 1 part(s) have no 'sheet' (U1) while others name 1 sheet(s) "
                        "(io), so they are drawn on a generated sub-sheet 'root'")
    many = [_p(f"R{i}", None) for i in range(1, 12)] + [_p("U1", "io")]
    (w,) = mixed_sheet_warnings(many)
    assert "11 part(s) have no 'sheet' (R1, R2, R3, R4, R5, R6, R7, R8, … (+3 more))" in w


# -- 2. the plan ----------------------------------------------------------------------------


def test_a_mixed_spec_plans_as_if_the_name_had_been_written():
    out, hierarchical, info = _plan(_mixed())
    assert hierarchical is True
    assert [p.sheet for p in out.parts] == ["root", "sheet_bb", "sheet_cc"]
    assert [p.ref for p in out.parts if p.sheet_generated] == ["U1"]            # #1335
    named = replace(out, parts=[replace(p, sheet_generated=False) for p in out.parts])
    assert (named, hierarchical, info) == _plan(_rooted(_mixed()))


def test_a_project_called_root_keeps_its_own_root_file():
    out, _, _ = _plan(_mixed(), project_name="root")
    assert out.parts[0].sheet == "root_sheet"


def test_a_part_spread_over_two_named_sheets_keeps_a_mixed_spec_flat_and_says_why():
    circuit = parse_spec(_spread_unit(), strict=False)
    _, hierarchical, _ = _plan(_spread_unit())
    assert hierarchical is False
    (w,) = _flattened(mixed_sheet_warnings(circuit.parts))
    assert "U2 spans ['a', 'b']" in w and "ONE flat sheet" in w


# -- 3. build_project ----------------------------------------------------------------------


@needs_cli
def test_build_project_draws_a_mixed_spec_as_a_hierarchy(tmp_path):
    r = build_project(_mixed(), tmp_path, project_name="p")
    assert r["ok"]
    assert [f.name for f in sorted(tmp_path.glob("*.kicad_sch"))] == [
        "p.kicad_sch", "root.kicad_sch", "sheet_bb.kicad_sch", "sheet_cc.kicad_sch"]
    assert r["netlist_partition"]["checked"] and r["netlist_partition"]["ok"]
    assert _flattened(r["warnings"]) == []
    (w,) = [w for w in r["warnings"] if w.startswith("sheets: ")]
    assert "(U1)" in w and "generated sub-sheet 'root'" in w


@needs_cli
def test_a_mixed_build_writes_what_the_hand_named_spec_writes(tmp_path):
    for spec, name in ((_mixed(), "mixed"), (_rooted(_mixed()), "named")):
        assert build_project(spec, tmp_path / name, project_name="p")["ok"]
    for f in (tmp_path / "named").glob("*.kicad_*"):
        if f.suffix in (".kicad_sch", ".kicad_pcb", ".kicad_pro"):
            assert (tmp_path / "mixed" / f.name).read_bytes() == f.read_bytes(), f.name


@needs_cli
def test_build_project_is_silent_on_a_flat_and_on_a_fully_named_spec(tmp_path):
    flat = build_project(_flat(), tmp_path / "flat", project_name="p")
    named = build_project(json.loads(_RAIL.read_text()), tmp_path / "named", project_name="p")
    assert flat["ok"] and named["ok"]
    for r in (flat, named):
        assert [w for w in r["warnings"] if w.startswith("sheets")] == []
    assert [f.name for f in (tmp_path / "flat").glob("*.kicad_sch")] == ["p.kicad_sch"]
    assert [f.name for f in sorted((tmp_path / "named").glob("*.kicad_sch"))] == [
        "p.kicad_sch", "sheet_aa.kicad_sch", "sheet_bb.kicad_sch", "sheet_cc.kicad_sch"]


def test_a_board_only_build_draws_no_sheet_and_does_not_warn(tmp_path):
    r = build_project(_mixed(), tmp_path, project_name="p", schematic=False)
    assert [w for w in r.get("warnings") or [] if w.startswith("sheets")] == []


# -- 4. the corpus the issue was found on (DEV only) ----------------------------------------


def _dev_specs() -> dict[str, Path]:
    dev = json.loads((_HIER / "split.json").read_text())["dev"]
    return {name: _HIER / "corpus" / name.replace("-", "_").lower() / "spec.json"
            for name in dev}


@pytest.mark.parametrize("name", sorted(_dev_specs()))
def test_every_dev_spec_of_hier_corpus_157_plans_as_a_hierarchy(name):
    """As committed each one leaves its root parts at ``sheet: null``."""
    spec = json.loads(_dev_specs()[name].read_text())
    named = {p["sheet"] for p in spec["parts"]} - {None}
    out, hierarchical, _ = _plan(spec, auto_split=False, extra_lib_symbols=spec["_lib_symbols"])
    assert hierarchical is True
    assert {p.sheet for p in out.parts} == named | {"root"}
    if name == "pic_programmer":
        assert len({p.ref for p in out.parts if p.sheet == "pic_sockets"}) == 7


# -- 5. schematic_to_spec -------------------------------------------------------------------


def test_schematic_to_spec_warns_when_root_parts_sit_beside_named_sheets():
    parts = [{"ref": "J1", "sheet": None}, {"ref": "U1", "sheet": "cpu"},
             {"ref": "U2", "sheet": "io"}]
    (w,) = root_sheet_warnings(parts)
    assert w.startswith("1 part(s) are drawn on the root sheet and carry `sheet: null` "
                        "beside 2 named sheet(s)")
    assert "generated sub-sheet" in w and "flat" not in w
    assert root_sheet_warnings([{"ref": "J1", "sheet": None}]) == []
    assert root_sheet_warnings(parts[1:]) == []


def test_check_spec_names_the_generated_sheet_or_the_part_that_keeps_it_flat():
    def finding(spec):
        (f,) = [f for f in check_spec(spec)["findings"]
                if f["rule"] == "sheets.mixed_sheet_assignment"]
        return f["message"]
    assert "generated sub-sheet 'root'" in finding(_mixed())
    assert "U2 spans ['a', 'b']" in finding(_spread_unit())


def test_plan_spec_writes_the_generated_name_on_the_parts():
    """The plan is a spec with a ``sheets`` block, and a block refuses a part with no sheet."""
    planned = plan_spec(_mixed())["spec"]
    assert [p["sheet"] for p in planned["parts"]] == ["root", "sheet_bb", "sheet_cc"]
    assert [s["name"] for s in planned["sheets"]] == ["root", "sheet_bb", "sheet_cc"]
    parse_spec(planned)
