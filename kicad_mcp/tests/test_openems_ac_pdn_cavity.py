"""Issue SR-91 — analytic self-check for the ac_pdn plane-cap / cavity fixture.

No solver here (these run in the default suite): they pin the closed-form side
of the ``ac_pdn`` plane-cap vs cavity-resonance study —

* the ``make_plane_pair`` emitter is deterministic (committed board + JSON are
  exactly what it produces now — no drift),
* the closed-form cavity modes + plane capacitance are self-consistent and
  match hand values,
* the committed board round-trips through ``analyze_ac_pdn`` as a *bare* plane
  pair (no caps discovered, plane-cap branch carries the expected C), and
* the premise the FDTD leg exists to demonstrate: the lumped model's only
  impedance peak sits far below the first true cavity mode — it is blind to the
  cavity resonances.

The full-wave leg (a single vertical lumped port swept past the first modes,
checked against ``expected_cavity.json``) is the solver-tier ``@pytest.mark.
openems`` test added alongside the verdict doc. See
``design/openems_ac_pdn_cavity_session_plan_2026-07-13.md``.
"""
from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.analysis.ac_pdn import analyze_ac_pdn, plane_capacitance
from kicad_mcp.analysis.impedance import parse_stackup
from kicad_mcp.openems.cavity import (
    cavity_z_peaks,
    compare_modes,
    lumped_vs_fdtd_ceiling,
)
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
EMITTER = EX / "make_plane_pair.py"
BOARD = EX / "plane_pair.kicad_pcb"
EXPECTED = EX / "expected_cavity.json"

_C0 = 299792458.0

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


