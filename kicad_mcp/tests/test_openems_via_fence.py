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
and the real ``@openems`` study gate (solver — quiet box only).  Full numbers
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


# --- solver tier: the fence shifts the edge modes up -------------------------

@pytest.mark.openems
@requires_openems
def test_via_fence_fdtd_shifts_modes(expected):
    """STUDY GATE (issue SR-91): the λ/10 perimeter via fence suppresses the
    open-edge cavity modes — every fenced in-band ``|Z_in(f)|`` peak lands
    *above* the open-edge first mode f10, and above f01 too (the whole
    open-edge mode ladder up to ~f01 is cleared, not merely perturbed).

    Loose + deterministic by design: the fenced first resonance is the
    f11-class electric-wall mode (~2.8-3.0 GHz ≈ 2× f10 — PEC and PMC
    cavities share f_mn; electric walls forbid m or n = 0); the bar here is
    well below that but safely above f10's ±5% FDTD error band.  Tight
    shift/Q numbers live in the verdict doc.

    Settings are the study's validated ones: f_max 4 GHz (5 GHz made the
    open-edge control MUR-unstable), search band [1, 3.4] GHz (above the
    capacitive tail, below the near-f_max ABC artifact), lambda_frac=55
    (λ/50's thirds-rule straddles collide on the 0.6/0.3 via — see
    run_cavity_point), 120k timesteps (the via-fine mesh shrinks the CFL
    timestep; 60k would truncate the excitation pulse — no ring-down).
    """
    from kicad_mcp.openems.cavity import run_cavity_point

    port_at = expected["fdtd_port"]["at_mm"]
    baseline = expected["baseline_open_cavity"]["cavity_modes"]
    f10 = baseline[0]["f_hz"]
    f01 = baseline[1]["f_hz"]

    # #103: a closed resonator under MUR, meant to ring, kept off the 6 mm
    # default box so the air box's own spurious modes do not enter the peak
    # list (on 6/6 mm the lowest peak was a 2.03 GHz one, under 1.05 x f01).
    # This is the box the study was recorded on: 2 mm above, 0.5 mm below.
    run = run_cavity_point(BOARD, port_at_mm=port_at, f_max_hz=4e9, n_freq=1001,
                           n_peaks=6, lambda_frac=55, nr_timesteps=120_000,
                           search_lo_hz=1.0e9, search_hi_hz=3.4e9,
                           z_air_above_mm=2.0, z_air_below_mm=0.5)
    assert run["ok"], run.get("error")
    # #257: grade the run first — as a resonator (it is meant to ring).
    assert_run_healthy(run["result"], resonator=True)
    peaks = run["peak_freqs_hz"]
    assert peaks, "no |Z_in| peaks found in the [1, 4] GHz search band"
    # The open-edge fundamental is gone: nothing resonates near (or below) f10.
    assert min(peaks) > 1.25 * f10, peaks
    # Stronger: the fenced fundamental clears the second open-edge mode too.
    assert min(peaks) > 1.05 * f01, peaks
