"""SR-1994 — a LOCKED part that leaves the requested outline is not ``legal``.

``score_board`` files a user-locked part off the board under its constraint
tier (``locked_off_board``) instead of ``off_board_parts``, and the legality
verdict read only the latter — so a board whose sidecar pins a 0603 ten
millimetres outside a 20 x 30 mm outline came back ``placement.legal: true``,
``off_board_parts: 0``, beside an ``outline_fit`` that said two pads were off
the board. Same shape as SR-1968: a physical fault hoisted into the constraint
tier was invisible to the physical verdict.

The verdict now lists every such part with what ``outline_fit`` says of it. One
with copper past the outline is counted, makes ``legal`` false and raises a
warning that the placer cannot move it; one that overhangs by its courtyard
only (a locked edge connector) is listed and stays legal.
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
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_CAP = "Capacitor_SMD:C_0603_1608Metric"   # pads at x = ±0.775, 0.9 wide; courtyard ±1.48
_SIZE = (20, 30)
_ON = {"C1": (10.0, 10.0), "C2": (10.0, 15.0)}
# C3, on a 20 mm wide board:
_OFF = (30.0, 10.0)          # wholly outside: both pad centres past the right edge
_OVER_EDGE = (19.0, 10.0)    # pad 2 crosses the edge, its centre (19.775) still inside
_OVERHANG = (18.6, 10.0)     # pads inside (to 19.825), drawn courtyard to 20.08
_INSIDE = (15.0, 10.0)


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _spec(size=_SIZE, polygon=None) -> dict:
    refs = ("C1", "C2", "C3")
    spec = {
        "board": {"layers": 2},
        "parts": [{"ref": r, "value": "100n", "footprint": _CAP} for r in refs],
        "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                 {"name": "B", "nodes": [[r, "2"] for r in refs]}],
    }
    if polygon is not None:
        spec["board"]["outline_polygon"] = polygon
    elif size is not None:
        spec["board"]["size_mm"] = list(size)
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    return spec


def _sidecar(pcb, c3, lock_others=True) -> None:
    poses = {**(_ON if lock_others else {}), "C3": c3}
    pcb.with_suffix(".constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": r, "x_mm": x, "y_mm": y, "lock": True} for r, (x, y) in poses.items()]}))


def _placed(tmp_path, c3, **kw) -> dict:
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, c3, kw.pop("lock_others", True))
    return build_pcb(_spec(**kw), pcb, place_board=True)


def _notes(board_score) -> dict:
    return {v["refs"][0]: v.get("finding")
            for v in board_score["violations"]["constraint_violations"]
            if v["kind"] == "locked_off_board"}


def test_a_locked_part_off_the_board_is_not_legal(tmp_path):
    p = _placed(tmp_path, _OFF)["placement"]
    # The score is untouched: the part stays in the constraint tier.
    assert p["board_score"]["summary"]["off_board_parts"] == 0
    assert p["board_score"]["summary"]["constraint_violations"] == 1
    assert p["legal"] is False
    assert p["off_board_parts"] == 1
    assert [(r["ref"], r["finding"], r["pads_off_board"])
            for r in p["locked_off_board_parts"]] == [("C3", "pad_off_board", ["1", "2"])]
    assert p["locked_off_board"] == {"total": 1, "pads_off_board": 1, "pads_over_edge": 0,
                                     "courtyard_only": 0}


def test_the_warning_names_the_part_and_says_the_placer_cannot_move_it(tmp_path):
    res = _placed(tmp_path, _OFF)
    warn = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert len(warn) == 1
    assert "C3" in warn[0] and "LOCKED" in warn[0] and "cannot move it" in warn[0]
    assert "C1" not in warn[0] and "C2" not in warn[0]


def test_the_verdict_and_outline_fit_say_the_same_thing_about_the_part(tmp_path):
    """Both reports come from one geometry check, so they cannot disagree on
    which pads are off the board or by how much."""
    for pose, finding, legal in ((_OFF, "pad_off_board", False),
                                 (_OVER_EDGE, "pad_over_edge", False),
                                 (_OVERHANG, "courtyard_over_edge", True)):
        d = tmp_path / finding
        d.mkdir()
        res = _placed(d, pose)
        row, = res["placement"]["locked_off_board_parts"]
        fit_row, = res["outline_fit"]["parts"]
        assert row["finding"] == fit_row["finding"] == finding
        assert {k: row[k] for k in row} == {k: fit_row[k] for k in row}
        assert res["placement"]["legal"] is legal and res["outline_ok"] is False
        assert _notes(res["placement"]["board_score"]) == {"C3": finding}


def test_a_locked_part_overhanging_by_its_courtyard_only_is_listed_but_legal(tmp_path):
    """How a locked edge connector sits: pads on the board, courtyard past it.
    ``outline_fit`` already calls that a warning ("expected for a connector")."""
    res = _placed(tmp_path, _OVERHANG)
    p = res["placement"]
    assert p["legal"] is True and p["off_board_parts"] == 0
    assert p["locked_off_board"] == {"total": 1, "pads_off_board": 0, "pads_over_edge": 0,
                                     "courtyard_only": 1}
    assert not any("PLACEMENT IS NOT LEGAL" in w for w in res["warnings"])
    assert any("courtyard past the requested outline" in w and "C3" in w
               for w in res["warnings"])
    assert res["ok"] is True and res["outline_fit"]["severity"] == "warning"


def test_a_locked_part_on_the_board_stays_legal(tmp_path):
    res = _placed(tmp_path, _INSIDE)
    p = res["placement"]
    assert p["legal"] is True and p["off_board_parts"] == 0
    assert p["locked_off_board_parts"] == [] and p["locked_off_board"]["total"] == 0
    assert not any("LEGAL" in w for w in res["warnings"])


def test_a_derived_outline_cannot_be_left(tmp_path):
    """With no requested size the outline is fitted round the parts — a locked
    part far from the rest stretches the board, it is not off it."""
    res = _placed(tmp_path, (60.0, 10.0), size=None)
    p = res["placement"]
    assert p["legal"] is True and p["off_board_parts"] == 0
    assert p["locked_off_board_parts"] == []
    assert "outline_fit" not in res


def test_one_locked_part_off_the_board_among_movable_ones(tmp_path):
    res = _placed(tmp_path, _OFF, lock_others=False)
    p = res["placement"]
    assert p["legal"] is False and p["off_board_parts"] == 1
    assert [r["ref"] for r in p["locked_off_board_parts"]] == ["C3"]


def test_a_locked_part_over_a_cut_in_of_a_polygon_outline_is_not_legal(tmp_path):
    """Inside the bbox of an L-shaped outline, outside the L: since #633 the
    score names the part too, and the verdict still counts it once."""
    poly = [[0, 0], [20, 0], [20, 15], [10, 15], [10, 30], [0, 30]]
    res = _placed(tmp_path, (15.0, 22.0), polygon=poly, lock_others=False)
    p = res["placement"]
    assert _notes(p["board_score"]) == {"C3": "pad_off_board"}
    assert p["board_score"]["summary"]["constraint_violations"] == 1
    row, = p["locked_off_board_parts"]
    assert (row["ref"], row["finding"], row["sides"]) == ("C3", "pad_off_board", {})
    assert p["legal"] is False and p["off_board_parts"] == 1
    assert row == {k: res["outline_fit"]["parts"][0][k] for k in row}
    assert any("PLACEMENT IS NOT LEGAL" in w and "cut-in" in w for w in res["warnings"])


def test_the_verdict_does_not_move_the_board(tmp_path):
    """Only the verdict changed: the locked part is written where the sidecar
    put it and the constraint tier still holds the note."""
    res = _placed(tmp_path, _OFF)
    p = res["placement"]
    assert p["board_score"]["lex_tuple"][:3] == [1, 0, 0]
    assert p["locked_anchors"]["C3"] == [30.0, 10.0]
    m = re.search(r'\(at ([-\d.]+) ([-\d.]+)[^)]*\)\s*(?:\(\w+[^\n]*\n\s*)*?'
                  r'\(property "Reference" "C3"', (tmp_path / "b.kicad_pcb").read_text())
    assert m and (float(m.group(1)), float(m.group(2))) == _OFF


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_kicad_drc_has_no_check_for_it(tmp_path):
    """Why the verdict has to come from here. A part wholly outside Edge.Cuts
    draws NO DRC violation; one straddling the edge draws only
    ``copper_edge_clearance`` — on the pad, not the footprint. Both are
    ``legal: False`` here."""
    seen = {}
    for name, pose in (("off", _OFF), ("over", _OVER_EDGE)):
        d = tmp_path / name
        d.mkdir()
        res = _placed(d, pose)
        rep = d / "drc.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                        "-o", str(rep), res["path"]], capture_output=True, check=False)
        seen[name] = sorted(v["type"] for v in json.loads(rep.read_text())["violations"])
        assert res["placement"]["legal"] is False
    assert seen["off"] == []
    assert seen["over"] == ["copper_edge_clearance"]


def test_mcp_place_board_seam(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, _OFF)
    res = _fn(tools_placement.place_board)(_spec(), str(pcb))
    assert res["legality"]["legal"] is False and res["legality"]["off_board_parts"] == 1
    assert [r["ref"] for r in res["legality"]["locked_off_board_parts"]] == ["C3"]
    assert _notes(res["board_score"]) == {"C3": "pad_off_board"}
    assert any("PLACEMENT IS NOT LEGAL" in w and "C3" in w for w in res["warnings"])


def test_mcp_build_project_seam(tmp_path):
    _sidecar(tmp_path / "p.kicad_pcb", _OFF)
    res = _fn(tools_authoring.build_project)(
        _spec(), str(tmp_path), "p", schematic=False, place_board=True)
    p = res["placement"]
    assert p["legal"] is False and p["off_board_parts"] == 1
    assert any("PLACEMENT IS NOT LEGAL" in w and "C3" in w for w in res["warnings"])
