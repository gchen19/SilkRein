"""SR-1615 — a hollow KRT venv must not read as provisioned.

``~/SilkRoute-rb``'s KRT ``.venv`` had ``site-packages/scipy/`` and ``shapely/``
full of compiled modules but no ``__init__.py``. Python imports such a
directory as a NAMESPACE package, so ``import scipy`` succeeds while
``from scipy.optimize import linear_sum_assignment`` — what KRT's own
``startup_checks`` imports — fails. Every route exited with "Missing required
Python libraries: scipy, shapely"; ``available()`` (and setup-krt's
``import numpy, scipy, shapely`` guard) said the checkout was fine.

These tests build that exact husk: a real, isolated venv whose site-packages
carry stand-in packages, once complete and once with the ``__init__.py`` files
removed. No real numpy/scipy/shapely is needed.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

_ACTION = (Path(__file__).resolve().parents[2]
           / ".github/actions/setup-krt/action.yml")
_ERR_NO_STEP = "setup-krt has no KRT provisioning step"

# Stand-ins exposing exactly the names KRT's startup check imports.
_PACKAGES = {
    "numpy/__init__.py": "asarray = object()\n",
    "scipy/__init__.py": "",
    "scipy/optimize/__init__.py": "linear_sum_assignment = object()\n",
    "shapely/__init__.py": "",
    "shapely/geometry/__init__.py": "Polygon = object()\n",
    # SR-2935 added `from PIL import Image` to setup-krt's guard (SR-2966).
    "PIL/__init__.py": "Image = object()\n",
}


@pytest.fixture(scope="module")
def venv(tmp_path_factory) -> tuple[Path, Path]:
    """``(interpreter, site-packages)`` of a pip-less venv isolated from the
    test interpreter's own packages (kicad_mcp's venv has a real scipy)."""
    root = tmp_path_factory.mktemp("krt_venv") / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(root)],
                   check=True, capture_output=True)
    py = root / "bin/python"
    purelib = subprocess.run(
        [str(py), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        check=True, capture_output=True, text=True).stdout.strip()
    return py, Path(purelib)


def _populate(site: Path, *, hollow: frozenset[str] = frozenset()) -> None:
    # The venv is shared by the module's tests. Python trusts a .pyc whose source
    # has the same size and mtime (in whole seconds), so an earlier test's bytecode
    # could stand in for what this one writes (#1014).
    for cache in list(site.rglob("__pycache__")):
        shutil.rmtree(cache)
    for rel, body in _PACKAGES.items():
        f = site / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        top = rel.split("/")[0]
        if top in hollow:
            # the husk: directories (and a compiled-looking module) with no
            # __init__.py anywhere in the package
            (f.parent / "_impl.cpython-312-x86_64-linux-gnu.so").write_bytes(b"")
            f.unlink(missing_ok=True)
        else:
            f.write_text(body)


def _set_version(site: Path, name: str, version: str) -> Path:
    init = site / name / "__init__.py"
    with init.open("a") as fh:
        fh.write(f"__version__ = {version!r}\n")
    return init


def _checkout(tmp_path: Path, venv_py: Path) -> KiCadRoutingToolsBackend:
    krt = tmp_path / "krt"
    (krt / "rust_router").mkdir(parents=True)
    (krt / "route.py").write_text("# fake\n")
    (krt / "rust_router/grid_router.cpython-312-x86_64-linux-gnu.so").write_bytes(b"")
    (krt / "VERSION").write_text("0.22.0\n")
    return KiCadRoutingToolsBackend(krt_dir=krt, python=str(venv_py))


@pytest.fixture(autouse=True)
def _fresh_cache():
    r._KRT_DEPS_CACHE.clear()
    yield
    r._KRT_DEPS_CACHE.clear()


def test_complete_venv_is_available(venv, tmp_path):
    py, site = venv
    _populate(site)
    assert r._krt_deps_problem(str(py)) == ""
    assert _checkout(tmp_path, py).available() == (True, "")


def test_hollow_scipy_and_shapely_are_not_available(venv, tmp_path):
    py, site = venv
    _populate(site, hollow=frozenset({"scipy", "shapely"}))
    # the old guard's question still says yes — that is the bug
    shallow = subprocess.run([str(py), "-c", "import numpy, scipy, shapely"],
                             capture_output=True, check=False)
    assert shallow.returncode == 0, "fixture no longer reproduces the husk"

    ok, why = _checkout(tmp_path, py).available()
    assert ok is False
    assert "cannot import scipy, shapely the way" in why, why
    assert "--force-reinstall" in why


def test_hollow_numpy_is_not_available(venv, tmp_path):
    """The -rb husk had lost numpy's .py files too; `import numpy` (KRT's own
    check) passes on that, so the probe must ask for a name."""
    py, site = venv
    _populate(site, hollow=frozenset({"numpy"}))
    ok, why = _checkout(tmp_path, py).available()
    assert ok is False and "cannot import numpy the way" in why, why


#: The lines of KRT's requirements.txt that name a floor: 0.22.1's and 0.25.0's.
_REQ_022 = "numpy>=1.21.0\nscipy>=1.7.0\n\nshapely>=1.8.0\nPillow>=9.2.0\n"
_REQ_025 = ("# numpy >= 9 is only named in this comment\nnumpy>=1.22.0\nscipy>=1.7.0\n"
            "shapely>=2.0\nPillow>=9.2.0\nortools>=9.15\n")


@pytest.mark.parametrize(("requirements", "numpy", "shapely", "too_old"), [
    (_REQ_025, "1.21.6", "2.0.4", ["numpy 1.21.6 (needs 1.22.0)"]),
    (_REQ_025, "1.26.4", "1.8.5.post1", ["shapely 1.8.5.post1 (needs 2.0)"]),
    (_REQ_025, "1.9.0", "1.8.0", ["numpy 1.9.0 (needs 1.22.0)", "shapely 1.8.0 (needs 2.0)"]),
    (_REQ_025, "1.22.0", "2.0", []),
    (_REQ_025, "2.4.0rc1", "2.1.2", []),
    (_REQ_025, "unknown", "2.1.2", []),
    (_REQ_022, "1.21.6", "1.8.5", []),
    ("numpy<3,>=1.22  # both bounds\n", "1.21.6", "1.7", ["numpy 1.21.6 (needs 1.22)"]),
    (None, "1.0", "1.0", []),
])
def test_packages_below_the_checkouts_floors_are_not_available(
        venv, tmp_path, requirements, numpy, shapely, too_old):
    """#908: KRT 0.25 refuses to start under numpy < 1.22 or shapely < 2.0, while
    ``available()`` only asked whether they import. The floors are the resolved
    checkout's own, so the same venv may serve one KRT and not another."""
    py, site = venv
    _populate(site)
    _set_version(site, "numpy", numpy)
    _set_version(site, "shapely", shapely)
    krt = _checkout(tmp_path, py)
    if requirements is not None:
        (krt.dir / "requirements.txt").write_text(requirements)
    ok, why = krt.available()
    assert ok is (not too_old), why
    for named in too_old:
        assert named in why
    assert ("--upgrade" in why) is bool(too_old)
    # a warm answer for this interpreter must not stand in for another checkout
    other = _checkout(tmp_path / "other", py)
    (other.dir / "requirements.txt").write_text("numpy>=99\n")
    assert other.available()[0] is (numpy == "unknown")


