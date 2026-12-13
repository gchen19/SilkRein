"""SR-3124 — a pinned-digest test is selected through ANY number of imports.

PR SR-3121 changed ``authoring/impedance_coupon.py`` and the line models under
it. ``tests/test_panel_coupons_side_2711.py`` pins the sha256 of five emitted
panels whose coupon widths that code solves, but it imports only
``authoring.panelize`` and ``authoring.panel_coupons``; the selector stopped at
direct importers, so neither PR lane ran it and the pins went red on a later
push. Decision on the issue: always select the tests that carry a pinned
digest when a module they reach transitively changes.

Three things are held here: the SR-3121 case itself, the graph (function-local
imports, package hubs, test helpers, ``git ls-files`` and not a directory
walk), and the CLASSIFICATION — a test that pins a digest must not be able to
fall outside the scan without this file going red.
"""
from __future__ import annotations

import ast
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.util.product_tree import product_files

_PROJECT_DIR = Path(__file__).resolve().parent.parent      # …/kicad_mcp
_REPO = _PROJECT_DIR.parent
_GITHUB = _REPO / ".github"
_TESTS = _PROJECT_DIR / "tests"

_MISSED = "tests/test_panel_coupons_side_2711.py"

# The product modules of SR-3121's first head (faa6e8e0..251064c2), as paths
# below a product root: where each lives today comes from the product tree.
_DIFF_3121 = (
    "analysis/impedance.py", "analysis/line_models.py", "analysis/rf_rules.py",
    "analysis/single_ended_line.py", "analysis/tline.py",
    "authoring/board_spec_impedance.py", "authoring/diff_pair_impedance.py",
    "authoring/distributed_elements.py", "authoring/impedance_coupon.py",
    "authoring/impedance_width.py", "fab_stackup.py",
    "openems/chip_antenna_static.py", "openems/ifa_geometry.py",
    "openems/run_coupled.py", "tools/fab.py", "tools/signal_integrity.py",
    "tools/synthesis.py",
)


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sel():
    return _load(_GITHUB / "ci_affected.py", "_ci_affected_under_test_3124")


@pytest.fixture(scope="module")
def pinned_mod():
    return _load(_GITHUB / "ci_pinned.py", "_ci_pinned_under_test_3124")


@pytest.fixture(scope="module")
def graph(pinned_mod):
    return pinned_mod.ReachGraph(_REPO)


def _select(sel, monkeypatch, changed: list[str], *, defer: bool = False) -> list[str]:
    monkeypatch.setattr(sel, "changed_files", lambda base, head: changed)
    if defer:
        monkeypatch.delenv("CI_AFFECTED_NO_DEFER", raising=False)
    else:
        monkeypatch.setenv("CI_AFFECTED_NO_DEFER", "1")
    out: list[str] = []
    monkeypatch.setattr(sel.sys, "stdout", type("W", (), {"write": out.append})())
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    assert sel.main() == 0
    return "".join(out).split()


def _today(below_root: str) -> str:
    """Repo-relative path of the file that holds a product module's code now."""
    return product_files()[below_root].resolve().relative_to(_REPO).as_posix()


# --- the acceptance: the SR-3121 case ---------------------------------------------

def test_impedance_coupon_alone_selects_the_panel_hash_test(sel, monkeypatch):
    got = _select(sel, monkeypatch, [_today("authoring/impedance_coupon.py")])
    assert got != ["FULL"]
    assert _MISSED in got, (
        "a change to authoring/impedance_coupon.py must select the test that "
        "pins the sha256 of the panels it sizes (SR-3124)")


def test_the_3121_diff_reaches_the_panel_hash_test(sel):
    """The pass itself, on all 17 modules (the whole selector on that diff is
    ~500 files and most of a minute; the single-module case above runs it)."""
    assert _MISSED in sel.pinned_digest_reach([_today(p) for p in _DIFF_3121])


def test_it_is_the_transitive_pass_that_selects_it(sel, monkeypatch):
    """Not vacuous: without the SR-3124 pass the same diff still misses it, so
    the selection above is this pass and not a direct import that crept in."""
    monkeypatch.setattr(sel, "pinned_digest_reach", lambda files: set())
    got = _select(sel, monkeypatch, [_today("authoring/impedance_coupon.py")])
    assert _MISSED not in got


def test_the_chain_to_impedance_coupon_is_more_than_one_import(pinned_mod, graph):
    changed = _today("authoring/impedance_coupon.py")
    reach = pinned_mod.pinned_reach(_REPO, [changed], graph)
    chain = reach[_MISSED]
    assert chain[0] == "tests.test_panel_coupons_side_2711"
    assert chain[-1] == graph.node_of(changed)
    assert len(chain) >= 3, chain


