"""#510 — Freerouting 2.6.0 optimises a board the autorouter left incomplete.

2.5.0 skipped the optimiser on such a board; 2.6.0 runs it, and on the bga100
DSN capped at one autorouter pass its first optimiser pass alone took 783 s
(2.5.0: the whole job in 63 s). So on 2.6+ a run with a pass cap or a deadline
gets ``--router.optimizer.timeout``. ``router.optimizer.timeout`` was checked
against the jar's "Unknown settings property" control; it logs ``Optimization
stage completed with timeout`` and ``COMPLETED (optimizer stage timed out)``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.autorouter import fr_budget, fr_pass_cap
from kicad_mcp.autorouter import freerouting as fr


def _argv(version: str, **opts) -> list[str]:
    return fr.freerouting_cli_args(version, Path("b.dsn"), Path("b.ses"), Path("cfg"), opts)


def _cap(argv: list[str]) -> list[str]:
    return [a for a in argv if a.startswith("--router.optimizer.timeout=")]


@pytest.mark.parametrize(("job_timeout_s", "want"), [
    (810, "00:01:21"),     # 10 % of the job timeout
    (2280, "00:02:00"),    # clamped to OPTIMIZER_MAX_S
    (100, "00:00:30"),     # floored at OPTIMIZER_MIN_S
])
def test_260_deadline_caps_the_optimiser(job_timeout_s, want):
    assert _cap(_argv("2.6.0", job_timeout_s=job_timeout_s)) == [
        f"--router.optimizer.timeout={want}"]


def test_260_pass_cap_alone_caps_the_optimiser():
    assert _cap(_argv("2.6.0", passes=3)) == ["--router.optimizer.timeout=00:02:00"]


def test_260_uncapped_run_keeps_the_jar_default():
    assert _cap(_argv("2.6.0")) == []


def test_explicit_cap_wins_and_zero_switches_it_off():
    assert _cap(_argv("2.6.0", passes=3, optimizer_timeout_s=45)) == [
        "--router.optimizer.timeout=00:00:45"]
    assert _cap(_argv("2.6.0", passes=3, job_timeout_s=600, optimizer_timeout_s=0)) == []


@pytest.mark.parametrize("version", ["2.5.0", "2.4.1", "2.2.4", "unknown"])
def test_older_jars_get_no_optimiser_cap(version):
    assert _cap(_argv(version, passes=3, job_timeout_s=600)) == []


def test_260_keeps_the_load_bearing_flags():
    a = _argv("2.6.0", threads=1, passes=1, neck_width_um=127, job_timeout_s=600)
    for flag in ("-host", "-mt", "--router.optimizer.max_threads=1",
                 "--router.automatic_neckdown=false", "--router.neck_width_um=127",
                 "--router.fanout.fallback_to_board_vias=false",
                 "--router.autorouter.max_passes=1", "--router.job_timeout=00:10:00",
                 "--router.optimizer.timeout=00:01:00"):
        assert flag in a, flag


# Real 2.6.0 lines (bga100, max_passes=1, optimizer timeout 30 s, 2026-12-22).
_OPT_CAPPED = (
    "2026-12-22 00:42:06.921 INFO   [0E90AC\\65A042] Optimization stage completed with "
    "timeout:. Baseline router score: 763.24\n"
    "2026-12-22 00:42:06.937 INFO   [0E90AC\\65A042] Job '0E90AC\\65A042' finished with "
    "state: COMPLETED (optimizer stage timed out) (elapsed: 1 minute 16.79 seconds)\n")
_JOB_STOPPED = ("2026-11-15 07:48:26.635 INFO   [3F1049\\A14A6E] Job '3F1049\\A14A6E' "
                "finished with state: TIMED_OUT (elapsed: 45.39 seconds)\n")


def test_an_optimiser_cap_is_not_a_self_stop():
    assert fr_budget.self_stopped(_OPT_CAPPED, 600) is False
    assert fr_budget.self_stopped(_JOB_STOPPED, 45) is True


def test_the_cap_does_not_split_the_pass_cap_memo(tmp_path):
    dsn = tmp_path / "b.dsn"
    dsn.write_text('(pcb "b.dsn"\n)\n')
    assert fr_pass_cap.job_key(dsn, "2.6.0", {"threads": 1}) == fr_pass_cap.job_key(
        dsn, "2.6.0", {"threads": 1, "optimizer_timeout_s": 45})
