"""SR-1619 — `.github/provision_krt.py`: one command provisions the pinned KRT.

Measured on the dev box 2026-09-14 (throwaway worktrees off origin/main):

    cold cache  : 37.5 s  (venv 11.7 s + rust core build 23.4 s + route 2.3 s)
    fresh tree  :  9.9 s  (submodule clone 6.5 s, venv/core from cache 0.8 s,
                           real route 6 nets / 77 segments 2.6 s)

and `assert_krt_version.py --repo-root <fresh tree>` passes afterwards.

These tests pin the parts that decide correctness without a network: which
sha is "the pin", when the script refuses to move a submodule, how the
shared venv is linked, and that a cached rust core is only ever reused for
the same `rust_router/` tree.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / ".github/provision_krt.py"


@pytest.fixture(scope="module")
def pk():
    spec = importlib.util.spec_from_file_location("provision_krt", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
        check=True, capture_output=True, text=True).stdout.strip()


def _krt_repo(path: Path, *, crate: str = "v1") -> Path:
    """A git repo shaped like a KRT checkout, whose fake startup check passes
    iff `rust_router/grid_router.so` holds the text ``ok``."""
    (path / "rust_router").mkdir(parents=True)
    (path / "py_router").mkdir()
    (path / "rust_router/Cargo.toml").write_text(f"# {crate}\n")
    (path / "py_router/startup_checks.py").write_text(
        "def check_rust_library():\n"
        "    if open('rust_router/grid_router.so').read() != 'ok':\n"
        "        raise SystemExit('bad core')\n")
    (path / "requirements.txt").write_text("numpy\n")
    (path / ".gitignore").write_text("*.so\n.venv\n")
    _git(path, "init", "-q")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "krt")
    return path


# --- the pin -------------------------------------------------------------------

def test_gitlink_is_read_from_the_superproject_index(pk, tmp_path):
    sha = "e5e766a3f19db78038b014ebece4e39ef9a95938"
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "update-index", "--add", "--cacheinfo",
         f"160000,{sha},{pk.SUBMODULE_REL}")
    assert pk.gitlink_sha(tmp_path) == sha


def test_a_tree_without_the_gitlink_is_an_error(pk, tmp_path):
    _git(tmp_path, "init", "-q")
    with pytest.raises(pk.ProvisionError, match="no gitlink"):
        pk.gitlink_sha(tmp_path)


def test_an_empty_submodule_dir_has_no_head(pk, tmp_path):
    """`git rev-parse HEAD` in an empty submodule dir answers with the
    SUPERPROJECT's HEAD (SR-1610) — that must read as 'unpopulated'."""
    _git(tmp_path, "init", "-q")
    (tmp_path / "f").write_text("x")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "commit", "-qm", "super")
    empty = tmp_path / "references/KiCadRoutingTools"
    empty.mkdir(parents=True)
    assert pk.submodule_head(empty) is None


def test_refuses_to_move_a_submodule_with_uncommitted_work(pk, tmp_path):
    sub = _krt_repo(tmp_path / "sub")
    (sub / "rust_router/Cargo.toml").write_text("# co-dev edit\n")
    with pytest.raises(pk.Refused, match="uncommitted"):
        pk.ensure_submodule(tmp_path, sub, "0" * 40)


def test_a_submodule_already_at_the_pin_is_left_alone(pk, tmp_path):
    sub = _krt_repo(tmp_path / "sub")
    head = _git(sub, "rev-parse", "HEAD")
    assert "already at the pin" in pk.ensure_submodule(tmp_path, sub, head)


# --- the shared venv -------------------------------------------------------------

def test_venv_key_moves_with_requirements(pk, tmp_path):
    sub = _krt_repo(tmp_path / "sub")
    k1, _ = pk.venv_key(sub)
    (sub / "requirements.txt").write_text("numpy\nscipy\n")
    k2, text = pk.venv_key(sub)
    assert k1 != k2 and k1.startswith(f"venv-{sys.implementation.cache_tag}-")
    assert text == "numpy\nscipy\n"


def test_ortools_stays_out_of_the_shared_venv(pk, tmp_path):
    """#908: KRT 0.25 lists ortools for its bus step, which SilkRein never starts.
    Only that line goes: a file without it keeps its text, so the venv of an
    older pin keeps its name and is not built again."""
    sub = _krt_repo(tmp_path / "sub")
    req = sub / "requirements.txt"
    routing = "# ortools is for the bus step\nnumpy>=1.22.0\nscipy>=1.7.0\nshapely>=2.0\n"
    req.write_text(routing)
    without, text = pk.venv_key(sub)
    assert text == routing
    for line in ("ortools>=9.15\n", "ORTools\n", "ortools==9.15.6755  # pinned\n", "ortools[x]\n"):
        req.write_text(routing + line)
        assert pk.venv_key(sub) == (without, routing), line
    req.write_text(routing + "ortools-stubs\n")
    assert pk.venv_key(sub)[1].endswith("ortools-stubs\n")


