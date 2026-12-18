"""Tests for the NEXT/FEXT calibration harness (issue SR-91).

Two tiers, following the openEMS marker convention:

* Fast pure-math / geometry tests — always on (no solver, no bindings):
  fixture emitter determinism + parse round-trip, peak extraction on
  synthetic S-data, and exact A,B recovery by the log-linear fit.
* One ``@pytest.mark.openems`` end-to-end point — runs the FDTD engine
  (~30–90 s), asserting the measured NEXT peak lands in the same regime as
  the analytic k (a loose factor band: this is a *harness* sanity check, the
  tight numbers live in the calibration study
  ``design/openems_next_fext_calibration_2026-07-11.md``).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.xtalk import (
    CALIBRATED_ENVELOPE,
    DEFAULT_GRID,
    MEASURED_NEXT_FLOOR_STRIPLINE_LIN,
    MODEL_CAVEATS,
    SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR,
    coupling_model_errors,
    crosstalk_calibration_report,
    emit_coupled_pair_pcb,
    emit_coupled_stripline_pcb,
    envelope_check,
    fit_coupling_ab,
    fit_coupling_width_aware,
    next_fext_from_result,
    run_calibration_point,
    width_aware_model_errors,
)
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# ---------------------------------------------------------------------------
# Fixture emitter (fast)
# ---------------------------------------------------------------------------


def test_emitter_is_deterministic(tmp_path):
    a = emit_coupled_pair_pcb(tmp_path / "a.kicad_pcb",
                              width_mm=0.2, gap_mm=0.3, h_mm=0.2)
    b = emit_coupled_pair_pcb(tmp_path / "b.kicad_pcb",
                              width_mm=0.2, gap_mm=0.3, h_mm=0.2)
    assert a.read_text() == b.read_text()
    # different geometry ⇒ different bytes (uuid seed includes the params)
    c = emit_coupled_pair_pcb(tmp_path / "c.kicad_pcb",
                              width_mm=0.2, gap_mm=0.4, h_mm=0.2)
    assert a.read_text() != c.read_text()


@pytest.mark.parametrize("params", list(DEFAULT_GRID))
def test_emitter_geometry_roundtrip(tmp_path, params):
    """Every grid point must parse back to exactly the requested geometry via
    the same extractor the solver path uses (`_extract_coupled_lines` +
    stackup parse) — width, edge-to-edge gap, dielectric height, eps_r."""
    from kicad_mcp.openems.run import _extract_coupled_lines

    pcb = emit_coupled_pair_pcb(tmp_path / "g.kicad_pcb", **params)
    geom = _extract_coupled_lines(pcb)
    assert geom["width_mm"] == pytest.approx(params["width_mm"], abs=1e-6)
    assert geom["gap_mm"] == pytest.approx(params["gap_mm"], abs=1e-6)
    assert geom["h_mm"] == pytest.approx(params["h_mm"], abs=1e-6)
    assert geom["eps_r"] == pytest.approx(4.4, abs=1e-6)
    assert geom["x1"] - geom["x0"] == pytest.approx(40.0, abs=1e-6)


def test_emitter_rejects_bad_geometry(tmp_path):
    with pytest.raises(ValueError):
        emit_coupled_pair_pcb(tmp_path / "x.kicad_pcb", width_mm=-1.0)
    with pytest.raises(ValueError):
        emit_coupled_pair_pcb(tmp_path / "x.kicad_pcb",
                              width_mm=3.0, gap_mm=3.0, board_w_mm=8.0)


# ---------------------------------------------------------------------------
# Stripline fixture + stackup-driven kind detection (fast) — issue SR-609
# ---------------------------------------------------------------------------


STRIPLINE_GRID = [
    {"width_mm": 0.2, "gap_mm": 0.1, "b_mm": 0.4},   # s/b = 0.25
    {"width_mm": 0.2, "gap_mm": 0.2, "b_mm": 0.4},   # s/b = 0.50
    {"width_mm": 0.2, "gap_mm": 0.4, "b_mm": 0.4},   # s/b = 1.00
    {"width_mm": 0.4, "gap_mm": 0.2, "b_mm": 0.4},   # s/b = 0.50, wide strip
    {"width_mm": 0.2, "gap_mm": 0.4, "b_mm": 0.8},   # s/b = 0.50, tall stack
]


def test_stripline_emitter_is_deterministic_and_distinct(tmp_path):
    a = emit_coupled_stripline_pcb(tmp_path / "a.kicad_pcb", **STRIPLINE_GRID[1])
    b = emit_coupled_stripline_pcb(tmp_path / "b.kicad_pcb", **STRIPLINE_GRID[1])
    assert a.read_text() == b.read_text()
    c = emit_coupled_stripline_pcb(tmp_path / "c.kicad_pcb", **STRIPLINE_GRID[2])
    assert a.read_text() != c.read_text()


def test_stripline_and_microstrip_seeds_cannot_collide(tmp_path):
    """Same nominal dimensions, different family: the uuid5 seeds must differ or
    two physically different boards would share element UUIDs."""
    ms = emit_coupled_pair_pcb(tmp_path / "ms.kicad_pcb",
                               width_mm=0.2, gap_mm=0.2, h_mm=0.4)
    sl = emit_coupled_stripline_pcb(tmp_path / "sl.kicad_pcb",
                                    width_mm=0.2, gap_mm=0.2, b_mm=0.4)
    ms_uuids = set(re.findall(r'uuid "([0-9a-f-]{36})"', ms.read_text()))
    sl_uuids = set(re.findall(r'uuid "([0-9a-f-]{36})"', sl.read_text()))
    assert ms_uuids and sl_uuids
    assert not (ms_uuids & sl_uuids)


@pytest.mark.parametrize("params", STRIPLINE_GRID)
def test_stripline_geometry_roundtrip(tmp_path, params):
    """Every stripline point must parse back through the same extractor the
    solver uses, resolving b as the PLANE-TO-PLANE separation."""
    from kicad_mcp.openems.run import _extract_coupled_lines

    pcb = emit_coupled_stripline_pcb(tmp_path / "g.kicad_pcb", **params)
    geom = _extract_coupled_lines(pcb)
    assert geom["kind"] == "stripline"
    assert geom["signal_layer"] == "In1.Cu"
    assert geom["width_mm"] == pytest.approx(params["width_mm"], abs=1e-6)
    assert geom["gap_mm"] == pytest.approx(params["gap_mm"], abs=1e-6)
    assert geom["b_mm"] == pytest.approx(params["b_mm"], abs=1e-6)
    assert geom["ref_sep_mm"] == pytest.approx(params["b_mm"], abs=1e-6)
    # strip centred between the planes ⇒ symmetric stripline
    assert geom["z_strip_mm"] == pytest.approx(params["b_mm"] / 2.0, abs=1e-6)
    assert geom["eps_r"] == pytest.approx(4.4, abs=1e-6)
    assert geom["h_mm"] is None       # microstrip-only field


def test_dielectric_gap_would_halve_b_the_trap_609_avoids(tmp_path):
    """The reason kind detection reads the stackup instead of taking a flag.

    `_dielectric_gap` returns the THINNEST dielectric — on a symmetric stripline
    board that is b/2. Handing it to a model expecting the plane separation is a
    silent 2× error in s/b, the independent variable of the calibration.
    """
    from kicad_mcp.openems.run import _dielectric_gap, _extract_coupled_lines

    pcb = emit_coupled_stripline_pcb(tmp_path / "t.kicad_pcb",
                                     width_mm=0.2, gap_mm=0.2, b_mm=0.4)
    _, naive_h = _dielectric_gap(pcb)
    assert naive_h == pytest.approx(0.2, abs=1e-6)          # = b/2
    assert _extract_coupled_lines(pcb)["ref_sep_mm"] == pytest.approx(0.4)


def test_microstrip_board_still_reads_as_microstrip(tmp_path):
    """The 2-layer fixture must not be mistaken for stripline — an outer layer
    has no copper above it."""
    from kicad_mcp.openems.run import _extract_coupled_lines

    pcb = emit_coupled_pair_pcb(tmp_path / "m.kicad_pcb", **DEFAULT_GRID[1])
    geom = _extract_coupled_lines(pcb)
    assert geom["kind"] == "microstrip"
    assert geom["signal_layer"] == "F.Cu"
    assert geom["ref_sep_mm"] == pytest.approx(geom["h_mm"])
    assert geom["b_mm"] is None and geom["z_strip_mm"] is None


def test_stripline_emitter_rejects_bad_geometry(tmp_path):
    with pytest.raises(ValueError):
        emit_coupled_stripline_pcb(tmp_path / "x.kicad_pcb", b_mm=0.0)
    with pytest.raises(ValueError):
        emit_coupled_stripline_pcb(tmp_path / "x.kicad_pcb",
                                   width_mm=3.0, gap_mm=3.0, board_w_mm=8.0)


@requires_openems
def test_stripline_ports_build_against_the_real_bindings(tmp_path):
    """Setup-only: build the CSX, mesh and all four StripLinePorts exactly as
    ``simulate_coupled_lines`` does, but never call ``FDTD.Run``.

    A third tier between the pure-math tests and the ~30-90 s solver test:
    needs the bindings, costs no timesteps. It catches the failure this rig is
    most exposed to — ``AddStripLinePort``'s signature is
    ``(..., prop_dir, exc_dir, height, ...)``, with ``height`` AFTER the two
    direction strings, and the constructor rejects a start/stop that differ in
    the height axis. Both are silent-wrong or late-failing if got wrong, and
    neither is reachable without the bindings.
    """
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    from kicad_mcp.openems.mesh import add_edge
    from kicad_mcp.openems.ports import set_stripline_boundaries
    from kicad_mcp.openems.run import (
        _extract_coupled_lines,
        lambda_resolution_mm,
    )

    pcb = emit_coupled_stripline_pcb(tmp_path / "sl.kicad_pcb",
                                     width_mm=0.2, gap_mm=0.2, b_mm=0.4)
    geom = _extract_coupled_lines(pcb)
    f_max_hz = 10e9
    res = lambda_resolution_mm(f_max_hz, geom["eps_r"], n=40)
    ref_sep, z_strip = geom["ref_sep_mm"], geom["z_strip_mm"]
    hw = 0.5 * geom["width_mm"]
    x0, x1, yA, yB = geom["x0"], geom["x1"], geom["yA"], geom["yB"]
    xc = 0.5 * (x0 + x1)

    FDTD = openEMS(NrTS=10, EndCriteria=1e-4)
    FDTD.SetGaussExcite(f_max_hz / 2.0, f_max_hz / 2.0)
    CSX = ContinuousStructure()
    FDTD.SetCSX(CSX)
    set_stripline_boundaries(FDTD)
    mesh = CSX.GetGrid()
    mesh.SetDeltaUnit(1e-3)
    CSX.AddMaterial("substrate", epsilon=geom["eps_r"]).AddBox(
        [geom["sub_xmin"], geom["sub_ymin"], 0.0],
        [geom["sub_xmax"], geom["sub_ymax"], ref_sep], priority=0)
    trace = CSX.AddMetal("trace")

    add_edge(mesh, "x", x0, res)
    add_edge(mesh, "x", x1, res)
    mesh.SmoothMeshLines("x", res)
    for yc in (yA, yB):
        add_edge(mesh, "y", yc - hw, res)
        add_edge(mesh, "y", yc + hw, res)
    mesh.SmoothMeshLines("y", res / 4.0)
    mesh.AddLine("y", [geom["sub_ymin"], geom["sub_ymax"]])
    mesh.SmoothMeshLines("y", res)
    mesh.AddLine("z", np.linspace(0.0, z_strip, 4))
    mesh.AddLine("z", np.linspace(z_strip, ref_sep, 4))
    mesh.SmoothMeshLines("z", res)

    z_lines = mesh.GetLines(2)
    # the field is symmetric about the strip plane — a cell straddling it would
    # smear the discontinuity the port integrates across
    assert np.any(np.isclose(z_lines, z_strip, atol=1e-9)), (
        f"no mesh line on the strip plane z={z_strip}: {z_lines}")
    assert z_lines.min() == pytest.approx(0.0, abs=1e-9)
    assert z_lines.max() == pytest.approx(ref_sep, abs=1e-9)

    ports = []
    for idx, (pid, xlo, xhi, yc) in enumerate(
            [(1, x0, xc, yA), (2, x0, xc, yB), (3, x1, xc, yA), (4, x1, xc, yB)]):
        ports.append(FDTD.AddStripLinePort(
            pid, trace, [xlo, yc - hw, z_strip], [xhi, yc + hw, z_strip],
            "x", "z", ref_sep,
            excite=(-1 if idx == 0 else 0),
            FeedShift=10.0 * res, MeasPlaneShift=0.5 * (x1 - x0) / 3.0,
            priority=10))
    assert len(ports) == 4
    assert ports[0].measplane_shift > 0

    # start/stop MUST be flat in the height axis — the guard that separates a
    # stripline port from an MSL port's trace→ground span
    with pytest.raises(Exception, match="height direction must be equal"):
        FDTD.AddStripLinePort(
            5, trace, [x0, yA - hw, z_strip], [xc, yA + hw, 0.0],
            "x", "z", ref_sep, excite=0)


def test_stripline_boundaries_are_pec_on_both_z_faces():
    from kicad_mcp.openems.ports import MICROSTRIP_BC, STRIPLINE_BC

    assert STRIPLINE_BC[4] == "PEC" and STRIPLINE_BC[5] == "PEC"
    # microstrip keeps an open face above the trace
    assert MICROSTRIP_BC[4] == "PEC" and MICROSTRIP_BC[5] == "MUR"
    assert STRIPLINE_BC[:4] == MICROSTRIP_BC[:4]


# ---------------------------------------------------------------------------
# Peak extraction (fast, synthetic)
# ---------------------------------------------------------------------------


def _synthetic_result(c0: float = 0.2, fext_lin: float = 0.05,
                      n: int = 200) -> dict:
    """Coupled-line-shaped fake result: NEXT = |C0·sin(βl)|-ish lobes peaking
    at c0, THRU near 0 dB, FEXT a linear-in-f ramp peaking at fext_lin."""
    f = np.linspace(1e8, 10e9, n)
    theta = np.pi * f / 2e9          # first NEXT lobe peak at 1 GHz
    s21 = np.abs(c0 * np.sin(theta)) + 1e-9
    s41 = fext_lin * f / f[-1] + 1e-9
    s31 = np.full(n, 0.98)
    to_db = lambda a: [float(20.0 * np.log10(v)) for v in a]
    return {
        "freq_hz": [float(x) for x in f],
        "s4_db": {"S21": to_db(s21), "S31": to_db(s31), "S41": to_db(s41)},
    }


def test_next_fext_peaks_on_synthetic():
    r = _synthetic_result(c0=0.2, fext_lin=0.05)
    peaks = next_fext_from_result(r)
    assert peaks["next_peak_lin"] == pytest.approx(0.2, rel=0.01)
    # first lobe peak at ~1 GHz
    assert peaks["next_peak_f_hz"] == pytest.approx(1e9, rel=0.05)
    assert peaks["fext_peak_lin"] == pytest.approx(0.05, rel=0.02)
    # FEXT ramp peaks at band top
    assert peaks["fext_peak_f_hz"] == pytest.approx(10e9, rel=0.01)
    assert peaks["thru_peak_db"] == pytest.approx(20 * math.log10(0.98), abs=0.01)


def test_fext_excess_is_relative_to_the_next_baseline():
    """`fext_excess_db` = max(S41 − S21) over the band — the observable that
    separates real forward crosstalk from the electrically-short baseline where
    |S41| = |S21| trivially (issue SR-609)."""
    # flat NEXT, FEXT ramping past it ⇒ positive excess
    r = _synthetic_result(c0=0.2, fext_lin=0.5)
    p = next_fext_from_result(r)
    assert p["fext_excess_db"] > 5.0
    # a victim whose far end only ever sees the near-end level ⇒ ~zero excess,
    # even though raw |S41| is far from zero
    f = np.linspace(1e8, 10e9, 200)
    flat = [float(20.0 * np.log10(0.05))] * f.size
    same = {"freq_hz": [float(x) for x in f],
            "s4_db": {"S21": flat, "S31": [0.0] * f.size, "S41": list(flat)}}
    q = next_fext_from_result(same)
    assert q["fext_excess_db"] == pytest.approx(0.0, abs=1e-6)
    assert q["fext_peak_lin"] == pytest.approx(0.05, rel=1e-3)


def test_fext_excess_is_refused_below_the_rig_floor():
    """SR-590: the excess is a difference of two small numbers reduced by `max`,
    so under the rig floor it returns a large confident number from noise.

    MEASURED on the s/b = 6.0 stripline control (NEXT −103 dB, four decades
    below the −91 dB stripline floor): the recorded grid holds +23.119 dB and a
    re-run of the same geometry gives +11.524 dB. An 11.6 dB swing where every
    trustworthy quantity in that study reproduces to <=0.01 dB is the proof it
    is noise — so the value is REFUSED, not flagged."""
    f = np.linspace(1e8, 10e9, 200)
    # both curves in the mud, S41 above S21 by a wide, meaningless margin
    quiet = {"freq_hz": [float(x) for x in f],
             "s4_db": {"S21": [-130.0] * f.size, "S31": [0.0] * f.size,
                       "S41": [-107.0] * f.size},
             "geometry": {"kind": "stripline"}}
    p = next_fext_from_result(quiet)
    assert p["fext_excess_db"] is None
    assert p["fext_excess_f_hz"] is None
    assert p["fext_excess_floor_limited"] is True
    assert "BELOW the rig floor" in p["fext_excess_refused_reason"]
    # the raw peaks still come back — the refusal is of the DERIVED quantity
    assert p["next_peak_db"] == pytest.approx(-130.0, abs=0.01)


def test_the_floor_is_per_RIG_not_global():
    """The microstrip rig floors at −49 dB (radiative box path under an open
    MUR boundary); the stripline rig, enclosed by two PEC planes, floors at
    −91 dB. A NEXT level BETWEEN them is noise on one rig and four decades of
    real dynamic range on the other, so one global floor would either discard
    good stripline points or accept microstrip noise."""
    f = np.linspace(1e8, 10e9, 200)

    def at(level_db: float, kind: str) -> dict:
        return next_fext_from_result({
            "freq_hz": [float(x) for x in f],
            "s4_db": {"S21": [level_db] * f.size, "S31": [0.0] * f.size,
                      "S41": [level_db + 3.0] * f.size},
            "geometry": {"kind": kind}})

    # −60 dB: under the microstrip floor, comfortably over the stripline one
    assert at(-60.0, "microstrip")["fext_excess_floor_limited"] is True
    assert at(-60.0, "stripline")["fext_excess_floor_limited"] is False
    assert at(-60.0, "stripline")["fext_excess_db"] == pytest.approx(3.0, abs=0.01)
    # an explicit override beats the geometry
    forced = next_fext_from_result({
        "freq_hz": [float(x) for x in f],
        "s4_db": {"S21": [-60.0] * f.size, "S31": [0.0] * f.size,
                  "S41": [-57.0] * f.size},
        "geometry": {"kind": "microstrip"}}, next_floor_lin=1e-9)
    assert forced["fext_excess_floor_limited"] is False


def test_next_fext_band_restriction():
    r = _synthetic_result()
    # restrict below the first lobe peak: extracted NEXT must drop
    low = next_fext_from_result(r, f_min_hz=1.5e8, f_max_hz=5e8)
    full = next_fext_from_result(r)
    assert low["next_peak_lin"] < full["next_peak_lin"]
    with pytest.raises(ValueError):
        next_fext_from_result(r, f_min_hz=20e9)


# ---------------------------------------------------------------------------
# A,B fit (fast, synthetic)
# ---------------------------------------------------------------------------


def test_fit_recovers_exact_model():
    x = np.array([0.5, 1.0, 2.0, 3.0])
    a_true, b_true = 0.61, 1.23
    k = a_true * np.exp(-b_true * x)
    fit = fit_coupling_ab(x, k)
    assert fit["A"] == pytest.approx(a_true, rel=1e-3)
    assert fit["B"] == pytest.approx(b_true, rel=1e-3)
    assert fit["rms_log_residual"] == pytest.approx(0.0, abs=1e-6)


def test_fit_tolerates_noise_and_reports_residuals():
    rng = np.random.default_rng(91)
    x = np.linspace(0.5, 3.0, 8)
    k = 0.48 * np.exp(-0.96 * x) * np.exp(rng.normal(0, 0.05, x.size))
    fit = fit_coupling_ab(x, k)
    assert fit["A"] == pytest.approx(0.48, rel=0.15)
    assert fit["B"] == pytest.approx(0.96, rel=0.15)
    assert len(fit["log_residuals"]) == x.size
    assert 0.0 < fit["rms_log_residual"] < 0.1


def test_fit_input_validation():
    with pytest.raises(ValueError):
        fit_coupling_ab([1.0], [0.1])
    with pytest.raises(ValueError):
        fit_coupling_ab([1.0, 2.0], [0.1, -0.1])
    with pytest.raises(ValueError):
        fit_coupling_ab([1.0, 1.0], [0.1, 0.2])


def test_coupling_model_errors_zero_for_exact_model():
    x = [0.5, 1.0, 2.0]
    k = [0.48 * math.exp(-0.96 * xi) for xi in x]
    err = coupling_model_errors(x, k, a=0.48, b=0.96)
    assert err["max_abs_rel_err"] == pytest.approx(0.0, abs=1e-6)
    # a 2× overprediction shows up as +100 % relative error
    err2 = coupling_model_errors(x, k, a=0.96, b=0.96)
    assert err2["rel_err"][0] == pytest.approx(1.0, abs=1e-3)


# ---------------------------------------------------------------------------
# Validity envelope (fast) — issue SR-590
# ---------------------------------------------------------------------------


def test_envelope_covers_every_default_grid_point():
    """The published envelope is derived from the study grid, so every point the
    SR-91 study actually measured must read as inside it."""
    for p in DEFAULT_GRID:
        chk = envelope_check(**p)
        assert chk["within"], f"{p} reported outside its own study envelope"
        assert chk["violations"] == []


def test_envelope_flags_extrapolation_and_stripline():
    # s/h = 5 is past the measured 3.0 ceiling
    far = envelope_check(width_mm=0.2, gap_mm=1.0, h_mm=0.2)
    assert not far["within"]
    assert any("s_over_h" in v for v in far["violations"])
    # w/h = 5 is past the measured 2.0 ceiling — the width-blindness regime
    wide = envelope_check(width_mm=1.0, gap_mm=0.2, h_mm=0.2)
    assert not wide["within"]
    assert any("w_over_h" in v for v in wide["violations"])
    assert CALIBRATED_ENVELOPE["kind"] == "microstrip"


def test_stripline_has_its_own_measured_envelope():
    """SR-590 item 2 gave stripline real points, so it is no longer 'uncalibrated
    by construction' — but it has a *different*, narrower span than microstrip
    (s/b tops out at 2.0, where the instrument stops being trustworthy)."""
    from kicad_mcp.openems.xtalk import CALIBRATED_ENVELOPES

    assert set(CALIBRATED_ENVELOPES) == {"microstrip", "stripline"}
    # inside the stripline grid
    ok = envelope_check(width_mm=0.2, gap_mm=0.2, h_mm=0.4, kind="stripline")
    assert ok["within"], ok["violations"]
    # s/b = 3 is past the trustworthy edge even though microstrip allows s/h = 3
    far = envelope_check(width_mm=0.2, gap_mm=1.2, h_mm=0.4, kind="stripline")
    assert not far["within"]
    assert any("s_over_h" in v and "stripline" in v for v in far["violations"])
    # w/b = 2 is inside microstrip's w/h span but outside stripline's
    wide = envelope_check(width_mm=0.8, gap_mm=0.2, h_mm=0.4, kind="stripline")
    assert not wide["within"]
    assert envelope_check(width_mm=0.8, gap_mm=0.2, h_mm=0.4)["within"]


def test_envelope_refuses_an_unknown_kind_rather_than_assuming_safe():
    chk = envelope_check(width_mm=0.2, gap_mm=0.2, h_mm=0.2, kind="cpwg")
    assert not chk["within"]
    assert any("no measured envelope" in v for v in chk["violations"])


def test_envelope_rejects_bad_geometry():
    with pytest.raises(ValueError):
        envelope_check(width_mm=0.2, gap_mm=0.2, h_mm=0.0)


# ---------------------------------------------------------------------------
# Calibration report + enrollment gate (fast) — issue SR-590
# ---------------------------------------------------------------------------


def _exact_points(a=0.2129, b=0.7237, xs=(0.5, 1.0, 2.0, 3.0)):
    return list(xs), [a * math.exp(-b * x) for x in xs]


def test_report_recovers_terms_and_scores_both_shipped_models():
    x, k = _exact_points()
    rep = crosstalk_calibration_report(x, k)
    assert rep["fit"]["A"] == pytest.approx(0.2129, rel=1e-3)
    assert rep["fit"]["B"] == pytest.approx(0.7237, rel=1e-3)
    # points synthesised FROM the shipped calibrated terms ⇒ it scores exact,
    # while the pessimistic IPC Zdiff terms over-predict everywhere.
    assert rep["errors"]["shipped_calibrated"]["max_abs_rel_err"] == \
        pytest.approx(0.0, abs=1e-3)
    assert min(rep["errors"]["shipped_ipc"]["rel_err"]) > 0.0
    assert rep["caveats"] == list(MODEL_CAVEATS)


def test_holdout_is_leave_one_out_not_in_sample():
    """A perfect model generalizes; an outlier that in-sample fitting absorbs
    must still show up on the held-out point."""
    x, k = _exact_points()
    clean = crosstalk_calibration_report(x, k)
    assert clean["holdout"]["ran"]
    assert clean["holdout"]["max_abs_rel_err"] == pytest.approx(0.0, abs=1e-6)

    k_bad = list(k)
    k_bad[1] *= 2.0                       # one badly-off point
    dirty = crosstalk_calibration_report(x, k_bad)
    assert dirty["holdout"]["max_abs_rel_err"] > \
        dirty["errors"]["fitted"]["max_abs_rel_err"]


def test_enrollment_gate_needs_span_generalization_and_widths():
    x, k = _exact_points()
    # no w/h supplied ⇒ width coverage is unknown, which is NOT a pass
    rep = crosstalk_calibration_report(x, k)
    checks = {c["name"]: c for c in rep["enrollment"]["checks"]}
    assert checks["geometry_span"]["pass"]
    assert checks["holdout_generalizes"]["pass"]
    assert not checks["width_span"]["pass"]
    assert not rep["enrollment"]["ready"]

    # single width supplied ⇒ still cannot see the width-blindness
    one_w = crosstalk_calibration_report(x, k, w_over_h=[1.0] * len(x))
    assert not one_w["enrollment"]["ready"]

    # two widths + good generalization ⇒ ready
    ok = crosstalk_calibration_report(x, k, w_over_h=[1.0, 1.0, 2.0, 2.0])
    assert ok["enrollment"]["ready"]


def test_enrollment_gate_rejects_two_point_fit():
    """SR-375's failure mode: a term fit to too little geometry. Two points fit
    A,B exactly with zero residual — the gate must still refuse."""
    x, k = _exact_points(xs=(0.5, 1.0))
    rep = crosstalk_calibration_report(x, k, w_over_h=[1.0, 2.0])
    assert rep["fit"]["rms_log_residual"] == pytest.approx(0.0, abs=1e-9)
    checks = {c["name"]: c for c in rep["enrollment"]["checks"]}
    assert not checks["geometry_span"]["pass"]
    assert not checks["holdout_generalizes"]["pass"]   # LOO needs >= 3
    assert rep["holdout"]["ran"] is False
    assert not rep["enrollment"]["ready"]


def test_enrollment_gate_rejects_poor_generalization():
    rng = np.random.default_rng(590)
    x = [0.5, 1.0, 2.0, 3.0]
    k = [0.2129 * math.exp(-0.7237 * xi) * math.exp(v)
         for xi, v in zip(x, rng.normal(0, 0.5, len(x)))]
    rep = crosstalk_calibration_report(x, k, w_over_h=[1.0, 1.0, 2.0, 2.0])
    assert rep["holdout"]["mean_abs_rel_err"] > SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR
    assert not rep["enrollment"]["ready"]


# ---------------------------------------------------------------------------
# Known-answer control: the real SR-91 study data (fast — JSON, no solver)
# ---------------------------------------------------------------------------

_STUDY_JSON = (Path(__file__).resolve().parents[2] / "design" / "data"
               / "openems_xtalk_calibration_2026-07-11.json")


def _iss91_points():
    if not _STUDY_JSON.exists():
        pytest.skip(f"study data not present: {_STUDY_JSON}")
    data = json.loads(_STUDY_JSON.read_text())
    pts = [p for p in data["points"].values() if p.get("ok")]
    return data, pts


def test_report_reproduces_the_iss91_study():
    """Known-answer control (the SR-91 lesson: a clean run proves nothing).

    Re-deriving the shipped calibration from the checked-in measurements must
    return the exact numbers the study published — A/B, the residual vector,
    and both before/after error figures. This is what makes the report
    trustworthy on *new* data.
    """
    data, pts = _iss91_points()
    x = [p["s_over_h"] for p in pts]
    k = [p["k_fdtd"] for p in pts]
    wh = [p["geometry"]["width_mm"] / p["geometry"]["h_mm"] for p in pts]
    rep = crosstalk_calibration_report(x, k, w_over_h=wh)

    assert rep["fit"]["A"] == pytest.approx(data["fit"]["A"], abs=1e-4)
    assert rep["fit"]["B"] == pytest.approx(data["fit"]["B"], abs=1e-4)
    assert rep["fit"]["rms_log_residual"] == pytest.approx(
        data["fit"]["rms_log_residual"], abs=1e-4)
    for got, want in zip(rep["fit"]["log_residuals"],
                         data["fit"]["log_residuals"]):
        assert got == pytest.approx(want, abs=1e-4)

    before, after = data["errors_before"], data["errors_after"]
    assert rep["errors"]["shipped_ipc"]["mean_abs_rel_err"] == pytest.approx(
        before["mean_abs_rel_err"], abs=1e-4)
    assert rep["errors"]["shipped_ipc"]["max_abs_rel_err"] == pytest.approx(
        before["max_abs_rel_err"], abs=1e-4)
    assert rep["errors"]["fitted"]["mean_abs_rel_err"] == pytest.approx(
        after["mean_abs_rel_err"], abs=1e-4)
    assert rep["errors"]["fitted"]["max_abs_rel_err"] == pytest.approx(
        after["max_abs_rel_err"], abs=1e-4)


def test_shipped_fit_loo_constant_matches_the_study_data():
    """The shipped fit's advertised 14 % is **in-sample**. Held out it is 20.3 %
    mean / 51.6 % max — the gap is the width-blindness residual, and the
    out-of-sample number is what :data:`SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR`
    pins so the enrollment bar can't quietly drift off the data."""
    _, pts = _iss91_points()
    rep = crosstalk_calibration_report([p["s_over_h"] for p in pts],
                                       [p["k_fdtd"] for p in pts])
    assert rep["holdout"]["ran"]
    assert rep["holdout"]["mean_abs_rel_err"] == pytest.approx(
        SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR, abs=1e-4)
    # out-of-sample is materially worse than the in-sample headline
    assert rep["holdout"]["mean_abs_rel_err"] > \
        rep["errors"]["fitted"]["mean_abs_rel_err"] + 0.05


