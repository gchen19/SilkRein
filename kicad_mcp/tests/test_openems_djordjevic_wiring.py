"""Issue SR-593 — the multi-pole Djordjević–Sarkar model must be *reachable*.

``djordjevic_sarkar_params`` has existed (and been unit-tested by
``test_openems_debye_multipole.py``) since 2026-05-28, but every solver entry
point hard-rejected anything other than ``"constant_kappa"`` / ``"debye"``, so
no caller could ever get a flat-tan δ laminate model out of the stack. This file
gates the **wiring**, not the maths:

Pure python (no engine, no bindings — always runs):
  - test_djordjevic_is_an_accepted_dielectric_model — the whitelist admits it
  - test_unknown_dielectric_model_still_rejected     — and still rejects junk
  - test_resolve_dielectric_djordjevic_is_multipole  — N poles, N as asked, AND
    the resulting tan δ is flat to a measured, n-dependent bound (issue SR-1110 —
    this test used to parametrise over n=2, the *worst* value in the range, and
    assert nothing but the pole count)
  - test_resolve_dielectric_refuses_underresolved_n_poles — the floor, at the
    entry point an MCP caller actually reaches
  - test_resolve_dielectric_djordjevic_differs_from_single_pole
  - test_djordjevic_holds_tan_delta_flat_where_single_pole_rolls_off
  - test_default_band_is_the_decade_centred_on_the_fit_frequency
  - test_explicit_band_is_honoured / test_bad_band_raises
  - test_default_dielectric_path_is_unchanged        — the byte-identity bar
  - test_lossless_is_unchanged_for_every_model

Entry-point wiring (needs the CSXCAD/openEMS *bindings*, but runs **no FDTD
solve** — a spy ``ContinuousStructure`` subclass aborts the build the instant
the substrate material is created):
  - test_simulate_microstrip_attaches_multipole_material
  - test_simulate_microstrip_debye_still_single_pole
  - test_simulate_microstrip_default_still_plain_constant_kappa_material
  - test_export_to_csxcad_djordjevic_material_is_multipole

The last group is what stops this from being a gate that passes without
asserting its thing: a helper nothing calls would sail through the pure-python
tests alone.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.openems.debye import (
    DIELECTRIC_MODELS,
    debye_params_from_dk_df,
    debye_tan_delta,
    min_poles_for_band,
    resolve_df_band,
)
from kicad_mcp.openems.export import export_to_csxcad
from kicad_mcp.openems.run import _EPS0, _resolve_dielectric
from tests.conftest import requires_openems_bindings
from tests.util.rebind import rebind_everywhere

REPO = Path(__file__).resolve().parents[2]
MICROSTRIP = (
    REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "microstrip_50ohm.kicad_pcb"
)

_DK = 4.4          # FR4 relative permittivity
_DF = 0.02         # FR4 loss tangent (datasheet-flat across the band)
_F_FIT = 5e9       # default fit frequency for f_max = 10 GHz

#: SR-1112 — this used to be a bare ``pytest.mark.skipif(not
#: OpenEMSBackend().bindings_available(), …)``. A ``skipif`` can only ever
#: *skip*, so on a runner that is supposed to carry CSXCAD the entry-point
#: group above — "what stops this from being a gate that passes without
#: asserting its thing" — vanished silently and the module read green on the
#: pure-python half alone. The shared gate keeps the skip where the bindings
#: are genuinely absent and turns it into a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1``, the same convention KRT-backed tests use
#: for ``KICAD_MCP_KRT_REQUIRED``.
requires_openems = requires_openems_bindings


def _resolve(**over):
    kw = {"eps_r": _DK, "loss_tangent": _DF,
          "dielectric_model": "constant_kappa", "df_f0_hz": None,
          "df_band_hz": None, "n_poles": 8, "f_fit_default_hz": _F_FIT}
    kw.update(over)
    return _resolve_dielectric(**kw)


# ---------------------------------------------------------------------------
# The whitelist
# ---------------------------------------------------------------------------


def test_djordjevic_is_an_accepted_dielectric_model():
    """SR-593's defect in one line: the model existed but was not selectable."""
    assert DIELECTRIC_MODELS == ("constant_kappa", "debye", "djordjevic")
    _kappa, params, _fit, band = _resolve(dielectric_model="djordjevic")
    assert params is not None, "djordjevic produced no dispersive material"
    assert band is not None


def test_unknown_dielectric_model_still_rejected():
    """Opening one door doesn't open all of them; the message lists what's legal."""
    with pytest.raises(ValueError) as exc:
        _resolve(dielectric_model="djordjevic-sarkar")
    msg = str(exc.value)
    for name in DIELECTRIC_MODELS:
        assert repr(name) in msg


# ---------------------------------------------------------------------------
# The multi-pole material actually differs from the single-pole one
# ---------------------------------------------------------------------------


