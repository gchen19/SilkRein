"""SR-904 — ``.github/ci_affected.py`` must map a corpus FIXTURE change to the test
files that name that fixture.

Without it the affected set for a fixture-only change is derived from the test
files the author already edited, which makes it **self-fulfilling**: it can only
run the tests the author already thought of, and is structurally incapable of
catching the dependent test they forgot. That is not hypothetical — it put two
undeclared reds on ``main`` (SR-901, and the ``test_pierce_clear_126`` red SR-900
fixed), both of the same shape: a fixture change re-anchored SOME of that
fixture's dependants and missed one.

Sibling of SR-876 / PR SR-879, which fixed the same under-select class for package
``__init__.py`` and ``tests/`` helper modules. **These tests deliberately reuse
that PR's harness shape** (``_load_selector`` + ``_select``) so the two can be
folded into one ``test_ci_affected.py`` when both land; kept in a separate file
only to avoid an add/add conflict on a file neither branch has on ``main`` yet.

The property is one-directional, as in SR-879: over-selection costs wall clock,
under-selection is a lane that asserts nothing while reporting success. So every
case asserts "at least these are selected", never "exactly these".
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PROJECT_DIR = Path(__file__).resolve().parent.parent      # …/kicad_mcp
_SELECTOR = _PROJECT_DIR.parent / ".github" / "ci_affected.py"
_CORPUS = _PROJECT_DIR / "tests" / "datasets" / "hand_authored_references"


def _load_selector():
    spec = importlib.util.spec_from_file_location("_ci_affected_fx_under_test",
                                                  _SELECTOR)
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
    """Run the selector's mapping over a synthetic changed-file list. ``main()``
    resolves test paths relative to the CWD (documented as ``kicad_mcp/``), so
    pin that rather than depending on where pytest was invoked."""
    monkeypatch.setattr(sel, "changed_files", lambda base, head: changed)
    monkeypatch.chdir(_PROJECT_DIR)
    out: list[str] = []
    monkeypatch.setattr(sel.sys, "stdout", type("W", (), {"write": out.append})())
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    rc = sel.main()
    assert rc == 0
    return "".join(out).split()


# --- the regression that motivated this (SR-855 -> SR-901) -----------------------

def test_the_855_diff_now_selects_the_dependant_it_missed(sel, monkeypatch):
    """THE case. SR-855 changed ``indicator_not_anchored``'s spec + goldens and
    hand-re-anchored two of its dependants. ``test_rescue_body_overlap.py``
    parametrizes on the same fixture, was never selected, and merged red (SR-901).

    Asserted against the fixture's real dependants, not a frozen list, so the
    test tracks the corpus instead of going stale."""
    got = _select(sel, monkeypatch, [
        ("kicad_mcp/tests/datasets/hand_authored_references/"
         "indicator_not_anchored/spec.json"),
        "kicad_mcp/tests/goldens/sch_gd_emit/indicator_not_anchored.canon.sch",
        "kicad_mcp/tests/goldens/sch_gd_emit/indicator_not_anchored.combo.json",
        "kicad_mcp/tests/test_pierce_clear_126.py",
        "kicad_mcp/tests/test_sch_gd_scorecard.py",
    ])
    assert "tests/test_rescue_body_overlap.py" in got, (
        "the SR-901 miss reproduces: a fixture change still does not select a "
        f"dependant the author did not hand-edit (got {got})")
    # ...and the files the author DID touch are still there.
    assert {"tests/test_pierce_clear_126.py",
            "tests/test_sch_gd_scorecard.py"} <= set(got)


def test_a_spec_change_alone_is_enough(sel, monkeypatch):
    """The goldens are a corroborating signal, not a required one — a spec edit
    with no re-record must still pull the dependants in."""
    got = _select(sel, monkeypatch, [
        ("kicad_mcp/tests/datasets/hand_authored_references/"
         "indicator_not_anchored/spec.json")])
    assert "tests/test_rescue_body_overlap.py" in got


def test_a_golden_rerecord_alone_is_enough(sel, monkeypatch):
    """A re-record is exactly when a fixture's emit has moved under every other
    test's feet, so it must select the dependants on its own."""
    got = _select(sel, monkeypatch, [
        "kicad_mcp/tests/goldens/sch_gd_emit/indicator_not_anchored.canon.sch"])
    assert "tests/test_rescue_body_overlap.py" in got


# --- SR-1282: a datasheet layout RECIPE is the same signal as a fixture spec ---