def test_report_input_validation():
    with pytest.raises(ValueError):
        crosstalk_calibration_report([1.0, 2.0], [0.1, 0.2],
                                     w_over_h=[1.0, 2.0, 3.0])


# ---------------------------------------------------------------------------
# Width-aware model vs the measured grid (fast — JSON, no solver) — SR-590 item 4
# ---------------------------------------------------------------------------

_WIDTH_JSON = (Path(__file__).resolve().parents[2] / "design" / "data"
               / "openems_xtalk_width_2026-07-27.json")


def _width_points(roles):
    if not _WIDTH_JSON.exists():
        pytest.skip(f"width study data not present: {_WIDTH_JSON}")
    data = json.loads(_WIDTH_JSON.read_text())
    return [p for p in data["points"].values()
            if p.get("ok") and p["role"] in roles]


def _mean_max_err(points, model):
    errs = [abs(model(p) - p["k_fdtd"]) / p["k_fdtd"] for p in points]
    return sum(errs) / len(errs), max(errs)


def test_width_aware_model_beats_width_blind_on_held_out_geometries():
    """The SR-590 bar: a new term must reproduce points it was NOT anchored on.

    The width-aware fit was built from the 13 anchor points (3 w/h x 4 s/h);
    these three sit at w/h = 1.5 and 0.7, s/h = 0.75/1.5/2.5 — ratios absent
    from the anchor set. MEASURED: 4.6 % mean out-of-sample, which is *better*
    than its 7.8 % in-sample error, i.e. not overfitted, and ~3.5x better than
    the width-blind calibrated terms it would replace.
    """
    from kicad_mcp.analysis.impedance import (
        _MS_XTALK_A,
        _MS_XTALK_B,
        coupled_microstrip_coupling_width_aware,
    )

    held = _width_points({"holdout"})
    assert len(held) == 3

    def wa(p):
        g = p["geometry"]
        return coupled_microstrip_coupling_width_aware(
            g["h_mm"], g["gap_mm"], g["width_mm"])

    def blind(p):
        return _MS_XTALK_A * math.exp(-_MS_XTALK_B * p["s_over_h_nominal"])

    wa_mean, wa_max = _mean_max_err(held, wa)
    bl_mean, _bl_max = _mean_max_err(held, blind)
    assert wa_mean < 0.07, f"width-aware out-of-sample mean {wa_mean:.4f}"
    assert wa_max < 0.12
    assert wa_mean < bl_mean / 2.0, (
        f"width-aware {wa_mean:.4f} vs width-blind {bl_mean:.4f} — the whole "
        f"point of the width term is that it beats the incumbent out of sample")


