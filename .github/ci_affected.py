#!/usr/bin/env python3
"""Map a push's changed files -> the pytest targets the smoke tier runs.

The per-push smoke gate (ci.yml) runs only the tests a push actually affects,
so scratch commits finish in seconds instead of paying the full ~2h20m fast
suite. We select by static diff mapping (NOT testmon: coverage tracing makes
its cold-start seed take >3h on this suite, which never completes under a job
timeout).

⚠ pr.yml uses this SAME selector — it does NOT run the full fast suite (this
docstring claimed it did until SR-719). So a diff this mapping misses is unseen
by BOTH lanes, not just the push lane; that is exactly how a tool-adding PR went
green while the omission surfaced later on someone else's PR (SR-703). Anything
that must never be missed belongs in an always-run step (see the tool-group
coverage canary in ci.yml/pr.yml), not in this mapping.

Prints ONE of:
  * a space-separated list of ``tests/…`` paths  -> run exactly these
  * the literal token ``FULL``                    -> broad change; run the whole
                                                     fast suite
  * nothing (empty)                               -> no test-relevant change;
                                                     caller runs only the
                                                     collection-sanity gate

Mapping (paths are repo-relative from ``git diff``; the importable package is
nested at ``kicad_mcp/kicad_mcp`` -> dotted ``kicad_mcp.*``; tests live at
``kicad_mcp/tests``):

  * ``kicad_mcp/tests/test_*.py`` changed       -> that test file
  * ``kicad_mcp/tests/**/*.py`` (a HELPER, not a ``test_*``) changed
      -> test files that reference it by module stem (SR-876). Covers
      ``tests/util/fixture_pool.py`` & friends, which mapped to NOTHING.
  * ``kicad_mcp/kicad_mcp/**/*.py`` changed      -> test files that import the
      module (matched on its dotted path / ``parent import stem`` form) plus any
      ``test_<stem>.py``. Includes package ``__init__.py`` (SR-876): those carry
      real code here and were excluded by name, so a change to any of the 29 of
      them selected nothing.
  * …and that module is RE-EXPORTED by a façade (SR-1664) -> also the tests that
      import the façade and mention a name the change can reach through it.
      The SR-604/SR-1663 splits leave the code in siblings no test imports
      (``placer_cascade``) behind a façade every test imports
      (``board_placer``); a sibling-only diff used to select few or no tests.
      The map is derived from the imports (``ci_facades.py``), not hand-kept.
  * a STANDALONE-SCRIPT tree's ``*.py`` changed — ``evals/**``, ``.github/**``,
      ``scripts/**`` (SR-1168) -> test files that reference it, plus any
      ``test_<stem>.py``. These trees are outside the importable package, so
      neither ``.py`` root above saw them and they mapped to ZERO tests, yet
      they hold real product/gate code with real tests: ``evals/run_scenario.py``
      (~1k lines, drives every eval run; ``tests/test_evals_grade.py``),
      ``evals/grade.py``, ``evals/report.py``, ``.github/ci_affected.py``
      (this file — its own regression tests were unreachable),
      ``.github/ci_deselect.py``, ``scripts/sch_gd_scorecard.py``,
      ``scripts/roundtrip_solar_charger_inference.py``. See
      :func:`_script_needles` for the import forms — these modules are reached
      off ``sys.path`` (``import run_scenario``) or by FILE PATH
      (``repo / "scripts" / "sch_gd_scorecard.py"``), not by dotted package
      import, so the ``PKG`` needles would not have matched even if the root did.
      Deliberately NOT covered: ``experiments/``, ``renders/``, ``design/`` —
      audited under SR-1168, zero of their 58 ``*.py`` files is referenced by any
      test (the apparent hits were substring artifacts, e.g. ``import auto``
      inside ``import auto_ports``).
  * a datasheet layout RECIPE changed (SR-1282)
      -> every test file that NAMES that part. ``authoring/recipes/library/
      <part>.json`` carries the verdict budgets the placement lane grades
      against; a recipe-only diff previously mapped to ZERO tests in both lanes.
  * a corpus FIXTURE's spec or committed golden changed (SR-904)
      -> every test file that NAMES that fixture. See
      :func:`fixtures_touched`: without this the affected set for a
      fixture-only change is derived from the test files the author already
      edited, so it cannot catch the dependent test they forgot.
  * ANY committed golden changed (SR-955)
      -> additionally, every test file that consumes the goldens WHOLESALE by
      globbing the directory (``GOLDEN_DIR.glob("*.canon.sch")`` & friends).
      Those files name no fixture, so the SR-904 name-based pass can never see
      them, and a combo/canon regen is precisely the change they are
      sensitive to.
  * the SCORER core changed (SR-1632) — the hand list ``SCORER_CORE`` plus, since
      SR-2485, every ``authoring/sch/`` module the scorer entry points
      (``boundary_score`` / ``boundary_score_api``) reach through their imports
      -> every fixture-lex gate (``diagnose(`` / ``score_schematic(`` / …). Those
      gates reach the scorer through ``corpus_render.diagnose`` and import none
      of its modules; a scorer sibling the hand list did not name (SR-2454's
      ``pair_classify``) selected none of them and reddened `main` (SR-2484).
  * the HIERARCHY core changed (SR-2436) — ``sch/hierarchy.py``,
      ``sch/cluster_sheet_planner.py``, ``sch/partition.py``,
      ``project_builder_stages.py`` (``_plan_sheets`` / ``_emit_schematic_multi``)
      -> every test file that gates a hierarchical build's PAGES: the
      ``goldens/sch_gd_emit/hier/<fixture>__<sheet>.canon.sch`` emit goldens
      (``test_hier_goldens.py``) and the cross_sheet audit. Those reach the
      hierarchy through ``build_project`` and import none of the four modules,
      so the import-needle pass never selected them; a hierarchical golden
      change maps to its ``<fixture>`` (the stem before ``__``) like a flat one.
  * a module the COMPOSER draws with changed (#1311) — anything below
      ``authoring/block_sheets/`` or ``authoring/rule_layout/`` (``COMPOSER_TREES``)
      -> every test file that calls ``check_sheets`` or ``compose_sheets``. Those
      reach most of the two packages through the composer's own imports only.
  * the board PLACER changed (#1276) — ``pcb/default_placer.py`` and every file of
      ``silkrein/layout/authoring/pcb/`` it reaches through its imports
      -> every test file that has a board placed without drawing its schematic
      (:func:`places_a_board`). Those build through ``build_project`` and import
      no placer module: #1273 changed ``default_placer.py`` to mend
      ``test_old_reference_text_1248.py``, and its CI did not run that file.
  * ANY product or test ``.py`` changed (SR-3124) -> additionally, every test
      file that CARRIES A PINNED DIGEST (``sha256`` / ``hexdigest`` / a stored
      hex literal — ``ci_pinned.carries_pinned_digest``) and reaches the changed
      module through its imports at ANY depth, function-local ones included.
      The passes above stop at a direct import; PR SR-3121 changed
      ``authoring/impedance_coupon.py`` and the five panel hashes pinned in
      ``tests/test_panel_coupons_side_2711.py`` (three imports away) ran in
      neither lane. Never cost-deferred. ``ci_pinned.py <changed paths>``
      prints each selected file with the import chain that reaches the diff.
  * a BROAD file (pyproject, root package __init__, tests/conftest) changed
      -> ``FULL`` (selection can't be trusted; run everything)
  * anything else (docs, renders, experiments, non-.py) -> no test impact

Best-effort by design: a missed edge just means the smoke gate skips a test the
PR fast suite will still catch. Never emits a test that doesn't exist on disk.

Usage (emitted paths are relative to ``kicad_mcp/``, which is where the caller
runs pytest; the script itself may be launched from anywhere — SR-1589):
    ci_affected.py <base_sha> <head_sha>
    ci_affected.py <base_sha> WORKTREE     # diff against the working tree
                                           # (local gate-train smoke mode)
"""
from __future__ import annotations

