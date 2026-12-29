"""#831 — a board that states no ``impedance_solve`` gets its trace widths solved
on the fab's published stackup, and is told so.

Before, the default kept the stated width and moved the dielectric: 50 ohm at
0.5 mm on ``jlcpcb_4layer`` was built on 0.278 / 1.086 / 0.0994 mm, which JLCPCB
does not list. Now it is 0.155 mm on JLC04161H-3313 as published.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec import (
    BoardSpec,
    parse_board_spec,
    resolve_stackup,
    validate_against_fab,
)

RF_WIDE = {"net": "RF", "z0": 50, "width_mm": 0.5}
JLC4 = {"layers": 4, "fab_profile": "jlcpcb_4layer"}


def _board(*targets, **over) -> dict:
    return {**JLC4, "controlled_impedance": True, "impedance_targets": list(targets), **over}


def _build(out, board: dict, amps: float | None = None, names=("RF", "SIG")) -> dict:
    """Two nets between two 0603 resistors; ``amps`` is declared on the first."""
    spec = {
        "parts": [{"ref": f"R{i}", "value": "1k", "footprint": "0603",
                   "at_mm": [100 + 15 * i, 50]} for i in (1, 2)],
        "nets": [{"name": n, "nodes": [["R1", str(p)], ["R2", str(p)]]}
                 for p, n in enumerate(names, 1)],
        "board": board}
    if amps:
        spec["nets"][0]["current_a"] = amps
    res = build_project(spec, str(out), project_name="b", schematic=False, place_board=False)
    assert res["ok"], res.get("reason")
    return res


def _class_of(out, net: str) -> dict:
    ns = json.loads((out / "b.kicad_pro").read_text())["net_settings"]
    name = {p["pattern"]: p["netclass"] for p in ns["netclass_patterns"]}.get(net, "Default")
    return {c["name"]: c for c in ns["classes"]}[name]


def _about(res: dict, text: str) -> list[str]:
    return [w for w in res["warnings"] if text in w]


def test_the_parsed_and_the_constructed_default_agree():
    assert BoardSpec().impedance_solve == parse_board_spec({}).impedance_solve == "width"
    assert parse_board_spec({"impedance_solve": None}).impedance_solve == "width"


def test_unset_solves_the_width_on_the_published_stackup_and_says_so(tmp_path):
    res = _build(tmp_path, _board(RF_WIDE))
    st = res["stackup"]
    assert (st["published_stackup"], st["modified_by"], st["entry"]) == (
        True, [], "JLC04161H-3313")
    [t] = res["controlled_impedance"]["targets"]
    assert (t["requested_width_mm"], t["width_mm"]) == (0.5, 0.155)
    assert t["achieved_z0_ohm"] == pytest.approx(50, abs=0.1)
    assert _class_of(tmp_path, "RF")["track_width"] == 0.155
    [said] = _about(res, "width_mm 0.5 is not used")
    assert "0.155 mm gives 50" in said and "impedance_solve: 'height'" in said
    assert resolve_stackup(parse_board_spec(_board(RF_WIDE))) == resolve_stackup(
        parse_board_spec(JLC4))


def test_height_on_request_keeps_the_width_and_warns_of_the_custom_stackup(tmp_path):
    res = _build(tmp_path, _board(RF_WIDE, impedance_solve="height"))
    assert _class_of(tmp_path, "RF")["track_width"] == 0.5
    assert res["stackup"]["published_stackup"] is False
    assert _about(res, "custom stackup") and _about(res, "not symmetric")


def test_a_width_under_the_boards_rule_but_not_the_fabs_names_the_rule(tmp_path):
    """60 ohm needs 0.102 mm: under the 0.127 mm rule, over JLCPCB's 0.09 mm."""
    res = _build(tmp_path / "a", _board({"net": "RF", "z0": 60}))
    [t] = res["controlled_impedance"]["targets"]
    assert (t["status"], t["width_mm"], t["required_width_mm"]) == (
        "below_width_floor", None, 0.102)
    assert t["fab_min_track_width_mm"] == 0.09
    [said] = _about(res, "is NOT met")
    assert "0.127 mm, which is 54.75 ohm" in said
    assert "min_track_width_mm: 0.102" in said
    assert [w["status"] for w in validate_against_fab(
        parse_board_spec(_board({"net": "RF", "z0": 60})))["warnings"]
        if w["rule"] == "impedance width"] == ["below_width_floor"]
    # what it names works
    took = _build(tmp_path / "b", _board({"net": "RF", "z0": 60},
                                         design_rules={"min_track_width_mm": 0.102}))
    assert took["controlled_impedance"]["targets"][0]["width_mm"] == 0.102


def test_a_width_under_the_fabs_own_minimum_does_not_suggest_the_rule(tmp_path):
    res = _build(tmp_path, _board({"net": "RF", "z0": 75}))
    [said] = _about(res, "is NOT met")
    assert "min_track_width_mm: " not in said and "fab_stackup" in said
    assert not [c for c in _class_names(tmp_path) if c.startswith("Z75")]


def _class_names(out) -> list[str]:
    ns = json.loads((out / "b.kicad_pro").read_text())["net_settings"]
    return [c["name"] for c in ns["classes"]]


def test_a_width_narrower_than_the_declared_current_needs_is_said(tmp_path):
    res = _build(tmp_path, _board(RF_WIDE), amps=3.0)
    [said] = _about(res, "declares 3 A")
    assert "1.367 mm" in said and "0.155 mm, the width its impedance target gives" in said
    assert "does not carry the current" in said


def test_a_width_that_carries_the_current_is_not_warned_about(tmp_path):
    assert not _about(_build(tmp_path, _board(RF_WIDE), amps=0.1), "declares")


def test_a_refused_target_leaves_the_current_its_own_class(tmp_path):
    _build(tmp_path, _board({"net": "RF", "z0": 75}), amps=3.0)
    assert _class_of(tmp_path, "RF")["name"].startswith("Current_")


def test_a_declared_pair_is_solved_for_width_and_gap(tmp_path):
    """The generic pair class has a 0.25 mm gap. The height solve held it; the
    default starts from the fab's clearance and solves the width there."""
    pair = {"pair": ["LANE_P", "LANE_N"], "zdiff": 90}
    got = {}
    for mode in ("height", None):
        out = tmp_path / str(mode)
        res = _build(out, _board(pair, **({"impedance_solve": mode} if mode else {})),
                     names=("LANE_P", "LANE_N"))
        assert res["stackup"]["published_stackup"] is True      # neither moves a layer
        cls = _class_of(out, "LANE_P")
        got[mode] = (cls["diff_pair_width"], cls["diff_pair_gap"])
    assert got == {"height": (0.165, 0.25), None: (0.138, 0.15)}


@pytest.mark.parametrize("board", [JLC4, {**JLC4, "controlled_impedance": True}, {"layers": 2}])
def test_a_board_with_no_target_does_not_depend_on_the_solve(tmp_path, board):
    _build(tmp_path / "unset", board)
    _build(tmp_path / "height", {**board, "impedance_solve": "height"})
    for ext in ("kicad_pcb", "kicad_pro", "kicad_dru"):
        a, b = (tmp_path / d / f"b.{ext}" for d in ("unset", "height"))
        assert a.exists() == b.exists()
        assert not a.exists() or a.read_bytes() == b.read_bytes(), ext
