"""What a PyPI release of the packages must satisfy (#892): ``.github/build_release.py``."""
from __future__ import annotations

import importlib.util
import io
import re
import sys
import tarfile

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