import functools
import os
import re
import subprocess
import sys
from pathlib import Path

# SR-1589 — every filesystem access here is anchored on these, NOT on the cwd.
# ``changed_files`` used to run ``git diff`` with ``cwd=".."`` and the test scan
# used ``Path("tests")``, both of which are only correct when the script is
# launched from ``kicad_mcp/`` (which is what CI does). Launched from the repo
# root — the natural place for ``python .github/ci_affected.py <base> <head>`` —
# ``..`` is the repo's PARENT, ``git diff`` failed against a non-repo, the
# failure was swallowed (``capture_output=True``, return code unchecked), and
# the script printed NOTHING. Per its own contract above, empty output means
# "no test-relevant change; run only the collection-sanity gate", so a selector
# that could not diff at all reported a clean bill of health. Two agents hit it
# on 2026-09-12.
ROOT = Path(__file__).resolve().parents[1]      # the repo root (<root>/.github/)
PROJ = ROOT / "kicad_mcp"                       # the project/working dir
TESTS_DIR = PROJ / "tests"

PKG_PREFIX = "kicad_mcp/"          # project dir (== working dir), repo-relative
PKG = "kicad_mcp/kicad_mcp/"       # importable package root, repo-relative
TESTS = "kicad_mcp/tests/"         # test dir, repo-relative
# SR-1168: standalone-script trees OUTSIDE the importable package that still hold
# real product/gate code with real tests. They are not importable as
# ``kicad_mcp.*`` — tests reach them off ``sys.path`` or by file path — so the
# PKG arm could never have covered them, and without this tuple an
# ``evals/``-only change selected NOTHING in BOTH the push and the PR lane.
SCRIPT_ROOTS = ("evals/", ".github/", "scripts/")
# Corpus fixture inputs (SR-904). A fixture is named by its spec DIRECTORY and by
# the basename of its committed goldens.
FIXTURES = "kicad_mcp/tests/datasets/hand_authored_references/"
# Datasheet layout RECIPES (SR-1282). Same signal as a fixture spec, and the same
# blind spot: a recipe is not ``test_*``, not under ``PKG``'s ``.py`` root, and
# not a golden — so a recipe-only diff selected NOTHING, in BOTH lanes.
#
# These are not inert data. A ``layout_considerations`` entry carries the VERDICT
# BUDGETS the datasheet-placement lane grades against — SR-1052 made ``loop_min``'s
# verdict hard at the budget, and SR-1076 was filed because a wrong one made the
# trustworthy hand gold read MISS against its own rule. SR-1145 changes exactly one
# such number and the selector dispatched zero tests for it.
#
# The file STEM is the part name, and tests name parts as quoted literals
# (``library_recipe("bq25622")``, ``_ctx("bq25622")``, GOLDS lists), so the SR-904
# needle machinery applies verbatim — no manifest to maintain. Verified: a
# ``bq25622.json`` diff selects test_bq25622_genuine / test_datasheet_intent /
# test_corpus_pipeline, and correctly does NOT select test_layout_considerations,
# whose GOLDS are lmr33630/ams1117/lm2662/max38641 and which never exercises it.
RECIPES = "kicad_mcp/kicad_mcp/authoring/recipes/library/"
GOLDENS = "kicad_mcp/tests/goldens/sch_gd_emit/"
GOLDEN_SUFFIXES = (".canon.sch", ".combo.json", ".score.json")
# SR-955: grep forms for a test file that consumes the golden set WHOLESALE by
# globbing the directory instead of naming fixtures. Covers every form in use:
# ``GOLDEN_DIR.glob("*.combo.json")`` (also as ``gh.GOLDEN_DIR.glob``) and a
# local ``golden_dir.glob("*.canon.sch")``. Matched against the same
# already-read test text as the other needle passes.
GOLDEN_GLOB_NEEDLES = (
    "GOLDEN_DIR.glob",
    'glob("*.canon.sch")',
    'glob("*.combo.json")',
    'glob("*.score.json")',
)

