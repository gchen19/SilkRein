"""Is a solve one to grade at all? The run-health rule every gate shares (#257).

An FDTD gate reads a number off a spectrum — a notch frequency, a Z0, a
coupling, a resonance — and that number only means something if the RUN was
one. SR-3352 measured how a gate that asks only "is the spectrum passive?"
goes wrong: the stub-notch fixture's energy climbed 30-41 dB back to the
excitation peak and its spectrum still cleared the +0.5 dB passivity ceiling
(+0.219 dB), and with laminate loss in the rig a diverging run's spectrum sits
well under 0 dB (-0.07 and -0.66 dB at +27 and +30 dB of energy).

This module is the one place the rule is written down, so the product gates
(``antenna_gate``, the chip-antenna solve stage, the far-field and IFA
controls, the microstrip agreement) and the solver-tier tests apply the same
thing:

* :func:`engine_misses` — what the engine's own energy trace says against the
  run: an unparsed log, ``under_integrated`` / ``aborted`` (``healthy is
  False``), an energy that ended at its peak (SR-3499), a tail that rose by
  :data:`RISING_TAIL_MAX_DB` or more, and — with ``refuse_no_evidence`` — a
  verdict that measured nothing about the tail at all (:data:`NO_EVIDENCE`).
* :func:`spectrum_db` — the S-parameter samples a result carries, whatever
  shape the solver that made it uses (``s_db``, ``s11_db`` / ``s21_db``, the
  mixed-mode ``sdd_db`` …, a far-field rig's linear ``s11_lin``).
* :func:`run_misses` — both: passivity of :func:`spectrum_db` plus
  :func:`engine_misses`. Empty exactly when the run may be graded.

**Why a rising tail is not refused on its own.** The engine calls a tail
``rising`` above +1 dB, from energy samples taken on a wall-clock cadence.
Resonant boards do not ring down inside their windows, so the same solve read
-1.06 dB one time and +2.99 dB the next (SR-3352: 23 healthy PML stub-notch
solves ran -3.3..+3.0 dB, 7 flagged ``rising``; the 4 diverging MUR solves ran
+27.2..+40.8 dB). The 18 dB line sits in that gap.

**Why the no-evidence verdicts are refused by a gate.** ``undersampled``
(one progress line), ``coverage_unknown`` (a truncated log), ``no_samples``
and ``aborted`` say nothing about whether the energy decayed; a gate that
cannot tell is not a pass. Since #284 :func:`~.sparams.health_verdict` — the
``trusted`` flag ``rf_net_sparams`` reports — refuses them too, so ``trusted``
and a gate's verdict agree on every unhealthy shape.

**Two passivity ceilings, on purpose (#284).** :data:`PASSIVITY_MAX_DB`
(0.5 dB) grades an N-port's S-parameters straight off the solver, where a
matched through line carries truncation ripple above 0 dB on a healthy run.
:data:`ONE_PORT_PASSIVITY_MAX_DB` (0.1 dB) grades a one-port |S11| that the
antenna gate computes from the solved Z(f): there |Γ| > 1 exactly when
Re(Z) < 0, which no passive port can show, so the only allowance needed is
for rounding near a zero of Re(Z).
"""
from __future__ import annotations

import math

__all__ = ["NO_EVIDENCE", "ONE_PORT_PASSIVITY_MAX_DB", "PASSIVITY_MAX_DB",
           "RISING_TAIL_MAX_DB",
           "engine_misses", "passivity_misses", "run_health_check",
           "run_misses", "spectrum_db"]

# Passivity ceiling in dB — the calibrated rig-failure threshold used by both
# solver gates (solar SR-288, stub notch SR-95): real MUR divergence overshoots
# by tens of dB, so a small allowance over 0 dB stays discriminating while
# tolerating numerical ripple on a matched line.
PASSIVITY_MAX_DB = 0.5

#: Passivity ceiling for a one-port |S11| computed from a solved Z(f) — the
#: antenna gate's. |Γ| > 1 there means Re(Z) < 0, not truncation ripple, so
#: it is tighter than :data:`PASSIVITY_MAX_DB` (see the module docstring).
ONE_PORT_PASSIVITY_MAX_DB = 0.1