def test_width_effect_is_real_and_fades_with_separation():
    """Measured structure the width-blind form cannot express: at fixed s/h a
    narrow trace couples more than a wide one, and the effect shrinks as the
    traces separate (1.82x at s/h=0.5 down to 1.21x at s/h=3)."""
    pts = _width_points({"iss91", "anchor"})
    grid: dict = {}
    for p in pts:
        grid.setdefault(p["s_over_h_nominal"], {})[p["w_over_h"]] = p["k_fdtd"]

    ratios = []
    for s_h in (0.5, 1.0, 2.0, 3.0):
        row = grid[s_h]
        assert row[0.5] > row[1.0] > row[2.0], (
            f"s/h={s_h}: coupling must fall monotonically with width, got {row}")
        ratios.append(row[0.5] / row[2.0])
    assert ratios[0] > 1.7 and ratios[-1] < 1.3
    assert ratios == sorted(ratios, reverse=True), (
        f"width effect must fade with separation, got {ratios}")


def test_floor_control_pins_the_instrument_floor():
    """s/h = 10 reads 118x the model — that is the rig's floor, not coupling.

    Never measured before SR-590 (the SR-91 grid had no floor control), and it is
    why `run_calibration_point` now reports a floor ratio: a weakly-coupled
    microstrip point can look like a measurement while being ~100x the truth.
    """
    from kicad_mcp.openems.xtalk import (
        MEASURED_NEXT_FLOOR_LIN,
        NEXT_FLOOR_MIN_RATIO,
    )

    floor = _width_points({"floor"})
    assert len(floor) == 1
    fp = floor[0]
    assert fp["k_fdtd"] == pytest.approx(MEASURED_NEXT_FLOOR_LIN, rel=0.02)
    assert fp["k_fdtd"] / fp["k_analytic"] > 50, "floor should dwarf the model"

    # the wide end of the SR-91 sweep is close enough to the floor to matter
    wide = [p for p in _width_points({"iss91", "anchor"})
            if p["s_over_h_nominal"] == 3.0]
    assert wide, "no s/h=3 points"
    for p in wide:
        assert p["k_fdtd"] / MEASURED_NEXT_FLOOR_LIN < NEXT_FLOOR_MIN_RATIO, (
            "s/h=3 was measured at 6.5-7.8x the floor; if this now clears 10x "
            "the floor constant or the rig changed")
    # ...while s/h <= 2 is comfortably clear
    for p in _width_points({"iss91", "anchor"}):
        if p["s_over_h_nominal"] <= 2.0:
            assert p["k_fdtd"] / MEASURED_NEXT_FLOOR_LIN >= NEXT_FLOOR_MIN_RATIO


