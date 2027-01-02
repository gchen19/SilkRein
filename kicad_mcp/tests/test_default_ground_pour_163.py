"""#163 — a 2-layer ``build_project`` pours its ground net on B.Cu by default.

Before, a 2-layer build emitted no zone unless ``generate_pours=True`` was
passed: the router drew GND as tracks and necked them to the board minimum,
on a board ``recommend_stackup`` described as "GND is a pour on B.Cu".

What is pinned here:

* the default pour is the board ``generate_pours=True, pour_thermal=False``
  writes (one code path, byte-identical), and ``ground_pour`` on the result
  names net, layer and pad connection;
* the default pour connects pads SOLID — and since #324 so does a pour that
  was asked for on a 2-layer board
  (``test_asked_ground_pour_solid_324.py``) — and ``pour_thermal`` given says
  it for either;
* a routed through-hole ground pad whose surrounding fill a track has cut off
  is ``starved_thermal`` on spokes and no error on the default board;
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
import math
import re
from pathlib import Path

import pytest
from silkrein.authoring.authoring import ground_pour_default as gpd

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
    asked, asked_pcb = _build(tmp_path, "asked", _spec(), generate_pours=True,
                              pour_thermal=False)
    assert default_pcb == asked_pcb
    assert gpd.zones_on_board(tmp_path / "default" / "b.kicad_pcb") == [("GND", "B.Cu")]

    block = default["ground_pour"]
    assert block["added"] is True
    assert (block["net"], block["layer"], block["source"]) == ("GND", "B.Cu", "default")
    assert block["pad_connection"] == "solid"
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
def test_a_ground_named_behind_its_block_is_poured_as_gnd_is(tmp_path):
    """#1353: the same board with its ground called ``PWR_GND`` had no pour and no Ground class."""
    spec = _spec()
    for net in spec["nets"]:
        net["name"] = "PWR_GND" if net["name"] == "GND" else net["name"]
    res, _text = _build(tmp_path, "pwr_gnd", spec)
    assert res["ground_pour"]["net"] == "PWR_GND"
    rules = json.loads(next((tmp_path / "pwr_gnd").rglob("*.kicad_pro")).read_text())
    assert {"netclass": "Ground", "pattern": "PWR_GND"} in rules["net_settings"][
        "netclass_patterns"]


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


# --- how pads join the pour -----------------------------------------------------

@needs_stock
def test_unset_pour_thermal_is_solid_on_a_two_layer_ground_pour():
    """``resolve`` leaves a plain bool behind: solid on a 2-layer board's ground
    pour (default, or asked for since #324), spokes otherwise, and a stated
    ``pour_thermal`` wins either way."""
    from silkrein.authoring.authoring.project_builder_options import _BuildOptions

    def thermal(spec, **kw):
        opts = _BuildOptions(**kw)
        return gpd.resolve(opts, parse_spec(spec))[0].pour_thermal

    assert _BuildOptions().pour_thermal is None
    assert thermal(_spec()) is False                                # default pour
    assert thermal(_spec(), pour_thermal=True) is True
    assert thermal(_spec(), generate_pours=True) is False           # asked for (#324)
    assert thermal(_spec(ground_pour=True)) is False
    assert thermal(_spec(), generate_pours=True, pour_thermal=True) is True
    assert thermal(_spec(), generate_pours=True, pour_thermal=False) is False
    assert thermal(_spec(), generate_pours=False) is True           # no pour: unchanged
    assert thermal(_spec(layers=4, fab_profile="jlcpcb_4layer")) is True


@needs_stock
def test_pad_connection_follows_who_asked(tmp_path):
    default, default_pcb = _build(tmp_path, "default", _spec())
    spokes, spokes_pcb = _build(tmp_path, "spokes", _spec(), pour_thermal=True)
    asked, asked_pcb = _build(tmp_path, "asked", _spec(), generate_pours=True)
    by_spec, by_spec_pcb = _build(tmp_path, "by_spec", _spec(ground_pour=True))

    assert "(connect_pads yes" in default_pcb and "(thermal_gap" not in default_pcb
    assert "(connect_pads yes" not in spokes_pcb and "(thermal_gap" in spokes_pcb
    # #324: a pour that was asked for is the default pour's board, not the
    # spoked one it was before
    assert asked_pcb == by_spec_pcb == default_pcb
    for result in (default, asked, by_spec):
        assert result["ground_pour"]["pad_connection"] == "solid"
    assert spokes["ground_pour"]["pad_connection"] == "thermal"


@needs_stock
def test_two_ground_default_pour_is_solid_too(tmp_path):
    result, pcb = _build(tmp_path, "two", _split_ground(_spec(), keep=11))
    assert result["ground_pour"]["pad_connection"] == "solid"
    assert "(connect_pads yes" in pcb
    kept, kept_pcb = _build(tmp_path, "kept", _split_ground(_spec(), keep=11),
                            pour_thermal=True)
    assert kept["ground_pour"]["pad_connection"] == "thermal"
    assert "(connect_pads yes" not in kept_pcb


