"""Freerouting's wall-clock budget (SR-2569).

Measured on the 0.5 mm UFBGA-81 board (SR-2549): ``autoroute(timeout_s=600)``
took **1203 s and returned no board**. Freerouting was cycling between two
boards at 57-59 unrouted, so the only exit was our kill at ``timeout_s`` —
and Freerouting writes its ``.ses`` only when its job ends, so the kill threw
away seven passes of copper. Then the margin-0 fallback (written for a hang,
SR-2089) ran the same job again for another full ``timeout_s``.

Two rules live here, kept out of the backend and the orchestrator:

* **Freerouting stops itself before we kill it.** :func:`self_stop_s` is the
  ``router.job_timeout`` the jar is handed — the budget less a reserve
  (:data:`SELF_STOP_SHARE` of it, clamped to
  ``[SELF_STOP_MIN_RESERVE_S, SELF_STOP_MAX_RESERVE_S]``) for the jar to wind
  down and write the SES of the board it has. A job that hits that limit ends
  ``TIMED_OUT`` and Freerouting's CLI still writes its output, so the caller
  gets a **partial** board (``timed_out`` / ``partial`` on the result), graded
  by KiCad's DRC like any other. Our kill at ``timeout_s`` stays as the
  backstop.
* **The budget is the whole call's.** :func:`retry_budget` gives the margin-0
  retry only what is left of ``timeout_s`` — and nothing after a run that
  timed out while completing passes (it was working, not hung: the same job
  again is the same answer, twice the wall).
"""
from __future__ import annotations

import re
from typing import Any

#: Share of ``timeout_s`` held back between Freerouting's own job timeout and
#: our kill, for the jar to stop its pass and write the SES.
SELF_STOP_SHARE = 0.1
SELF_STOP_MIN_RESERVE_S = 15.0
SELF_STOP_MAX_RESERVE_S = 120.0
#: The oldest jar whose CLI honours ``--router.job_timeout`` and still writes
#: its SES when the limit ends the job. Measured SR-2569 on the UFBGA-81 DSN
#: under the headless ``freerouting.json``: 2.5.0 with a 45 s limit stopped
#: mid-pass at 45.4 s (``finished with state: TIMED_OUT``, exit 0, SES
#: written); 2.4.1 with 30 s stopped at 30.4 s (it logs ``Auto-routing stage
#: completed with timeout`` and then ``state: COMPLETED``). 2.2.4 is untried.
#: ⚠ With a GUI-enabled ``freerouting.json`` 2.5.0 IGNORED the limit (still
#: routing at 225 s of a 60 s one) — the headless config is load-bearing.
SELF_STOP_MIN_VERSION = (2, 4)
#: A margin-0 retry is not started with less of the budget left than this.
RETRY_MIN_S = 30.0

#: 2.5.0 says "Auto-routing pass #3 on board 'x' was completed in 98.66
#: seconds with score 286.48 (57 unrouted and 8 violations)"; 2.2.4 says
#: "Auto-router pass #1 ... completed in 0.20 seconds with the score of 765.17
#: (150 unrouted)".
PASS_RE = re.compile(
    r"Auto-rout(?:er|ing) pass #?(\d+)\b.*?completed in ([\d.]+) seconds"
    r"(?:.*?score(?: of)? ([\d.]+))?(?:\s*\((\d+) unrouted)?")


_SELF_STOP_RE = re.compile(
    r"finished with state:\s*TIMED_OUT|(?:Auto-routing|optimi[sz]\w*) stage completed with timeout",
    re.IGNORECASE)
#: #510: 2.6.0's state line when only ``router.optimizer.timeout`` ended a stage.
_OPTIMIZER_CAPPED_RE = re.compile(
    r"finished with state:\s*COMPLETED \(optimi[sz]er stage timed out\)", re.IGNORECASE)


def self_stop_s(timeout_s: float, version: tuple[int, ...]) -> int | None:
    """The ``router.job_timeout`` (whole seconds) for a jar of ``version``
    under a ``timeout_s`` budget; ``None`` when the jar cannot self-stop or the
    budget is too short to hold a reserve."""
    if not version or tuple(version[:2]) < SELF_STOP_MIN_VERSION:
        return None
    reserve = min(max(SELF_STOP_SHARE * timeout_s, SELF_STOP_MIN_RESERVE_S),
                  SELF_STOP_MAX_RESERVE_S)
    stop = int(timeout_s - reserve)
    return stop if stop >= 1 else None


