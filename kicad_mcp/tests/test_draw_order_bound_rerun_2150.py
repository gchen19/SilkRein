"""SR-2150 — an ORDER-BOUND retry re-posed a part a later entry had already read.

The SR-1858 retry runs a chain that declined in list order after every other
entry has run. A later entry that ended ``to`` a pin of a part the retried
chain poses (or was anchored on it, or placed relative to it) had already
resolved against the part's provisional position; the retry then moved the
part. The sheet shipped with the part where the retry put it and the earlier
wire or offset where the part used to be — ``drift`` 136-315 mm and a wire
through an op-amp body on the round-5 daq_node arm, a switch 100 mm off its
leader on rp2040.

Now a retry (or a re-run) that MOVES a part withdraws every already-run entry
that read it and runs it again behind the mover, in list order; the re-run's
record says so (``order_bound_rerun``).
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.draw_report import build_draw_report, draw_report_warnings
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

from . import test_draw_order_1858 as O

_BASE = Path(__file__).parent / "datasets" / "draw_corpus" / "to_pin_end" / "spec.json"

# R2 is placed across chain A's run; chain B (listed last) re-poses R2 out of
# the way, so A declines in list order and is posed on the retry (SR-1858).
_PLACE_R2 = {"place": "R2", "relative_to": "U1", "side": "right", "gap_mm": 5.08,
             "align": "pin:U1.3=R2.1", "rotation": 90}
_CHAIN_A = {"anchor": "U1.3", "chain": [{"series": "R1"}], "override": True}
_CHAIN_B = {"anchor": "U1.4", "chain": [{"series": "R2"}], "override": True}
# The readers of R1, each listed AFTER chain A and BEFORE chain B:
_TO_R1 = {"anchor": "J1.1", "chain": [{"gap_mm": 5.08}, {"to": "R1.2"}], "override": True}
_PLACE_J1 = {"place": "J1", "relative_to": "R1", "side": "right", "gap_mm": 10.16}
_ON_J1 = {"anchor": "J1.2", "chain": [{"series": "R3", "gap_mm": 7.62}], "override": True}

_NETS = [
    {"name": "IN", "nodes": [["U1", "1"]]},
    {"name": "VDD", "nodes": [["U1", "2"]]},
    {"name": "A", "nodes": [["U1", "3"], ["R1", "1"]]},
    {"name": "B", "nodes": [["U1", "4"], ["R2", "1"]]},
    {"name": "FB", "nodes": [["R1", "2"], ["J1", "1"]]},
]


def _spec(draw, nets) -> dict:
    """U1 (TOY:CONS4, pins 3 / 4 on its right) drives R1 and R2; R1.2 feeds J1.1."""
    spec = copy.deepcopy(json.loads(_BASE.read_text()))
    spec["board"] = {"name": "order_bound_rerun_2150"}
    r1 = next(p for p in spec["parts"] if p["ref"] == "R1")
    spec["parts"] += [{**r1, "ref": "R2"}, {**r1, "ref": "R3"}]
    spec["nets"] = nets
    spec["draw"] = draw
    return spec


def _run(draw, nets=None):
    diag = Diagnostics()
    spec = _spec(draw, nets or [*_NETS, {"name": "B_OUT", "nodes": [["R2", "2"], ["J1", "2"]]},
                                {"name": "R3N", "nodes": [["R3", "1"]]}])
    return spec, _run_once(spec, diag=diag), diag


def _pose(diag, i):
    return [r for r in diag.records if r.component == "user_pose"
            and r.subject == f"draw[{i}]"][-1]


def _tip(res, pin):
    ref, pad = pin.split(".")
    w = pin_world_position(res.parts[ref], pad, res.catalog)
    return round(w[0], 2), round(w[1], 2)


def _ends(res, net):
    return {(round(v[0], 2), round(v[1], 2)) for w in res.geometry.wires
            if w.net == net for v in (w.a, w.b)}


def _at(res, *refs):
    return {r: (tuple(round(v, 2) for v in res.parts[r].at_mm), res.parts[r].rotation_deg)
            for r in refs}


# --- a chain that wired ``to`` the moved part -----------------------------------

@pytest.mark.parametrize("override", [True, False], ids=["override", "no_override"])
def test_the_chain_that_wired_to_the_moved_part_is_run_again_behind_the_retry(override):
    """draw[2] ended ``to R1.2`` while R1 stood at the placer's seed; the retry
    of draw[1] moves R1. draw[2] is withdrawn and re-run, and its wire ends on
    R1.2 where R1 stands NOW. Without ``override`` the retry used to be refused
    as a pose over draw[2]'s adoption — a later entry's ``to`` is not ownership."""
    chain_a = _CHAIN_A if override else {k: v for k, v in _CHAIN_A.items() if k != "override"}
    draw = [_PLACE_R2, chain_a, _TO_R1, _CHAIN_B]
    spec, res, diag = _run(draw)
    retry, rerun = _pose(diag, 1), _pose(diag, 2)
    assert retry.decision == "posed" and "ORDER-BOUND" in retry.rationale
    assert rerun.decision == "posed" and "RE-RUN" in rerun.rationale, rerun.rationale
    assert rerun.features["order_bound_rerun"] == {"after": 1, "moved": ["R1"]}
    assert "wired `to` R1" in rerun.rationale
    # the re-run adopted R1 where the retry put it, not at the seed
    assert rerun.features["adopted"]["R1"] == retry.features["placed"]["R1"]
    assert _tip(res, "R1.2") in _ends(res, "FB"), (_tip(res, "R1.2"), _ends(res, "FB"))
    report = build_draw_report(spec, diag)
    assert report["counts"]["declined"] == 0
    assert report["entries"][2]["order_bound_rerun"] == {"after": 1, "moved": ["R1"]}
    assert "order_bound_rerun" not in report["entries"][1]
    assert len([r for r in diag.records if r.component == "user_pose"
                and r.subject == "draw[2]"]) == 1, "the stale record was dropped"


def test_no_drift_is_reported_once_the_reader_has_followed(tmp_path):
    """The emitted sheet holds R1 where the retry put it AND where draw[2]
    adopted it — the two agree now, so ``drift`` is empty and nothing warns."""
    from kicad_mcp.authoring import project_builder as pb
    draw = [_PLACE_R2, _CHAIN_A, _TO_R1, _CHAIN_B]
    spec = _spec(draw, [*_NETS, {"name": "B_OUT", "nodes": [["R2", "2"], ["J1", "2"]]},
                        {"name": "R3N", "nodes": [["R3", "1"]]}])
    result = pb.build_project(spec, str(tmp_path), project_name="p", preserve_edits=False)
    report = result["draw"]
    assert report["counts"]["posed"] == len(draw) and report["counts"]["declined"] == 0
    assert report["drift"] == {} and report["counts"]["drifted"] == 0, report["drift"]
    assert not [w for w in result["warnings"] if "moved after posing" in w]
    assert report["entries"][2]["order_bound_rerun"]["after"] == 1


def test_the_rerun_wire_connects_on_the_emitted_sheet(tmp_path):
    """FB is CLAIMED by draw[2] (no label is emitted for a handled net), so a
    wire left at R1's seed would leave FB open in the emitted netlist."""
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    spec, res, _diag = _run([_PLACE_R2, _CHAIN_A, _TO_R1, _CHAIN_B])
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, "order_bound_rerun", with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


