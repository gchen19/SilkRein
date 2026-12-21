"""Issue SR-288 — engine-log numeric health (:mod:`kicad_mcp.openems.health`).

Pure-parse tier: :func:`parse_engine_log` never needs the solver, so every
verdict class gets a synthetic-log control here. The solver-tier control is
the crop-cavity known answer (``test_openems_region``), whose result now
carries ``engine_health`` — a healthy absorbing-boundary run must not trip
the rising-energy alarm.
"""
from __future__ import annotations

from kicad_mcp.openems.health import parse_engine_log


def _log(rows: list[tuple[int, float, float]], *,
         excite_ts: int = 5000) -> str:
    """Synthetic engine log in the REAL openEMS format — including the space
    the engine prints between the sign and the digits (``(- 0.00dB)``),
    which the first regex missed on the first measured run (0 samples
    parsed on a 44-minute solve)."""
    lines = [
        f"Excitation signal length is: {excite_ts} timesteps (1.14594e-09s)",
        "Max. number of timesteps: 60000 ( --> 1.10617 * Excitation signal length)",
        "Create FDTD engine (compressed SSE + multi-threading)",
        "Running FDTD engine... this may take a while... grab a cup of coffee?!!"]
    for ts, raw, db in rows:
        sign = "-" if db < 0 or db == 0 else "+"
        lines.append(
            f"[@    16m43s] Timestep: {ts:>12} || "
            f"Speed:  100.3 MC/s (4.402e-02 s/TS) || "
            f"Energy: ~{raw:.2e} ({sign} {abs(db):.2f}dB)")
    lines.append("Time for 48300 iterations with 334482.00 cells : 57.8 sec")
    return "\n".join(lines)


def test_parse_decayed_run():
    h = parse_engine_log(
        _log([(5000, 4e-17, 0.0), (20000, 4e-19, -20.0),
              (41000, 3.9e-21, -40.1)]),
        end_criteria=1e-4, nr_timesteps=60000)
    assert h["parsed"] and h["n_samples"] == 3
    assert h["last_timestep"] == 41000
    assert h["reached_end_criteria"] is True
    assert h["verdict"] == "decayed"
    assert h["healthy"] is True
    assert h["end_criteria_db"] == -40.0
    assert h["excite_timesteps"] == 5000
    assert h["excitation_covered"] is True
    assert h["timesteps_used_frac"] == round(41000 / 60000, 3)


def test_parse_ringing_run():
    # Timesteps exhausted above criteria, flat tail — honest high-Q physics.
    h = parse_engine_log(
        _log([(15000, 4e-17, 0.0), (30000, 5e-18, -9.0),
              (45000, 2.6e-18, -11.8), (60000, 2.5e-18, -12.0)]),
        end_criteria=1e-4)
    assert h["verdict"] == "ringing"
    assert h["healthy"] is True
    assert h["reached_end_criteria"] is False
    assert h["tail_slope_db"] <= 0.5


def test_parse_rising_run_flags_indeterminate():
    # Late-time energy growth is a FLAG, not a conviction: the validated
    # crop-cavity known answer rises +13 dB post-excitation while its poles
    # stay within 1% and S11 within +1.1 dB (marginal MUR on a resonant
    # structure). healthy=None → the caller's passivity check decides.
    h = parse_engine_log(
        _log([(15000, 4e-17, -30.0), (30000, 4e-16, -20.0),
              (45000, 4e-14, -0.2), (60000, 4e-12, 0.0)]),
        end_criteria=1e-4)
    assert h["verdict"] == "rising"
    assert h["healthy"] is None
    assert h["tail_slope_db"] > 0.5


def test_parse_under_integrated_run_is_loud():
    # The measured first-SR-288-run failure: dt collapsed, the 1.15 ns Gaussian
    # excitation ate 54k of 60k timesteps — clean exit, S-params = source
    # tail. The engine's own ≥3× rule becomes a first-class verdict.
    h = parse_engine_log(
        _log([(30000, 4e-16, -1.0), (60000, 1.26e-14, -4.08)],
             excite_ts=54241),
        end_criteria=1e-4)
    assert h["excite_timesteps"] == 54241
    assert h["excitation_covered"] is False
    assert h["verdict"] == "under_integrated"
    assert h["healthy"] is False


