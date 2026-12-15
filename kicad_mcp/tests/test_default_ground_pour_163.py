"""#163 — a 2-layer ``build_project`` pours its ground net on B.Cu by default.

Before, a 2-layer build emitted no zone unless ``generate_pours=True`` was
passed: the router drew GND as tracks and necked them to the board minimum,
on a board ``recommend_stackup`` described as "GND is a pour on B.Cu".

What is pinned here:

* the default pour is the SAME board ``generate_pours=True`` writes (one code
  path, byte-identical), and ``ground_pour`` on the result names net + layer;
* both opt-outs (``board.ground_pour: false``, ``generate_pours=False``) write
  the board the old default wrote, byte-identical to each other;
* a board with more layers is unchanged — no zone unless asked;
* a spec with no ground net is left alone with a reason, not an error;
* of several ground nets one is poured, the others are named in a warning;
* a spec with isolation domains is left alone;
* KiCad's DRC on the refilled default board has no error.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from silkroute.authoring.authoring import ground_pour_default as gpd

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec import parse_board_spec
from kicad_mcp.authoring.pcb_writer import parse_spec

from .test_bga_escape_2550 import _stock

SPEC = Path(__file__).resolve().parent / "datasets" / "stackup_164" / "sensor_node.spec.json"
needs_stock = pytest.mark.skipif(
    not _stock(), reason="KiCad stock libraries / kicad-cli not installed")


def _spec(**board) -> dict:
    spec = json.loads(SPEC.read_text())
    spec["board"].update(board)
    return spec


def _build(tmp_path: Path, tag: str, spec: dict, **kw) -> tuple[dict, str]:
    out = tmp_path / tag
    result = build_project(spec, out, project_name="b", schematic=False, **kw)
    return result, (out / "b.kicad_pcb").read_text()


def _split_ground(spec: dict, keep: int) -> dict:
    """``spec`` with its GND net cut in two: ``keep`` pads stay on GND, the rest
    move to AGND."""
    spec = copy.deepcopy(spec)
    gnd = next(n for n in spec["nets"] if n["name"] == "GND")
    gnd["nodes"], moved = gnd["nodes"][:keep], gnd["nodes"][keep:]
    spec["nets"].append({"name": "AGND", "nodes": moved})
    return spec


# --- the decision, no build ---------------------------------------------------

def _decide(spec: dict, generate_pours=None, iso=None) -> gpd.GroundPourDecision:
    return gpd.decide(generate_pours, parse_spec(spec), iso)


@needs_stock
def test_decision_table():
    two = _decide(_spec())
    assert (two.source, two.pour, two.net) == ("default", True, None)

    four = _decide(_spec(layers=4, fab_profile="jlcpcb_4layer"))
    assert (four.source, four.pour) == ("default", False)
    assert "4 copper layers" in four.reason

    assert _decide(_spec(ground_pour=False)).pour is False
    assert _decide(_spec(ground_pour=False)).source == "board.ground_pour"
    asked = _decide(_spec(layers=4, fab_profile="jlcpcb_4layer", ground_pour=True))
    assert (asked.source, asked.pour) == ("board.ground_pour", True)

    # the keyword wins over the spec, both ways
    assert _decide(_spec(ground_pour=False), generate_pours=True).pour is True
    assert _decide(_spec(ground_pour=True), generate_pours=False).pour is False
    assert _decide(_spec(), generate_pours=False).source == "generate_pours"


@needs_stock
def test_isolation_domains_are_left_alone():
    got = _decide(_spec(), iso={"checked": True})
    assert got.pour is False and "isolation" in got.reason
    # an unchecked topology (no domain tags) is the ordinary board
    assert _decide(_spec(), iso={"checked": False}).pour is True


@needs_stock
def test_dominant_ground_net_is_the_one_with_most_pads():
    # GND keeps 4 of its 15 pads and AGND gets 11: AGND is the one poured. Then
    # the other way round.
    agnd_major = _decide(_split_ground(_spec(), keep=4))
    assert (agnd_major.net, agnd_major.not_poured) == ("AGND", ("GND",))
    gnd_major = _decide(_split_ground(_spec(), keep=11))
    assert (gnd_major.net, gnd_major.not_poured) == ("GND", ("AGND",))


def test_board_ground_pour_must_be_a_bool():
    assert parse_board_spec({"layers": 2}).ground_pour is None
    assert parse_board_spec({"layers": 2, "ground_pour": False}).ground_pour is False
    assert parse_board_spec({"layers": 2, "ground_pour": True}).ground_pour is True
    with pytest.raises(ValueError, match=r"board\.ground_pour"):
        parse_board_spec({"layers": 2, "ground_pour": "no"})


# --- the board that is written ------------------------------------------------

@needs_stock
def test_default_is_the_generate_pours_board(tmp_path):
    default, default_pcb = _build(tmp_path, "default", _spec())
    asked, asked_pcb = _build(tmp_path, "asked", _spec(), generate_pours=True)
    assert default_pcb == asked_pcb
    assert gpd.zones_on_board(tmp_path / "default" / "b.kicad_pcb") == [("GND", "B.Cu")]

    block = default["ground_pour"]
    assert block["added"] is True
    assert (block["net"], block["layer"], block["source"]) == ("GND", "B.Cu", "default")
    assert "board.ground_pour: false" in block["opt_out"]
    assert "generate_pours=False" in block["opt_out"]
    assert asked["ground_pour"]["source"] == "generate_pours"
    assert "opt_out" not in asked["ground_pour"]
    assert not [w for w in default["warnings"] if "ground_pour" in w]


@needs_stock
def test_both_opt_outs_write_the_unpoured_board(tmp_path):
    by_spec, spec_pcb = _build(tmp_path, "spec", _spec(ground_pour=False))
    by_kw, kw_pcb = _build(tmp_path, "kw", _spec(), generate_pours=False)
    assert spec_pcb == kw_pcb
    assert "(zone" not in spec_pcb
    for result, source in ((by_spec, "board.ground_pour"), (by_kw, "generate_pours")):
        assert result["ground_pour"]["added"] is False
        assert result["ground_pour"]["source"] == source
        assert "net" not in result["ground_pour"]


@needs_stock
def test_four_layer_board_is_unchanged(tmp_path):
    four = _spec(layers=4, fab_profile="jlcpcb_4layer")
    default, default_pcb = _build(tmp_path, "default", four)
    _off, off_pcb = _build(tmp_path, "off", four, generate_pours=False)
    assert default_pcb == off_pcb
    assert "(zone" not in default_pcb
    assert default["ground_pour"]["added"] is False
    assert "2-layer" in default["ground_pour"]["reason"]

    asked, asked_pcb = _build(tmp_path, "asked", {**four, "board": {
        **four["board"], "ground_pour": True}})
    assert asked["ground_pour"]["added"] is True
    assert (asked["ground_pour"]["net"], asked["ground_pour"]["layer"]) == ("GND", "In1.Cu")
    assert asked_pcb != default_pcb


@needs_stock
def test_no_ground_net_is_a_note_not_an_error(tmp_path):
    spec = _spec()
    next(n for n in spec["nets"] if n["name"] == "GND")["name"] = "RTN"
    result, pcb = _build(tmp_path, "rtn", spec)
    assert result["ok"] is True
    assert "(zone" not in pcb
    assert result["ground_pour"]["added"] is False
    assert "no ground net" in result["ground_pour"]["reason"]
    assert not [w for w in result["warnings"] if "ground_pour" in w]


@needs_stock
def test_two_ground_nets_pour_one_and_name_the_other(tmp_path):
    result, _pcb = _build(tmp_path, "two", _split_ground(_spec(), keep=11))
    assert gpd.zones_on_board(tmp_path / "two" / "b.kicad_pcb") == [("GND", "B.Cu")]
    block = result["ground_pour"]
    assert (block["added"], block["net"], block["layer"]) == (True, "GND", "B.Cu")
    assert block["not_poured"] == ["AGND"]
    said = [w for w in result["warnings"] if w.startswith("ground_pour:")]
    assert len(said) == 1 and "AGND" in said[0] and "left to the router" in said[0]


@needs_stock
def test_full_build_reports_the_pour_too(tmp_path):
    """The schematic path ends in the same board tail: same block, same zone."""
    out = tmp_path / "full"
    result = build_project(_spec(), out, project_name="b")
    assert result["ground_pour"]["added"] is True
    assert (result["ground_pour"]["net"], result["ground_pour"]["layer"]) == ("GND", "B.Cu")
    assert gpd.zones_on_board(out / "b.kicad_pcb") == [("GND", "B.Cu")]


@needs_stock
def test_default_board_has_no_drc_error_after_a_refill(tmp_path):
    """KiCad's own verdict on the refilled, unrouted default board: the pour adds
    no error, and it joins the through-hole ground pads (fewer unconnected items
    than the unpoured board)."""
    from kicad_mcp.cli import KiCadCli

    def graded(tag, **kw):
        _build(tmp_path, tag, _spec(), **kw)
        pcb = tmp_path / tag / "b.kicad_pcb"
        cli = KiCadCli()
        cli.refill_zones(pcb)
        assert "(filled_polygon" in pcb.read_text() or tag == "off"
        report_path = tmp_path / tag / "drc.json"
        cli.drc(pcb, report_path=report_path, schematic_parity=False)
        report = json.loads(report_path.read_text())
        errors = [v for v in report["violations"] if v["severity"] == "error"]
        return errors, len(report["unconnected_items"])

    errors, unconnected = graded("default")
    off_errors, off_unconnected = graded("off", generate_pours=False)
    assert errors == [] and off_errors == []
    assert unconnected < off_unconnected
