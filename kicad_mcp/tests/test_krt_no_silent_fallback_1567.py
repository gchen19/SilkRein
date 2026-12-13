"""SR-1567 item 1 — a tree that pins KRT never silently routes with another one.

Decided 2026-09-13: when ``references/KiCadRoutingTools`` exists, discovery
resolves it whether or not it is provisioned, and ``~/.local/opt`` is reachable
only by naming it in ``KICAD_ROUTING_TOOLS_DIR``.

The old rule fell back whenever the submodule's rust core was unbuilt — which
is every fresh ``git worktree``. Counted on the dev box that day: 7 of 172
checkouts had a built submodule; the other ~165 routed with 0.15.11 while the
repo pinned 0.22.0. Re-measured on one tree, same 24 KRT test files, only KRT
varied: 0.15.11 fails the two ``quench_live`` gates 0.22.0 passes, and 0.22.0
fails ``test_route_length_matched_live`` which 0.15.11 passes — the two
versions are different verdicts, so a quiet substitution is a wrong answer,
not a degraded one. Refusing turns that into a skip (or, under
``KICAD_MCP_KRT_REQUIRED=1``, a failure) that names the remedy.

The unbuilt-pin case also exposed a latent false positive in SR-1602's drift
check: ``git rev-parse HEAD`` inside an UNPOPULATED submodule (a plain empty
directory) walks up and returns the superproject's HEAD, which never equals the
gitlink. It had never been asked while an unbuilt pin was never resolved.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as R
from tests.util.rebind import rebind_everywhere


@pytest.fixture(autouse=True)
def _fake_interpreters_pass_the_deps_probe(tmp_path, monkeypatch):
    """SR-1615: `available()` now RUNS the checkout's interpreter to probe
    KRT's imports. These tests are about which checkout resolves, and their
    fake `.venv/bin/python` is an empty file — so exempt interpreters under
    this test's tmp_path, and only those."""
    from kicad_mcp.autorouter import krt_deps
    real = krt_deps._krt_deps_problem

    def probe(python, cwd=None):
        return "" if Path(python).is_relative_to(tmp_path) else real(python, cwd=cwd)

    monkeypatch.setattr(krt_deps, "_krt_deps_problem", probe)


def _fake_krt(root: Path, name: str, version: str, *, built: bool) -> Path:
    d = root / name
    (d / "rust_router").mkdir(parents=True)
    (d / "VERSION").write_text(version + "\n")
    (d / "route.py").write_text("# krt\n")
    (d / ".venv" / "bin").mkdir(parents=True)
    (d / ".venv" / "bin" / "python").write_text("")
    if built:
        (d / "rust_router" / "grid_router.so").write_bytes(b"")
    return d


@pytest.fixture
def unbuilt_pin_and_install(tmp_path, monkeypatch):
    sub = tmp_path / "submodule"
    sub.mkdir()                                   # what a worktree leaves: empty
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_PYTHON", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", inst)
    return sub, inst


def test_an_unprovisioned_pin_is_refused_not_substituted(unbuilt_pin_and_install):
    """The decision. A usable 0.15.11 install is right there, and discovery
    must still not take it."""
    sub, inst = unbuilt_pin_and_install
    b = R.KiCadRoutingToolsBackend()
    assert b.dir == sub, f"fell back to {b.dir}"
    ok, why = b.available()
    assert ok is False
    assert "pinned KRT submodule is not provisioned" in why, why
    assert ".github/provision_krt.py" in why, why          # the remedy (SR-1619)
    # the opt-in is named, so refusing never strands someone who meant it
    assert "KICAD_ROUTING_TOOLS_DIR" in why and str(inst) in why, why