def test_fext_excess_grows_as_traces_separate():
    """Design-relevant consequence (SR-590): NEXT falls off with separation much
    faster than FEXT does, so the FEXT-over-NEXT excess GROWS with spacing —
    +8.3 dB at s/h=0.5 up to +23.9 dB at s/h=10. A clearance rule that widens
    spacing to hit a NEXT target is moving into the regime where the term the
    model does not carry dominates the one it does."""
    pts = _width_points({"iss91", "anchor", "floor"})
    at_wh1 = sorted((p for p in pts if p["w_over_h"] == 1.0),
                    key=lambda p: p["s_over_h_nominal"])
    ex = [p["peaks"]["fext_excess_db"] for p in at_wh1]
    assert ex == sorted(ex), f"FEXT excess should grow with s/h, got {ex}"
    assert ex[0] < 12.0 and ex[-1] > 20.0


# ---------------------------------------------------------------------------
# Stripline grid (fast — JSON, no solver) — SR-590 item 2
# ---------------------------------------------------------------------------

_SL_JSON = (Path(__file__).resolve().parents[2] / "design" / "data"
            / "openems_xtalk_stripline_2026-07-27.json")


def _sl_points(roles):
    if not _SL_JSON.exists():
        pytest.skip(f"stripline study data not present: {_SL_JSON}")
    data = json.loads(_SL_JSON.read_text())
    return [p for p in data["points"].values()
            if p.get("ok") and p["role"] in roles]


