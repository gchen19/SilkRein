"""#164 — a solved impedance width has an upper bound in ``recommend_stackup``.

The width solve refuses a trace narrower than the fab's floor and had nothing
on the other side: 50 ohm on the 1.6 mm 2-layer stackup solves to 2.8 mm, and
the candidate reported the target ``met`` on a 40 x 30 mm board whose widest
pad on that net is 1.7 mm. The recommender now holds each solved single-ended
width against a ceiling and refuses it as ``above_practical_width``.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.stackup_recommend import (
    WIDTH_CEILING_BOARD_FRACTION,
    WIDTH_CEILING_DEFAULT_MM,
    _width_ceiling,
    recommend_stackup,
)

from .test_bga_escape_2550 import _stock

SPEC = Path(__file__).resolve().parent / "datasets" / "stackup_164" / "sensor_node.spec.json"
pytestmark = pytest.mark.skipif(
    not _stock(), reason="KiCad stock libraries / kicad-cli not installed")


def _spec(**board) -> dict:
    spec = json.loads(SPEC.read_text())
    spec["board"] = {**spec["board"],
                     "impedance_targets": [{"net": "SDA", "z0": 50}], **board}
    return spec


def _by_name(res: dict) -> dict[str, dict]:
    return {c["name"]: c for c in res["candidates"]}


def _target(cand: dict) -> dict:
    (t,) = cand["checks"]["impedance"]["targets"]
    return t


def test_the_issues_spec_refuses_the_two_layer_candidate_with_the_width():
    res = recommend_stackup(_spec())
    assert res["ok"]
    two = _by_name(res)["JLC-2L-1.6"]
    check, t = two["checks"]["impedance"], _target(two)
    assert check["status"] == "not_met"
    assert t["status"] == "above_practical_width" and t["feasible"] is False
    assert t["width_mm"] is None and t["required_width_mm"] == pytest.approx(2.802, abs=0.02)
    # SDA reaches two pin headers (1.7 mm round lands), an 0603, an SOIC, an LGA
    assert (t["width_ceiling_mm"], t["width_ceiling_source"]) == (1.7, "widest_pad")
    for text in ("above_practical_width", f"{t['required_width_mm']:g} mm",
                 "widest pad of SDA", "1.7 mm"):
        assert text in check["detail"], text
    # a hard check: counted, stated, and ranked below every candidate that solves
    assert two["hard_checks_not_met"] == 1
    assert any(s.startswith("impedance: SDA: above_practical_width")
               for s in two["does_not_satisfy"])
    met = [c for c in res["candidates"] if c["checks"]["impedance"]["status"] == "met"]
    assert met and max(c["rank"] for c in met) < two["rank"]


def test_four_layer_candidates_stay_met_and_carry_the_ceiling_they_passed():
    res = recommend_stackup(_spec())
    widths = {}
    for name in ("JLC04161H-7628", "JLC04161H-3313", "JLC04161H-2116"):
        cand = _by_name(res)[name]
        t = _target(cand)
        assert cand["checks"]["impedance"]["status"] == "met", name
        assert t["status"] == "solved" and t["feasible"] is True
        assert 0.155 <= t["width_mm"] <= 0.35
        assert (t["width_ceiling_mm"], t["width_ceiling_source"]) == (1.7, "widest_pad")
        widths[name] = t["width_mm"]
    assert _by_name(res)["JLC04161H-7628"]["rank"] == 1
    # the NARROWEST land of SDA is the 0.35 mm LGA pad: a line wider than that
    # (0.39 mm on the 6-layer 2116) necks into it and is not refused
    six = _target(_by_name(res)["JLC06161H-2116"])
    assert six["status"] == "solved" and six["width_mm"] > 0.35


def test_the_ceiling_falls_back_to_the_board_then_to_a_stated_constant():
    spec = _spec()
    orphan = copy.deepcopy(spec)                 # a target on a net no part is on
    orphan["nets"].append({"name": "RF_FEED", "nodes": []})
    orphan["board"]["impedance_targets"] = [{"net": "RF_FEED", "z0": 50}]
    t = _target(_by_name(recommend_stackup(orphan))["JLC-2L-1.6"])
    assert t["status"] == "above_practical_width"
    assert t["width_ceiling_source"] == "board_fraction"
    assert t["width_ceiling_mm"] == pytest.approx(WIDTH_CEILING_BOARD_FRACTION * 30.0)
    assert "30 mm short side" in t["reason"]

    assert _width_ceiling({"ok": True, "parts": {}, "footprints": {},
                           "board": {"size_mm": None}}, "X")[:2] == (
        WIDTH_CEILING_DEFAULT_MM, "default")
    assert _width_ceiling({"ok": False, "reason": "unreadable"}, "X")[:2] == (
        WIDTH_CEILING_DEFAULT_MM, "default")


def test_pad_tables_are_read_in_both_of_their_forms():
    ctx = {"ok": True, "board": {"size_mm": [40.0, 30.0]},
           "parts": {"U1": {"3": "N", "9": "N", "1": "OTHER"}, "R1": {"2": "N"}},
           "footprints": {
               "qfn": {"refs": ["U1"],
                       "pad_rows": [{"pads": "1-4", "at": [0, 0], "step": [0.5, 0],
                                     "size": [0.25, 0.8]}],
                       "pads": {"9": [0, 0, 2.0, 2.0], "9#2": [1, 1, 0.4, 0.4]}},
               "r": {"refs": ["R1"], "pads": {"1": [-1, 0, 0.8, 0.95],
                                               "2": [1, 0, 0.8, 0.95]}}}}
    mm, basis, text = _width_ceiling(ctx, "N")
    assert (mm, basis) == (2.0, "widest_pad")
    assert "U1.9" in text and "narrowest 0.25 mm" in text and "4 pads" in text


def test_mcp_seam_reports_the_refusal():
    from kicad_mcp.server import mcp
    spec = _spec()
    res = asyncio.run(mcp.call_tool("recommend_stackup", {"spec": spec}))
    got = res[1] if isinstance(res, tuple) else json.loads(res[0].text)
    assert got == json.loads(json.dumps(recommend_stackup(spec)))
    assert _target(_by_name(got)["JLC-2L-1.6"])["status"] == "above_practical_width"
