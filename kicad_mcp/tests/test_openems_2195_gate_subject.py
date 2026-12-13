"""Issue SR-2195 — the synthesizer emitted the radiator as board-level
``gr_poly``, so ``openems_antenna_gate(antenna_ref="AE1")`` found no
footprint, **3 of the 4 static rules reported ``skipped``** and the verdict
said nothing about it at the top level. The |S11| half did its job; the rule
half the docstring sells was a no-op on the generator's own output.

Two halves. The emitter wraps the radiator in footprint ``AE1`` — the same
rectangles at the same coordinates — declaring the substrate it was tuned on
(SR-745 convention) and the keepout it recommends on ``Dwgs.User``, so every
rule has a subject. The gate lists ``rules_skipped`` at the top level, says
whether the subject was found, and refuses a designator that owns no copper
before any solve. No solver.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.openems.antenna_gate import antenna_gate
from kicad_mcp.openems.ifa_geometry import ANTENNA_REF, emit_ifa_board
from tests.test_openems_ifa import _dims, _layout

F0 = 2.45e9


def _result():
    d = _dims()
    return {"dims": d, "layout": _layout(d),
            "setup": {"eps_r": 4.4, "h_mm": 0.8, "f0_hz": F0},
            "loss_model": {"loss_tangent": 0.02}}


@pytest.fixture
def board(tmp_path):
    return emit_ifa_board(_result(), tmp_path / "ifa.kicad_pcb")


def test_the_radiator_is_a_footprint_with_the_same_copper(board):
    text = Path(board["path"]).read_text()
    lay = _layout(_dims())
    assert board["antenna_ref"] == ANTENNA_REF == "AE1"
    assert board["footprint"] == "kicad_mcp:IFA_2450MHz_straight"
    assert '(footprint "kicad_mcp:IFA_2450MHz_straight"' in text
    assert '(property "Reference" "AE1"' in text
    def rect_pts(rect):
        x1, y1, x2, y2 = rect
        return f"(xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2})"

    poly_re = r'\(fp_poly \(pts ((?:\(xy [^)]+\) ?)+)\).*?\(layer "([^"]+)"\)'
    polys = re.findall(poly_re, text)
    on_cu = [pts.strip() for pts, layer in polys if layer == "F.Cu"]
    # The radiator above the ground edge: arm(s), the short and the tap from
    # one trace width above the edge up — the first width above the edge is
    # a pad (2 = GND at the short, 1 = RF_ANT at the tap), and the footprint
    # is a net tie between them, so DRC reads the netless copper as the
    # antenna rather than as a short. The feed microstrip and the short's via
    # landing run over the counterpoise and stay board-level copper (the
    # keepout rules read every piece of footprint copper as radiator).
    w, ky = 0.6, lay["y_gnd_mm"]
    assert len(on_cu) == len(lay["arm_rects"]) + 2
    short_above = (lay["short"][0], round(ky + w, 6), lay["short"][2], lay["short"][3])
    tap_above = (lay["feed_tap"][0], round(ky + w, 6), lay["feed_tap"][2], lay["feed_tap"][3])
    for rect in (*lay["arm_rects"], short_above, tap_above):
        assert rect_pts(rect) in on_cu
    assert '(net_tie_pad_groups "1,2")' in text
    x_feed = round((lay["feed_tap"][0] + lay["feed_tap"][2]) / 2, 6)
    x_short = round((lay["short"][0] + lay["short"][2]) / 2, 6)
    y_pad = round(ky + w / 2, 6)
    assert (f'(pad "1" smd rect (at {x_feed} {y_pad}) (size {w} {w}) '
            f'(layers "F.Cu") (net 1 "RF_ANT")') in text
    assert (f'(pad "2" smd rect (at {x_short} {y_pad}) (size {w} {w}) '
            f'(layers "F.Cu") (net 2 "GND")') in text
    gr_re = (r'\(gr_poly \(pts ((?:\(xy [^)]+\) ?)+)\)'
             r'.*?\(layer "F.Cu"\) \(net (\d)\)')
    board_cu = re.findall(gr_re, text)
    assert sorted(board_cu) == sorted([(rect_pts(lay["feed_ms"]), "1"),
                                       (rect_pts(lay["short_via"]), "2")])
    # The footprint sits at the origin unrotated, so local == board coords.
    assert re.search(r'\(footprint "kicad_mcp:IFA[^"]*"\s+\(layer "F.Cu"\)'
                     r'\s+\(uuid "[^"]+"\)\s+\(at 0 0\)', text)
    # The keepout it recommends, on Dwgs.User, equals the keepout it draws.
    hint = [pts.strip() for pts, layer in polys if layer == "Dwgs.User"]
    assert len(hint) == 1
    ky, bl, bw = lay["y_gnd_mm"], lay["board_l_mm"], lay["board_w_mm"]
    assert hint[0] == f"(xy 0 {ky}) (xy {bl} {ky}) (xy {bl} {bw}) (xy 0 {bw})"


def test_the_footprint_declares_the_substrate_it_was_tuned_on(board):
    from kicad_mcp.analysis.antenna_substrate import resolve_reference_substrate
    declared, lib_id = resolve_reference_substrate(board["path"], "AE1")
    assert lib_id == "kicad_mcp:IFA_2450MHz_straight"
    assert declared is not None
    assert declared.dielectric_mm == 0.8 and declared.eps_r == 4.4
    assert declared.board_mm == pytest.approx(0.87)         # 0.8 + 2 × 35 µm
    assert declared.f0_hz == F0 and declared.stackup == "2-layer"
    assert "openems_synthesize_ifa" in declared.source


def test_all_four_static_rules_run_and_pass_on_the_emitted_board(board):
    """The point of the issue: the generator's output is now a board the
    gate's rule half can grade, and it grades clean."""
    r = antenna_gate(board["path"], antenna_ref=board["antenna_ref"], f0_hz=F0,
                     rules_only=True, write_verdict=False)
    assert r["ok"], r.get("error")
    assert r["subject"]["found"] is True and r["subject"]["radiator_graphics"] == 3
    assert r["rules_skipped"] == []
    assert {n: v["status"] for n, v in r["rules"].items()} == {
        "antenna_keepout_declared": "pass",
        "antenna_keepout_matches_footprint": "pass",
        "antenna_keepout_clear": "pass",
        "antenna_reference_substrate": "pass",
    }