# --- a ``place`` measured from the moved part, and a chain anchored on THAT ----

def test_a_place_measured_from_the_moved_part_follows_it():
    """``place J1 right of R1`` ran against R1's seed (the chain posing R1 had
    declined); the retry moves R1, the place is re-run and follows (SR-1858)."""
    draw = [_PLACE_R2, _CHAIN_A, _PLACE_J1, _CHAIN_B]
    spec, res, diag = _run(draw)
    rec = _pose(diag, 2)
    assert rec.decision == "posed" and rec.features["order_bound_rerun"] == {
        "after": 1, "moved": ["R1"]}
    assert rec.features["leader_moved"]["followed"] is True, rec.rationale
    assert "is placed relative to R1" in rec.rationale
    r1, j1 = res.parts["R1"], res.parts["J1"]
    assert j1.at_mm[0] > r1.at_mm[0] and abs(j1.at_mm[1] - r1.at_mm[1]) < 5.0, _at(
        res, "R1", "J1")
    report = build_draw_report(spec, diag)
    assert not [w for w in draw_report_warnings(report) if "did not follow" in w]


def test_a_rerun_that_moves_a_part_cascades_to_the_chain_anchored_on_it():
    """The place of J1 is re-run behind R1's retry and moves J1; the chain
    anchored on J1.2 had hung R3 off J1's old spot, so it is re-run too."""
    draw = [_PLACE_R2, _CHAIN_A, _PLACE_J1, _ON_J1, _CHAIN_B]
    nets = [*_NETS, {"name": "B_OUT", "nodes": [["R2", "2"], ["R3", "2"]]},
            {"name": "J2N", "nodes": [["J1", "2"], ["R3", "1"]]}]
    spec, res, diag = _run(draw, nets)
    assert _pose(diag, 2).features["order_bound_rerun"] == {"after": 1, "moved": ["R1"]}
    rec = _pose(diag, 3)
    assert rec.decision == "posed" and rec.features["order_bound_rerun"] == {
        "after": 2, "moved": ["J1"]}, rec.rationale
    assert "is anchored on J1" in rec.rationale and "was re-run" in rec.rationale
    (jx, jy), (rx, ry) = _tip(res, "J1.2"), _tip(res, "R3.1")
    assert abs(abs(rx - jx) - 7.62) < 0.01 and abs(ry - jy) < 0.01, (jx, jy, rx, ry)
    assert {(jx, jy), (rx, ry)} <= _ends(res, "J2N")
    report = build_draw_report(spec, diag)
    assert report["counts"]["declined"] == 0 and report["counts"]["posed"] == len(draw)


