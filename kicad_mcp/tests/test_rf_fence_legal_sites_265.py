"""#265 — a fence via goes only where a via is legal, and an arc is not its chord.

``generate_rf_fence`` tested its ring with its own geometry: pads as circles of
half their longer side, a fixed 0.3 mm whatever the board's rules, no hole-to-hole,
the outline's bounding box. It now asks the ``SiteChecker`` the return-path stitch
uses. The oracle is KiCad's DRC after a refill, with a control: the site the old
check accepted IS an error there.
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import pytest
from silkroute.analysis.analysis.rf_rules import _region_of_nets
from silkroute.authoring.authoring.antenna_keepout import _entering_feeds
from silkroute.authoring.authoring.return_path_sites import SiteChecker
from silkroute.core.analysis.pdn_parse import _parse_pcb
from silkroute.core.sexpr import insert_before_final_paren
from silkroute.layout.authoring.pcb_writer import _emit_via
from silkroute.layout.authoring.recipes.route_grader import _min_same_layer_clearance

from kicad_mcp.authoring.rf_fence import generate_rf_fence
from tests.test_return_path_sites_243 import _board, _errors, _seg, _uuid, _via, _zone

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
# ring offset 0.5 mm: positions on x = 9.5 / 20.5 and y = 5.5 / 14.5, 2 mm apart at most
REGION = (10.0, 6.0, 20.0, 14.0)
FENCE = {"f_max_hz": 5e9, "region": REGION, "pitch_mm": 2.0, "dielectric_eps_r": 4.4}


def _pad_fp(x, y, w, h, rot, net=3, name="OTHER") -> str:
    """One rectangular F.Cu pad at ``(x, y)``, turned by ``rot``."""
    return (f'\t(footprint "t:P" (layer "F.Cu") (uuid "{_uuid()}") (at {x} {y} {rot}) '
            f'(property "Reference" "P1" (at 0 0) (layer "F.SilkS") (uuid "{_uuid()}")) '
            f'(pad "1" smd rect (at 0 0 {rot}) (size {w} {h}) (layers "F.Cu" "F.Mask") '
            f'(net {net} "{name}") (uuid "{_uuid()}")))')


def _arc(start, mid, end, layer, net, width=0.2) -> str:
    return (f'\t(arc (start {start[0]} {start[1]}) (mid {mid[0]} {mid[1]}) '
            f'(end {end[0]} {end[1]}) (width {width}) (layer "{layer}") (net {net}) '
            f'(uuid "{_uuid()}"))')


def _rules(pcb: Path, **over) -> None:
    pro = pcb.with_suffix(".kicad_pro")
    data = json.loads(pro.read_text())
    data["board"]["design_settings"]["rules"].update(over)
    pro.write_text(json.dumps(data))


def _fence(pcb: Path, **kw) -> dict:
    return generate_rf_fence(pcb, **{**FENCE, "verify": False, **kw})


def _at(sites) -> list[tuple[float, float]]:
    return [tuple(s["at"]) for s in sites]


def _why(res, at) -> str:
    return next(s["blocked_by"] for s in res["vias_skipped"] if tuple(s["at"]) == at)


# --- the acceptance fixture -------------------------------------------------------

def _crowded(path: Path) -> Path:
    """Three things beside the ring, none of which the old check held right: the
    corner of a pad at 45 degrees, a track 0.35 mm from the via copper under a
    0.5 mm rule, and a GND via at 0.2 mm hole to hole."""
    pcb = _board(path, [
        # corner of the 3.0 x 2.4 pad reaches 1.92 from its centre; the old circle 1.5
        _pad_fp(9.5 - 2.3, 7.5, 3.0, 2.4, 45),
        _seg((21.25, 11.5), (21.25, 14.5), "F.Cu", 3),
        _via(13.1667, 5.0, 2),
    ])
    _rules(pcb, min_clearance=0.5, min_hole_clearance=0.5, min_hole_to_hole=0.25)
    return pcb


def test_the_crowded_ring_skips_each_illegal_site_and_says_why(tmp_path):
    res = _fence(_crowded(tmp_path / "in.kicad_pcb"))
    assert res["ok"] and res["rules"]["min_clearance_mm"] == 0.5
    assert _why(res, (9.5, 7.3)).startswith("clearance: pad P1.1")
    assert _why(res, (20.5, 12.7)).startswith("clearance: track OTHER")
    assert _why(res, (13.1667, 5.5)).startswith("hole_to_hole: via GND")
    assert sum(res["skipped_by"].values()) == len(res["vias_skipped"]) >= 3
    assert any("skipped (" in w for w in res["warnings"])
    assert len(res["vias_added"]) >= 12


@needs_cli
def test_the_crowded_ring_adds_no_drc_error(tmp_path):
    pcb = _crowded(tmp_path / "in.kicad_pcb")
    res = _fence(pcb, verify=True)
    assert res["ok"] and res["via_net_check"]["checked"]
    assert res["via_net_check"]["emitted"] == len(res["vias_added"])
    before = _errors(pcb)
    assert not (extra := _errors(Path(res["pcb_out"])) - before), extra
    # the control: each site skipped above is an error if the via goes there anyway
    for at in ((9.5, 7.3), (20.5, 12.7), (13.1667, 5.5)):
        bad = tmp_path / "bad.kicad_pcb"
        bad.write_text(insert_before_final_paren(pcb.read_text(), [_emit_via(2, *at)]))
        shutil.copy(pcb.with_suffix(".kicad_pro"), bad.with_suffix(".kicad_pro"))
        assert _errors(bad) - before, at


# --- one property each ------------------------------------------------------------

def test_clearance_argument_raises_the_board_rule_and_never_lowers_it(tmp_path):
    pcb = _board(tmp_path / "b.kicad_pcb", [_seg((21.25, 4), (21.25, 16), "F.Cu", 3)])
    assert _fence(pcb)["vias_skipped"] == []                    # 0.35 mm gap, 0.15 rule
    assert _fence(pcb, clearance_mm=0.05)["rules"] == _fence(pcb)["rules"]
    wide = _fence(pcb, clearance_mm=0.4)
    assert wide["rules"]["min_clearance_mm"] == 0.4
    assert {x for x, _y in _at(wide["vias_skipped"])} == {20.5}


def test_a_notch_in_the_outline_is_outside_the_board(tmp_path):
    """The outline's bounding box holds the cut-out the ring runs through."""
    hole = ('\t(gr_rect (start 19 8) (end 22 12) (stroke (width 0.1) (type solid)) '
            f'(layer "Edge.Cuts") (uuid "{_uuid()}"))')
    res = _fence(_board(tmp_path / "b.kicad_pcb", [hole]))
    assert set(res["skipped_by"]) == {"edge"}
    assert all(not (19 < x < 22 and 8 < y < 12) for x, y in _at(res["vias_added"]))


