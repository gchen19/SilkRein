"""SR-2485 — the scorer core is the import CLOSURE of its entry points, not a list.

SR-2454 changed ``authoring/sch/{pair_classify,glyph_pierce,power_glyph_ink}.py``.
All three are called from ``score_pool`` on the path
``corpus_render.diagnose -> boundary_score_api.score_schematic``, but none was in
SR-1632's hand-kept ``SCORER_CORE``, so the fixture-lex pass never ran: the
selector picked nine files, ``tests/test_pierce_clear_126.py`` was not one, and
``main`` went red (SR-2484).

Same one-directional property as the rest of the selector suite: assert "at
least these are selected" for the scorer, and "the closure stays confined" so a
non-scorer module does not turn into a de-facto FULL.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from tests.util.product_tree import product_files

_PROJECT_DIR = Path(__file__).resolve().parent.parent      # …/kicad_mcp
_GITHUB = _PROJECT_DIR.parent / ".github"
_SELECTOR = _GITHUB / "ci_affected.py"
_GRAPH = _GITHUB / "ci_import_graph.py"

_LEGACY = "kicad_mcp/kicad_mcp/"
_SCH = _LEGACY + "authoring/sch/"
# The SR-2454 diff (56e65498..f803096c), minus the score-ledger json.
_DIFF_2454 = [
    _SCH + "glyph_pierce.py",
    _SCH + "pair_classify.py",
    _SCH + "power_glyph_ink.py",
    "kicad_mcp/tests/test_glyph_ink_pierce_1954.py",
    "kicad_mcp/tests/test_power_glyph_avoid_pierce.py",
]
_MISSED = "tests/test_pierce_clear_126.py"     # the SR-2484 red
_LEX_GATES = (
    _MISSED,
    "tests/test_sch_gd_led_indicator.py",
    "tests/test_sch_gd_window_comparator.py",
    "tests/test_sch_gd_corpus_lethal_floor.py",
)


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sel():
    if not _SELECTOR.exists():
        pytest.skip(f"selector not present at {_SELECTOR}")
    return _load(_SELECTOR, "_ci_affected_under_test_2485")


@pytest.fixture(scope="module")
def graph_mod():
    return _load(_GRAPH, "_ci_import_graph_under_test_2485")


def _select(sel, monkeypatch, changed: list[str]) -> list[str]:
    monkeypatch.setattr(sel, "changed_files", lambda base, head: changed)
    monkeypatch.setenv("CI_AFFECTED_NO_DEFER", "1")
    out: list[str] = []
    monkeypatch.setattr(sel.sys, "stdout", type("W", (), {"write": out.append})())
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    assert sel.main() == 0
    return "".join(out).split()


# --- the acceptance: SR-2454's diff selects the test it missed ------------------

def test_the_2454_diff_selects_the_pierce_gate_it_missed(sel, monkeypatch):
    got = _select(sel, monkeypatch, _DIFF_2454)
    assert got != ["FULL"]
    assert _MISSED in got, (
        "SR-2454's scorer diff must select test_pierce_clear_126 — it measures the "
        "scorer through corpus_render.diagnose and went red on main (SR-2484)")


@pytest.mark.parametrize("module", ["pair_classify", "glyph_pierce", "power_glyph_ink"])
def test_each_2454_scorer_sibling_alone_selects_the_lex_gates(sel, monkeypatch, module):
    got = _select(sel, monkeypatch, [_SCH + f"{module}.py"])
    for gate in _LEX_GATES:
        assert gate in got, f"{module}.py must select {gate} (SR-2485)"


# --- the derived core ----------------------------------------------------------

def test_scorer_core_is_a_superset_of_the_hand_list(sel):
    core = sel.scorer_core()
    assert set(sel.SCORER_CORE) <= core
    for m in ("pair_classify", "glyph_pierce", "power_glyph_ink"):
        assert _SCH + f"{m}.py" in core


def test_scorer_core_finds_its_sibling_scripts_by_itself(sel, monkeypatch):
    """It must not lean on another test having imported ``product_tree`` first: which
    tests share a worker is up to xdist, so that passed or failed by the draw."""
    for name in ("product_tree", "ci_import_graph"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setattr(sys, "path", [p for p in sys.path
                                      if Path(p or ".").resolve() != _GITHUB.resolve()])
    assert sel.scorer_core() > set(sel.SCORER_CORE)


def test_scorer_core_stays_inside_the_scorer_tree(sel):
    """Confinement is what keeps this from being FULL: unconfined, the closure
    is ~225 modules (and 621 — the whole package — through the __init__ hubs)."""
    core = sel.scorer_core()
    derived = core - set(sel.SCORER_CORE)
    assert derived, "the closure found nothing beyond the hand list"
    assert all(p.startswith(_SCH) for p in derived)
    # Core names files by their legacy path (SR-3087). A moved file has an alias
    # there; a file born in a package (bus_ink.py, SR-3146) has none, so look it
    # up in the product tree by its path below the root.
    tree = product_files()
    missing = sorted(p for p in core if not (_PROJECT_DIR.parent / p).exists()
                     and p.removeprefix(_LEGACY) not in tree)
    assert not missing, missing
    n_sch = len(product_files("authoring/sch", recursive=False))   # moved code too (SR-3087)
    assert len(core) < 0.75 * n_sch, (len(core), n_sch)
    # The emitter-only / hierarchy side of authoring/sch is not scorer code.
    assert _SCH + "hierarchy.py" not in core
    assert _SCH + "__init__.py" not in core


def test_a_diff_outside_the_scorer_tree_does_not_build_the_graph(sel, monkeypatch):
    monkeypatch.setitem(sys.modules, "ci_import_graph", None)   # import would fail
    assert sel.scorer_core(["kicad_mcp/kicad_mcp/authoring/sch_gd/diagnostics.py"]) \
        == set(sel.SCORER_CORE)


def test_a_non_scorer_sch_module_does_not_drag_in_every_lex_gate(sel, monkeypatch):
    got = _select(sel, monkeypatch, [_SCH + "hierarchy.py"])
    assert "tests/test_sch_gd_window_comparator.py" not in got


def test_the_graph_module_selects_this_file(sel, monkeypatch):
    got = _select(sel, monkeypatch, [".github/ci_import_graph.py"])
    assert "tests/test_ci_affected_transitive_2485.py" in got


# --- ImportGraph on a synthetic package ------------------------------------------

def _write(root: Path, rel: str, text: str = "") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.fixture()
def toy(tmp_path):
    pkg = tmp_path / "pkg"
    _write(tmp_path, "pkg/__init__.py", "from .hub import everything\n")
    _write(tmp_path, "pkg/hub.py", "from .far import x\n")
    _write(tmp_path, "pkg/far.py", "x = 1\n")
    _write(tmp_path, "pkg/sub/__init__.py", "")
    _write(tmp_path, "pkg/sub/entry.py",
           "from .a import f\n"
           "def g():\n"
           "    from pkg.sub import late\n"        # function-local, module form
           "    from .. import hub\n")             # leaves the subtree
    _write(tmp_path, "pkg/sub/a.py", "import pkg\nfrom . import b\n")
    _write(tmp_path, "pkg/sub/b.py", "")
    _write(tmp_path, "pkg/sub/late.py", "")
    _write(tmp_path, "pkg/sub/unrelated.py", "from .a import f\n")
    return pkg


def test_closure_follows_relative_and_function_local_imports(graph_mod, toy):
    g = graph_mod.ImportGraph(toy)
    got = {g.module_name(p) for p in g.closure([toy / "sub" / "entry.py"], within="pkg.sub.")}
    assert got == {"pkg.sub.entry", "pkg.sub.a", "pkg.sub.b", "pkg.sub.late"}


def test_closure_without_confinement_leaves_the_subtree_but_skips_init_hubs(graph_mod, toy):
    g = graph_mod.ImportGraph(toy)
    got = {g.module_name(p) for p in g.closure([toy / "sub" / "entry.py"])}
    assert {"pkg.hub", "pkg.far"} <= got            # reached through ``from .. import hub``
    assert "pkg" not in got and "pkg.sub" not in got   # package __init__ never included
    assert "pkg.sub.unrelated" not in got            # an importer is not a dependency


def test_unparseable_module_is_a_leaf_not_a_crash(graph_mod, tmp_path):
    _write(tmp_path, "pkg/__init__.py", "")
    _write(tmp_path, "pkg/ok.py", "from . import bad\n")
    _write(tmp_path, "pkg/bad.py", "def (:\n")
    g = graph_mod.ImportGraph(tmp_path / "pkg")
    got = {g.module_name(p) for p in g.closure([tmp_path / "pkg" / "ok.py"])}
    assert got == {"pkg.ok", "pkg.bad"}