def test_a_recipe_change_alone_selects_the_parts_dependants(sel, monkeypatch):
    """SR-1282 — `authoring/recipes/library/<part>.json` mapped to ZERO tests.

    A recipe is not `test_*`, not under the `.py` package root, and not a
    golden, so it fell through every branch — and because `pr.yml` uses this
    same selector, the diff was unseen by BOTH lanes. It is not inert data: a
    `layout_considerations` entry carries the VERDICT BUDGETS the placement
    lane grades against (SR-1052 made `loop_min`'s verdict hard at the budget;
    SR-1076 exists because a wrong one made the trustworthy hand gold read MISS
    against its own rule). SR-1145 changed exactly one such number and the
    selector dispatched nothing.
    """
    got = _select(sel, monkeypatch, [
        "kicad_mcp/kicad_mcp/authoring/recipes/library/bq25622.json"])
    for expected in ("tests/test_bq25622_genuine.py",
                     "tests/test_datasheet_intent.py",
                     "tests/test_corpus_pipeline.py"):
        assert expected in got, f"{expected} not selected for a bq25622 recipe diff"


def test_a_recipe_change_does_not_drag_in_parts_it_does_not_name(sel, monkeypatch):
    """The needle is the part name, quoted — so the selection is the tests that
    actually exercise that part. `test_layout_considerations.py` grades
    lmr33630 / ams1117 / lm2662 / max38641 and never names bq25622, so a
    bq25622 recipe change must leave it alone. Over-selection is the safe
    direction here, but a rule that selected everything would be no rule."""
    got = _select(sel, monkeypatch, [
        "kicad_mcp/kicad_mcp/authoring/recipes/library/bq25622.json"])
    assert "tests/test_layout_considerations.py" not in got


def test_recipe_names_come_from_the_file_stem(sel):
    assert sel.fixtures_touched([
        "kicad_mcp/kicad_mcp/authoring/recipes/library/bq25622.json",
        "kicad_mcp/kicad_mcp/authoring/recipes/library/tps546c23.json",
    ]) == {"bq25622", "tps546c23"}


def test_a_non_json_under_the_recipe_dir_yields_no_name(sel):
    """Only the recipes themselves carry the part identity — a README or a
    helper module beside them must not invent a fixture name."""
    assert sel.fixtures_touched([
        "kicad_mcp/kicad_mcp/authoring/recipes/library/README.md",
        "kicad_mcp/kicad_mcp/authoring/recipes/schema.py",
    ]) == set()


# --- the name-extraction contract -------------------------------------------

def test_fixture_names_come_from_both_the_spec_dir_and_the_goldens(sel):
    assert sel.fixtures_touched([
        "kicad_mcp/tests/datasets/hand_authored_references/adp5052/spec.json",
        "kicad_mcp/tests/goldens/sch_gd_emit/lt8640.canon.sch",
        "kicad_mcp/tests/goldens/sch_gd_emit/tps546c25.combo.json",
    ]) == {"adp5052", "lt8640", "tps546c25"}


def test_unrelated_paths_yield_no_fixtures(sel):
    """Including a near-miss: a golden with an unknown suffix, and the corpus
    directory itself rather than a file inside a fixture."""
    assert sel.fixtures_touched([
        "kicad_mcp/kicad_mcp/authoring/sch_gd/serialize.py",
        "kicad_mcp/tests/test_sch_gd_scorecard.py",
        "kicad_mcp/tests/goldens/sch_gd_emit/legibility_floor_baseline.json",
        "kicad_mcp/tests/datasets/hand_authored_references/README.md",
        "design/foo.md",
    ]) == set()


def test_quoted_match_does_not_drag_in_longer_siblings(sel, monkeypatch):
    """``lt8640`` is a strict prefix of ``lt8640s`` — both are real corpus
    fixtures. An unquoted substring grep would make every ``lt8640`` change also
    claim the ``lt8640s`` tests (and vice versa is worse: it would hide which
    fixture actually moved). Quoting is what keeps the mapping honest."""
    assert (_CORPUS / "lt8640").is_dir() and (_CORPUS / "lt8640s").is_dir(), \
        "fixture pair gone — re-anchor this test on another prefix pair"
    needles = sel._fixture_needles({"lt8640"})
    assert all("lt8640s" not in n for n in needles)
    assert '"lt8640"' in needles


# --- the glob-consumer pass (SR-955) -------------------------------------------