# --- nothing existing is weakened -------------------------------------------------

@pytest.mark.parametrize("below_root", ["authoring/impedance_coupon.py", "sexpr.py"])
def test_the_pass_only_adds(sel, pinned_mod, graph, monkeypatch, below_root):
    changed = [_today(below_root)]
    with_pass = set(_select(sel, monkeypatch, changed))
    monkeypatch.setattr(sel, "pinned_digest_reach", lambda files: set())
    without = set(_select(sel, monkeypatch, changed))
    assert without <= with_pass
    added = with_pass - without
    pinned = set(pinned_mod.pinned_tests(_REPO, graph).values())
    assert added <= pinned, sorted(added - pinned)


def test_a_pinned_selection_is_never_cost_deferred(sel, monkeypatch):
    ledger = _load(_GITHUB / "ci_expensive.py", "_ci_expensive_3124").expensive_files()
    costly = min(ledger)
    monkeypatch.setattr(sel, "pinned_digest_reach", lambda files: {costly})
    got = _select(sel, monkeypatch, ["README.md"], defer=True)
    assert got == [costly]


def test_a_diff_with_no_python_builds_no_graph(pinned_mod, monkeypatch):
    def boom(*a, **k):
        pytest.fail("graph built for a diff with no .py in it")
    monkeypatch.setattr(pinned_mod, "ReachGraph", boom)
    monkeypatch.setattr(pinned_mod, "tracked_py", boom)
    assert pinned_mod.pinned_reach(_REPO, [
        "LIMITATIONS.md", "kicad_mcp/tests/goldens/sch_gd_emit/x.canon.sch",
        "evals/report.py", ".github/workflows/pr.yml"]) == {}


@pytest.mark.parametrize("script", ["ci_pinned.py", "ci_affected.py"])
def test_the_selector_scripts_select_this_file(sel, monkeypatch, script):
    got = _select(sel, monkeypatch, [f".github/{script}"])
    assert "tests/test_ci_affected_pinned_3124.py" in got


# --- the classification ------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "import hashlib\n",
    "assert h.hexdigest() == want\n",
    "digest = sha256(data)\n",
    "from hashlib import blake2b\n",
    "assert zlib.crc32(blob) == 1234\n",
    'PIN = "6c9e0910148d156235d4108388aa1e57"\n',
    "PIN = '6C9E0910148D156235D4108388AA1E5777B7224AD0376D25C0E89444FD365393'\n",
    "# ci-affected: pinned-digest\nassert out.read_bytes() == golden.read_bytes()\n",
])
def test_carries_pinned_digest_accepts(pinned_mod, text):
    assert pinned_mod.carries_pinned_digest(text)


@pytest.mark.parametrize("text", [
    "assert a.read_bytes() == b.read_bytes()\n",       # byte identity, no digest: opt in
    "base_sha = merge_base()\n",
    'uuid = "6c9e0910-148d-1562-35d4-108388aa1e57"\n',
    'short = "deadbeefdeadbeef"\n',
    "x = '0123456789abcdefg0123456789abcdefg'\n",      # not hex
])
def test_carries_pinned_digest_rejects(pinned_mod, text):
    assert not pinned_mod.carries_pinned_digest(text)


_HEX = re.compile(r"[0-9a-fA-F]{32,}")
_HASH_CALLS = {"hexdigest", "digest", "crc32", "adler32"}
_HASH_MODULES = {"hashlib", "zlib", "hmac", "binascii"}


def _node_hashes(node: ast.AST) -> str | None:
    why = None
    if isinstance(node, ast.Import):
        if any(a.name.split(".")[0] == "hashlib" for a in node.names):
            why = "imports hashlib"
    elif isinstance(node, ast.ImportFrom):
        if (node.module or "").split(".")[0] == "hashlib":
            why = "imports from hashlib"
        elif node.module in _HASH_MODULES and any(a.name in _HASH_CALLS for a in node.names):
            why = f"imports a checksum from {node.module}"
    elif isinstance(node, ast.Attribute):
        if node.attr in _HASH_CALLS - {"digest"}:
            why = f".{node.attr}"
    elif isinstance(node, ast.Call):
        if (isinstance(node.func, ast.Attribute) and node.func.attr == "digest"
                and not node.args):
            why = ".digest()"
    elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
            and _HEX.fullmatch(node.value):
        why = "a stored hex literal"
    return why


def _ast_says_it_hashes(tree: ast.AST) -> str | None:
    """An independent reading of a test file: why it pins a digest, or None.

    Deliberately not the scan's regexes. It reads the parsed module: an import
    of ``hashlib``, a call to a digest method, or a string constant that is
    nothing but 32+ hex digits.
    """
    return next((why for why in map(_node_hashes, ast.walk(tree)) if why), None)


