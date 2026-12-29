"""#860 — a verdict on part of a current path says which part it left out.

* ``check_ampacity``: a net that also runs in a pour is never passed on its tracks alone,
  and under ``loads`` the pour's neck is graded (by hand: 3 A through 0.3 mm of 1 oz
  outer copper is +122 C by the IPC-2221 fit).
* ``analyze_thermal``: a pad temperature under the junction limit is no verdict.
* ``design_review``: the currents given for the voltage drop also judge the copper.
* ``analyze_pdn``: the drop in the ground return is named, and counted once
  ``return_net`` is given.

The boards are small, with closed-form answers; nothing here needs KiCad.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from silkrein.core.analysis.pdn_constants import COPPER_RHO_OHM_M
from silkrein.server import design_review as dr
from silkrein.server import review_entry

from kicad_mcp.analysis.pdn import analyze_all_power_rails, analyze_pdn, check_ampacity
from kicad_mcp.analysis.thermal import analyze_thermal

BUCK = (Path(__file__).resolve().parents[2]
        / "evals/fixtures/planted_defects/buck_5v_2a/project")
#: two 26 x 20 mm sheets joined by a neck 4 mm long and 0.3 mm wide
NECK = [(2, 10), (28, 10), (28, 19.8), (32, 19.8), (32, 10), (58, 10),
        (58, 30), (32, 30), (32, 20.1), (28, 20.1), (28, 30), (2, 30)]
SHEET = [(2, 10), (58, 10), (58, 30), (2, 30)]
LOAD = {"source": {"ref": "J1", "pad": "1"},
        "sinks": [{"ref": "U1", "pad": "1", "current_a": 3.0}]}


def _by_hand_c(amps: float, width_mm: float) -> float:
    """IPC-2221, outer layer, 35 um: dT = (I / (0.048 A^0.725))^(1/0.44), A in mil^2."""
    area = width_mm / 0.0254 * 35 / 25.4
    return (amps / (0.048 * area ** 0.725)) ** (1 / 0.44)


def _pad(ref, x, *pads):
    body = "".join(f'(pad "{n}" smd rect (at 0 {y}) (size 1 1) (layers "F.Cu") '
                   f'(net {net} "{name}"))' for n, y, net, name in pads)
    return (f'(footprint "t:P" (layer "F.Cu") (at {x} 20) '
            f'(property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS")) {body})')


def _seg(x1, y1, x2, y2, width, net=1):
    return (f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {width}) '
            f'(layer "F.Cu") (net {net}))')


def _zone(poly, *, filled=True, extra=""):
    pts = " ".join(f"(xy {x} {y})" for x, y in poly)
    fill = f'(filled_polygon (layer "F.Cu") (pts {pts}))' if filled else ""
    return (f'(zone (net 1) (net_name "+5V") (layer "F.Cu") {extra} (connect_pads yes '
            f'(clearance 0.2)) (min_thickness 0.2) (fill yes) (polygon (pts {pts})) {fill})')


def _board(path: Path, *items) -> Path:
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) '
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) '
        '(net 0 "") (net 1 "+5V") (net 2 "GND")\n' + "\n".join(items) + "\n)\n")
    return path


def _rail(path: Path, *items) -> Path:
    return _board(path, _pad("J1", 5, ("1", 0, 1, "+5V")), _pad("U1", 55, ("1", 0, 1, "+5V")),
                  *items)


STUB = _seg(5, 20, 6, 20, 2)


# --- AN-06: the pour ----------------------------------------------------------------------

@pytest.mark.parametrize("include_vias", [True, False])
def test_a_pour_with_a_track_stub_is_not_passed_on_the_stub(tmp_path, include_vias):
    pcb = _rail(tmp_path / "b.kicad_pcb", _zone(NECK), STUB)
    got = check_ampacity(pcb, {"+5V": 3.0}, include_vias=include_vias)
    assert got["all_within_budget"] is None
    assert got["traces_within_budget"] is True
    assert got["nets"][0]["all_within_budget"] is None
    (row,) = got["not_checked"]
    assert row["net"] == "+5V"
    assert "pour on F.Cu" in row["why"]
    assert row["why"] in got["warnings"]


@pytest.mark.parametrize("extra", [(), (STUB,)], ids=["pour only", "pour and stub"])
def test_the_neck_is_found_under_loads_at_the_rise_worked_by_hand(tmp_path, extra):
    pcb = _rail(tmp_path / "b.kicad_pcb", _zone(NECK), *extra)
    got = check_ampacity(pcb, loads={"+5V": LOAD})
    assert got["all_within_budget"] is False
    (hot,) = got["pour"]["hot_necks"]
    assert (hot["net"], hot["layer"], hot["width_mm"]) == ("+5V", "F.Cu", 0.3)
    assert hot["current_a"] == pytest.approx(3.0, rel=1e-3)
    assert hot["temp_rise_c"] == pytest.approx(_by_hand_c(3.0, 0.3), rel=0.01)
    assert 28 < hot["at_mm"][0] < 32
    assert _by_hand_c(3.0, hot["min_width_mm"]) == pytest.approx(10.0, rel=0.01)


def test_a_neck_along_the_other_axis_is_found_too(tmp_path):
    turned = [(y, x) for x, y in NECK]
    pads = [f'(footprint "t:P" (layer "F.Cu") (at 20 {y}) (property "Reference" "{ref}" (at 0 0 0) '
            '(layer "F.SilkS")) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") '
            '(net 1 "+5V")))' for ref, y in (("J1", 5), ("U1", 55))]
    got = check_ampacity(_board(tmp_path / "b.kicad_pcb", *pads, _zone(turned)),
                         loads={"+5V": LOAD})
    (hot,) = got["pour"]["hot_necks"]
    assert hot["temp_rise_c"] == pytest.approx(_by_hand_c(3.0, 0.3), rel=0.01)


def test_a_track_over_the_neck_is_part_of_its_width(tmp_path):
    """2 mm of track over the 0.3 mm neck: the cut is the track's width, and not hot."""
    pcb = _rail(tmp_path / "b.kicad_pcb", _zone(NECK), _seg(27, 20, 33, 20, 2))
    got = check_ampacity(pcb, loads={"+5V": LOAD})
    assert got["pour"]["hot_necks"] == []
    assert got["all_within_budget"] is None