def test_every_stripline_point_passes_its_own_known_answer_control():
    """εeff = εr is an identity in a homogeneous medium, so each point carries
    its own verdict. 16/16 must pass, or the grid is not evidence of anything."""
    pts = _sl_points({"anchor", "holdout", "floor"})
    assert len(pts) == 16
    for p in pts:
        chk = p["eps_eff_check"]
        assert chk["ok"] is True, f"{p['geometry']} eps_eff={chk}"
        assert abs(chk["rel_err"]) < 0.001


def test_stripline_width_aware_model_beats_ipc_on_held_out_geometries():
    """The shipped IPC stripline terms never had a measured basis. Against the
    first real points they over-predict by 24-351 %; the fitted width-aware form
    lands at 2.2 % mean on geometries it was not anchored on."""
    from kicad_mcp.analysis.impedance import (
        _SL_COUPLING_A,
        _SL_COUPLING_B,
        coupled_stripline_coupling_width_aware,
    )

    held = _sl_points({"holdout"})
    assert len(held) == 3
    fit_err, ipc_err = [], []
    for p in held:
        g = p["geometry"]
        b, gap, w = g["ref_sep_mm"], g["gap_mm"], g["width_mm"]
        k = p["k_fdtd"]
        fit_err.append(
            abs(coupled_stripline_coupling_width_aware(b, gap, w) - k) / k)
        ipc_err.append(
            abs(_SL_COUPLING_A * math.exp(-_SL_COUPLING_B * gap / b) - k) / k)
    assert max(fit_err) < 0.08, f"out-of-sample errors {fit_err}"
    assert sum(fit_err) / 3 < 0.04
    assert min(ipc_err) > 0.8, (
        f"IPC stripline terms should be badly wrong here, got {ipc_err}")


def test_stripline_decay_rate_is_width_independent_unlike_microstrip():
    """Physical contrast, not a fitting choice: stripline is a homogeneous TEM
    medium so B is set by geometry ratio alone (1.4 % spread across the grid),
    while microstrip's quasi-TEM inhomogeneity couples width into the decay
    (23 % spread). Width enters stripline as a pure prefactor."""
    pts = _sl_points({"anchor"})
    by_w: dict = {}
    for p in pts:
        by_w.setdefault(p["w_over_b"], []).append(
            (p["s_over_b_nominal"], p["k_fdtd"]))
    assert len(by_w) == 3
    b_vals = []
    for rows in by_w.values():
        rows.sort()
        xs = np.array([r[0] for r in rows])
        ks = np.log([r[1] for r in rows])
        b_vals.append(-float(np.polyfit(xs, ks, 1)[0]))
    spread = (max(b_vals) - min(b_vals)) / (sum(b_vals) / len(b_vals))
    assert spread < 0.05, f"B should be width-independent, spread {spread:.3f}"
    assert min(b_vals) > 2.9 and max(b_vals) < 3.3


def test_stripline_floor_is_far_below_the_microstrip_one():
    """The enclosed rig has no radiative path, so it resolves ~500x deeper than
    the open microstrip box — which is why the stripline grid can be trusted out
    to k = 2.3e-4 while microstrip bottoms out at 3.5e-3."""
    from kicad_mcp.openems.xtalk import MEASURED_NEXT_FLOOR_LIN

    fl = _sl_points({"floor"})[0]
    assert fl["k_fdtd"] < MEASURED_NEXT_FLOOR_LIN / 100
    # the floor point is noise, and says so through reciprocity
    assert fl["validation"]["reciprocity_max_db"] > 1.0
    # every real point stays inside the trust bar
    for p in _sl_points({"anchor", "holdout"}):
        assert p["validation"]["reciprocity_max_db"] < 1.0
        assert p["validation"]["passive"]
        assert p["k_fdtd"] > 30 * fl["k_fdtd"]