#: Issue SR-1110 — measured max ``|tan δ − Df| / Df`` over the default band
#: (60 log-spaced points) for the pole counts this file admits. Asserting these
#: is the difference between gating the *plumbing* and gating the *physics*:
#: the pre-SR-1110 version of this test parametrised n over (2, 5, 8, 12) and
#: checked only ``params.order == n`` — so n=2, which over-predicts tan δ by
#: 1.7×, had a green test sitting beside it.
_MAX_BAND_ERR = {5: 0.046, 6: 0.028, 8: 0.033, 12: 0.037}


def _band_flatness(params, band, npts=60):
    """max |tan δ − Df| / Df across ``band``, the number SR-1110 is about."""
    lo, hi = math.log(band[0]), math.log(band[1])
    return max(
        abs(debye_tan_delta(math.exp(lo + (hi - lo) * k / (npts - 1)), params)
            - _DF) / _DF
        for k in range(npts)
    )


@pytest.mark.parametrize("n", sorted(_MAX_BAND_ERR))
def test_resolve_dielectric_djordjevic_is_multipole(n):
    """``n_poles`` is plumbed through to the fit — and the fit it produces is
    flat to the bound measured for that n (issue SR-1110)."""
    _kappa, params, _fit, band = _resolve(dielectric_model="djordjevic",
                                          n_poles=n)
    assert params.order == n
    assert len(params.poles) == n
    taus = [t for _d, t in params.poles]
    assert len(set(taus)) == n, "poles collapsed onto one relaxation time"
    assert taus == sorted(taus, reverse=True), "poles not log-spaced low→high f"
    # The physics, not the plumbing: tan δ actually flat across the band.
    err = _band_flatness(params, band)
    assert err < _MAX_BAND_ERR[n], (
        f"n_poles={n} tan δ off by {err:.1%}, above the measured "
        f"{_MAX_BAND_ERR[n]:.1%} bound")
    # ...and not *better* than measured either — that would mean the pole
    # layout moved under us.
    assert err > _MAX_BAND_ERR[n] * 0.9


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_resolve_dielectric_refuses_underresolved_n_poles(n):
    """SR-1110: the entry point an MCP caller reaches refuses the foot-gun.

    ``n_poles=2`` reads tan δ 0.0346 against the 0.020 target — 1.7× HIGH, and
    worse than the single pole the multi-pole form replaced. Nobody gets that
    silently.
    """
    with pytest.raises(ValueError) as exc:
        _resolve(dielectric_model="djordjevic", n_poles=n)
    msg = str(exc.value)
    assert "djordjevic fit failed" in msg      # named by the entry point
    assert "n_poles >= 5" in msg               # and the way out
    assert min_poles_for_band(*resolve_df_band(None, _F_FIT)) == 5


def test_resolve_dielectric_djordjevic_differs_from_single_pole():
    """Distinct material parameters, not the single-pole fit under a new name."""
    _k_mp, mp, _f, _b = _resolve(dielectric_model="djordjevic")
    _k_sp, sp, _f2, _b2 = _resolve(dielectric_model="debye")
    assert sp.order == 1 and mp.order == 8
    assert mp.eps_inf != pytest.approx(sp.eps_inf, rel=1e-6)
    assert mp.poles != sp.poles
    # Both still pin the datasheet numbers at the fit frequency.
    assert debye_tan_delta(_F_FIT, mp) == pytest.approx(_DF, rel=1e-9)
    assert debye_tan_delta(_F_FIT, sp) == pytest.approx(_DF, rel=1e-9)


def test_djordjevic_holds_tan_delta_flat_where_single_pole_rolls_off():
    """The reason SR-593 exists: a flat-tan δ laminate needs more than one pole.

    Measured over the default decade band (1.58-15.8 GHz around a 5 GHz fit):
    the multi-pole model stays within a few percent of Df everywhere, while the
    single pole has already lost ~20-45% of the loss at the band edges.
    """
    _k, mp, _f, band = _resolve(dielectric_model="djordjevic")
    _k2, sp, _f2, _b2 = _resolve(dielectric_model="debye")
    edges = [band[0], band[1]]
    for f in edges:
        mp_err = abs(debye_tan_delta(f, mp) - _DF) / _DF
        sp_err = abs(debye_tan_delta(f, sp) - _DF) / _DF
        assert mp_err < 0.05, f"multi-pole tan δ off by {mp_err:.1%} at {f:.3g} Hz"
        assert sp_err > 0.15, f"single pole unexpectedly flat at {f:.3g} Hz"
        assert mp_err < sp_err


# ---------------------------------------------------------------------------
# Band resolution
# ---------------------------------------------------------------------------