def test_the_fallback_floors_are_the_ones_krt_025_enforces(pk, tmp_path):
    """#908: KRT 0.25.0 refuses to start under numpy < 1.22 or shapely < 2.0, so a
    venv built from the fallback must not be allowed to settle below them."""
    sub = _krt_repo(tmp_path / "sub")
    (sub / "requirements.txt").unlink()
    _, text = pk.venv_key(sub)
    assert text.split() == ["numpy>=1.22.0", "scipy>=1.7.0", "shapely>=2.0", "Pillow>=9.2.0"]


def test_link_venv_replaces_a_stale_link_and_sets_aside_a_broken_venv(
        pk, tmp_path, monkeypatch):
    sub = tmp_path / "sub"
    sub.mkdir()
    shared = tmp_path / "shared"
    shared.mkdir()
    broken = sub / ".venv"
    (broken / "bin").mkdir(parents=True)
    monkeypatch.setattr(pk, "deps_ok", lambda py: False)
    assert "linked" in pk.link_venv(sub, shared)
    assert (sub / ".venv").is_symlink() and (sub / ".venv").resolve() == shared
    assert list(sub.glob(".venv.broken-*")), "the broken venv was not kept aside"
    assert pk.link_venv(sub, shared) == "already linked"
    other = tmp_path / "other"
    other.mkdir()
    pk.link_venv(sub, other)
    assert (sub / ".venv").resolve() == other


def test_link_venv_keeps_a_working_venv_the_checkout_owns(pk, tmp_path, monkeypatch):
    sub = tmp_path / "sub"
    (sub / ".venv/bin").mkdir(parents=True)
    monkeypatch.setattr(pk, "deps_ok", lambda py: True)
    assert "kept" in pk.link_venv(sub, tmp_path / "shared")
    assert not (sub / ".venv").is_symlink()


# --- the rust core cache ---------------------------------------------------------

def test_core_built_in_one_tree_is_copied_into_the_next(pk, tmp_path):
    root = tmp_path / "cache"
    first = _krt_repo(tmp_path / "a")
    (first / "rust_router/grid_router.so").write_text("ok")
    assert pk.ensure_core(root, first, Path(sys.executable)).startswith("already built")
    key = pk.core_key(first)
    assert (root / "core" / key / "grid_router.so").read_text() == "ok"

    second = _krt_repo(tmp_path / "b")                 # same crate => same tree sha
    assert pk.core_key(second) == key
    msg = pk.ensure_core(root, second, Path(sys.executable))
    assert msg.startswith("copied from cache")
    assert (second / "rust_router/grid_router.so").read_text() == "ok"


def test_a_different_crate_never_reuses_the_cached_core(pk, tmp_path, monkeypatch):
    root = tmp_path / "cache"
    first = _krt_repo(tmp_path / "a", crate="v1")
    (first / "rust_router/grid_router.so").write_text("ok")
    pk.ensure_core(root, first, Path(sys.executable))
    other = _krt_repo(tmp_path / "b", crate="v2")
    assert pk.core_key(other) != pk.core_key(first)

    built = []

    def fake_run(cmd, **kw):
        if "build_router.py" in cmd:
            built.append(cmd)
            (other / "rust_router/grid_router.so").write_text("ok")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, **kw)

    real_run = pk._run
    monkeypatch.setattr(pk, "_run", fake_run)
    assert pk.ensure_core(root, other, Path(sys.executable)).startswith("built")
    assert built, "a v2 crate was served the v1 core from the cache"


def test_a_dirty_crate_is_not_published(pk, tmp_path):
    root = tmp_path / "cache"
    sub = _krt_repo(tmp_path / "a")
    (sub / "rust_router/Cargo.toml").write_text("# local crate edit\n")
    (sub / "rust_router/grid_router.so").write_text("ok")
    assert pk.core_key(sub) is None
    assert "not cached" in pk.ensure_core(root, sub, Path(sys.executable))
    assert not (root / "core").exists()


def test_a_cached_core_that_fails_its_check_is_rebuilt(pk, tmp_path, monkeypatch):
    root = tmp_path / "cache"
    sub = _krt_repo(tmp_path / "a")
    key = pk.core_key(sub)
    (root / "core" / key).mkdir(parents=True)
    (root / "core" / key / "grid_router.so").write_text("stale")
    real_run = pk._run

    def fake_run(cmd, **kw):
        if "build_router.py" in cmd:
            (sub / "rust_router/grid_router.so").write_text("ok")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, **kw)

    monkeypatch.setattr(pk, "_run", fake_run)
    assert pk.ensure_core(root, sub, Path(sys.executable)).startswith("built")
    assert (root / "core" / key / "grid_router.so").read_text() == "ok", (
        "the stale cache entry survived the rebuild")


def test_the_refusal_names_a_script_that_exists(tmp_path, monkeypatch):
    """SR-1610's refusal for an unprovisioned pin is the remedy agents read, so
    it must name this script, and the script must be where it says."""
    from kicad_mcp.autorouter import routability as R
    sub = tmp_path / "submodule"
    sub.mkdir()
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_PYTHON", raising=False)
    from tests.util.rebind import rebind_everywhere
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)   # SR-1686: every binding
    ok, why = R.KiCadRoutingToolsBackend().available()
    assert not ok and ".github/provision_krt.py" in why, why
    assert _SCRIPT.exists()
