"""SR-1966 — a ``place`` listed BEFORE the entry that places its reference.

``place`` entries ran in list order. A leader with its own ``place`` is only
where it will stay once that entry has run; until then ``ctx.placed_so_far``
holds whatever an earlier recognizer made of it — here the decoupler, which
stands a bypass cap beside its IC, rotated. A follower listed first "followed"
that pose, which the leader's own entry retracts a moment later: on the round-4
RP2040 sheet ``place U4 left of C17`` shipped U4 16.5 mm to the RIGHT of C17
and 11.4 mm below it, the record said ``left of C17 … followed C17 to its posed
position``, decision ``posed``, no warning. Moving the entry to the end of the
list put U4 on the left.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.draw_report import build_draw_report, draw_report_warnings
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import PinRef
from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import Match
from kicad_mcp.authoring.sch_gd.layer2_templates.user_pose import _order_places

# U1 with two bypass caps (C1, C2) on VDD/GND: the decoupler recognizer poses
# both before any ``draw`` entry runs.
_BASE = Path(__file__).parent / "datasets" / "draw_corpus" / "decap_posed_held_1853" / "spec.json"

_PLACE_C2 = {"place": "C2", "relative_to": "U1", "side": "right", "gap_mm": 30.48,
             "override": True}
_PLACE_J2 = {"place": "J2", "relative_to": "C2", "side": "left", "gap_mm": 7.62}
_PLACE_J1 = {"place": "J1", "relative_to": "J2", "side": "below", "gap_mm": 7.62}
_FOLLOWER_FIRST = [_PLACE_J2, _PLACE_C2]
_LEADER_FIRST = [_PLACE_C2, _PLACE_J2]
_J2_OFF_C2 = (-11.43, -1.27)                         # J2's origin from C2's, mm
_CHAIN_FIRST = [_PLACE_J1, _PLACE_J2, _PLACE_C2]     # J1 off J2 off C2, written backwards


def _run(draw):
    spec = copy.deepcopy(json.loads(_BASE.read_text()))
    spec["board"] = {"name": "place_before_leader_1966"}
    spec["draw"] = draw
    diag = Diagnostics()
    return spec, _run_once(spec, diag=diag), diag


def _at(res, ref):
    p = res.parts[ref]
    return (round(p.at_mm[0], 2), round(p.at_mm[1], 2)), float(p.rotation_deg) % 360.0


def _pose(diag, i):
    return [r for r in diag.records if r.component == "user_pose"
            and r.subject == f"draw[{i}]"][-1]


def test_the_fixture_has_a_recognizer_pose_for_the_leader_to_retract():
    """Without this the tests below pass vacuously: the decoupler must pose C2
    somewhere the ``place`` does not, and C2's ``place`` must retract it."""
    _spec, bare, _d = _run([])
    spec, res, diag = _run(_FOLLOWER_FIRST)
    assert _at(bare, "C2") != _at(res, "C2")
    retracted = build_draw_report(spec, diag).get("retracted") or []
    assert [r for r in retracted if r["template"] == "decoupler"
            and r["cause"] == _FOLLOWER_FIRST.index(_PLACE_C2)], retracted


@pytest.mark.parametrize("draw", [_FOLLOWER_FIRST, _LEADER_FIRST],
                         ids=["follower_first", "leader_first"])
def test_a_place_lands_on_the_side_asked_for_whichever_entry_is_listed_first(draw):
    spec, res, diag = _run(draw)
    (c2x, c2y), _rot = _at(res, "C2")
    (j2x, j2y), _rot = _at(res, "J2")
    # 7.62 mm of clear space between the two symbols' ink, on C2's row — the
    # offset glue resolves for this pair. On main the follower-first order
    # shipped J2 (-35.56, -24.13) off C2: beside the DECOUPLER's C2.
    assert (round(j2x - c2x, 2), round(j2y - c2y, 2)) == _J2_OFF_C2, (
        f"J2 at {(j2x, j2y)} is not left of C2 at {(c2x, c2y)}")
    # The record describes the sheet: J2 where it is drawn, and no follow of a
    # pose C2 does not keep.
    rec = _pose(diag, draw.index(_PLACE_J2))
    assert rec.decision == "posed"
    assert rec.features["placed"]["J2"][0] == [j2x, j2y], rec.rationale
    assert f"({j2x:.2f}, {j2y:.2f})" in rec.rationale, rec.rationale
    moved = rec.features.get("leader_moved")
    assert moved is None or moved["to"] == [[c2x, c2y], _at(res, "C2")[1]], moved
    report = build_draw_report(spec, diag)
    assert report["counts"]["declined"] == 0 and not report.get("anomalies")
    assert not [w for w in draw_report_warnings(report) if "follow" in w]


def test_the_two_list_orders_emit_the_same_sheet():
    def at(res):
        return {r: _at(res, r) for r in res.parts}
    first, second = _run(_FOLLOWER_FIRST)[1], _run(_LEADER_FIRST)[1]
    assert at(first) == at(second)


def test_a_chain_of_places_written_backwards_resolves_leader_first():
    """J1 off J2 off C2, listed J1, J2, C2: every one of them is listed before
    its leader's own entry."""
    _spec, back, diag = _run(_CHAIN_FIRST)
    _spec, fwd, _d = _run(_CHAIN_FIRST[::-1])
    assert {r: _at(back, r) for r in back.parts} == {r: _at(fwd, r) for r in fwd.parts}
    assert _at(back, "J2")[0][0] < _at(back, "C2")[0][0]
    assert _at(back, "J1")[0][1] > _at(back, "J2")[0][1]
    for i in range(3):
        assert _pose(diag, i).features.get("leader_moved") is None


def _place(i, ref, rel):
    return Match(primitive_name="user_pose", anchor=PinRef(ref=ref, pin=""),
                 member_refs=(ref,),
                 meta={"index": i, "place": ref, "entry": {"place": ref, "relative_to": rel}})


def test_emission_order_is_list_order_except_behind_a_leaders_own_place():
    # written leader-first: list order, untouched
    ms = [_place(0, "A", "U1"), _place(1, "B", "A"), _place(2, "C", "U1")]
    assert [m.meta["index"] for m in _order_places(ms, [])] == [0, 1, 2]
    # B (0) follows A (2): A's entry runs first, everything else keeps its turn
    ms = [_place(0, "B", "A"), _place(1, "C", "U1"), _place(2, "A", "U1")]
    assert [m.meta["index"] for m in _order_places(ms, [])] == [2, 0, 1]
    # transitive, written backwards
    ms = [_place(0, "C", "B"), _place(1, "B", "A"), _place(2, "A", "U1")]
    assert [m.meta["index"] for m in _order_places(ms, [])] == [2, 1, 0]
