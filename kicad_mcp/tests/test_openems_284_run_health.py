"""#284 — the run-health gaps #257's audit left: recorded verdicts re-graded,
the tuner fitting on what the gate grades, the two passivity ceilings named.

No solver: every result here is synthetic.
"""
from __future__ import annotations

import pytest
from silkroute.em.openems import run_health

from kicad_mcp.openems import antenna_gate as ag
from kicad_mcp.openems.antenna_gate import (
    check_antenna_verdicts,
    write_verdict_sidecar,
)
from kicad_mcp.openems.ifa_tune import _refuse_to_fit_on
from tests.test_antenna_gate import F0, _fake_pcb, _report

DECAYED = {"parsed": True, "verdict": "decayed", "healthy": True,
           "tail_slope_db": -11.5, "ended_at_peak": False}
WOBBLE = {**DECAYED, "verdict": "rising", "healthy": None, "tail_slope_db": 2.99}
DIVERGED = {**WOBBLE, "tail_slope_db": 30.0}
UNDERSAMPLED = {"parsed": True, "verdict": "undersampled", "healthy": None,
                "tail_slope_db": None, "last_timestep": 31360}
#: A compact record from before #283: ``rising`` with no slope kept.
RISING_NO_SLOPE = {"parsed": True, "verdict": "rising", "healthy": None}


def _status(tmp_path, engine_health):
    pcb = _fake_pcb(tmp_path)
    rec = _report(pcb, passed=True)
    if engine_health is not None:
        rec["engine_health"] = engine_health
    write_verdict_sidecar(pcb, rec)
    row = check_antenna_verdicts(pcb, [{"ref": "E1", "f0_hz": F0}])["antennas"][0]
    return row["status"], row["detail"]


@pytest.mark.parametrize(("health", "status"), [
    (DECAYED, "passed"),
    (WOBBLE, "passed"),            # a benign +3 dB tail is graded, as in the gate
    (None, "passed"),              # nothing recorded to re-grade
    (DIVERGED, "stale"),
    (UNDERSAMPLED, "stale"),
    (RISING_NO_SLOPE, "stale"),
    ({"parsed": False, "verdict": "no_samples"}, "stale"),
])
def test_a_recorded_pass_is_regraded_on_todays_run_health_rule(
        tmp_path, health, status):
    got, detail = _status(tmp_path, health)
    assert got == status, detail
    if status == "stale":
        assert "run-health rule" in detail and "re-run the gate" in detail


def test_a_rising_record_without_its_slope_names_the_missing_slope(tmp_path):
    _, detail = _status(tmp_path, RISING_NO_SLOPE)
    assert "tail_slope_db" in detail


def _run(engine_health):
    run = {"resonance": {"passive_ok": True, "s11_max_db": -0.2}}
    if engine_health is not None:
        run["engine_health"] = engine_health
    return run


def test_the_tuner_fits_on_a_tail_the_gate_would_grade():
    """#284 item 6: ``rising`` was refused on the word; the gate grades a
    tail under the 18 dB line, so the tuner now fits on it."""
    assert _refuse_to_fit_on(_run(WOBBLE), arm_used=30.0) is None
    assert _refuse_to_fit_on(_run(DECAYED), arm_used=30.0) is None


@pytest.mark.parametrize("health", [DIVERGED, UNDERSAMPLED,
                                    {"parsed": True, "verdict": "under_integrated",
                                     "healthy": False, "tail_slope_db": 0.0}])
def test_the_tuner_refuses_what_the_gate_refuses(health):
    why = _refuse_to_fit_on(_run(health), arm_used=30.0)
    assert why and repr(health["verdict"]) in why and "arm_mm=30.0" in why
    assert run_health.engine_misses(health, refuse_no_evidence=True)[0] in why


def test_a_run_with_no_engine_record_is_left_to_the_gate():
    assert _refuse_to_fit_on(_run(None), arm_used=30.0) is None
    # a cost-only record (no log reading) is not an engine verdict either
    assert _refuse_to_fit_on(_run({"engine_s": 57.8}), arm_used=30.0) is None
    # an unparsed log reading is: no evidence, refused like the gate does
    assert _refuse_to_fit_on(_run({"parsed": False, "verdict": "no_samples"}),
                             arm_used=30.0)


def test_the_two_passivity_ceilings_are_named_and_ordered():
    """#284 item 2: one ceiling per quantity, both in ``run_health``."""
    assert run_health.ONE_PORT_PASSIVITY_MAX_DB == 0.1
    assert run_health.PASSIVITY_MAX_DB == 0.5
    assert run_health.ONE_PORT_PASSIVITY_MAX_DB < run_health.PASSIVITY_MAX_DB
    assert ag.ONE_PORT_PASSIVITY_MAX_DB is run_health.ONE_PORT_PASSIVITY_MAX_DB