def _load_emitter():
    """Import the standalone example emitter as a module (it isn't a package)."""
    spec = importlib.util.spec_from_file_location("make_plane_pair", EMITTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def emitter():
    return _load_emitter()


@pytest.fixture(scope="module")
def expected():
    return json.loads(EXPECTED.read_text())


# --- fixture determinism -----------------------------------------------------

def test_committed_board_matches_emitter(emitter):
    """The committed .kicad_pcb is byte-for-byte what the emitter produces now."""
    regenerated = emitter._emit_pcb(board_l=emitter.LX_MM, board_w=emitter.LY_MM)
    assert regenerated == BOARD.read_text()


def test_committed_expected_matches_emitter(emitter, expected):
    """The committed expected_cavity.json still reflects the closed form."""
    area = emitter.LX_MM * emitter.LY_MM
    c_plane = plane_capacitance(area, emitter.EPS_R, emitter.DIELECTRIC_MM)
    modes = emitter.cavity_modes(emitter.LX_MM, emitter.LY_MM, emitter.EPS_R,
                                 max_order=2)
    assert expected["known_answer"]["plane_capacitance_f"] == pytest.approx(c_plane)
    got = expected["known_answer"]["cavity_modes"]
    assert [(m["m"], m["n"]) for m in got] == [(m["m"], m["n"]) for m in modes]
    assert [m["f_hz"] for m in got] == pytest.approx([m["f_hz"] for m in modes])


# --- closed-form self-consistency -------------------------------------------

def test_cavity_modes_match_hand_values(emitter):
    """First four modes for 50×30 mm / FR4 land where hand calc says."""
    modes = emitter.cavity_modes(emitter.LX_MM, emitter.LY_MM, emitter.EPS_R)
    first_four = {(m["m"], m["n"]): m["f_hz"] for m in modes[:4]}
    assert set(first_four) == {(1, 0), (0, 1), (1, 1), (2, 0)}
    assert first_four[(1, 0)] == pytest.approx(1.4292e9, rel=1e-3)
    assert first_four[(0, 1)] == pytest.approx(2.382e9, rel=1e-3)
    assert first_four[(1, 1)] == pytest.approx(2.7779e9, rel=1e-3)
    assert first_four[(2, 0)] == pytest.approx(2.8584e9, rel=1e-3)


def test_cavity_modes_sorted_and_exclude_dc(emitter):
    modes = emitter.cavity_modes(emitter.LX_MM, emitter.LY_MM, emitter.EPS_R)
    assert (0, 0) not in {(m["m"], m["n"]) for m in modes}
    freqs = [m["f_hz"] for m in modes]
    assert freqs == sorted(freqs)


def test_mode_formula_general_case(emitter):
    """cavity_modes reproduces f_mn = (c/2√εr)·hypot(m/Lx, n/Ly) for an
    asymmetric plate — not just the committed geometry."""
    lx, ly, eps = 40.0, 25.0, 3.6
    v = _C0 / math.sqrt(eps)
    want_11 = (v / 2.0) * math.hypot(1 / (lx * 1e-3), 1 / (ly * 1e-3))
    modes = emitter.cavity_modes(lx, ly, eps)
    f11 = next(m["f_hz"] for m in modes if (m["m"], m["n"]) == (1, 1))
    assert f11 == pytest.approx(want_11)


# --- board round-trips as a bare plane pair ---------------------------------

def test_stackup_resolves_plane_pair():
    su = parse_stackup(BOARD)
    kinds = [l.kind for l in su]
    assert kinds == ["copper", "dielectric", "copper"]
    die = su[1]
    assert die.thickness_mm == pytest.approx(0.20)
    assert die.eps_r == pytest.approx(4.4)


def test_ac_pdn_sees_plane_only(expected):
    """analyze_ac_pdn treats the fixture as a lumped plane cap with no caps —
    exactly the isolation the study needs."""
    r = analyze_ac_pdn(BOARD, "VCC", v_ripple_v=0.05, i_transient_a=1.0,
                       return_net="GND", f_start_hz=1e4, f_stop_hz=1e9)
    assert r["ok"] is True
    assert not r["branches"]["caps"]          # no decoupling caps on the board
    c_branch = r["branches"]["plane_cap_f"]
    assert c_branch == pytest.approx(
        expected["known_answer"]["plane_capacitance_f"], rel=1e-6)


def test_lumped_peak_is_blind_to_first_cavity_mode(expected):
    """The premise the FDTD leg validates: the lumped model's only |Z| peak is
    an LC artifact far below the first true cavity resonance (1.43 GHz), so the
    lumped ac_pdn cannot represent the plane's real resonant behaviour."""
    r = analyze_ac_pdn(BOARD, "VCC", v_ripple_v=0.05, i_transient_a=1.0,
                       return_net="GND", f_start_hz=1e4, f_stop_hz=3e9)
    f10 = expected["known_answer"]["first_mode_hz"]
    assert r["peak"]["freq_hz"] < 0.5 * f10   # lumped peak well below mode (1,0)


# --- pure-math oracle-grading helpers (no solver) ---------------------------

def _lorentzian_zsweep(mode_freqs, *, f_lo=1e8, f_hi=4e9, n=4000,
                       gamma_frac=0.01, amp=100.0, baseline=1.0):
    """Synthetic |Z(f)| = baseline + Σ Lorentzian peaks at mode_freqs — a stand-in
    for an FDTD cavity response, so the peak-finder can be tested without a solver."""
    f = np.linspace(f_lo, f_hi, n)
    z = np.full_like(f, baseline)
    for f0 in mode_freqs:
        g = gamma_frac * f0
        z = z + amp * g * g / ((f - f0) ** 2 + g * g)
    return f, z


def test_cavity_z_peaks_on_synthetic_lorentzians(expected):
    """cavity_z_peaks recovers the first four closed-form mode frequencies from a
    synthetic |Z(f)| built as sharp Lorentzians at exactly those modes."""
    modes = expected["known_answer"]["cavity_modes"][:4]
    mode_f = [m["f_hz"] for m in modes]
    f, z = _lorentzian_zsweep(mode_f)
    peaks = cavity_z_peaks(f, z, np.zeros_like(z), n_peaks=4)
    assert len(peaks) == 4
    got = sorted(p["f_hz"] for p in peaks)
    for f_got, f_want in zip(got, sorted(mode_f)):
        assert f_got == pytest.approx(f_want, rel=5e-3)   # within grid resolution


def test_cavity_z_peaks_respects_min_separation():
    """Two maxima closer than min_sep_frac collapse to the single stronger one."""
    f = np.linspace(1e8, 4e9, 4000)
    # Two poles 1% apart (< default 2% separation); the taller must win.
    z = (100.0 * (1e7 ** 2) / ((f - 2.00e9) ** 2 + 1e7 ** 2)
         + 40.0 * (1e7 ** 2) / ((f - 2.02e9) ** 2 + 1e7 ** 2))
    peaks = cavity_z_peaks(f, z, np.zeros_like(z), n_peaks=4, min_sep_frac=0.02)
    assert len(peaks) == 1
    assert peaks[0]["f_hz"] == pytest.approx(2.00e9, rel=5e-3)


def test_cavity_z_peaks_search_band_excludes_out_of_band(expected):
    """A large low-frequency capacitive-tail bump (below the first mode) and a
    near-f_max artifact must be excluded by the [f_lo, f_hi] search band, so the
    modal peaks win even when the out-of-band features have bigger |Z|."""
    modes = expected["known_answer"]["cavity_modes"][:2]
    mode_f = [m["f_hz"] for m in modes]
    f, z = _lorentzian_zsweep(mode_f, amp=30.0)
    # Add a huge sub-GHz bump + a huge near-f_max bump (both out of [1, 3.1] GHz).
    z = z + 200.0 * (3e7 ** 2) / ((f - 3e8) ** 2 + 3e7 ** 2)
    z = z + 200.0 * (3e7 ** 2) / ((f - 3.9e9) ** 2 + 3e7 ** 2)
    unbanded = cavity_z_peaks(f, z, np.zeros_like(z), n_peaks=2)
    assert any(p["f_hz"] < 1e9 for p in unbanded)          # tail wins without a band
    banded = cavity_z_peaks(f, z, np.zeros_like(z), n_peaks=2,
                            f_lo_hz=1.0e9, f_hi_hz=3.1e9)
    got = sorted(p["f_hz"] for p in banded)
    for f_got, f_want in zip(got, sorted(mode_f)):
        assert f_got == pytest.approx(f_want, rel=5e-3)


def test_compare_modes_pass_and_fail(expected):
    """compare_modes passes when every peak is within tolerance and fails when a
    single mode is shifted past it."""
    modes = expected["known_answer"]["cavity_modes"][:4]
    exact = [m["f_hz"] for m in modes]
    ok = compare_modes(exact, modes, within_pct=5.0)
    assert ok["all_pass"] is True
    assert ok["n_checked"] == 4
    assert all(r["err_pct"] == pytest.approx(0.0, abs=1e-9) for r in ok["modes"])

    shifted = list(exact)
    shifted[2] = exact[2] * 1.10          # 10% off — outside the ±5% bar
    bad = compare_modes(shifted, modes, within_pct=5.0)
    assert bad["all_pass"] is False
    assert sum(1 for r in bad["modes"] if not r["pass"]) == 1


def test_cavity_point_solves_a_closed_pec_box_by_default(monkeypatch):
    """#522: ``run_cavity_point`` defaults to a closed PEC box and hands that
    to the solver; MUR (measured diverging on every cavity gate's box) is
    opt-in. The solver is stubbed — this pins the default, not a solve."""
    import inspect

    from silkroute.em.openems import run as run_facade

    from kicad_mcp.openems.cavity import run_cavity_point

    assert inspect.signature(run_cavity_point).parameters[
        "boundary"].default == "PEC"
    seen = {}

    def fake(*a, **k):
        seen.update(k)
        return {"ok": False, "error": "stop here"}

    monkeypatch.setattr(run_facade, "simulate_ports", fake)
    run_cavity_point("x.kicad_pcb", port_at_mm=(1.0, 1.0))
    assert seen["boundary"] == "PEC"
    run_cavity_point("x.kicad_pcb", port_at_mm=(1.0, 1.0), boundary="MUR")
    assert seen["boundary"] == "MUR"


def test_lumped_vs_fdtd_ceiling_synthetic(expected):
    """A lumped sweep that stays flat through the first cavity mode diverges from
    an FDTD sweep that has a pole there — the ceiling lands below f10, N > 1."""
    f10 = expected["known_answer"]["first_mode_hz"]
    ff, zf = _lorentzian_zsweep([f10], amp=500.0, baseline=5.0)   # FDTD: pole at f10
    fl = np.linspace(1e8, 4e9, 2000)
    zl = np.full_like(fl, 5.0)                                    # lumped: flat, blind
    out = lumped_vs_fdtd_ceiling(
        {"freq_hz": fl, "z_ohm": zl}, {"freq_hz": ff, "z_ohm": zf},
        tol_db=2.0, first_mode_hz=f10)
    assert out["ceiling_hz"] is not None
    assert out["ceiling_hz"] < f10
    assert out["N"] is not None and out["N"] > 1.0


# --- #523: modes named by mirror symmetry (no solver) -------------------------

#: The issue's two measured peak lists (GHz): the gate's 150k-step window and
#: a 450k one. Both pass nearest-peak matching with different labels.
PEAKS_150K = [1.4611, 2.3386, 2.4166, 2.7676, 2.8378, 2.9041]
PEAKS_450K = [1.4026, 1.4611, 2.3386, 2.4127, 2.8378, 2.9002]


def test_nearest_peak_matching_does_not_pin_the_pair(expected):
    """Why #523 exists: nearest-peak matching passes both lists and names a
    different peak the (1,1) and the (2,0) in each."""
    modes = expected["known_answer"]["cavity_modes"]
    got = {}
    for tag, ghz in (("150k", PEAKS_150K), ("450k", PEAKS_450K)):
        v = compare_modes([g * 1e9 for g in ghz], modes, within_pct=5.0, n_check=4)
        assert v["all_pass"]
        got[tag] = [r["f_measured_hz"] for r in v["modes"][2:4]]
    assert got["150k"] != got["450k"]


def test_mode_parity_and_mirror_points():
    from silkroute.em.openems.cavity_parity import mirror_points, mode_parity

    assert [mode_parity(m, n) for m, n in ((1, 0), (0, 1), (1, 1), (2, 0))] == \
        ["-+", "+-", "--", "++"]
    pts = mirror_points((8.0, 5.0), (0.0, 0.0, 50.0, 30.0))
    assert pts == [(8.0, 5.0), (42.0, 5.0), (8.0, 25.0), (42.0, 25.0)]
    # Mirrors are about the plate's own centre, not the origin.
    assert mirror_points((12.0, 7.0), (10.0, 5.0, 20.0, 9.0))[3] == (18.0, 7.0)


#: A 150k-step gate window: 626 samples, 19.5 ns.
_DT = 31.18e-12
_T = np.arange(626) * _DT
_PLATE = (0.0, 0.0, 50.0, 30.0)


def _ringing_records(mode_f_hz: dict, at=(50 / 6, 5.0)):
    """Synthetic gap voltages at the four mirror points and the port current
    of a LOSSLESS plane pair cut off while it still rings: a Gaussian current
    pulse into modes ``{(m, n): f_hz}``, each an undamped resonator weighted by
    its shape at the port and at the point."""
    from silkroute.em.openems.cavity_parity import mirror_points

    t0, tau, fc = 1.0e-9, 0.15e-9, 2.2e9
    i_t = np.exp(-(((_T - t0) / tau) ** 2)) * np.cos(2 * np.pi * fc * (_T - t0))
    pts = mirror_points(at, _PLATE)

    def shape(m, n, p):
        return math.cos(m * math.pi * p[0] / 50.0) * math.cos(n * math.pi * p[1] / 30.0)

    u = []
    for p in pts:
        g = np.zeros_like(_T)
        for (m, n), f0 in mode_f_hz.items():
            g += shape(m, n, pts[0]) * shape(m, n, p) * np.sin(2 * np.pi * f0 * _T)
        u.append(np.convolve(i_t, g)[: _T.size] * 1e9 * _DT)   # ~100 Ω peaks
    return u, i_t


#: The measured 150k gate modes (#523), each ~2 % above the closed form.
_MEASURED = {(1, 0): 1.461e9, (0, 1): 2.415e9, (1, 1): 2.839e9, (2, 0): 2.902e9}


def _class_peaks(mode_f_hz, *, sigma_t):
    from silkroute.em.openems.cavity_parity import (
        damped_spectrum,
        parity_class_peaks,
        parity_class_spectra,
    )

    u, i_t = _ringing_records(mode_f_hz)
    f = np.linspace(1e8, 4e9, 1001)
    sigma = sigma_t / _T[-1]
    spec = parity_class_spectra(
        [damped_spectrum(_T, x, f, sigma_per_s=sigma) for x in u],
        damped_spectrum(_T, i_t, f, sigma_per_s=sigma))
    return parity_class_peaks(f, spec, n_peaks=3, f_lo_hz=1e9, f_hi_hz=3.1e9)


def test_damping_removes_the_truncation_sidelobes():
    """An undamped record cut off mid-ring has a sidelobe ~1.5/T beside each
    mode (78 MHz at 19.5 ns) — the "unpredicted" 2.338 GHz of #523 is the
    (0,1)'s; at s = 3/T + jω it is gone, and the mode does not move."""
    near_hz = 100e6
    raw = _class_peaks(_MEASURED, sigma_t=0.0)
    damped = _class_peaks(_MEASURED, sigma_t=3.0)
    assert [round(p["f_hz"] / 1e9, 4) for p in raw["+-"][:3]] == \
        [2.4166, 2.4907, 2.3386]
    for key in ("-+", "+-", "--", "++"):
        mode, raw_rivals = raw[key][0], raw[key][1:]
        assert any(abs(p["f_hz"] - mode["f_hz"]) < near_hz
                   and p["z_ohm"] > 0.15 * mode["z_ohm"] for p in raw_rivals), raw[key]
        top = damped[key][0]
        assert top["f_hz"] == pytest.approx(mode["f_hz"], abs=8e6)
        for p in damped[key][1:]:
            assert abs(p["f_hz"] - top["f_hz"]) > near_hz, damped[key]
            assert p["z_ohm"] < 0.2 * top["z_ohm"], damped[key]


def test_parity_classes_name_the_close_pair(expected):
    """Each class holds only its own parity: the (1,1) and (2,0), 63 MHz
    apart, land in different classes, and the assignment passes."""
    from silkroute.em.openems.cavity_parity import assign_modes_by_parity

    cp = _class_peaks(_MEASURED, sigma_t=3.0)
    for (m, n), f0 in _MEASURED.items():
        key = ("-" if m % 2 else "+") + ("-" if n % 2 else "+")
        assert cp[key][0]["f_hz"] == pytest.approx(f0, rel=2e-3)
    v = assign_modes_by_parity(cp, expected["known_answer"]["cavity_modes"],
                               within_pct=5.0, n_check=4)
    assert v["all_pass"], v
    assert [r["f_measured_hz"] for r in v["modes"]] == pytest.approx(
        [_MEASURED[(r["m"], r["n"])] for r in v["modes"]], rel=2e-3)


def test_parity_readout_reads_the_engine_records(tmp_path, expected):
    """``run_cavity_point``'s reader on records in the engine's file format
    (``%`` header, ``t value`` rows): port 1's current, ports 1-4's voltage."""
    from silkroute.em.openems.cavity import _parity_readout
    from silkroute.em.openems.cavity_parity import assign_modes_by_parity

    u, i_t = _ringing_records(_MEASURED)
    for name, x in [("port_it_1", i_t)] + [(f"port_ut_{k + 1}", v) for k, v in enumerate(u)]:
        rows = "\n".join(f"{t:.12e}\t{v:.12e}" for t, v in zip(_T, x, strict=True))
        (tmp_path / name).write_text("% time-domain probe\n% t/s\tvalue\n" + rows + "\n")
    out = _parity_readout(tmp_path, np.linspace(1e8, 4e9, 1001),
                          points=[(0.0, 0.0)] * 4, sigma_t=3.0, n_peaks=3,
                          f_lo_hz=1e9, f_hi_hz=3.1e9)
    assert out["window_s"] == pytest.approx(_T[-1])
    assert out["sigma_per_s"] == pytest.approx(3.0 / _T[-1])
    v = assign_modes_by_parity(out["classes"], expected["known_answer"]["cavity_modes"],
                               within_pct=5.0, n_check=4)
    assert v["all_pass"], v


def _peaks(**by_class):
    return {k: [{"f_hz": f * 1e9, "z_ohm": z} for f, z in v]
            for k, v in by_class.items()}


def test_assign_modes_fails_when_the_pair_is_swapped(expected):
    """(1,1) measured where the (2,0) belongs and the reverse: each is within
    5 % of its own closed form, but the order is wrong, so the gate fails."""
    from silkroute.em.openems.cavity_parity import assign_modes_by_parity

    modes = expected["known_answer"]["cavity_modes"]
    good = _peaks(**{"-+": [(1.461, 50)], "+-": [(2.415, 50)],
                     "--": [(2.839, 70)], "++": [(2.902, 16)]})
    assert assign_modes_by_parity(good, modes, within_pct=5.0, n_check=4)["all_pass"]
    swapped = _peaks(**{"-+": [(1.461, 50)], "+-": [(2.415, 50)],
                        "--": [(2.902, 70)], "++": [(2.839, 16)]})
    v = assign_modes_by_parity(swapped, modes, within_pct=5.0, n_check=4)
    assert all(r["err_pct"] <= 5.0 for r in v["modes"])
    assert v["order_ok"] is False and v["all_pass"] is False


def test_assign_modes_fails_on_an_unpredicted_rival(expected):
    """An unpredicted peak of the (1,1)'s parity as strong as half the mode
    makes the class ambiguous: the gate fails, whichever peak is nearer. A
    weak sidelobe (a tenth) does not."""
    from silkroute.em.openems.cavity_parity import assign_modes_by_parity

    modes = expected["known_answer"]["cavity_modes"]
    base = {"-+": [(1.461, 50)], "+-": [(2.415, 50)], "++": [(2.902, 16)]}
    weak = _peaks(**base, **{"--": [(2.839, 70), (2.767, 7)]})
    assert assign_modes_by_parity(weak, modes, within_pct=5.0, n_check=4)["all_pass"]
    rival = _peaks(**base, **{"--": [(2.839, 70), (2.767, 35)]})
    v = assign_modes_by_parity(rival, modes, within_pct=5.0, n_check=4)
    row = next(r for r in v["modes"] if (r["m"], r["n"]) == (1, 1))
    assert row["rival_ratio"] == pytest.approx(0.5) and row["pass"] is False
    assert v["all_pass"] is False


def test_assign_modes_never_borrows_a_peak_of_another_parity(expected):
    """A peak right on the (1,1)'s closed form but of the (1,0)'s parity does
    not stand in for an empty (1,1) class, and the (1,0) still takes its own
    strongest peak."""
    from silkroute.em.openems.cavity_parity import assign_modes_by_parity

    modes = expected["known_answer"]["cavity_modes"]
    cp = _peaks(**{"-+": [(1.461, 50), (2.778, 5)], "+-": [(2.415, 50)],
                   "--": [], "++": [(2.902, 16)]})
    v = assign_modes_by_parity(cp, modes, within_pct=5.0, n_check=4)
    rows = {(r["m"], r["n"]): r for r in v["modes"]}
    assert rows[(1, 1)]["f_measured_hz"] is None and rows[(1, 1)]["pass"] is False
    assert rows[(1, 0)]["f_measured_hz"] == pytest.approx(1.461e9)
    assert v["all_pass"] is False


# --- solver tier: FDTD reproduces the closed-form cavity modes --------------

@pytest.mark.openems
@requires_openems
def test_fdtd_reproduces_cavity_modes(expected):
    """PRIMARY oracle check (issue SR-91): the general FDTD mesh reproduces the
    closed-form plane-pair cavity modes, each one named by its symmetry.

    One vertical lumped port at the asymmetric interior site (Lx/6, Ly/6)
    excites the first four modes together; voltage probes at its three mirror
    images about the plate's centre lines split the response into the four
    parity classes (#523), so the (1,1) is read where m and n are both odd and
    the (2,0) where both are even, not by which peak is nearer its closed-form
    value. Each of the first four modes must be its class's dominant peak,
    within ±5 % of ``expected_cavity.json``, in the closed form's order —
    frequency, not magnitude (the lumped-port vertical discontinuity offsets
    |Z| but not the poles). The full agreement table + validity ceiling live
    in the verdict doc ``design/openems_ac_pdn_cavity_2026-07-13.md``.
    """
    from kicad_mcp.openems.cavity import assign_modes_by_parity, run_cavity_point

    port_at = expected["fdtd_port"]["at_mm"]
    modes = expected["known_answer"]["cavity_modes"]
    n_check = expected["pass_criteria"]["n_modes_checked"]
    within = expected["pass_criteria"]["mode_freq_within_pct"]
    plate = (0.0, 0.0, expected["inputs"]["plate_lx_mm"],
             expected["inputs"]["plate_ly_mm"])

    # #431: a closed PEC box, not MUR. Under MUR this box diverged on every
    # solve (the energy left the excitation peak between timestep 25k and 43k
    # and grew ~10 orders of magnitude by 58k). PEC is stable and lossless but
    # for the 50 Ω port, so its modes still ring when the 150k-step (19 ns)
    # window ends. |S11| overshoots 0 dB (+1.7 dB, energy left in the box),
    # which the resonator grading waives.
    # #523: the cut-off ring puts sidelobes ~1/T apart around every mode in
    # |Z_in| (2.338 GHz beside the (0,1), 2.767 GHz beside the (1,1)), and the
    # nearest-peak match took 2.767 for the (1,1) and the (1,1) for the
    # (2,0). The classes are read off a spectrum damped by 3/T, which drops
    # those sidelobes under a tenth of their mode. Measured at 150k and 450k
    # steps alike: (1,0) 1.461, (0,1) 2.414, (1,1) 2.838, (2,0) 2.89-2.90 GHz.
    # The box is kept small (#103: a taller box adds air-box peaks of its own):
    # 2 mm above, 2 mm below — 0.5 mm below puts the PEC lid close enough to
    # load the plate edges ((1,0) +3.05 %).
    run = run_cavity_point(BOARD, port_at_mm=port_at, f_max_hz=4e9, n_freq=1001,
                           n_peaks=3, search_lo_hz=1.0e9, search_hi_hz=3.1e9,
                           z_air_above_mm=2.0, z_air_below_mm=2.0,
                           boundary="PEC", nr_timesteps=150_000,
                           mirror_plate_mm=plate)
    assert run["ok"], run.get("error")
    # #257: grade the run first — as a resonator (it is meant to ring).
    assert_run_healthy(run["result"], resonator=True)
    verdict = assign_modes_by_parity(run["parity"]["classes"], modes,
                                     within_pct=within, n_check=n_check)
    assert verdict["all_pass"], verdict
