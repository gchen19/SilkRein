"""``.github/ci_facades.py`` — the façade re-export map behind ``ci_affected`` (SR-1664).

The SR-604 / SR-1663 splits move a module's code into siblings and leave a façade
at the old path. Tests import the façade; the selector grepped for the sibling.
Measured on ``main`` @ ``d067e4b3``: a diff touching any one of six ``placer_*``
modules selected ZERO tests, and ``pcb/emit_geom.py`` selected zero where the
façade-aware selector picks 225.

Same one-directional property as ``test_ci_affected.py``: under-selection is a
lane that asserts nothing, so the real-tree cases assert "at least these". The
synthetic-tree cases pin the map itself, including the two ways it must NOT
grow: a plain dependency is not a re-export, and reach stops at the façade's
own siblings.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_PROJECT_DIR = Path(__file__).resolve().parent.parent      # …/kicad_mcp
_GITHUB = _PROJECT_DIR.parent / ".github"


def _load(name: str):
    path = _GITHUB / f"{name}.py"
    if not path.exists():
        pytest.skip(f"{path} not present")
    spec = importlib.util.spec_from_file_location(f"_{name}_under_test", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod            # dataclasses resolve via sys.modules
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def fac():
    return _load("ci_facades")


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    pkg = tmp_path / "pkg"
    for rel, body in {"__init__.py": "", **files}.items():
        p = pkg / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return pkg


def _facades(fac, pkg: Path, changed: str) -> dict[str, set[str]]:
    out = fac.FacadeIndex(pkg).facades_of(pkg / changed)
    return {p.relative_to(pkg).as_posix(): names for p, names in out.items()}


# --- what IS a re-export -------------------------------------------------------

def test_direct_reexport_private_names_and_aliases(fac, tmp_path):
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\ndef _helper(): ...\nLIMIT = 3\n",
        "facade.py": "from .impl import run, _helper, LIMIT as MAX\n",
    })
    # The SR-604 façades re-export private helpers too, and tests use them.
    assert _facades(fac, pkg, "impl.py") == {"facade.py": {"run", "_helper", "MAX"}}


def test_dunder_all_marks_a_used_name_as_reexported(fac, tmp_path):
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\n",
        "facade.py": "from .impl import run\n__all__ = ['run']\ndef go():\n    return run()\n",
    })
    assert _facades(fac, pkg, "impl.py") == {"facade.py": {"run"}}


def test_star_import_reexports_the_sources_names(fac, tmp_path):
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\nLIMIT = 3\n",
        "facade.py": "from .impl import *\n",
    })
    assert _facades(fac, pkg, "impl.py")["facade.py"] >= {"run", "LIMIT"}


def test_package_init_is_a_facade(fac, tmp_path):
    """SR-615's shape: ``authoring/__init__.py`` over ``project_builder``."""
    pkg = _tree(tmp_path, {
        "sub/__init__.py": "from .builder import build\n",
        "sub/builder.py": "def build(): ...\n",
    })
    assert _facades(fac, pkg, "sub/builder.py") == {"sub/__init__.py": {"build"}}


# --- what is NOT ---------------------------------------------------------------

def test_a_name_the_importer_uses_is_a_dependency_not_a_reexport(fac, tmp_path):
    """Otherwise every importer is a façade and the selector becomes the
    transitive closure of the package."""
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\n",
        "user.py": "from .impl import run\ndef go():\n    return run()\n",
    })
    assert _facades(fac, pkg, "impl.py") == {}


def test_function_local_import_is_not_a_reexport(fac, tmp_path):
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\n",
        "user.py": "def go():\n    from .impl import run\n",
    })
    assert _facades(fac, pkg, "impl.py") == {}


def test_submodule_import_is_not_a_name_reexport(fac, tmp_path):
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\n",
        "user.py": "from . import impl\n",
    })
    assert _facades(fac, pkg, "impl.py") == {}


# --- reach: closed over the siblings, and no further -----------------------------

def test_sibling_closure_follows_function_local_imports(fac, tmp_path):
    """``place_board`` (cascade) runs ``_legalize`` (legalize). A legalize diff
    must reach a test that only ever says ``place_board`` — and this tree breaks
    its import cycles with function-local imports, so those count."""
    pkg = _tree(tmp_path, {
        "legalize.py": "def _legalize(): ...\n",
        "cascade.py": ("def place_board():\n    from .legalize import _legalize\n"
                       "    return _legalize()\n"),
        "types.py": "class Config: ...\n",
        "facade.py": ("from .legalize import _legalize\nfrom .cascade import place_board\n"
                      "from .types import Config\n"),
    })
    assert _facades(fac, pkg, "legalize.py") == {"facade.py": {"_legalize", "place_board"}}
    # …and the top of the DAG reaches only itself: ``Config`` users are unaffected.
    assert _facades(fac, pkg, "cascade.py") == {"facade.py": {"place_board"}}


