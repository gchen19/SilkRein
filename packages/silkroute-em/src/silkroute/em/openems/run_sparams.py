"""S-parameter post-processing: reference-impedance renormalisation and the mixed-mode transform.

Split out of :mod:`run` (SR-1832); re-exported there.
"""
from __future__ import annotations

import math

import numpy as np

# ---------------------------------------------------------------------------
# D4: Mixed-mode S-parameter transform (single-ended → differential / common)
# ---------------------------------------------------------------------------
#
# Port ordering convention (matches the coupled-line fixture):
#
#   port 1 = line A, near end   (input side, trace A)
#   port 2 = line B, near end   (input side, trace B)
#   port 3 = line A, far end    (output side, trace A)
#   port 4 = line B, far end    (output side, trace B)
#
# The standard 4-port mixed-mode transform converts the single-ended 4×4
# S-matrix to 4 2×2 blocks:
#
#   Sdd  — differential input, differential output  (diff mode through/reflect)
#   Scc  — common mode input, common mode output
#   Sdc  — differential input, common mode output   (mode conversion)
#   Scd  — common mode input, differential output   (mode conversion)
#
# Assembled as:
#       [ Sdd  Sdc ]
#   Smm = [         ]
#       [ Scd  Scc ]
#
# which equals  M · S4 · M⁻¹  with the 4×4 port-reordering + mode matrix M:
#
#   M = (1/√2) * [ 1  -1   0   0 ]   (row 1 = diff near)
#                [ 0   0   1  -1 ]   (row 2 = diff far)
#                [ 1   1   0   0 ]   (row 3 = common near)
#                [ 0   0   1   1 ]   (row 4 = common far)
#
# Reference: Bockelman & Eisenstadt, "Combined Differential and Common-Mode
# Scattering Parameters: Theory and Simulation," IEEE Trans. MTT, 1995.
# -----------------------------------------------------------------------------

_SQRT2 = math.sqrt(2.0)

# The mode matrix M (normalised so M · M† = I for a pure orthogonal transform).
_M = np.array([
    [1.0, -1.0,  0.0,  0.0],
    [0.0,  0.0,  1.0, -1.0],
    [1.0,  1.0,  0.0,  0.0],
    [0.0,  0.0,  1.0,  1.0],
], dtype=complex) / _SQRT2

_M_INV = np.linalg.inv(_M)  # for a real orthogonal M this equals M.T


def renormalize_sparams(
    S: np.ndarray,
    z_old,
    z_new,
) -> np.ndarray:
    """Re-reference an S-matrix from ``z_old`` to ``z_new`` (issue SR-648).

    Pure math, no solver. Goes through the impedance matrix, which is the
    least error-prone route and gives an exact identity to test against:

        Z  = √Z₀ · (I + S)(I − S)⁻¹ · √Z₀
        S' = (Z/√Z₀' − I)(Z/√Z₀' + I)⁻¹

    Parameters
    ----------
    S:
        ``(n, n)`` or ``(N, n, n)`` complex — frequency-first if 3-D.
    z_old, z_new:
        Scalar or length-``n`` **real, positive** reference impedances.

    Why this exists: :func:`simulate_coupled_lines` references every port to
    50 Ω, but ``max_f|S21| = C0`` only holds for *matched* terminations. On a
    line whose Z0 is far from 50 Ω the measured coupling therefore carries a
    mismatch term, and because ``Z0 ∝ 1/√εr`` at fixed geometry, an εr sweep is
    unavoidably a Z0 sweep — which is what blocked the SR-590 εr conclusion.

    ⚠ The tempting shortcut — handing openEMS's ``Z_ref`` to ``CalcPort`` as
    ``ref_impedance`` — is **not** a renormalisation and produces a
    non-reciprocal S-matrix (measured 5.8–22.9 dB against a 1 dB bar). ``Z_ref``
    is a frequency-dependent complex array; this function takes scalars and
    preserves reciprocity, which is the property that distinguishes the two.
    """
    S = np.asarray(S, dtype=complex)
    squeeze = (S.ndim == 2)
    if squeeze:
        S = S[None, ...]
    if S.ndim != 3 or S.shape[-1] != S.shape[-2]:
        msg = "S must be (n, n) or (N, n, n) and square"
        raise ValueError(msg)
    n = S.shape[-1]

    def _vec(z):
        arr = np.atleast_1d(np.asarray(z, dtype=float))
        if arr.size == 1:
            arr = np.repeat(arr, n)
        if arr.shape != (n,):
            msg = f"reference impedance must be scalar or length {n}"
            raise ValueError(msg)
        if np.any(arr <= 0):
            msg = "reference impedances must be real and positive"
            raise ValueError(msg)
        return arr

    z0, z1 = _vec(z_old), _vec(z_new)
    eye = np.eye(n, dtype=complex)
    r0, r1 = np.sqrt(z0), np.sqrt(z1)

    # S -> Z at the old reference
    zmat = (r0[:, None]
            * ((eye + S) @ np.linalg.inv(eye - S))
            * r0[None, :])
    # Z -> S at the new reference
    zn = zmat / r1[:, None] / r1[None, :]
    out = (zn - eye) @ np.linalg.inv(zn + eye)
    return out[0] if squeeze else out


def mixed_mode_transform(
    S4: np.ndarray,
) -> dict[str, np.ndarray]:
    """Convert a single-ended 4-port S-matrix to mixed-mode blocks.

    Parameters
    ----------
    S4:
        Shape ``(4, 4)`` or ``(N, 4, 4)`` (frequency sweep).  Complex-valued.
        Port ordering: 1=line A near, 2=line B near, 3=line A far, 4=line B far.

    Returns
    -------
    dict with keys ``Smm``, ``Sdd``, ``Scc``, ``Sdc``, ``Scd``:

    * ``Smm``  — full 4×4 (or N×4×4) mixed-mode matrix ``M · S4 · M⁻¹``.
    * ``Sdd``  — 2×2 differential–differential block (rows/cols 0:2, 0:2 of Smm).
    * ``Scc``  — 2×2 common–common block (rows/cols 2:4, 2:4 of Smm).
    * ``Sdc``  — 2×2 common-out / diff-in block (rows/cols 2:4, 0:2).
    * ``Scd``  — 2×2 diff-out / common-in block (rows/cols 0:2, 2:4).

    Raises ``ValueError`` if ``S4`` is not 4×4 (or N×4×4).
    """
    S4 = np.asarray(S4, dtype=complex)
    if S4.ndim == 2:
        if S4.shape != (4, 4):
            raise ValueError(f"S4 must be (4,4) or (N,4,4), got {S4.shape}")
        Smm = _M @ S4 @ _M_INV
        return {
            "Smm": Smm,
            "Sdd": Smm[0:2, 0:2],
            "Scc": Smm[2:4, 2:4],
            "Sdc": Smm[2:4, 0:2],
            "Scd": Smm[0:2, 2:4],
        }
    if S4.ndim == 3:
        if S4.shape[1:] != (4, 4):
            raise ValueError(f"S4 must be (N,4,4), got {S4.shape}")
        # batch over frequency axis
        Smm = np.einsum("ij,fjk,kl->fil", _M, S4, _M_INV)
        return {
            "Smm": Smm,
            "Sdd": Smm[:, 0:2, 0:2],
            "Scc": Smm[:, 2:4, 2:4],
            "Sdc": Smm[:, 2:4, 0:2],
            "Scd": Smm[:, 0:2, 2:4],
        }
    raise ValueError(f"S4 must be 2-D (4,4) or 3-D (N,4,4), got ndim={S4.ndim}")