def test_a_track_solved_with_its_pour_has_a_plain_false(tmp_path):
    """#1038: the mesh's current is a numpy number, so the comparison was a numpy bool: no
    JSON type, and the client got the text "False", which reads as true."""
    pcb = _rail(tmp_path / "b.kicad_pcb", _zone(NECK), _seg(28.5, 20, 31.5, 20, 0.35))
    got = check_ampacity(pcb, loads={"+5V": LOAD})
    (net,) = got["nets"]
    (hot,) = net["hot_segments"]
    assert net["worst"]["temp_rise_c"] > got["allowed_temp_rise_c"]
    assert net["worst"]["within_budget"] is False
    assert hot["within_budget"] is False
    assert json.loads(json.dumps(got))["nets"][0]["worst"]["within_budget"] is False


@pytest.mark.parametrize(("current", "within"), [(0.1, True), (50.0, False)])
def test_tracks_and_vias_have_a_plain_bool_under_a_numpy_budget(tmp_path, current, within):
    """#1038: the same comparison, on the net-current path and for vias."""
    via = '(via (at 30 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))'
    got = check_ampacity(_rail(tmp_path / "b.kicad_pcb", _seg(5, 20, 55, 20, 1), via),
                         {"+5V": current}, allowed_temp_rise_c=np.float64(10.0))
    (net,) = got["nets"]
    assert net["worst"]["within_budget"] is within
    assert net["vias"]["worst"]["within_budget"] is within
    assert [v["within_budget"] for v in got["vias"]["hot_vias"]] == [False] * (not within)
    json.dumps(got)