def test_every_test_file_that_hashes_is_classified(pinned_mod, graph):
    """The guard on the classification: read each test file's AST and, if it
    hashes or stores a digest, the text scan must classify it. A new spelling
    the scan does not know lands here instead of silently outside the set."""
    pinned = set(pinned_mod.pinned_tests(_REPO, graph).values())
    hashing: dict[str, str] = {}
    for path in sorted(p for p in graph.modules().values()
                       if p.parent == graph.tests_dir and p.name.startswith("test_")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        why = _ast_says_it_hashes(tree)
        if why:
            hashing[f"tests/{path.name}"] = why
    missed = {t: why for t, why in hashing.items() if t not in pinned}
    assert not missed, (
        "these test files hash or store a digest but ci_pinned does not "
        f"classify them as pinned-digest (SR-3124): {missed}")
    # …and the oracle is not empty-handed: it finds the SR-3121 file and about
    # half of what the scan finds (27 of 50 when written). The rest name a
    # digest without computing one — ``manifest["sha256"]``, a result's
    # ``stackup_sha256`` field — which the issue's ``sha256`` needle includes.
    assert _MISSED in hashing
    assert len(hashing) >= 20, (len(hashing), len(pinned))


def test_the_pinned_set_is_the_issue_sized_minority(pinned_mod, graph):
    """"Few enough to run": the set is a small part of the suite. If this
    trips, the scan has widened (or the suite changed shape) and the cost in
    the PR that added it no longer holds — re-measure before raising it."""
    pinned = pinned_mod.pinned_tests(_REPO, graph)
    n_tests = sum(1 for p in graph.modules().values()
                  if p.parent == graph.tests_dir and p.name.startswith("test_"))
    assert "tests.test_panel_coupons_side_2711" in pinned
    assert 20 <= len(pinned) <= 0.10 * n_tests, (len(pinned), n_tests)


# --- the tree is what git lists, not what a walk finds -------------------------------

def test_graph_nodes_are_exactly_what_git_lists(pinned_mod, graph):
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--",
         "kicad_mcp/kicad_mcp", "packages", "kicad_mcp/tests"],
        capture_output=True, text=True, cwd=_REPO, check=True).stdout.splitlines()
    files = {(_REPO / rel) for rel in listed if rel.endswith(".py")}
    nodes = set(graph.modules().values())
    assert nodes <= files
    assert not any(".claude" in p.parts for p in nodes)
    # every product file the gates read is a node
    product = {p.resolve() for p in product_files().values()}
    assert product <= {p.resolve() for p in nodes}, sorted(
        str(p) for p in product - {q.resolve() for q in nodes})[:5]


def test_listing_failure_is_loud_not_empty(pinned_mod, tmp_path):
    with pytest.raises(SystemExit, match="ci_pinned"):
        pinned_mod.tracked_py(tmp_path, "kicad_mcp")        # not a git repo


# --- the graph, on a synthetic checkout ----------------------------------------------

def _write(root: Path, rel: str, text: str = "") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


_PKG = "kicad_mcp/kicad_mcp/"
_T = "kicad_mcp/tests/"


@pytest.fixture()
def toy(tmp_path):
    """tests/test_pin.py pins a digest and reaches ``deep`` four ways removed:
    test -> tests helper -> package hub attribute -> function-local import."""
    r = tmp_path
    _write(r, _PKG + "__init__.py")
    _write(r, _PKG + "authoring/__init__.py", "from .builder import build\n")
    _write(r, _PKG + "authoring/builder.py",
           "def build():\n"
           "    from ..analysis import model\n"            # function-local
           "    return model.solve()\n")
    _write(r, _PKG + "analysis/__init__.py")
    _write(r, _PKG + "analysis/model.py", "from . import deep\n")
    _write(r, _PKG + "analysis/deep.py", "x = 1\n")
    _write(r, _PKG + "analysis/unrelated.py", "y = 2\n")
    _write(r, _PKG + "leaf.py", "z = 3\n")
    _write(r, _T + "__init__.py")
    _write(r, _T + "util/__init__.py")
    _write(r, _T + "util/build_helper.py", "from kicad_mcp.authoring import build\n")
    _write(r, _T + "bare_helper.py", "import kicad_mcp.leaf\n")
    _write(r, _T + "test_pin.py",
           "import hashlib\nfrom tests.util.build_helper import build\n"
           "def test_x():\n    assert hashlib.sha256(build()).hexdigest() == 'ab'\n")
    _write(r, _T + "test_pin_relative.py",
           "from .util import build_helper\nPIN = '" + "ab" * 32 + "'\n")
    _write(r, _T + "test_pin_bare.py",
           "import bare_helper\n# ci-affected: pinned-digest\n")
    _write(r, _T + "test_pin_on_other_test.py",
           "from tests.test_pin import test_x\nimport hashlib\n")
    _write(r, _T + "test_plain.py", "from tests.util.build_helper import build\n")
    _write(r, _T + "test_pin_elsewhere.py",
           "import hashlib\nfrom kicad_mcp.analysis import unrelated\n")
    # ignored by git, and a nested checkout: neither may become a node
    _write(r, ".gitignore", "scratch/\n.claude/\n")
    _write(r, _T + "scratch/test_ignored.py", "import hashlib\nimport kicad_mcp.analysis.deep\n")
    _write(r, ".claude/worktrees/w/" + _T + "test_nested.py",
           "import hashlib\nimport kicad_mcp.analysis.deep\n")
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    # written after ``git add``: untracked, not ignored — a WORKTREE diff sees it
    _write(r, _T + "test_pin_untracked.py", "import hashlib\nimport kicad_mcp.analysis.model\n")
    return r