# Rising-tail ceiling in dB — measured 2026-07-18 on the microstrip coupon
# (controlled matrix, scratchpad/diag_coupon_matrix.py): a slow MUR
# instability on a MUR-marginal cropped board can pollute the whole spectrum
# while passivity still squeaks under +0.5 dB (S21 phase −12° vs −87° known
# answer at tail slope +55 dB; already −118° at +21.3 dB). The benign side:
# the correct coupon window +1.5 dB, solar −8.4 dB, 23 stub-notch solves up to
# +3.0 dB (SR-3352), the crop cavity in a PEC box up to +5.4 dB (#284).
# 18 dB was set as the midpoint of a 14.25 / 21.3 gap whose lower end was that
# crop cavity under MUR. #284 found the MUR run gaining energy for as long as
# it ran, so it is no benign example, accurate poles or not; it now fails on
# ``ended_at_peak``. The line itself has not been re-derived.
RISING_TAIL_MAX_DB = 18.0

#: Engine verdicts that say nothing was measured about the energy tail.
NO_EVIDENCE = ("undersampled", "coverage_unknown", "no_samples", "aborted")

#: Result keys that hold one S-parameter trace in dB (``simulate_microstrip``'s
#: ``s11_db`` / ``s21_db``, ``simulate_coupled_lines``' mixed-mode blocks).
_TRACE_KEYS = ("s11_db", "s21_db", "s31_db", "s41_db")
_MIXED_MODE_KEYS = ("sdd_db", "scc_db", "sdc_db", "scd_db")


def engine_misses(engine: dict | None, *,
                  refuse_no_evidence: bool = False) -> list[str]:
    """Why the engine's energy trace ``engine`` (a result's ``engine_health``)
    says the run is not one to grade — empty when it does not.

    Worst evidence first, one reason at most from the trace itself: an
    unparsed log, ``healthy is False`` (``under_integrated`` / ``aborted``),
    ``ended_at_peak``, a ``rising`` tail of :data:`RISING_TAIL_MAX_DB` or
    more. With ``refuse_no_evidence`` a :data:`NO_EVIDENCE` verdict that none
    of those caught is a reason too.

    A solve that is MEANT to ring gets no exemption here (#284). A passive
    structure gains no energy once the source stops, however high its Q, and
    the tail figure alone misses slow growth: it compares the last few
    wall-clock samples, and the crop cavity under MUR read +0.3..+2.2 dB while
    its energy rose 18-fold.
    """
    engine = engine or {}
    reasons: list[str] = []
    if not engine.get("parsed"):
        reasons.append("engine log missing or unparsed — no energy-decay "
                       "evidence to trust the run on")
    elif engine.get("healthy") is False:
        reasons.append(
            f"engine verdict {engine.get('verdict')!r} — discard: the "
            "excitation was still injecting when the run ended; the "
            "S-parameters are source tail")
    elif engine.get("ended_at_peak") is True:
        # SR-3499: the solver refuses these before any S-parameter is read
        # (``refused: "energy_never_decayed"``); a result graded here anyway
        # (a recorded one, a hand-built one) gets the same answer.
        reasons.append(
            f"engine energy ended at its peak ({engine.get('final_energy_db')} "
            "dB after the excitation) — the run never decayed; discard")
    elif (engine.get("verdict") == "rising"
          and (engine.get("tail_slope_db") or 0.0) >= RISING_TAIL_MAX_DB):
        reasons.append(
            f"engine energy rising {engine.get('tail_slope_db')} dB over the "
            f"tail (≥ {RISING_TAIL_MAX_DB} dB measured-broken threshold) — "
            "a slow MUR instability is dominating the late-time field; the "
            "spectrum is polluted even though passivity may hold. Shorten "
            "nr_timesteps to the class-validated integration window or fix "
            "the boundary condition")
    verdict = engine.get("verdict")
    if refuse_no_evidence and not reasons and verdict in NO_EVIDENCE:
        reasons.append(
            f"engine verdict {verdict!r} (stopped at step "
            f"{engine.get('last_timestep')}) — nothing was measured about "
            "the energy tail, and a gate that cannot tell is not a pass")
    return reasons


def _as_float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _finite(values) -> list[float]:
    """``values`` as floats, unparseable entries dropped (a NaN is kept)."""
    return [x for x in map(_as_float, values or []) if x is not None]


