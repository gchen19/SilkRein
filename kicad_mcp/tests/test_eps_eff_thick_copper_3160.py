"""SR-3160 — the copper thickness in ``microstrip_eps_eff``, held to a full-wave
solve of a microstrip whose copper is really 35 um thick.

Stage 1 of the issue's decision: every openEMS coupon in the repo drew its
copper as a sheet, where the thin-strip form is right, so nothing full-wave
had ever said which form a real trace follows. ``_thick_microstrip_rig_3160``
draws one line both ways on one mesh. The recorded ladder
(``design/data/openems_thick_copper_eps_eff_3160.json``, written up in
``design/openems_3160_thick_copper_eps_eff_2026-12-10.md``) is what the fast
tests below read; the solver-tier test re-solves its coarsest rung.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import pytest

from tests import _thick_microstrip_rig_3160 as rig
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
RECORD = REPO / "design" / "data" / "openems_thick_copper_eps_eff_3160.json"


@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text())


# --- the rig's mesh (no solver) -----------------------------------------------

@pytest.mark.parametrize("cells", [2, 3, 5, 8])
def test_every_copper_face_is_a_mesh_line_and_the_corner_cell_is_t_over_n(cells):
    c = rig.CASE
    w, h, t = c["width_mm"], c["height_mm"], c["thickness_mm"]
    y, z = rig.transverse_lines(w, h, t, cells)
    for face in (-w / 2.0, w / 2.0):
        assert np.min(np.abs(y - face)) < 1e-9
    for face in (0.0, h, h + t):
        assert np.min(np.abs(z - face)) < 1e-9
    in_copper = z[(z > h - 1e-9) & (z < h + t + 1e-9)]
    assert len(in_copper) == cells + 1
    assert np.allclose(np.diff(in_copper), t / cells)
    d = t / cells
    # the cells that touch a corner, on every side of it, are no larger than t / N
    for lines, corner in ((y, w / 2.0), (y, -w / 2.0), (z, h), (z, h + t)):
        i = int(np.argmin(np.abs(lines - corner)))
        assert lines[i + 1] - lines[i] <= d * (1 + 1e-6)
        assert lines[i] - lines[i - 1] <= d * (1 + 1e-6)
    # SR-476's trap was a dielectric with half a cell in it
    assert np.sum((z > 1e-9) & (z <= h + 1e-9)) >= 4
    for lines in (y, z):
        steps = np.diff(lines)
        ratio = steps[1:] / steps[:-1]
        assert ratio.max() < rig.GROWTH + 1e-6
        assert ratio.min() > 1.0 / rig.GROWTH - 1e-6


def test_the_sheet_control_is_solved_on_the_thick_mesh():
    """``transverse_lines`` does not know which copper is drawn: the control's
    mesh keeps the lines through the copper."""
    import inspect

    assert "thick" not in inspect.signature(rig.transverse_lines).parameters


# --- the recorded ladder --------------------------------------------------------

def test_the_record_is_of_this_rig_and_these_references(record):
    assert record["case"] == rig.CASE
    ref = rig.references()
    for key, value in record["references"].items():
        assert value == pytest.approx(ref[key], rel=2e-5), key


def test_the_recorded_ladder_meets_the_rule_posted_before_the_solves(record):
    """The rule (issue SR-3160, posted before any solve): at the finest rung the
    thick-copper solve is closer to Hammerstad-Jensen's thick form than a
    third of its distance to the thin-strip form, and that margin is more than
    twice the spread of the two finest rungs."""
    ref = record["references"]
    ladder = record["ladder"]
    assert [r["cells_in_thickness"] for r in ladder] == [2, 3, 4, 5, 6, 7, 8, 10]
    finest, prev = ladder[-1], ladder[-2]
    e = finest["fdtd_thick"]
    to_hj = abs(e - ref["hj_thick"])
    to_thin = abs(e - ref["thin_strip_hammerstad"])
    spread = abs(e - prev["fdtd_thick"])
    assert to_hj < to_thin / 3.0
    assert to_thin - to_hj > 2.0 * spread
    assert record["pass_rule"]["confirmed"] is True
    # in numbers: 0.8 % from the thick form, 5 % from the thin one
    assert to_hj / ref["hj_thick"] < 0.01
    assert to_thin / ref["thin_strip_hammerstad"] > 0.045


def test_refining_the_mesh_lowers_both_readings_and_never_closes_the_gap(record):
    """SR-476's term was a coarse mesh reading HIGH. Here every refinement moves
    the thick-copper reading further below the thin form, and the thick-minus-
    sheet difference (one mesh, two coppers) grows toward the models' figure."""
    ref = record["references"]
    ladder = record["ladder"]
    thick = [r["fdtd_thick"] for r in ladder]
    assert all(b < a for a, b in itertools.pairwise(thick))
    gap = [r["thick_minus_sheet"] for r in ladder]
    assert all(b < a for a, b in itertools.pairwise(gap))
    assert -0.18 < gap[-1] < -0.16
    model_gap = ref["hj_thick"] - ref["hj_sheet"]
    oracle_gap = ref["oracle_2d_thick"] - ref["oracle_2d_sheet"]
    assert oracle_gap > gap[-1] > model_gap            # -0.162 > -0.170 > -0.180
    # the sheet control lands on the zero-thickness forms, as SR-476 found
    assert ladder[-1]["fdtd_sheet"] == pytest.approx(ref["hj_sheet"], rel=0.006)
    assert ladder[-1]["fdtd_sheet"] == pytest.approx(ref["thin_strip_hammerstad"], rel=0.006)
    # extrapolated to a zero cell, the thick reading is the 2-D oracle's
    assert record["extrapolation"]["thick"]["zero_cell_intercept"] == pytest.approx(
        ref["oracle_2d_thick"], rel=0.003)