def _timespan(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def job_timeout_arg(seconds: int) -> str:
    """``--router.job_timeout=HH:MM:SS`` — Freerouting's timespan format."""
    return f"--router.job_timeout={_timespan(seconds)}"


#: #510 — Freerouting 2.6.0 runs its optimiser (the clean-up stage) on a board
#: the autorouter left incomplete; 2.5.0 skipped it there. On the bga100 DSN,
#: capped at one autorouter pass (19 unrouted), 2.5.0 ended in 63 s and 2.6.0's
#: first optimiser pass alone took 783 s, so a pass-capped run (the SR-2700
#: memo) was no shorter than an uncapped one. A run with a pass cap or a
#: deadline therefore caps the optimiser's time (``router.optimizer.timeout``):
#: OPTIMIZER_SHARE of the job timeout, clamped to [MIN, MAX] seconds; MAX when
#: only the passes are capped. On a finished board 2.6.0's optimiser took
#: 15 s (afe4ch, rs485_node), inside the floor. When the cap ends the stage
#: Freerouting restores its best board and logs ``COMPLETED (optimizer stage
#: timed out)``: the job finished, it is not a self-stop.
OPTIMIZER_CAP_MIN_VERSION = (2, 6)
OPTIMIZER_SHARE = 0.1
OPTIMIZER_MIN_S = 30
OPTIMIZER_MAX_S = 120


def optimizer_cap_s(options: dict) -> int | None:
    """Seconds for ``router.optimizer.timeout``, or ``None`` for the jar's
    default (no cap). ``options["optimizer_timeout_s"]`` wins; 0 / False
    switches the cap off."""
    explicit = options.get("optimizer_timeout_s")
    if explicit is not None:
        return int(explicit) if explicit else None
    if stop := options.get("job_timeout_s"):
        return int(min(max(OPTIMIZER_SHARE * stop, OPTIMIZER_MIN_S), OPTIMIZER_MAX_S))
    return OPTIMIZER_MAX_S if options.get("passes") is not None else None


def optimizer_cap_args(version: tuple[int, ...], options: dict) -> list[str]:
    """``--router.optimizer.timeout=HH:MM:SS`` for a 2.6+ jar on a capped run."""
    if tuple(version[:2]) < OPTIMIZER_CAP_MIN_VERSION:
        return []
    cap = optimizer_cap_s(options)
    return [] if cap is None else [f"--router.optimizer.timeout={_timespan(cap)}"]


def passes_from_log(log: str) -> list[dict[str, Any]]:
    """Every completed auto-router pass in ``log``: ``{pass, seconds, score,
    unrouted}`` (``score`` / ``unrouted`` ``None`` when the line lacks them)."""
    return [{"pass": int(m.group(1)), "seconds": float(m.group(2)),
             "score": float(m.group(3)) if m.group(3) else None,
             "unrouted": int(m.group(4)) if m.group(4) else None}
            for m in PASS_RE.finditer(log or "")]


def timeout_stats(log: str, *, timeout_s: float, elapsed_s: float,
                  stop_s: int | None, killed: bool, produced: bool) -> dict[str, Any]:
    """The budget record a timed-out run carries in its ``stats``."""
    passes = passes_from_log(log)
    return {
        "timed_out": True, "partial": bool(produced), "killed": bool(killed),
        "budget_s": timeout_s, "self_stop_s": stop_s, "elapsed_s": elapsed_s,
        "completed_passes": len(passes),
        "last_pass": passes[-1] if passes else None,
    }


def self_stopped(log: str, stop_s: int | None) -> bool:
    """Did Freerouting end its job on our ``job_timeout`` (rather than finish)?

    2.5.0 logs ``finished with state: TIMED_OUT``; 2.4.1 logs ``Auto-routing
    stage completed with timeout`` and then ``COMPLETED``. Both exit 0, so the
    exit code says nothing; a fanout-stage timeout (the job carries on) does
    not count."""
    if stop_s is None or _OPTIMIZER_CAPPED_RE.search(log or ""):   # #510
        return False
    return bool(_SELF_STOP_RE.search(log or ""))


def retry_budget(timeout_s: float, spent_s: float, stats: dict | None) -> tuple[float | None, str]:
    """``(seconds, why)`` for the margin-0 retry: ``seconds`` is ``None`` when
    it must not run."""
    stats = stats or {}
    if stats.get("timed_out") and stats.get("completed_passes"):
        return None, (f"no margin-0 retry: the run timed out after "
                      f"{stats['completed_passes']} completed pass(es) — it was "
                      f"routing, not hung, and the {timeout_s:g}s budget is spent")
    left = round(timeout_s - spent_s, 1)
    if left < RETRY_MIN_S:
        return None, (f"no margin-0 retry: {max(left, 0):g}s of the {timeout_s:g}s "
                      f"budget left (needs {RETRY_MIN_S:g}s)")
    return left, f"margin-0 retry with the {left:g}s left of the {timeout_s:g}s budget"


def stamp_budget(result: dict, stats: dict | None, timeout_s: float) -> dict:
    """Put ``budget_s`` / ``timed_out`` / ``partial`` on a route result, and a
    warning when the board is Freerouting's last word before the cut."""
    stats = stats or {}
    result["budget_s"] = timeout_s
    result["timed_out"] = bool(stats.get("timed_out"))
    result["partial"] = bool(stats.get("partial"))
    if stats.get("pass_cap"):                     # SR-2700 (fr_pass_cap)
        result["pass_cap"] = stats["pass_cap"]
    if stats.get("cycle_stop"):                   # SR-2746 (fr_api)
        result["cycle_stop"] = stats["cycle_stop"]
    if result["partial"]:
        last = stats.get("last_pass") or {}
        result.setdefault("warnings", []).append(
            f"Freerouting did not finish inside its {timeout_s:g}s budget: this is a "
            f"PARTIAL board (the best it had after {stats.get('completed_passes', 0)} "
            f"pass(es)" + (f", {last['unrouted']} unrouted at the last" if
                           last.get("unrouted") is not None else "")
            + "), graded as it stands.")
    return result