def test_parse_no_samples_is_honest():
    h = parse_engine_log("Create FDTD engine\nnothing useful here")
    # SR-1613: the conducting-sheet fallback count rides on every parse, zeros
    # included — "no fallback" is evidence, not an absence.
    # SR-2191: likewise `aborted` — the engine's ABORT-file stop is named on
    # every parse, so a run that never printed a sample still says whether
    # it was stopped on purpose.
    assert h == {"parsed": False, "n_samples": 0, "verdict": "no_samples",
                 "aborted": False,
                 "excite_timesteps": None, "dropped_primitives": [],
                 "conductor_fallback": {
                     "lines": 0, "primitives": 0, "primitive_ids": [],
                     "dimensions": [], "zero_param_lines": 0,
                     "param_error_lines": 0, "fell_back": False},
                 "healthy": None}


def test_dropped_primitives_are_reported_on_an_otherwise_clean_run():
    """Issue SR-583: openEMS says once, during setup, that it discarded geometry
    — then runs to a textbook-clean decay without it. The SR-583 patch control
    lost its entire radiator this way and still returned a smooth pattern with
    a believable front-to-back, so the verdict alone cannot be trusted to mean
    'the thing I built was simulated'."""
    warn = ("Warning: Unused primitive (type: Box) detected in property: patch!\n"
            "Warning: Unused primitive (type: Polygon) detected in property: ant!")
    h = parse_engine_log(
        warn + "\n" + _log([(5000, 4e-17, 0.0), (41000, 3.9e-21, -40.1)]),
        end_criteria=1e-4)
    assert h["dropped_primitives"] == ["ant (Polygon)", "patch (Box)"]
    # Reported, not gated — an exported board can drop a primitive benignly,
    # so `healthy` stays the energy verdict and callers who know it is fatal
    # (the antenna controls) gate on the list themselves.
    assert h["verdict"] == "decayed" and h["healthy"] is True

    clean = parse_engine_log(_log([(41000, 3.9e-21, -40.1)]))
    assert clean["dropped_primitives"] == []


def test_parse_single_sample_run():
    # A run so short only one progress line printed — tail is that sample.
    h = parse_engine_log(_log([(48300, 3e-21, -41.0)]), end_criteria=1e-4)
    assert h["parsed"] and h["verdict"] == "decayed" and h["healthy"]


# ---------------------------------------------------------------------------
# Issue SR-871 — insufficient evidence must read indeterminate, never condemn.
# The progress lines the verdict used to be graded on are printed on a
# WALL-CLOCK cadence, so how many of them a run emits (and where the last one
# lands) is a function of machine load, not of the physics.
# ---------------------------------------------------------------------------

# The real engine log from the 2026-08-05 nightly run that flipped this tier
# red (run 30998026377), copied verbatim off the box. One progress sample at
# timestep 31360 — below 3x the 11261-timestep excitation — while the engine
# itself states, twice, that the run covered 60000 timesteps = 5.33x.
# Written as adjacent literals rather than a triple-quoted block so the lint
# ratchet does not see the engine's own long lines and trailing spaces as new
# findings. The bytes are unchanged — including the trailing space on three
# lines, which is what the engine really prints.
_NIGHTLY_871_LOG = (
    "Create FDTD operator (compressed SSE + multi-threading)\n"
    "FDTD simulation size: 66x59x8 --> 31152.00 FDTD cells \n"
    "FDTD timestep is: 0.00 s; Nyquist rate: 982 timesteps @4002805678.00 Hz\n"
    "Excitation signal length is: 11261 timesteps (0.00s)\n"
    "Max. number of timesteps: 60000 ( --> 5.33 * Excitation signal length)\n"
    "Create FDTD engine (compressed SSE + multi-threading)\n"
    "Running FDTD engine... this may take a while... grab a cup of coffee?!?\n"
    "[@        4s] Timestep:        31360 || Speed:  242.4 MC/s "
    "(1.285e-04 s/TS) || Energy: ~1.06e-13 (- 0.00dB)\n"
    "RunFDTD: Warning: Max. number of timesteps was reached before "
    "the end-criteria of -40dB was reached... \n"
    "\tYou may want to choose a higher number of max. timesteps... \n"
    "Time for 60000 iterations with 31152.00 cells : 7.86 sec\n"
    "Speed: 237.75 MCells/s\n"
)


