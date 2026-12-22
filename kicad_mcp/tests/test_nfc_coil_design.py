"""``design_nfc_coil`` against textbook loops worked out here, and its refusals."""
from __future__ import annotations

import itertools
import json
import math
import shutil
import subprocess

import pytest
from silkroute.analysis.authoring.nfc_coil import (
    coil_figures,
    design_nfc_coil,
    emit_coil_board,
    spiral_path,
)

MU0 = 4e-7 * math.pi


def _square_loop_uh(side_mm: float, width_mm: float, thick_mm: float) -> float:
    """Grover: ``2 mu0 a / pi (ln(a / r) - 0.774)``, r the strip's GMR."""
    a, r = side_mm * 1e-3, 0.2235 * (width_mm + thick_mm) * 1e-3
    return 1e6 * 2 * MU0 * a / math.pi * (math.log(a / r) - 0.774)


def test_one_turn_is_the_textbook_square_loop():
    got = coil_figures((60.5, 60.5), 1, 0.5, 0.5, 35.0)
    # 60 mm on the centreline; the real turn stops one pitch short of closing.
    assert got["l_uh"] == pytest.approx(_square_loop_uh(60.0, 0.5, 0.035), rel=0.015)


def test_wide_apart_turns_add_and_tight_turns_square():
    """n tight turns approach n^2 L1; n turns can never exceed that."""
    one = coil_figures((60, 60), 1, 0.2, 0.2, 35.0)["l_uh"]
    four = coil_figures((60, 60), 4, 0.2, 0.2, 35.0)["l_uh"]
    assert 4 * one < four < 16 * one


@pytest.mark.parametrize(("outer", "turns", "trace", "gap"), [
    ((50, 50), 4, 0.5, 0.5), ((75, 45), 6, 0.5, 0.5), ((14, 14), 10, 0.2, 0.2),
    ((100, 25), 5, 0.5, 0.5), ((45, 30), 8, 0.5, 0.659),
])
def test_the_two_methods_agree_within_three_percent(outer, turns, trace, gap):
    got = coil_figures(outer, turns, trace, gap, 35.0)
    assert got["disagree_pct"] < 3.0 and got["agree"]


def test_inductance_is_smooth_in_the_gap():
    ls = [coil_figures((45, 30), 8, 0.5, 0.60 + 0.0013 * i, 35.0)["l_uh"] for i in range(40)]
    steps = [a - b for a, b in itertools.pairwise(ls)]
    assert min(steps) > 0 and max(steps) < 2 * min(steps)


def test_resistance_and_skin_depth_by_hand():
    got = coil_figures((50, 50), 4, 0.5, 0.5, 35.0)
    pts = spiral_path((50, 50), 4, 0.5, 0.5)
    wire = sum(math.dist(p, q) for p, q in itertools.pairwise(pts))
    # turn k at pitch 1: four sides of 49.5 - 2k, the first 1 longer (from k = 1,
    # it starts on the turn outside), the last 1 shorter
    assert wire == pytest.approx(16 * 49.5 - 8 * (0 + 1 + 2 + 3) + 3 - 4)
    assert got["r_dc_ohm"] == pytest.approx(1.724e-8 * wire / (0.5 * 35e-6), rel=1e-3)
    assert got["skin_depth_um"] == pytest.approx(17.95, abs=0.05)      # 66.1 mm / sqrt(f)
    assert got["r_ac_ohm"] > got["r_dc_ohm"]
    w = 2 * math.pi * 13.56e6
    assert got["q"] == pytest.approx(w * got["l_uh"] * 1e-6 / got["r_ac_ohm"], rel=2e-3)


@pytest.mark.parametrize("chip", [23.5, 50.0, 97.0])
def test_a_chip_capacitance_gets_a_coil_that_resonates_with_it(chip):
    got = design_nfc_coil([50, 30], chip_cap_pf=chip, c_stray_pf=2.0)
    assert got["ok"]
    total = (chip + 2.0 + got["tuning"]["external_pf"]) * 1e-12
    f = 1 / (2 * math.pi * math.sqrt(got["coil"]["l_uh"] * 1e-6 * total))
    assert f == pytest.approx(13.56e6, rel=1e-3)
    assert -0.02 <= got["tuning"]["external_pf"] < 0.15 * chip