def test_stripline_fext_is_zero_across_the_whole_grid():
    """SR-609 showed FEXT ~ 0 at one stripline geometry; the grid shows it holds
    everywhere (<0.35 dB over 15 points) while microstrip runs +8.3..+23.9 dB."""
    pts = _sl_points({"anchor", "holdout"})
    ex = [p["peaks"]["fext_excess_db"] for p in pts]
    assert max(ex) < 0.5, f"max FEXT excess {max(ex)}"


def test_the_excluded_floor_point_is_excluded_BY_THE_FLOOR_not_by_its_role():
    """The grid's 16th point (s/b = 6.0) records +23.119 dB, and the assertion
    above only holds because it filters on role name. SR-590: that point sits at
    NEXT −103 dB, four decades under the stripline rig's −91 dB floor, so the
    reading is noise — and now the code can say so instead of the test quietly
    routing around it."""
    floor_pts = _sl_points({"floor"})
    assert floor_pts, "the floor control should be present in the grid"
    for pt in floor_pts:
        npk = 10.0 ** (pt["peaks"]["next_peak_db"] / 20.0)
        assert npk < MEASURED_NEXT_FLOOR_STRIPLINE_LIN, (
            f"floor control NEXT {pt['peaks']['next_peak_db']} dB is ABOVE the "
            f"stripline floor — then its excess would need explaining, not "
            f"excluding")
        # and its recorded excess is exactly the kind of number that refusal
        # exists to suppress
        assert pt["peaks"]["fext_excess_db"] > 5.0


# ---------------------------------------------------------------------------
# MCP surface (fast) — issue SR-590: the oracle must be reachable
# ---------------------------------------------------------------------------


def test_crosstalk_tools_are_registered():
    from mcp.server.fastmcp import FastMCP

    from kicad_mcp.openems import register

    mcp = FastMCP("test-xtalk")
    names = register(mcp)
    for t in ("openems_emit_coupled_pair", "openems_measure_crosstalk",
              "openems_fit_crosstalk_model"):
        assert t in names
        assert t in {x.name for x in mcp._tool_manager.list_tools()}


def test_emit_tool_writes_a_board_without_the_engine(tmp_path):
    """The emitter tool must work on a host with no openEMS bindings — it only
    writes a file, so an agent can prepare a study anywhere."""
    from kicad_mcp.openems.server import openems_emit_coupled_pair

    r = openems_emit_coupled_pair(str(tmp_path / "pair.kicad_pcb"),
                                  width_mm=0.2, gap_mm=0.4, h_mm=0.2)
    assert r["ok"] and Path(r["pcb_path"]).exists()
    assert r["envelope"]["s_over_h"] == pytest.approx(2.0)
    assert r["envelope"]["within"]
    # both shipped models reported side by side; IPC is the pessimistic one
    assert r["k_model"]["shipped_ipc"] > r["k_model"]["shipped_calibrated"]
    assert r["caveats"]

    bad = openems_emit_coupled_pair(str(tmp_path / "bad.kicad_pcb"),
                                    width_mm=-1.0)
    assert bad["ok"] is False and "error" in bad


def test_fit_tool_wraps_the_report_and_reports_errors():
    from kicad_mcp.openems.server import openems_fit_crosstalk_model

    x, k = _exact_points()
    r = openems_fit_crosstalk_model(x, k, w_over_h=[1.0, 1.0, 2.0, 2.0])
    assert r["ok"] and r["enrollment"]["ready"]
    assert r["fit"]["A"] == pytest.approx(0.2129, rel=1e-3)

    bad = openems_fit_crosstalk_model([1.0, 2.0], [0.1, -0.1])
    assert bad["ok"] is False and "error" in bad


def test_measure_tool_degrades_cleanly_on_a_board_without_dp_dn(tmp_path):
    """No solver run: a board with no DP/DN pair is rejected during geometry
    extraction, so this stays a fast test whether or not the engine is here."""
    from kicad_mcp.openems.server import openems_measure_crosstalk

    r = openems_measure_crosstalk(str(tmp_path / "nope.kicad_pcb"))
    assert r["ok"] is False and r["error"]


# ---------------------------------------------------------------------------
# End-to-end FDTD point (openems tier)
# ---------------------------------------------------------------------------


@pytest.mark.openems
@requires_openems
def test_calibration_point_fdtd_baseline(tmp_path):
    """One grid point end-to-end (~30–90 s): baseline w=s=h=0.2 mm.

    Loose harness-level assertions (the calibrated numbers live in the study
    doc): the FDTD NEXT peak must land within a factor-3 band of the analytic
    k, NEXT must exceed FEXT's low-band level, and the run must satisfy the
    same reciprocity/passivity bars as ``test_coupled_lines_fdtd_invariants``.
    """
    pcb = emit_coupled_pair_pcb(tmp_path / "cal.kicad_pcb",
                                width_mm=0.2, gap_mm=0.2, h_mm=0.2)
    r = run_calibration_point(pcb, sim_dir=str(tmp_path / "sim"))
    assert r["ok"], f"calibration point failed: {r.get('error')}"
    assert_run_healthy(r)                       # #257: grade the run first

    assert r["validation"]["reciprocal_lt_1dB"]
    assert r["validation"]["passive"]

    k_fdtd, k_ipc = r["k_fdtd"], r["k_analytic"]
    assert k_ipc == pytest.approx(0.48 * math.exp(-0.96), rel=1e-3)
    assert k_ipc / 3.0 < k_fdtd < k_ipc * 3.0, (
        f"NEXT peak {k_fdtd:.4f} not within 3x of analytic k {k_ipc:.4f}"
    )
    # The microstrip counterpart of the stripline FEXT control: an
    # INHOMOGENEOUS medium has an even/odd velocity mismatch, so FEXT must rise
    # well above the electrically-short baseline. MEASURED +14.1 dB @10 GHz.
    # Together the two tests bracket the claim that the single-k coupling form
    # cannot carry FEXT: it is large here and identically zero in stripline.
    assert r["peaks"]["fext_excess_db"] > 5.0, (
        f"microstrip FEXT excess only {r['peaks']['fext_excess_db']:.2f} dB — "
        f"expected a large rise from even/odd velocity mismatch")
    print(f"\n[iss91] s/h=1: k_analytic={k_ipc:.4f} k_fdtd={k_fdtd:.4f} "
          f"FEXT peak={r['peaks']['fext_peak_db']:.1f} dB "
          f"FEXT excess={r['peaks']['fext_excess_db']:.2f} dB "
          f"recip={r['validation']['reciprocity_max_db']:.2f} dB")


@pytest.mark.openems
@requires_openems
def test_stripline_rig_known_answer_control(tmp_path):
    """Issue SR-609 acceptance: the stripline rig must pass a known-answer control
    BEFORE any of its coupling numbers are believed.

    Stripline is homogeneous — the strip is buried in one dielectric with no
    partial air filling — so two things are true *exactly*, not approximately:

      1. **εeff = εr.** Not a fitted formula like microstrip's; an identity. If
         the measured εeff is off, the rig's geometry, mesh or port is wrong.
      2. **FEXT ≈ 0.** Far-end crosstalk is driven by even/odd-mode velocity
         mismatch, which vanishes in a homogeneous medium. Microstrip's FEXT is
         large (the SR-91 points read 0.26–0.57); stripline's must not be.

    Point 2 is also the deliverable for SR-590 work item 3 — it is the measurement
    that makes "the single-k form cannot carry FEXT" a demonstrated boundary
    rather than an assertion.

    Deliberately loose bands: this is a *rig* acceptance test, not a study.
    """
    from kicad_mcp.openems.run import simulate_coupled_lines

    pcb = emit_coupled_stripline_pcb(tmp_path / "sl.kicad_pcb",
                                     width_mm=0.2, gap_mm=0.2, b_mm=0.4)
    r = simulate_coupled_lines(pcb, sim_dir=str(tmp_path / "sim"))
    assert r["ok"], f"stripline run failed: {r.get('error')}"
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["geometry"]["kind"] == "stripline"
    assert r["geometry"]["ref_sep_mm"] == pytest.approx(0.4, abs=1e-3)

    # Both z faces PEC make a parallel-plate waveguide — check the invariants
    # before reading any number off this run (the SR-477 lesson).
    assert r["validation"]["passive"], (
        f"non-passive: {r['validation']['passive_max_gain_db']} dB — cavity "
        f"mode between the planes? retry at 10 GHz / finer mesh")
    assert r["validation"]["reciprocal_lt_1dB"]

    line = r["line"]
    assert line is not None, "no line metrics — CalcPort/beta extraction failed"
    eps_exact = r["analytic"]["eps_eff_exact"]
    assert eps_exact == pytest.approx(4.4, abs=1e-3)
    assert line["eps_eff"] == pytest.approx(eps_exact, rel=0.10), (
        f"homogeneous stripline must give eps_eff = eps_r = {eps_exact}, "
        f"measured {line['eps_eff']}")

    # FEXT: assert on the EXCESS over the electrically-short baseline, not on
    # raw |S41|. A short coupled pair delivers the coupled wave to both ends of
    # the victim at equal magnitude, so |S41| = |S21| at low frequency for BOTH
    # kinds (the microstrip fixture reads 0.002 dB there too) — comparing the
    # raw peaks is nearly degenerate and would pass on a broken rig. The
    # physical forward term is what rises above that with frequency.
    # MEASURED: stripline 0.095 dB over 0.1-10 GHz vs microstrip +14.1 dB.
    peaks = next_fext_from_result(r)
    assert peaks["fext_excess_db"] < 1.0, (
        f"FEXT excess {peaks['fext_excess_db']:.2f} dB at "
        f"{peaks['fext_excess_f_hz']/1e9:.2f} GHz — homogeneous stripline has "
        f"no even/odd velocity mismatch, so this must stay ~0")
    print(f"\n[iss609] stripline s/b=0.5: eps_eff={line['eps_eff']:.3f} "
          f"(exact {eps_exact}) Z0={line['z0_ohm']:.1f} Ω "
          f"NEXT={peaks['next_peak_lin']:.4f} "
          f"FEXT excess={peaks['fext_excess_db']:.3f} dB "
          f"recip={r['validation']['reciprocity_max_db']:.2f} dB")