# SR-1632: the SCORER CORE. A pricing change here re-tiers violations on sheets
# nothing in the diff names, so every gate that asserts an EMITTED fixture's lex
# is affected — but those gates reach the scorer through the verification
# helpers (``corpus_render.diagnose``, ``invariants.shipped_lex``) and import no
# scorer module themselves, so the import-needle passes above never selected
# them. Twice in one day a pricing change landed green and reddened `main` on
# somebody else's PR: SR-1622 (SR-1547's new LETHAL) and SR-1632 (SR-1552's own-axis
# HARD, on test_sch_gd_led_indicator + test_sch_gd_window_comparator).
SCORER_CORE = (
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score.py",
    # SR-1978: its siblings — an edit to one alone must still select the lex gates
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_model.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_geometry.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_escalate.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_wires.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_pins.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_attach.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_sheet.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_pool.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_api.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_overlay.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool_from_geometry.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool_parser.py",
    # SR-1945: its siblings — an edit to one alone must still select the lex gates
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool_parser_libsym.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool_parser_sexpr.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool_parser_register.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool_parser_build.py",
    "kicad_mcp/kicad_mcp/schematic_inspect.py",
)
# SR-2485: …and everything those entry points REACH inside ``authoring/sch/``. The
# list above is exact-path and went stale as the scorer grew: SR-2454 changed
# ``pair_classify`` / ``glyph_pierce`` / ``power_glyph_ink`` (all called from
# ``score_pool``), none was listed, the lex pass never ran, and
# ``test_pierce_clear_126`` reddened `main` (SR-2484). The closure is derived from
# the imports (``ci_import_graph.py``) so a new scorer sibling is covered the day
# it is imported. Confined to ``authoring/sch/`` on purpose — see that module for
# why an unconfined closure is the whole package.
SCORER_ENTRIES = (
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score.py",
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_api.py",
)
SCORER_WITHIN = "kicad_mcp.authoring.sch."
_SCORER_TREE = "kicad_mcp/kicad_mcp/authoring/sch/"


def scorer_core(files: list[str] | None = None) -> set[str]:
    """Repo-relative product files whose change selects the lex gates (SR-1632, SR-2485).

    The hand list ``SCORER_CORE`` plus the import closure of ``SCORER_ENTRIES``
    within ``authoring/sch/``. When ``files`` is given and touches neither, the
    graph is not built (a diff outside the scorer tree costs nothing).
    """
    core = set(SCORER_CORE)
    if files is not None and not any(
            _legacy_path(f).startswith(_SCORER_TREE) for f in files):
        return core
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from ci_import_graph import ImportGraph
        # Inside the insert: ``for_tree`` imports its own sibling, ``product_tree``.
        graph = ImportGraph.for_tree(ROOT)       # moved code too (SR-3087)
    finally:
        sys.path.pop(0)
    reached = graph.closure([ROOT / e for e in SCORER_ENTRIES], within=SCORER_WITHIN)
    core.update(_legacy_path(p.resolve().relative_to(ROOT).as_posix()) for p in reached)
    return core


def _legacy_path(path: str) -> str:
    """The ``kicad_mcp/kicad_mcp/…`` path of a repo-relative product file.

    A file moved into ``packages/silkrein-*/src/silkrein/<pkg>/`` keeps its
    path below the root (SR-3087, ``product_tree.py``), so the hand lists here
    (``SCORER_CORE``, ``HIERARCHY_CORE``, ``_SCORER_TREE``) keep naming it by
    its legacy path and still match it after the move. Anything else is
    returned unchanged.
    """
    return _product_tree().legacy_path(path)


# How a fixture-lex gate reads a tier out of an emitted sheet. Grep forms, not
# imports: these tests call the verification helper, which imports the scorer.
LEX_GATE_NEEDLES = (
    "diagnose(",
    "shipped_lex(",
    "serialized_lex",
    "lex_tuple()",
    "score_schematic(",
)

# SR-2436: the HIERARCHY core. A multi-sheet build's PAGES — which sheets exist,
# what the real-estate planner splits them into, what each sub-sheet and the
# root carry — are decided here, and the gates that assert them
# (``tests/test_hier_goldens.py``'s ``goldens/sch_gd_emit/hier/`` emit goldens,
# ``tests/test_audit_cross_sheet.py``) reach the hierarchy through
# ``build_project`` and import none of these modules. SR-2389 measured the gap:
# a sub-sheet regressed for a month with no golden or guard carrying it.
HIERARCHY_CORE = (
    "kicad_mcp/kicad_mcp/authoring/sch/hierarchy.py",
    "kicad_mcp/kicad_mcp/authoring/sch/cluster_sheet_planner.py",
    "kicad_mcp/kicad_mcp/authoring/sch/partition.py",
    # ``_plan_sheets`` (the partitioner + auto-split planner + hierarchy
    # decision) and ``_emit_schematic_multi`` live here; file-level on purpose —
    # a function-level diff map would be a second thing to keep in step.
    "kicad_mcp/kicad_mcp/authoring/project_builder_stages.py",
)
# How a test gates a hierarchical build's pages. Grep forms, not imports.
HIER_GATE_NEEDLES = (
    "HIER_GOLDEN_DIR",
    "check_hier_golden(",
    'datasets" / "cross_sheet"',
    "datasets/cross_sheet",
)

