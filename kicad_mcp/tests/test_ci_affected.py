"""Regression tests for ``.github/ci_affected.py`` — the smoke-tier selector.

The selector had none, which is how SR-876's two blind spots survived: a package
``__init__.py`` and a ``tests/`` helper module each mapped to ZERO tests, and
because the same selector feeds BOTH ci.yml (push) and pr.yml (the PR gate),
both lanes went green having run nothing.

The property under test is one-directional. Over-selection is safe — it costs
wall clock. Under-selection is a lane that asserts nothing while reporting
success, so every case here asserts "at least these files are selected", never
"exactly these".
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PROJECT_DIR = Path(__file__).resolve().parent.parent      # …/kicad_mcp
_SELECTOR = _PROJECT_DIR.parent / ".github" / "ci_affected.py"


def _load_selector():
    spec = importlib.util.spec_from_file_location("_ci_affected_under_test", _SELECTOR)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sel():
    if not _SELECTOR.exists():
        pytest.skip(f"selector not present at {_SELECTOR}")
    return _load_selector()


def _select(sel, monkeypatch, changed: list[str]) -> list[str]:
    """Run the selector's mapping over a synthetic changed-file list.

    ``main()`` resolves test paths relative to the CWD (it is documented as
    running from ``kicad_mcp/``), so pin that rather than depending on where
    pytest was invoked.
    """
    monkeypatch.setattr(sel, "changed_files", lambda base, head: changed)
    monkeypatch.chdir(_PROJECT_DIR)
    out: list[str] = []
    monkeypatch.setattr(sel.sys, "stdout", type("W", (), {"write": out.append})())
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    rc = sel.main()
    assert rc == 0
    return "".join(out).split()


# --- the two SR-876 blind spots ------------------------------------------------

def test_package_init_selects_the_tests_that_import_the_package(sel, monkeypatch):
    """``authoring/__init__.py`` defines ``build_project``. It selected nothing."""
    got = _select(sel, monkeypatch, ["kicad_mcp/kicad_mcp/authoring/__init__.py"])
    assert got, "a package __init__.py must not map to zero tests"
    assert "tests/test_build_project_multiunit.py" in got


def test_quoting_init_selects_the_quoting_tests(sel, monkeypatch):
    """726 lines of real code — and the narrowest case, so it also guards
    against 'fix it by returning FULL for every __init__'."""
    got = _select(sel, monkeypatch, ["kicad_mcp/kicad_mcp/quoting/__init__.py"])
    assert "tests/test_quote_spec.py" in got
    assert len(got) < 100, f"expected a narrow selection, got {len(got)}"


def test_tests_util_helper_selects_its_importers(sel, monkeypatch):
    """``tests/util/fixture_pool.py`` is the shared audit-corpus builder."""
    got = _select(sel, monkeypatch, ["kicad_mcp/tests/util/fixture_pool.py"])
    for expected in (
        "tests/test_audit_bbox.py",
        "tests/test_audit_cross_sheet.py",
        "tests/test_audit_placement_optimization.py",
        "tests/test_audit_trace_vs_body.py",
    ):
        assert expected in got, f"{expected} imports fixture_pool but was not selected"


def test_bare_import_helper_selects_its_importers(sel, monkeypatch):
    """``lt3045_build.py`` is reached as ``import lt3045_build``, not a package
    path — the stem needle has to cover that form too."""
    got = _select(sel, monkeypatch, ["kicad_mcp/tests/lt3045_build.py"])
    assert any("test_datasheet" in g or "test_sch_gd_label_grouping" in g for g in got), got


# --- the SR-1168 blind spot: .py trees outside the importable package ----------

def test_evals_run_scenario_selects_the_evals_grade_tests(sel, monkeypatch):
    """SR-1168's close condition.

    ``evals/run_scenario.py`` is ~1k lines of real product code driving every
    eval run, and ``tests/test_evals_grade.py`` exists precisely to exercise it
    — but ``evals/`` is neither of the mapping's two ``.py`` roots, so the file
    fell through to "anything else -> no test impact" and selected NOTHING.
    Because pr.yml uses this same selector, an ``evals/``-only PR went green
    having run zero of its own tests (PR SR-1167 was covered only by accident:
    it also edited the test file, which maps to itself).
    """
    got = _select(sel, monkeypatch, ["evals/run_scenario.py"])
    assert got, "evals/run_scenario.py must not map to zero tests"
    assert "tests/test_evals_grade.py" in got


def test_evals_grade_and_report_select_their_tests(sel, monkeypatch):
    """The sibling eval modules, reached the same ``sys.path`` way."""
    assert "tests/test_evals_grade.py" in _select(sel, monkeypatch, ["evals/grade.py"])
    assert "tests/test_evals_report.py" in _select(sel, monkeypatch, ["evals/report.py"])


def test_the_selector_itself_selects_its_own_regression_tests(sel, monkeypatch):
    """``.github/ci_affected.py`` used to map to nothing — including this file.

    A selector whose own tests it cannot select is the purest form of the bug
    it is supposed to prevent.
    """
    got = _select(sel, monkeypatch, [".github/ci_affected.py"])
    assert "tests/test_ci_affected.py" in got
    assert "tests/test_ci_affected_fixtures.py" in got


def test_github_helpers_select_their_tests(sel, monkeypatch):
    """``ci_deselect.py`` and ``ci_expensive.py`` have tests that reach them by
    FILE PATH, not by import — the filename needle covers it."""
    assert "tests/test_ci_expensive_ledger.py" in _select(
        sel, monkeypatch, [".github/ci_expensive.py"])
    assert "tests/test_ci_deselect_ledger.py" in _select(
        sel, monkeypatch, [".github/ci_deselect.py"])


def test_scripts_tree_selects_its_tests(sel, monkeypatch):
    """``scripts/`` is the third unmapped tree with real dependants."""
    assert "tests/test_sch_gd_scorecard.py" in _select(
        sel, monkeypatch, ["scripts/sch_gd_scorecard.py"])
    # (SR-1732 deleted the legacy-writer test that used to import
    # roundtrip_solar_charger_inference; render_nogold_wiring has live dependants.)
    got = _select(sel, monkeypatch, ["scripts/render_nogold_wiring.py"])
    assert "tests/test_rank_wrap.py" in got


def test_script_root_selection_stays_narrow(sel, monkeypatch):
    """Guards the fix against the lazy version of itself.

    The bare module stem — what the ``tests/`` helper rule uses — would be a
    disaster out here: ``grade`` and ``report`` are English words that occur
    in a third of the suite, so a stem-only rule would turn every
    ``evals/grade.py`` touch into a de facto FULL. Every SCRIPT_ROOTS file
    measured under SR-1168 selected at most 5 files. ``evals/grade.py`` has since
    gained real dependants, 16 with #117's, while a stem-only rule would select
    99 for it and 431 for ``evals/report.py``, so a ceiling of 25 still
    catches the regression this guards against.
    """
    for changed in (".github/ci_deselect.py", "evals/grade.py", "evals/report.py",
                    "scripts/sch_gd_scorecard.py"):
        got = _select(sel, monkeypatch, [changed])
        assert len(got) <= 25, f"{changed} selected {len(got)} files: {got}"


def test_unmapped_scratch_trees_still_select_nothing(sel, monkeypatch):
    """Audited under SR-1168: zero of ``experiments/``, ``renders/`` and
    ``design/``'s 58 tracked ``*.py`` files is referenced by any test, so they
    stay out of the mapping rather than being swept in for symmetry."""
    assert _select(sel, monkeypatch, ["experiments/greenfield_sch/build_mcu.py"]) == []
    assert _select(sel, monkeypatch, ["renders/router_comparison-2026-06-20/bench_k1.py"]) == []


# --- properties that must not regress ---------------------------------------

def test_ordinary_module_still_maps(sel, monkeypatch):
    # sch_writer's code lives in silkroute-schematic (SR-3090), and the legacy
    # ``authoring`` package that re-exports ``build_sch`` is a shim of
    # silkroute-authoring's since SR-3092: a change to the code is a change there.
    got = _select(sel, monkeypatch, [
        "packages/silkroute-schematic/src/silkroute/schematic/authoring/sch_writer.py"])
    assert "tests/test_trace_solver_emit.py" in got


def test_changed_test_file_selects_itself(sel, monkeypatch):
    got = _select(sel, monkeypatch, ["kicad_mcp/tests/test_audit_bbox.py"])
    assert "tests/test_audit_bbox.py" in got


def test_broad_file_still_escalates_to_full(sel, monkeypatch):
    assert _select(sel, monkeypatch, ["kicad_mcp/pyproject.toml"]) == ["FULL"]
    assert _select(sel, monkeypatch, ["kicad_mcp/tests/conftest.py"]) == ["FULL"]


def test_non_test_relevant_change_selects_nothing(sel, monkeypatch):
    assert _select(sel, monkeypatch, ["README.md", "design/foo.md"]) == []


def test_only_existing_paths_are_emitted(sel, monkeypatch):
    got = _select(sel, monkeypatch, ["kicad_mcp/kicad_mcp/authoring/sch_writer.py"])
    assert all((_PROJECT_DIR / p).exists() for p in got)


def test_selector_is_importable_by_the_ci_interpreter():
    """The lanes invoke it as a script; a syntax error there is a dead gate."""
    assert _SELECTOR.exists()
    code = compile(_SELECTOR.read_text(), str(_SELECTOR), "exec")
    assert code is not None
