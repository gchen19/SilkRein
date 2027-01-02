"""SR-1968 — a real courtyard overlap between two LOCKED parts is not ``legal``.

``score_board`` files an overlap between two user-locked parts under its
constraint tier (``locked_overlap``) instead of ``courtyard_overlaps``, and the
legality verdict read only the latter — so a board whose constraints pin two
0603s 1.40 mm apart (courtyard 1.46 mm; KiCad DRC: ``courtyards_overlap``) came
back ``placement.legal: true``, ``courtyard_overlaps: 0``, no warning. The
tier also compares the placer's spacing envelopes (courtyard + 0.25 mm a side),
so on the board this was found on 24 of its 25 notes were margins touching.

The verdict now judges those pairs the way KiCad does and labels each note.

SR-2828: the stock 0603's envelope is now its drawn courtyard (it was that + 0.275
mm a side — the clearance counted twice), so stock 0603s have no margin left to
touch. The poses below are on a 0603 whose drawn courtyard hugs its pads
(:mod:`tests._tight_courtyard_footprint`: courtyard 2.65 x 1.15, envelope
2.95 x 1.45), which keeps the margin these verdicts are about.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

import kicad_mcp.tools.authoring as tools_authoring
import kicad_mcp.tools.placement as tools_placement
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.outline_fit import (
    placement_legality,
    unjudged_courtyard_pairs,
)
from kicad_mcp.authoring.pcb.placer_types import CASCADE
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._pads_only_footprint import pads_only_library_0603
from tests._tight_courtyard_footprint import (
    TIGHT_0603_KEY,
    library_footprint,
    tight_courtyard_library_0603,
)

_CAP = TIGHT_0603_KEY                          # drawn courtyard 2.65 x 1.15 mm
# C1/C2 at 1.10 mm pitch: the drawn courtyards overlap 0.05 mm (KiCad error).
# C2/C3 at 1.30 mm pitch: 0.15 mm apart — only the 0.15 mm margins overlap.
_POSES = {"C1": (10.0, 10.0), "C2": (10.0, 11.1), "C3": (10.0, 12.4), "C4": (10.0, 20.0)}


@pytest.fixture(scope="module", autouse=True)
def _tight_footprint(tmp_path_factory):
    with tight_courtyard_library_0603(tmp_path_factory.mktemp("tight_1968")):
        yield


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _spec(poses=None, size=(20, 30), cap=_CAP) -> dict:
    poses = _POSES if poses is None else poses
    spec = {
        "board": {"layers": 2},
        "parts": [{"ref": r, "value": "100n", "footprint": cap} for r in poses],
        "nets": [{"name": "A", "nodes": [[r, "1"] for r in poses]},
                 {"name": "B", "nodes": [[r, "2"] for r in poses]}],
    }
    if size is not None:
        spec["board"]["size_mm"] = list(size)
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    return spec


def _sidecar(pcb, poses=None, rot=None) -> None:
    poses = _POSES if poses is None else poses
    entries = [{"ref": r, "x_mm": x, "y_mm": y, "lock": True,
                **({"rotation_deg": rot[r]} if rot and r in rot else {})}
               for r, (x, y) in poses.items()]
    pcb.with_suffix(".constraints.json").write_text(
        json.dumps({"version": 1, "fixed": entries}))


def _placed(tmp_path, **kw) -> dict:
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, kw.pop("poses", None), kw.pop("rot", None))
    placer = kw.pop("placer", None)
    return build_pcb(_spec(**kw), pcb, place_board=True, placer=placer)


def _notes(board_score) -> dict:
    return {"/".join(v["refs"]): v.get("kicad")
            for v in board_score["violations"]["constraint_violations"]
            if v["kind"] == "locked_overlap"}


def test_two_locked_parts_with_overlapping_courtyards_are_not_legal(tmp_path):
    p = _placed(tmp_path)["placement"]
    # The score is untouched: both pairs stay in the constraint tier.
    assert p["board_score"]["summary"]["courtyard_overlaps"] == 0
    assert p["board_score"]["summary"]["constraint_violations"] == 2
    assert p["legal"] is False
    assert p["courtyard_overlaps"] == 1
    assert p["locked_collisions"] == [{"refs": ["C1", "C2"], "kind": "courtyards_overlap"}]
    assert p["locked_overlaps"] == {"total": 2, "collisions": 1, "spacing_only": 1,
                                    "unjudged": 0}


def test_the_warning_names_the_pair(tmp_path):
    res = _placed(tmp_path)
    warn = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert len(warn) == 1 and "C1/C2" in warn[0] and "LOCKED" in warn[0]
    assert "C2/C3" not in warn[0]


def test_each_locked_overlap_note_says_what_kicad_makes_of_it(tmp_path):
    notes = _notes(_placed(tmp_path)["placement"]["board_score"])
    assert notes == {"C1/C2": "courtyards_overlap", "C2/C3": "spacing_only"}


def test_spacing_margins_touching_between_locked_parts_stay_legal(tmp_path):
    poses = {**_POSES, "C2": (10.0, 11.3)}        # 1.30 mm from C1 …
    poses["C3"] = (10.0, 12.6)                    # … and 1.30 mm from C3
    res = _placed(tmp_path, poses=poses)
    p = res["placement"]
    assert p["legal"] is True and p["courtyard_overlaps"] == 0
    assert p["locked_overlaps"] == {"total": 2, "collisions": 0, "spacing_only": 2,
                                    "unjudged": 0}
    assert p["locked_collisions"] == []
    assert not any("LEGAL" in w for w in res["warnings"])
    assert set(_notes(p["board_score"]).values()) == {"spacing_only"}


def test_locked_parts_with_shorted_pads_are_not_legal(tmp_path):
    # 0.8 mm apart along the pads' axis: C1 pad 2 lands on C2 pad 1 (nets B / A).
    poses = {"C1": (10.0, 10.0), "C2": (11.5, 10.0)}
    p = _placed(tmp_path, poses=poses)["placement"]
    assert p["legal"] is False
    assert [h["kind"] for h in p["locked_collisions"]] == ["pads_short"]


def test_a_courtyard_that_cannot_be_compared_is_not_called_legal(tmp_path):
    """A courtyard that closes no outline (one side is missing): this module
    cannot compare it, and "nothing found" must not read as "KiCad accepts it".
    (It was a 45° part until #1179; that one is compared now.)"""
    poses = {"C1": (10.0, 10.0), "C2": (10.0, 11.3)}
    sides = [f"(fp_line (start {a}) (end {b})" for a, b in (
        ("-1.325 -0.575", "1.325 -0.575"), ("1.325 -0.575", "1.325 0.575"),
        ("1.325 0.575", "-1.325 0.575"))]
    with library_footprint(tmp_path, "C_0603_open_courtyard", *sides) as cap:
        res = _placed(tmp_path, poses=poses, cap=cap, placer=CASCADE)
    p = res["placement"]
    assert p["locked_collisions"] == []
    assert p["locked_overlaps"]["unjudged"] == 1 and p["locked_unjudged"] == [["C1", "C2"]]
    assert p["legal"] is False
    assert any("NOT ESTABLISHED" in w and "C1/C2" in w for w in res["warnings"])
    assert _notes(p["board_score"]) == {"C1/C2": "unjudged"}


def _two_at_45(footprint: str):
    return parse_spec({
        "parts": [{"ref": "R1", "value": "1k", "footprint": footprint, "pcb_at_mm": [10, 10],
                   "rotation_deg": 45},
                  {"ref": "R2", "value": "1k", "footprint": footprint, "pcb_at_mm": [10, 12]}],
        "nets": []})


def test_a_pad_only_footprint_has_no_courtyard_to_leave_unjudged(tmp_path):
    """A library pass-through that draws no courtyard: nothing for KiCad to
    compare, so nothing is left unjudged."""
    with pads_only_library_0603(tmp_path) as key:
        c = _two_at_45(key)
        assert unjudged_courtyard_pairs(c.parts, [["R1", "R2"]]) == []


def test_a_catalog_footprint_at_45_degrees_is_unjudged():
    """SR-2085: the catalog ``"0603"`` carries a courtyard on the board. At 45°
    it is not an axis-aligned rectangle this module can compare, and KiCad
    does compare it — so the pair is unjudged, not silently clean."""
    c = _two_at_45("0603")
    assert unjudged_courtyard_pairs(c.parts, [["R1", "R2"]]) == [["R1", "R2"]]


def test_without_the_placed_parts_the_locked_pairs_are_not_judged(tmp_path):
    """The score alone cannot tell a collision from a margin — the keys are
    absent rather than zero."""
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb)
    from kicad_mcp.constraints import load_constraints
    pl = place_board(parse_spec(_spec()), constraints=load_constraints(
        pcb.with_suffix(".constraints.json")))
    info, warn = placement_legality(pl.score, outline_requested=True)
    assert info == {"legal": True, "courtyard_overlaps": 0, "off_board_parts": 0}
    assert warn == []


