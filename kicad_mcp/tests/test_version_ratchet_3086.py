"""``.github/version_ratchet.py`` and ``release_manifest`` (SR-3086, epic SR-3084).

Every ``silkrein-*`` package has its own version; the ``silkrein`` bundle is
the release version and bumps whenever a package bumps, by at least as much
(``packages/VERSIONING.md``). These cases pin the bump arithmetic, the per-tree
rules (pins, ranges, layer edges, kicad-mcp), and that the real repo passes.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_GH = _REPO / ".github"
_SCRIPT = _GH / "version_ratchet.py"


@pytest.fixture()
def vr():
    if not _SCRIPT.exists():
        pytest.skip(f"{_SCRIPT} not present")
    sys.path.insert(0, str(_GH))
    spec = importlib.util.spec_from_file_location("_version_ratchet_under_test", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _pyproject(name: str, version: str, deps: list[str]) -> str:
    body = "".join(f'    "{d}",\n' for d in deps)
    return (f'[build-system]\nrequires = ["setuptools>=77"]\n\n[project]\n'
            f'name = "{name}"\nversion = "{version}"\ndependencies = [\n{body}]\n\n'
            f'[tool.setuptools.packages.find]\nwhere = ["src"]\n')


def _write(root: Path, pkgs: dict[str, tuple[str, list[str]]], legacy: str = "0.1.0"):
    for name, (ver, deps) in pkgs.items():
        d = root / "packages" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "pyproject.toml").write_text(_pyproject(name, ver, deps))
    (root / "kicad_mcp").mkdir(exist_ok=True)
    (root / "kicad_mcp" / "pyproject.toml").write_text(_pyproject("kicad-mcp", legacy, []))
    return root


def _good(core="0.1.0", em="0.1.0", bundle="0.1.0", em_dep="silkrein-core ~= 0.1.0"):
    return {
        "silkrein-core": (core, []),
        "silkrein-em": (em, [em_dep]),
        "silkrein": (bundle, [f"silkrein-core == {core}", f"silkrein-em == {em}"]),
    }


def _tree_fails(vr, root):
    projects, legacy = vr.load_tree(vr.WorktreeReader(root))
    return vr.check_tree(projects, legacy)


# --- arithmetic ---------------------------------------------------------------------

@pytest.mark.parametrize(("old", "new", "sig"), [
    ("0.1.0", "0.1.0", 0), ("0.1.0", "0.1.1", 2), ("0.1.3", "0.2.0", 3),
    ("0.9.0", "1.0.0", 3), ("1.2.3", "1.2.4", 1), ("1.2.3", "1.3.0", 2),
    ("1.2.3", "2.0.0", 3), ("0.2.0", "0.1.9", 0),
])
def test_significance(vr, old, new, sig):
    assert vr.significance(old, new) == sig


def test_compatible_range(vr):
    assert vr.admits("~=", "0.3.0", "0.3.7")
    assert not vr.admits("~=", "0.3.0", "0.4.0")
    assert not vr.admits("~=", "0.3.2", "0.3.1")
    assert vr.admits("==", "0.3.1", "0.3.1")
    assert not vr.admits("==", "0.3.1", "0.3.2")


# --- one tree -------------------------------------------------------------------

def test_a_consistent_tree_passes(vr, tmp_path):
    assert _tree_fails(vr, _write(tmp_path, _good())) == []


def test_a_stale_bundle_pin_fails(vr, tmp_path):
    pkgs = _good()
    pkgs["silkrein-core"] = ("0.1.1", [])                 # bundle still pins 0.1.0
    fails = _tree_fails(vr, _write(tmp_path, pkgs))
    assert any("pins `silkrein-core == 0.1.0`" in f for f in fails)


def test_an_unpinned_package_fails(vr, tmp_path):
    pkgs = _good()
    pkgs["silkrein-route"] = ("0.1.0", ["silkrein-core ~= 0.1.0"])
    fails = _tree_fails(vr, _write(tmp_path, pkgs))
    assert any("does not pin `silkrein-route`" in f for f in fails)


def test_a_dependency_against_the_layers_fails(vr, tmp_path):
    pkgs = _good()
    pkgs["silkrein-core"] = ("0.1.0", ["silkrein-em ~= 0.1.0"])
    fails = _tree_fails(vr, _write(tmp_path, pkgs))
    assert any("`silkrein-core` may not depend on `silkrein-em`" in f for f in fails)


def test_a_range_that_misses_the_dependency_fails(vr, tmp_path):
    pkgs = _good(core="0.2.0", em_dep="silkrein-core ~= 0.1.0")
    fails = _tree_fails(vr, _write(tmp_path, pkgs, legacy="0.1.0"))
    assert any("does not admit silkrein-core 0.2.0" in f for f in fails)


def test_kicad_mcp_must_carry_the_release_version(vr, tmp_path):
    fails = _tree_fails(vr, _write(tmp_path, _good(bundle="0.1.0"), legacy="0.2.0"))
    assert any("kicad-mcp is 0.2.0" in f for f in fails)


# --- against the base -------------------------------------------------------------

def _projects(vr, root):
    return vr.load_tree(vr.WorktreeReader(root))[0]


def test_a_package_bump_without_a_release_bump_fails(vr, tmp_path):
    base = _projects(vr, _write(tmp_path / "b", _good()))
    head = _projects(vr, _write(tmp_path / "h", _good(em="0.2.0")))
    fails = vr.check_bumps(base, head)
    assert fails and "needs at least a breaking bump" in fails[0]


def test_a_release_patch_under_a_package_minor_fails(vr, tmp_path):
    base = _projects(vr, _write(tmp_path / "b", _good()))
    head = _projects(vr, _write(tmp_path / "h", _good(em="0.2.0", bundle="0.1.1")))
    assert vr.check_bumps(base, head)


def test_a_release_minor_covers_a_package_minor(vr, tmp_path):
    base = _projects(vr, _write(tmp_path / "b", _good()))
    head = _projects(vr, _write(tmp_path / "h", _good(em="0.2.0", bundle="0.2.0")))
    assert vr.check_bumps(base, head) == []


def test_a_release_patch_covers_a_package_patch(vr, tmp_path):
    base = _projects(vr, _write(tmp_path / "b", _good()))
    head = _projects(vr, _write(tmp_path / "h", _good(core="0.1.1", bundle="0.1.1")))
    assert vr.check_bumps(base, head) == []


def test_a_version_may_not_go_down(vr, tmp_path):
    base = _projects(vr, _write(tmp_path / "b", _good(core="0.1.2", bundle="0.1.2")))
    head = _projects(vr, _write(tmp_path / "h", _good(core="0.1.1", bundle="0.1.2")))
    assert any("went down" in f for f in vr.check_bumps(base, head))


def test_only_the_whole_set_may_take_the_first_release_step(vr, tmp_path):
    """0.1.0 was never published; the first release is 0.0.2 (#892)."""
    base = _projects(vr, _write(tmp_path / "b", _good()))
    first = _good(core="0.0.2", em="0.0.2", bundle="0.0.2", em_dep="silkrein-core ~= 0.0.2")
    assert vr.check_bumps(base, _projects(vr, _write(tmp_path / "h", first))) == []
    part = _projects(vr, _write(tmp_path / "p", _good(core="0.0.2", bundle="0.0.2")))
    assert any("went down" in f for f in vr.check_bumps(base, part))
    lower = _good(core="0.0.1", em="0.0.1", bundle="0.0.1")
    assert vr.check_bumps(base, _projects(vr, _write(tmp_path / "l", lower)))


def test_new_packages_are_not_bumps(vr, tmp_path):
    head = _projects(vr, _write(tmp_path / "h", _good()))
    assert vr.check_bumps({}, head) == []


# --- the real repo --------------------------------------------------------------

def test_the_repo_satisfies_its_own_rules(vr):
    projects, legacy = vr.load_tree(vr.WorktreeReader(_REPO))
    assert vr.BUNDLE in projects
    assert vr.check_tree(projects, legacy) == []


def test_release_manifest_reads_the_checkout():
    from kicad_mcp import release_manifest
    m = release_manifest.manifest()
    assert m["source"] == "checkout"
    assert m["release"] and m["release"] == m["legacy"]["kicad-mcp"]
    assert "silkrein-core" in m["packages"]
    assert all(n.startswith("silkrein-") for n in m["packages"])


def test_release_manifest_without_a_checkout_falls_back(tmp_path):
    from kicad_mcp import release_manifest
    m = release_manifest.manifest(repo=tmp_path)
    assert m["source"] == "installed"
    assert set(m) == {"release", "packages", "legacy", "source"}
