"""#494 — a rebuild redraws the labels, glyphs and wires a user (or refine_region)
edited, and now says so.

``build_project``'s lock keeps a part's position only (``lockfile``'s contract);
everything drawn around the parts is derived again on every emit. That contract
stands. What was wrong is that the rebuild said nothing: an agent's
``refine_region`` fixes vanished after each value change and no field named them.

* build -> refine -> rebuild with a changed value: the refined glyphs are named in
  ``drawn_edits`` with the rotation the rebuild put back, and a warning says so.
* build -> refine -> rebuild of the SAME spec: an edited sheet is not the one
  the reuse record holds, so it is drawn again (``pinned``) and the refinement is
  named the same way; an untouched rebuild after that is ``kept`` and silent.
* the unit tests drive :mod:`drawn_edits` on a hand-written sheet: a moved label,
  a redrawn wire, a deleted junction, a sheet with no record, an untouched sheet.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from silkrein.schematic import schematic_refine as SR
from silkrein.schematic.authoring import drawn_edits as DE
from silkrein.schematic.authoring.lockfile import lock_path_for

from kicad_mcp.authoring import build_project

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_SPEC = (Path(__file__).parent / "datasets" / "hand_authored_references"
         / "signal_bus_crossing" / "spec.json")


def _glyph_rotations(sch: Path) -> dict:
    return {(it["name"], tuple(it["at"])): it["rotation"]
            for it in (DE.drawn_items(sch) or {}).values() if it["kind"] == "power_symbol"}


@pytest.fixture(scope="module")
def refined(tmp_path_factory):
    """One build, then ``refine_region`` over the whole sheet."""
    if not _SPEC.is_file():
        pytest.skip("hand_authored_references corpus not available")
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    spec = json.loads(_SPEC.read_text())
    out = tmp_path_factory.mktemp("p494")
    first = build_project(copy.deepcopy(spec), out, project_name="p",
                          sheet_layout="search")
    sch = out / "p.kicad_sch"
    emitted = _glyph_rotations(sch)
    rep = SR.refine_region(str(sch), -1000, -1000, 1000, 1000, apply=True)
    assert rep["ok"] and rep["n_moves"] > 0, "the fixture no longer gives refine a move"
    return spec, out, first, emitted, rep


@needs_kicad
def test_a_first_build_reports_nothing(refined):
    _spec, out, first, _emitted, _rep = refined
    assert "drawn_edits" not in first
    # The lock records what the sheet shipped with (the refine ran after the build).
    record = json.loads(lock_path_for(out / "p.kicad_sch").read_text())[DE.DRAWN_KEY]
    assert record and all(isinstance(d, str) for d in record)


def _assert_named(result: dict, moved: set, edited: dict, emitted: dict) -> None:
    dropped = result["drawn_edits"]["dropped"]
    assert [row["sheet"] for row in dropped] == ["p.kicad_sch"]
    items = dropped[0]["items"]
    assert {(it["name"], tuple(it["at"])) for it in items} == moved
    for it in items:
        key = (it["name"], tuple(it["at"]))
        assert it["kind"] == "power_symbol"
        assert it["rotation"] == edited[key]
        assert it["rebuilt"]["rotation"] == emitted[key]
    assert dropped[0]["restored"] == 0
    assert any(w.startswith("p.kicad_sch: this rebuild redrew") for w in result["warnings"])


@needs_kicad
def test_a_rebuild_names_the_refinement_it_redrew(refined):
    spec, out, _first, emitted, rep = refined
    sch = out / "p.kicad_sch"
    after_refine = _glyph_rotations(sch)
    moved = {k for k in after_refine if after_refine[k] != emitted.get(k)}
    assert len(moved) == rep["n_moves"]

    # The SAME spec: the edited sheet is not the recorded one, so it is not kept —
    # the recorded combo is drawn again and the refinement goes. Named.
    same = build_project(copy.deepcopy(spec), out, project_name="p",
                          sheet_layout="search")
    assert same["schematic_reuse"]["how"] == "pinned"
    assert _glyph_rotations(sch) == emitted, "the rebuild kept the refinement after all"
    _assert_named(same, moved, after_refine, emitted)

    # The record now names the redrawn sheet: an untouched rebuild reports nothing.
    again = build_project(copy.deepcopy(spec), out, project_name="p",
                          sheet_layout="search")
    assert again["schematic_reuse"]["how"] == "kept"
    assert "drawn_edits" not in again

    # The issue's case: refine again, then change a value.
    assert SR.refine_region(str(sch), -1000, -1000, 1000, 1000, apply=True)["n_moves"]
    spec2 = copy.deepcopy(spec)
    next(p for p in spec2["parts"] if p["ref"] == "R1")["value"] = "220"
    rebuilt = build_project(spec2, out, project_name="p",
                          sheet_layout="search")
    assert rebuilt["schematic_reuse"]["how"] == "searched"
    assert _glyph_rotations(sch) == emitted
    _assert_named(rebuilt, moved, after_refine, emitted)


# ---- unit: drawn_edits on a hand-written sheet ---------------------------------

_SHEET = """(kicad_sch (version 20250114) (generator "t")
  (symbol (lib_id "Device:R") (at 100 50 0) (property "Reference" "R1" (at 0 0 0)))
  (symbol (lib_id "power:GND") (at 100 60 0) (property "Reference" "#PWR01" (at 0 0 0)))
  (label "SDA" (at 90 50 0))
  (wire (pts (xy 90 50) (xy 100 50)))
  (junction (at 95 50))
)
"""


def _write(out: Path, text: str) -> Path:
    sch = out / "p.kicad_sch"
    sch.write_text(text)
    lock_path_for(sch).write_text(json.dumps({"version": 1, "parts": {}}) + "\n")
    return sch


def _record(sch: Path) -> None:
    DE.take(sch.parent).settle()        # what a build does once it has written the sheet


def test_unit_a_redrawn_sheet_names_each_edit(tmp_path):
    sch = _write(tmp_path, _SHEET)
    _record(sch)
    # The user turns the label, redraws the wire and deletes the junction ...
    sch.write_text(_SHEET.replace('(label "SDA" (at 90 50 0))', '(label "SDA" (at 90 50 180))')
                   .replace("(xy 90 50) (xy 100 50)", "(xy 90 50) (xy 90 45)")
                   .replace("(junction (at 95 50))", ""))
    snap = DE.take(tmp_path)
    # ... and the rebuild draws the sheet as it was.
    sch.write_text(_SHEET + "\n")
    dropped, unchecked = snap.settle()
    assert unchecked == []
    (row,) = dropped
    assert row["sheet"] == "p.kicad_sch"
    (label,) = row["items"]
    assert (label["kind"], label["name"], label["rotation"]) == ("label", "SDA", 180.0)
    assert label["rebuilt"]["rotation"] == 0.0
    assert row["wires"] == 1
    assert row["restored"] == 2          # the wire's old run and the junction, drawn again


def test_unit_parts_are_the_locks_not_reported(tmp_path):
    sch = _write(tmp_path, _SHEET)
    _record(sch)
    sch.write_text(_SHEET.replace('"Device:R") (at 100 50 0)', '"Device:R") (at 120 50 0)'))
    snap = DE.take(tmp_path)
    sch.write_text(_SHEET + "\n")
    assert snap.settle() == ([], [])


def test_unit_an_untouched_sheet_keeps_its_record(tmp_path):
    sch = _write(tmp_path, _SHEET)
    _record(sch)
    record = json.loads(lock_path_for(sch).read_text())[DE.DRAWN_KEY]
    edited = _SHEET.replace("(at 90 50 0))", "(at 90 50 90))")
    sch.write_text(edited)
    assert DE.take(tmp_path).settle() == ([], [])            # kept: nothing dropped
    assert json.loads(lock_path_for(sch).read_text())[DE.DRAWN_KEY] == record
    snap = DE.take(tmp_path)
    sch.write_text(_SHEET + "\n")
    dropped, _ = snap.settle()
    assert [it["name"] for it in dropped[0]["items"]] == ["SDA"]


def test_unit_a_lock_with_no_record_is_unchecked_not_clean(tmp_path):
    sch = _write(tmp_path, _SHEET)                            # a lock from an older build
    snap = DE.take(tmp_path)
    sch.write_text(_SHEET + "\n")
    assert snap.settle() == ([], ["p.kicad_sch"])
    assert DE.DRAWN_KEY in json.loads(lock_path_for(sch).read_text())   # now recorded


def test_unit_no_lock_no_record(tmp_path):
    sch = tmp_path / "p.kicad_sch"
    sch.write_text(_SHEET)                                    # preserve_edits=False
    assert DE.take(tmp_path).settle() == ([], [])
    assert not lock_path_for(sch).exists()