# ---------------------------------------------------------------------------
# Width-aware FIT + enrollment gate (fast — JSON, no solver) — issue SR-701
#
# Until SR-701 the gate could only fit and grade `k = A·e^(−B·s/h)`, while the
# models SR-590 actually produced — and that anyone would enroll — are the
# width-aware surfaces. These tests pin the fitter against the shipped
# coefficients (so they become re-derivable from the repo rather than
# transcribed) and pin the gate's verdicts on the real grids.
# ---------------------------------------------------------------------------

#: The (w/h = 1.0, s/h = 0.5) scale-control twin the shipped microstrip fit
#: excluded. Both points sit at the same ratios two absolute scales apart, so
#: including both double-weights that group. Which one was dropped is not
#: recorded anywhere but the coefficients themselves — see
#: ``test_shipped_microstrip_terms_carry_a_scale_control_ambiguity``.
_MS_DROPPED_TWIN = "wh1.0_sh0.5_w0.2_s0.1_h0.2"


def _ms_anchor_arrays(drop=(_MS_DROPPED_TWIN,)):
    if not _WIDTH_JSON.exists():
        pytest.skip(f"width study data not present: {_WIDTH_JSON}")
    pts = {k: p for k, p in json.loads(_WIDTH_JSON.read_text())["points"].items()
           if p.get("ok") and p["role"] in {"iss91", "anchor"} and k not in drop}
    return ([p["s_over_h_nominal"] for p in pts.values()],
            [p["w_over_h"] for p in pts.values()],
            [p["k_fdtd"] for p in pts.values()])


def _sl_anchor_arrays():
    pts = _sl_points({"anchor"})
    return ([p["s_over_b_nominal"] for p in pts],
            [p["w_over_b"] for p in pts],
            [p["k_fdtd"] for p in pts])


def test_fitter_reproduces_the_shipped_microstrip_terms():
    """The shipped `_MS_XTALK_W_*` were fitted off-tree and transcribed. This
    pins them to a procedure the repo can re-run: group by w/h, fit (A,B) per
    group, then power-law A and B against w/h."""
    from kicad_mcp.analysis.impedance import (
        _MS_XTALK_W_A,
        _MS_XTALK_W_B,
        _MS_XTALK_W_PA,
        _MS_XTALK_W_QB,
    )

    x, w, k = _ms_anchor_arrays()
    assert len(x) == 12
    fit = fit_coupling_width_aware(x, w, k, kind="microstrip")
    assert fit["A_coeff"] == pytest.approx(_MS_XTALK_W_A, abs=5e-5)
    assert fit["A_exp"] == pytest.approx(_MS_XTALK_W_PA, abs=5e-5)
    assert fit["B_coeff"] == pytest.approx(_MS_XTALK_W_B, abs=5e-5)
    assert fit["B_exp"] == pytest.approx(_MS_XTALK_W_QB, abs=5e-5)
    assert [g["w_over_h"] for g in fit["groups"]] == [0.5, 1.0, 2.0]
    assert all(g["n"] == 4 for g in fit["groups"])
    # The 23 % B spread LIMITATIONS.md quotes for microstrip.
    assert fit["b_spread"] == pytest.approx(0.23, abs=0.01)
    assert fit["b_width_independent"] is False


def test_fitter_reproduces_the_shipped_stripline_terms():
    """Same for `_SL_XTALK_W_*`, whose B is a mean rather than a power law."""
    from kicad_mcp.analysis.impedance import (
        _SL_XTALK_W_A,
        _SL_XTALK_W_B,
        _SL_XTALK_W_PA,
    )

    x, w, k = _sl_anchor_arrays()
    assert len(x) == 12
    fit = fit_coupling_width_aware(x, w, k, kind="stripline")
    assert fit["A_coeff"] == pytest.approx(_SL_XTALK_W_A, abs=5e-5)
    assert fit["A_exp"] == pytest.approx(_SL_XTALK_W_PA, abs=5e-5)
    assert fit["B_coeff"] == pytest.approx(_SL_XTALK_W_B, abs=5e-5)
    assert fit["B_exp"] == 0.0
    assert fit["b_width_independent"] is True
    # The 1.4 % spread that justifies holding B constant.
    assert fit["b_spread"] < 0.02


def test_shipped_microstrip_terms_carry_a_scale_control_ambiguity():
    """MEASURED, and worth recording: the study grid holds two scale-control
    twins at (w/h 1.0, s/h 0.5) and the shipped fit used exactly one of them.
    The other choice gives A0=0.2073, both gives 0.2098 — a ~1.5 % band. That
    is well inside the model's 4.6 % held-out error, so it changes nothing
    physically, but the shipped numbers are only reproducible once the choice
    is written down, which until now it was not."""
    a_drop_other = fit_coupling_width_aware(
        *_ms_anchor_arrays(drop=("wh1.0_sh0.5_w0.4_s0.2_h0.4",)),
        kind="microstrip")["A_coeff"]
    a_both = fit_coupling_width_aware(
        *_ms_anchor_arrays(drop=()), kind="microstrip")["A_coeff"]
    a_shipped = fit_coupling_width_aware(
        *_ms_anchor_arrays(), kind="microstrip")["A_coeff"]

    assert a_shipped == pytest.approx(0.2067, abs=5e-5)
    assert a_drop_other == pytest.approx(0.2073, abs=5e-5)
    assert a_both == pytest.approx(0.2098, abs=5e-5)
    spread = (max(a_both, a_drop_other, a_shipped)
              - min(a_both, a_drop_other, a_shipped)) / a_shipped
    assert spread < 0.02, f"scale-control ambiguity grew to {spread:.3f}"
    # The exponent is untouched by the choice: with w/h = 0.5, 1, 2 the log-log
    # abscissa is symmetric, so the middle group moves only the intercept.
    for arrs in (_ms_anchor_arrays(), _ms_anchor_arrays(drop=())):
        assert fit_coupling_width_aware(
            *arrs, kind="microstrip")["A_exp"] == pytest.approx(-0.4817,
                                                                abs=5e-5)


def test_report_grades_the_width_aware_arm_on_the_real_microstrip_grid():
    """The gate's whole point: the width-aware surface must be judged, and on
    this grid it must pass. MEASURED: LOO 13.4 % vs the width-blind arm's
    19.4 % on identical folds."""
    x, w, k = _ms_anchor_arrays()
    rep = crosstalk_calibration_report(x, k, w_over_h=w, kind="microstrip")
    wa = rep["width_aware"]
    assert wa["ran"] is True
    assert wa["kind"] == "microstrip"
    assert wa["holdout"]["ran"] is True
    assert wa["holdout"]["mean_abs_rel_err"] < rep["holdout"]["mean_abs_rel_err"]
    assert wa["enrollment"]["ready"] is True
    names = {c["name"] for c in wa["enrollment"]["checks"]}
    assert names == {"geometry_span", "width_span", "holdout_generalizes",
                     "beats_width_blind_out_of_sample"}
    # Fitted on exactly the points that produced the shipped terms ⇒ identical.
    assert (wa["errors"]["fitted"]["mean_abs_rel_err"]
            == pytest.approx(wa["errors"]["shipped_width_aware"]
                             ["mean_abs_rel_err"], abs=1e-4))
    # ...and the arm's scoring is the public scorer, not a private shortcut.
    direct = width_aware_model_errors(
        x, w, k, a_coeff=wa["fit"]["A_coeff"], a_exp=wa["fit"]["A_exp"],
        b_coeff=wa["fit"]["B_coeff"], b_exp=wa["fit"]["B_exp"])
    assert direct == wa["errors"]["fitted"]