def test_toy_reach_follows_helpers_hubs_and_function_local_imports(pinned_mod, toy):
    reach = pinned_mod.pinned_reach(toy, [_PKG + "analysis/deep.py"])
    assert set(reach) == {
        "tests/test_pin.py", "tests/test_pin_relative.py",
        "tests/test_pin_on_other_test.py", "tests/test_pin_untracked.py"}
    assert reach["tests/test_pin.py"] == [
        "tests.test_pin", "tests.util.build_helper", "kicad_mcp.authoring",
        "kicad_mcp.authoring.builder", "kicad_mcp.analysis.model",
        "kicad_mcp.analysis.deep"]


def test_toy_unpinned_test_on_the_same_path_is_not_selected(pinned_mod, toy):
    """The pass is for pinned-digest tests only; the full closure is the
    option the decision turned down."""
    reach = pinned_mod.pinned_reach(toy, [_PKG + "analysis/deep.py"])
    assert "tests/test_plain.py" not in reach
    assert "tests/test_pin_elsewhere.py" not in reach        # pinned, does not reach


def test_toy_ignored_and_nested_checkouts_are_not_nodes(pinned_mod, toy):
    g = pinned_mod.ReachGraph(toy)
    names = set(g.modules())
    assert "tests.scratch.test_ignored" not in names
    assert not any("nested" in n or "claude" in n for n in names)
    assert "tests.test_pin_untracked" in names


def test_toy_bare_helper_import_and_changed_helper(pinned_mod, toy):
    assert set(pinned_mod.pinned_reach(toy, [_PKG + "leaf.py"])) == {"tests/test_pin_bare.py"}
    # a changed tests helper is a changed module too
    got = set(pinned_mod.pinned_reach(toy, [_T + "util/build_helper.py"]))
    assert got == {"tests/test_pin.py", "tests/test_pin_relative.py",
                   "tests/test_pin_on_other_test.py"}
    # …and so is a changed test file another pinned test imports from
    assert "tests/test_pin_on_other_test.py" in pinned_mod.pinned_reach(
        toy, [_T + "test_pin.py"])


def test_toy_package_named_only_as_a_path_is_not_an_edge(pinned_mod, toy):
    """``import kicad_mcp.leaf`` runs ``kicad_mcp/__init__`` but takes nothing
    from it; ``from kicad_mcp.analysis import unrelated`` names a submodule.
    Neither makes the package's ``__init__`` a dependency."""
    g = pinned_mod.ReachGraph(toy)
    assert g.deps("tests.bare_helper") == {"kicad_mcp.leaf"}
    assert g.deps("tests.test_pin_elsewhere") == {"kicad_mcp.analysis.unrelated"}
    assert g.deps("tests.util.build_helper") == {"kicad_mcp.authoring"}
    assert pinned_mod.pinned_reach(toy, [_PKG + "analysis/__init__.py"]) == {}


def test_toy_deleted_or_unknown_changed_path_reaches_nothing(pinned_mod, toy):
    assert pinned_mod.pinned_reach(toy, [_PKG + "gone.py", "docs/x.py"]) == {}


def test_statement_walk_finds_what_ast_walk_finds(pinned_mod, graph):
    """``_import_statements`` descends statement blocks only; on every module
    of the tree it must return exactly the imports ``ast.walk`` does."""
    checked = 0
    for path in graph.modules().values():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        want = {id(n) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))}
        got = {id(n) for n in pinned_mod._import_statements(tree)}
        assert got == want, path
        checked += 1
    assert checked > 1000


def test_cli_prints_the_chain(pinned_mod, capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["ci_pinned.py"])
    assert pinned_mod.main([_today("authoring/impedance_coupon.py")]) == 0
    out = capsys.readouterr().out
    assert _MISSED in out and " -> " in out