# #1311: the COMPOSER. ``compose_sheets`` draws a project with every module of
# ``block_sheets``, and each block with ``rule_layout``. Its tests import the front
# of the package and a few submodules, so 21 of 33 modules of the one and 87 of 95
# of the other did not select ``test_block_sheets_719.py``, and #1230 merged without
# it. Whole directories and not an import closure: every module in them is there to
# be drawn with, and a new one is covered the day it is written.
COMPOSER_TREES = (
    "kicad_mcp/kicad_mcp/authoring/block_sheets/",
    "kicad_mcp/kicad_mcp/authoring/rule_layout/",
)
# How a test runs the composer. Grep forms, not imports: the call, so a file that
# only names the tool in a docstring is not one.
COMPOSER_GATE_NEEDLES = ("check_sheets(", "compose_sheets(")

# #1276: the board PLACER. Which parts stand where is decided by ``default_placer``
# and what it imports, and the tests that see it reach it through ``build_project`` and
# its like. The files are derived from the imports, as the scorer's are, and only
# those beside ``default_placer`` count: a spec parser is not the placer. Its caller in
# a build is added by name: that decides what is placed, and with which options.
PLACER_ENTRY = "authoring/pcb/default_placer.py"
PLACER_CALLER = "authoring/pcb/board_emit.py"
PLACER_TREE = "authoring/pcb/"
# A test that builds a board and no schematic: ``schematic=False``, as a keyword or in
# a dict of them, or an entry point that makes a board only. A test that draws the
# schematic too is left out: those are 46 of the suite's 47.5 test-hours (#306), and
# most of that time is the sheet's. They run on ``main``.
BOARD_BUILD_NEEDLE = re.compile(
    r"""\bschematic["']?\s*[=:]\s*False\b"""
    r"""|\b(?:build_pcb|plan_board|plan_placement|place_default)\(""")
# ...and has its parts placed: it says so, or its parts have no position, which a build
# places unasked (SR-1794). Of 30 files that do not say so, run with the placer's calls
# counted, the 11 without the word reached the placer and the 19 with it did not.
PLACED_NEEDLE = re.compile(
    r"""\bplace_board["']?\s*[=:]\s*True\b|\b(?:plan_placement|place_default)\(""")


def places_a_board(text: str) -> bool:
    """Whether a test file of this source has a board placed and draws no schematic (#1276)."""
    return bool(BOARD_BUILD_NEEDLE.search(text)
                and (PLACED_NEEDLE.search(text) or "at_mm" not in text))


def placer_core(files: list[str]) -> set[str]:
    """Repo-relative files of the board placer (#1276); empty, and no graph built, for
    a diff without a product file of ``authoring/pcb/``."""
    tree = _product_tree()
    if not any((tree.root_of_name(f) or ("", ""))[1].startswith(PLACER_TREE) for f in files):
        return set()
    tracked = tree.merged(ROOT, PLACER_TREE.rstrip("/"))    # a KeyError: one has moved
    entry, caller = (tracked[f[len(PLACER_TREE):]] for f in (PLACER_ENTRY, PLACER_CALLER))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from ci_import_graph import ImportGraph
        graph = ImportGraph.for_tree(ROOT)
    finally:
        sys.path.pop(0)
    beside = entry.resolve().parent
    reached = graph.closure([entry], within="kicad_mcp." + PLACER_TREE.replace("/", "."))
    return {p.resolve().relative_to(ROOT).as_posix() for p in (*reached, caller)
            if p.resolve().is_relative_to(beside)}


# Changing any of these invalidates per-file selection -> run the whole suite.
BROAD = {
    "kicad_mcp/pyproject.toml",
    "kicad_mcp/tests/conftest.py",
    "kicad_mcp/kicad_mcp/__init__.py",
}


def changed_files(base: str, head: str) -> list[str]:
    # head == "WORKTREE": diff base against the working tree (committed +
    # uncommitted changes) — used by the local gate-train smoke mode.
    cmd = ["git", "diff", "--name-only", base]
    if head != "WORKTREE":
        cmd.append(head)
    out = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
    if out.returncode != 0:
        # SR-1589: a selector that cannot diff must not report "nothing to run".
        # This used to be unchecked, so every git failure — a bad base sha, a
        # shallow clone without the merge base, a cwd outside the repo — came
        # back as an empty file list and therefore an empty selection, which the
        # caller reads as "no test-relevant change". Refusing loudly is the only
        # honest answer: the same blind-spot class as SR-876/SR-1168, procedural
        # rather than a mapping gap.
        raise SystemExit(
            f"ci_affected: `{' '.join(cmd)}` failed in {ROOT} "
            f"(rc={out.returncode}): {(out.stderr or '').strip()[:400]}")
    return [ln for ln in out.stdout.splitlines() if ln.strip()]