def test_the_reading_does_not_depend_on_how_it_was_taken(record):
    """Two-length S21 against the in-solve probes; half the cell along the
    line; twice the air beside and above; a line half as long again."""
    c = record["cross_checks"]
    base = c["three_probe_thick_n5"]
    assert c["two_length_thick_n5_16_vs_24mm"] == pytest.approx(base, rel=0.002)
    assert c["two_length_sheet_n5_16_vs_24mm"] == pytest.approx(
        c["three_probe_sheet_n5"], rel=0.002)
    assert c["three_probe_thick_n5_dx025"] == pytest.approx(base, rel=0.0005)
    assert c["three_probe_thick_n5_L24"] == pytest.approx(base, rel=0.0005)
    assert c["three_probe_thick_n5_m4"] == pytest.approx(base, rel=0.003)
    # the box moves both coppers together: the difference holds to 0.002
    assert (c["three_probe_thick_n5_m4"] - c["three_probe_sheet_n5_m4"]) == pytest.approx(
        base - c["three_probe_sheet_n5"], abs=0.002)
    for row in record["ladder"]:
        for copper in ("thick", "sheet"):
            run = row[copper]
            assert run["tail_over_peak"] < 1e-4
            lo, hi = run["eps_eff"]["three_probe_band_min_max"]
            assert hi - lo < 0.006                      # flat over 5-15 GHz
            assert run["eps_eff"]["phase_slope"] == pytest.approx(
                run["eps_eff"]["three_probe"], rel=0.002)


# --- solver tier ----------------------------------------------------------------

@pytest.mark.openems
@requires_openems_bindings
def test_a_35um_copper_box_reads_the_thick_form_and_a_sheet_the_thin_one(record):
    """Re-solves the N = 3 rung (thick, then the sheet control on the same
    mesh; about a minute each, 0.5 M cells) and holds it to the record and to
    ``microstrip_eps_eff``: with the copper's thickness for the box, with
    ``thickness_mm=0`` for the sheet. At this rung the mesh still reads 1.4 %
    (thick) and 0.6 % (sheet) high; the ladder in the record is what shows
    where it converges."""
    from kicad_mcp.analysis.impedance import microstrip_eps_eff

    c = rig.CASE
    args = (c["width_mm"], c["height_mm"], c["eps_r"])
    rung = next(r for r in record["ladder"] if r["cells_in_thickness"] == 3)
    thick = rig.solve(thick=True, cells_in_thickness=3)
    sheet = rig.solve(thick=False, cells_in_thickness=3)
    print("THICK_COPPER_RUN " + json.dumps(
        {"thick": thick["eps_eff"], "sheet": sheet["eps_eff"],
         "wall_s": [thick["wall_s"], sheet["wall_s"]]}))
    for run in (thick, sheet):
        assert run["tail_over_peak"] < 1e-4, run["tail_over_peak"]
    e_thick, e_sheet = thick["eps_eff"]["three_probe"], sheet["eps_eff"]["three_probe"]
    assert e_thick == pytest.approx(rung["fdtd_thick"], rel=0.002)
    assert e_sheet == pytest.approx(rung["fdtd_sheet"], rel=0.002)
    assert e_thick == pytest.approx(microstrip_eps_eff(*args, c["thickness_mm"]), rel=0.02)
    assert e_sheet == pytest.approx(microstrip_eps_eff(*args, 0.0), rel=0.012)
    # the real copper is nowhere near the zero-thickness figure
    assert e_thick < 0.965 * microstrip_eps_eff(*args, 0.0)
    assert -0.17 < e_thick - e_sheet < -0.145
