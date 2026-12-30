"""SR-2010 / SR-2016 / SR-2018 / SR-2012 — four places a ``draw`` result said something
the sheet did not.

* SR-2010: the report called a part *moved after posing* that nothing had moved. A
  ``place`` that cannot wait for the chain posing its reference runs first and
  records the reference's PRE-chain spot; listed after that chain, its stale
  ``reference`` overwrote the chain's ``placed`` hold.
* SR-2016: a chain ``gap`` ending exactly on a pin of the chain's OWN net was
  declined as crossing a *foreign* pin tip.
* SR-2018: a chain whose run is not kept (it neither reaches every pin of the net
  nor ends on ``label``) was recorded ``posed`` with no word that its wires were
  dropped — the same record a merely-touched GND pad gets.
* SR-2012: nothing exercised ``held_on_foreign`` for a held REFERENCE (SR-1976).
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.draw_report import (
    _entries,
    build_draw_report,
    draw_report_warnings,
)
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

from . import test_draw_follower_anchor_1965 as F
from . import test_draw_reference_held_1976 as H

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"


def _pose(diag, i):
    return [r for r in diag.records if r.component == "user_pose"
            and r.subject == f"draw[{i}]"][-1]


def _netlist_exact(spec, res, tmp_path) -> None:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


# --- SR-2010: a stale reference must not overwrite a later chain's hold ---------

# draw[0] reads U2, so ``place U2 relative_to R1`` has to run before draw[1]
# poses R1 — and it is LISTED after both. (SR-1965's ``_REVERSED`` lists the place
# before the posing chain, where the list-order merge went the harmless way.)
_PLACE_LISTED_LAST = [F._CHAIN_R2, F._CHAIN_R1, F._PLACE_U2]


def test_a_stale_reference_does_not_overwrite_the_posing_chains_hold():
    spec, res, diag = F._run(_PLACE_LISTED_LAST)
    place, chain = _pose(diag, 2), _pose(diag, 1)
    assert place.decision == chain.decision == "posed"
    shipped = tuple(round(v, 2) for v in res.parts["R1"].at_mm)
    posed = tuple(round(v, 2) for v in chain.features["placed"]["R1"][0])
    stale = tuple(place.features["reference"]["R1"][0])
    assert posed == shipped
    # the precondition: the place really did record R1's pre-chain spot
    assert place.features["leader_moved"]["followed"] is False
    assert stale != shipped, "the fixture no longer has a stale reference"
    _rows, held = _entries(spec["draw"], list(diag.records))
    assert tuple(round(v, 2) for v in held["R1"]) == shipped


@pytest.mark.parametrize("draw", [_PLACE_LISTED_LAST, F._REVERSED],
                         ids=["place_listed_last", "reversed_1965"])
def test_no_drift_is_reported_for_a_part_nothing_moved(draw, tmp_path):
    from kicad_mcp.authoring import project_builder as pb
    spec = F._spec(draw)
    for part in spec["parts"]:
        if part["ref"].startswith("U"):
            part["no_connect"] = {"4": "not the subject"}
    result = pb.build_project(spec, str(tmp_path), project_name="p", preserve_edits=False)
    report = result["draw"]
    assert report["counts"]["posed"] == len(draw)
    assert report["drift"] == {} and report["counts"]["drifted"] == 0
    assert not [w for w in result["warnings"] if "moved after posing" in w]
    # the loud case this order IS — the place could not follow — still reports
    assert [w for w in result["warnings"] if "did not follow a leader" in w]


def test_a_reference_alone_is_still_held():
    """The SR-1976 half is unchanged: a reference no entry posed is in the held
    set at the spot the entry recorded."""
    spec, res, diag = H._run([{"place": "J2", "relative_to": "C2", "side": "left",
                               "gap_mm": 12.7}])
    _rows, held = _entries(spec["draw"], list(diag.records))
    assert held["C2"] == tuple(H._at(res, "C2")[0])


# --- SR-2016 / SR-2018: one toy, a net with pins the chain does not reach ---------

_PLACE_U2 = {"place": "U2", "relative_to": "U1", "side": "right", "gap_mm": 30.48,
             "align": "pin:U1.3=U2.1"}
_TO_C1 = 7.62                   # the gap before the shunt, mm


def _toy(net: str, far_net: str | None = None) -> dict:
    """U1.3 → C1 → U2.1 on one row (``place`` puts U2.1 level with U1.3), with
    C2 and J1 on the same net elsewhere, so no chain here reaches every pin.
    ``far_net`` moves U2.1 onto a different net — the truly foreign control."""
    spec = copy.deepcopy(json.loads(
        (_CORPUS / "label_partial_claim_1857" / "spec.json").read_text()))
    spec["board"] = {"name": "draw_report_truth_2010"}
    u1 = next(p for p in spec["parts"] if p["ref"] == "U1")
    c1 = next(p for p in spec["parts"] if p["ref"] == "C1")
    spec["parts"] += [{**u1, "ref": "U2"}, {**c1, "ref": "C2"}]
    on_net = [["U1", "3"], ["C1", "1"], ["C2", "1"], ["J1", "1"]]
    spec["nets"] = [
        {"name": "VDD", "nodes": [["U1", "2"], ["U2", "2"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["U2", "4"], ["C1", "2"], ["C2", "2"],
                                  ["J1", "2"]]},
        {"name": net, "nodes": on_net + ([] if far_net else [["U2", "1"]])},
        *([{"name": far_net, "nodes": [["U2", "1"], ["U2", "3"]]}] if far_net else []),
    ]
    return spec


def _run_toy(spec, chain):
    spec = copy.deepcopy(spec)
    # ``override``: with U2.1 off the net the bypass_rail recognizer poses C1
    spec["draw"] = [_PLACE_U2, {"anchor": "U1.3", "override": True, "chain": chain}]
    diag = Diagnostics()
    return spec, _run_once(spec, diag=diag), diag


def _row_span(spec) -> float:
    """U1.3 → U2.1 along the row, measured on the placed sheet."""
    _spec, res, _diag = _run_toy(spec, [{"gap_mm": 2.54}, {"label": True}])
    a = pin_world_position(res.parts["U1"], "3", res.catalog)
    b = pin_world_position(res.parts["U2"], "1", res.catalog)
    assert round(a[1], 2) == round(b[1], 2), "the fixture's pins are not on one row"
    return round(b[0] - a[0], 2)


def _gap_chain(span: float, past: float = 0.0) -> list:
    return [{"gap_mm": _TO_C1}, {"shunt_down": "C1"},
            {"gap_mm": span - _TO_C1 + past}, {"label": True}]


@pytest.mark.parametrize("net", ["MID", "+3V3"])
@pytest.mark.parametrize("past,how", [(0.0, "ends on"), (5.08, "runs across")])
def test_a_gap_onto_a_pin_of_its_own_net_is_not_called_foreign(net, past, how):
    """It still declines — a gap that lands on a pin would connect it without
    the pose owning the pin — but it says what the pin is and names ``to``."""
    base = _toy(net)
    _spec, _res, diag = _run_toy(base, _gap_chain(_row_span(base), past))
    rec = _pose(diag, 1)
    assert rec.decision == "declined", rec.rationale
    assert "foreign" not in rec.rationale
    assert f"{how} pin tip U2.1 of its own net {net!r}" in rec.rationale
    assert '{"to": "U2.1"}' in rec.rationale


def test_a_gap_onto_a_pin_of_another_net_is_still_foreign():
    base = _toy("MID", far_net="OTHER")
    _spec, _res, diag = _run_toy(base, _gap_chain(_row_span(base)))
    rec = _pose(diag, 1)
    assert rec.decision == "declined"
    assert rec.rationale.endswith("crosses foreign pin tip U2.1"), rec.rationale


def test_a_gap_that_stops_short_of_the_pin_still_poses():
    base = _toy("MID")
    _spec, _res, diag = _run_toy(base, _gap_chain(_row_span(base), past=-5.08))
    rec = _pose(diag, 1)
    assert rec.decision == "posed" and rec.features["partial"] == ["MID"]
    assert "undrawn" not in rec.features


@pytest.mark.parametrize("net", ["MID", "+3V3"])
def test_a_run_that_is_not_kept_says_so(net, tmp_path):
    """SR-2018's shape: ``to`` one pin of a net the chain does not reach all of.
    The claim rule (SR-1218) drops the run — on a signal net exactly as on a rail —
    and the record, the report row and a warning now name the net."""
    spec, res, diag = _run_toy(_toy(net), [{"gap_mm": _TO_C1}, {"shunt_down": "C1"},
                                           {"to": "U2.1"}])
    rec = _pose(diag, 1)
    assert rec.decision == "posed" and sorted(rec.features["placed"]) == ["C1"]
    assert rec.features["claimed"] == [] and "partial" not in rec.features
    assert rec.features["undrawn"] == [net]
    assert f"run NOT drawn on ['{net}']" in rec.rationale
    # …and it is true: nothing of the run is the pose's, nobody was adopted
    assert not res.geometry.posed_wired_pins and net not in res.geometry.posed_nets
    assert rec.features["adopted"] == {}
    report = build_draw_report(spec, diag)
    assert report["entries"][1]["undrawn"] == [net]
    assert "undrawn" not in report["entries"][0]
    (warn,) = [w for w in draw_report_warnings(report) if "drew no wire" in w]
    assert f"draw[1]: {net}" in warn and "1 posed entry" in warn
    _netlist_exact(spec, res, tmp_path)


@pytest.mark.parametrize("name", ["to_pin_end", "label_partial_claim_1857",
                                  "label_end_fanout"])
def test_a_kept_run_and_a_merely_touched_net_are_not_reported_undrawn(name):
    """Claimed (``to`` reaching every pin), partial (ended on ``label``) and a
    ``label`` straight off a pad: none of them walked a wire that was dropped,
    and a shunt's GND pad is touched, not walked."""
    spec = json.loads((_CORPUS / name / "spec.json").read_text())
    diag = Diagnostics()
    _run_once(spec, diag=diag)
    rec = _pose(diag, 0)
    assert rec.decision == "posed" and "undrawn" not in rec.features
    report = build_draw_report(spec, diag)
    assert not [w for w in draw_report_warnings(report) if "drew no wire" in w]