# --- what did not change ----------------------------------------------------------

def test_an_earlier_listed_adopter_still_blocks_a_later_pose_without_override():
    """List order is still the contract on the first pass: a chain that wired
    ``to`` R1 BEFORE the chain posing R1 holds it, and the pose needs override."""
    chain_a = {k: v for k, v in _CHAIN_A.items() if k != "override"}
    _, _, diag = _run([{k: v for k, v in _TO_R1.items() if k != "override"}, chain_a])
    assert _pose(diag, 0).decision == "posed"
    rec = _pose(diag, 1)
    assert rec.decision == "declined" and "already draw ['R1']" in rec.rationale
    assert not any("order_bound_rerun" in r.features for r in diag.records)


def test_a_retry_nothing_read_emits_what_the_reordered_list_emits():
    """No entry read R1 before the retry ⇒ nothing is re-run, and the sheet is
    the one the list written in the working order (no retry at all) gives."""
    listed = [O._PLACE_R2, O._CHAIN_A, O._CHAIN_B]
    reordered = [O._PLACE_R2, O._CHAIN_B, O._CHAIN_A]
    _, res_a, diag_a = O._run(listed)
    _, res_b, diag_b = O._run(reordered)
    assert "ORDER-BOUND" in O._pose(diag_a, 1).rationale
    assert not any("order_bound_rerun" in r.features or "RE-RUN" in (r.rationale or "")
                   for r in diag_a.records)
    assert not any("ORDER-BOUND" in (r.rationale or "") for r in diag_b.records)
    assert O._at(res_a, "U1", "R1", "R2", "J1") == O._at(res_b, "U1", "R1", "R2", "J1")
    assert sorted(r.subject for r in diag_a.records if r.component == "user_pose") == \
        sorted(r.subject for r in diag_b.records if r.component == "user_pose")