def spectrum_db(result: dict) -> dict[str, list[float]]:
    """The S-parameter samples ``result`` carries, in dB, keyed by trace.

    ``s_db`` (``simulate_ports`` / ``simulate_net``) or ``s4_db``
    (``simulate_coupled_lines``' 50-ohm four-port) is taken as it is. Without
    either, the single-trace keys (``s11_db`` …) and the mixed-mode blocks
    (``sdd_db`` …, flattened) are read; without any trace, the sweep maxima a
    result keeps (a coupled-line point's ``validation.passive_max_gain_db``,
    an antenna gate's ``s11.max_db``, an antenna solve's
    ``resonance.s11_max_db``) and a far-field rig's linear ``s11_lin`` at f0.
    A NaN sample is kept — it is a diverged run, and it must not be dropped
    on the way to the passivity check.
    """
    for key in ("s_db", "s4_db"):
        matrix = result.get(key)
        if isinstance(matrix, dict) and matrix:
            return {k: _finite(v) for k, v in matrix.items()}
    out: dict[str, list[float]] = {}
    for k in _TRACE_KEYS:
        if isinstance(result.get(k), list) and result[k]:
            out[k] = _finite(result[k])
    for k in _MIXED_MODE_KEYS:
        block = result.get(k)
        if isinstance(block, list) and block:
            flat: list = []
            stack = [block]
            while stack:
                item = stack.pop()
                if isinstance(item, list):
                    stack.extend(item)
                else:
                    flat.append(item)
            out[k] = _finite(flat)
    if out:
        return out
    # No trace: the run's own sweep maxima, where its result keeps them —
    # ``run_calibration_point``'s four-port gain, an antenna-gate report's
    # ``s11.max_db``, an antenna solve's ``resonance.s11_max_db``.
    for name, block, key in (
            ("validation.passive_max_gain_db", "validation",
             "passive_max_gain_db"),
            ("s11.max_db", "s11", "max_db"),
            ("resonance.s11_max_db", "resonance", "s11_max_db")):
        figure = (result.get(block) if isinstance(result.get(block), dict)
                  else {}).get(key)
        if figure is not None:
            out[name] = _finite([figure])
    s11_lin = result.get("s11_lin")
    if s11_lin is not None:
        lin = _as_float(s11_lin)
        lin = math.nan if lin is None else lin
        out["s11_lin"] = [20.0 * math.log10(lin) if lin > 0
                          else (math.nan if math.isnan(lin) else -300.0)]
    return out


def passivity_misses(spectrum: dict[str, list[float]], *,
                     passivity_max_db: float = PASSIVITY_MAX_DB) -> list[str]:
    """Why ``spectrum`` (from :func:`spectrum_db`) is not passive."""
    samples = [v for vals in spectrum.values() for v in vals]
    if not samples:
        return ["no S-parameter samples to grade"]
    if any(math.isnan(v) or math.isinf(v) for v in samples):
        return ["non-finite S-parameters (NaN/inf) — the run diverged"]
    top = max(samples)
    if top > passivity_max_db:
        return [(f"non-passive S-parameters (max {top:+.1f} dB > "
                 f"{passivity_max_db} dB) — rig failure, not physics")]
    return []


def run_misses(result: dict, *, refuse_no_evidence: bool = True,
               resonator: bool = False,
               passivity_max_db: float = PASSIVITY_MAX_DB) -> list[str]:
    """Why ``result`` (any solver result carrying ``engine_health``) is not a
    run to grade — empty when it is: passivity of every S-parameter sample it
    carries, then :func:`engine_misses`.

    ``resonator`` is for a closed cavity read for its poles
    (``run_cavity_point``) and drops the passivity ceiling only: a ringing
    cavity's truncated port spectrum overshoots 0 dB on a healthy run (the
    plane pair in a closed PEC box reads |S11| up to +1.7 dB while its energy
    decays), so passivity is not its decider — the gate's closed-form
    comparison is. A non-finite sample is still refused, and the energy trace
    is graded like any other run's (#284).
    """
    spectrum = spectrum_db(result)
    if resonator:
        samples = [v for vals in spectrum.values() for v in vals]
        passivity = (["non-finite S-parameters (NaN/inf) — the run diverged"]
                     if any(math.isnan(v) or math.isinf(v) for v in samples)
                     else [])
    else:
        passivity = passivity_misses(spectrum,
                                     passivity_max_db=passivity_max_db)
    return passivity + engine_misses(result.get("engine_health"),
                                     refuse_no_evidence=refuse_no_evidence)


def run_health_check(result: dict) -> dict:
    """:func:`run_misses` as one entry of a ``control.checks`` list (the
    far-field and IFA controls), so ``control.passed`` cannot be True on a run
    that is not one to grade (#257). It leads the list: when it fails, every
    check after it graded noise."""
    misses = run_misses(result)
    verdict = (result.get("engine_health") or {}).get("verdict")
    detail = ("; ".join(misses) if misses
              else f"engine verdict {verdict!r}, spectrum passive")
    return {"name": "run_health", "pass": not misses, "detail": detail}