def test_a_wide_pour_has_no_hot_neck_and_is_still_no_pass(tmp_path):
    got = check_ampacity(_rail(tmp_path / "b.kicad_pcb", _zone(SHEET), STUB),
                         loads={"+5V": LOAD})
    assert got["all_within_budget"] is None
    assert got["pour"]["hot_necks"] == []
    assert got["pour"]["nets"][0]["worst_neck"]["within_budget"] is True


def test_a_hot_track_fails_a_net_with_a_pour(tmp_path):
    pcb = _rail(tmp_path / "b.kicad_pcb", _zone(SHEET), _seg(5, 20, 6, 20, 0.15))
    assert check_ampacity(pcb, {"+5V": 3.0})["all_within_budget"] is False


def test_an_unfilled_pour_is_named_too(tmp_path):
    pcb = _rail(tmp_path / "b.kicad_pcb", _zone(NECK, filled=False), STUB)
    assert check_ampacity(pcb, {"+5V": 3.0})["all_within_budget"] is None


@pytest.mark.parametrize("kw", [{"net_currents": {"+5V": 3.0}}, {"loads": {"+5V": LOAD}}])
def test_a_net_of_tracks_alone_still_passes(tmp_path, kw):
    """A teardrop is the end of its track, and another net's pour is not this net's."""
    tear = _zone([(5, 19), (7, 20), (5, 21)], extra="(attr (teardrop (type padvia)))")
    gnd = _zone(SHEET).replace('(net 1) (net_name "+5V")', '(net 2) (net_name "GND")')
    got = check_ampacity(_rail(tmp_path / "b.kicad_pcb", _seg(5, 20, 55, 20, 3), tear, gnd), **kw)
    assert got["all_within_budget"] is True
    assert got["not_checked"] == []
    assert got["pour"] == {"nets": [], "hot_necks": []}


# --- AN-04: the pad is not the junction ---------------------------------------------------

def _heat(entry) -> dict:
    return analyze_thermal(BUCK / "buck_5v.kicad_pcb", {"U1": entry}, max_junction_c=125)


def test_a_pad_temperature_under_the_junction_limit_is_no_verdict():
    got = _heat({"power_w": 2.3})
    (part,) = got["parts"]
    assert part["t_junction_c"] < 125
    assert (part["within_budget"], part["margin_k"]) == (None, None)
    assert got["all_within_budget"] is None
    assert [n["ref"] for n in got["not_checked"]] == ["U1"]
    assert any("is the pad, not the junction" in w for w in got["warnings"])


@pytest.mark.parametrize(("entry", "verdict"), [
    ({"power_w": 9}, False),                            # the pad alone is over the limit
    ({"power_w": 2.3, "theta_jc_k_w": 10}, False),
    ({"power_w": 0.5, "theta_jc_k_w": 10}, True)])
def test_what_can_be_judged_still_is(entry, verdict):
    got = _heat(entry)
    assert got["all_within_budget"] is verdict
    assert got["not_checked"] == []


# --- AN-15: the way back ------------------------------------------------------------------

def _loop_board(path: Path, *, u1_gnd=(("2", 5),)) -> Path:
    """50 mm of 2 mm rail, returned on 50 mm of 0.15 mm track."""
    return _board(path, _pad("J1", 5, ("1", 0, 1, "+5V"), ("2", 5, 2, "GND")),
                  _pad("U1", 55, ("1", 0, 1, "+5V"), *((n, y, 2, "GND") for n, y in u1_gnd)),
                  _seg(5, 20, 55, 20, 2), _seg(5, 25, 55, 25, 0.15, 2))


def _drop(**more) -> dict:
    return {"net": "+5V", **LOAD, "rail_voltage_v": 5.0, **more}


def test_a_report_names_the_return_it_does_not_include(tmp_path):
    pcb = _loop_board(tmp_path / "b.kicad_pcb")
    got = analyze_pdn(pcb, _drop())
    assert got["all_within_budget"] is True
    assert got["not_included"] == ["ground return"]
    assert "return_path" not in got
    rails = analyze_all_power_rails(pcb, {"+5V": LOAD["sinks"]})
    assert rails["not_included"] == []  # no source on a bare board: no rail was solved


