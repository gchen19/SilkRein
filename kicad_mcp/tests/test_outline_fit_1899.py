"""SR-1899 — a requested outline is a constraint, and missing it is never silent.

``build_project(place_board=True)`` on the rp2040_min spec with
``board.size_mm = [64, 36]`` stacked all four connectors in one left-edge
column: 36 pads off the board, a header at y = 87.5 on a 36 mm board, Edge.Cuts
drawn at the requested size, ``ok: true``, no warning. KiCad DRC has no
footprint-outside-the-board check, so one ``copper_edge_clearance`` was the
whole signal.

Two halves, tested separately:

* honesty — ``outline_fit`` / ``outline_ok`` / ``ok`` / ``warnings`` on every
  seam (library ``build_pcb`` + ``build_project``, MCP ``build_pcb`` /
  ``build_project`` / ``place_board``), for a hand-positioned board too;
* behaviour — connectors go to the board's edges when one column does not fit,
  and the column is kept, byte for byte, when it does.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

import kicad_mcp.tools.authoring as tools_authoring
import kicad_mcp.tools.placement as tools_placement
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import connector_edges
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.outline_fit import check_outline_fit
from kicad_mcp.authoring.pcb.placer_types import CASCADE
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_RP2040 = Path(__file__).resolve().parent / "fixtures" / "placement_1899" / "rp2040_min.json"
_HDR20 = "Connector_PinHeader_2.54mm:PinHeader_1x20_P2.54mm_Vertical"


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _rp2040(size=None) -> dict:
    spec = json.loads(_RP2040.read_text())
    if size is not None:
        spec["board"]["size_mm"] = list(size)
    return spec


def _hand_placed(j1_at) -> dict:
    """Two parts with explicit board positions on a 20 x 20 mm board — no
    placer involved, so the check is exercised on its own."""
    return {
        "board": {"layers": 2, "size_mm": [20, 20]},
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603", "pcb_at_mm": [10, 10]},
            {"ref": "R2", "value": "1k", "footprint": "0603", "pcb_at_mm": list(j1_at)},
        ],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
    }


def _courtyards(circuit, placement):
    by = {p.ref: p for p in circuit.parts}
    return {r: geom.courtyard_rect_world(by[r], at=placement.positions[r],
                                         rot_deg=placement.rotations[r])
            for r in placement.positions}


# --- honesty: the check itself ----------------------------------------------

def test_a_pad_off_the_board_is_an_error_naming_the_ref_and_the_distance(tmp_path):
    res = build_pcb(_hand_placed((30, 10)), tmp_path / "b.kicad_pcb", place_board=False)
    fit = res["outline_fit"]
    assert res["ok"] is False and res["outline_ok"] is False
    assert fit["severity"] == "error" and fit["pads_off_board"] == 2
    assert fit["refs_pads_off_board"] == ["R2"]
    row = fit["parts"][0]
    assert row["ref"] == "R2" and row["finding"] == "pad_off_board"
    assert sorted(row["pads_off_board"]) == ["1", "2"]
    assert row["sides"]["right"] == pytest.approx(row["pad_overhang_mm"])
    assert 10.0 < row["pad_overhang_mm"] < 12.0          # x = 30 on a 20 mm board
    assert "R2" in res["reason"] and "20 x 20" in res["reason"]
    hits = [w for w in res["warnings"] if "OFF THE BOARD" in w]
    assert len(hits) == 1 and "R2" in hits[0] and "past the right edge" in hits[0]
    assert (tmp_path / "b.kicad_pcb").exists(), "the board is still written"


def test_a_pad_straddling_the_edge_is_reported_but_not_fatal(tmp_path):
    """A castellated / card-edge pad crosses the outline on purpose."""
    res = build_pcb(_hand_placed((19.0, 10)), tmp_path / "b.kicad_pcb", place_board=False)
    fit = res["outline_fit"]
    assert res["ok"] is True and res["outline_ok"] is False
    assert fit["severity"] == "warning"
    assert fit["pads_off_board"] == 0 and fit["pads_over_edge"] == 1
    assert fit["refs_pads_over_edge"] == ["R2"]
    assert any("cross the requested outline" in w for w in res["warnings"])


def test_a_courtyard_only_overhang_is_a_warning(tmp_path):
    spec = _hand_placed((18.6, 10))                 # pads end at 19.875, courtyard at 20.125
    res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=False)
    fit = res["outline_fit"]
    assert res["ok"] is True and res["outline_ok"] is False
    assert fit["refs_courtyard_over_edge"] == ["R2"] and fit["pads_over_edge"] == 0
    assert any("courtyard past the requested outline" in w for w in res["warnings"])


def test_everything_inside_reports_a_clean_checked_fit(tmp_path):
    res = build_pcb(_hand_placed((5, 5)), tmp_path / "b.kicad_pcb", place_board=False)
    assert res["ok"] is True and res["outline_ok"] is True
    assert res["outline_fit"]["checked"] and res["outline_fit"]["parts"] == []
    assert not any("OUTLINE" in w.upper() for w in res.get("warnings", []))


def test_no_requested_outline_means_no_outline_keys(tmp_path):
    """The derived outline contains every pad by construction; the result shape
    of a build that never asked for a size is unchanged."""
    spec = _hand_placed((30, 10))
    del spec["board"]["size_mm"]
    res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=False)
    assert res["ok"] is True
    assert "outline_fit" not in res and "outline_ok" not in res


def test_a_polygon_outline_is_checked_against_the_polygon(tmp_path):
    """An L-shaped board: a part in the notch is inside the bbox, off the board."""
    spec = _hand_placed((15, 15))
    del spec["board"]["size_mm"]
    spec["board"]["outline_polygon"] = [[0, 0], [20, 0], [20, 10], [10, 10],
                                        [10, 20], [0, 20]]
    res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=False)
    assert res["ok"] is False
    assert res["outline_fit"]["refs_pads_off_board"] == ["R2"]


def test_check_outline_fit_counts_a_multi_unit_part_once():
    circuit = parse_spec(_hand_placed((30, 10)))
    fit = check_outline_fit([*circuit.parts, circuit.parts[1]], (0, 0, 20, 20))
    assert [r["ref"] for r in fit["parts"]] == ["R2"] and fit["pads_off_board"] == 2


# --- honesty: the seams ------------------------------------------------------

def test_build_project_carries_the_verdict_to_the_top(tmp_path):
    res = build_project(_hand_placed((30, 10)), tmp_path / "p", project_name="p",
                        schematic=False, place_board=False)
    assert res["ok"] is False and res["outline_ok"] is False
    assert res["outline_fit"]["refs_pads_off_board"] == ["R2"]
    assert "R2" in res["reason"]
    assert any("OFF THE BOARD" in w for w in res["warnings"])


def test_mcp_build_pcb_seam(tmp_path):
    res = _fn(tools_authoring.build_pcb)(_hand_placed((30, 10)),
                                         str(tmp_path / "b.kicad_pcb"), place_board=False)
    assert res["ok"] is False and res["outline_fit"]["refs_pads_off_board"] == ["R2"]
    assert any("OFF THE BOARD" in w for w in res["warnings"])


def test_mcp_build_project_seam(tmp_path):
    res = _fn(tools_authoring.build_project)(
        _hand_placed((30, 10)), str(tmp_path / "p"), project_name="p", place_board=False)
    assert res["ok"] is False and res["outline_ok"] is False
    assert res["outline_fit"]["refs_pads_off_board"] == ["R2"]
    assert any("OFF THE BOARD" in w for w in res["warnings"])


def test_mcp_place_board_seam_reports_a_board_that_cannot_fit(tmp_path):
    """50 x 30 mm cannot hold a 51 mm header on any edge."""
    res = _fn(tools_placement.place_board)(_rp2040((50, 30)), str(tmp_path / "b.kicad_pcb"))
    assert res["ok"] is False and res["outline_ok"] is False
    assert res["outline_fit"]["pads_off_board"] >= 1
    assert "J3" in res["outline_fit"]["refs_pads_off_board"]
    assert any("OFF THE BOARD" in w for w in res["warnings"])
    assert res["board_score"]["summary"]["off_board_parts"] >= 1


def test_mcp_place_board_seam_on_a_board_that_fits(tmp_path):
    res = _fn(tools_placement.place_board)(_rp2040((64, 36)), str(tmp_path / "b.kicad_pcb"))
    assert res["ok"] is True and res["outline_ok"] is True
    assert res["outline_fit"]["parts"] == []


def test_parts_squeezed_into_an_outline_they_do_not_fit_are_not_reported_fine(tmp_path):
    """52 x 28 holds the connectors but not the interior: the legalizer keeps
    every part on the board, so the failure shows up as overlaps — and the
    outline verdict has to carry it. (60 x 30 until SR-2828: with an SMD
    pass-through sized by its drawn courtyard, not + 0.275 mm a side, the
    interior fits 56 x 30 DRC-clean.)"""
    res = build_project(_rp2040((52, 28)), tmp_path / "p", project_name="p",
                        schematic=False, place_board=True)
    assert res["outline_ok"] is False
    assert res["placement"]["legal"] is False
    assert res["placement"]["courtyard_overlaps"] >= 1
    assert res["outline_fit"]["placement_courtyard_overlaps"] >= 1
    hits = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert len(hits) == 1 and "do not fit the requested outline" in hits[0]


# --- behaviour: rp2040_min ---------------------------------------------------

def test_rp2040_min_fits_the_requested_64_by_36(tmp_path):
    res = build_project(_rp2040((64, 36)), tmp_path / "p", project_name="rp2040_min",
                        schematic=False, place_board=True, placer=CASCADE, generate_pours=True)
    fit = res["outline_fit"]
    assert res["ok"] is True and res["outline_ok"] is True, fit["parts"]
    assert fit["pads_off_board"] == 0 and fit["parts"] == []
    assert res["placement"]["legal"] is True
    arr = res["placement"]["connector_arrangement"]
    assert arr["mode"] == "edges" and arr["fits"] is True
    # the two long headers on the two long edges, the USB on a short one
    assert {arr["edges"]["J3"], arr["edges"]["J4"]} == {"top", "bottom"}
    assert arr["edges"]["J1"] in ("left", "right")
    assert not any("OFF THE BOARD" in w or "NOT LEGAL" in w for w in res["warnings"])


def test_rp2040_min_every_courtyard_is_inside_and_none_overlap():
    circuit = parse_spec(_rp2040((64, 36)))
    placed = place_board(circuit)
    assert placed.score.lex_tuple()[:3] == (0, 0, 0), placed.score.to_dict()["violations"]
    for ref, (x0, y0, x1, y1) in _courtyards(circuit, placed).items():
        assert x0 >= 0 and y0 >= 0 and x1 <= 64 and y1 <= 36, ref
    # a long header lies ALONG its edge
    by = {p.ref: p for p in circuit.parts}
    x0, y0, x1, y1 = geom.courtyard_rect_world(
        by["J3"], at=placed.positions["J3"], rot_deg=placed.rotations["J3"])
    assert (x1 - x0) > 40 and (y1 - y0) < 6


def test_rp2040_min_usb_mouth_faces_off_the_board():
    """The receptacle's pads are at its back; they must be the inboard side."""
    circuit = parse_spec(_rp2040((64, 36)))
    placed = place_board(circuit)
    j1 = next(p for p in circuit.parts if p.ref == "J1")
    edge = placed.report["connector_arrangement"]["edges"]["J1"]
    pads = geom.pad_world_positions(j1, at=placed.positions["J1"],
                                    rot_deg=placed.rotations["J1"])
    x0, _y0, x1, _y1 = geom.courtyard_rect_world(
        j1, at=placed.positions["J1"], rot_deg=placed.rotations["J1"])
    pad_x = sum(p[0] for p in pads.values()) / len(pads)
    mid = (x0 + x1) / 2
    assert (pad_x > mid) if edge == "left" else (pad_x < mid)


