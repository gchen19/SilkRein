"""SR-3357 — a ``preserve_edits=False`` build replaces the sheet; a lock an earlier build
left beside it must then describe the NEW sheet, or the next default build reads every
part as a hand edit, pins it there, and (on the buck toy, U1 turned and turned back)
refuses with 5 LETHAL wire-on-pin rakes.

The fix keeps the contract that ``preserve_edits=False`` creates no lock where there was
none; it refreshes one that is already there, as SR-3272 / SR-3311 re-stamp its top-level
fingerprint."""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.lockfile import extract_part_positions
from kicad_mcp.authoring.pcb.toys import RECIPE_BUCK, spec_buck
from kicad_mcp.authoring.project_builder import build_project


def _build(out, spec, **kw):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(spec, out_dir=out, project_name="t", place_board=True,
                             layout_recipes=[dict(RECIPE_BUCK)], **kw)


def _turned():
    spec = spec_buck()
    next(p for p in spec["parts"] if p["ref"] == "U1")["rotation_deg"] = 90
    return spec


def test_a_rebuild_after_a_preserve_edits_false_pose_change_is_not_refused(tmp_path):
    """The search engine's own contract: its sheet follows ``rotation_deg``."""
    r1 = _build(tmp_path, spec_buck(), sheet_layout="search")
    lock = Path(r1["files"]["lock"])
    r2 = _build(tmp_path, _turned(), preserve_edits=False, sheet_layout="search")
    # the lock now describes the sheet on disk, not the first build's
    entries = json.loads(lock.read_text())["parts"]
    on_disk = extract_part_positions(Path(r2["files"]["sch"]))
    assert entries["U1"]["rotation_deg"] == 90.0
    assert on_disk["U1"][1] == 90.0
    assert r2["files"]["lock"] == str(lock)                  # reported: it was rewritten

    r3 = _build(tmp_path, spec_buck(), sheet_layout="search")    # was EmitBlockRefusal
    assert r3["ok"]
    # U1's spec pose changed back, so the lock yields to the spec (SR-3278) — the
    # parts are re-solved, not pinned as "hand edits" of the second build's sheet
    assert r3["lock_yielded_to_spec"]["changed"] == ["U1"]
    assert r3["lock_yielded_to_spec"]["hand_edits_kept"] == []
    clean = _build(tmp_path / "clean", spec_buck(), sheet_layout="search")
    assert (Path(r3["files"]["sch"]).read_bytes()
            == Path(clean["files"]["sch"]).read_bytes())


def test_a_rule_drawn_sheet_replaced_under_preserve_edits_false_is_no_hand_edit(tmp_path):
    """The same sequence on a sheet of the rule layout (#366), with a part more in the second
    build: ``rotation_deg`` alone would leave that sheet as it was."""
    grown = _turned()
    grown["parts"].append({**next(p for p in grown["parts"] if p["ref"] == "C1"), "ref": "C9"})
    for net in grown["nets"]:
        net["nodes"] += [["C9", pad] for ref, pad in net["nodes"] if ref == "C1"]
    r1 = _build(tmp_path, spec_buck())
    lock = Path(r1["files"]["lock"])
    first = Path(r1["files"]["sch"]).read_bytes()
    r2 = _build(tmp_path, grown, preserve_edits=False)
    assert Path(r2["files"]["sch"]).read_bytes() != first
    entries = json.loads(lock.read_text())["parts"]
    on_disk = extract_part_positions(Path(r2["files"]["sch"]))
    assert {r: (tuple(e["at_mm"]), e["rotation_deg"]) for r, e in entries.items()} == on_disk
    r3 = _build(tmp_path, spec_buck())
    for r in (r1, r2, r3):
        assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert "hand_placed" not in r3["sheet_layout"] and r3["preserved_refs"] == []
    assert Path(r3["files"]["sch"]).read_bytes() == first


@pytest.mark.parametrize("sheet_layout", ["auto", "search"])
def test_preserve_edits_false_still_creates_no_lock(tmp_path, sheet_layout):
    r = _build(tmp_path, spec_buck(), preserve_edits=False, sheet_layout=sheet_layout)
    assert r["files"]["lock"] is None
    assert not (tmp_path / "t.kicad_mcp.lock.json").exists()
