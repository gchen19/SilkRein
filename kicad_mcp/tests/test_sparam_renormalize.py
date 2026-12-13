"""Issue SR-648 — S-parameter renormalisation.

`simulate_coupled_lines` references every port to 50 Ω, but `max_f|S21| = C0`
holds only for MATCHED terminations. Since `Z0 ∝ 1/√εr` at fixed geometry, an εr
sweep is unavoidably a Z0 sweep, and the mismatch term cannot be separated from
the physics — which is what blocked the SR-590 εr conclusion.

The tempting shortcut (hand openEMS's `Z_ref` to `CalcPort`) is not a
renormalisation: it produced a NON-RECIPROCAL S-matrix, measured 5.8-22.9 dB
against a 1 dB bar. So reciprocity preservation is a first-class test here, not
an afterthought, and there is an exact analytic identity to check against.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.run import renormalize_sparams


def test_one_port_matches_the_closed_form_exactly():
    """The known-answer control. A load ZL seen through reference Z0 has
    S11 = (ZL−Z0)/(ZL+Z0) exactly, so renormalising between two references must
    reproduce the closed form for the new one — for any ZL, including reactive."""
    for zl in (10.0, 50.0, 75.0, 250.0, 30.0 + 40.0j, 5.0 - 90.0j):
        for z_old, z_new in ((50.0, 75.0), (75.0, 50.0), (50.0, 28.4), (30.0, 12.5)):
            s_old = np.array([[(zl - z_old) / (zl + z_old)]], dtype=complex)
            want = (zl - z_new) / (zl + z_new)
            got = renormalize_sparams(s_old, z_old, z_new)[0, 0]
            assert got == pytest.approx(want, rel=1e-10, abs=1e-12), (
                f"ZL={zl} {z_old}->{z_new}: got {got}, want {want}")


def _reciprocal_passive_s(n=4, seed=648):
    """A random symmetric S-matrix scaled to be passive (‖S‖₂ ≤ 1)."""
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(n, n)) + 1j * rng.normal(size=(n, n))
    s = 0.5 * (a + a.T)                       # reciprocal
    return s / (np.linalg.svd(s, compute_uv=False)[0] * 1.4)


def test_same_reference_is_a_no_op():
    """50 Ω -> 50 Ω must return the input unchanged — the sanity check SR-648
    called for before believing any re-referenced number."""
    s = _reciprocal_passive_s()
    got = renormalize_sparams(s, 50.0, 50.0)
    assert np.allclose(got, s, atol=1e-12)


def test_round_trip_returns_the_original():
    s = _reciprocal_passive_s()
    there = renormalize_sparams(s, 50.0, 28.4)
    back = renormalize_sparams(there, 28.4, 50.0)
    assert np.allclose(back, s, atol=1e-10)
    # and it actually did something in between
    assert not np.allclose(there, s, atol=1e-3)


def test_reciprocity_is_preserved():
    """The property that distinguishes a real renormalisation from the
    `CalcPort(ref_impedance=Z_ref)` shortcut that failed in SR-590."""
    s = _reciprocal_passive_s()
    assert np.allclose(s, s.T, atol=1e-12)
    for z_new in (28.4, 60.0, 100.0):
        out = renormalize_sparams(s, 50.0, z_new)
        assert np.allclose(out, out.T, atol=1e-10), f"broke reciprocity at {z_new}"


def test_passivity_is_preserved():
    s = _reciprocal_passive_s()
    assert np.linalg.svd(s, compute_uv=False)[0] <= 1.0
    for z_new in (28.4, 60.0, 100.0):
        out = renormalize_sparams(s, 50.0, z_new)
        assert np.linalg.svd(out, compute_uv=False)[0] <= 1.0 + 1e-9


def test_matched_line_stays_matched_and_reveals_mismatch():
    """A 2-port ideal line of impedance ZL: referenced to ZL it is perfectly
    matched (S11 = 0, |S21| = 1); referenced to 50 Ω it shows reflection. This
    is the mismatch term SR-648 is about, in its simplest form."""
    zl, theta = 28.4, 0.7
    prop = np.exp(-1j * theta)
    s_matched = np.array([[0.0, prop], [prop, 0.0]], dtype=complex)

    at50 = renormalize_sparams(s_matched, zl, 50.0)
    assert abs(at50[0, 0]) > 0.1, "50 Ω view of a 28.4 Ω line must show mismatch"
    assert abs(at50[1, 0]) < 1.0

    back = renormalize_sparams(at50, 50.0, zl)
    assert abs(back[0, 0]) == pytest.approx(0.0, abs=1e-10)
    assert abs(back[1, 0]) == pytest.approx(1.0, abs=1e-10)


def test_frequency_sweep_shape_and_per_port_references():
    s = np.stack([_reciprocal_passive_s(seed=k) for k in range(5)])
    out = renormalize_sparams(s, 50.0, 30.0)
    assert out.shape == s.shape
    for k in range(5):
        assert np.allclose(out[k], renormalize_sparams(s[k], 50.0, 30.0))
    # per-port references are accepted
    per_port = renormalize_sparams(s, [50.0] * 4, [30.0, 30.0, 30.0, 30.0])
    assert np.allclose(per_port, out)


def test_rejects_invalid_references():
    s = _reciprocal_passive_s()
    with pytest.raises(ValueError):
        renormalize_sparams(s, 50.0, -1.0)
    with pytest.raises(ValueError):
        renormalize_sparams(s, 50.0, [50.0, 30.0])       # wrong length
    with pytest.raises(ValueError):
        renormalize_sparams(np.zeros((3, 4), dtype=complex), 50.0, 50.0)


# ---------------------------------------------------------------------------
# What renormalisation did to the SR-590 εr arm (fast — JSON, no solver)
# ---------------------------------------------------------------------------

_EPS_JSON = (Path(__file__).resolve().parents[2] / "design" / "data"
             / "openems_xtalk_epsr_2026-07-28.json")


def _eps_points(role):
    if not _EPS_JSON.exists():
        pytest.skip(f"eps_r study data not present: {_EPS_JSON}")
    data = json.loads(_EPS_JSON.read_text())
    pts = [p for p in data["points"].values()
           if p.get("ok") and p["role"] == role
           and p["validation"]["reciprocity_max_db"] < 1.0
           and (p.get("line_referenced") or {}).get("trusted")]
    return sorted(pts, key=lambda p: p["eps_r_nominal"])


def test_renormalisation_preserves_reciprocity_on_real_solver_data():
    """The gate that failed for the naive `CalcPort(ref_impedance=Z_ref)` route
    (5.8-22.9 dB). A real renormalisation must keep the measured S-matrix
    reciprocal, and on every trusted point it does."""
    pts = _eps_points("sl_sb05") + _eps_points("ms_sh1")
    assert len(pts) >= 8
    for p in pts:
        lr = p["line_referenced"]
        assert lr["recip_max_db"] < 1.0, f"{p['role']} {p['eps_r_nominal']}: {lr}"


def test_stripline_eps_r_dependence_largely_collapses_when_matched():
    """Stripline theory: in a homogeneous medium both even/odd impedances scale
    1/sqrt(eps_r), so C0 cancels eps_r EXACTLY. The 50-ohm data appeared to
    refute that (1.58x); re-referenced to the line impedance, eps_r 3.0-10.0 is
    flat to <10%, so most of the apparent dependence was the port convention.

    eps_r = 2.2 is excluded here and stays an open corner: it is mesh-sensitive
    and remains ~29% high even at a finer mesh that still passes the eps_eff
    control (see design/xtalk_epsr_2026-07-28.md)."""
    pts = [p for p in _eps_points("sl_sb05") if p["eps_r_nominal"] >= 3.0]
    assert len(pts) >= 4
    k50 = [p["k_fdtd"] for p in pts]
    kline = [p["line_referenced"]["k_fdtd"] for p in pts]
    spread50 = max(k50) / min(k50)
    spread_line = max(kline) / min(kline)
    assert spread50 > 1.3, f"50-ohm spread should be large, got {spread50:.3f}"
    assert spread_line < 1.10, (
        f"line-referenced stripline should be ~flat over eps_r 3-10, "
        f"got {spread_line:.3f}x from {kline}")
    # compare the EXCESS over unity: a spread is a ratio >= 1, so dividing the
    # ratio itself would be meaningless. Measured 0.412 -> 0.068, a 6x cut.
    assert (spread50 - 1.0) / (spread_line - 1.0) > 3.0


def test_microstrip_eps_r_dependence_strengthens_when_matched():
    """The other half of the prediction: microstrip is INHOMOGENEOUS, so eps_r
    genuinely shifts the air/substrate field split. Removing the mismatch term
    does not erase that — it makes it clearer (eps^-0.25 -> eps^-0.53)."""
    pts = _eps_points("ms_sh1")
    assert len(pts) >= 3
    k50 = [p["k_fdtd"] for p in pts]
    kline = [p["line_referenced"]["k_fdtd"] for p in pts]
    assert max(kline) / min(kline) > max(k50) / min(k50), (
        "microstrip eps_r dependence should survive renormalisation")
    e = np.log([p["eps_r_nominal"] for p in pts])
    assert np.polyfit(e, np.log(kline), 1)[0] < -0.4