def test_a_rule_area_and_a_foreign_fill_block_and_an_unfilled_pour_does_not(tmp_path):
    area = ('\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (name "KO") '
            f'(uuid "{_uuid()}") (hatch edge 0.5) (connect_pads (clearance 0)) '
            '(keepout (tracks allowed) (vias not_allowed) (pads allowed) '
            '(copperpour allowed) (footprints allowed)) '
            '(polygon (pts (xy 9 9) (xy 10 9) (xy 10 11) (xy 9 11))))')
    other = _zone("F.Cu", (19, 5, 22, 15), 3, "OTHER")
    fill = (other[:-1] + ' (filled_polygon (layer "F.Cu") (pts (xy 19 5) (xy 22 5) '
            '(xy 22 15) (xy 19 15))))')
    filled = _fence(_board(tmp_path / "f.kicad_pcb", [area, fill]))
    assert _why(filled, (9.5, 9.1)).startswith("keepout: KO")
    assert any(s["blocked_by"] == "clearance: zone OTHER on F.Cu"
               for s in filled["vias_skipped"])
    bare = _fence(_board(tmp_path / "u.kicad_pcb", [other]))
    assert bare["vias_skipped"] == []


def test_the_ring_stays_on_the_reference_pour(tmp_path):
    half = (("F.Cu", (1, 1, 29, 19)), ("B.Cu", (1, 1, 15, 19)))
    res = _fence(_board(tmp_path / "half.kicad_pcb", [], pours=half))
    assert all(x < 15 for x, _y in _at(res["vias_added"]))
    assert {s["blocked_by"].split(":")[0] for s in res["vias_skipped"]} == {"off_pour"}
    # poured on one layer, or on none yet: nothing to hold the ring to, and it says so
    one = _fence(_board(tmp_path / "one.kicad_pcb", [], pours=(("B.Cu", (1, 1, 29, 19)),)))
    assert one["vias_skipped"] == []
    assert any("poured on B.Cu only" in w for w in one["warnings"])
    none = _fence(_board(tmp_path / "none.kicad_pcb", [], pours=()))
    assert none["vias_skipped"] == []
    assert any("poured on no copper layer" in w for w in none["warnings"])


