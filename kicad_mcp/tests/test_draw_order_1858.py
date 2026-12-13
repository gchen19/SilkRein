"""SR-1858 — a ``place`` relative to a chain-posed part, and chains whose outcome
depended on where they sat in the ``draw`` list.

Two things the SR-1810 agents hit and worked around by hand:

* ``place SW1 relative_to R6`` landed off R6's position from BEFORE the chain
  that poses R6 ran. Glue resolves a placement ahead of the solve; chains run in
  Layer-2 and nothing took the placement along.
* A chain declined against geometry a LATER entry removes; reordering the list
  fixed it and nothing said order mattered.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd import user_place
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.draw_report import build_draw_report, draw_report_warnings
from kicad_mcp.authoring.sch_gd.glue import _run_once

_BASE = Path(__file__).parent / "datasets" / "draw_corpus" / "to_pin_end" / "spec.json"


def _spec(draw) -> dict:
    """U1 (pins 3 / 4 on its right) drives J1.1 through R1 and J1.2 through R2."""
    spec = copy.deepcopy(json.loads(_BASE.read_text()))
    spec["board"] = {"name": "draw_order_1858"}
    r1 = next(p for p in spec["parts"] if p["ref"] == "R1")
    spec["parts"].append({**r1, "ref": "R2"})
    spec["nets"] = [
        {"name": "IN", "nodes": [["U1", "1"]]},
        {"name": "VDD", "nodes": [["U1", "2"]]},
        {"name": "A", "nodes": [["U1", "3"], ["R1", "1"]]},
        {"name": "A_OUT", "nodes": [["R1", "2"], ["J1", "1"]]},
        {"name": "B", "nodes": [["U1", "4"], ["R2", "1"]]},
        {"name": "B_OUT", "nodes": [["R2", "2"], ["J1", "2"]]},
    ]
    spec["draw"] = draw
    return spec


def _run(draw):
    diag = Diagnostics()
    spec = _spec(draw)
    res = _run_once(spec, diag=diag)
    return spec, res, diag


def _at(res, *refs):
    return {r: (tuple(round(v, 2) for v in res.parts[r].at_mm), res.parts[r].rotation_deg)
            for r in refs}


def _pose(diag, i):
    return [r for r in diag.records if r.component == "user_pose"
            and r.subject == f"draw[{i}]"][-1]


# --- a placement follows the chain that moves its leader --------------------------

_PLACE_J1 = {"place": "J1", "relative_to": "R1", "side": "right", "gap_mm": 10.16}
_CHAIN_R1 = {"anchor": "U1.3", "chain": [{"series": "R1", "gap_mm": 20.32}]}


@pytest.mark.parametrize("draw", [[_PLACE_J1, _CHAIN_R1], [_CHAIN_R1, _PLACE_J1]],
                         ids=["place_first", "chain_first"])
def test_a_place_lands_beside_where_the_chain_put_its_leader(draw):
    spec, res, diag = _run(draw)
    i = draw.index(_PLACE_J1)
    rec = _pose(diag, i)
    assert rec.decision == "posed" and rec.features["leader_moved"]["followed"] is True
    r1, j1 = res.parts["R1"], res.parts["J1"]
    assert j1.at_mm[0] > r1.at_mm[0], "J1 was asked for RIGHT of R1"
    row = build_draw_report(spec, diag)["entries"][i]
    assert row["leader_moved"]["leader"] == "R1" and row["leader_moved"]["followed"]
    assert not [w for w in draw_report_warnings(build_draw_report(spec, diag))
                if "did not follow" in w]


def test_the_two_list_orders_emit_the_same_placement():
    a = _at(_run([_PLACE_J1, _CHAIN_R1])[1], "U1", "R1", "R2", "J1")
    b = _at(_run([_CHAIN_R1, _PLACE_J1])[1], "U1", "R1", "R2", "J1")
    assert a == b


def test_a_place_whose_leader_no_chain_moves_is_untouched():
    """Nothing to follow ⇒ no ``leader_moved`` key ⇒ the pre-SR-1858 record."""
    spec, _res, diag = _run([{"place": "J1", "relative_to": "U1", "side": "right",
                              "gap_mm": 30.48}, _CHAIN_R1])
    assert "leader_moved" not in _pose(diag, 0).features
    assert "leader_moved" not in build_draw_report(spec, diag)["entries"][0]


def test_a_place_a_chain_reads_first_cannot_wait_and_says_so():
    """The chain runs ``to`` J1, so J1 must stand before the chain poses R1 —
    the placement keeps R1's earlier position, and the report names both."""
    draw = [_PLACE_J1, {"anchor": "U1.3", "chain": [{"series": "R1"}, {"to": "J1.1"}]}]
    spec, _res, diag = _run(draw)
    rec = _pose(diag, 0)
    moved = rec.features["leader_moved"]
    assert moved["followed"] is False and "draw[1]" in moved["note"]
    warns = draw_report_warnings(build_draw_report(spec, diag))
    assert any("did not follow" in w and "draw[0]" in w for w in warns), warns


