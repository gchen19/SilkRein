"""#767 — a spec that names sheets on some parts and none on others is drawn as ONE flat
sheet; the build now says so.

What this file locks:

1. the warning's rule: at least one named sheet, at least one part with no sheet, and a
   flat plan. A flat spec and an all-named spec never warn;
2. the sheet plan of a mixed spec is unchanged (flat), so no existing output moves;
3. ``build_project`` carries the warning in ``warnings`` on the schematic build and
   writes one schematic file; the same spec with every part named builds its sub-sheets
   and does not warn;
4. the committed DEV specs of ``experiments/hier_corpus_157`` (the shape the issue was
   found on) all get the warning; pic_programmer's names its 7-part ``pic_sockets``.
   Only DEV specs are opened, by the names in ``split.json``.
5. ``schematic_to_spec`` says the same at the source.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring.authored_split_gate import authored_sheet_of
from silkrein.authoring.authoring.flattened_sheets import flattened_sheet_warnings
from silkrein.authoring.authoring.project_builder_options import _BuildOptions
from silkrein.authoring.authoring.project_builder_stages import (
    _plan_sheets,
    _unify_multi_unit_atoms,
)
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch_to_spec import root_sheet_warnings

from kicad_mcp.authoring import build_project

_REPO = Path(__file__).resolve().parents[2]
_HIER = _REPO / "experiments" / "hier_corpus_157"
_RAIL = Path(__file__).resolve().parent / "datasets" / "cross_sheet" / \
    "multi_sheet_power_rail.spec.json"       # three sheets, one part each

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _p(ref: str, sheet: str | None) -> SimpleNamespace:
    return SimpleNamespace(ref=ref, sheet=sheet)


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


# -- 1. the rule --------------------------------------------------------------------------


def test_named_sheets_plus_unnamed_parts_on_a_flat_plan_warn_once():
    parts = [_p("R1", None), _p("U1", "io"), _p("U2", "io"), _p("U3", "cpu"), _p("R2", None)]
    (w,) = flattened_sheet_warnings(parts, hierarchical=False)
    assert w.startswith("sheets flattened (#767): the spec names 2 sheet(s) (cpu, io) "
                        "on 3 part(s), but 2 part(s) have no 'sheet' (R1, R2).")
    assert "ONE flat sheet" in w and "set 'sheet' on those parts" in w


@pytest.mark.parametrize("parts", [
    [_p("R1", None), _p("R2", None)],                 # a flat spec
    [_p("R1", "a"), _p("R2", "b")],                   # every part named
    [_p("R1", "a"), _p("R2", "a")],                   # one authored sheet (SR-338)
    [],
])
def test_a_flat_or_fully_named_spec_never_warns(parts):
    assert flattened_sheet_warnings(parts, hierarchical=False) == []


def test_a_hierarchical_plan_never_warns():
    """The planner can still page the unnamed parts into named sheets; then nothing was
    flattened."""
    assert flattened_sheet_warnings([_p("R1", None), _p("U1", "io")], hierarchical=True) == []


def test_a_multi_unit_ref_is_counted_once_and_long_lists_are_cut():
    parts = [_p("U1", None), _p("U1", None), _p("U2", "io")]
    (w,) = flattened_sheet_warnings(parts, hierarchical=False)
    assert "1 part(s) have no 'sheet' (U1)" in w
    many = [_p(f"R{i}", None) for i in range(1, 12)] + [_p("U1", "io")]
    (w,) = flattened_sheet_warnings(many, hierarchical=False)
    assert "11 part(s) have no 'sheet' (R1, R2, R3, R4, R5, R6, R7, R8, … (+3 more))" in w


# -- 2. the plan is unchanged ---------------------------------------------------------------


def test_a_mixed_spec_still_plans_flat_and_keeps_its_sheet_values():
    circuit = parse_spec(_mixed())
    out, hierarchical, _info = _plan_sheets(_BuildOptions(), circuit, None)
    assert hierarchical is False
    assert [p.sheet for p in out.parts] == [None, "sheet_bb", "sheet_cc"]
    assert authored_sheet_of(circuit.parts) is None      # not an authored partition


# -- 3. build_project ----------------------------------------------------------------------


@needs_cli
def test_build_project_warns_that_it_flattened_a_mixed_spec(tmp_path):
    r = build_project(_mixed(), tmp_path, project_name="p")
    assert r["ok"]
    assert [f.name for f in sorted(tmp_path.glob("*.kicad_sch"))] == ["p.kicad_sch"]
    (w,) = _flattened(r["warnings"])
    assert "names 2 sheet(s) (sheet_bb, sheet_cc) on 2 part(s)" in w
    assert "1 part(s) have no 'sheet' (U1)" in w


@needs_cli
def test_build_project_is_silent_on_a_flat_and_on_a_fully_named_spec(tmp_path):
    flat = build_project(_flat(), tmp_path / "flat", project_name="p")
    named = build_project(json.loads(_RAIL.read_text()), tmp_path / "named", project_name="p")
    assert flat["ok"] and named["ok"]
    assert _flattened(flat["warnings"]) == [] and _flattened(named["warnings"]) == []
    assert [f.name for f in sorted((tmp_path / "named").glob("*.kicad_sch"))] == [
        "p.kicad_sch", "sheet_aa.kicad_sch", "sheet_bb.kicad_sch", "sheet_cc.kicad_sch"]


def test_a_board_only_build_draws_no_sheet_and_does_not_warn(tmp_path):
    r = build_project(_mixed(), tmp_path, project_name="p", schematic=False)
    assert _flattened(r.get("warnings") or []) == []


# -- 4. the corpus the issue was found on (DEV only) ----------------------------------------


def _dev_specs() -> list[Path]:
    dev = json.loads((_HIER / "split.json").read_text())["dev"]
    return [_HIER / "corpus" / name.replace("-", "_").lower() / "spec.json" for name in dev]


def _authored_parts(spec: dict):
    return _unify_multi_unit_atoms(parse_spec(spec, strict=False))[0].parts


def test_every_dev_spec_of_hier_corpus_157_mixes_root_parts_with_named_sheets():
    """As committed, each DEV spec is the shape that is flattened: the warning fires for
    all four when the plan is flat."""
    specs = _dev_specs()
    assert len(specs) == 4
    for path in specs:
        parts = _authored_parts(json.loads(path.read_text()))
        assert len(flattened_sheet_warnings(parts, hierarchical=False)) == 1, path.parent.name


def test_pic_programmer_as_committed_is_told_its_pic_sockets_sheet_was_dropped():
    (path,) = [p for p in _dev_specs() if p.parent.name == "pic_programmer"]
    (w,) = flattened_sheet_warnings(_authored_parts(json.loads(path.read_text())),
                                    hierarchical=False)
    assert "names 1 sheet(s) (pic_sockets) on 7 part(s)" in w


# -- 5. schematic_to_spec -------------------------------------------------------------------


def test_schematic_to_spec_warns_when_root_parts_sit_beside_named_sheets():
    parts = [{"ref": "J1", "sheet": None}, {"ref": "U1", "sheet": "cpu"},
             {"ref": "U2", "sheet": "io"}]
    (w,) = root_sheet_warnings(parts)
    assert w.startswith("1 part(s) are drawn on the root sheet and carry `sheet: null` "
                        "beside 2 named sheet(s)")
    assert root_sheet_warnings([{"ref": "J1", "sheet": None}]) == []
    assert root_sheet_warnings(parts[1:]) == []
