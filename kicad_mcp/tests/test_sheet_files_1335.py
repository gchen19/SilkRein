"""#1335 — a hierarchy may not overwrite its own root page, and says when it replaces a flat sheet.

1. a sheet with the name of the project is refused before any file is written. It used to build
   with ``ok``: the root page was written over the sheet and two parts were gone;
2. a project drawn flat before and on sheets now still loses what was moved by hand on the flat
   sheet, and ``warnings`` names those parts, once;
3. the sheet made for the parts that name none (#767) is no block for ``group_by: "function"``.
"""
from __future__ import annotations

import shutil

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.schematic_edit import move_symbol

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _spec(*sheets: str | None, **extra) -> dict:
    parts = [{"ref": f"R{i}", "value": "10k", "footprint": "Resistor_SMD:R_0402_1005Metric",
              "symbol": "Device:R", **({"sheet": s} if s else {})}
             for i, s in enumerate(sheets, 1)]
    return {"parts": parts, **extra, "nets": [
        {"name": "VIN", "nodes": [["R1", "1"], ["R3", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"], ["R4", "2"]]},
        {"name": "SIG", "nodes": [["R3", "2"], ["R4", "1"]]}]}


@pytest.mark.parametrize("name", ["demo", "Demo"])
def test_a_sheet_named_as_the_project_is_refused_before_any_file(tmp_path, name):
    edited = tmp_path / "demo.kicad_pcb"             # a routed board no build recorded: a backup
    edited.write_text("(kicad_pcb (segment))\n")     # of it is the first file a build writes
    with pytest.raises(ValueError, match=rf"'{name}' \(R1, R2\) has the name of the project"):
        build_project(_spec(name, name, "amp", "amp"), tmp_path, project_name="demo")
    assert [p.name for p in tmp_path.iterdir()] == ["demo.kicad_pcb"]


def test_the_emitter_refuses_it_for_a_direct_caller(tmp_path):
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch.hierarchy import build_multi_sheet_project
    spec = _spec("demo", "demo", "amp", "amp")
    with pytest.raises(ValueError, match="has the name of the project"):
        build_multi_sheet_project(parse_spec(spec), tmp_path, project_name="demo",
                                  engine="sch_gd", spec_dict=spec)
    assert list(tmp_path.iterdir()) == []


def _replaced(result: dict) -> list[str]:
    return [w for w in result["warnings"] if "was one flat sheet" in w]


@needs_cli
def test_parts_moved_by_hand_on_the_old_flat_sheet_are_named_once(tmp_path):
    flat, sheets = _spec(None, None, None, None), _spec("a", "a", "b", "b")
    assert _replaced(build_project(flat, tmp_path, project_name="demo")) == []
    assert move_symbol(str(tmp_path / "demo.kicad_sch"), "R3", 25.4, 0)["ok"]
    assert _replaced(build_project(flat, tmp_path, project_name="demo")) == []   # kept: no loss
    (said,) = _replaced(build_project(sheets, tmp_path, project_name="demo"))
    assert said.startswith("demo.kicad_sch: ") and "1 part(s) placed by hand are lost: R3." in said
    assert _replaced(build_project(sheets, tmp_path, project_name="demo")) == []


@needs_cli
def test_a_flat_sheet_nobody_touched_is_replaced_without_a_word(tmp_path):
    from silkrein.authoring.authoring.flat_sheet_replaced import replaced_flat_sheet_warnings
    from silkrein.schematic.authoring.lockfile import lock_path_for
    sch = tmp_path / "demo.kicad_sch"
    assert replaced_flat_sheet_warnings(sch) == []                               # a first build
    build_project(_spec(None, None, None, None), tmp_path, project_name="demo")
    assert replaced_flat_sheet_warnings(sch) == []
    lock = lock_path_for(sch)                       # as an older version wrote it: no such mark
    lock.write_text(lock.read_text().replace('"sheet_layout"', '"was"'))
    (said,) = replaced_flat_sheet_warnings(sch)
    assert "does not say which parts were placed by hand" in said


def test_the_generated_sheet_is_no_declared_group():
    from silkrein.authoring.authoring.flattened_sheets import seat_root_parts
    from silkrein.layout.authoring.pcb.placer_function_groups import assign_groups
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    def declared(circuit) -> set[str]:
        how = assign_groups(circuit.parts, circuit.nets)[1]
        return {r for r, way in how.items() if way == "declared"}
    mixed = seat_root_parts(parse_spec(_spec("amp", "amp", None, None)))
    assert [p.sheet for p in mixed.parts] == ["amp", "amp", "root", "root"]
    assert declared(mixed) == {"R1", "R2"}
    assert declared(parse_spec(_spec("amp", "amp", "root", "root"))) == {"R1", "R2", "R3", "R4"}