# Test files that read EVERY golden by globbing the directory. They name no
# fixture, so the SR-904 name-based pass is structurally blind to them (measured
# on SR-930's regen diff: twelve name-matched files selected, these five never).
# Guarded below against drift so the list can't silently go stale.
_GLOB_CONSUMERS = (
    "test_golden_harness.py",
    "test_mcr_body_width.py",
    "test_on_grid_invariant.py",
    "test_outside_sheet.py",
    "test_sch_gd_lane_arbiter.py",
)


def _still_globs_the_goldens(name: str) -> bool:
    text = (_PROJECT_DIR / "tests" / name).read_text(encoding="utf-8",
                                                     errors="ignore")
    return any(n in text for n in (
        "GOLDEN_DIR.glob", 'glob("*.canon.sch")', 'glob("*.combo.json")',
        'glob("*.score.json")'))


def test_a_golden_rerecord_selects_the_wholesale_glob_consumers(sel, monkeypatch):
    """THE SR-955 case: a combo/canon regen is exactly the change a
    directory-globbing consumer is sensitive to, and it can never be selected
    by fixture name because it names none."""
    live = [n for n in _GLOB_CONSUMERS if _still_globs_the_goldens(n)]
    assert live, ("no test file globs the goldens dir any more — retire this "
                  "test (and SR-955's needle pass) or re-anchor it")
    got = _select(sel, monkeypatch, [
        "kicad_mcp/tests/goldens/sch_gd_emit/indicator_not_anchored.canon.sch",
        "kicad_mcp/tests/goldens/sch_gd_emit/indicator_not_anchored.combo.json",
    ])
    missing = [n for n in live if f"tests/{n}" not in got]
    assert not missing, (
        f"golden regen still misses wholesale glob consumers {missing} "
        f"(got {got})")


def test_a_spec_only_change_does_not_drag_in_the_glob_consumers(sel, monkeypatch):
    """A spec edit with no re-record leaves the committed goldens — the only
    thing the glob consumers read — untouched, so the SR-955 pass must stay
    inert on it. (One may still be selected the honest way, by naming the
    fixture; use a fixture nothing names so the arms can't alias.)"""
    got = _select(sel, monkeypatch, [
        ("kicad_mcp/tests/datasets/hand_authored_references/"
         "__no_such_fixture__/spec.json")])
    assert not any(f"tests/{n}" in got for n in _GLOB_CONSUMERS), got


# --- robustness --------------------------------------------------------------

def test_a_fixture_with_no_dependants_does_not_blow_up(sel, monkeypatch):
    """One corpus fixture is referenced by no test file at all. Selecting an
    empty set must be a clean no-op, not a crash or a FULL escalation."""
    got = _select(sel, monkeypatch, [
        ("kicad_mcp/tests/datasets/hand_authored_references/"
         "__no_such_fixture__/spec.json")])
    assert got == [] or "FULL" not in got


def test_a_diff_touching_no_fixture_is_unchanged(sel, monkeypatch):
    """Guard the guard: the new pass must be inert on every other diff shape, so
    it can never be blamed for a selection change it did not make."""
    changed = ["kicad_mcp/kicad_mcp/authoring/sch_gd/serialize.py"]
    before = _select(sel, monkeypatch, changed)
    monkeypatch.setattr(sel, "fixtures_touched", lambda files: set())
    after = _select(sel, monkeypatch, changed)
    assert before == after


def test_broad_file_still_escalates_to_full(sel, monkeypatch):
    """A fixture change alongside a BROAD file must not downgrade FULL."""
    got = _select(sel, monkeypatch, [
        "kicad_mcp/pyproject.toml",
        "kicad_mcp/tests/datasets/hand_authored_references/adp5052/spec.json"])
    assert got == ["FULL"]


# --- SR-1632: a SCORER-CORE pricing change selects the fixture-lex gates --------
#
# A re-pricing in boundary_score re-tiers violations on sheets the diff never
# names, and the gates that catch that assert an EMITTED fixture's lex. They
# reach the scorer through the verification helpers and import no scorer module
# themselves, so every import-needle pass was blind to them: SR-1547's new LETHAL
# (SR-1622) and SR-1552's own-axis HARD (SR-1632) both landed green and reddened
# `main` on an unrelated PR.

_LEX_GATES = (
    "tests/test_sch_gd_led_indicator.py",       # the SR-1632 reds
    "tests/test_sch_gd_window_comparator.py",
    "tests/test_sch_gd_corpus_lethal_floor.py",  # the corpus-wide floor
)