@pytest.mark.parametrize(("kw", "word"), [
    ({}, "l_uh"), ({"l_uh": 2, "chip_cap_pf": 50}, "not both"),
    ({"turns": 2.5}, "whole number"), ({"turns": 40}, "close the middle"),
    ({"l_uh": -1}, "l_uh"), ({"l_uh": 0.01}, "over the"), ({"turns": 3, "trace_mm": 0}, "trace_mm"),
    ({"turns": 3, "outer_mm": [50]}, "outer_mm"), ({"turns": 3, "copper_um": "x"}, "copper_um"),
    ({"chip_cap_pf": 50e-12}, "picofarads"), ({"l_uh": 2e-6}, "microhenries"),
    ({"l_uh": 2000}, "microhenries"), ({"turns": 3, "f0_hz": 13.56}, "hertz"),
    ({"turns": 3, "copper_um": 0.035}, "micrometres"),
    ({"turns": 3, "out_pcb": "x.txt"}, "out_pcb"),
])
def test_bad_input_is_an_error_that_names_it(kw, word):
    got = design_nfc_coil(**{"outer_mm": [50, 30], **kw})
    assert got["ok"] is False and word in got["error"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli absent")
@pytest.mark.parametrize(("outer", "kw"), [
    ([50, 30], {"chip_cap_pf": 50}), ([14, 14], {"turns": 8, "trace_mm": 0.2, "gap_mm": 0.2}),
    ([40, 40], {"turns": 1}), ([60, 60], {"turns": 1, "trace_mm": 4})])
def test_the_emitted_coil_passes_drc_with_nothing_unconnected(tmp_path, outer, kw):
    from silkroute.authoring.project_file import ensure_project_file
    pcb, rep = tmp_path / "coil.kicad_pcb", tmp_path / "drc.json"
    got = design_nfc_coil(outer, out_pcb=str(pcb), **kw)
    assert got["ok"] and got["board"]["path"] == str(pcb)
    ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], check=True, capture_output=True)
    doc = json.loads(rep.read_text())
    assert not doc["violations"] and not doc["unconnected_items"]


def test_inductance_against_a_filament_sum_worked_out_apart_from_the_module():
    """Every trace split into 24 filaments of equal current, Neumann's integral between
    every parallel pair, summed by a separate script: 1.971, 4.636 and 1.459 uH."""
    for outer, turns, w, want in (((50, 50), 4, 0.5, 1.971), ((75, 45), 6, 0.5, 4.636),
                                  ((14, 14), 10, 0.2, 1.459)):
        assert coil_figures(outer, turns, w, w, 35.0)["l_uh"] == pytest.approx(want, rel=0.01)


def test_a_coil_that_cannot_reach_the_chip_says_so():
    got = design_nfc_coil([14, 14], chip_cap_pf=23.5)
    assert got["ok"] and any(n.startswith("SHORT") for n in got["notes"])
    got = design_nfc_coil([50, 30], turns=10, c_stray_pf=100)
    assert got["tuning"]["external_pf"] < 0 and any(n.startswith("OVER") for n in got["notes"])


def test_somebody_elses_board_is_not_overwritten(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text("(kicad_pcb (generator \"pcbnew\"))")
    got = design_nfc_coil([50, 30], turns=3, out_pcb=str(pcb))
    assert got["ok"] is False and "did not write" in got["error"]
    pcb.unlink()
    assert design_nfc_coil([50, 30], turns=3, out_pcb=str(pcb))["ok"]
    assert design_nfc_coil([50, 30], turns=4, out_pcb=str(pcb))["ok"]        # its own


def test_emission_is_deterministic(tmp_path):
    coil = coil_figures((50, 30), 5, 0.5, 0.5, 35.0)
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    emit_coil_board(coil, a)
    emit_coil_board(coil, b)
    assert a.read_bytes() == b.read_bytes()
