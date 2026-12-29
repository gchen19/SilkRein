"""Every gate reads moved code (SR-3087, epic SR-3084).

SR-3084 moves product code out of ``kicad_mcp/kicad_mcp`` into
``packages/silkrein-<pkg>/src/silkrein/<pkg>``, leaving an alias at the old
path. Each gate that reads source used to name the old directory itself, so a
moved file would have dropped out of the layer, size and lint ratchets, the
affected-test selector, the façade map and the source-scanning tests, and every
one of them would have kept passing. They now ask ``.github/product_tree.py``.

These build a small two-root tree (a legacy package with an alias in it, and a
``silkrein.core`` root holding the moved code) and check each gate sees the
moved file, plus a guard that fails a new test which walks the old directory by
hand.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_GH = _REPO / ".github"
_TESTS = Path(__file__).resolve().parent


def _load(name: str):
    sys.path.insert(0, str(_GH))
    spec = importlib.util.spec_from_file_location(f"_{name}_3087pt", _GH / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def pt():
    return _load("product_tree")


_ALIAS = ("# silkrein: alias of silkrein.core.{m}\n"
          "import sys\n\nfrom silkrein.core import {m} as _impl\n\n"
          "sys.modules[__name__] = _impl\n")


def _repo(root: Path, legacy: dict[str, str], pkgs: dict[str, dict[str, str]]) -> Path:
    """A checkout under ``root``: ``kicad_mcp/kicad_mcp/<legacy>`` and
    ``packages/silkrein-<pkg>/src/silkrein/<pkg>/<file>``; every directory
    gets an ``__init__.py``. Returns ``root``."""
    dirs = []
    base = root / "kicad_mcp" / "kicad_mcp"
    for rel, text in legacy.items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    dirs.append(base)
    for pkg, files in pkgs.items():
        src = root / "packages" / f"silkrein-{pkg}" / "src" / "silkrein" / pkg
        src.mkdir(parents=True, exist_ok=True)
        for rel, text in files.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        dirs.append(src)
    for top in dirs:
        for d in [top, *(p for p in top.rglob("*") if p.is_dir())]:
            (d / "__init__.py").touch(exist_ok=True)
    return root


@pytest.fixture()
def tree(tmp_path):
    """``sexpr`` and ``authoring/spec_core`` have moved to core; the legacy
    paths hold aliases. ``authoring/user.py`` is legacy code that imports both
    by their old names."""
    tmp_path = tmp_path.resolve()
    return _repo(tmp_path, {
        "sexpr.py": _ALIAS.format(m="sexpr"),
        "authoring/spec_core.py": _ALIAS.format(m="authoring.spec_core").replace(
            "from silkrein.core import authoring.spec_core as _impl",
            "from silkrein.core.authoring import spec_core as _impl"),
        "authoring/user.py": ("from kicad_mcp import sexpr\n"
                              "from kicad_mcp.authoring.spec_core import spec\n"
                              "def go():\n    return sexpr.parse(spec())\n"),
        "authoring/facade.py": "from silkrein.core.authoring.spec_core import spec\n",
    }, {
        "core": {
            "sexpr.py": "def parse(x):\n    return x\n",
            "authoring/spec_core.py": ("from ..sexpr import parse\n"
                                       "def spec():\n    return parse(1)\n"),
        },
        "layout": {"placer.py": "def place():\n    return 0\n"},
    })


# --- product_tree ---------------------------------------------------------------

def test_the_real_tree_has_one_root_per_package_of_the_layer_table(pt):
    lr = _load("layer_ratchet")
    roots = pt.roots()
    assert roots[0].name == "kicad_mcp" and roots[0].package is None
    assert {r.package for r in roots[1:]} == set(lr.LAYERS)
    assert all(r.name == f"silkrein.{r.package}" for r in roots[1:])


def test_a_repo_path_names_its_root_from_the_string_alone(pt):
    assert pt.root_of_name("kicad_mcp/kicad_mcp/sexpr.py") == ("kicad_mcp", "sexpr.py")
    assert pt.root_of_name("packages/silkrein-core/src/silkrein/core/a/b.py") == \
        ("silkrein.core", "a/b.py")
    assert pt.root_of_name("packages/silkrein/src/silkrein/server/x.py") == \
        ("silkrein.server", "x.py")
    for not_product in ("kicad_mcp/tests/test_x.py", "kicad_mcp/scripts/x.py",
                        "packages/silkrein-core/pyproject.toml",
                        "packages/silkrein-core/src/silkrein/core/tests/t.py",
                        "packages/VERSIONING.md", "kicad_mcp/kicad_mcp/README.md"):
        assert pt.root_of_name(not_product) is None, not_product


def test_merged_reads_the_moved_code_under_its_old_key(pt, tree):
    files = pt.merged(tree)
    core = tree / "packages/silkrein-core/src/silkrein/core"
    # the alias is not read; the moved file answers to the legacy key
    assert files["sexpr.py"] == core / "sexpr.py"
    assert files["authoring/spec_core.py"] == core / "authoring/spec_core.py"
    # a real legacy file keeps its key, and the package file that shares its
    # path (a package's own __init__) is keyed by its root
    assert files["__init__.py"] == tree / "kicad_mcp/kicad_mcp/__init__.py"
    assert files["silkrein.core/__init__.py"] == core / "__init__.py"
    assert files["authoring/user.py"].parts[-3:] == ("kicad_mcp", "authoring", "user.py")
    sub = pt.merged(tree, "authoring", recursive=False)
    assert sub["spec_core.py"] == core / "authoring/spec_core.py"


def test_the_alias_marker_names_the_module(pt, tree):
    legacy = tree / "kicad_mcp/kicad_mcp"
    assert pt.alias_target(legacy / "sexpr.py") == "silkrein.core.sexpr"
    assert pt.alias_target(legacy / "authoring/user.py") is None


# --- the gates ------------------------------------------------------------------

def test_the_layer_ratchet_measures_moved_code(tree):
    lr = _load("layer_ratchet")
    meas = lr.Measurement(tree / "kicad_mcp/kicad_mcp")
    assert "silkrein.core.authoring.spec_core" in meas.graph.modules()
    assert lr.package_of("silkrein.core.authoring.spec_core") == "core"
    assert lr.package_of("silkrein.layout.placer") == "layout"
    assert lr.package_of("silkrein.nonsense.x") is None
    assert meas.unmapped == [] and meas.counts() == {} and meas.legacy_imports == {}


def test_moved_code_may_not_cross_up_or_import_the_legacy_package(tree):
    lr = _load("layer_ratchet")
    base = lr.Measurement(tree / "kicad_mcp/kicad_mcp")
    core = tree / "packages/silkrein-core/src/silkrein/core"
    (core / "up.py").write_text("from silkrein.layout.placer import place\n")
    (core / "back.py").write_text("def f():\n    from kicad_mcp.authoring import user\n")
    head = lr.Measurement(tree / "kicad_mcp/kicad_mcp")
    assert set(head.crossings[("core", "layout")]) == {
        ("silkrein.core.up", "silkrein.layout.placer")}
    assert set(head.legacy_imports) == {("silkrein.core.back", "kicad_mcp.authoring.user")}
    fails = "\n".join(lr.compare(base, head))
    assert "core -> layout: 0 -> 1" in fails
    assert "imports the legacy package" in fails and "[in function]" in fails


def test_the_size_ratchet_counts_package_files(pt):
    sr = _load("size_ratchet")
    assert sr._is_product("packages/silkrein-core/src/silkrein/core/sexpr.py")
    assert sr._is_product("kicad_mcp/kicad_mcp/sexpr.py")
    assert not sr._is_product("kicad_mcp/tests/test_sexpr.py")
    assert set(sr.PATHSPECS) == {"kicad_mcp/kicad_mcp", "packages"}


def test_the_selector_greps_both_names_of_a_moved_module():
    sel = _load("ci_affected")
    # a path with no real legacy file left behind (the code moved; the legacy
    # path is an alias or gone)
    moved = "packages/silkrein-core/src/silkrein/core/authoring/moved_3087.py"
    needles, tname = sel._module_needles(moved)
    assert "silkrein.core.authoring.moved_3087" in needles
    assert "kicad_mcp.authoring.moved_3087" in needles
    assert "authoring import moved_3087" in needles
    assert tname == "test_moved_3087.py"
    assert sel._legacy_path(moved) == "kicad_mcp/kicad_mcp/authoring/moved_3087.py"
    # a legacy file's needles are what they were before SR-3087
    assert sel._module_needles("kicad_mcp/kicad_mcp/authoring/sch_gd/foo.py") == (
        ["kicad_mcp.authoring.sch_gd.foo", "sch_gd.foo", "sch_gd import foo"], "test_foo.py")
    assert sel._module_needles("kicad_mcp/kicad_mcp/cli.py") == (
        ["kicad_mcp.cli", "kicad_mcp import cli"], "test_cli.py")


def test_a_package_init_is_not_the_legacy_package():
    """A package's own ``__init__.py`` sits beside the real
    ``kicad_mcp/__init__.py``: it is a different module, and the legacy name
    (bare ``kicad_mcp``) would select every test in the suite. The stub
    ``__init__`` files of SR-3086 selected 239 extra tests that way."""
    sel = _load("ci_affected")
    needles, tname = sel._module_needles(
        "packages/silkrein-core/src/silkrein/core/__init__.py")
    assert needles == ["silkrein.core", "silkrein import core"]
    assert tname == "test_core.py"
    # a legacy file at the same path below the root that is real code, or an
    # alias of another module, is a different module: only the moved code's
    # own name. ``server.py`` is an alias of ``silkrein.server.server`` since
    # SR-3092 and never moves to core (``cli.py``, the old example, moved in
    # SR-3087 batch 4, and its legacy file is the alias of core's own ``cli``,
    # which is the same module and rightly adds the legacy names).
    needles, _ = sel._module_needles(
        "packages/silkrein-core/src/silkrein/core/server.py")
    assert "kicad_mcp.server" not in needles and "silkrein.core.server" in needles
    needles, _ = sel._module_needles(
        "packages/silkrein-core/src/silkrein/core/cli.py")
    assert "kicad_mcp.cli" in needles and "silkrein.core.cli" in needles


def test_a_moved_file_keeps_its_legacy_path_for_hand_lists(pt):
    """Hand-kept path lists (the selector's cores, its recipe check, the layout
    guard's board-PR prefixes) match a moved file through ``legacy_path`` —
    data files too, which ``root_of_name`` does not map."""
    core = "packages/silkrein-core/src/silkrein/core/"
    assert pt.legacy_path(core + "authoring/project_writer.py") == \
        "kicad_mcp/kicad_mcp/authoring/project_writer.py"
    assert pt.legacy_path("packages/silkrein-authoring/src/silkrein/authoring/"
                          "authoring/recipes/library/tps1.json") == \
        "kicad_mcp/kicad_mcp/authoring/recipes/library/tps1.json"
    for unchanged in ("kicad_mcp/kicad_mcp/sexpr.py", "kicad_mcp/tests/test_x.py",
                      "packages/silkrein-core/pyproject.toml", "evals/report.py"):
        assert pt.legacy_path(unchanged) == unchanged
    sel = _load("ci_affected")
    assert sel._legacy_path(core + "authoring/sch/hierarchy.py") in sel.HIERARCHY_CORE


def test_the_layout_guard_sees_a_moved_board_file():
    script = Path(__file__).resolve().parents[1] / "scripts" / "layout_ruler_guard.py"
    spec = importlib.util.spec_from_file_location("_layout_ruler_guard_3087pt", script)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    moved = "packages/silkrein-core/src/silkrein/core/authoring/board_spec_model.py"
    assert guard.touched([moved])["placed"] == [moved]
    assert guard.touched(["kicad_mcp/kicad_mcp/authoring/board_spec_model.py"])["placed"]
    assert guard.touched(["packages/silkrein-core/src/silkrein/core/sexpr.py"]) == \
        {"placed": [], "routed": []}


def test_the_import_graph_walks_into_moved_code(tree):
    ig = _load("ci_import_graph")
    graph = ig.ImportGraph.for_tree(tree)
    legacy = tree / "kicad_mcp/kicad_mcp"
    reached = graph.closure([legacy / "authoring/user.py"], within="kicad_mcp.authoring.")
    names = {graph.module_name(p) for p in reached}
    # user -> the spec_core alias -> the moved spec_core, which is below
    # ``authoring`` in its own root; sexpr is not, so the walk stops there
    assert "silkrein.core.authoring.spec_core" in names
    assert "silkrein.core.sexpr" not in names


def test_a_facade_over_moved_code_is_still_a_facade(tree):
    fac = _load("ci_facades")
    index = fac.FacadeIndex.for_tree(tree)
    moved = tree / "packages/silkrein-core/src/silkrein/core/authoring/spec_core.py"
    facades = index.facades_of(moved)
    assert facades.get(tree / "kicad_mcp/kicad_mcp/authoring/facade.py") == {"spec"}


# --- the guard ------------------------------------------------------------------

# Test files allowed to glob ``*.py`` themselves, each with why: they glob a
# tree that is not product code.
_GLOB_OK = {
    "test_toolchain_gate.py": "globs tests/test_openems*.py, the suite itself",
    "test_fab_veto_2577.py": "globs the A/B experiment's harness scripts",
    "test_unrun_report_683.py": "globs the two scripts/ directories beside product_files()",
    "test_stock_library_paths_1068.py": "walks the test suite, for fixed KiCad paths",
    "test_routing_contract_1008.py": "globs the test suite, for calls of the routing tools",
    "test_product_tree_3087.py": "this guard: it walks the test suite",
}
_PY_GLOB = re.compile(r"""\.r?glob\(\s*["'][^"']*\.py["']""")


def test_no_test_walks_the_product_tree_by_hand():
    """A sweep of the product source goes through ``tests/util/product_tree``.

    ``rglob("*.py")`` over ``kicad_mcp/kicad_mcp`` reads the alias a move
    leaves behind and not the code, and a "nobody else calls X" check passes on
    it. Glob a non-product tree? Add the file to ``_GLOB_OK`` with the reason.
    """
    offenders = []
    for path in sorted(_TESTS.rglob("*.py")):
        rel = path.relative_to(_TESTS).as_posix()
        if rel in _GLOB_OK or rel.startswith("util/product_tree") or "__pycache__" in rel:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _PY_GLOB.search(line.split("#", 1)[0]):
                offenders.append(f"tests/{rel}:{n}: {line.strip()}")
    assert not offenders, (
        "a test globs product .py files by hand — use "
        "tests.util.product_tree.product_files() so moved code is read:\n"
        + "\n".join(offenders))
    for rel in _GLOB_OK:
        assert (_TESTS / rel).is_file(), f"stale _GLOB_OK entry: {rel}"