def _through_hole_ground_pad(pcb_text: str) -> dict:
    """A through-hole GND pad at the END of a pin row whose one neighbour is on
    another net: its board position, the unit vector to that neighbour, the
    pitch, the neighbour's net and the unit vector ``inboard`` (across the
    row, toward the middle of the board)."""
    spots = [(float(m.group(1)), float(m.group(2))) for m in re.finditer(
        r"\n\t\(footprint (?:(?!\(at ).)*?\(at ([-\d.]+) ([-\d.]+)", pcb_text, re.DOTALL)]
    mid = (sum(x for x, _ in spots) / len(spots), sum(y for _, y in spots) / len(spots))
    for fp in pcb_text.split("\n\t(footprint ")[1:]:
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", fp)
        fx, fy, rot = float(at.group(1)), float(at.group(2)), float(at.group(3) or 0)
        pads = [(float(m.group(1)), float(m.group(2)), m.group(3)) for m in re.finditer(
            r'\(pad "[^"]+" thru_hole \w+\s*\(at ([-\d.]+) ([-\d.]+)[^)]*\)'
            r'(?:(?!\(pad ).)*?\(net \d+ "([^"]*)"\)', fp, re.DOTALL)]
        a = math.radians(-rot)
        for px, py, net in pads:
            near = [(qx, qy, qn) for qx, qy, qn in pads
                    if 0 < math.hypot(qx - px, qy - py) < 3.0]
            if net != "GND" or len(near) != 1 or near[0][2] in ("GND", ""):
                continue
            qx, qy, qn = near[0]
            pitch = math.hypot(qx - px, qy - py)
            ux, uy = (qx - px) / pitch, (qy - py) / pitch
            x = fx + px * math.cos(a) - py * math.sin(a)
            y = fy + px * math.sin(a) + py * math.cos(a)
            u = (ux * math.cos(a) - uy * math.sin(a), ux * math.sin(a) + uy * math.cos(a))
            side = 1.0 if (mid[0] - x) * -u[1] + (mid[1] - y) * u[0] >= 0 else -1.0
            return {"x": x, "y": y, "u": u, "pitch": pitch, "foreign_net": qn,
                    "inboard": (-u[1] * side, u[0] * side)}
    pytest.fail("the fixture board has no end-of-row through-hole GND pad")


def _fence_pad(pcb: Path, reach_mm: float = 2.5) -> dict:
    """Give a through-hole GND pad what a route gives a header pin on a board
    that is routed across its pour layer: a ground track of its own (F.Cu, from
    the pad to 2 mm past the loop), and a closed B.Cu track loop of a foreign
    net round it. The loop passes midway between the pad and its neighbour and
    reaches ``reach_mm`` on the other three sides, so the fill inside it
    touches that pad and nothing else."""
    text = pcb.read_text()
    pad = _through_hole_ground_pad(text)
    code = re.search(rf'\(net (\d+) "{re.escape(pad["foreign_net"])}"\)', text).group(1)
    ground = re.search(r'\(net (\d+) "GND"\)', text).group(1)
    ix, iy = pad["inboard"]
    (ux, uy), half = pad["u"], pad["pitch"] / 2
    vx, vy = -uy, ux
    corners = [(pad["x"] + du * ux + dv * vx, pad["y"] + du * uy + dv * vy)
               for du, dv in ((half, reach_mm), (half, -reach_mm),
                              (-reach_mm, -reach_mm), (-reach_mm, reach_mm))]
    segments = "".join(
        f'\t(segment (start {ax:.4f} {ay:.4f}) (end {bx:.4f} {by:.4f}) (width 0.2) '
        f'(layer "B.Cu") (net {code}) (uuid "00000000-0000-4000-8000-00000000016{i}"))\n'
        for i, ((ax, ay), (bx, by)) in enumerate(zip(corners, corners[1:] + corners[:1],
                                                     strict=True)))
    segments += (
        f'\t(segment (start {pad["x"]:.4f} {pad["y"]:.4f}) '
        f'(end {pad["x"] + (reach_mm + 2) * ix:.4f} {pad["y"] + (reach_mm + 2) * iy:.4f}) '
        f'(width 0.2) (layer "F.Cu") (net {ground}) '
        f'(uuid "00000000-0000-4000-8000-000000000170"))\n')
    pcb.write_text(text[:text.rstrip().rfind(")")] + segments + ")\n")
    return pad


def _starved_thermals(pcb: Path) -> list[dict]:
    from kicad_mcp.cli import KiCadCli
    cli = KiCadCli()
    cli.refill_zones(pcb)
    report_path = pcb.with_name("drc.json")
    cli.drc(pcb, report_path=report_path, schematic_parity=False)
    return [v for v in json.loads(report_path.read_text())["violations"]
            if v["type"] == "starved_thermal" and v["severity"] == "error"]


@needs_stock
def test_a_fenced_ground_pad_is_starved_on_spokes_and_not_on_the_default_pour(tmp_path):
    """The afe4ch failure without a router. A through-hole ground pad has its
    own ground track, and bottom-layer tracks cut the fill round it off from the
    rest of the pour. KiCad does not count spokes into fill that touches
    nothing but the pad, so on thermal spokes it is a ``starved_thermal`` error
    (the pad named). On the default pour's solid connection the same copper is
    no error."""
    _build(tmp_path, "spokes", _spec(), pour_thermal=True)
    pad = _fence_pad(tmp_path / "spokes" / "b.kicad_pcb")
    starved = _starved_thermals(tmp_path / "spokes" / "b.kicad_pcb")
    assert len(starved) == 1, starved
    assert "isolated island" in starved[0]["description"]
    named = [i["pos"] for i in starved[0]["items"] if "PTH pad" in i["description"]]
    assert named and math.hypot(named[0]["x"] - pad["x"], named[0]["y"] - pad["y"]) < 0.01

    _build(tmp_path, "default", _spec())
    _fence_pad(tmp_path / "default" / "b.kicad_pcb")
    assert _starved_thermals(tmp_path / "default" / "b.kicad_pcb") == []
