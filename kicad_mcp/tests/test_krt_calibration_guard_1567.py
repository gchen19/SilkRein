"""SR-1567 — the calibration guard itself: skip off-calibration, FAIL when required.

The defect it exists for: a gate written as

    expected = set() if krt_ver >= (0, 22) else {"IO0", …}

has TWO measured points (0.18.2, 0.22.0) but an `else` that claims every older
version too. A box resolving 0.15.11 — the SR-1315 worktree fallback to
`~/.local/opt` — then asserts the 0.18.2 answer against a 0.15.11 route and the
mismatch is reported as a branch regression. That is what SR-1567 was filed on,
and the same shape cost a session on PR SR-1431.
"""
from __future__ import annotations

import pytest

from tests.util.krt_calibration import krt_version_calibrated


class _Backend:
    def __init__(self, version):
        self.version = version


@pytest.fixture(autouse=True)
def krt_required_unset(monkeypatch):
    """SR-1695 — these cases are about what the guard does when NOBODY required
    KRT, and ``KICAD_MCP_KRT_REQUIRED=1`` turns every skip below into a failure.
    Nightly's ``regression`` lane exports it (by design: a KRT gate must not read
    green by skipping there), so the two skip-expecting tests failed every night
    while passing on every developer box. A test about an environment has to own
    that environment; the required-case sets the var back for itself."""
    monkeypatch.delenv("KICAD_MCP_KRT_REQUIRED", raising=False)


def _patch(monkeypatch, version, *, pin=None):
    from kicad_mcp.autorouter import routability as R
    monkeypatch.setattr(R, "KiCadRoutingToolsBackend", lambda *a, **k: _Backend(version))
    monkeypatch.setattr(R, "krt_pin_status", lambda *a, **k: pin or {
        "pinned_version": "0.22.0", "resolved_version": version,
        "reason": "discovery fell back to ~/.local/opt", "remedy": "git submodule update --init",
    })


MEASURED = {(0, 18), (0, 22)}


@pytest.mark.parametrize("version", ["0.18.2", "0.22.0", "0.22.1"])
def test_a_calibrated_version_is_returned(monkeypatch, version):
    """0.22.1 still counts as the 0.22 point — match is on two components."""
    _patch(monkeypatch, version)
    got = krt_version_calibrated(MEASURED, what="x")
    assert got[:2] in MEASURED


def test_an_uncalibrated_version_skips_rather_than_asserting(monkeypatch):
    _patch(monkeypatch, "0.15.11")
    with pytest.raises(pytest.skip.Exception) as exc:
        krt_version_calibrated(MEASURED, what="the residual")
    msg = str(exc.value)
    assert "0.15.11" in msg and "outside the measured calibration" in msg
    assert "the residual" in msg, "the message must name WHICH expectation"


def test_the_skip_message_names_pinned_resolved_and_the_remedy(monkeypatch):
    """A skip nobody can act on is only marginally better than a wrong pass."""
    _patch(monkeypatch, "0.15.11")
    with pytest.raises(pytest.skip.Exception) as exc:
        krt_version_calibrated(MEASURED, what="x")
    msg = str(exc.value)
    assert "pinned=0.22.0" in msg and "resolved=0.15.11" in msg
    assert "git submodule update --init" in msg


def test_krt_required_turns_the_skip_into_a_failure(monkeypatch):
    """🚨 KICAD_MCP_KRT_REQUIRED=1 exists so KRT gates cannot read green by
    skipping (nightly's `regression` sets it). A silently mis-calibrated gate is
    worse than a red, so off-calibration must FAIL there."""
    monkeypatch.setenv("KICAD_MCP_KRT_REQUIRED", "1")
    _patch(monkeypatch, "0.15.11")
    # `pytest.fail` raises Failed, which derives from BaseException — not
    # Exception — so `pytest.raises(Exception)` would sail straight past it.
    with pytest.raises(pytest.fail.Exception) as exc:
        krt_version_calibrated(MEASURED, what="x")
    assert not isinstance(exc.value, pytest.skip.Exception), "must not skip when required"
    assert "0.15.11" in str(exc.value)


def test_required_does_not_fail_a_calibrated_version(monkeypatch):
    """The control: the guard must not fire merely because the var is set."""
    monkeypatch.setenv("KICAD_MCP_KRT_REQUIRED", "1")
    _patch(monkeypatch, "0.22.0")
    assert krt_version_calibrated(MEASURED, what="x")[:2] == (0, 22)
