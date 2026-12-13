"""SR-1855 — a ``to`` run picks a knee the repair pass will not redraw.

``_walk_to`` tried two knees against ``_path_blocked`` (pin tips and 2-pin bodies
only), so a run through an IC body or along its edge posed and was then redrawn
by ``reroute_dirty_hops`` (reported in a ``posed_wires`` record — the accepted
fallback). ``user_pose_knee`` asks the repair pass's own question
(``_dirty_reason``) at pose time and searches a wider, deterministic set of
knees when the asked-for run is dirty.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd import posed_wire_report as PWR
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.draw_report import build_draw_report
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.layer2_templates import user_pose
from kicad_mcp.authoring.sch_gd.layer2_templates import user_pose_knee as K

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"

# What the repair pass redrew before the knee search, and why (SR-1881 / SR-1957).
_WAS_REDRAWN = {
    "to_gate_unit_pin_1861": {"INNB": "runs through the body of U1#u2"},
    "to_jog_three_legs": {"SIG": "rides the body edge of U1"},
    "to_pin_end": {"MID": "overlaps another wire", "SIG": "runs through the body of U1"},
}


def _run(name):
    spec = json.loads((_CORPUS / name / "spec.json").read_text())
    diag = Diagnostics()
    return spec, _run_once(spec, diag=diag), diag


@pytest.mark.parametrize("name", sorted(_WAS_REDRAWN))
def test_the_moved_knee_ships_as_drawn(name):
    spec, res, diag = _run(name)
    assert PWR.rewritten(res.geometry) == {}
    assert not [r for r in diag.records if r.component == "posed_wires"]
    posed = [r for r in diag.records if r.component == "user_pose"
             and r.decision == "posed" and (r.features or {}).get("knees")]
    assert len(posed) == 1
    idx, knees = int(posed[0].subject[5:-1]), posed[0].features["knees"]
    assert len(knees) == 1 and knees[0]["why"]                # it says what was wrong
    assert knees[0]["from"] != knees[0]["to"]
    rep = build_draw_report(spec, diag)
    assert rep["rewritten_wires"] == [] and rep["counts"]["rewritten_wires"] == 0
    assert rep["entries"][idx]["knees"] == knees
    assert all(e["decision"] == "posed" for e in rep["entries"])


@pytest.mark.parametrize("name", sorted(_WAS_REDRAWN))
def test_without_the_search_the_repair_pass_still_reroutes_and_reports(name, monkeypatch):
    """The fallback is unchanged: a dirty run that finds no clean knee is redrawn
    by the repair pass and named in the report, with the reason."""
    monkeypatch.setattr(user_pose._knee, "choose",
                        lambda node, tip, corner, jog, *a, **k: (corner, jog, None))
    spec, res, diag = _run(name)
    recs = {r.subject: r for r in diag.records if r.component == "posed_wires"}
    assert set(recs) == set(_WAS_REDRAWN[name]) == set(PWR.rewritten(res.geometry))
    for net, why in _WAS_REDRAWN[name].items():
        assert why in recs[net].features["why"]
    rep = build_draw_report(spec, diag)
    assert {x["net"] for x in rep["rewritten_wires"]} == set(recs)
    segs = sum(len(x["segments"]) for x in rep["rewritten_wires"])
    assert rep["counts"]["rewritten_wires"] == segs > 0


def test_a_clean_run_is_never_moved():
    node, tip = (0.0, 0.0), (10.16, 20.32)
    assert K.choose(node, tip, "hv", 0.0, ({}, {}, []), user_pose._l_path,
                    lambda p: False) == ("hv", 0.0, None)


def test_a_dirty_run_takes_the_first_clean_candidate_in_order():
    node, tip = (0.0, 0.0), (20.32, 20.32)
    # a body on the hv L's corner (20.32, 0) and on the vh L's corner (0, 20.32)
    bodies = {"U1": (15.24, -5.08, 25.4, 5.08), "U2": (-5.08, 15.24, 5.08, 25.4)}
    corner, jog, note = K.choose(node, tip, "hv", 0.0, (bodies, {}, []),
                                 user_pose._l_path, lambda p: False)
    assert (corner, note["from"]["corner"]) == ("hv", "hv")   # the asked-for corner first
    assert jog == pytest.approx(10.16)                         # the midpoint leg
    assert "U1" in note["why"]
    assert not K.why_dirty(user_pose._l_path(node, tip, corner, jog), (bodies, {}, []))


def test_candidates_are_deterministic_and_put_the_asked_corner_first():
    a = K.candidates((0.0, 0.0), (20.32, 10.16), "vh", 0.0, user_pose._l_path)
    assert a == K.candidates((0.0, 0.0), (20.32, 10.16), "vh", 0.0, user_pose._l_path)
    assert a[0] == ("hv", 0.0)                                 # the other L
    jogged = [c for c, j in a[1:]]
    assert jogged[0] == "vh" and len(set(a)) == len(a)
    # an explicit jog is not offered again
    b = K.candidates((0.0, 0.0), (20.32, 10.16), "hv", -6.35, user_pose._l_path)
    assert ("hv", 0.0) in b and ("hv", -6.35) not in b


def test_report_lists_a_net_the_repair_pass_still_redraws():
    spec, _res, diag = _run("leg_collision_1191")
    rep = build_draw_report(spec, diag)
    assert [x["net"] for x in rep["rewritten_wires"]] == ["VDD"]
    assert rep["rewritten_wires"][0]["draw"].startswith("draw[")
    assert "rakes a foreign pin's stub" in rep["rewritten_wires"][0]["why"]
    assert rep["counts"]["rewritten_wires"] == len(rep["rewritten_wires"][0]["segments"]) == 2
