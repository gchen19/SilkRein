"""SR-1567 — refuse to assert a KRT-version-calibrated expectation on an
UNCALIBRATED version.

KRT gates are version-dependent by design (SR-1143, restated by SR-1450), so the
honest ones branch on the resolved version:

    expected = set() if krt_ver >= (0, 22) else {"IO0", "IO1", "IO2", "IO3"}

That is a **two-point** calibration — 0.18.2 and 0.22.0 are the versions anyone
actually measured. The ``else`` arm, though, catches *every* version below 0.22,
so on a box resolving 0.15.11 the gate asserts the 0.18.2 answer against a
0.15.11 route and reports the mismatch as a branch failure. SR-1567 is that:
0.15.11 re-introduces a ``+3V3`` residual SR-1050 had already removed, and the
test blamed the PR.

A git worktree is the common way to land there — it does not populate
submodules, so discovery falls back to ``~/.local/opt/KiCadRoutingTools``
(SR-1315). Measured in a worktree on 2026-09-12: ``resolved_version 0.15.11``,
``matches False``, while the repo pins 0.22.0.

So: outside the measured set, say so instead of asserting.

* Normally that is a **skip** naming pinned vs resolved and the remedy — the box
  simply cannot answer this question.
* Under ``KICAD_MCP_KRT_REQUIRED=1`` it is a **failure**. That variable exists
  precisely so KRT gates cannot read green by skipping (nightly's `regression`
  lane sets it), and a silently mis-calibrated gate is worse than a red.
"""
from __future__ import annotations

import os

import pytest


def krt_version_calibrated(measured: set[tuple[int, ...]], *, what: str) -> tuple[int, ...]:
    """Return the resolved KRT version, or skip/fail if nobody measured it.

    ``measured`` holds the version tuples the caller's expectations were taken
    from, truncated to the precision that matters — e.g. ``{(0, 18), (0, 22)}``.
    The resolved version is matched on its first two components, so 0.22.1 still
    counts as the 0.22 calibration point while 0.15.11 matches neither.
    """
    from kicad_mcp.autorouter.routability import (
        KiCadRoutingToolsBackend,
        _version_tuple,
        krt_pin_status,
    )
    version = _version_tuple(KiCadRoutingToolsBackend().version)
    if version[:2] in {m[:2] for m in measured}:
        return version

    status = krt_pin_status()
    points = ", ".join(".".join(str(p) for p in sorted(m)) for m in sorted(measured))
    message = (
        f"{what}: KRT {'.'.join(str(p) for p in version)} is outside the measured "
        f"calibration ({points}), so this expectation cannot be asserted here. "
        f"pinned={status.get('pinned_version')} resolved={status.get('resolved_version')}"
        + (f" — {status['reason']}" if status.get("reason") else "")
        + (f" REMEDY: {status['remedy']}" if status.get("remedy") else "")
    )
    if os.environ.get("KICAD_MCP_KRT_REQUIRED") == "1":
        pytest.fail(message)
    pytest.skip(message)
    raise AssertionError("unreachable")  # pragma: no cover