# --- SR-2012: ``held_on_foreign`` for a held reference --------------------------

def test_two_held_references_standing_on_each_other_are_an_anomaly(tmp_path):
    """The decoupler stacks C1 and C2 with each cap's body over the other's pin
    stub and relies on the spread to part them. Measure a ``place`` from EACH and
    both are held (SR-1976), so neither can be moved off the other: each gets
    ``held_on_foreign``, an anomaly and a warning, as ``docs/draw_grammar.md``
    promises. (One held reference is the ordinary case — the free cap is spread
    off it, and SR-1976's tests assert the plain ``held``.)"""
    spec, res, diag = H._run([
        {"place": "J2", "relative_to": "C2", "side": "left", "gap_mm": 12.7},
        {"place": "J1", "relative_to": "C1", "side": "right", "gap_mm": 12.7}])
    assert _pose(diag, 0).decision == _pose(diag, 1).decision == "posed"
    for ref, other in (("C1", "C2"), ("C2", "C1")):
        (rec,) = H._holds(diag, ref)
        assert (rec.decision, rec.rule) == ("held_on_foreign", "user_pose_reference")
        assert f"it stands ON {other}." in rec.rationale
        assert f"give {ref} a place of its own" in rec.rationale
        assert rec in diag.anomalies()
        # held is held: the cap ships where the entry recorded it
        (stood,) = [_pose(diag, i).features["reference"][ref]
                    for i in (0, 1) if ref in _pose(diag, i).features["reference"]]
        assert list(H._at(res, ref)) == stood
    report = build_draw_report(spec, diag)
    assert sorted(a["subject"] for a in report["anomalies"]) == ["C1", "C2"]
    assert {a["decision"] for a in report["anomalies"]} == {"held_on_foreign"}
    assert report["counts"]["anomalies"] == 2
    (warn,) = [w for w in draw_report_warnings(report) if "anomal" in w]
    assert warn.startswith("draw: 2 pose anomalies") and "C1" in warn and "C2" in warn
    _netlist_exact(spec, res, tmp_path)