def test_default_band_is_the_decade_centred_on_the_fit_frequency():
    """Default band keeps the exact-match frequency identical across models."""
    _k, _p, fit, band = _resolve(dielectric_model="djordjevic")
    assert fit == _F_FIT
    assert math.sqrt(band[0] * band[1]) == pytest.approx(_F_FIT, rel=1e-12)
    assert band[1] / band[0] == pytest.approx(10.0, rel=1e-12)
    # And it follows df_f0_hz when the caller moves the fit point.
    _k2, _p2, fit2, band2 = _resolve(dielectric_model="djordjevic", df_f0_hz=2e9)
    assert fit2 == 2e9
    assert math.sqrt(band2[0] * band2[1]) == pytest.approx(2e9, rel=1e-12)


def test_explicit_band_is_honoured():
    _k, params, _fit, band = _resolve(dielectric_model="djordjevic",
                                      df_band_hz=(1e9, 20e9))
    assert band == (1e9, 20e9)
    # Flat across the *requested* band, which is wider than the default decade.
    for f in (1e9, 4e9, 20e9):
        assert debye_tan_delta(f, params) == pytest.approx(_DF, rel=0.10)


@pytest.mark.parametrize("bad", [(0.0, 10e9), (10e9, 1e9), (5e9,), "5e9", 5e9])
def test_bad_band_raises(bad):
    with pytest.raises(ValueError):
        _resolve(dielectric_model="djordjevic", df_band_hz=bad)


def test_bad_fit_raises_with_a_pointer_to_the_model():
    """A fit that goes non-physical is reported, not silently substituted."""
    with pytest.raises(ValueError) as exc:
        _resolve(dielectric_model="djordjevic", loss_tangent=0.9, eps_r=1.5)
    assert "djordjevic fit failed" in str(exc.value)


def test_resolve_df_band_is_the_shared_helper():
    """run.py and export.py must not drift on what a default band means."""
    assert resolve_df_band(None, 5e9) == pytest.approx(
        (5e9 / math.sqrt(10.0), 5e9 * math.sqrt(10.0)))
    assert resolve_df_band((1e9, 2e9), 5e9) == (1e9, 2e9)


# ---------------------------------------------------------------------------
# The bar: nobody who doesn't pass the new value sees any change
# ---------------------------------------------------------------------------


def test_default_dielectric_path_is_unchanged():
    """constant-κ (the default) still yields exactly the pre-SR-593 numbers."""
    kappa, params, fit, band = _resolve()          # dielectric_model default
    assert params is None, "default path must not build a Debye material"
    assert band is None
    assert fit == _F_FIT
    expected = 2.0 * math.pi * _F_FIT * _EPS0 * _DK * _DF
    assert kappa == expected                       # exact, not approx
    # df_f0_hz still overrides the fit frequency the same way.
    kappa2, _p, fit2, _b = _resolve(df_f0_hz=1e9)
    assert fit2 == 1e9
    assert kappa2 == 2.0 * math.pi * 1e9 * _EPS0 * _DK * _DF


@pytest.mark.parametrize("model", DIELECTRIC_MODELS)
@pytest.mark.parametrize("tand", [None, 0.0])
def test_lossless_is_unchanged_for_every_model(model, tand):
    """The model selector only says how a *loss* is realised; no loss, no change."""
    kappa, params, _fit, band = _resolve(dielectric_model=model,
                                         loss_tangent=tand)
    assert (kappa, params, band) == (0.0, None, None)


# ---------------------------------------------------------------------------
# Entry-point wiring — no FDTD solve (a spy CSX aborts at the material step)
# ---------------------------------------------------------------------------


class _StopBuild(RuntimeError):
    """Raised by the spy the moment the substrate material is created."""


def _spy_csx(monkeypatch, record: list):
    """Patch ``CSXCAD.ContinuousStructure`` with a subclass that records the
    substrate material call and aborts the build before any meshing/solve."""
    import CSXCAD
    real = CSXCAD.ContinuousStructure

    class _Spy(real):
        def AddMaterial(self, name, **kw):
            record.append(("AddMaterial", name, kw))
            raise _StopBuild(name)

    monkeypatch.setattr(CSXCAD, "ContinuousStructure", _Spy)


def _spy_attach(monkeypatch, module, record: list):
    def fake_attach(csx, name, params):
        record.append(("attach_debye_material", name, params))
        raise _StopBuild(name)

    # SR-1671: export's substrate stage binds attach_debye_material in export_stages; patch
    # every binding under the module's name, not just the façade's re-export
    rebind_everywhere(monkeypatch, module, "attach_debye_material", fake_attach)