def test_an_earlier_tests_bytecode_is_not_read(venv, tmp_path, monkeypatch):
    """#1014: 1.8.5 then 1.8.0, same size and same mtime, read as 1.8.5 twice."""
    # either variable, set in the caller's shell, would hide the stale .pyc
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    py, site = venv
    for version in ("1.8.5", "1.8.0"):
        _populate(site)
        init = _set_version(site, "shapely", version)
        os.utime(init, (1_700_000_000, 1_700_000_000))
        krt = _checkout(tmp_path / version, py)
        (krt.dir / "requirements.txt").write_text("shapely>=2.0\n")
        ok, why = krt.available()
        assert ok is False and f"shapely {version} (needs 2.0)" in why, why
        assert list(init.parent.glob("__pycache__/__init__.*.pyc")), (
            "the probe wrote no bytecode, so this test shows nothing")
        r._KRT_DEPS_CACHE.clear()


def test_probe_result_is_cached_per_interpreter(venv, monkeypatch):
    py, site = venv
    _populate(site)
    assert r._krt_deps_problem(str(py)) == ""
    monkeypatch.setattr(r.subprocess, "run",
                        lambda *a, **k: pytest.fail("probe re-ran"))
    assert r._krt_deps_problem(str(py)) == ""


def test_an_interpreter_that_cannot_run_is_not_available(tmp_path):
    bogus = tmp_path / "python"
    bogus.write_text("#!/bin/sh\nexit 7\n")
    bogus.chmod(0o755)
    why = r._krt_deps_problem(str(bogus))
    assert "could not run the deps probe" in why and "exit 7" in why


def test_missing_interpreter_is_not_available(tmp_path):
    assert "not usable" in r._krt_deps_problem(str(tmp_path / "nope"))


# --- setup-krt ---------------------------------------------------------------

def _provision_run() -> str:
    yaml = pytest.importorskip("yaml")
    action = yaml.safe_load(_ACTION.read_text())
    for step in action["runs"]["steps"]:
        if "Provision the KRT per-checkout runtime" in step.get("name", ""):
            return step["run"]
    raise AssertionError(_ERR_NO_STEP)


def test_setup_krt_guard_uses_the_deep_imports():
    run = _provision_run()
    assert "'import numpy, scipy, shapely'" not in run, (
        "setup-krt's deps guard is `import scipy` again — a hollow venv "
        "passes it and is never repaired (SR-1615)")
    assert "linear_sum_assignment" in run and "shapely.geometry" in run


def test_setup_krt_repair_force_reinstalls():
    """A plain `pip install` of a husk is a no-op: pip sees the dist-info and
    reports "already satisfied". Only --force-reinstall restores the files."""
    assert "--force-reinstall" in _provision_run()


def test_setup_krt_guard_matches_the_backend_probe(venv):
    """The shell guard's python snippet must fail on the same husk."""
    py, site = venv
    run = _provision_run()
    line = next(ln for ln in run.splitlines() if "linear_sum_assignment" in ln)
    snippet = line.split("-c", 1)[1].strip().split("'")[1]
    _populate(site)
    assert subprocess.run([str(py), "-c", snippet], check=False).returncode == 0
    _populate(site, hollow=frozenset({"scipy"}))
    assert subprocess.run([str(py), "-c", snippet], capture_output=True,
                          check=False).returncode != 0