def test_the_return_counts_once_it_is_named(tmp_path):
    got = analyze_pdn(_loop_board(tmp_path / "b.kicad_pcb"), _drop(return_net="GND"))
    (sink,) = got["paths"]
    by_hand = 3.0 * COPPER_RHO_OHM_M * 0.05 / (0.15e-3 * 35e-6) * 1e3
    assert sink["return_drop_mv"] == pytest.approx(by_hand, rel=0.01)
    assert sink["loop_drop_mv"] == pytest.approx(sink["voltage_drop_mv"] + by_hand, rel=0.01)
    assert sink["within_budget"] is False
    assert got["all_within_budget"] is False
    assert got["worst"]["loop_drop_mv"] == sink["loop_drop_mv"]
    assert got["not_included"] == []
    assert got["return_path"]["net"] == "GND"
    assert analyze_pdn(tmp_path / "b.kicad_pcb", _drop(return_net="GND", max_drop_pct=12))[
        "all_within_budget"] is True


def test_two_sinks_through_one_ground_pad_return_their_sum(tmp_path):
    pcb = _board(tmp_path / "b.kicad_pcb",
                 _pad("J1", 5, ("1", 0, 1, "+5V"), ("2", 5, 2, "GND")),
                 _pad("U1", 55, ("1", 0, 1, "+5V"), ("3", -2, 1, "+5V"), ("2", 5, 2, "GND")),
                 _seg(5, 20, 55, 20, 2), _seg(55, 20, 55, 18, 2), _seg(5, 25, 55, 25, 1, 2))
    load = _drop(return_net="GND", sinks=[{"ref": "U1", "pad": p, "current_a": 1.5}
                                          for p in ("1", "3")])
    got = analyze_pdn(pcb, load)
    by_hand = 3.0 * COPPER_RHO_OHM_M * 0.05 / (1e-3 * 35e-6) * 1e3
    assert [p["return_drop_mv"] for p in got["paths"]] == pytest.approx([by_hand] * 2, rel=0.01)


def test_a_return_that_cannot_be_solved_is_no_pass(tmp_path):
    pcb = _loop_board(tmp_path / "b.kicad_pcb")
    got = analyze_pdn(pcb, _drop(return_net="PGND"))
    assert got["all_within_budget"] is None
    assert got["not_included"] == ["ground return"]
    assert got["return_path"]["ok"] is False
    assert any("PGND" in w for w in got["warnings"])
    over = analyze_pdn(pcb, _drop(return_net="PGND", max_drop_pct=0.1))
    assert over["all_within_budget"] is False       # the rail alone is over


def test_a_part_with_several_ground_pads_says_which_was_used(tmp_path):
    pcb = _loop_board(tmp_path / "b.kicad_pcb", u1_gnd=(("2", 5), ("3", 8)))
    got = analyze_pdn(pcb, _drop(return_net="GND"))
    assert any("U1 has several pads on return net 'GND'" in w for w in got["warnings"])
    named = _drop(return_net="GND", sinks=[{**LOAD["sinks"][0], "return_pad": "2"}])
    assert not any("several pads" in w for w in analyze_pdn(pcb, named)["warnings"])


def test_the_ground_net_itself_leaves_out_no_return(tmp_path):
    back = {"net": "GND", "source": {"ref": "J1", "pad": "2"},
            "sinks": [{"ref": "U1", "pad": "2", "current_a": 1.0}]}
    assert analyze_pdn(_loop_board(tmp_path / "b.kicad_pcb"), back)["not_included"] == []


# --- AN-07: the review --------------------------------------------------------------------

@pytest.fixture
def thin_buck(tmp_path) -> Path:
    """The buck with every VOUT track at 0.2 mm: +94 C at its 2 A."""
    home = tmp_path / "buck"
    shutil.copytree(BUCK, home)
    pcb = home / "buck_5v.kicad_pcb"
    text = pcb.read_text()
    net = re.search(r'\(net (\d+) "/?VOUT"\)', text)
    thin, n = re.subn(
        r'(\(segment(?:(?!\(segment)[\s\S])*?\(width )[\d.]+(\)(?:(?!\(segment)[\s\S])*?'
        rf'\(net (?:{net[1] if net else "-"}|"/?VOUT")\))', r"\g<1>0.2\2", text)
    assert n
    pcb.write_text(thin)
    return pcb


