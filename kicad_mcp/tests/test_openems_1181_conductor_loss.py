"""SR-1181 — the antenna rig's radiator was PEC, so η_rad stayed an upper bound.

SR-593 gave `simulate_ifa` a substrate-loss knob and measured what it costs: on
the SR-744 915 MHz coarse fold, FR4 tan δ 0.02 takes η_rad **0.9987 → 0.8700**.
But the copper stayed perfect — `_build_ifa` drew every conductor with
`AddMetal` (PEC) and `simulate_ifa` had no conductivity parameter at all. So a
*lossy-substrate* η_rad was still an upper bound.

That matters more here than on a coupon. A meandered sub-GHz IFA is the worst
case for conductor loss: SR-744 measured 2.5–4.5 Ω radiation resistance on
straight 868 MHz arms, so η_rad = R_rad/(R_rad + R_loss) is at its most
sensitive exactly where the rig claimed perfect copper — and a fold multiplies
conductor length while keeping the trace narrow (α_c ∝ 1/w). (This file once
cited the coupon's closed form putting conductor loss ABOVE dielectric at
1 GHz, 6.51 vs 2.98 dB/m; that α_c was 3.3× over-stated — SR-1762 corrected it
to 1.98 dB/m.)

`simulate_microstrip` / `export_to_csxcad` have carried
`copper_conductivity_s_per_m` since Phase 7c D1 and `simulate_ports` gained it
in SR-593; the antenna rig was the one path that never did. This threads the same
contract through, unchanged: σ set → `AddConductingSheet` (2-D skin-effect);
σ `None` → `AddMetal`, so every existing caller is byte-identical.

⚠ SCOPE: this is items 1 and 3 of SR-1181. Item 2 — re-measuring the SR-744 coarse
fold on the four-way (PEC | σ) × (lossless | tan δ 0.02) grid — is a solve
campaign, not a code change, and is left to the issue. What these tests
establish is that the knob is *connected and physically live*, which is the
precondition for that measurement being worth running.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems import ifa as I
from tests.conftest import requires_openems_bindings

requires_openems = requires_openems_bindings

SIGMA_CU = 5.8e7        # IACS copper, S/m


def _layout():
    dims = I._resolved_dims(f0_hz=2.45e9, eps_r=4.4, h_mm=0.8, height_mm=5.0,
                            trace_width_mm=0.6, feed_frac=0.25, arm_mm=None,
                            feed_arc_mm=None)
    lay = I._ifa_layout(dims, gnd_len_mm=30.0, gnd_width_mm=40.0,
                        feed_width_mm=0.6, edge_gap_mm=1.0)
    return dims, lay


def _conductor_props(sigma):
    """Build the rig and report {CSXCAD property class: [names]}."""
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    dims, lay = _layout()
    fdtd = openEMS(NrTS=10, EndCriteria=1e-3)
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    I._build_ifa(fdtd, csx, dims, lay, eps_r=4.4, h_mm=0.8,
                 res_fine=1.0, res_bg=4.0, margin=10.0,
                 copper_conductivity_s_per_m=sigma)
    out: dict[str, list[str]] = {}
    for i in range(csx.GetQtyProperties()):
        pr = csx.GetProperty(i)
        out.setdefault(type(pr).__name__, []).append(pr.GetName())
    return {k: sorted(v) for k, v in out.items()}


# --- the knob reaches the solver ---------------------------------------------

@requires_openems
def test_every_conductor_becomes_a_conducting_sheet_when_sigma_is_set():
    """THE fix. Arm, ground and short-via all carry finite σ — not just the
    radiator. Missing the ground or the via would leave a loss path
    unmodelled while the result claimed to be lossy."""
    props = _conductor_props(SIGMA_CU)
    assert props.get("CSPropConductingSheet") == ["ground", "ifa", "short_via"], props
    assert "CSPropMetal" not in props, props


@requires_openems
def test_the_default_is_still_PEC_so_every_existing_caller_is_unchanged():
    """The compatibility control. σ defaults to None and the rig must be
    byte-identical to before — the same contract `export_to_csxcad` and
    `simulate_microstrip` already ship."""
    props = _conductor_props(None)
    assert props.get("CSPropMetal") == ["ground", "ifa", "short_via"], props
    assert "CSPropConductingSheet" not in props, props


@requires_openems
def test_the_substrate_is_untouched_by_the_conductor_knob():
    """Conductor loss and dielectric loss are separate terms; setting one must
    not silently move the other."""
    for sigma in (None, SIGMA_CU):
        props = _conductor_props(sigma)
        assert props.get("CSPropMaterial") == ["substrate"], (sigma, props)


# --- it is REPORTED, not just modelled ---------------------------------------

def _loss_model(**kw):
    base = {"eps_r": 4.4, "loss_tangent": None,
            "dielectric_model": "constant_kappa", "f0_hz": 2.45e9,
            "band_span": 0.4, "df_band_hz": None, "n_poles": 8}
    return I._ifa_loss_model(**{**base, **kw})


def test_a_pec_run_says_so():
    """SR-593's `lossless_substrate` was the only flag a reader got, so a lossy
    substrate looked like a complete loss model. It never was."""
    lm = _loss_model()
    assert lm["pec_conductor"] is True
    assert lm["copper_conductivity_s_per_m"] is None
    assert "conductor" in lm["caveat"] and "UPPER BOUND" in lm["caveat"]


def test_a_lossy_conductor_run_names_the_conductivity():
    lm = _loss_model(copper_conductivity_s_per_m=SIGMA_CU)
    assert lm["pec_conductor"] is False
    assert lm["copper_conductivity_s_per_m"] == pytest.approx(SIGMA_CU)
    assert lm["copper_thickness_mm"] == pytest.approx(0.035)


def test_the_two_loss_terms_are_reported_SEPARATELY():
    """The point of SR-1181's item 3: a reader must be able to attribute the
    bound. All four corners of (substrate, conductor) are distinguishable."""
    corners = {
        (True, True):  _loss_model(),
        (True, False): _loss_model(copper_conductivity_s_per_m=SIGMA_CU),
        (False, True): _loss_model(loss_tangent=0.02),
        (False, False): _loss_model(loss_tangent=0.02,
                                    copper_conductivity_s_per_m=SIGMA_CU),
    }
    for (want_lossless_sub, want_pec), lm in corners.items():
        assert lm["lossless"] is want_lossless_sub, lm
        assert lm["pec_conductor"] is want_pec, lm
    # Only the fully-lossy corner is free of an UPPER BOUND warning. It still
    # carries a caveat — the `constant_kappa` model-fidelity note — which is a
    # statement about the dielectric MODEL, not about a missing loss term.
    assert "UPPER BOUND" not in corners[(False, False)].get("caveat", "")
    for key in ((True, True), (True, False), (False, True)):
        assert "UPPER BOUND" in corners[key]["caveat"], key


def test_the_caveat_names_WHICH_half_is_lossless():
    """A caveat that says 'lossless' without saying of what sends the reader to
    the wrong knob."""
    assert "substrate" in _loss_model(
        copper_conductivity_s_per_m=SIGMA_CU)["caveat"]
    assert "conductor" in _loss_model(loss_tangent=0.02)["caveat"]
    both = _loss_model()["caveat"]
    assert "substrate" in both and "conductor" in both