def test_reach_stops_at_the_family_boundary(fac, tmp_path):
    """``outsider`` depends on ``impl`` but the façade does not re-export FROM
    a module that depends on it through a non-sibling — no package-wide closure."""
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\n",
        "middle.py": "from .impl import run\ndef mid():\n    return run()\n",   # not re-exported
        "other.py": "from .middle import mid\ndef far():\n    return mid()\n",
        "facade.py": "from .impl import run\nfrom .other import far\n",
    })
    # other -> middle -> impl, but ``middle`` is not in the façade's family.
    assert _facades(fac, pkg, "impl.py") == {"facade.py": {"run"}}


def test_transitive_facade_carries_only_the_names_that_chain(fac, tmp_path):
    """pcb/emit_* -> pcb_writer -> authoring/__init__, in miniature."""
    pkg = _tree(tmp_path, {
        "emit_a.py": "def build_pcb(): ...\n",
        "emit_b.py": "def render(): ...\n",
        "writer.py": "from .emit_a import build_pcb\nfrom .emit_b import render\n",
        "top.py": "from .writer import build_pcb, render\n",
    })
    assert _facades(fac, pkg, "emit_a.py") == {"writer.py": {"build_pcb"}, "top.py": {"build_pcb"}}


def test_reexport_cycle_terminates(fac, tmp_path):
    pkg = _tree(tmp_path, {
        "a.py": "from .b import y\ndef x(): ...\n",
        "b.py": "from .a import x\ndef y(): ...\n",
    })
    assert _facades(fac, pkg, "a.py") == {"b.py": {"x"}}


def test_syntax_error_in_a_candidate_is_not_fatal(fac, tmp_path):
    pkg = _tree(tmp_path, {
        "impl.py": "def run(): ...\n",
        "broken.py": "from .impl import run\ndef (:\n",
        "facade.py": "from .impl import run\n",
    })
    assert _facades(fac, pkg, "impl.py") == {"facade.py": {"run"}}


# --- the selector, on the real tree ----------------------------------------------

@pytest.fixture(scope="module")
def sel():
    return _load("ci_affected")


def _select(sel, monkeypatch, changed: list[str]) -> set[str]:
    monkeypatch.setattr(sel, "changed_files", lambda base, head: changed)
    monkeypatch.setenv("CI_AFFECTED_NO_DEFER", "1")
    out: list[str] = []
    monkeypatch.setattr(sel.sys, "stdout", type("W", (), {"write": out.append})())
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    assert sel.main() == 0
    return set("".join(out).split())


# Where the placer lives. SR-3091 moved it into silkroute-layout; the legacy
# files are aliases now, and an alias diff selects only the tests that name it.
_PCB = ("packages/silkroute-layout/src/silkroute/layout/authoring/pcb/"
        if (_PROJECT_DIR.parent / "packages/silkroute-layout/src/silkroute/layout"
            "/authoring/pcb/board_placer.py").exists()
        else "kicad_mcp/kicad_mcp/authoring/pcb/")


def test_a_split_sibling_selects_the_facades_tests(sel, monkeypatch):
    """The SR-1614 split. ``placer_legalize.py`` selected NOTHING on main."""
    if not (_PROJECT_DIR.parent / _PCB / "placer_legalize.py").exists():
        pytest.skip("board_placer is not split on this tree")
    got = _select(sel, monkeypatch, [_PCB + "placer_legalize.py"])
    facade = _select(sel, monkeypatch, [_PCB + "board_placer.py"])
    assert len(got) >= 10, sorted(got)
    # Bounded by the façade: a sibling diff is not a licence to select more
    # than editing the unsplit file would have. The one legitimate extra is a
    # test that imports the sibling BY NAME (SR-2494: test_pad_clash_rotation_2032
    # takes ``_resolve_pad_shorts`` from ``placer_legalize``) — the façade diff
    # cannot reach it, and on the unsplit tree it would have imported the
    # façade, so it is inside the bound the assertion means.
    direct = {t for t in got - facade
              if "placer_legalize" in (_PROJECT_DIR / t).read_text(encoding="utf-8")}
    assert got - direct <= facade, sorted(got - direct - facade)


def test_the_name_gate_keeps_an_unreachable_importer_out(sel, monkeypatch):
    """A test importing only ``BoardPlacerConfig`` (``placer_types``) from the
    façade is not reached by a ``placer_cascade`` diff — the top of the DAG."""
    if not (_PROJECT_DIR.parent / _PCB / "placer_cascade.py").exists():
        pytest.skip("board_placer is not split on this tree")
    cascade = _select(sel, monkeypatch, [_PCB + "placer_cascade.py"])
    types = _select(sel, monkeypatch, [_PCB + "placer_types.py"])
    assert cascade < types, "placer_types is imported by every sibling; it must reach strictly more"