def test_871_short_run_is_not_condemned_on_a_sampling_artifact():
    """The regression: one printed sample, run demonstrably complete.

    ``last_timestep`` (31360) is a *lower bound* on the integration length —
    the engine's own end-of-run count (60000) is the fact. Grading the >=3x
    rule on the sample condemned a run the engine had just certified at 5.33x.
    """
    h = parse_engine_log(_NIGHTLY_871_LOG, end_criteria=1e-4,
                         nr_timesteps=60000)
    assert h["parsed"] and h["n_samples"] == 1
    assert h["last_timestep"] == 31360          # the sampled lower bound
    assert h["run_timesteps"] == 60000          # what actually ran
    assert h["excitation_covered"] is True, h
    assert h["healthy"] is not False, h         # the assertion that flipped
    # One point is not a slope: report "unmeasured", not a flat 0.0 dB tail.
    assert h["tail_slope_db"] is None
    assert h["verdict"] == "undersampled" and h["healthy"] is None


def test_871_load_cannot_change_the_verdict():
    """Same run, same physics, two sampling cadences: identical verdict.

    A busier box prints more progress lines (measured: 5 samples at load ~27,
    1 sample at load ~0 for this same cavity). That must not be an input to
    the health verdict.
    """
    dense = _NIGHTLY_871_LOG.replace(
        "[@        4s] Timestep:        31360",
        "[@        2s] Timestep:        15000 || Speed: 242.4 MC/s "
        "(1.285e-04 s/TS) || Energy: ~1.06e-13 (- 0.00dB)\n"
        "[@        4s] Timestep:        47530")
    h_sparse = parse_engine_log(_NIGHTLY_871_LOG, end_criteria=1e-4)
    h_dense = parse_engine_log(dense, end_criteria=1e-4)
    assert h_dense["n_samples"] == 2 and h_sparse["n_samples"] == 1
    assert h_dense["excitation_covered"] is h_sparse["excitation_covered"] is True
    assert h_dense["healthy"] is not False and h_sparse["healthy"] is not False


def test_871_genuine_under_integration_still_condemns():
    """The detector must still be able to FAIL.

    SR-288's measured failure — dt collapsed, the excitation ate 54241 of the
    48300 timesteps that ran — is now graded against the authoritative count
    and is still a hard discard. The sampled bound is IRRELEVANT here: even a
    sample sitting at the very end cannot rescue it.
    """
    h = parse_engine_log(
        _log([(30000, 4e-16, -1.0), (48300, 1.26e-14, -4.08)],
             excite_ts=54241), end_criteria=1e-4)
    assert h["run_timesteps"] == 48300
    assert h["excitation_covered"] is False, h
    assert h["verdict"] == "under_integrated"
    assert h["healthy"] is False, h


def test_871_unprovable_coverage_is_indeterminate_not_condemned():
    """A truncated log — engine killed, no completion line — can prove
    neither direction, so it gets None, not a conviction."""
    truncated = "\n".join(
        line for line in _NIGHTLY_871_LOG.splitlines()
        if "Time for" not in line and "was reached" not in line)
    h = parse_engine_log(truncated, end_criteria=1e-4)
    assert h["run_timesteps"] is None
    assert h["excitation_covered"] is None, h
    assert h["verdict"] == "coverage_unknown"
    assert h["healthy"] is None, h


def test_871_indeterminate_health_is_not_condemned_but_not_trusted():
    """`healthy: None` is a flag, not a condemnation: the engine still does not
    call the run broken (SR-871). But since #284 ``trusted`` follows the gate
    rule, and a run that used its whole budget with one progress sample
    measured nothing about its tail — so it is not trusted either, and the
    reason says it is missing evidence, not a fault."""
    from kicad_mcp.openems.sparams import health_verdict
    h = parse_engine_log(_NIGHTLY_871_LOG, end_criteria=1e-4)
    assert h["healthy"] is None
    passive = health_verdict({"engine_health": h, "s_db": {"S11": [-0.4, 0.3]}})
    assert passive["trusted"] is False and passive["passive"] is True, passive
    assert any("nothing was measured about the energy tail" in r
               for r in passive["reasons"]), passive["reasons"]
    hot = health_verdict({"engine_health": h, "s_db": {"S11": [-0.4, 31.0]}})
    assert hot["trusted"] is False and hot["reasons"]