@pytest.mark.parametrize("scorer", [
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool.py",
    # a split's sibling alone must select them too (SR-1945, SR-1978): the list is exact-path
    "kicad_mcp/kicad_mcp/authoring/sch/boundary_score_pool.py",
    "kicad_mcp/kicad_mcp/authoring/sch/obstacle_pool_parser_register.py",
])
def test_a_scorer_pricing_change_selects_the_fixture_lex_gates(sel, monkeypatch, scorer):
    got = _select(sel, monkeypatch, [scorer])
    assert got != ["FULL"], "a scorer edit is a targeted change, not a broad one"
    for gate in _LEX_GATES:
        assert gate in got, (
            f"{scorer} must select {gate} — it asserts an emitted fixture's lex, "
            f"which a re-pricing moves (SR-1632)")


def test_a_non_scorer_module_does_not_drag_in_every_lex_gate(sel, monkeypatch):
    """The pass is scoped to the scorer core: an unrelated module keeps its own
    import-derived selection (over-selecting every lex gate on any diff would
    make the smoke tier pointless)."""
    got = _select(sel, monkeypatch, ["kicad_mcp/kicad_mcp/authoring/sch_gd/diagnostics.py"])
    assert "tests/test_sch_gd_window_comparator.py" not in got


# --- SR-2436: the HIERARCHY core selects the gates on a multi-sheet build's pages ---

_HIER_GATES = (
    "tests/test_hier_goldens.py",          # the hier/<fixture>__<sheet> emit goldens
    "tests/test_audit_cross_sheet.py",     # the cross_sheet fixtures' ERC / overlap audit
)


@pytest.mark.parametrize("core", [
    "kicad_mcp/kicad_mcp/authoring/sch/hierarchy.py",
    "kicad_mcp/kicad_mcp/authoring/sch/cluster_sheet_planner.py",
    "kicad_mcp/kicad_mcp/authoring/sch/partition.py",
    "kicad_mcp/kicad_mcp/authoring/project_builder_stages.py",
])
def test_a_hierarchy_core_change_selects_the_hier_golden_gates(sel, monkeypatch, core):
    """SR-2389 measured the gap: a hierarchical sub-sheet regressed for a month with
    no golden or guard carrying it. The gates that now carry one build through
    ``build_project`` and import none of the four modules, so the import-needle
    pass alone selected none of them (measured 2026-11-06: hierarchy.py mapped
    to 11 files, cluster_sheet_planner.py to 2, none a page gate)."""
    got = _select(sel, monkeypatch, [core])
    assert got != ["FULL"], "a hierarchy-core edit is a targeted change, not a broad one"
    for gate in _HIER_GATES:
        assert gate in got, (
            f"{core} must select {gate} — it asserts the pages a hierarchical build "
            f"ships, which this module decides (SR-2436)")


def test_a_hier_golden_rerecord_names_its_fixture(sel):
    """``hier/<fixture>__<sheet>.canon.sch`` maps to ``<fixture>`` (what the
    fixture's tests quote) as well as to the page stem."""
    got = sel.fixtures_touched([
        "kicad_mcp/tests/goldens/sch_gd_emit/hier/two_sheet_signal_clean__sheet_a.canon.sch",
        "kicad_mcp/tests/goldens/sch_gd_emit/hier/rp2040_flash_gpio__root.canon.sch",
    ])
    assert {"two_sheet_signal_clean", "rp2040_flash_gpio"} <= got
    assert "two_sheet_signal_clean__sheet_a" in got


def test_a_hier_golden_rerecord_alone_selects_the_hier_gates(sel, monkeypatch):
    """A regenerated sub-sheet page is exactly when the hierarchical emit moved:
    the golden test (wholesale ``HIER_GOLDEN_DIR.glob`` consumer) and the
    fixture's audit must both run on it."""
    got = _select(sel, monkeypatch, [
        "kicad_mcp/tests/goldens/sch_gd_emit/hier/two_sheet_signal_clean__sheet_a.canon.sch"])
    for gate in _HIER_GATES:
        assert gate in got, f"a hier golden regen must select {gate} (got {got})"


def test_a_non_hierarchy_module_does_not_drag_in_the_hier_gates(sel, monkeypatch):
    """Scoped to the four core files: an unrelated sch_gd module keeps its own
    import-derived selection."""
    got = _select(sel, monkeypatch, ["kicad_mcp/kicad_mcp/authoring/sch_gd/diagnostics.py"])
    assert "tests/test_hier_goldens.py" not in got
