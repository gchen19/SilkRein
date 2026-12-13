"""Probe an interpreter for the ``pcbnew`` SWIG module, honestly (SR-2780).

``import pcbnew`` loads a large shared library; on a loaded box (load
average 140 was measured) it can take far longer than the 5 s the probe
used to allow. A timed-out probe was reported exactly like a missing
module, so ``find_kicad_python`` raised "Could not locate a Python with the
pcbnew SWIG module" on a box that has KiCad.

This module keeps the two outcomes apart:

* :func:`probe_pcbnew` returns ``"ok"``, ``"missing"`` or ``"timeout"``;
  a timeout is retried once with a longer budget before being reported.
* :class:`PcbnewProbeTimeout` is what ``find_kicad_python`` raises when no
  candidate qualified but at least one only timed out. It subclasses both
  ``TimeoutError`` (what happened) and ``FileNotFoundError`` (the type
  callers already catch to skip / degrade), so no existing ``except`` stops
  catching it.

The probe budget is ``$KICAD_PCBNEW_PROBE_TIMEOUT_S`` (default 30 s); a
successful probe is cached per process, since the answer does not change.
"""
from __future__ import annotations

import os
import subprocess

PROBE_TIMEOUT_ENV = "KICAD_PCBNEW_PROBE_TIMEOUT_S"
DEFAULT_PROBE_TIMEOUT_S = 30.0
# The retry after a timeout gets this multiple of the first budget.
RETRY_FACTOR = 3.0

_PROBE_CODE = "import pcbnew; print(pcbnew.GetBuildVersion())"

# interpreter path -> "ok"; only successes are cached (a miss or a timeout
# may be transient, a working pcbnew does not stop working mid-process).
_OK_CACHE: dict[str, str] = {}


class PcbnewProbeTimeout(TimeoutError, FileNotFoundError):
    """No pcbnew-capable Python was confirmed because a probe TIMED OUT.

    Not evidence that KiCad is absent — the box was too slow to answer.
    """


def probe_timeout_s() -> float:
    """First-attempt probe budget in seconds (env-configurable)."""
    raw = os.environ.get(PROBE_TIMEOUT_ENV, "").strip()
    if not raw:
        return DEFAULT_PROBE_TIMEOUT_S
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_PROBE_TIMEOUT_S
    return val if val > 0 else DEFAULT_PROBE_TIMEOUT_S


def _probe_once(py: str, timeout: float) -> str:
    try:
        r = subprocess.run(
            [py, "-c", _PROBE_CODE],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    except Exception:
        return "missing"
    return "ok" if r.returncode == 0 else "missing"


def probe_pcbnew(py: str) -> str:
    """Return ``"ok"`` | ``"missing"`` | ``"timeout"`` for interpreter *py*.

    A first timeout is retried once with ``RETRY_FACTOR`` times the budget;
    ``"timeout"`` means both attempts ran out of time.
    """
    if _OK_CACHE.get(py) == "ok":
        return "ok"
    budget = probe_timeout_s()
    verdict = _probe_once(py, budget)
    if verdict == "timeout":
        verdict = _probe_once(py, budget * RETRY_FACTOR)
    if verdict == "ok":
        _OK_CACHE[py] = "ok"
    return verdict


def timeout_error(timed_out: list[str]) -> PcbnewProbeTimeout:
    """The exception for "nothing qualified, and these candidates timed out"."""
    budget = probe_timeout_s()
    return PcbnewProbeTimeout(
        "Timed out probing for the pcbnew SWIG module (KiCad may well be "
        f"installed; the box was too slow to answer): {', '.join(timed_out)} "
        f"did not finish `import pcbnew` within {budget:g} s, nor within "
        f"{budget * RETRY_FACTOR:g} s on retry. Set KICAD_BUNDLED_PYTHON to "
        f"skip probing, or raise ${PROBE_TIMEOUT_ENV}."
    )
