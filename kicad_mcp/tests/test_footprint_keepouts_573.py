"""#573: keep-out areas, height limits and holes of a datasheet reach the footprint."""
from __future__ import annotations

import subprocess

import pytest
from silkroute.core import sexpr
from silkroute.parts.extraction import build_footprint_from_extraction
from silkroute.parts.extraction.models import (
    BallGrid,
    BodyDimensions,
    FootprintExtraction,
    Keepout,
    MechanicalHole,
    Pad,
)
from silkroute.parts.footprints.parse import parse_kicad_mod

SQUARE = [[4.0, -2.0], [8.0, -2.0], [8.0, 2.0], [4.0, 2.0]]


def _so8(count: int = 8, **more) -> FootprintExtraction:
    ys = [-1.905, -0.635, 0.635, 1.905]
    at = ([(-2.475, y) for y in ys] + [(2.475, y) for y in reversed(ys)])[:count]
    return FootprintExtraction(
        part_number="K573", package_family="SOIC-8", pin_count=8, pitch_mm=1.27,
        body_mm=BodyDimensions(width=3.9, length=4.9),
        pads=[Pad(number=str(i + 1), position_mm=list(xy), size_mm=[1.95, 0.6], shape="rect")
              for i, xy in enumerate(at)], **more)


def _build(tmp_path, e):
    return build_footprint_from_extraction(e, tmp_path / "k.pretty" / "k.kicad_mod",
                                           run_kicad_drc=False)


def _zones(path) -> list:
    return [n for n in sexpr.loads(path.read_text())
            if isinstance(n, list) and sexpr.tag_of(n) == "zone"]


def _rules(zone) -> dict[str, str]:
    return {str(r[0]): str(r[1]) for r in sexpr.first(zone, "keepout")[1:]}


def _corners(zone) -> list[tuple[float, float]]:
    points = sexpr.first(sexpr.first(zone, "polygon"), "pts")[1:]
    return [(float(p[1]), float(p[2])) for p in points]


def _bga(**more) -> FootprintExtraction:
    return FootprintExtraction(
        part_number="K573", package_family="BGA-9", pin_count=9,
        body_mm=BodyDimensions(width=3, length=3),
        ball_grid=BallGrid(rows="A-C", cols="1-3", pitch_mm=0.8, ball_diameter_mm=0.4), **more)


@pytest.mark.parametrize("make", [_so8, lambda **k: _so8(4, **k), _bga],
                         ids=["every pad", "one side", "ball grid"])
def test_a_keepout_is_a_rule_area_however_the_part_is_built(tmp_path, make):
    res = _build(tmp_path, make(keepouts=[Keepout(name="antenna", polygon_mm=SQUARE)]))
    assert res.ok, res.error
    (zone,) = _zones(res.path)
    assert str(sexpr.first(zone, "name")[1]) == "antenna"
    assert _corners(zone) == [tuple(p) for p in SQUARE]
    assert _rules(zone) == {"tracks": "not_allowed", "vias": "not_allowed", "pads": "not_allowed",
                            "copperpour": "not_allowed", "footprints": "allowed"}


def test_kicad_reads_the_area_and_keeps_it(tmp_path):
    from silkroute.core.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except FileNotFoundError:
        pytest.skip("kicad-cli not installed")
    res = _build(tmp_path, _so8(keepouts=[
        Keepout(name="slot", polygon_mm=SQUARE, layers=["F.Cu"], no_vias=False)]))
    done = subprocess.run([cli, "fp", "upgrade", "--force", str(res.path.parent)],
                          capture_output=True, text=True, timeout=60, check=False,
                          stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    assert res.path.read_text().startswith("(footprint")
    (zone,) = _zones(res.path)
    assert _corners(zone) == [tuple(p) for p in SQUARE]
    assert _rules(zone)["tracks"] == "not_allowed"
    assert _rules(zone)["vias"] == "allowed"
    assert "F.Cu" in {str(x) for x in (sexpr.first(zone, "layer") or sexpr.first(zone, "layers"))}


def test_a_keepout_over_own_pads_lets_them_be(tmp_path):
    around = [[-4, -3], [4, -3], [4, 3], [-4, 3]]
    res = _build(tmp_path, _so8(keepouts=[Keepout(name="under", polygon_mm=around)]))
    (zone,) = _zones(res.path)
    assert _rules(zone)["pads"] == "allowed"
    assert _rules(zone)["tracks"] == "not_allowed"
    assert any("own pads" in w for w in res.warnings)


def test_a_height_limit_is_drawn_and_said(tmp_path):
    res = _build(tmp_path, _so8(keepouts=[Keepout(
        name="lid", polygon_mm=SQUARE, no_tracks=False, no_vias=False, no_pads=False,
        no_copperpour=False, max_height_mm=1.2)]))
    assert res.ok, res.error
    assert _zones(res.path) == []                   # nothing KiCad could check
    text = res.path.read_text()
    assert "max height 1.2 mm" in text
    assert "Cmts.User" in text
    assert any("1.2 mm" in w and "Cmts.User" in w for w in res.warnings)


def test_the_areas_turn_with_the_pads(tmp_path):
    """The datasheet drew the part lying: pads and keep-out turn together."""
    e = _so8(keepouts=[Keepout(name="antenna", polygon_mm=SQUARE)],
             mechanical_holes=[MechanicalHole(position_mm=[5.0, 1.0], drill_mm=[1.0, 2.0])])
    lying = e.model_copy(deep=True)
    for p in lying.pads:                            # a quarter turn clockwise
        p.position_mm = [-p.position_mm[1], p.position_mm[0]]
        p.size_mm = p.size_mm[::-1]
    lying.keepouts[0].polygon_mm = [[-y, x] for x, y in SQUARE]
    lying.mechanical_holes[0].position_mm = [-1.0, 5.0]
    lying.mechanical_holes[0].drill_mm = [2.0, 1.0]
    res = _build(tmp_path, lying)
    assert res.ok, res.error
    assert "turned" in [i["kind"] for i in res.issues]
    assert _corners(_zones(res.path)[0]) == [tuple(p) for p in SQUARE]
    (hole,) = [p for p in parse_kicad_mod(res.path).pads if not p.number]
    assert (hole.position_mm, hole.drill_slot_mm) == ((5.0, 1.0), (1.0, 2.0))


def test_holes_plated_and_not(tmp_path):
    res = _build(tmp_path, _so8(mechanical_holes=[
        MechanicalHole(position_mm=[0, 5], drill_mm=[3.2]),
        MechanicalHole(position_mm=[0, -5], drill_mm=[1.0], plated=True, pad_size_mm=[2.0, 2.0],
                       number="MP")]))
    assert res.ok, res.error
    pads = {p.position_mm: p for p in parse_kicad_mod(res.path).pads}
    peg, ring = pads[(0.0, 5.0)], pads[(0.0, -5.0)]
    assert (peg.pad_type, peg.number, peg.drill_mm) == ("np_thru_hole", "", 3.2)
    assert (ring.pad_type, ring.number, ring.drill_mm, ring.size_mm) == (
        "thru_hole", "MP", 1.0, (2.0, 2.0))


def test_a_plated_hole_without_a_ring_is_refused(tmp_path):
    res = _build(tmp_path, _so8(mechanical_holes=[MechanicalHole(
        position_mm=[0, 5], drill_mm=[2.0], plated=True, pad_size_mm=[2.0, 2.0])]))
    assert not res.ok
    assert "ring" in res.error