def test_a_designator_that_owns_no_copper_is_said_so_at_the_top_level(board, monkeypatch):
    """The eval's case: ``AE1`` matched nothing and 3 of 4 rules skipped
    silently. The solve still runs (a hand-drawn trace antenna has no
    footprint to name), but the top level says what was not graded."""
    from kicad_mcp.openems import run as run_mod
    from tests.test_antenna_gate import _series, _sweep_result
    from tests.util.rebind import rebind_everywhere

    r = antenna_gate(board["path"], antenna_ref="AE9", f0_hz=F0,
                     rules_only=True, write_verdict=False)
    assert r["ok"] is True and r["stage"] == "rules"
    assert r["subject"]["found"] is False
    assert set(r["rules_skipped"]) == {"antenna_keepout_declared",
                                       "antenna_keepout_matches_footprint",
                                       "antenna_reference_substrate"}
    assert r["warnings"][0].startswith("antenna_ref 'AE9' matches no copper")
    assert "3 of 4 static rules" in r["warnings"][0] and "SR-2195" not in r["warnings"][0]

    # With a solve: the |S11| half is graded and the report still carries
    # the skipped rules beside `passed`. (It is not a PASS here: from AE9's
    # point of view AE1's pads are foreign copper inside the keepout, and
    # `antenna_keepout_clear` says so — which is right.)
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      lambda *a, **k: _sweep_result(_series(F0, 50.0), F0))
    r = antenna_gate(board["path"], antenna_ref="AE9", f0_hz=F0,
                     port={"at": [1.0, 1.0], "width_mm": 1.0, "axis": "x"},
                     write_verdict=False)
    assert r["ok"] and "s11" in r and r["stage"] == "verdict"
    assert r["subject"]["found"] is False and len(r["rules_skipped"]) == 3
    assert any("|S11| half only" in w for w in r["warnings"])
    assert any("antenna_keepout_clear" in reason for reason in r["reasons"])


def test_the_eval_s_board_shape_reports_the_three_skipped_rules(board, tmp_path):
    """A board whose radiator is board-level graphics only (the pre-SR-2195
    emitter) has no subject for ``AE1`` either."""
    text = Path(board["path"]).read_text()
    stripped = re.sub(r'\t\(footprint "kicad_mcp:IFA.*?\n\t\)\n', "", text,
                      flags=re.DOTALL)
    assert '(footprint "' not in stripped
    old = tmp_path / "old_style.kicad_pcb"
    old.write_text(stripped)
    r = antenna_gate(old, antenna_ref="AE1", f0_hz=F0, rules_only=True,
                     write_verdict=False)
    assert r["ok"] is True and r["subject"]["found"] is False
    assert len(r["rules_skipped"]) == 3


def test_the_top_level_lists_skipped_rules_when_the_subject_is_found(tmp_path):
    """A legitimately skipped rule (no Dwgs.User hint) is not a refusal, but
    it is visible without opening every rule."""
    b = emit_ifa_board(_result(), tmp_path / "ifa.kicad_pcb")
    text = Path(b["path"]).read_text()
    no_hint = re.sub(r'\t\t\(fp_poly \(pts [^\n]*\(layer "Dwgs.User"\)[^\n]*\n', "", text)
    assert "Dwgs.User" not in no_hint
    p = tmp_path / "no_hint.kicad_pcb"
    p.write_text(no_hint)
    r = antenna_gate(p, antenna_ref="AE1", f0_hz=F0, rules_only=True,
                     write_verdict=False)
    assert r["ok"] is True and r["subject"]["found"] is True
    assert r["rules_skipped"] == ["antenna_keepout_matches_footprint"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli absent")
def test_kicad_parses_the_emitted_footprint(board, tmp_path):
    out = tmp_path / "drc.json"
    cp = subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json",
                         "--severity-error", "-o", str(out), board["path"]],
                        capture_output=True, text=True, timeout=120, check=False)
    assert cp.returncode == 0 or out.exists(), cp.stderr[-400:]
    assert out.exists()