def test_stripline_width_blind_form_cannot_be_rescued_by_refitting():
    """A finding the gate makes visible for the first time: on stripline the
    width-blind form is not merely mis-calibrated, it is UNFITTABLE. Refit A,B
    freely on the measured grid and leave-one-out still lands ~44 %, failing
    the enrollment bar — while the width-aware surface on the same folds is
    ~5.5 %. That is the measured argument for a width term rather than new
    constants."""
    x, w, k = _sl_anchor_arrays()
    rep = crosstalk_calibration_report(x, k, w_over_h=w, kind="stripline")

    assert rep["holdout"]["ran"] is True
    assert rep["holdout"]["mean_abs_rel_err"] > 0.35
    assert rep["enrollment"]["ready"] is False
    blind_gen = next(c for c in rep["enrollment"]["checks"]
                     if c["name"] == "holdout_generalizes")
    assert blind_gen["pass"] is False

    wa = rep["width_aware"]
    assert wa["ran"] is True
    assert wa["holdout"]["mean_abs_rel_err"] < 0.10
    assert wa["enrollment"]["ready"] is True


def test_report_is_kind_aware_about_the_shipped_reference_models():
    """Grading stripline points against the microstrip IPC terms would be a
    category error, and no width-blind stripline calibration was ever fitted."""
    from kicad_mcp.analysis.impedance import _SL_COUPLING_A, _SL_COUPLING_B

    x, w, k = _sl_anchor_arrays()
    rep = crosstalk_calibration_report(x, k, w_over_h=w, kind="stripline")
    assert rep["kind"] == "stripline"
    assert rep["errors"]["shipped_calibrated"] is None
    expected = coupling_model_errors(x, k, a=_SL_COUPLING_A, b=_SL_COUPLING_B)
    assert (rep["errors"]["shipped_ipc"]["mean_abs_rel_err"]
            == expected["mean_abs_rel_err"])
    # ...and the microstrip default still scores the microstrip pair.
    ms = crosstalk_calibration_report(*_ms_anchor_arrays()[::2],
                                      kind="microstrip")
    assert ms["errors"]["shipped_calibrated"] is not None


def test_width_aware_arm_reports_why_it_could_not_run():
    """Unknown coverage is not coverage — an absent width term is reported,
    never silently treated as harmless."""
    x, w, k = _ms_anchor_arrays()
    no_w = crosstalk_calibration_report(x, k)["width_aware"]
    assert no_w["ran"] is False
    assert "w_over_h" in no_w["reason"]

    # One width: fittable as a width-blind group, not as a surface.
    single = [(xi, wi, ki) for xi, wi, ki in zip(x, w, k, strict=True) if wi == 1.0]
    one_w = crosstalk_calibration_report(
        [p[0] for p in single], [p[2] for p in single],
        w_over_h=[p[1] for p in single])["width_aware"]
    assert one_w["ran"] is False
    assert "distinct w_over_h" in one_w["reason"]


def test_width_aware_enrollment_demands_three_widths_not_two():
    """A 2-point power law passes exactly through its anchors and cannot be
    shown wrong, so 2 distinct w/h is enough to FIT and not enough to CERTIFY.
    The width-blind arm's own width_span check keeps its historical >= 2 bar."""
    x, w, k = _ms_anchor_arrays()
    two = [(xi, wi, ki) for xi, wi, ki in zip(x, w, k, strict=True) if wi in (0.5, 1.0)]
    rep = crosstalk_calibration_report(
        [p[0] for p in two], [p[2] for p in two], w_over_h=[p[1] for p in two])

    blind_span = next(c for c in rep["enrollment"]["checks"]
                      if c["name"] == "width_span")
    assert blind_span["pass"] is True, "width-blind bar is >= 2, unchanged"

    wa_span = next(c for c in rep["width_aware"]["enrollment"]["checks"]
                   if c["name"] == "width_span")
    assert wa_span["pass"] is False
    assert rep["width_aware"]["enrollment"]["ready"] is False


def test_width_aware_must_beat_the_width_blind_arm_out_of_sample():
    """Two extra parameters have to earn their place. On data with NO width
    dependence the width-aware fit chases noise into spurious exponents, its
    leave-one-out error rises above the width-blind arm's, and the gate refuses
    it — even though it still wins in-sample, which is exactly the trap."""
    a, b = 0.2129, 0.7237
    xs, ws, ks = [], [], []
    for w_over_h in (0.5, 1.0, 2.0):
        for i, s_over_h in enumerate((0.5, 1.0, 2.0, 3.0)):
            xs.append(s_over_h)
            ws.append(w_over_h)
            # width-independent truth + a small deterministic wobble
            wobble = 1.0 + 0.05 * ((i + int(w_over_h * 2)) % 3 - 1)
            ks.append(a * math.exp(-b * s_over_h) * wobble)

    rep = crosstalk_calibration_report(xs, ks, w_over_h=ws, kind="microstrip")
    wa = rep["width_aware"]
    assert wa["ran"] is True
    assert (wa["errors"]["fitted"]["mean_abs_rel_err"]
            <= rep["errors"]["fitted"]["mean_abs_rel_err"]), \
        "a richer model always wins in-sample — that is why the gate looks out"
    assert wa["holdout"]["mean_abs_rel_err"] > rep["holdout"]["mean_abs_rel_err"]
    beats = next(c for c in wa["enrollment"]["checks"]
                 if c["name"] == "beats_width_blind_out_of_sample")
    assert beats["pass"] is False
    assert wa["enrollment"]["ready"] is False


def test_width_aware_fit_input_validation():
    ok_x, ok_w, ok_k = [0.5, 1.0, 0.5, 1.0], [0.5, 0.5, 1.0, 1.0], \
        [0.2, 0.1, 0.15, 0.08]
    fit_coupling_width_aware(ok_x, ok_w, ok_k)          # baseline: valid

    with pytest.raises(ValueError, match="same length"):
        fit_coupling_width_aware([0.5, 1.0], [0.5], [0.2, 0.1])
    with pytest.raises(ValueError, match="k_meas must be > 0"):
        fit_coupling_width_aware(ok_x, ok_w, [0.2, 0.0, 0.15, 0.08])
    with pytest.raises(ValueError, match="w_over_h must be > 0"):
        fit_coupling_width_aware(ok_x, [0.5, 0.5, 0.0, 1.0], ok_k)
    with pytest.raises(ValueError, match=">= 2 distinct w_over_h"):
        fit_coupling_width_aware(ok_x, [1.0] * 4, ok_k)
    with pytest.raises(ValueError, match="< 2 distinct s_over_h"):
        fit_coupling_width_aware([0.5, 1.0, 0.5, 0.5], ok_w, ok_k)
    with pytest.raises(ValueError, match="kind must be"):
        fit_coupling_width_aware(ok_x, ok_w, ok_k, kind="coplanar")
    # Coupling that RISES with separation fits B <= 0; log(B) would hand back a
    # silent nan surface that validates exactly like a good one.
    with pytest.raises(ValueError, match="non-positive decay"):
        fit_coupling_width_aware(ok_x, ok_w, [0.1, 0.2, 0.15, 0.08])
    with pytest.raises(ValueError, match="kind must be"):
        crosstalk_calibration_report([0.5, 1.0, 2.0], [0.2, 0.1, 0.05],
                                     kind="coplanar")


def test_measure_crosstalk_reports_all_three_models_per_point():
    """`run_calibration_point` used to say 'no stripline calibration exists'.
    One does since SR-690, and a measurement should show every model at once."""
    import inspect

    from kicad_mcp.openems import xtalk as _x

    src = inspect.getsource(_x.run_calibration_point)
    assert "k_analytic_width_aware" in src
    assert "shipped_width_aware" in src
    assert "no stripline calibration exists" not in src