def _review(pcb, waivers=None, **inputs) -> dict:
    review = dr.Review(sch=None, pcb=pcb, inputs=inputs, waivers=waivers or {})
    return review_entry.with_unlocks(dr.run(review), review)


VOUT = {"currents": {"VOUT": [{"ref": "J2", "pad": "1", "current_a": 2.0}]}}


def test_the_drop_rows_currents_judge_the_copper_too(thin_buck):
    got = _review(thin_buck, pdn_drop=VOUT)
    row = got["checks"]["ampacity"]
    assert row["status"] == "findings"
    worst = row["worst"][0]
    assert (worst["net"], worst["copper"], worst["width_mm"]) == ("VOUT", "track", 0.2)
    assert worst["temp_rise_c"] == pytest.approx(_by_hand_c(2.0, 0.2), rel=0.02)
    assert "ampacity" in got["with_findings"]
    assert got["checks"]["pdn_drop"]["not_included"] == ["ground return"]


def test_a_review_without_currents_does_not_pass_ampacity(thin_buck, monkeypatch):
    for name, (tool, _check) in list(dr.CHECKS.items()):
        if name != "ampacity":
            monkeypatch.setitem(dr.CHECKS, name, (tool, lambda _r: dr._row(0)))
    got = _review(thin_buck)
    assert "load current" in got["not_assessed"]["ampacity"]
    assert got["verdict"] == "incomplete"
    assert "pdn_drop" in got["checks"]["ampacity"]["unlock"]["args"]["inputs"]
    waived = _review(thin_buck, waivers={"ampacity": {"by": "Reviewer A", "reason": "bench"}})
    assert waived["verdict"] == "pass_with_waivers"


def _row(monkeypatch, pcb, source, **rows_inputs) -> dict:
    """The ampacity row with the rail's source as the drop analysis would give it."""
    from silkrein.server.tools import signal_integrity
    rail = {"ok": True, "net": "+5V", "source": source, "paths": []}
    monkeypatch.setattr(signal_integrity, "analyze_all_power_rails_tool",
                        lambda *_a, **_k: {"ok": True, "rails": [rail], "worst": None})
    review = dr.Review(None, pcb, inputs={
        "pdn_drop": {"currents": {"+5V": LOAD["sinks"]}}, **rows_inputs})
    return dr.CHECKS["ampacity"][1](review)


def test_the_row_solves_the_current_where_the_source_is_known(monkeypatch, tmp_path):
    """A thin stub that goes nowhere carries nothing; without a source that is not known."""
    pcb = _rail(tmp_path / "b.kicad_pcb", _seg(5, 20, 55, 20, 3), _seg(55, 20, 55, 25, 0.15))
    known = _row(monkeypatch, pcb, LOAD["source"])
    assert (known["status"], known["rails"]) == ("pass", 1)
    itself = _row(monkeypatch, pcb, {"ref": "U1", "pad": "1"})
    assert itself["status"] == "findings"
    assert itself["whole_current_in_every_track"] == ["+5V"]
    assert _row(monkeypatch, pcb, LOAD["source"],
                ampacity={"allowed_temp_rise_c": 0.01})["status"] == "findings"


def test_the_row_does_not_pass_a_pour_and_fails_its_neck(monkeypatch, tmp_path):
    wide = _row(monkeypatch, _rail(tmp_path / "w.kicad_pcb", _zone(SHEET), STUB), LOAD["source"])
    assert wide["status"] == "not_assessed"
    assert "pour" in wide["reason"]
    neck = _row(monkeypatch, _rail(tmp_path / "n.kicad_pcb", _zone(NECK), STUB), LOAD["source"])
    assert neck["status"] == "findings"
    assert neck["worst"][0]["copper"] == "pour"
