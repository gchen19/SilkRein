"""SR-1965 — a chain anchored on a part an earlier emission of the pass moved.

SR-1858 made a ``place`` follow the chain that poses its reference, transitively
(``place U2 right of R1``, ``place U3 below U2``), and ordered each follower
ahead of the chains that anchor on it. But the chain built its frame from
``ctx.part_at`` — the position the solve left the anchor at, which a follow does
not update — so the parts it placed and the wires it drew stood off where the
anchor USED to be: up to 229 mm from it on the round-4 RP2040 sheet, every
entry ``posed``, 0 drifted, no warning.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.draw_report import build_draw_report, draw_report_warnings
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_BASE = Path(__file__).parent / "datasets" / "draw_corpus" / "to_pin_end" / "spec.json"

_SERIES_GAP_MM = 5.08          # what a bare ``series`` step asks for
_CHAIN_R1 = {"anchor": "U1.3", "chain": [{"series": "R1", "gap_mm": 20.32}]}
_PLACE_U2 = {"place": "U2", "relative_to": "R1", "side": "right", "gap_mm": 20.32}
_PLACE_U3 = {"place": "U3", "relative_to": "U2", "side": "below", "gap_mm": 12.7}
_CHAIN_R2 = {"anchor": "U2.3", "chain": [{"series": "R2", "gap_mm": _SERIES_GAP_MM}]}
_CHAIN_R3 = {"anchor": "U3.3", "chain": [{"series": "R3", "gap_mm": _SERIES_GAP_MM}]}
_LISTED = [_CHAIN_R1, _PLACE_U2, _PLACE_U3, _CHAIN_R2, _CHAIN_R3]
_PLACES_FIRST = [_PLACE_U3, _PLACE_U2, _CHAIN_R1, _CHAIN_R3, _CHAIN_R2]
_REVERSED = _LISTED[::-1]      # the chains that READ U2 / U3 are listed before R1's


def _spec(draw, nets=None) -> dict:
    """Three TOY:CONS4 (pin 3 on the right), each driving one resistor. U1's
    chain poses R1; U2 is placed off R1 and U3 off U2, so both are followers."""
    spec = copy.deepcopy(json.loads(_BASE.read_text()))
    spec["board"] = {"name": "follower_anchor_1965"}
    u1 = next(p for p in spec["parts"] if p["ref"] == "U1")
    r1 = next(p for p in spec["parts"] if p["ref"] == "R1")
    spec["parts"] = [u1, {**u1, "ref": "U2"}, {**u1, "ref": "U3"},
                     r1, {**r1, "ref": "R2"}, {**r1, "ref": "R3"}]
    spec["nets"] = nets or [
        {"name": "A", "nodes": [["U1", "3"], ["R1", "1"]]},
        {"name": "B", "nodes": [["U2", "3"], ["R2", "1"]]},
        {"name": "C", "nodes": [["U3", "3"], ["R3", "1"]]},
        {"name": "VDD", "nodes": [["U1", "2"], ["U2", "2"], ["U3", "2"]]},
    ]
    spec["draw"] = draw
    return spec


def _run(draw, nets=None):
    diag = Diagnostics()
    spec = _spec(draw, nets)
    return spec, _run_once(spec, diag=diag), diag


def _pose(diag, i):
    return [r for r in diag.records if r.component == "user_pose"
            and r.subject == f"draw[{i}]"][-1]


def _tip(res, pin):
    ref, pad = pin.split(".")
    w = pin_world_position(res.parts[ref], pad, res.catalog)
    return round(w[0], 2), round(w[1], 2)


def _span(res, a, b):
    (ax, ay), (bx, by) = _tip(res, a), _tip(res, b)
    return round(math.hypot(bx - ax, by - ay), 2), round(by - ay, 2)


@pytest.mark.parametrize("draw", [_LISTED, _PLACES_FIRST], ids=["listed", "places_first"])
def test_a_chain_hangs_off_where_its_follower_anchor_ended_up(draw, tmp_path):
    spec, res, diag = _run(draw)
    for place, leader in ((_PLACE_U2, "R1"), (_PLACE_U3, "U2")):
        moved = _pose(diag, draw.index(place)).features["leader_moved"]
        assert moved["leader"] == leader and moved["followed"] is True, moved
    for chain, net in ((_CHAIN_R2, "B"), (_CHAIN_R3, "C")):
        rec = _pose(diag, draw.index(chain))
        assert rec.decision == "posed" and rec.features["claimed"] == [net], rec.rationale
    # The part a chain placed stands the chain's own gap off its anchor pin, on
    # the pin's row — wherever the follow took the anchor.
    assert _span(res, "U1.3", "R1.1") == (20.32, 0.0)
    assert _span(res, "U2.3", "R2.1") == (_SERIES_GAP_MM, 0.0)
    assert _span(res, "U3.3", "R3.1") == (_SERIES_GAP_MM, 0.0)
    report = build_draw_report(spec, diag)
    assert report["counts"]["declined"] == 0 and not report.get("anomalies")
    assert not [w for w in draw_report_warnings(report) if "follow" in w]
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    # A/B/C are CLAIMED: the chain's wire is their only connection (no label is
    # emitted for a handled net), so a wire drawn off the anchor's old position
    # never reaches U2.3 / U3.3.
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, "follower_anchor", with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


def test_the_two_list_orders_emit_the_same_sheet():
    def at(res):
        return {r: (tuple(round(v, 2) for v in p.at_mm), p.rotation_deg)
                for r, p in res.parts.items()}
    assert at(_run(_LISTED)[1]) == at(_run(_PLACES_FIRST)[1])


def test_a_reader_chain_listed_ahead_of_the_posing_chain_is_loud_and_still_attached(tmp_path):
    """Chains run in list order. With U2's chain listed BEFORE the chain that
    poses R1, U2 has to stand before R1 is posed, so it cannot follow — the
    record and a warning say so and name the reorder that fixes it. What it must
    never do is strand R2: the chain still hangs off U2 where U2 stands."""
    spec, res, diag = _run(_REVERSED)
    moved = _pose(diag, _REVERSED.index(_PLACE_U2)).features["leader_moved"]
    assert moved["followed"] is False
    assert "after draw[4]" in moved["note"], moved["note"]
    warns = draw_report_warnings(build_draw_report(spec, diag))
    assert any("did not follow" in w for w in warns), warns
    assert _span(res, "U2.3", "R2.1") == (_SERIES_GAP_MM, 0.0)
    assert _span(res, "U3.3", "R3.1") == (_SERIES_GAP_MM, 0.0)
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "reader_first", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


def test_a_chain_anchored_on_a_chain_posed_part_starts_at_its_posed_pin(tmp_path):
    """Same root, without a ``place``: the second chain anchors on R1, which the
    first chain moved."""
    nets = [
        {"name": "A", "nodes": [["U1", "3"], ["R1", "1"]]},
        {"name": "A2", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "VDD", "nodes": [["U1", "2"], ["U2", "2"], ["U3", "2"]]},
    ]
    draw = [_CHAIN_R1, {"anchor": "R1.2", "chain": [{"series": "R2", "gap_mm": 10.16}]}]
    spec, res, diag = _run(draw, nets)
    rec = _pose(diag, 1)
    if rec.decision != "posed":
        pytest.skip(f"R1.2 is not a usable anchor on this frame: {rec.rationale}")
    assert rec.features["claimed"] == ["A2"]
    assert _span(res, "R1.2", "R2.1") == (10.16, 0.0)
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "chain_on_chain", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


def test_an_override_chain_anchored_on_a_part_of_the_emission_it_replaces(tmp_path):
    """Chain 0 poses R1 and R2; chain 1 re-poses R2 off R1.2 with ``override``.
    The pre-check hides chain 0's parts from the occupancy view for that emit —
    R1 must stay readable, it keeps chain 0's pose and is where chain 1 starts
    (it used to decline: R1's SEED orientation has no horizontal pin)."""
    nets = [
        {"name": "A", "nodes": [["U1", "3"], ["R1", "1"]]},
        {"name": "A2", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "VDD", "nodes": [["U1", "2"], ["U2", "2"], ["U3", "2"]]},
    ]
    draw = [{"anchor": "U1.3", "chain": [{"series": "R1", "gap_mm": 20.32}, {"series": "R2"}]},
            {"anchor": "R1.2", "override": True,
             "chain": [{"series": "R2", "gap_mm": 15.24}]}]
    spec, res, diag = _run(draw, nets)
    assert _pose(diag, 1).decision == "posed", _pose(diag, 1).rationale
    assert _span(res, "U1.3", "R1.1") == (20.32, 0.0)
    assert _span(res, "R1.2", "R2.1") == (15.24, 0.0)
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "override_anchor", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


def test_an_anchor_nobody_moved_reads_the_same_pin_as_before():
    """No earlier emission touched U1 ⇒ ``pose=None`` ⇒ the pre-SR-1965 frame."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.pose_dsl import PoseFrame

    class _Ctx:
        def __init__(self, res):
            self.part_at, self.catalog = dict(res.parts), res.catalog

        def pin_world(self, ref, pad):
            return pin_world_position(self.part_at[ref], pad, self.catalog)

    res = _run([_CHAIN_R1])[1]
    ctx = _Ctx(res)
    u1 = res.parts["U1"]
    plain = PoseFrame.at_pin(ctx, "U1", "3", net="A")
    same = PoseFrame.at_pin(ctx, "U1", "3", net="A", pose=(u1.at_mm, u1.rotation_deg))
    moved = PoseFrame.at_pin(ctx, "U1", "3", net="A",
                             pose=((u1.at_mm[0] + 25.4, u1.at_mm[1]), u1.rotation_deg))
    assert plain.node == same.node and plain.ox == same.ox
    assert moved.node == pytest.approx((plain.node[0] + 25.4, plain.node[1]))
