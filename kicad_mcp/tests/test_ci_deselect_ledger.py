"""The deselect ledger has to police itself (SR-382 §E.2).

``.github/ci_deselect.py`` is append-only debt written by whoever hit a red
last, and it has rotted twice in ways nobody noticed until an audit:

* **Duplicates.** SR-356/SR-363/SR-370/SR-373/SR-374 each independently rediscovered the
  same reds and appended their own entry; SR-380 had to de-dup three by hand.
* **Dead node ids.** A ``--deselect`` that matches nothing is a silent no-op, so
  an entry whose test was renamed or deleted reads as live debt forever. The
  ledger already carries one such post-mortem (the
  ``test_known_carriers_still_carry`` entry, dead since SR-366 deleted the test)
  and a second (``refine[bq25622_charger]``, dead after PR SR-422 renamed it).

These are cheap to catch mechanically, so catch them mechanically.

Checking that an entry is still *red* used to be out of scope here, delegated to
the nightly lanes' unscoped run. **That delegation demonstrably did not work**
(SR-1387): audited 2026-09-04, three of the ledger's eight entries deselected tests
that PASS, one of them (SR-1300's) for as long as its issue had been closed. The
nightly does run unscoped, but nobody diffs "expected red" against "actually
red", so a fixed-but-still-deselected test is invisible there too — silent in
exactly the way a dead node id is, except it costs coverage instead of honesty.

So the cheap half is now checked here, by
:func:`test_cheap_entries_are_still_red`. Only the cheap half: the expensive
entries stay delegated, named in ``_EXPENSIVE_ENTRIES`` with their measured cost.
"""
from __future__ import annotations

import collections
import importlib.util
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_LEDGER = _REPO / ".github" / "ci_deselect.py"

pytestmark = pytest.mark.skipif(
    not _LEDGER.exists(), reason="ci_deselect.py not present in this checkout")