def _module_needles(prod_path: str) -> tuple[list[str], str]:
    """(import-forms to grep for, test_<stem>.py name) for a product file.

    prod_path is repo-relative, e.g. kicad_mcp/kicad_mcp/authoring/sch_gd/foo.py
    -> dotted kicad_mcp.authoring.sch_gd.foo ; parent 'sch_gd' ; stem 'foo'.

    A package ``__init__.py`` is the package's OWN module (SR-876): the file
    ``kicad_mcp/authoring/__init__.py`` is what ``import kicad_mcp.authoring``
    executes, and in this repo those files carry real code — 726 lines in
    ``quoting/__init__.py``, 127 in ``authoring/__init__.py`` (which defines the
    ``build_project`` entry point). It used to be excluded by name, so a change
    to any of the 29 of them selected NOTHING in either smoke lane. Drop the
    trailing ``__init__`` component and derive needles from the package path.

    A file that has moved into a ``packages/`` root (SR-3087) keeps its path
    below the root, and ``kicad_mcp.<that path>`` stays importable as an
    alias, so its needles are the ``silkrein.<pkg>.…`` name AND the legacy
    ``kicad_mcp.…`` one: the suite keeps importing the old names. That holds
    only while the legacy path is gone or an alias of THIS module: a package
    file whose legacy counterpart is still real code (a package's own
    ``__init__.py`` beside ``kicad_mcp/__init__.py``), or an alias of another
    moved module (``kicad_mcp/server.py`` is ``silkrein.server.server``, not
    a ``silkrein.core.server``), is a different module, and the legacy name
    would select tests that never import it.
    """
    tree = _product_tree()
    root_name, rel = tree.root_of_name(prod_path) or ("kicad_mcp",
                                                      prod_path[len(PKG):])
    parts = rel[:-3].split("/") if rel.endswith(".py") else rel.split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    legacy = ROOT / PKG / rel
    aliased = (root_name != "kicad_mcp"
               and (not legacy.is_file()
                    or tree.alias_target(legacy) == ".".join([root_name, *parts])))
    names = [root_name, "kicad_mcp"] if aliased else [root_name]
    root_tail = root_name.rpartition(".")[2]
    dotted = [".".join([n, *parts]) for n in names]
    stem = parts[-1] if parts else root_tail
    if parts:
        parent = parts[-2] if len(parts) >= 2 else root_tail
    else:
        parent = "kicad_mcp" if root_name == "kicad_mcp" else root_name.rpartition(".")[0]
    needles = [*dotted, f"{parent}.{stem}", _From(f"{parent} import {stem}")]
    if aliased and len(parts) == 1:
        needles += [f"kicad_mcp.{stem}", _From(f"kicad_mcp import {stem}")]
    return list(dict.fromkeys(needles)), f"test_{stem}.py"


def _product_tree():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import product_tree
    finally:
        sys.path.pop(0)
    return product_tree


