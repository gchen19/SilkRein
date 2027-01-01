"""What a PyPI release of the packages must satisfy (#892): ``.github/build_release.py``."""
from __future__ import annotations

import importlib.util
import io
import re
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest
import tomllib

from tests.util.product_tree import REPO

PACKAGES = sorted(p.parent for p in REPO.glob("packages/*/pyproject.toml"))
IDS = [p.name for p in PACKAGES]


@pytest.fixture(scope="module")
def br():
    sys.path.insert(0, str(REPO / ".github"))
    try:
        spec = importlib.util.spec_from_file_location("_build_release_under_test",
                                                      REPO / ".github/build_release.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(REPO / ".github"))
    return mod


def _project(path) -> dict:
    return tomllib.loads((path / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def test_the_changelog_has_the_current_release(br):
    release = _project(REPO / "packages/silkrein")["version"]
    assert br.release_notes(release, (REPO / "CHANGELOG.md").read_text(encoding="utf-8"))


def test_notes_are_one_section_only(br):
    log = "# C\n\n## [0.0.3] - d\n\nnew\n\n## [0.0.2] - d\n\nold\n"
    assert br.release_notes("0.0.3", log) == "new"
    assert br.release_notes("0.0.2", log) == "old"
    assert br.release_notes("0.0", log) == ""


@pytest.mark.parametrize("package", PACKAGES, ids=IDS)
def test_every_package_ships_the_licence_files(br, package):
    assert set(_project(package)["license-files"]) == set(br.LICENCE_FILES)
    assert {n for n in br.LICENCE_FILES if not (package / n).exists()} == set()


@pytest.mark.parametrize("package", PACKAGES, ids=IDS)
def test_the_pypi_page_has_no_relative_link(package):
    """The README is the PyPI page, where a relative link leads nowhere."""
    targets = re.findall(r"\]\(([^)]+)\)", (package / "README.md").read_text(encoding="utf-8"))
    assert targets
    assert [t for t in targets if not t.startswith(("https://", "#"))] == []


def test_an_sdist_without_its_licence_is_refused(br, tmp_path):
    path = tmp_path / "silkrein_core-9.9.9.tar.gz"
    meta = b"Metadata-Version: 2.4\nName: silkrein-core\nVersion: 9.9.8\n\nbody\n"
    with tarfile.open(path, "w:gz") as t:
        info = tarfile.TarInfo("silkrein_core-9.9.9/PKG-INFO")
        info.size = len(meta)
        t.addfile(info, io.BytesIO(meta))
    problems = br.check_file(path, br.Project("silkrein-core", "9.9.9", [], "x"))
    assert any("no `Version: 9.9.9`" in p for p in problems)
    assert sum("missing or differs" in p for p in problems) == len(br.LICENCE_FILES)


def test_kicad_mcp_cannot_be_uploaded():
    """``kicad-mcp`` on PyPI is another project; PyPI refuses a ``Private ::`` upload."""
    assert "Private :: Do Not Upload" in _project(REPO / "kicad_mcp")["classifiers"]


# --- #949: a package that changed and kept its version

def _git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                   cwd=root, check=True, capture_output=True)


def _set_version(root, name, version):
    path = root / f"packages/{name}/pyproject.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'[project]\nname = "{name}"\nversion = "{version}"\n')


@pytest.fixture
def release_repo(br, tmp_path, monkeypatch):
    """Two packages released as v0.0.2 and the release 0.0.3 prepared. PyPI, the build and
    twine are stubs; ``built`` is what the release would upload."""
    root = tmp_path / "repo"
    for name in ("silkrein", "silkrein-core", "silkrein-parts"):
        _set_version(root, name, "0.0.2")
        (root / f"packages/{name}/code.py").write_text("x = 1\n")
        (root / f"packages/{name}/LICENSE").symlink_to("../../LICENSE")
    (root / "LICENSE").write_text("text\n")
    (root / "CHANGELOG.md").write_text("## [0.0.3] - d\n\nnew\n\n## [0.0.2] - d\n\nold\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "a")
    _git(root, "tag", "v0.0.2")
    _set_version(root, "silkrein", "0.0.3")
    on_pypi = {(n, "0.0.2") for n in ("silkrein", "silkrein-core", "silkrein-parts")}
    built = []

    def build(todo, out):
        built.extend(p.name for p in todo)
        out.mkdir()
        return []

    monkeypatch.setattr(br, "REPO", root)
    monkeypatch.setattr(br, "on_pypi", lambda name, version: (name, version) in on_pypi)
    monkeypatch.setattr(br, "build", build)
    real = subprocess.run
    monkeypatch.setattr(br.subprocess, "run",
                        lambda cmd, **kw: real(["true"] if cmd[0] == "uvx" else cmd, **kw))
    return SimpleNamespace(root=root, on_pypi=on_pypi, built=built, out=str(tmp_path / "dist"))


#: the run for a pushed tag, and the rehearsal in the release PR
RUNS = [["--tag", "v0.0.3"], ["--all"]]


@pytest.mark.parametrize("run", RUNS)
@pytest.mark.parametrize("changed", ["packages/silkrein-parts/code.py",
                                     "packages/silkrein-parts/pyproject.toml"])
def test_a_change_without_a_new_version_is_refused_by_name(br, release_repo, capsys, run,
                                                           changed):
    path = release_repo.root / changed
    path.write_text(path.read_text() + "# changed\n")
    assert br.main(["--out", release_repo.out, *run]) == 1
    said = capsys.readouterr().err
    assert "silkrein-parts: changed since v0.0.2 but is still 0.0.2" in said
    assert changed in said
    assert "silkrein-core" not in said
    assert release_repo.built == []


@pytest.mark.parametrize("run", RUNS)
def test_a_changed_licence_file_alone_is_refused_for_every_package(br, release_repo, capsys, run):
    """The packages hold links to the files at the root, and ship them: a changed notice needs a
    new version of each package, as changed code does (#1288, the owner's decision)."""
    (release_repo.root / "LICENSE").write_text("new text\n")
    assert br.main(["--out", release_repo.out, *run]) == 1
    said = capsys.readouterr().err
    for name in ("silkrein-core", "silkrein-parts"):
        assert f"{name}: changed since v0.0.2 but is still 0.0.2" in said
    assert "Changed: LICENSE" in said
    assert "warning" not in said
    assert release_repo.built == []


def test_a_changed_licence_file_ships_with_new_versions(br, release_repo):
    (release_repo.root / "LICENSE").write_text("new text\n")
    for name in ("silkrein-core", "silkrein-parts"):
        _set_version(release_repo.root, name, "0.0.3")
    assert br.main(["--out", release_repo.out, "--tag", "v0.0.3"]) == 0
    assert release_repo.built == ["silkrein", "silkrein-core", "silkrein-parts"]


def test_a_changed_licence_file_beside_changed_code_is_refused_with_both(br, release_repo, capsys):
    (release_repo.root / "LICENSE").write_text("new text\n")
    (release_repo.root / "packages/silkrein-parts/code.py").write_text("x = 2\n")
    assert br.main(["--out", release_repo.out, "--tag", "v0.0.3"]) == 1
    said = capsys.readouterr().err
    assert "silkrein-parts: changed since v0.0.2" in said and "LICENSE" in said


def test_an_unchanged_package_is_still_skipped(br, release_repo):
    _set_version(release_repo.root, "silkrein-parts", "0.0.3")
    (release_repo.root / "packages/silkrein-parts/code.py").write_text("x = 2\n")
    assert br.main(["--out", release_repo.out, "--tag", "v0.0.3"]) == 0
    assert release_repo.built == ["silkrein", "silkrein-parts"]


def test_the_rehearsal_builds_every_package(br, release_repo):
    assert br.main(["--out", release_repo.out, "--all"]) == 0
    assert release_repo.built == ["silkrein", "silkrein-core", "silkrein-parts"]


def test_the_tag_being_released_is_not_the_previous_one(br, release_repo):
    """On a tag push HEAD carries the new tag, with the change in it."""
    root = release_repo.root
    (root / "packages/silkrein-core/code.py").write_text("x = 2\n")
    _git(root, "commit", "-qam", "b")
    _git(root, "tag", "v0.0.3")
    assert br.main(["--out", release_repo.out, "--tag", "v0.0.3"]) == 1


def test_a_package_is_compared_with_the_last_release_that_has_its_version(br, release_repo):
    """v0.0.3 raised core and stopped half way: PyPI has core 0.0.3 and no bundle 0.0.3."""
    root = release_repo.root
    _set_version(root, "silkrein-core", "0.0.3")
    _git(root, "commit", "-qam", "b")
    _git(root, "tag", "v0.0.3")
    release_repo.on_pypi.add(("silkrein-core", "0.0.3"))
    _set_version(root, "silkrein", "0.0.4")
    (root / "CHANGELOG.md").write_text("## [0.0.4] - d\n\nnew\n")
    assert br.main(["--out", release_repo.out, "--tag", "v0.0.4"]) == 0
    assert release_repo.built == ["silkrein"]


def test_a_version_no_tag_has_is_not_taken_for_unchanged(br, release_repo, capsys):
    _git(release_repo.root, "tag", "-d", "v0.0.2")
    assert br.main(["--out", release_repo.out, "--tag", "v0.0.3"]) == 1
    assert "silkrein-core: PyPI has 0.0.2, but no earlier release tag" in capsys.readouterr().err


def test_a_pull_request_that_prepares_no_release_needs_no_new_version(br, release_repo):
    """Versions are raised in the release PR, not in the one that makes the change."""
    _set_version(release_repo.root, "silkrein", "0.0.2")
    (release_repo.root / "CHANGELOG.md").write_text("## [0.0.2] - d\n\nold\n")
    (release_repo.root / "packages/silkrein-core/code.py").write_text("x = 2\n")
    assert br.main(["--out", release_repo.out, "--all"]) == 0