def _ledger():
    spec = importlib.util.spec_from_file_location("_ci_deselect", _LEDGER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _static_entries() -> list[str]:
    m = _ledger()
    return list(m.STATIC_DESELECT) + list(m.FLAKY_DESELECT)


def test_no_duplicate_node_ids():
    """Two entries for one test is the SR-380 tax — the second author's
    justification comment silently shadows the first's."""
    counts = collections.Counter(_static_entries())
    dupes = {nid: n for nid, n in counts.items() if n > 1}
    assert not dupes, (
        f"duplicate deselect entries: {dupes}. Merge the justification comments "
        f"into one entry rather than leaving two that can drift apart.")


def test_every_entry_points_at_a_file_that_exists():
    """A deselect naming a deleted test file is dead weight that reads as live
    debt. Cheap half of the dead-node-id check; the other half — that the whole
    node id still COLLECTS — is ``test_every_entry_still_collects`` below."""
    missing = sorted({
        nid for nid in _static_entries()
        if not (_REPO / "kicad_mcp" / nid.split("::", 1)[0]).exists()
    })
    assert not missing, (
        f"deselect entries name test files that no longer exist: {missing}. "
        f"Deselecting a non-existent nodeid is a silent no-op — delete the entry.")


def test_golden_gap_tests_are_parametrized_targets():
    """GOLDEN_GAP_TESTS entries get ``[fixture]`` appended per missing golden,
    so each must be a bare (unparametrized) node id — an entry that already
    carries brackets would emit ``…[a][b]`` and match nothing."""
    bad = [t for t in _ledger().GOLDEN_GAP_TESTS if "[" in t]
    assert not bad, f"GOLDEN_GAP_TESTS entries must be bare node ids, got {bad}"


def test_golden_gate_verdicts_are_reconciled():
    """SR-941 — a fixture declared red on ONE golden gate needs a verdict on the
    other two, in writing.

    Three gates read the SAME two per-fixture artifacts (``<fx>.canon.sch`` +
    ``<fx>.combo.json``) through three different frames:

      * ``test_emit_golden_fast``          emit_fixed(recorded combo) == canon
      * ``test_selection_golden_slow``     emit_auto()                == canon
      * ``test_registry_selects_recorded_combo``  production pick == recorded combo

    They fail INDEPENDENTLY, so "declared" on one says nothing about the others:
    ``bjt_current_mirror`` is declared on the fast gate, red on the selection
    gate and GREEN on the registry lock; ``lmr33630``/``ltm4644`` are the mirror
    image. That independence is exactly why four selection-golden reds sat
    undeclared through epic SR-815 — the ledger tracked the registry lock and
    nobody asked the other two gates.

    So: for every fixture this ledger names on any golden gate, every gate must
    carry an explicit verdict — a ``STATIC_DESELECT`` entry (declared red) or a
    ``GOLDEN_GATE_GREEN`` entry (measured green, with the measurement in the
    value). Never both, and never neither. This does not re-run anything; it
    asserts the ledger's own bookkeeping is complete.
    """
    m = _ledger()
    declared = set(_static_entries())
    fixtures = sorted({
        nid.split("[", 1)[1].rstrip("]")
        for tmpl in m.GOLDEN_GATES.values()
        for nid in declared
        if nid.startswith(tmpl.split("[", 1)[0]) and "[" in nid
    })

    missing, contradictory = [], []
    for fx in fixtures:
        for gate, tmpl in m.GOLDEN_GATES.items():
            is_declared = tmpl.format(fx=fx) in declared
            is_green = (gate, fx) in m.GOLDEN_GATE_GREEN
            if is_declared and is_green:
                contradictory.append((gate, fx))
            elif not is_declared and not is_green:
                missing.append((gate, fx))

    assert not contradictory, (
        f"declared red AND recorded green on the same gate: {contradictory}. "
        f"One of the two is stale — re-measure and delete the loser.")
    assert not missing, (
        f"no verdict for these (gate, fixture) pairs: {missing}. Measure the "
        f"gate on current main and either declare the red in STATIC_DESELECT or "
        f"record the green in GOLDEN_GATE_GREEN with the measurement. An "
        f"unasked gate is how SR-941's four reds went undeclared.")


def test_golden_gate_green_entries_are_live():
    """A ``GOLDEN_GATE_GREEN`` note for a fixture no gate declares is dead
    bookkeeping — it accumulates the same way dead node ids do."""
    m = _ledger()
    declared = set(_static_entries())
    named = {
        nid.split("[", 1)[1].rstrip("]") for nid in declared if "[" in nid
    }
    stale = sorted({fx for (_gate, fx) in m.GOLDEN_GATE_GREEN if fx not in named})
    assert not stale, (
        f"GOLDEN_GATE_GREEN records verdicts for fixtures no ledger entry names: "
        f"{stale}. The fixture is fully green — delete its rows.")


# --- the entries must still BIND, not merely name a live file (SR-1116) ---------


@pytest.fixture(scope="module")
def ledger_verification():
    """One collection pass for the whole module (~2 s), shared by the gates.

    ``verify()`` shells out to ``pytest --collect-only`` over just the files the
    ledger names. Module-scoped so three assertions cost one pass; under xdist
    ``--dist=loadfile`` this file lands on a single worker, so it really is one.
    """
    return _ledger().verify()


def test_every_entry_still_collects(ledger_verification):
    """The gate the ledger did not have: prove each entry resolves.

    ``pytest --deselect <nodeid>`` naming an id that does not collect is a
    SILENT no-op — no error, no warning, exit 0. So the two ways this ledger
    rots invisibly are a renamed test and a changed ``[parametrization]`` id:
    the entry keeps reading as live debt while the test it names quietly rejoins
    the suite. That is not hypothetical bookkeeping — SR-1086's ``[adp5052]``
    entry is what stops the nightly ``remainder`` shard hanging (SR-1084), and a
    rename would put the hang back with no signal at all.

    The file-exists check above cannot see either case: both keep the file.

    Note the collection runs with ``-m ""``. ``addopts`` filters ``slow`` out
    DURING collection, and several entries here are ``@slow``, so without it the
    gate would report the ledger's slowest declarations stale.
    """
    stale = ledger_verification["stale"]
    hints = "".join(
        f"\n  {nid}"
        + "".join(f"\n      did you mean: {c}"
                  for c in ledger_verification["near_misses"].get(nid, ()))
        for nid in stale)
    assert not stale, (
        f"deselect entries no longer collect:{hints}\nA --deselect on an id "
        f"that does not collect is a SILENT no-op — the test is back in the "
        f"suite and the entry is lying. Fix the id if the test was renamed, or "
        f"delete the entry if the test is gone.")


def test_no_ledger_file_fails_to_collect(ledger_verification):
    """An un-importable ledger-named file is its own failure mode.

    Kept separate from staleness on purpose: if a file cannot be imported we
    have proven NOTHING about its entries, and reporting them as "stale" would
    send the next reader off to delete declarations that are perfectly live.
    ``--continue-on-collection-errors`` is what lets one pass answer both
    questions — without it a single bad import interrupts collection and every
    other entry reads as stale.
    """
    errored = ledger_verification["errored_files"]
    assert not errored, (
        f"ledger-named test files fail to collect: {errored}. Their entries "
        f"cannot be proven live or stale until the import is fixed.\n"
        f"{ledger_verification['error_report']}")


def test_parametrized_templates_still_parametrize(ledger_verification):
    """``GOLDEN_GAP_TESTS`` and ``GOLDEN_GATES`` build ids by appending
    ``[fixture]``, so a rename there breaks every id they generate at once.

    This is the case the expanded-id check cannot cover on its own: when every
    corpus baseline happens to be committed, ``_missing_golden_fixtures()``
    returns nothing, the gap templates expand to ZERO ids and are checked by
    nothing. So assert the templates themselves still name a test that is
    parametrized — i.e. that appending ``[fx]`` can ever match.
    """
    bad = ledger_verification["unparametrized_templates"]
    assert not bad, (
        f"these templates no longer name a parametrized test: {bad}. Every id "
        f"they generate would be a silent no-op.")


def test_emits_one_flag_per_entry():
    """The workflow splices this straight into the pytest command line, so the
    output shape is load-bearing: ``--deselect <id>`` pairs, space-joined."""
    import io
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _ledger().main()
    toks = buf.getvalue().split()
    # SR-2161: an EMPTY emission is correct when nothing is declared — the
    # ledger reached zero once the last known-reds became strict xfails. What
    # must never happen is emitting nothing while entries exist (SR-788's
    # silent zero-deselect run), so tie the check to the ledger's own set.
    if not _ledger().emitted_node_ids():
        assert toks == [], f"empty ledger emitted tokens: {toks[:4]}"
        return
    assert toks, "ci_deselect emitted nothing"
    assert len(toks) % 2 == 0, f"odd token count {len(toks)} — unpaired flag"
    flags = toks[0::2]
    assert set(flags) == {"--deselect"}, f"unexpected flags emitted: {set(flags)}"
    ids = toks[1::2]
    assert len(set(ids)) == len(ids), "ci_deselect emitted a duplicate node id"


def test_emitted_set_is_cwd_independent(tmp_path, monkeypatch):
    """SR-620 — the ledger must not read the goldens dir relative to CWD.

    It used to (`Path("tests/goldens/sch_gd_emit")`). Run from anywhere but
    ``kicad_mcp/`` the glob matched nothing, every fixture read as "golden
    missing", and the ENTIRE corpus got deselected — silently, with a green
    run. Only the duplicate-id check above caught it, and only by coincidence,
    when a co-scheduled xdist test happened to chdir first (438 node ids
    emitted where the answer is ~63).

    So: the emitted set must be byte-identical from a foreign CWD.
    """
    import contextlib
    import io
    import os

    def emit() -> list[str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _ledger().main()
        return buf.getvalue().split()

    here = os.getcwd()
    try:
        os.chdir(_LEDGER.parent.parent / "kicad_mcp")
        from_pkg = emit()
        os.chdir(tmp_path)
        from_elsewhere = emit()
    finally:
        os.chdir(here)

    assert from_pkg == from_elsewhere, (
        f"ledger output depends on CWD: {len(from_pkg) // 2} node ids from the "
        f"package dir vs {len(from_elsewhere) // 2} from {tmp_path}")


# --- the CHEAP entries must still be RED (SR-1387) -----------------------------
#
# Measured 2026-09-04 on `main`, running each entry with `-m ""`:
#
#   test_split_cap_roles_by_value::test_library_recipes_do_not_opt_in   0.32 s
#   test_sch_gd_placement_order::test_solve_layout_node_order_indep     0.75 s
#   test_legibility_floor::…_no_regression[bus_with_third_consumer]     3.24 s
#   ------------------------------------------------------------------ 4.31 s
#
# — against three that were STALE and have been deleted (they passed: 60 s,
# 185 s, 509 s). The whole guard costs about as long as one of the tests it
# replaces the need to think about.
_EXPENSIVE_ENTRIES = {
    # SR-1084 — these do not fail, they never RETURN: >2 h each inside
    # `pytest_runtest_protocol`, which is the entire reason `remainder` is
    # cancelled every night. Running them here would cost hours to re-derive a
    # verdict four nights of watchdog logs already give. They stay delegated to
    # the nightly lanes; when SR-1084 is root-caused, drop them from this set too.
    "tests/test_rescue_fb_divider.py::test_the_declining_carriers_are_never_made_worse[adp5052]",
    "tests/test_rescue_fb_divider.py::test_the_declining_carriers_are_never_made_worse[tps65263]",
    "tests/test_golden_selection_invariant.py::test_emit_fixed_above_the_ceiling_reproduces_emit_auto",
}


@pytest.mark.parametrize(
    "nodeid",
    [e for e in _static_entries() if e not in _EXPENSIVE_ENTRIES])
def test_cheap_entries_are_still_red(nodeid):
    """A deselected test that has been FIXED is a silent no-op in the other
    direction — it stays skipped forever and the ledger keeps claiming debt
    that is paid. Same failure mode as a dead node id
    (:func:`test_every_entry_still_collects`), except it costs coverage.

    ``-m ""`` because several entries are marker-gated (`slow`); without it
    pytest collects nothing and exits 5, which would read as "still red" and
    make this gate vacuous — the exact shape it exists to prevent.
    """
    import subprocess
    import sys
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-m", "", "-q",
         "-p", "no:cacheprovider", "--no-header", nodeid],
        cwd=str(_REPO / "kicad_mcp"), capture_output=True, text=True,
        # a non-zero exit IS the expected outcome here — that is the assertion
        timeout=1800, check=False)
    assert proc.returncode != 0, (
        f"{nodeid} is deselected but PASSES — the entry is stale debt and the "
        f"test has not run in CI since it was declared. Delete the entry (and "
        f"its block's rationale becomes the trail, per the SR-1310 precedent).\n"
        f"--- last 25 lines ---\n" + "\n".join(proc.stdout.splitlines()[-25:]))
    assert proc.returncode != 5, (
        f"{nodeid} collected NOTHING even under -m '' — that is a dead node id, "
        f"not a red test; test_every_entry_still_collects should have caught it.")
