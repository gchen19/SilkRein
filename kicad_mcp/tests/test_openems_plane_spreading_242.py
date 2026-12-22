"""#242 — openEMS cross-check of ``ac_pdn.plane_spreading_inductance``.

The SR-91 bare plane pair (50 × 30 mm, 0.2 mm FR-4, f10 = 1.43 GHz) with two
vertical 1 mm strip ports mirror-symmetric about its centre: the odd mode of
the two-port is the inductance between the ports, with the plane capacitance
cancelled exactly (``cavity.loop_inductance_from_s``). A strip of width w is
a via of radius w/4.

Measured (PEC box, 0.5 mm mesh, read at 99 MHz; ``LIMITATIONS.md``):

=========  ==========  ===========  =======
s (mm)     FDTD (pH)   closed form  error
=========  ==========  ===========  =======
2          158.1       166.4        −5.0 %
4          211.1       221.8        −4.8 %
8          274.1       277.3        −1.2 %
16         350.7       332.7        +5.4 %
24         416.2       365.1        +14 %
=========  ==========  ===========  =======

Mesh: at 0.25 mm the 8 mm row reads 287.8 pH (+3.8 %), so the mesh alone
moves it by about 5 %.

The issue's ``(μ0·d/2π)·ln(s/r)`` is half of this — one via's share of the
loop — and misses every row by 45-55 %.

The pure-math tests run in the default suite; the solve is ``openems``-marked.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.analysis.ac_pdn import plane_capacitance, plane_spreading_inductance
from kicad_mcp.openems.cavity import loop_inductance_from_s
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
BOARD = REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "plane_pair.kicad_pcb"
GAP_MM, EPS_R, LX, LY = 0.20, 4.4, 50.0, 30.0
PORT_W = 1.0


def _ideal_s(f, l_loop, c_plane, z0):
    """S11/S21 of two ports joined by the ideal plane-pair Z matrix
    Z_ij = 1/(jωC) + jω·L_ij with L11 − L21 = l_loop/2."""
    w = 2 * np.pi * f
    z11 = 1 / (1j * w * c_plane) + 1j * w * (l_loop / 2 + 50e-12)
    z21 = 1 / (1j * w * c_plane) + 1j * w * 50e-12
    z = np.array([[z11, z21], [z21, z11]]).transpose(2, 0, 1)
    eye = np.eye(2)
    s = (z - z0 * eye) @ np.linalg.inv(z + z0 * eye)
    return s[:, 0, 0], s[:, 1, 0]


def test_the_solve_is_asked_to_ring_down(monkeypatch):
    """#555: stopped at −50 dB the pair still rings, and the reading then moves
    with the wall-clock instant openEMS checks its energy. −70 dB settles it."""
    from kicad_mcp.openems import cavity, run
    asked = {}

    def solve(*_a, **kw):
        asked.update(kw)
        return {"ok": False, "error": "stub"}
    monkeypatch.setattr(run, "simulate_ports", solve)
    out = cavity.run_spreading_point(BOARD, center_mm=(LX / 2, LY / 2), sep_mm=16.0)
    assert out["error"] == "stub"
    assert asked["end_criteria"] <= 1e-7


def test_loop_inductance_from_s_recovers_l_and_c():
    """The odd/even split returns the loop L and the plane C it was built from."""
    f = np.linspace(5e7, 5e8, 50)
    s11, s21 = _ideal_s(f, 277e-12, 300e-12, 1.0)
    got = loop_inductance_from_s(f, s11, s21, z0_ohm=1.0)
    assert np.allclose(got["l_loop_h"], 277e-12, rtol=1e-6)
    assert np.allclose(got["c_plane_f"], 300e-12, rtol=1e-6)


@pytest.mark.openems
@requires_openems_bindings
@pytest.mark.parametrize("sep_mm", [8.0, 16.0])
def test_fdtd_loop_inductance_matches_closed_form(sep_mm):
    """FDTD port-to-port inductance on the bare pair is within ±8 % of
    ``plane_spreading_inductance`` at 8 and 16 mm (measured −1.2 % / +5.4 %),
    read well below f10, and the even mode returns the plane C."""
    from kicad_mcp.openems.cavity import run_spreading_point

    run = run_spreading_point(BOARD, center_mm=(LX / 2, LY / 2), sep_mm=sep_mm,
                              port_width_mm=PORT_W)
    assert run["ok"], run.get("error")
    # #257: grade the engine trace first. The bare pair is a lossless closed
    # cavity, so it is read as a resonator.
    assert_run_healthy({"engine_health": run["engine_health"]}, resonator=True)
    f = np.asarray(run["freq_hz"])
    i = int(np.argmin(abs(f - 1e8)))
    want = plane_spreading_inductance(sep_mm, GAP_MM, via_radius_mm=PORT_W / 4)
    assert run["l_loop_h"][i] == pytest.approx(want, rel=0.08)
    # Flat in frequency below f10 (quasi-static): 100 vs 300 MHz within 3 %.
    j = int(np.argmin(abs(f - 3e8)))
    assert run["l_loop_h"][j] == pytest.approx(run["l_loop_h"][i], rel=0.03)
    c = plane_capacitance(LX * LY, EPS_R, GAP_MM)
    assert run["c_plane_f"][i] == pytest.approx(c, rel=0.10)
    assert math.isfinite(run["l_loop_h"][i])