def _facade_needles(prod_path: str) -> list[tuple[list[str], str, "re.Pattern[str]"]]:
    """Needles for the FAÇADES that re-export a changed product module (SR-1664).

    After a SR-604-style split the code lives in siblings no test imports
    (``placer_cascade``), behind a façade every test imports (``board_placer``).
    :func:`_module_needles` greps for the sibling's own import forms, finds
    nothing, and the lane goes green having run none of the module's suite.

    Each entry is ``(façade import needles, façade's test_<stem>.py, name
    regex)``: a test is selected when it imports the façade AND mentions a name
    the change can reach through it. See ``ci_facades.py`` for why the name
    filter exists and how the reachable set is closed over the siblings.
    """
    # Explicit path insert — same reason as ``ci_expensive`` below.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from ci_facades import ALL, FacadeIndex
    finally:
        sys.path.pop(0)
    out = []
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        index = FacadeIndex.for_tree(ROOT)       # moved code too (SR-3087)
    finally:
        sys.path.pop(0)
    for facade, names in sorted(index.facades_of(ROOT / prod_path).items()):
        names = sorted(n for n in names if n != ALL)
        if not names:
            continue
        needles, tname = _module_needles(facade.relative_to(ROOT).as_posix())
        out.append((needles, tname,
                    re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b")))
    return out


def _script_needles(script_path: str) -> tuple[list[str], str]:
    """(import-forms to grep for, ``test_<stem>.py``) for a SCRIPT_ROOTS file (SR-1168).

    Sibling of :func:`_module_needles`, but these trees are **not** importable
    packages, so the dotted ``kicad_mcp.a.b`` needle has no analogue that any
    test would contain. The forms actually in use in this repo's tests are:

      ``sys.path.insert(0, REPO/"evals"); import grade``   (bare, off sys.path)
      ``import run_scenario``                              (same, inside a test)
      ``_DESELECT = … / ".github" / "ci_deselect.py"``     (path handoff)
      ``bench = repo / "scripts" / "roundtrip_solar_charger_inference.py"``
      ``spec_from_file_location("ci_expensive", …/"ci_expensive.py")``

    so the needle set is the bare ``import <stem>`` / ``from <stem> import``
    forms, the ``<parent> import <stem>`` form, the full dotted path for
    completeness, and — the one that carries the path-handoff cases — the bare
    FILENAME ``<stem>.py``. The bare stem alone (what :func:`_helper_needles`
    uses for ``tests/``) is far too broad out here: stems like ``grade``
    and ``report`` are ordinary English words that appear in a third of the
    suite, which would turn every ``evals/grade.py`` touch into a de facto
    ``FULL``. Over-selection is the safe direction, but not that safe.
    """
    parts = script_path[:-3].split("/") if script_path.endswith(".py") \
        else script_path.split("/")
    stem = parts[-1]
    parent = parts[-2] if len(parts) >= 2 else ""
    # Whole words only (SR-3106): a plain substring ``import report`` also hit
    # ``import report_bga_escape``, and ``report.py`` hit ``drc_report.py``,
    # which pulled 19 unrelated tests into ``evals/report.py``'s selection.
    needles = [_Word(n) for n in (
        f"import {stem}",
        f"from {stem} import",
        f"{parent} import {stem}",
        ".".join(parts),
        f"{stem}.py",
    )]
    return needles, f"test_{stem}.py"


class _Word(str):
    """A needle that must match as a whole word: no identifier character
    directly before or after it (SR-3106). Every other needle is still a plain
    substring, whose prefix over-selection is deliberate."""

    __slots__ = ()


class _From(str):
    """A ``<parent> import <stem>`` needle that finds ``stem`` anywhere in the
    import's list of names (#1067). As a plain substring it saw the FIRST name
    only: ``from silkrein.route.autorouter import engines, hybrid`` was a test
    of ``engines`` and not of ``hybrid``. The substring still counts too, so
    nothing that was selected before is lost."""

    __slots__ = ()


_COMMENT = re.compile(r"#[^\n]*")
#: The names after ``import``: a parenthesised list, over any number of lines and
#: with comments, or the rest of the line and of its ``\\`` continuations.
_NAMES = r"(\((?:#[^\n]*\n|[^)#])*\)|(?:\\\n|[^\n])*)"


@functools.lru_cache(maxsize=None)
def _from_list(needle: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    parent, _, stem = needle.partition(" import ")
    return (re.compile(r"(?<!\w)" + re.escape(parent) + r"[ \t]+import\b[ \t]*" + _NAMES),
            re.compile(r"(?<!\w)" + re.escape(stem) + r"(?!\w)"))


def _has(text: str, needle: str) -> bool:
    """``needle in text``, on word boundaries for a :class:`_Word` and at any
    place in the list of names for a :class:`_From`."""
    if isinstance(needle, _Word):
        return re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", text) is not None
    if needle in text:
        return True
    if not isinstance(needle, _From):
        return False
    parent, _, stem = needle.partition(" import ")
    if stem not in text or f"{parent} " not in text:    # most files: no pattern search
        return False
    statement, name = _from_list(needle)
    return any(name.search(_COMMENT.sub("", m[1])) for m in statement.finditer(text))


def fixtures_touched(files: list[str]) -> set[str]:
    """Corpus fixture NAMES a diff touches — from the spec dir or the goldens.

    SR-904. Neither input class hit any existing branch: a fixture spec is under
    ``TESTS`` but is not named ``test_*``, and is not under ``PKG``; a committed
    golden is the same. So a fixture-only change selected NOTHING, and the
    smoke tier ran exactly the test files the author had already edited by hand.

    That is worse than a gap — it makes the affected set **self-fulfilling**: it
    can only ever run the tests the author already thought of, and is
    structurally incapable of catching the dependent test they forgot. Measured
    on SR-855's own diff, which put a red on ``main`` (SR-901)::

        $ python3 .github/ci_affected.py 3baf3057 e89eb16f
        tests/test_pierce_clear_126.py tests/test_sch_gd_scorecard.py

    — precisely the two files that PR hand-edited, while
    ``tests/test_rescue_body_overlap.py``, which parametrizes on the same
    fixture, was never selected and merged red.

    A GOLDEN counts as the same signal as a spec: a re-record is exactly when a
    fixture's emit has moved under every other test's feet.

    Sibling of SR-876, which fixed the same under-select class for package
    ``__init__.py`` and ``tests/`` helpers. Over-selection is the safe direction
    for a smoke selector; under-selection is what produces a green lane that
    asserted nothing.
    """
    out: set[str] = set()
    for f in files:
        if f.startswith(FIXTURES):
            rest = f[len(FIXTURES):].split("/")
            if len(rest) > 1 and rest[0]:
                out.add(rest[0])            # .../<fx>/spec.json -> <fx>
        elif _legacy_path(f).startswith(RECIPES) and f.endswith(".json"):
            out.add(Path(f).stem)           # .../library/<part>.json -> <part>
        elif f.startswith(GOLDENS):
            name = Path(f).name
            for suffix in GOLDEN_SUFFIXES:
                if name.endswith(suffix):
                    stem = name[: -len(suffix)]
                    out.add(stem)
                    # SR-2436: a hierarchical golden ``hier/<fx>__<sheet>.canon.sch``
                    # names its fixture before the ``__``; the tests that build
                    # the fixture quote ``<fx>``, never the page.
                    if "__" in stem:
                        fx = stem.split("__", 1)[0]
                        if fx:
                            out.add(fx)
                    break
    return out


def _fixture_needles(fixtures: set[str]) -> list[str]:
    """Grep forms for a fixture name. Corpus fixtures are always referenced as
    QUOTED string literals — ``@pytest.mark.parametrize("fx", [...])`` lists,
    ``load_spec("adp5052")``, dict keys — so quoting the name keeps the match
    precise without any manifest to maintain, and keeps a substring fixture name
    from dragging in its longer siblings."""
    return [f'"{fx}"' for fx in sorted(fixtures)] + [f"'{fx}'" for fx in sorted(fixtures)]


def _helper_needles(test_path: str) -> list[str]:
    """Grep forms for a NON-``test_*`` module under ``kicad_mcp/tests/`` (SR-876).

    These are test helpers, not product code and not test modules, so they hit
    neither existing branch and mapped to zero tests. ``tests/util/fixture_pool``
    is the shared ``spec.json -> build_project -> ObstaclePool`` entry point for
    the whole toy-fixture audit corpus (7 modules import it) and it sets four
    legacy experimental flags ON by default — editing it changes what those
    tests exercise, and nothing ran.

    The bare stem covers every import form in use here:
      ``from .util.fixture_pool import …``          (relative)
      ``from tests.util.optimizer_fixtures import`` (absolute)
      ``import lt3045_build as lt3045``             (bare)
      ``Path(__file__).parent / "_build_sch_subprocess.py"``  (path handoff)
    Over-selection is the safe direction for a smoke selector; under-selection
    is what produced a green lane that ran nothing.
    """
    parts = test_path[len(TESTS):].split("/")
    stem = parts[-1][:-3] if parts[-1].endswith(".py") else parts[-1]
    if stem == "__init__":
        # tests/util/__init__.py -> the package name itself ("util").
        stem = parts[-2] if len(parts) >= 2 else ""
    return [stem] if stem else []


def pinned_digest_reach(files: list[str]) -> set[str]:
    """``tests/…`` paths of the pinned-digest tests a diff reaches TRANSITIVELY
    (SR-3124). See ``ci_pinned.py`` for what "pinned digest" means and how the
    graph is built; nothing is listed or parsed for a diff with no ``.py``
    under a product root or ``tests/``."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from ci_pinned import pinned_reach
    finally:
        sys.path.pop(0)
    return set(pinned_reach(ROOT, files))


def composer_gates(files: list[str]) -> set[str]:
    """``tests/…`` paths of the tests that run the composer, when the diff changes
    a module it draws with (#1311); empty for any other diff."""
    if not any(f.endswith(".py") and _legacy_path(f).startswith(COMPOSER_TREES)
               for f in files):
        return set()
    return {f"tests/{tf.name}" for tf in TESTS_DIR.glob("test_*.py")
            if any(n in tf.read_text(encoding="utf-8", errors="ignore")
                   for n in COMPOSER_GATE_NEEDLES)}


# --- SR-1357: cost-aware smoke selection ---------------------------------------
# `ci_affected` answers a DEPENDENCY question ("what imports this?"). The smoke
# tier needs a SCHEDULING answer, and the two differ: a low-risk change to a
# widely-imported module correctly selects the whole slow tier. See
# `.github/ci_expensive.py` for the measured ledger and the wall-clock
# arithmetic (under `--dist=loadfile` one FILE is a hard lower bound on the
# job's wall time, so the expensive FILES are the critical path).
#
# Set CI_AFFECTED_NO_DEFER=1 to get the pre-SR-1357 selection back — the same
# escape hatch shape as the train's GATE_TRAIN_NO_DESELECT=1, and what the
# nightly parity lane wants.
def _defer_expensive(paths: list[str], direct: set[str]) -> tuple[list[str], list[tuple[str, float]]]:
    """Split `paths` into (kept, deferred). `direct` is never deferred."""
    if os.environ.get("CI_AFFECTED_NO_DEFER"):
        return paths, []
    # Explicit path insert, NOT a bare `import ci_expensive`: tests load this
    # module with importlib.spec_from_file_location, so sys.path[0] is pytest's
    # rootdir rather than this script's directory and the sibling would not
    # resolve.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from ci_expensive import expensive_files
    finally:
        sys.path.pop(0)
    costs = expensive_files()
    kept: list[str] = []
    deferred: list[tuple[str, float]] = []
    for p in paths:
        if p in direct or p not in costs:
            kept.append(p)
        else:
            deferred.append((p, costs[p]))
    return kept, sorted(deferred, key=lambda kv: -kv[1])


def main() -> int:
    if len(sys.argv) != 3:
        sys.stderr.write("usage: ci_affected.py <base> <head>\n")
        return 2
    base, head = sys.argv[1], sys.argv[2]
    files = changed_files(base, head)

    if any(f in BROAD for f in files):
        sys.stdout.write("FULL")
        return 0

    selected: set[str] = set()
    # SR-1357: the subset of `selected` that the diff points at DIRECTLY — an
    # edited test file, or a changed module's own `test_<stem>.py`. These are
    # never cost-deferred: you always run the test you changed, and a module's
    # own test file is its owner rather than a transitive dependant.
    direct: set[str] = set()
    prod_needles: list[tuple[list[str], str]] = []
    facade_needles: list[tuple[list[str], str, "re.Pattern[str]"]] = []

    for f in files:
        if f.startswith(TESTS) and Path(f).name.startswith("test_") and f.endswith(".py"):
            selected.add(f[len(PKG_PREFIX):])       # -> tests/test_x.py
            direct.add(f[len(PKG_PREFIX):])
        elif f.startswith(TESTS) and f.endswith(".py"):
            # SR-876: a test HELPER (tests/util/fixture_pool.py, lt3045_build.py,
            # _build_sch_subprocess.py, …). No test_<stem>.py to match on — the
            # sentinel keeps the pairing with the (needles, tname) tuple shape.
            needles = _helper_needles(f)
            if needles:
                prod_needles.append((needles, ""))
        elif _product_tree().is_product_path(f):
            # the legacy package or a packages/*/src/silkrein/* root (SR-3087)
            prod_needles.append(_module_needles(f))
            # SR-1664: …and the façades that hand this module's code to tests.
            facade_needles.extend(_facade_needles(f))
        elif f.startswith(SCRIPT_ROOTS) and f.endswith(".py"):
            # SR-1168: evals/, .github/, scripts/ — real code outside the package.
            prod_needles.append(_script_needles(f))

    # SR-904: corpus fixtures, in their OWN pass rather than another arm of the
    # chain above — the fixture inputs are not ``.py``, so no arm would ever see
    # them, and keeping this self-contained also keeps the diff off the shared
    # lines SR-876/SR-879 rewrites. Guarded, so a diff touching no fixture costs
    # nothing.
    fixtures = fixtures_touched(files)
    # SR-955: a golden regen also affects the test files that read EVERY golden
    # via a directory glob — those name no fixture, so the SR-904 name pass is
    # structurally blind to them. Trigger on any change under the goldens dir;
    # over-selection is the safe direction for a smoke selector.
    goldens_moved = any(f.startswith(GOLDENS) for f in files)
    if fixtures or goldens_moved:
        fx_needles = _fixture_needles(fixtures)
        if goldens_moved:
            fx_needles += list(GOLDEN_GLOB_NEEDLES)
        for tf in sorted(TESTS_DIR.glob("test_*.py")):
            try:
                text = tf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(n in text for n in fx_needles):
                selected.add(f"tests/{tf.name}")
                # SR-1357: a fixture's own tests, and a golden regen's wholesale
                # consumers, are what VALIDATE the diff that selected them.
                # Deferring those would remove the per-PR check on exactly the
                # change that motivated the selection, so this arm is direct.
                direct.add(f"tests/{tf.name}")

    # SR-1632: a scorer-core pricing change selects every fixture-lex gate. Own
    # pass, like the SR-904 fixture one, and DIRECT: these gates are what
    # validates a re-pricing, so cost-deferring them would drop the per-PR check
    # on exactly the change that selected them.
    # SR-2485: the core is the hand list PLUS the scorer's derived import closure.
    core = scorer_core(files)
    if any(_legacy_path(f) in core for f in files):
        for tf in sorted(TESTS_DIR.glob("test_*.py")):
            try:
                text = tf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(n in text for n in LEX_GATE_NEEDLES):
                selected.add(f"tests/{tf.name}")
                direct.add(f"tests/{tf.name}")

    # SR-2436: a hierarchy-core change selects every gate on a multi-sheet build's
    # pages. Own pass, DIRECT, for the same reason as the scorer arm: these
    # gates are what validates a planner / partition / root-sheet change, and
    # the import passes cannot see them (they build through ``build_project``).
    if any(_legacy_path(f) in HIERARCHY_CORE for f in files):
        for tf in sorted(TESTS_DIR.glob("test_*.py")):
            try:
                text = tf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(n in text for n in HIER_GATE_NEEDLES):
                selected.add(f"tests/{tf.name}")
                direct.add(f"tests/{tf.name}")

    # #1311: DIRECT for the same reason: these are the composer's own tests.
    composed = composer_gates(files)
    selected |= composed
    direct |= composed

    # #1276: a placer change selects the tests that have a board placed. Own pass: they reach
    # the placer through ``build_project``. Not ``direct``: a costly one may be deferred.
    placer = placer_core(files)
    if any(f in placer for f in files):
        for tf in sorted(TESTS_DIR.glob("test_*.py")):
            if places_a_board(tf.read_text(encoding="utf-8", errors="ignore")):
                selected.add(f"tests/{tf.name}")

    if prod_needles or facade_needles:
        # We run from kicad_mcp/, so tests live at ./tests
        for tf in sorted(TESTS_DIR.glob("test_*.py")):
            try:
                text = tf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = f"tests/{tf.name}"
            hit = False
            for needles, tname in prod_needles:
                if tname and tf.name == tname:
                    # The module's OWN test file. Strongest verdict — stop here
                    # rather than `break`ing on the first transitive hit, which
                    # would let an import match shadow the ownership one and
                    # make the file cost-deferrable.
                    direct.add(rel)
                    hit = True
                    break
                if not hit and any(_has(text, n) for n in needles):
                    hit = True      # transitive; keep scanning for an owner
            if rel not in direct:
                for needles, tname, names in facade_needles:
                    # SR-1664: the name gate applies to the façade's OWN test file
                    # too — ``test_pdn.py`` is not the owner of a sibling whose
                    # names it never mentions.
                    if not names.search(text):
                        continue
                    if tf.name == tname:
                        # Before the split this was the changed file's own
                        # test, hence direct; a pure move must not make it
                        # cost-deferrable.
                        direct.add(rel)
                        hit = True
                        break
                    if not hit and any(_has(text, n) for n in needles):
                        hit = True
            if hit:
                selected.add(rel)

    # SR-3124: a pinned-digest test that reaches the diff through ANY number of
    # imports. Own pass and DIRECT: a stored hash is the gate that a missed
    # selection hurts most (it goes red on somebody else's PR), so "always
    # select" must not be undone by the cost deferral below.
    pinned = pinned_digest_reach(files)
    selected |= pinned
    direct |= pinned

    # Only emit paths that exist — resolved against the PROJECT dir, not the
    # cwd (SR-1589), since the emitted paths are relative to ``kicad_mcp/`` (that
    # is where the caller runs pytest) and the script may be launched anywhere.
    existing = sorted(p for p in selected if (PROJ / p).exists())
    kept, deferred = _defer_expensive(existing, direct)
    if deferred:
        total = sum(s for _, s in deferred) / 60
        # FIRST LINE is the one-line summary ci.yml lifts into a ::warning::;
        # everything after it is the per-file detail, too long for an
        # annotation. Keep that contract if you reformat this.
        sys.stderr.write(
            f"smoke deferred {len(deferred)} expensive file(s), "
            f"~{total:.0f} worker-min, selected only by an import "
            f"(SR-1357; they still run in nightly.yml and the gate train)\n")
        for path, secs in deferred:
            sys.stderr.write(f"    {secs / 60:7.1f} min  {path}\n")
        sys.stderr.write("    CI_AFFECTED_NO_DEFER=1 restores them.\n")
    sys.stdout.write(" ".join(kept))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