def test_the_locked_verdict_does_not_move_the_placement(tmp_path):
    """Only the verdict changed: the constraint tier still holds both pairs
    and every locked part is where the sidecar put it."""
    res = _placed(tmp_path)
    assert res["placement"]["board_score"]["lex_tuple"][:2] == [2, 0]
    text = (tmp_path / "b.kicad_pcb").read_text()
    for ref, (x, y) in _POSES.items():
        m = re.search(r'\(at ([-\d.]+) ([-\d.]+)[^)]*\)\s*(?:\(\w+[^\n]*\n\s*)*?'
                      r'\(property "Reference" "' + ref + '"', text)
        assert m and (float(m.group(1)), float(m.group(2))) == (x, y), ref


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_kicad_drc_agrees_pair_for_pair(tmp_path):
    res = _placed(tmp_path)
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), res["path"]], capture_output=True, check=False)
    drc = sorted(sorted(re.search(r"Footprint (\S+)", i["description"]).group(1)
                        for i in v["items"])
                 for v in json.loads(rep.read_text())["violations"]
                 if v["type"] == "courtyards_overlap")
    ours = sorted(sorted(h["refs"]) for h in res["placement"]["locked_collisions"])
    assert drc == ours == [["C1", "C2"]]


def test_mcp_place_board_seam(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb)
    res = _fn(tools_placement.place_board)(_spec(), str(pcb))
    assert res["legality"]["legal"] is False
    assert res["legality"]["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "courtyards_overlap"}]
    assert _notes(res["board_score"]) == {"C1/C2": "courtyards_overlap",
                                          "C2/C3": "spacing_only"}
    assert any("PLACEMENT IS NOT LEGAL" in w and "C1/C2" in w for w in res["warnings"])


def test_mcp_place_board_seam_without_a_requested_outline(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb)
    res = _fn(tools_placement.place_board)(_spec(size=None), str(pcb))
    assert res["legality"]["legal"] is False
    assert any("PLACEMENT IS NOT LEGAL" in w and "C1/C2" in w for w in res["warnings"])


def test_mcp_build_project_seam(tmp_path):
    _sidecar(tmp_path / "p.kicad_pcb")
    res = _fn(tools_authoring.build_project)(
        _spec(), str(tmp_path), "p", schematic=False, place_board=True)
    p = res["placement"]
    assert p["legal"] is False and p["courtyard_overlaps"] == 1
    assert any("PLACEMENT IS NOT LEGAL" in w and "C1/C2" in w for w in res["warnings"])