def test_rp2040_min_free_outline_is_not_one_long_column():
    circuit = parse_spec(_rp2040())
    placed = place_board(circuit)
    x0, y0, x1, y1 = placed.outline_bbox
    w, h = x1 - x0, y1 - y0
    assert max(w, h) < 75, (w, h)                 # was 47.6 x 137.2
    assert max(w, h) / min(w, h) < 1.5
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)
    arr = placed.report["connector_arrangement"]
    assert len(set(arr["edges"].values())) >= 3


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_rp2040_min_64_by_36_has_no_pre_routing_drc_error(tmp_path):
    res = build_project(_rp2040((64, 36)), tmp_path / "p", project_name="rp2040_min",
                        schematic=False, place_board=True, generate_pours=True)
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error",
                    "-o", str(rep), res["files"]["pcb"]], capture_output=True, check=False)
    kinds = Counter(v["type"] for v in json.loads(rep.read_text())["violations"])
    assert not kinds, kinds


# --- behaviour: when the column is kept, and when it is not ------------------

def _board(n_headers: int, size=None, pins: int = 20) -> dict:
    fp = _HDR20 if pins == 20 else "PinHeader_1x02"
    spec = {
        "board": {"layers": 2},
        "parts": [{"ref": "U1", "value": "X", "footprint": "SOT-23-5"},
                  {"ref": "C1", "value": "1u", "footprint": "0603"}]
                 + [{"ref": f"J{i + 1}", "value": "H", "footprint": fp,
                     "role": "connector"} for i in range(n_headers)],
        "nets": [{"name": "A", "nodes": [["U1", "1"], ["C1", "1"]]
                  + [[f"J{i + 1}", "1"] for i in range(n_headers)]},
                 {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"]]
                  + [[f"J{i + 1}", "2"] for i in range(n_headers)]}],
    }
    if size is not None:
        spec["board"]["size_mm"] = list(size)
    return spec


