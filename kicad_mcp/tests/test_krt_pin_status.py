"""SR-1315 — the resolved KRT can silently not be the pinned one.

`_find_krt_dir` preferred the vendored submodule only when its rust core was
BUILT, and fell back to `~/.local/opt/KiCadRoutingTools` otherwise (no longer,
since SR-1567 item 1 — the install is now reachable only via
`KICAD_ROUTING_TOOLS_DIR`, which is the substitution these tests report). A `git
worktree` checkout does not populate submodules, so in every agent worktree on
this box that fallback fired: `autoroute(cooperative=True)` ran on v0.15.11
while the repo pins v0.18.2, and the result reports `cooperative.backend:
0.15.11` with nothing saying "that is not the KRT you pinned".

The substitution is not cosmetic. SR-1074 reproduced as 2 FAILED on the pinned
v0.18.2 and 11 passed on v0.15.11 (SR-1111) — the two versions disagree about
routing outcomes, so a verdict read off the wrong one is a DIFFERENT verdict,
not merely a weaker one.

These tests pin the reporting, not a repair: the fix is the operator's
(`.github/provision_krt.py`, or
`KICAD_ROUTING_TOOLS_DIR`), and silently redirecting to an unbuilt checkout
would only trade a wrong answer for a crash.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as R
from tests.util.rebind import rebind_everywhere


def _fake_krt(root: Path, name: str, version: str, *, built: bool) -> Path:
    d = root / name
    (d / "rust_router").mkdir(parents=True)
    (d / "VERSION").write_text(version + "\n")
    if built:
        (d / "rust_router" / "grid_router.so").write_bytes(b"")
    return d


def _provisioned(monkeypatch) -> None:
    """The fake submodule carries SilkRein's patches (#908), as a provisioned one does;
    ``test_krt_patches_908.py`` covers the one that does not."""
    from silkrein.route.autorouter import krt_patches
    monkeypatch.setattr(krt_patches, "status",
                        lambda _tree: {"state": krt_patches.APPLIED, "version": "0.18.2",
                                       "detail": ""})


# --- the mismatch is detected ----------------------------------------------

def test_an_unbuilt_submodule_is_resolved_not_substituted(tmp_path, monkeypatch):
    """The SR-1315 shape, after SR-1567 item 1: submodule present, rust core NOT
    built, an install on disk. Discovery used to land on the install silently;
    it now stays on the pin, and `available()` is what refuses (see
    ``test_krt_no_silent_fallback_1567.py``). Nothing was substituted, so the
    pin status has nothing to report."""
    _provisioned(monkeypatch)
    sub = _fake_krt(tmp_path, "submodule", "0.18.2", built=False)
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", inst)

    assert R._find_krt_dir() == sub, "discovery must NOT fall back (SR-1567)"
    st = R.krt_pin_status()
    assert st["matches"] is True
    assert st["resolved"] == str(sub)
    assert R.krt_pin_warning() is None


def test_the_warning_names_both_versions_and_the_remedy(tmp_path, monkeypatch):
    """The operator-facing string. It has to carry the substitution (which
    KRT ran) AND the fix, because it is the only thing a reader of a routing
    result will see."""
    sub = _fake_krt(tmp_path, "submodule", "0.18.2", built=False)
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    # SR-1567 item 1: the install is only ever reached by opting in explicitly.
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(inst))
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)

    warn = R.krt_pin_warning()
    assert warn is not None
    assert "0.15.11" in warn and "0.18.2" in warn
    assert str(inst) in warn and str(sub) in warn
    assert "KICAD_ROUTING_TOOLS_DIR" in warn or "submodule update" in warn


def test_an_env_override_is_reported_as_an_override(tmp_path, monkeypatch):
    """`KICAD_ROUTING_TOOLS_DIR` is the documented co-development path, so it
    is not a fault — but it IS a departure from the pin, and the reason must
    say which of the two it was so the operator knows whether to act."""
    sub = _fake_krt(tmp_path, "submodule", "0.18.2", built=True)
    other = _fake_krt(tmp_path, "elsewhere", "0.19.0", built=True)
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(other))
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)

    st = R.krt_pin_status()
    assert st["matches"] is False
    assert "KICAD_ROUTING_TOOLS_DIR" in st["reason"]
    assert "unset" in st["remedy"]


# --- and NOT reported when there is nothing to report -----------------------

def test_a_built_submodule_matches_the_pin(tmp_path, monkeypatch):
    """The control. Without it every test above would pass for a function that
    simply always says 'mismatch'."""
    _provisioned(monkeypatch)
    sub = _fake_krt(tmp_path, "submodule", "0.18.2", built=True)
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", inst)

    assert R._find_krt_dir() == sub
    assert R.krt_pin_status()["matches"] is True
    assert R.krt_pin_warning() is None


def test_a_plain_install_with_no_submodule_is_not_a_mismatch(tmp_path,
                                                             monkeypatch):
    """`kicad_mcp` installed from a wheel has no `references/` at all. There is
    no pin to violate, so warning would be noise."""
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: None)
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", inst)

    assert R.krt_pin_status()["matches"] is True
    assert R.krt_pin_warning() is None


def test_no_checkout_at_all_reports_the_provision_remedy(tmp_path, monkeypatch):
    """Nothing resolved. `available()` already refuses the run; this only has
    to avoid claiming a match it cannot have checked."""
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: None)
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", tmp_path / "absent")

    st = R.krt_pin_status()
    assert st["matches"] is False
    assert st["resolved"] is None
    assert "provision_krt.py" in st["remedy"]


# --- the tool surfaces carry it ---------------------------------------------

def test_routability_diagnostics_reports_the_pin(tmp_path, monkeypatch):
    """The issue asks for `pinned`/`resolved`/`matches` ON the diagnostic, so
    an agent can tell an unpinned run from a pinned one without knowing to ask
    a second question."""
    from kicad_mcp.tools import routing as T

    sub = _fake_krt(tmp_path, "submodule", "0.18.2", built=False)
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    # SR-1567 item 1: the install is only ever reached by opting in explicitly.
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(inst))
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)

    out = T.routability_diagnostics()
    assert out["matches_pin"] is False
    assert out["pinned"] == str(sub)
    assert out["resolved"] == str(inst)
    assert "warning" in out and "remedy" in out


def test_the_stamper_attaches_the_warning_to_a_result(tmp_path, monkeypatch):
    """`autoroute(cooperative=True)` and `diagnose_routability` route their
    results through this. It must add the warning when one applies and leave
    the result untouched when none does."""
    from kicad_mcp.tools import routing as T

    sub = _fake_krt(tmp_path, "submodule", "0.18.2", built=False)
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    # SR-1567 item 1: the install is only ever reached by opting in explicitly.
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(inst))
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)

    res = T._stamp_krt_pin_warning({"unconnected": 3})
    assert "0.15.11" in res["krt_pin_warning"]
    assert res["warnings"] == [res["krt_pin_warning"]]
    assert res["unconnected"] == 3, "must not disturb the payload"

    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: None)
    assert T._stamp_krt_pin_warning({"unconnected": 3}) == {"unconnected": 3}


@pytest.mark.parametrize("res", ["a string", None, 7])
def test_the_stamper_passes_non_dict_results_through(res):
    """Some backends return a bare error string. A self-check must never be
    the reason a routing call raises."""
    from kicad_mcp.tools import routing as T

    assert T._stamp_krt_pin_warning(res) is res