def test_follow_refuses_a_taken_spot_and_moves_nobody():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import _catalog_for

    spec, res, _diag = _run([_CHAIN_R1])
    parts = dict(res.parts)
    cat = _catalog_for(parse_spec(spec, strict=False), spec["_lib_symbols"])
    lead = (parts["R1"].at_mm, parts["R1"].rotation_deg)
    xy, why = user_place.follow(0, _PLACE_J1, parts, cat, lead, {}, ())
    assert why is None and xy is not None
    box = user_place.ink_box(parts["J1"], cat, xy)
    xy2, why2 = user_place.follow(0, _PLACE_J1, parts, cat, lead, {"X9": box}, ())
    assert xy2 is None and "X9" in why2
    mid = ((box[0] + box[2]) / 2.0, box[1] - 5.0), ((box[0] + box[2]) / 2.0, box[3] + 5.0)
    xy3, why3 = user_place.follow(0, _PLACE_J1, parts, cat, lead, {}, [mid])
    assert xy3 is None and "wire" in why3


# --- a chain that declined only because of where it sat in the list ---------------

_PLACE_R2 = {"place": "R2", "relative_to": "U1", "side": "right", "gap_mm": 5.08,
             "align": "pin:U1.3=R2.1", "rotation": 90}
_CHAIN_A = {"anchor": "U1.3", "chain": [{"series": "R1"}]}
_CHAIN_B = {"anchor": "U1.4", "override": True, "chain": [{"series": "R2"}]}


def test_an_order_bound_chain_is_posed_on_the_second_pass_and_says_so():
    """R2 is placed across chain A's run; chain B (later in the list) re-poses R2
    out of the way. A used to decline; listing B first made it pose."""
    spec, res, diag = _run([_PLACE_R2, _CHAIN_A, _CHAIN_B])
    rec = _pose(diag, 1)
    assert rec.decision == "posed" and "ORDER-BOUND" in rec.rationale
    assert "R2" in rec.features["order_bound"]
    assert not [r for r in diag.records if r.component == "user_pose"
                and r.subject == "draw[1]" and r.decision == "declined"]
    report = build_draw_report(spec, diag)
    assert report["counts"]["declined"] == 0 and report["entries"][1]["order_bound"]
    engaged = [e["owns_refs"] for e in res.layer2["engaged"] if e["template"] == "user_pose"]
    assert [] not in engaged and ["R1"] in engaged


def test_an_order_bound_list_emits_what_the_reordered_list_emits():
    a = _at(_run([_PLACE_R2, _CHAIN_A, _CHAIN_B])[1], "U1", "R1", "R2", "J1")
    b = _at(_run([_PLACE_R2, _CHAIN_B, _CHAIN_A])[1], "U1", "R1", "R2", "J1")
    assert a == b


def test_a_chain_that_still_collides_keeps_its_first_decline_record():
    """Nothing after it clears the way ⇒ the retry leaves no trace."""
    blocked = {"anchor": "U1.3", "chain": [{"series": "R1"}]}
    later = {"anchor": "U1.4", "chain": [{"series": "R2", "gap_mm": 30.48}]}
    place = {**_PLACE_R2, "place": "J1", "align": "pin:U1.3=J1.1", "rotation": 0}
    diag = _run([place, blocked, later])[2]
    recs = [r for r in diag.records if r.component == "user_pose" and r.subject == "draw[1]"]
    if recs[-1].decision != "declined":
        pytest.skip("J1 does not block chain A on this frame")
    assert len(recs) == 1 and "ORDER-BOUND" not in recs[0].rationale