@pytest.mark.parametrize("spec", [
    _board(1),                        # one connector: nothing to distribute
    _board(2, pins=2),                # two small headers: the column is short
    _board(1, size=(30, 60)),         # outline requested, and the column fits it
    _board(2, pins=2, size=(30, 30)),
], ids=["one-header", "two-small", "fits-30x60", "two-small-30x30"])
def test_the_column_is_kept_when_it_is_not_the_problem(spec, monkeypatch):
    """Byte-identity guard: with the planner forced off the placement must not
    change, i.e. these boards never take the new path."""
    circuit = parse_spec(spec)
    new = place_board(circuit)
    assert "connector_arrangement" not in new.report
    import kicad_mcp.authoring.pcb.placer_cascade as pc
    monkeypatch.setattr(pc, "seat_connectors", lambda *a, **k: None)
    old = place_board(circuit)
    assert repr(sorted(new.positions.items())) == repr(sorted(old.positions.items()))
    assert new.rotations == old.rotations and new.outline_bbox == old.outline_bbox


def test_two_long_headers_with_a_free_outline_go_on_opposite_sides():
    circuit = parse_spec(_board(2))
    placed = place_board(circuit)
    x0, y0, x1, y1 = placed.outline_bbox
    assert max(x1 - x0, y1 - y0) < 60            # one column: ~105 mm
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)
    assert len(set(placed.report["connector_arrangement"]["edges"].values())) == 2


