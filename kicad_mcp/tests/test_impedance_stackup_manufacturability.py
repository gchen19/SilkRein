"""SR-493 — a controlled-impedance back-solve must not emit an unbuildable board.

``board.controlled_impedance`` back-solves the dielectric heights until each
``impedance_targets`` net hits its Z0. Nothing else bounded the result, so a
plausible request — 50 Ω at 0.4 mm width on 2 layers — was satisfied by deleting
the board down to 0.31 mm, silently. Rigid FR4 is not made that thin.

The request is not obviously silly: on a normal 1.6 mm 2-layer board 50 Ω
microstrip needs 2.75 mm of width, unusable next to a fine-pitch pad, so a
narrow width is exactly what a user reaches for.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.board_spec import (
    FAB_PROFILES,
    parse_board_spec,
    solve_impedance_stackup,
    validate_against_fab,
)


def _board_raw(**over):
    raw = {"layers": 2, "size_mm": [20.0, 20.0], "origin_mm": [0.0, 0.0],
           "fab_profile": "jlcpcb_2layer", "controlled_impedance": True,
           "impedance_solve": "height",      # the default before #831: what this file is about
           "impedance_targets": [{"net": "RF", "z0": 50, "width_mm": 0.4}]}
    raw.update(over)
    return raw


# --- every profile declares a laminate floor --------------------------------

def test_every_profile_has_a_board_thickness_floor():
    for key, profile in FAB_PROFILES.items():
        assert profile.min_board_thickness_mm > 0.0, key
        # No rigid FR4 process laminates below 0.4 mm; a polyimide film is its own floor.
        if not key.startswith("flex"):
            assert profile.min_board_thickness_mm >= 0.4, key


# --- the reported failure now refuses at parse time -------------------------

def test_unbuildable_backsolve_is_refused_at_parse_time():
    with pytest.raises(ValueError) as exc:
        parse_board_spec(_board_raw())
    msg = str(exc.value)
    assert "board thickness" in msg
    assert "0.4mm fab minimum" in msg
    # names the cause...
    assert "controlled_impedance back-solve" in msg
    # ...and the fix: the width that WOULD work at the laminate floor
    assert "needs ~" in msg and "of width" in msg


def test_refusal_names_a_wider_achievable_width():
    """The suggestion has to be actionable, i.e. wider than what was asked."""
    with pytest.raises(ValueError) as exc:
        parse_board_spec(_board_raw())
    import re
    m = re.search(r"needs ~([\d.]+)mm of width \(not ([\d.]+)mm\)", str(exc.value))
    assert m, str(exc.value)
    achievable, asked = float(m.group(1)), float(m.group(2))
    assert achievable > asked


# --- validate_against_fab reports it as a hard violation --------------------

def test_validate_against_fab_flags_the_thickness():
    board = parse_board_spec(_board_raw(), validate_fab=False)
    report = validate_against_fab(board)
    assert not report["ok"]
    thickness = [v for v in report["violations"] if v["rule"] == "board thickness"]
    assert len(thickness) == 1
    assert thickness[0]["severity"] == "error"
    assert thickness[0]["minimum"] == 0.4
    assert thickness[0]["requested"] < 0.4


# --- the solver itself warns + reports manufacturability --------------------

def test_solve_impedance_stackup_warns_and_reports():
    board = parse_board_spec(_board_raw(), validate_fab=False)
    res = solve_impedance_stackup(board)
    assert res["manufacturable_thickness"] is False
    assert res["min_board_thickness_mm"] == 0.4
    assert res["thickness_mm"] < 0.4
    assert any("BELOW" in w and "laminate floor" in w for w in res["warnings"]), \
        res["warnings"]


def test_buildable_backsolve_stays_clean():
    """A 4-layer target lands on a normal stackup — no warning, no violation,
    and the manufacturability flag is True."""
    raw = _board_raw(layers=4, fab_profile="jlcpcb_4layer",
                     impedance_targets=[{"net": "RF", "z0": 50,
                                         "width_mm": 0.33}])
    board = parse_board_spec(raw)          # must NOT raise
    res = solve_impedance_stackup(board)
    assert res["manufacturable_thickness"] is True
    assert res["thickness_mm"] >= 0.4
    assert not [w for w in res["warnings"] if "laminate floor" in w]
    assert validate_against_fab(board)["ok"]


def test_no_impedance_targets_is_untouched():
    """Controlled impedance off ⇒ the base stackup ⇒ nothing to check."""
    board = parse_board_spec(_board_raw(controlled_impedance=False,
                                        impedance_targets=[]))
    assert validate_against_fab(board)["ok"]


# --- and the warning reaches the caller -------------------------------------

def test_build_project_surfaces_the_controlled_impedance_report(tmp_path: Path):
    """``build_project`` computed the back-solve report and then dropped it, so
    an agent checking ``result["warnings"]`` saw nothing at all."""
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [{"ref": "R1", "value": "10K", "footprint": "0402",
                   "symbol": "Device:R", "at_mm": [120.0, 100.0],
                   "pcb_at_mm": [5.0, 5.0]},
                  {"ref": "R2", "value": "10K", "footprint": "0402",
                   "symbol": "Device:R", "at_mm": [130.0, 100.0],
                   "pcb_at_mm": [15.0, 5.0]}],
        "nets": [{"name": "RF", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R1", "1"], ["R2", "2"]]}],
        # 4-layer: buildable, so the build succeeds and we can assert the
        # report is present rather than asserting on a raise.
        "board": {"layers": 4, "size_mm": [20.0, 20.0], "origin_mm": [0.0, 0.0],
                  "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                  "impedance_solve": "height",
                  "impedance_targets": [{"net": "RF", "z0": 50,
                                         "width_mm": 0.33}]},
    }
    res = build_project(spec=spec, out_dir=tmp_path, project_name="imp")
    assert res["ok"]
    ci = res["controlled_impedance"]
    assert ci["manufacturable_thickness"] is True
    assert [t["net"] for t in ci["targets"]] == ["RF"]
    assert ci["targets"][0]["achieved_z0_ohm"] == pytest.approx(50.0, abs=5.0)
