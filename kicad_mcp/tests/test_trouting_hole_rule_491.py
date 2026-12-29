"""#491 — Trouting keeps the board's hole rule beside a plated pad with a thin ring.

Trouting 0.5.1 always keeps ``min_hole_clearance`` from an unplated hole and from a via,
but from a plated pad only when the board carries a custom ``hole_clearance`` rule. A
mounting hole drawn as a plated pad with no ring then gets a track 0.2 mm from its
copper, which is 0.2 mm from the hole under a 0.25 mm rule (four of the 50 pr50 boards).
"""
from __future__ import annotations

import json

import pytest
from silkrein.route.autorouter import external
from silkrein.route.autorouter.trouting_holes import RULE_NAME, state_hole_rule

BOARD = """(kicad_pcb
\t(version 20241229)
\t(generator "pcbnew")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(5 "F.SilkS" user)
\t\t(25 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "SIG")
\t(footprint "t:H"
\t\t(layer "F.Cu")
\t\t(at 10 10)
\t\t(property "Reference" "H1" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" {kind} circle (at 0 0) (size {size} {size}) (drill {drill}) (layers "*.Cu" "*.Mask"))
\t)
\t(footprint "t:A"
\t\t(layer "F.Cu")
\t\t(at 4 {y})
\t\t(property "Reference" "J1" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "SIG"))
\t)
\t(footprint "t:B"
\t\t(layer "F.Cu")
\t\t(at 16 {y})
\t\t(property "Reference" "J2" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "SIG"))
\t)
\t(gr_rect (start 0 0) (end 20 20) (stroke (width 0.05) (type default)) (fill no)
\t\t(layer "Edge.Cuts"))
)
"""


def _board(tmp_path, *, size=3.0, drill=3.0, kind="thru_hole", clearance=0.2, hole=0.25, dru=None):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD.format(size=size, drill=drill, kind=kind, y=10.0))
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {
            "min_hole_clearance": hole, "min_clearance": 0.0, "min_track_width": 0.2,
            "min_copper_edge_clearance": 0.3, "min_via_diameter": 0.5,
            "min_through_hole_diameter": 0.3, "min_via_annular_width": 0.1}}},
        "net_settings": {"classes": [{"name": "Default", "clearance": clearance,
                                      "track_width": 0.25, "via_diameter": 0.6,
                                      "via_drill": 0.3}]}}))
    if dru is not None:
        pcb.with_suffix(".kicad_dru").write_text(dru)
    return pcb


def _dru(pcb):
    p = pcb.with_suffix(".kicad_dru")
    return p.read_text() if p.exists() else None


def test_a_plated_hole_without_a_ring_gets_the_boards_rule(tmp_path):
    pcb = _board(tmp_path)
    assert state_hole_rule(pcb) == {"mm": 0.25, "pads": ["H1.1"]}
    assert _dru(pcb).startswith("(version 1)")
    assert RULE_NAME in _dru(pcb) and "(constraint hole_clearance (min 0.25mm))" in _dru(pcb)


@pytest.mark.parametrize("why", [
    {"size": 3.2},                  # a 0.1 mm ring: ring plus clearance covers the rule
    {"kind": "np_thru_hole"},       # Trouting keeps the rule there by itself
    {"clearance": 0.25},            # the class clearance is the rule already
    {"hole": 0.0},                  # the board asks nothing
])
def test_a_board_that_does_not_need_it_is_left_as_it_was(tmp_path, why):
    pcb = _board(tmp_path, **why)
    assert state_hole_rule(pcb) is None and _dru(pcb) is None


def test_the_boards_own_rules_still_win(tmp_path):
    """KiCad takes the last rule that matches, so the board-wide one goes first."""
    own = '# mine\n(version 1)\n(rule "mine" (constraint clearance (min 0.3mm)))\n'
    pcb = _board(tmp_path, dru=own)
    assert state_hole_rule(pcb)
    text = _dru(pcb)
    assert text.index(RULE_NAME) < text.index('"mine"') and text.count("(version 1)") == 1
    assert text.startswith("# mine\n(version 1)")


def test_a_board_that_states_a_hole_rule_is_not_given_another(tmp_path):
    own = '(version 1)\n(rule "h" (constraint hole_clearance (min 0.4mm)))\n'
    pcb = _board(tmp_path, dru=own)
    assert state_hole_rule(pcb) is None and _dru(pcb) == own


def test_the_adapter_states_it_on_its_copy_and_says_so(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    staged = _board(work)
    out = external._trouting_prepare(staged, work, {})
    assert out["hole_rule_stated"] == {"mm": 0.25, "pads": ["H1.1"]}
    # never beside a board that is not the router's own copy
    theirs = _board(tmp_path)
    assert "hole_rule_stated" not in external._trouting_prepare(theirs, work, {})
    assert _dru(theirs) is None


def test_trouting_routes_past_a_bare_plated_hole_inside_the_rule(tmp_path):
    backend = external.make_backend(next(s for s in external.BUILTIN_SPECS if s.name == "trouting"))
    ok, reason = backend.available()
    if not ok:
        pytest.skip(reason)
    from silkrein.core.drc import run_drc
    pcb, out = _board(tmp_path), tmp_path / "out.kicad_pcb"
    res = backend.route_pcb(pcb, out, options={"tries": 1, "jobs": 1}, timeout_s=300)
    assert res.ok, res.reason
    kinds = [v["type"] for v in run_drc(out, schematic_parity=False).report["violations"]
             if v["severity"] == "error"]
    assert "hole_clearance" not in kinds, kinds
    assert _dru(out) is None                    # the user's board gains no rule
