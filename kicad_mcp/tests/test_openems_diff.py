"""Phase 7c / D4 — differential-pair mixed-mode S-parameter tests.

Two categories:

1. **Pure-math unit tests** (no openEMS engine):
   - ``mixed_mode_transform`` correctness on synthetic hand-built matrices.
   - Invariant checks: reciprocal + symmetric input → Sdc/Scd ≈ 0 + Sdd/Scc
     are themselves reciprocal.

2. **FDTD integration test** (requires openEMS/CSXCAD, skipped otherwise):
   - ``simulate_coupled_lines`` on the shipped
     ``examples/phase_7c_openems/coupled_lines_diff.kicad_pcb`` fixture.
   - Validates physical invariants: reciprocity < 1 dB, passivity, mode
     conversion < −20 dB for the symmetric pair.

Do NOT edit ``tests/test_openems.py``.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems import mixed_mode_transform
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
COUPLED_LINES = (
    REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "coupled_lines_diff.kicad_pcb"
)

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# ---------------------------------------------------------------------------
# Helper: build synthetic 4-port S-matrices for pure-math testing
# ---------------------------------------------------------------------------

def _symmetric_passive_4port(through_mag: float = 0.9,
                              coupling: float = 0.1,
                              return_loss: float = 0.1) -> np.ndarray:
    """Construct a hand-built reciprocal, symmetric, lossless-ish 4-port S-matrix
    representative of a coupled-line structure.

    Port ordering: 1=A near, 2=B near, 3=A far, 4=B far.

    A coupled-line pair (symmetric about the midplane between A and B) has:
      S11 = S22 = S33 = S44  (equal reflections)
      S31 = S42              (main through path: A→A and B→B equal)
      S21 = S43              (near-end coupling: NEXT)
      S41 = S32              (far-end coupling: FEXT)
    All cross-pair entries satisfy reciprocity.

    We construct a *physically motivated* matrix and then verify the math,
    not try to make a perfect 4-port (that would require enforcing all
    unitary constraints — unnecessary for testing the transform).
    """
    rl = return_loss  # S11 = S22 = S33 = S44
    th = through_mag  # S31 = S42 (direct through)
    ct = coupling     # S21 = S43 (near-end coupling / NEXT)
    fc = coupling / 2 # S41 = S32 (far-end coupling / FEXT)

    S = np.array([
        # S[row, col]  row=dest port,  col=source port
        [rl,  ct,  th,  fc],   # port 1 (A near)
        [ct,  rl,  fc,  th],   # port 2 (B near)
        [th,  fc,  rl,  ct],   # port 3 (A far)
        [fc,  th,  ct,  rl],   # port 4 (B far)
    ], dtype=complex)
    return S


def _identity_4port() -> np.ndarray:
    """Identity-ish 4-port where through-path is perfect and coupling is zero.
    Sdd21 = 1, Scc21 = 1, mode conversion = 0 exactly.
    """
    return np.array([
        [0, 0, 1, 0],
        [0, 0, 0, 1],
        [1, 0, 0, 0],
        [0, 1, 0, 0],
    ], dtype=complex)


# ---------------------------------------------------------------------------
# Pure-math unit tests (NO engine — always run)
# ---------------------------------------------------------------------------


class TestMixedModeTransform:
    """Verify mixed_mode_transform on hand-built matrices."""

    def test_shape_2d_input(self):
        """Single (4,4) matrix → each block is (2,2)."""
        S = _symmetric_passive_4port()
        mm = mixed_mode_transform(S)
        assert mm["Smm"].shape == (4, 4)
        assert mm["Sdd"].shape == (2, 2)
        assert mm["Scc"].shape == (2, 2)
        assert mm["Sdc"].shape == (2, 2)
        assert mm["Scd"].shape == (2, 2)

    def test_shape_3d_input(self):
        """Frequency-swept (N,4,4) → each block is (N,2,2)."""
        N = 50
        S = np.stack([_symmetric_passive_4port()] * N)
        assert S.shape == (50, 4, 4)
        mm = mixed_mode_transform(S)
        assert mm["Smm"].shape == (50, 4, 4)
        assert mm["Sdd"].shape == (50, 2, 2)

    def test_bad_shape_raises(self):
        with pytest.raises(ValueError):
            mixed_mode_transform(np.zeros((3, 3)))
        with pytest.raises(ValueError):
            mixed_mode_transform(np.zeros((10, 3, 3)))
        with pytest.raises(ValueError):
            mixed_mode_transform(np.zeros((2, 2, 2, 2)))

    def test_transform_identity_matrix(self):
        """For the identity-ish through-only matrix: Sdd21 = 1, Scc21 = 1,
        mode conversion = 0 exactly."""
        S = _identity_4port()
        mm = mixed_mode_transform(S)
        Sdd = mm["Sdd"]
        Scc = mm["Scc"]
        Sdc = mm["Sdc"]
        Scd = mm["Scd"]

        # Differential and common through-paths should be unity
        assert abs(Sdd[1, 0]) == pytest.approx(1.0, abs=1e-12)   # Sdd21
        assert abs(Scc[1, 0]) == pytest.approx(1.0, abs=1e-12)   # Scc21

        # Mode conversion must be exactly zero for a perfectly symmetric matrix
        assert np.max(np.abs(Sdc)) == pytest.approx(0.0, abs=1e-12)
        assert np.max(np.abs(Scd)) == pytest.approx(0.0, abs=1e-12)

    def test_symmetric_pair_mode_conversion_small(self):
        """A symmetric 4-port (S12=S21, S11=S22, S13=S24, S14=S23) must have
        near-zero Sdc / Scd after the transform — symmetry forbids mode conversion.

        This is the *key mathematical invariant*: the standard M·S·M⁻¹ transform
        maps a perfectly symmetric SE 4-port to block-diagonal Smm with Sdc=Scd=0.
        """
        S = _symmetric_passive_4port(through_mag=0.85, coupling=0.08,
                                     return_loss=0.12)
        # Verify our fixture is indeed symmetric as expected.
        assert S[0, 1] == pytest.approx(S[1, 0], abs=1e-12)  # S12=S21
        assert S[0, 0] == pytest.approx(S[1, 1], abs=1e-12)  # S11=S22
        assert S[2, 0] == pytest.approx(S[3, 1], abs=1e-12)  # S31=S42
        assert S[3, 0] == pytest.approx(S[2, 1], abs=1e-12)  # S41=S32

        mm = mixed_mode_transform(S)
        sdc_max = float(np.max(np.abs(mm["Sdc"])))
        scd_max = float(np.max(np.abs(mm["Scd"])))

        # For a perfectly symmetric matrix these should be machine-epsilon zero.
        assert sdc_max < 1e-12, f"Sdc max mag = {sdc_max:.2e}, expected ≈ 0"
        assert scd_max < 1e-12, f"Scd max mag = {scd_max:.2e}, expected ≈ 0"

    def test_transform_recovers_reciprocity(self):
        """The transform preserves reciprocity: if SE S is reciprocal (S=S.T)
        then Smm is also reciprocal (Smm = Smm.T)."""
        S = _symmetric_passive_4port()
        assert np.allclose(S, S.T, atol=1e-12), "fixture not symmetric"
        mm = mixed_mode_transform(S)
        Smm = mm["Smm"]
        assert np.allclose(Smm, Smm.T, atol=1e-10), \
            f"Smm not reciprocal; max diff = {np.max(np.abs(Smm - Smm.T)):.2e}"

    def test_sdd_block_extraction(self):
        """Sdd block at [0:2, 0:2] of Smm — spot-check a known analytical value.

        For the symmetric matrix S = _symmetric_passive_4port(through=t, coupling=c,
        return_loss=r), the differential mode sees the difference between the two
        lines:
          Sdd11 = (S11 - S12 - S21 + S22) / 2  (reflect, diff drive)
          Sdd21 = (S31 - S32 - S41 + S42) / 2  (through, diff drive)

        which matches the definition from first principles.
        """
        t, c, r = 0.7, 0.05, 0.15
        S = _symmetric_passive_4port(through_mag=t, coupling=c, return_loss=r)
        mm = mixed_mode_transform(S)

        expected_Sdd11 = (S[0, 0] - S[0, 1] - S[1, 0] + S[1, 1]) / 2.0
        expected_Sdd21 = (S[2, 0] - S[2, 1] - S[3, 0] + S[3, 1]) / 2.0
        assert mm["Sdd"][0, 0] == pytest.approx(expected_Sdd11, abs=1e-10)
        assert mm["Sdd"][1, 0] == pytest.approx(expected_Sdd21, abs=1e-10)

    def test_scc_block_extraction(self):
        """Scc block — spot-check against the common-mode formula.

        Scc11 = (S11 + S12 + S21 + S22) / 2
        Scc21 = (S31 + S32 + S41 + S42) / 2
        """
        t, c, r = 0.7, 0.05, 0.15
        S = _symmetric_passive_4port(through_mag=t, coupling=c, return_loss=r)
        mm = mixed_mode_transform(S)

        expected_Scc11 = (S[0, 0] + S[0, 1] + S[1, 0] + S[1, 1]) / 2.0
        expected_Scc21 = (S[2, 0] + S[2, 1] + S[3, 0] + S[3, 1]) / 2.0
        assert mm["Scc"][0, 0] == pytest.approx(expected_Scc11, abs=1e-10)
        assert mm["Scc"][1, 0] == pytest.approx(expected_Scc21, abs=1e-10)

    def test_frequency_sweep_identical_slices(self):
        """A frequency sweep where every slice is the same matrix: each block at
        every frequency index should equal the single-matrix result."""
        S_single = _symmetric_passive_4port()
        N = 20
        S_sweep = np.stack([S_single] * N)
        mm_sweep = mixed_mode_transform(S_sweep)
        mm_single = mixed_mode_transform(S_single)
        for key in ("Sdd", "Scc", "Sdc", "Scd"):
            for k in range(N):
                np.testing.assert_allclose(mm_sweep[key][k], mm_single[key], atol=1e-12,
                                           err_msg=f"{key}[{k}] mismatch")

    def test_m_matrix_is_unitary(self):
        """The mode matrix M must be unitary (M · M† = I) so the transform is
        power-preserving — a key correctness requirement."""
        from kicad_mcp.openems.run import _M
        I_approx = _M @ _M.conj().T
        np.testing.assert_allclose(I_approx, np.eye(4), atol=1e-14,
                                   err_msg="M matrix is not unitary")

    def test_asymmetric_pair_has_nonzero_mode_conversion(self):
        """A deliberately *asymmetric* pair (S11 ≠ S22) must produce nonzero
        Sdc / Scd — confirming the transform picks up the asymmetry."""
        S = _symmetric_passive_4port().copy()
        # Perturb S11 to break symmetry
        S[0, 0] += 0.1
        S[1, 1] -= 0.1
        mm = mixed_mode_transform(S)
        sdc_max = float(np.max(np.abs(mm["Sdc"])))
        assert sdc_max > 1e-6, \
            f"Expected nonzero Sdc for asymmetric pair, got {sdc_max:.2e}"


# ---------------------------------------------------------------------------
# FDTD integration test (needs the engine)
# ---------------------------------------------------------------------------


@pytest.mark.openems
@requires_openems
def test_coupled_lines_fdtd_invariants():
    """D4 FDTD validation: simulate the coupled-line differential pair and
    confirm physical invariants.  Runs the openEMS engine (~30–90 s).

    Pass criteria:
      (a) 4-port reciprocity: max |Sij_dB − Sji_dB| < 1 dB
      (b) Passivity: max |Sij| ≤ 1 (no gain); allow 0.5 dB margin for FDTD noise
      (c) Mode conversion: |Sdc|, |Scd| < −20 dB for the symmetric pair
          (symmetry forbids differential↔common coupling)
    """
    from kicad_mcp.openems import simulate_coupled_lines

    assert COUPLED_LINES.is_file(), (
        "Run examples/phase_7c_openems/make_coupled_lines.py first"
    )

    result = simulate_coupled_lines(
        COUPLED_LINES,
        f_max_hz=10e9,
        lambda_frac=40,
        nr_timesteps=40000,
        end_criteria=1e-4,
        n_freq=401,
        verbose=0,
    )

    assert result["ok"], f"simulate_coupled_lines failed: {result.get('error')}"
    assert_run_healthy(result)                  # #257: grade the run first

    val = result["validation"]

    # (a) Reciprocity
    assert val["reciprocal_lt_1dB"], (
        f"Reciprocity FAILED: max |Sij-Sji| = {val['reciprocity_max_db']:.3f} dB "
        f"(threshold 1 dB)"
    )

    # (b) Passivity
    assert val["passive"], (
        f"Passivity FAILED: max gain = {val['passive_max_gain_db']:.3f} dB "
        f"(expected ≤ 0.5 dB)"
    )

    # (c) Mode conversion suppression for a symmetric pair
    assert val["mode_conversion_lt_minus20dB"], (
        f"Mode conversion FAILED: Sdc_max = {val['mode_conversion_Sdc_max_db']:.1f} dB, "
        f"Scd_max = {val['mode_conversion_Scd_max_db']:.1f} dB (threshold −20 dB)"
    )

    # (d) Geometry + analytic data present
    assert "zdiff_ohm" in result["analytic"]
    assert result["analytic"]["zdiff_ohm"] > 50.0, "Zdiff should exceed 50 Ω"

    # Report key numbers for human review
    print(f"\n[D4 FDTD] reciprocity max = {val['reciprocity_max_db']:.3f} dB")
    print(f"[D4 FDTD] max gain = {val['passive_max_gain_db']:.3f} dB")
    print(f"[D4 FDTD] Sdc max = {val['mode_conversion_Sdc_max_db']:.1f} dB")
    print(f"[D4 FDTD] Scd max = {val['mode_conversion_Scd_max_db']:.1f} dB")
    print(f"[D4 FDTD] analytic Zdiff = {result['analytic']['zdiff_ohm']:.1f} Ω")