def test_a_built_pin_without_deps_is_refused_with_the_pin_remedy(tmp_path,
                                                                  monkeypatch):
    """Half-provisioned: core built, no deps interpreter. Still the pin, still
    refused, and the underlying reason survives inside the message."""
    sub = _fake_krt(tmp_path, "submodule", "0.22.0", built=True)
    (sub / ".venv" / "bin" / "python").unlink()
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_PYTHON", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", inst)

    ok, why = R.KiCadRoutingToolsBackend().available()
    assert ok is False
    assert "No Python interpreter with KRT's deps" in why, why
    assert "not provisioned" in why, why


def test_the_install_is_reachable_by_explicit_opt_in(unbuilt_pin_and_install,
                                                     monkeypatch):
    """The escape hatch. Naming the install works — and is REPORTED as a
    departure from the pin, so opting in is never silent either."""
    _sub, inst = unbuilt_pin_and_install
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(inst))
    b = R.KiCadRoutingToolsBackend()
    assert b.dir == inst
    assert b.available() == (True, "")
    st = R.krt_pin_status()
    assert st["matches"] is False and "KICAD_ROUTING_TOOLS_DIR" in st["reason"]


def test_an_opted_in_checkout_that_is_broken_keeps_its_own_message(
        tmp_path, unbuilt_pin_and_install, monkeypatch):
    """The pin-remedy wording is for the pin. An explicitly named checkout that
    is unusable gets the plain reason, not advice about a submodule it chose
    not to use."""
    other = _fake_krt(tmp_path, "other", "0.20.0", built=False)
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(other))
    ok, why = R.KiCadRoutingToolsBackend().available()
    assert ok is False
    assert "rust core not built" in why and "not provisioned" not in why, why


def test_a_plain_install_still_uses_the_default(tmp_path, monkeypatch):
    """No ``references/`` at all (a wheel install) — there is no pin to
    violate, so the default install is still the answer."""
    inst = _fake_krt(tmp_path, "installed", "0.15.11", built=True)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_PYTHON", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: None)
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", inst)
    b = R.KiCadRoutingToolsBackend()
    assert b.dir == inst and b.available() == (True, "")


# --- the latent false drift ---------------------------------------------------

def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(("git", *args), capture_output=True, text=True,
                          cwd=str(cwd), check=True).stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_an_unpopulated_submodule_has_no_head_not_the_superprojects(tmp_path,
                                                                    monkeypatch):
    """A real superproject with a real gitlink and the submodule directory left
    EMPTY — exactly a fresh worktree. The superproject HEAD must not be read as
    the submodule's checkout, or every such tree reports KRT PIN DRIFT."""
    krt = tmp_path / "krt"
    krt.mkdir()
    for d in (krt, tmp_path / "super"):
        d.mkdir(exist_ok=True)
        _git("init", "-q", "-b", "main", cwd=d)
        _git("config", "user.email", "t@t", cwd=d)
        _git("config", "user.name", "t", cwd=d)
        _git("config", "commit.gpgsign", "false", cwd=d)
    (krt / "VERSION").write_text("0.22.0\n")
    _git("add", "-A", cwd=krt)
    _git("commit", "-qm", "v0.22.0", cwd=krt)
    pinned = _git("rev-parse", "HEAD", cwd=krt)

    sup = tmp_path / "super"
    (sup / "README").write_text("x\n")
    _git("add", "-A", cwd=sup)
    _git("commit", "-qm", "init", cwd=sup)
    _git("-c", "protocol.file.allow=always", "submodule", "add", "-q",
         str(krt), "references/KiCadRoutingTools", cwd=sup)
    _git("commit", "-qm", "pin krt", cwd=sup)
    sub = sup / "references" / "KiCadRoutingTools"
    _git("submodule", "deinit", "-q", "-f", "references/KiCadRoutingTools", cwd=sup)
    assert sub.is_dir() and not any(sub.iterdir()), "precondition: unpopulated"
    assert _git("rev-parse", "HEAD", cwd=sub) != pinned, \
        "precondition: git answers with the superproject's HEAD here"

    assert R._krt_pin_shas(sub) == (pinned, None)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)
    st = R.krt_pin_status()
    assert st["matches"] is True, st
    assert R.krt_pin_warning() is None