@requires_openems
@pytest.mark.parametrize("n", [5, 8])
def test_simulate_microstrip_attaches_multipole_material(monkeypatch, n):
    """simulate_microstrip(dielectric_model="djordjevic") reaches the engine
    build with an N-pole Debye material. No solve runs — the spy aborts first."""
    assert MICROSTRIP.is_file(), "run examples/phase_7c_openems/make_microstrip.py"
    from kicad_mcp.openems import run as run_mod

    rec: list = []
    _spy_csx(monkeypatch, rec)
    _spy_attach(monkeypatch, run_mod, rec)
    with pytest.raises(_StopBuild):
        run_mod.simulate_microstrip(
            MICROSTRIP, loss_tangent=_DF, dielectric_model="djordjevic",
            n_poles=n, f_max_hz=10e9,
        )
    assert [r[0] for r in rec] == ["attach_debye_material"], rec
    params = rec[0][2]
    assert params.order == n
    assert debye_tan_delta(_F_FIT, params) == pytest.approx(_DF, rel=1e-9)


@requires_openems
def test_simulate_microstrip_debye_still_single_pole(monkeypatch):
    """The pre-existing "debye" selector is untouched by SR-593."""
    from kicad_mcp.openems import run as run_mod

    rec: list = []
    _spy_csx(monkeypatch, rec)
    _spy_attach(monkeypatch, run_mod, rec)
    with pytest.raises(_StopBuild):
        run_mod.simulate_microstrip(
            MICROSTRIP, loss_tangent=_DF, dielectric_model="debye",
            f_max_hz=10e9,
        )
    params = rec[0][2]
    assert params.order == 1
    assert params.poles == debye_params_from_dk_df(_DK, _DF, _F_FIT).poles


@requires_openems
@pytest.mark.parametrize("tand,expect_kappa", [(None, None), (_DF, 0.0244783)])
def test_simulate_microstrip_default_still_plain_constant_kappa_material(
        monkeypatch, tand, expect_kappa):
    """The default path never touches the Debye code — the byte-identity bar."""
    from kicad_mcp.openems import run as run_mod

    rec: list = []
    _spy_csx(monkeypatch, rec)
    _spy_attach(monkeypatch, run_mod, rec)   # must NOT be called
    with pytest.raises(_StopBuild):
        run_mod.simulate_microstrip(MICROSTRIP, loss_tangent=tand, f_max_hz=10e9)
    assert [r[0] for r in rec] == ["AddMaterial"], rec
    _call, name, kw = rec[0]
    assert name == "substrate"
    assert kw["epsilon"] == pytest.approx(_DK, rel=0.02)
    if expect_kappa is None:
        assert "kappa" not in kw
    else:
        assert kw["kappa"] == pytest.approx(expect_kappa, rel=1e-4)


@requires_openems
def test_export_to_csxcad_djordjevic_material_is_multipole(monkeypatch):
    """The board exporter (the other blocked path) accepts the new value too."""
    from kicad_mcp.openems import export as export_mod

    rec: list = []
    _spy_attach(monkeypatch, export_mod, rec)
    with pytest.raises(_StopBuild):
        export_to_csxcad(MICROSTRIP, loss_tangent=_DF, f_eval_hz=5e9,
                         dielectric_model="djordjevic", n_poles=6)
    params = rec[0][2]
    assert params.order == 6
    assert debye_tan_delta(5e9, params) == pytest.approx(_DF, rel=1e-9)


@requires_openems
def test_export_to_csxcad_reports_the_band_and_pole_count():
    """The summary says which model ran, so a reader can't mistake it."""
    m = export_to_csxcad(MICROSTRIP, loss_tangent=_DF, f_eval_hz=5e9,
                         dielectric_model="djordjevic", n_poles=6)
    lm = m.summary["loss_model"]
    assert lm["dielectric"] == "lossy (djordjevic-sarkar wideband debye)"
    assert lm["dielectric_model"] == "djordjevic"
    assert lm["n_poles"] == 6
    assert math.sqrt(lm["df_band_hz"][0] * lm["df_band_hz"][1]) == pytest.approx(5e9)


@requires_openems
@pytest.mark.parametrize("kw,expect", [
    ({}, "lossless"),
    ({"loss_tangent": _DF}, "lossy (constant kappa)"),
    ({"loss_tangent": _DF, "dielectric_model": "debye"}, "lossy (debye dispersive)"),
])
def test_export_to_csxcad_existing_models_report_unchanged(kw, expect):
    """No new keys leak into a summary the caller didn't ask for."""
    m = export_to_csxcad(MICROSTRIP, **kw)
    lm = m.summary["loss_model"]
    assert lm["dielectric"] == expect
    assert "df_band_hz" not in lm
    assert "n_poles" not in lm


@requires_openems
def test_export_to_csxcad_rejects_unknown_model():
    with pytest.raises(ValueError, match="dielectric_model must be one of"):
        export_to_csxcad(MICROSTRIP, loss_tangent=_DF,
                         dielectric_model="wideband")
