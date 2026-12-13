"""Phase 16 Thread C (slice 1) — crosstalk-aware aggressor/victim spacing.

An SI rule for routing: keep high-dV/dt (aggressor) nets a validated distance
from sensitive (victim) nets. The fast proxy is the edge-coupled coupling
coefficient ``k`` (IPC-2141A); the spacing that achieves a target coupling is
``crosstalk_min_spacing``. Validated against the published coupled-line model
(openEMS, the field oracle, isn't installed here — the kickoff allows the
reference-model route).

**The finding this encodes:** the "3·W spacing" rule of thumb is geometry-
dependent — coupling is set by spacing/**height** (s/h), not spacing/**width**
(the coupling coefficient doesn't contain width at all). At s = 3·w the coupling
spans ~0 … 0.27 across realistic (w, h); a *height*-based spacing
(``s = (h/0.96)·ln(0.48/k_target)``) holds coupling constant. So an SI spacing
rule must be sized from the stackup, not from trace width.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.analysis.impedance import (
    coupled_microstrip_coupling, coupled_stripline_coupling,
    crosstalk_min_spacing, crosstalk_spacing_for_layer,
    crosstalk_spacing_report,
    differential_z0_microstrip, differential_z0_stripline,
    microstrip_z0, stripline_z0,
)


# --- the coupling proxy ----------------------------------------------------

def test_coupling_decays_with_spacing():
    assert (coupled_microstrip_coupling(0.2, 0.2)
            > coupled_microstrip_coupling(0.2, 0.6)
            > coupled_microstrip_coupling(0.2, 1.2))


def test_coupling_depends_on_s_over_h_not_width():
    # Same s/h ⇒ same coupling regardless of absolute scale (width never enters).
    assert coupled_microstrip_coupling(0.1, 0.236) == pytest.approx(
        coupled_microstrip_coupling(0.5, 1.18), rel=1e-3)


# --- THE FINDING: 3·W is not a constant-coupling rule ----------------------

def test_3w_rule_is_not_constant_coupling():
    """Coupling at s = 3·w varies wildly across (w, h) — the 3·W rule does not
    hold coupling constant, because coupling is an s/h law, not s/w."""
    ks = [coupled_microstrip_coupling(h, 3 * w)
          for w in (0.1, 0.2, 0.4) for h in (0.1, 0.2, 0.5)]
    # An order of magnitude+ spread ⇒ not a constant-coupling rule.
    assert max(ks) / max(min(ks), 1e-9) > 10.0


def test_height_rule_holds_coupling_constant():
    """The height-based spacing achieves the *same* coupling for every stackup
    height — the validated rule (independent of trace width)."""
    k_target = 0.05
    sh = []
    for h in (0.1, 0.2, 0.5, 1.0):
        s = crosstalk_min_spacing(h, k_target)
        assert coupled_microstrip_coupling(h, s) == pytest.approx(k_target, rel=1e-9)
        sh.append(s / h)
    # Same s/h ratio for every height (here ≈2.36).
    assert max(sh) - min(sh) < 1e-9


# --- the spacing solver ----------------------------------------------------

@pytest.mark.parametrize("kind,h", [("microstrip", 0.2), ("stripline", 0.4)])
@pytest.mark.parametrize("k_target", [0.3, 0.1, 0.05, 0.01])
def test_spacing_solver_roundtrips(kind, h, k_target):
    s = crosstalk_min_spacing(h, k_target, kind=kind)
    cpl = (coupled_microstrip_coupling if kind == "microstrip"
           else coupled_stripline_coupling)
    assert cpl(h, s) == pytest.approx(k_target, rel=1e-9)


def test_spacing_zero_when_target_already_met():
    # k_target above the s=0 coupling (0.48 microstrip) ⇒ no spacing needed.
    assert crosstalk_min_spacing(0.2, 0.6) == 0.0


def test_spacing_rejects_nonpositive_target():
    with pytest.raises(ValueError):
        crosstalk_min_spacing(0.2, 0.0)


# --- DRY refactor guard: diff-Z0 unchanged ---------------------------------

def test_diff_z0_is_the_pair_model_not_the_coupling_exponential():
    """SR-3037: Zdiff no longer rides ``2·Z0·(1 − A·e^(−B·s/h))``. It is the pair
    model of ``analysis.line_models``; the known answers are an independent 2-D
    finite-difference solve (107.20 Ω and 72.41 Ω for these two pairs). The
    exponential stays the CROSSTALK coupling term, untouched."""
    w, h, t, s, eps = 0.2, 0.2, 0.035, 0.2, 4.5
    assert differential_z0_microstrip(w, h, t, s, eps) == pytest.approx(107.20, rel=0.015)
    assert differential_z0_stripline(w, 0.4, t, s, eps) == pytest.approx(72.41, rel=0.015)
    # below twice the single-ended line, and not the old exponential's figure
    assert differential_z0_microstrip(w, h, t, s, eps) < 2.0 * microstrip_z0(w, h, t, eps)
    assert differential_z0_stripline(w, 0.4, t, s, eps) < 2.0 * stripline_z0(w, 0.4, t, eps)


# --- board-stackup resolver (router-consumable spacing) --------------------

def _stack(StackLayer):
    # F.Cu (microstrip over 0.1 mm prepreg to In1) / In2 / B.Cu — solar-like.
    return [
        StackLayer(name="F.Cu", kind="copper", thickness_mm=0.035, eps_r=None),
        StackLayer(name="d1", kind="dielectric", thickness_mm=0.1, eps_r=4.5),
        StackLayer(name="In1.Cu", kind="copper", thickness_mm=0.035, eps_r=None),
        StackLayer(name="d2", kind="dielectric", thickness_mm=1.2, eps_r=4.5),
        StackLayer(name="B.Cu", kind="copper", thickness_mm=0.035, eps_r=None),
    ]


def test_crosstalk_spacing_for_layer_resolves_from_stackup():
    from kicad_mcp.analysis.impedance import StackLayer
    stack = _stack(StackLayer)
    s = crosstalk_spacing_for_layer(stack, "F.Cu", 0.05)
    assert s is not None
    # F.Cu microstrip over the 0.1 mm prepreg → s = (0.1/0.96)·ln(0.48/0.05).
    assert s == pytest.approx(crosstalk_min_spacing(0.1, 0.05), rel=1e-9)
    # unknown layer → None (can't resolve geometry)
    assert crosstalk_spacing_for_layer(stack, "Nope.Cu", 0.05) is None


# --- FDTD-calibrated crosstalk terms (issue SR-91 study, 2026-07-12) ---------
# design/openems_next_fext_calibration_2026-07-11.md: A=0.2129, B=0.7237.

def test_calibrated_coupling_known_answer():
    # k_fit at s/h=1 from the study table: 0.2129·e^(−0.7237) = 0.1032
    assert coupled_microstrip_coupling(0.2, 0.2, calibrated=True) == \
        pytest.approx(0.1032, abs=5e-4)
    # and at s/h=0.5: 0.1483
    assert coupled_microstrip_coupling(0.4, 0.2, calibrated=True) == \
        pytest.approx(0.1483, abs=5e-4)


def test_calibrated_default_off_is_byte_identical():
    # Default path must remain the shipped IPC Zdiff terms exactly.
    assert coupled_microstrip_coupling(0.2, 0.3) == \
        0.48 * math.exp(-0.96 * 0.3 / 0.2)


def test_calibrated_coupling_below_ipc_everywhere_realistic():
    # The study verdict: shipped terms are pessimistic; calibrated k is lower
    # across the studied s/h range (0.5–3).
    for s_over_h in (0.5, 1.0, 2.0, 3.0):
        assert coupled_microstrip_coupling(0.2, 0.2 * s_over_h, calibrated=True) \
            < coupled_microstrip_coupling(0.2, 0.2 * s_over_h)


def test_calibrated_spacing_roundtrips_and_is_smaller():
    h, k_target = 0.2, 0.05
    s_cal = crosstalk_min_spacing(h, k_target, calibrated=True)
    assert coupled_microstrip_coupling(h, s_cal, calibrated=True) == \
        pytest.approx(k_target, rel=1e-9)
    # Less-pessimistic terms ⇒ smaller spacing for the same target.
    assert s_cal < crosstalk_min_spacing(h, k_target)


def test_calibrated_stripline_raises():
    with pytest.raises(ValueError):
        crosstalk_min_spacing(0.4, 0.05, kind="stripline", calibrated=True)


def test_calibrated_zdiff_untouched():
    # The calibration measured coupling, not differential impedance — Zdiff
    # does not move with the coupling model. Since SR-3037 it does not use the
    # IPC exponential either (it read this pair 89.0 Ω; the pair model 91.2 Ω).
    z = differential_z0_microstrip(0.3, 0.2, 0.035, 0.2, 4.4)
    assert z == pytest.approx(91.2, abs=0.2)
    for model in ("ipc", "calibrated", "width_aware"):
        crosstalk_min_spacing(0.2, 0.05, model=model, width_mm=0.3)
        assert differential_z0_microstrip(0.3, 0.2, 0.035, 0.2, 4.4) == z


# ---------------------------------------------------------------------------
# model= selector — issue SR-702
#
# Three coupling models have been MEASURED; until SR-702 only the worst of them
# was reachable from the router. These pin (a) that the default path did not
# move, (b) that each model round-trips through its own coupling function, and
# (c) that a width-aware request never silently degrades to a width-blind
# number — that quiet fallback is the failure the arc exists to stop.
# ---------------------------------------------------------------------------

def test_model_ipc_is_the_default_and_matches_the_legacy_path():
    """Byte-identical default: model=None, model='ipc' and the pre-SR-702 call
    must all produce the same spacing."""
    h, k = 0.2, 0.05
    legacy = crosstalk_min_spacing(h, k)
    assert crosstalk_min_spacing(h, k, model="ipc") == legacy
    assert crosstalk_min_spacing(h, k, model=None) == legacy
    for kind in ("microstrip", "stripline"):
        assert (crosstalk_min_spacing(h, k, kind=kind, model="ipc")
                == crosstalk_min_spacing(h, k, kind=kind))


def test_calibrated_flag_is_the_deprecated_spelling_of_the_model():
    h, k = 0.2, 0.05
    assert (crosstalk_min_spacing(h, k, model="calibrated")
            == crosstalk_min_spacing(h, k, calibrated=True))
    with pytest.raises(ValueError, match="not both"):
        crosstalk_min_spacing(h, k, model="ipc", calibrated=True)


@pytest.mark.parametrize("kind,ref_mm,width_mm", [
    ("microstrip", 0.2, 0.2),
    ("microstrip", 0.4, 0.2),
    ("stripline", 0.4, 0.2),
    ("stripline", 0.8, 0.4),
])
def test_width_aware_spacing_roundtrips_through_its_own_coupling_fn(
        kind, ref_mm, width_mm):
    """Inverting the surface and re-evaluating it must return k_target — the
    only check that the spacing solver and the coupling model agree."""
    from kicad_mcp.analysis.impedance import (
        coupled_microstrip_coupling_width_aware,
        coupled_stripline_coupling_width_aware,
    )
    k_target = 0.05
    s = crosstalk_min_spacing(ref_mm, k_target, kind=kind, model="width_aware",
                              width_mm=width_mm)
    fn = (coupled_stripline_coupling_width_aware if kind == "stripline"
          else coupled_microstrip_coupling_width_aware)
    assert fn(ref_mm, s, width_mm) == pytest.approx(k_target, rel=1e-9)


def test_every_model_roundtrips_at_the_same_target():
    """All three inverses are consistent with their forward models, so the
    spacings differ only because the MODELS differ — not because one solver is
    wrong."""
    h, k_target = 0.2, 0.05
    ipc = crosstalk_min_spacing(h, k_target)
    cal = crosstalk_min_spacing(h, k_target, model="calibrated")
    wa = crosstalk_min_spacing(h, k_target, model="width_aware", width_mm=0.2)
    assert coupled_microstrip_coupling(h, ipc) == pytest.approx(k_target,
                                                                rel=1e-9)
    assert coupled_microstrip_coupling(h, cal, calibrated=True) == \
        pytest.approx(k_target, rel=1e-9)
    # The pessimistic IPC terms demand the widest spacing — which is exactly
    # why they are a defensible DEFAULT for a clearance rule.
    assert ipc > cal and ipc > wa


def test_width_aware_refuses_to_run_without_a_width():
    """The dangerous failure is a width-aware REQUEST silently answered with a
    width-blind number, so this raises rather than falling back."""
    for kw in ({}, {"width_mm": 0.0}, {"width_mm": None}):
        with pytest.raises(ValueError, match="needs width_mm"):
            crosstalk_min_spacing(0.2, 0.05, model="width_aware", **kw)


def test_width_aware_spacing_actually_moves_with_width():
    """A width term that does not change the answer would be decoration. At a
    fixed target a narrow trace couples harder, so it needs MORE spacing."""
    k_target, h = 0.05, 0.2
    narrow = crosstalk_min_spacing(h, k_target, model="width_aware",
                                   width_mm=0.1)
    wide = crosstalk_min_spacing(h, k_target, model="width_aware",
                                 width_mm=0.4)
    assert narrow > wide
    assert narrow / wide > 1.15, (narrow, wide)


def test_unknown_model_is_refused():
    for bad in ("widthaware", "IPC", "fdtd", ""):
        with pytest.raises(ValueError, match="model must be one of"):
            crosstalk_min_spacing(0.2, 0.05, model=bad)


def test_calibrated_stripline_still_raises_at_the_low_level():
    """No width-BLIND stripline calibration exists; crosstalk_min_spacing is
    the low-level call and must say so rather than guess."""
    with pytest.raises(ValueError, match="microstrip only"):
        crosstalk_min_spacing(0.4, 0.05, kind="stripline", model="calibrated")


def test_spacing_for_layer_degrades_calibrated_but_never_width_aware():
    """Layer kind decides how a request degrades, so a mixed stackup stays
    usable: F.Cu resolves microstrip and honours 'calibrated', In1.Cu resolves
    stripline and falls back to IPC. 'width_aware' has a form for BOTH kinds,
    so it never degrades."""
    from kicad_mcp.analysis.impedance import StackLayer
    stack = _stack(StackLayer)
    k = 0.05

    ms_cal = crosstalk_spacing_for_layer(stack, "F.Cu", k, model="calibrated")
    assert ms_cal == pytest.approx(
        crosstalk_spacing_for_layer(stack, "F.Cu", k, calibrated=True))
    assert ms_cal < crosstalk_spacing_for_layer(stack, "F.Cu", k)

    sl_cal = crosstalk_spacing_for_layer(stack, "In1.Cu", k, model="calibrated")
    assert sl_cal == crosstalk_spacing_for_layer(stack, "In1.Cu", k), \
        "stripline has no width-blind calibration — must fall back to IPC"

    for layer in ("F.Cu", "In1.Cu"):
        wa = crosstalk_spacing_for_layer(stack, layer, k, model="width_aware",
                                         width_mm=0.2)
        assert wa is not None and wa > 0


def test_spacing_report_records_model_accuracy_and_fallback():
    from kicad_mcp.analysis.impedance import StackLayer
    stack = _stack(StackLayer)

    ms = crosstalk_spacing_report(stack, "F.Cu", 0.05, model="width_aware",
                                  width_mm=0.2)
    assert ms["kind"] == "microstrip"
    assert ms["model"] == ms["model_requested"] == "width_aware"
    assert ms["accuracy_held_out"] == 0.046
    assert ms["spacing_mm"] == pytest.approx(
        crosstalk_min_spacing(ms["height_mm"], 0.05, model="width_aware",
                              width_mm=0.2))

    sl = crosstalk_spacing_report(stack, "In1.Cu", 0.05, model="calibrated")
    assert sl["kind"] == "stripline"
    assert sl["model_requested"] == "calibrated" and sl["model"] == "ipc"
    assert any("never fitted" in w for w in sl["warnings"])
    # ...and the fallback's accuracy is the one actually reported.
    assert sl["accuracy_held_out"] == 1.636


def test_spacing_report_flags_extrapolation_outside_the_measured_envelope():
    """Extrapolating is allowed — the envelope is FR4 coupons, not every real
    stackup — but it must never be silent."""
    from kicad_mcp.analysis.impedance import StackLayer
    stack = _stack(StackLayer)
    # h = 0.1 mm to the In1.Cu reference; a 0.02 mm trace is w/h = 0.2, well
    # under the measured 0.5 floor.
    out = crosstalk_spacing_report(stack, "F.Cu", 0.05, model="width_aware",
                                   width_mm=0.02)
    assert out["envelope"] is not None
    assert out["envelope"]["within"] is False
    assert any("outside the measured envelope" in w for w in out["warnings"])

    # k=0.05 at w/h=1.0 puts s/h at ~1.99 — inside the measured [0.5, 3.0].
    inside = crosstalk_spacing_report(stack, "F.Cu", 0.05, model="width_aware",
                                      width_mm=0.1)
    assert inside["envelope"]["w_over_h"] == pytest.approx(1.0)
    assert 0.5 <= inside["envelope"]["s_over_h"] <= 3.0
    assert inside["envelope"]["within"] is True
    assert inside["warnings"] == []


def test_spacing_report_is_none_when_the_stackup_cannot_resolve():
    from kicad_mcp.analysis.impedance import StackLayer
    stack = _stack(StackLayer)
    assert crosstalk_spacing_report(stack, "No.Such.Cu", 0.05) is None
