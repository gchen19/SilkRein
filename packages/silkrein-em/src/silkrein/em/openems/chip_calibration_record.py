"""What a chip-antenna calibration keeps of a solve (SR-2223, #429).

:func:`solve_summary` is the compact view of one ``simulate_chip_antenna``
result that the calibration's ``history`` rows and the ground-plane sweep
rows carry. :func:`measured_record` is the calibration's ``measured`` block —
the best solve, recorded in the calibration sidecar — and adds to that view
what the run-health rule (:func:`~.run_health.run_misses`) reads: the
engine's energy trace and the graded ``s11`` sweep block. Without them the
record could not be graded at all (#429: the gate read an empty record on a
solve that had run), so a reader of the record could not tell a healthy run
from a diverged one.
"""
from __future__ import annotations

__all__ = ["measured_record", "solve_summary"]

#: The solve-result keys every summary keeps.
SUMMARY_KEYS = ("params", "f_res_hz", "detuning_pct", "f_res_from", "r_at_res_ohm",
                "bw_10db_hz", "q_series", "bw_potential_10db_hz", "eta_rad",
                "eta_rad_at_res", "in_band", "setup", "matching", "unmatched",
                "raw_dip_6db", "raw_dip_3db", "port_sweep", "farfield_at", "regraded")


def solve_summary(s: dict) -> dict:
    """The compact view of one solve result ``s``."""
    return {k: s.get(k) for k in SUMMARY_KEYS}


def measured_record(s: dict) -> dict:
    """The calibration's ``measured`` record of its best solve ``s``:
    :func:`solve_summary` plus ``engine_health`` and ``s11``, so the record is
    graded by the run-health rule exactly as the solve it came from is.

    The engine's ``log_path`` is dropped: it names a directory on the machine
    that ran the solve, and the record is committed. A solve without an
    engine trace records ``engine_health: None``, which the rule refuses —
    absent evidence is not a pass."""
    engine = {k: v for k, v in (s.get("engine_health") or {}).items() if k != "log_path"}
    return {**solve_summary(s), "engine_health": engine or None, "s11": s.get("s11")}
