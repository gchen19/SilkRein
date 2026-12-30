"""#1106: the openEMS export draws no pour that has no net, so such a pour cuts no
clearance, moves no port and is no outline fallback: it is reported once, as omitted.

No CSXCAD: the whole export runs into the recorder of the quick estimate."""
from __future__ import annotations

import re
import sys
import types
from pathlib import Path

import pytest
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems.export import export_to_csxcad

IFA = Path(__file__).parent / "fixtures" / "openems_2442" / "ble_ifa.kicad_pcb"
SAID = "pour(s) with no net not drawn"


def _pour(box, *, net='(net 0) (net_name "")', layer="F.Cu", clearance=0.5, fill=False,
          priority=0):
    x0, y0, x1, y1 = box
    ring = f"(pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))"
    saved = f'(filled_polygon (layer "{layer}") {ring})' if fill else ""
    return (f'(zone {net} (layer "{layer}") (priority {priority}) '
            f"(connect_pads (clearance {clearance})) (polygon {ring}) {saved})")


GND = '(net 2) (net_name "GND")'
GND_POUR = _pour((15, 2, 30, 10), net=GND, clearance=0.2)
TRACK = '(segment (start 19 6) (end 24 6) (width 0.3) (layer "F.Cu") (net 2))'
VIA = '(via (at 21 7) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))'
PAD = ('(footprint "t:P" (layer "F.Cu") (at 23 7) (property "Reference" "J1" (at 0 0) '
       '(layer "F.SilkS")) (pad "1" thru_hole circle (at 0 0) (size 1.2 1.2) (drill 0.6) '
       '(layers "*.Cu") (remove_unused_layers yes) (keep_end_layers no) (net 2 "GND")))')
OVER = (18, 4, 25, 8)                                   # over the track, the via and the pad


class _Csx(est._Recorder):
    def GetGrid(self):
        return types.SimpleNamespace(SetDeltaUnit=lambda _unit: None)


@pytest.fixture(autouse=True)
def _no_csxcad(monkeypatch):
    stub = types.ModuleType("CSXCAD")
    stub.ContinuousStructure = _Csx
    monkeypatch.setitem(sys.modules, "CSXCAD", stub)


def _board(tmp_path, *items, fills=True, outline=True):
    text = IFA.read_text().rstrip()
    if not fills:
        text = re.sub(r"\n\s*\(filled_polygon .*\)(?=\)\n)", "", text)
        assert "filled_polygon" not in text
    if not outline:
        text = text.replace('"Edge.Cuts"', '"Dwgs.User"')
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(text[:-1] + "\n".join(items) + "\n)\n")
    return pcb


def _model(pcb, **kw):
    """``(all that is drawn and reported but the omitted copper, that census, warnings)``."""
    m = export_to_csxcad(pcb, **{"draw_pads": True, **kw})
    omitted = m.summary.pop("omitted_copper")
    rest = [w for w in m.warnings if SAID not in w]
    return ((m.csx.prims, m.metal_edges_x, m.metal_edges_y, m.board_bbox_mm, m.summary, rest),
            omitted, m.warnings)


def test_no_slot_is_cut_in_the_ground_for_a_pour_that_is_not_drawn(tmp_path):
    base = [GND_POUR, TRACK]
    plain = _model(_board(tmp_path, *base, fills=False))[0]
    got, omitted, said = _model(_board(tmp_path, *base, _pour(OVER), fills=False))
    assert got[4]["track_carves"] == 0
    assert got == plain
    assert omitted == {"counts": {"unnetted_zone": 1}, "items": [
        {"kind": "unnetted_zone", "ref": None, "pad": None, "net": None, "layer": "F.Cu",
         "at": [21.5, 6.0]}]}
    assert sum(SAID in w for w in said) == 1


def test_a_pour_of_another_net_still_gets_its_slot(tmp_path):
    foreign = _pour(OVER, net='(net 1) (net_name "RF_ANT")')
    got = _model(_board(tmp_path, GND_POUR, TRACK, foreign, fills=False))[0]
    assert got[4]["track_carves"] == 1


def test_an_unfilled_pour_with_no_net_is_reported_once(tmp_path):
    plain = _model(IFA)[0]
    got, omitted, said = _model(_board(tmp_path, _pour(OVER)))
    assert got[4]["pour_geometry"]["mode"] == "fill"
    assert got[4]["pour_geometry"]["zones_outline_fallback"] == []
    assert not any("their OUTLINE" in w for w in said)
    assert [w for w in said if "F.Cu at (21.5, 6)" in w] == [f"1 copper {SAID}: F.Cu at (21.5, 6)"]
    assert omitted["counts"] == {"unnetted_zone": 1}
    assert got == plain


def test_an_unfilled_pour_on_a_net_is_still_an_outline_fallback(tmp_path):
    got, omitted, said = _model(_board(tmp_path, GND_POUR))
    assert got[4]["pour_geometry"]["zones_outline_fallback"] == [{"net_id": 2, "layers": ["F.Cu"]}]
    assert any("their OUTLINE" in w for w in said) and omitted["counts"] == {}


@pytest.mark.parametrize("kw", [
    {}, {"honor_copper_keepouts": True}, {"pour_geometry": "outline"},
    {"region_mm": (10, 0, 22, 12), "stitch_crop_nets": ["GND"]},
], ids=["auto", "keepouts", "outline", "crop"])
@pytest.mark.parametrize(("pour", "board"), [
    (_pour(OVER, priority=5), {"fills": False}),            # a via, a pad and a track in it
    (_pour(OVER, priority=5, fill=True), {"fills": False}),   # the one pour that is filled
    (_pour(OVER, priority=5, fill=True), {}),                 # the via would make it stale
    (_pour((0, 0, 28, 28), layer="B.Cu"), {"fills": False}),  # over the rule area as well
    (_pour((28, 4, 60, 8)), {"fills": False, "outline": False}),   # past the other copper
], ids=["unfilled", "only_fill", "filled", "b_cu", "beyond"])
def test_no_stage_reads_a_pour_with_no_net(tmp_path, pour, board, kw):
    """Vias, through-hole lands, keepouts, stitches, staleness and the substrate's box."""
    items = [GND_POUR, TRACK, VIA, PAD]
    plain = _model(_board(tmp_path, *items, **board), **kw)[0]
    assert bool(plain[4]["crop_stitch_vias"]) is ("region_mm" in kw)
    assert _model(_board(tmp_path, *items, pour, **board), **kw)[0] == plain


def test_a_port_is_not_moved_further_for_a_pour_with_no_net(tmp_path):
    from silkrein.em.openems.run_nets import auto_ports

    from tests.test_openems_tht_pads_659 import LINE, _pad
    from tests.test_openems_tht_pads_659 import _board as two_layers
    from tests.test_openems_tht_pads_659 import _pour as on_net

    def ports(*more):
        pcb = two_layers(tmp_path, _pad(), LINE, on_net("B.Cu"), *more)
        return auto_ports(pcb, "SIG", anchor="both")
    plain = ports()
    assert any("moved_from" in p for p in plain)
    assert ports(_pour((0, 0, 20, 12), layer="B.Cu", clearance=1.0)) == plain