def test_a_second_run_adds_nothing_on_top_of_the_first(tmp_path):
    first = _fence(_board(tmp_path / "b.kicad_pcb", []))
    again = _fence(Path(first["pcb_out"]))
    assert first["vias_added"] and again["vias_added"] == []
    assert again["skipped_by"] == {"hole_to_hole": len(first["vias_added"])}


# --- arcs -------------------------------------------------------------------------

#: Ends on x = 24, bulging 3 mm to x = 21: the chord is far from the ring, the arc is not.
ARC = ((24.0, 7.0), (21.0, 10.0), (24.0, 13.0))


def test_an_arc_whose_bulge_comes_near_blocks_the_site(tmp_path):
    pcb = _board(tmp_path / "b.kicad_pcb", [_arc(*ARC, "F.Cu", 3)])
    checker = SiteChecker(pcb, "GND", via_size_mm=0.6, via_drill_mm=0.3)
    assert checker.check(20.5, 10.0, checker.order) == "clearance: track OTHER"
    assert checker.check(20.5, 7.0, checker.order) is None
    res = _fence(pcb, clearance_mm=0.3)
    assert res["skipped_by"] == {"clearance": len(res["vias_skipped"])}
    assert all(x == 20.5 and 8.5 < y < 11.5 for x, y in _at(res["vias_skipped"]))
    assert res["vias_skipped"]


def test_a_parsed_arc_keeps_its_ends_and_knows_its_bulge(tmp_path):
    pcb = _parse_pcb(_board(tmp_path / "b.kicad_pcb", [
        _arc(*ARC, "F.Cu", 3), _seg((5, 5), (6, 5), "F.Cu", 3)]))
    seg, arc = pcb["tracks"]
    assert seg.mid is None and seg.path() == [(5.0, 5.0), (6.0, 5.0)]
    assert (arc.start, arc.mid, arc.end) == ARC          # start/end: what PDN reads
    path = arc.path()
    assert len(path) > 10 and path[0] == ARC[0] and path[-1] == pytest.approx(ARC[2])
    assert min(x for x, _y in path) == pytest.approx(21.0, abs=0.01)
    assert all(math.dist(p, (24.0, 10.0)) == pytest.approx(3.0, abs=1e-6) for p in path)


def test_the_clearance_readers_measure_to_the_arc_not_its_chord(tmp_path):
    parsed = _parse_pcb(_board(tmp_path / "b.kicad_pcb", [
        _arc(*ARC, "F.Cu", 3), _seg((20, 5), (20, 15), "F.Cu", 1)]))
    by_net = {t.net_id: t for t in parsed["tracks"]}
    gap, _ = _min_same_layer_clearance([by_net[1]], [by_net[3]])
    assert gap == pytest.approx(1.0 - 0.2, abs=0.01)     # the chord read 3.8
    assert _region_of_nets(parsed, {3})[0] == pytest.approx(21.0, abs=0.01)
    assert _entering_feeds(parsed, (20.5, 9, 21.5, 11), ["F.Cu"], ["OTHER"]) == ["OTHER"]
    assert _entering_feeds(parsed, (22.5, 9.5, 23.5, 10.5), ["F.Cu"], ["OTHER"]) == []
