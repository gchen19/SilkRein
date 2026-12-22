"""Issue SR-91 — edge via-fence cavity-suppression study (solver tier + port pin).

The fenced follow-on to ``test_openems_ac_pdn_cavity.py``: a grounded plane
pair with a λ/10 perimeter GND via ring (``make_via_fence.py``).  An open-edge
plate pair is a magnetic-side-wall cavity with modes ``f_mn``; a dense
perimeter fence turns the edges toward **electric** walls, which pushes the
in-band resonances *up* — that is how the fence suppresses edge modes.  There
is no clean closed form for the fenced cavity, so the solver test grades the
fenced FDTD result against the recorded *open-edge baseline*
(``expected_via_fence.json``), not a new analytic answer.

Fast analytic self-checks for the fixture live in
``test_openems_field_scaffolds.py``; this file adds the port-site pin (fast)
the gate's peak grader run on recorded spectra (fast), and the real
``@openems`` study gate (solver — quiet box only).  Full numbers
+ physics live in the verdict doc ``design/openems_via_fence_2026-07-13.md``.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
BOARD = EX / "via_fence.kicad_pcb"
EXPECTED = EX / "expected_via_fence.json"
RECORDED = EX / "fdtd_via_fence_result.json"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, EX / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def expected():
    return json.loads(EXPECTED.read_text())


def test_port_site_off_nodal_lines_and_mirrors_plane_pair(expected):
    """The probe site is (Lx/6, Ly/6) — off the nodal lines of all four baseline
    modes (the ac_pdn study's hard-won lesson: (Lx/4, Ly/4) nulls (2,0)) — and
    identical to make_plane_pair's, so fenced vs unfenced probe the same site."""
    vf, pp = _load("make_via_fence"), _load("make_plane_pair")
    assert expected["fdtd_port"]["at_mm"] == pytest.approx(
        [vf.LX_MM / 6.0, vf.LY_MM / 6.0])
    assert list(vf.PORT_XY_MM) == pytest.approx(list(pp.PORT_XY_MM))


# --- the gate's reading: is the open-edge ladder deleted? ---------------------

#: Timestep budget of the fenced solve (#289). The via-fine mesh stretches the
#: excitation to 52,153 timesteps; the engine-health rule wants the run to cover
#: it at least 3x (156,459), or the run is ``under_integrated``. SR-91's 120 k
#: was 2.3x. 180 k is 3.45x, the budget #244's live-rail legs used too, so the
#: three fences are read under one integration rule.
FENCED_NR_TIMESTEPS = 180_000

#: A fenced peak at or below 1.05 x f01 counts as a surviving open-edge mode if
#: it reaches this fraction of the open-edge control's f10 peak (#289). A peak's
#: height grows with the run on these near-lossless boxes, so the control is cut
#: to the fenced run's physical time (#529): 12.50 ohm, where the older 60 k
#: control (1.6x as long, and a diverging MUR run) read 20.44. Measured at the
#: gate's settings (λ/55, 180 k): the grounded fence's weak peaks there reach
#: 0.232x (2.90 ohm at 2.424 GHz); the live-rail fences of #244, where the ring
#: is *not* a wall and f10 survives, keep f10 at 0.778-0.906x. 0.4 sits between
#: them (geometric mid 0.42): 5.0 ohm, where 0.25 x 20.44 was 5.1.
#:
#: Why not a floor relative to the run's own tallest peak (#244's ">= 0.5x"):
#: on these spectra it cannot tell the two cases apart. The grounded fence's
#: weak peaks reach 0.50 / 0.58 / 0.68x of its tallest; a surviving f10 reads
#: 0.69-0.72x of the tallest on the live-rail fences and 0.73x on the open-edge
#: control itself. No ratio passes the first and fails the second.
SURVIVOR_FRAC = 0.4

#: Peak lists of #244's live-rail fenced legs at this gate's settings
#: (``fdtd_live_rail_fence_result.json``, ``2l_fenced_180k`` /
#: ``4l_fenced_180k``): the same ring, passing through a VCC plane, where every
#: open-edge mode survives. Kept here as the grader's negative control.
LIVE_RAIL_180K_PEAKS = {
    "2l": [(1.0711e9, 2.8180), (1.3948e9, 11.3211), (1.9642e9, 2.7137),
           (2.3269e9, 10.8653), (2.7442e9, 15.6828), (3.2824e9, 2.2541)],
    "4l": [(1.0750e9, 2.6201), (1.3948e9, 9.7241), (1.9798e9, 2.5517),
           (2.3347e9, 9.6602), (2.7481e9, 14.1335), (3.2824e9, 2.6650)],
}


@pytest.fixture(scope="module")
def recorded():
    return json.loads(RECORDED.read_text())


def _control_f10_ohm(recorded: dict, f10: float) -> float:
    """The open-edge control's f10 peak height (the recorded λ/50 control, over
    the same physical time as the 180 k fenced run, #529)."""
    near = [p for p in recorded["control_open_edge"]["peaks"]
            if abs(p["f_hz"] - f10) <= 0.05 * f10]
    return max(p["z_ohm"] for p in near)


def grade_fenced_peaks(peaks: list[dict], *, f10: float, f01: float,
                       control_f10_ohm: float) -> list[str]:
    """Why a fenced ``|Z_in|`` peak list does not show the open-edge ladder
    deleted — empty when it does (#289).

    Two readings. The fenced cavity's strongest resonance (its fundamental, the
    f11-class mode) lies above 1.05 x f01, clear of the open-edge ladder. And no
    peak at or below 1.05 x f01 keeps :data:`SURVIVOR_FRAC` of the open-edge
    control's f10 height: a weak peak there is an air-box or port artefact
    (#103, #244), not a mode the fence left standing.
    """
    if not peaks:
        return ["no |Z_in| peaks in the search band"]
    misses = []
    tallest = max(peaks, key=lambda p: p["z_ohm"])
    if not tallest["f_hz"] > 1.05 * f01:
        misses.append(f"tallest peak {tallest} is not above 1.05 x f01 "
                      f"({1.05 * f01 / 1e9:.4f} GHz)")
    floor = SURVIVOR_FRAC * control_f10_ohm
    survivors = [p for p in peaks
                 if p["f_hz"] <= 1.05 * f01 and p["z_ohm"] >= floor]
    if survivors:
        misses.append(
            f"open-edge modes survive: {survivors} reach >= {floor:.2f} ohm "
            f"({SURVIVOR_FRAC} x the control's f10 peak) at or below "
            "1.05 x f01")
    return misses


def test_grader_passes_the_recorded_fenced_runs(expected, recorded):
    """The grounded fence's recorded spectra (SR-91's 120 k run and #289's
    180 k one) pass the grader."""
    baseline = expected["baseline_open_cavity"]["cavity_modes"]
    f10, f01 = baseline[0]["f_hz"], baseline[1]["f_hz"]
    ref = _control_f10_ohm(recorded, f10)
    for key in ("fenced", "fenced_180k"):
        assert grade_fenced_peaks(recorded[key]["peaks"], f10=f10, f01=f01,
                                  control_f10_ohm=ref) == [], key
    assert recorded["fenced_180k"]["nr_timesteps"] == FENCED_NR_TIMESTEPS


def test_grader_fails_where_the_open_edge_modes_survive(expected, recorded):
    """Negative controls: the open-edge control itself, and #244's live-rail
    fences (the ring passes through a VCC plane, f10 survives), fail it."""
    baseline = expected["baseline_open_cavity"]["cavity_modes"]
    f10, f01 = baseline[0]["f_hz"], baseline[1]["f_hz"]
    ref = _control_f10_ohm(recorded, f10)
    assert grade_fenced_peaks(recorded["control_open_edge"]["peaks"], f10=f10,
                              f01=f01, control_f10_ohm=ref)
    for leg, pk in LIVE_RAIL_180K_PEAKS.items():
        peaks = [{"f_hz": f, "z_ohm": z} for f, z in pk]
        misses = grade_fenced_peaks(peaks, f10=f10, f01=f01,
                                    control_f10_ohm=ref)
        assert misses and "survive" in misses[-1], leg


def test_recorded_180k_run_was_healthy(recorded):
    """#289: the recorded 180 k run covers its excitation >= 3x and passes the
    cavity health rule; SR-91's 120 k run did not cover it 3x."""
    engine = recorded["fenced_180k"]["engine_health"]
    assert engine["excitation_covered"] is True
    assert engine["run_timesteps"] >= 3 * engine["excite_timesteps"]
    assert recorded["fenced_180k"]["cavity_run_misses"] == []
    assert recorded["fenced_nr_timesteps"] < 3 * engine["excite_timesteps"]


def test_recorded_control_is_a_sound_run_over_the_fenced_runs_window(recorded):
    """#529: the height reference comes from a run that lost energy, cut to the
    same number of excitation lengths as the fenced run it is compared with."""
    control, fenced = recorded["control_open_edge"], recorded["fenced_180k"]
    assert control["settings"]["boundary"] == "PEC"
    assert control["long_run_health"]["cavity_run_misses"] == []
    assert control["long_run_health"]["ended_at_peak"] is False

    def window(engine):
        return engine["run_timesteps"] / engine["excite_timesteps"]
    assert window(control["engine_health"]) == pytest.approx(
        window(fenced["engine_health"]), rel=0.01)


# --- solver tier: the fence deletes the open-edge mode ladder -----------------

@pytest.mark.openems
@requires_openems
def test_via_fence_fdtd_shifts_modes(expected, recorded):
    """STUDY GATE (issue SR-91, hardened in #289): the λ/10 perimeter via
    fence deletes the open-edge cavity modes. The fenced cavity's strongest
    resonance lies above f01 (the whole open-edge ladder up to ~f01 is
    cleared, not merely perturbed), and nothing at or below 1.05 x f01 keeps
    a quarter of the open-edge f10 peak (:func:`grade_fenced_peaks`).

    Loose + deterministic by design: the fenced fundamental is the f11-class
    electric-wall mode (2.67-2.69 GHz measured ≈ 1.9x f10 — PEC and PMC
    cavities share
    f_mn; electric walls forbid m or n = 0). Tight shift/Q numbers live in
    the verdict doc.

    The run is graded for health first (#289): SR-91's 120 k timesteps
    covered the excitation only 2.3x, which the engine calls
    ``under_integrated``. The weak peaks a longer run resolves (1.96, 2.19,
    2.42 GHz, 2.1-2.9 ohm) are why ``min(peaks) > 1.05 x f01`` gave way to a
    height-aware reading.

    Settings are the study's validated ones: f_max 4 GHz (5 GHz made the
    open-edge control MUR-unstable), search band [1, 3.4] GHz (above the
    capacitive tail, below the near-f_max ABC artifact), lambda_frac=55
    (λ/50's thirds-rule straddles collide on the 0.6/0.3 via — see
    run_cavity_point), :data:`FENCED_NR_TIMESTEPS`, solved in a closed PEC
    box since #522 (the study's MUR box diverges past ~270 k steps). ~4 min
    on a quiet box.
    """
    from kicad_mcp.openems.cavity import run_cavity_point

    port_at = expected["fdtd_port"]["at_mm"]
    baseline = expected["baseline_open_cavity"]["cavity_modes"]
    f10 = baseline[0]["f_hz"]
    f01 = baseline[1]["f_hz"]

    # #522: a closed PEC box, not MUR. The study's MUR 2 / 0.5 mm box is
    # bounded over the gate's 180 k steps (energy after the excitation stays
    # 8 dB under its excitation peak, flat tail) but diverges past ~270 k: at
    # 3x (540 k) the energy ends 172 dB over that peak, |S11| +52 dB, on both
    # solves. PEC, 2 mm above and below (#431's box), gives the same six peaks
    # to the last printed digit at 180 k and stays bounded at 540 k. The weak
    # peaks below the 2.69 GHz fundamental (1.49 ... 2.43 GHz, 234 MHz apart)
    # are that mode's window sidelobes: at 540 k they close to 70 MHz apart
    # and the one tall peak left is 2.746 GHz (8.0 ohm).
    # #103: the box is kept small so the air box's own spurious modes do not
    # enter the peak list (on 6/6 mm the lowest peak was a 2.03 GHz one).
    run = run_cavity_point(BOARD, port_at_mm=port_at, f_max_hz=4e9, n_freq=1001,
                           n_peaks=6, lambda_frac=55,
                           nr_timesteps=FENCED_NR_TIMESTEPS,
                           search_lo_hz=1.0e9, search_hi_hz=3.4e9,
                           z_air_above_mm=2.0, z_air_below_mm=2.0,
                           boundary="PEC")
    assert run["ok"], run.get("error")
    # Grade the run before reading a number off it (#257): a closed cavity
    # read for its poles, so as a resonator (#289's shim, now #283's helper).
    assert_run_healthy(run["result"], resonator=True)
    peaks = run["peaks"]
    misses = grade_fenced_peaks(peaks, f10=f10, f01=f01,
                                control_f10_ohm=_control_f10_ohm(recorded, f10))
    assert not misses, (misses, peaks)