def test_a_long_header_is_turned_to_lie_along_an_edge_it_fits_on():
    """One 1x20 (51 mm) on a 60 x 20 mm board: it cannot stand on the left edge."""
    circuit = parse_spec(_board(1, size=(60, 20)))
    placed = place_board(circuit)
    assert placed.report["connector_arrangement"]["edges"]["J1"] in ("top", "bottom")
    assert placed.rotations["J1"] in (90.0, 270.0)
    assert placed.score.off_board_parts == []
    for ref, (x0, y0, x1, y1) in _courtyards(circuit, placed).items():
        assert x0 >= 0 and y0 >= 0 and x1 <= 60 and y1 <= 20, ref


def test_connectors_that_fit_nowhere_are_not_claimed_to_fit(tmp_path):
    """A 51 mm header on a 30 x 30 mm board fits on no edge."""
    spec = _board(1, size=(30, 30))
    placed = place_board(parse_spec(spec))
    assert placed.report["connector_arrangement"]["fits"] is False
    assert placed.score.off_board_parts
    res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=True)
    assert res["ok"] is False and "J1" in res["outline_fit"]["refs_pads_off_board"]


def test_the_force_directed_placer_is_at_least_reported(tmp_path):
    """``placement="global"`` keeps its own connector column (not changed here);
    whatever it does with a requested outline, the verdict is in the result."""
    res = build_pcb(_rp2040((64, 36)), tmp_path / "b.kicad_pcb", place_board=True,
                    placer=BoardPlacerConfig(global_place=True))
    assert "outline_fit" in res and res["outline_ok"] == res["outline_fit"]["ok"]
    if res["outline_fit"]["pads_off_board"]:
        assert res["ok"] is False


def test_facing_rotation_puts_a_symmetric_header_along_each_edge():
    hdr = next(p for p in parse_spec(_board(1)).parts if p.ref == "J1")
    assert connector_edges.facing_rotation(hdr, "left", 0.25) == 0.0
    assert connector_edges.facing_rotation(hdr, "right", 0.25) == 0.0
    assert connector_edges.facing_rotation(hdr, "top", 0.25) == 90.0
    assert connector_edges.facing_rotation(hdr, "bottom", 0.25) == 90.0
