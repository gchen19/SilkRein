"""Test-suite bootstrap.

Historically this re-exec'd the interpreter to pin ``PYTHONHASHSEED=0`` for the
whole suite: the sch_gd cluster placement had hash-order-sensitive tie-breaks
(notably ``decoupler_snap._resolve_consumer``, which returned "the FIRST
subsystem-mate" out of a hash-ordered set) that made layouts — and the downstream
``wire_through_foreign_pin`` raking — vary run to run, so corpus tests like
``test_router_column_raking[mcu_quad_decoupling]`` were seed-flaky.

Issue SR-41 fixed the root cause: ``build_sch`` is byte-identical across seeds
(nearest-consumer decoupler snap — a total order, not an iteration order), and the
sch_gd ``run_on_spec`` pipeline is seed-stable for the whole corpus. The global pin
is therefore removed; the suite runs reproducibly under any ``PYTHONHASHSEED``.
Determinism is now guarded directly, not by pinning the seed:

  * ``test_build_sch_determinism.py`` — build_sch byte-identical across seeds.
  * ``test_sch_gd_scaffold.py::test_pipeline_is_deterministic_across_hash_seeds`` —
    run_on_spec (+ the placement levers) seed-stable for every corpus fixture,
    including the historically-bad seed 3.

Validation for the removal (SR-41 secondary acceptance): the scorecard and scaffold
gates pass under seeds 3 and 7, and the full default suite has an *identical*
failure set under ``PYTHONHASHSEED`` 0 vs 3 (2469 passed, 24 pre-existing env /
solar / hierarchical failures, neither seed-induced).

It also carries the working-directory guard described under
``_CWD_GUARD_DOC`` below (SR-931).

The handful of tests whose ground truth is still seed-sensitive — the
solar_charger cluster build still iterates hash-ordered sets, a separate, deeper
issue than SR-41 — set their own ``PYTHONHASHSEED`` in a subprocess
(``test_solar_charger_regression.py`` / ``_solar_score_subprocess.py``,
``test_build_sch_determinism.py`` / ``_build_sch_subprocess.py``), so they are
unaffected by this removal. An explicit ``PYTHONHASHSEED=…`` from the caller is, of
course, still honoured — pass one to reproduce a specific layout.
"""
from __future__ import annotations

import contextlib
import faulthandler
import functools
import os
import sys
import tempfile
import threading
import time
import warnings

import pytest

# SR-3087: importing kicad_mcp puts this checkout's ``packages/*/src`` on sys.path
# (``kicad_mcp._put_packages_on_path``). The xdist CONTROLLER needs that too,
# not only the workers: it rebuilds each warning a worker sends by importing
# the warning class's module, and a class that moved to ``silkrein.core``
# (``BuiltinDesignRulesWarning``) is unimportable there under CI's
# ``pip install -e kicad_mcp`` venv, which kills the run with INTERNALERROR.
import kicad_mcp  # noqa: F401

# #827: CERN's libraries are downloaded on first use. No test may do that by the way;
# one that is about them names a clone of its own.
os.environ["SILKREIN_CERN_LIB"] = "off"

# SR-1795: the MCP wrapper stamps ``server_staleness`` on every result when this
# checkout is far behind origin/main — true of many dev worktrees, and it would
# add a key to results tests compare exactly. Off for the suite; the staleness
# tests switch it back on with monkeypatch.
os.environ.setdefault("KICAD_MCP_STALENESS", "0")
# SR-2700: the Freerouting pass-cap memo lives in ~/.cache and changes a later
# run of the same job; a suite that routes a board twice must not read what
# an earlier test (or the user) learned. Its tests point it at a tmp file.
os.environ.setdefault("SILKREIN_FR_PASS_CAPS", "off")
# #255: the Mouser call window persists in the user's cache directory. A test's
# fake calls must never land there. Assigned, not defaulted: a developer who
# exports a real state directory must not have it written to either.
os.environ["SILKREIN_MOUSER_RATE_STATE"] = "off"

# #399: a developer's stored supplier keys must not switch live backends on
# in a test. Tests of the key files point this at their own tmp directory.
os.environ["SILKREIN_CREDENTIALS_DIR"] = os.path.join(os.path.dirname(__file__), "_no_credentials")
for _name in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY", "PCBWAY_API_KEY"):
    os.environ.pop(f"{_name}_FILE", None)
    os.environ.pop(f"{_name}_COMMAND", None)

#: Set to any non-empty value to keep the suite's bare ``mkdtemp()`` calls in
#: the system temp directory — i.e. to reproduce pre-SR-907 behaviour exactly.
#: This exists so the two candidate causes of the macOS red can be A/B'd on one
#: runner in one job (see ``.github/workflows/mac-tmpdir-probe.yml``); it is not
#: a knob anyone should need in normal use.
NO_REDIRECT_ENV = "SILKREIN_NO_TMPDIR_REDIRECT"

#: Sentinel distinguishing "key was absent" from "key was present but falsy"
#: when snapshotting a dict for :func:`seeded_footprints`.
_MISSING = object()


@contextlib.contextmanager
def seeded_footprints(*keys: str):
    """Snapshot ``FOOTPRINT_CATALOG`` / ``DEFAULT_SYMBOL_FOR_FOOTPRINT`` entries
    for ``keys`` around a block, restoring the *exact* prior state on exit —
    deletes whatever the block added, restores whatever it overwrote.

    Issue SR-960: ``FOOTPRINT_CATALOG`` is a process-global dict, and several test
    modules seed a real vendor footprint into it (plus the default-symbol table)
    via their own idempotent ``_register()`` helper, called from many test
    functions in the module — with no teardown, so the entry leaks into every
    test that runs afterward in the same process. Wrap the *module* in this (as
    a module-scoped autouse fixture) rather than hooking ``_register()`` itself:
    it works no matter how many times, or whether, ``_register()`` actually
    runs, and — because it snapshots at module-fixture setup, before any of the
    module's tests have run — it restores whatever was there *before this
    module started*, not an empty dict. That matters because some keys (e.g.
    ``RWL0009A``) are legitimately seeded by several sibling modules: this
    module's teardown must not blow away a key some earlier module in the same
    process is still relying on, and it doesn't, because it only ever restores
    to what IT observed at IT's own setup.

    Usage, at module scope::

        @pytest.fixture(scope="module", autouse=True)
        def _catalog_teardown():
            with seeded_footprints("RWL0009A"):
                yield
    """
    from kicad_mcp.authoring import pcb_writer

    catalog = pcb_writer.FOOTPRINT_CATALOG
    sym_table = pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT
    cat_saved = {k: catalog.get(k, _MISSING) for k in keys}
    sym_saved = {k: sym_table.get(k, _MISSING) for k in keys}
    try:
        yield
    finally:
        for k, v in cat_saved.items():
            if v is _MISSING:
                catalog.pop(k, None)
            else:
                catalog[k] = v
        for k, v in sym_saved.items():
            if v is _MISSING:
                sym_table.pop(k, None)
            else:
                sym_table[k] = v


@contextlib.contextmanager
def shipped_footprints():
    """``FOOTPRINT_CATALOG`` as shipped inside the block, and as it was after it.

    Some modules register a vendor footprint and never remove it, so a test whose
    recorded answer assumes the footprint is absent passed or failed by which
    modules its xdist worker had run first (#604).
    """
    from silkrein.parts.authoring.pcb.footprint_catalog import STATIC_FOOTPRINT_FAMILIES

    from kicad_mcp.authoring import pcb_writer

    added = set(pcb_writer.FOOTPRINT_CATALOG) - STATIC_FOOTPRINT_FAMILIES
    with seeded_footprints(*added):
        for key in added:
            del pcb_writer.FOOTPRINT_CATALOG[key]
            pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.pop(key, None)
        yield


@pytest.fixture(scope="module", autouse=True)
def _footprint_tables_guard(request):
    """#621: a module that leaves the footprint tables changed fails here
    (``tests/_catalog_guard.py``). Set up before the module's own fixtures, so it
    checks after they are torn down."""
    try:
        from tests import _catalog_guard as guard
    except ModuleNotFoundError:    # this conftest copied alone, as in _withheld_module
        yield
        return
    before = guard.snapshot()
    yield
    guard.check(request.node.nodeid, before)


@pytest.fixture(autouse=True)
def _fresh_mouser_windows():
    """#255: the Mouser limiter counts per key for the life of the process, so
    the suite's many ``api_key="k"`` backends would add up to a real 60 s wait."""
    yield
    rate = sys.modules.get("silkrein.parts.footprints.mouser_rate")
    if rate is not None:
        rate._WINDOWS.clear()


@pytest.fixture(autouse=True)
def _fab_figures_are_fresh(monkeypatch):
    """#748: a fab's figures warn 180 days after they were read. Fix the day, or the
    tests that expect no warnings would all start to fail on one."""
    import datetime

    from silkrein.core.authoring import fab_capabilities
    monkeypatch.setattr(fab_capabilities, "today", lambda: datetime.date(2026, 12, 24))


@pytest.fixture(scope="session", autouse=True)
def _reports_under_pytest_basetemp(tmp_path_factory):
    """#872: ``verify`` and ``design_review`` keep the last report of each design in the
    user's cache; a test's designs are not the user's."""
    from silkrein.core.report_folder import ENV_VAR
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV_VAR, str(tmp_path_factory.getbasetemp() / "silkrein_reports"))
        yield


@pytest.fixture(scope="session", autouse=True)
def _tempdir_under_pytest_basetemp(tmp_path_factory):
    """Point in-process ``tempfile`` at pytest's basetemp — issues SR-867 / SR-907.

    34 call sites across 17 test modules do
    ``Path(tempfile.mkdtemp()) / f"{fixture}.kicad_sch"`` — no prefix, no
    cleanup — so every corpus emission leaves a generic ``tmp*`` directory
    holding one schematic. Nothing removes them: the 2026-08-04 sweep of the
    dev box reclaimed **2,604** of them, and by 2026-08-06 the CI runner's
    ``~/.runner-tmp`` held **34,755** entries. The pathology is inode count,
    not volume, and it has stopped being only a disk problem — a sweep of that
    directory mid-job is the most likely cause of the ``FileNotFoundError``
    reds that SR-907 exists to explain.

    Rewriting all 34 sites to ``tmp_path`` would collide with every in-flight
    sch_gd branch and would not stop the 35th. Redirecting the module-level
    ``tempfile.tempdir`` instead makes every bare ``mkdtemp`` /
    ``NamedTemporaryFile`` in the suite land under pytest's own basetemp, which
    pytest garbage-collects (it keeps the last three runs). An unbounded leak
    becomes a bounded, self-pruning one, in one place.

    Deliberately **not** ``os.environ["TMPDIR"]``: subprocesses (the scaffold /
    determinism tests spawn fresh interpreters, ``kicad-cli``, ngspice,
    Freerouting) keep the real system temp. Their temp usage is not this leak,
    and a long basetemp path is exactly how you break an AF_UNIX socket at its
    108-character limit.

    ⚠ This is the change that was reverted out of SR-867's PR (`dfc35450`)
    because a macOS-only red appeared alongside it and the mechanism was not
    established. Set :data:`NO_REDIRECT_ENV` to reproduce the old behaviour.

    **It is established now, by measurement rather than argument.** A probe
    workflow ran both arms on the macOS runner itself, in one job, differing
    only in that env var (recoverable from this branch's history —
    ``.github/workflows/mac-tmpdir-probe.yml``, removed once it had answered):

    ==================================  ==============
    arm                                 result
    ==================================  ==============
    A — redirect OFF (== main)          3 passed, 3.67 s
    B — redirect ON (this fixture)      3 passed, 3.93 s
    ==================================  ==============

    on ``test_erc_clean``, ``test_gate_clears_real_erc_label_dangling`` and
    ``test_emitted_set_is_cwd_independent``, the three tests the red had hit.
    macOS ``$TMPDIR`` measured 48 chars, a ``mkdtemp`` under it 66; ``kicad-cli``
    wrote its report happily under the redirect. So the path-length / ``/private``
    theory is refuted for these tests.

    ⚠ What the probe does NOT cover: it ran the three tests **in isolation**,
    not under ``-n 8`` in a full suite, which is where the red actually
    happened. That regime is SR-931's subject — an xdist worker whose working
    directory is unlinked mid-run — and SR-931's account explains those failures
    better than the temp-sweep this issue originally inferred. If a path error
    returns under parallel load, read SR-931 first, not this fixture.

    **The one interaction with SR-931 worth knowing, stated against interest.**
    This fixture cannot *cause* a dead working directory: exactly two test
    modules ``chdir`` at all, one into the project dir and one into ``tmp_path``
    — and ``tmp_path`` already lives under basetemp whether or not this fixture
    exists. Nothing chdirs into a bare ``mkdtemp()`` dir, which is all this
    fixture relocates. But if SR-931's external deleter removes a basetemp
    mid-run, this fixture *widens the blast radius*: a bare ``mkdtemp()`` whose
    parent has vanished now raises where before it would have landed in ``/tmp``
    and survived. That is a trade against a leak measured at 2,604 dirs locally
    and 34,755 entries on the runner — worth taking, but if SR-931 turns out to
    be reproducible and frequent, revisit this ordering rather than assuming it
    still holds.
    """
    if os.environ.get(NO_REDIRECT_ENV):
        yield
        return
    original = tempfile.tempdir
    tempfile.tempdir = str(tmp_path_factory.getbasetemp())
    try:
        yield
    finally:
        tempfile.tempdir = original


_CWD_GUARD_DOC = """Issue SR-931 — one xdist worker loses its working directory mid-run.

Three nightlies on the SAME head (`96951e69`, 08-10/08-11/08-12) produced three
DIFFERENT failure sets, every one of them a path error, and all of them passing
serially. The decisive traceback is not the assertion — it is `os.getcwd()`
raising `FileNotFoundError` *by itself*:

    tests/test_ci_affected_fixtures.py:55: in _select
        monkeypatch.chdir(_PROJECT_DIR)
    _pytest/monkeypatch.py:386: in chdir
        self._cwd = os.getcwd()
    E   FileNotFoundError: [Errno 2] No such file or directory

Nothing is wrong with the path being changed *to*. The process's current
directory has been unlinked while the process stands in it, so every later
CWD-sensitive operation on that worker fails — including subprocesses, which
inherit it: the same runs log `kicad-cli … Error: Failed to get the working
directory (error 2)` from `tests/util/fixture_pool.py`, silently degrading
renders that nobody was watching.

WHAT THIS GUARD DOES NOT CLAIM. It does not know who deletes the directory. The
suite itself is not an obvious suspect: on 08-10 the victim was
`test_emitted_set_is_cwd_independent`, and it died on its FIRST line —
`here = os.getcwd()`, before its own `os.chdir` — so the worker was already
poisoned when it started, and that test is the only place in the tree that
chdirs anywhere deletable. The event also looks external and instantaneous:
that run's `Failed to get the working directory` warnings all carry timestamps
inside one 4-second window.

So the guard is an instrument first and a repair second:

  * ONE attributed red instead of a cascade. The first test to arrive after the
    event fails with the worker id, the previous test's node id, and the dead
    path — a name to bisect from, which three nightlies of scattered
    path errors never produced.
  * The worker is then put back where it started, so the rest of the run
    measures the code instead of the accident. That is the difference between a
    nightly that reports one environment failure and a nightly whose failure
    list is whatever happened to be scheduled behind it.

⚠ Do NOT "fix" this by deselecting the victims. They are SR-620's and SR-904's
guards, and the victim set is arbitrary — deselecting it silences working tests
and leaves the event in place.
"""

#: Per-process guard state. One dict rather than three module globals so the
#: hooks below mutate it in place — a rebind would need ``global``, and the
#: lint ratchet counts those.
#:
#:   session_cwd — where the worker was when the session began, i.e. the
#:                 directory to put it back into (each xdist worker has its own)
#:   prev_nodeid — the last test to run in this process, i.e. the last thing
#:                 that could have moved or unlinked the CWD before the damage
#:                 was noticed
#:   events      — every recovery, for the terminal summary:
#:                 (nodeid, prev_nodeid, detail)
_CWD_STATE: dict[str, object] = {"session_cwd": None, "prev_nodeid": None, "events": []}


def _cwd_events() -> list[tuple[str, str, str]]:
    return _CWD_STATE["events"]                       # type: ignore[return-value]


def _worker_id() -> str:
    return os.environ.get("PYTEST_XDIST_WORKER", "master")


def _warn_if_solver_job_running(numprocesses, env=os.environ, busy=None) -> str | None:
    """SR-2377 — a local ``-n`` run warns while the nightly openems-solver job runs.

    Warn, not wait: the job runs 5-7 h, too long to block an interactive run
    (the gate train, which is the long batch, waits instead). Serial runs, CI
    (``GITHUB_ACTIONS``) and ``SILKREIN_NO_NICE=1`` are left alone. Returns the
    message written to stderr, or None."""
    if not numprocesses or env.get("GITHUB_ACTIONS") or env.get("SILKREIN_NO_NICE") == "1":
        return None
    if busy is None:
        try:
            from kicad_mcp.ci_solver_job import solver_job_busy
            busy = solver_job_busy()
        except Exception:                 # a probe must never break a run
            return None
    if not busy:
        return None
    msg = (f"WARNING (SR-2377): the nightly openems-solver CI job is running on this "
           f"box; this -n {numprocesses} run will slow it. Consider waiting "
           f"(python kicad_mcp/ci_solver_job.py --wait) or a smaller -n.\n  "
           + busy.replace("\n", "\n  ") + "\n")
    sys.stderr.write(msg)
    return msg


def pytest_configure(config: pytest.Config) -> None:
    try:
        _CWD_STATE["session_cwd"] = os.getcwd()
    except OSError:                       # already poisoned before we started
        _CWD_STATE["session_cwd"] = str(config.rootpath)
    if _worker_id() == "master":
        _warn_if_solver_job_running(config.getoption("numprocesses", None))
    _arm_test_watchdog()                  # SR-810 — see the block comment below


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """SR-940 — mark the ``sch_gd_heavy`` ledger's node ids at collection time.

    ``tryfirst`` is load-bearing: ``-m`` deselection is itself a
    ``pytest_collection_modifyitems`` impl (``_pytest.mark``), so the marker has
    to be on the item before it runs or ``-m "not sch_gd_heavy"`` would see
    nothing. The ledger and why it is a ledger: ``tests/_sch_gd_heavy.py``.

    The watchdog / cwd-guard tests copy this conftest ALONE into a scratch
    project, where there is no ledger and no ``tests`` package — so no ledger
    beside this file means nothing to mark, not an import error.
    """
    if not os.path.exists(os.path.join(os.path.dirname(__file__), "_sch_gd_heavy.py")):
        return
    from tests._sch_gd_heavy import HEAVY_NODEIDS, MARKER

    for item in items:
        if item.nodeid in HEAVY_NODEIDS:
            item.add_marker(MARKER)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """Fail ONCE, attributed, then restore the CWD — see ``_CWD_GUARD_DOC``."""
    prev = _CWD_STATE["prev_nodeid"]
    _CWD_STATE["prev_nodeid"] = item.nodeid
    _RUNNING["item"] = item               # read by ``require_krt``
    try:
        os.getcwd()
    except OSError as exc:
        dead = exc
    else:
        return

    session_cwd = _CWD_STATE["session_cwd"]
    target = str(session_cwd) if session_cwd else str(item.config.rootpath)
    try:
        os.chdir(target)
        detail = f"restored CWD to {target}"
        recovered = True
    except OSError as exc:
        detail = f"could NOT restore CWD to {target}: {exc!r}"
        recovered = False

    prev_label = str(prev) if prev else "<none — first test on this worker>"
    _cwd_events().append((item.nodeid, prev_label, detail))
    # A warning, not just the terminal summary below: under xdist the events
    # live in the WORKER's process and its summary hook never reaches the
    # master's terminal, whereas warnings are forwarded and land in the run's
    # warnings summary. Recoveries after the first would otherwise be invisible.
    warnings.warn(
        f"SR-931: [{_worker_id()}] CWD died before {item.nodeid} "
        f"(previous test on this worker: {prev_label}) — {detail}",
        UserWarning, stacklevel=1)
    # First victim on this worker carries the red. Later tests only see the
    # restored directory, so the run's remaining signal is about the code.
    if recovered and len(_cwd_events()) > 1:
        return
    pytest.fail(
        f"SR-931: this worker's working directory was deleted out from under it.\n"
        f"  worker         : {_worker_id()}\n"
        f"  os.getcwd()    : {dead!r}\n"
        f"  session CWD    : {session_cwd}\n"
        f"  last test here : {prev_label}\n"
        f"  recovery       : {detail}\n"
        f"This test is the messenger, not the cause: it failed before running. "
        f"Something unlinked the directory the worker was standing in.",
        pytrace=False)


def _withheld_module():
    """``tests._withheld_data``, or None where ``tests`` is not importable.

    The SR-931 / SR-810 watchdog tests copy this conftest into a scratch project
    with no ``tests`` package; importing it unconditionally there turned every
    collect report into an INTERNALERROR (SR-3571)."""
    try:
        from tests import _withheld_data
    except ModuleNotFoundError:
        return None
    return _withheld_data


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    """A failure caused by a third-party file this checkout does not carry is a
    skip (SR-3571, ``tests/_withheld_data.py``)."""
    report = yield
    withheld = _withheld_module()
    if withheld is not None:
        withheld.skip_report_if_withheld(report, call)
    return report


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector: pytest.Collector):
    """The same for a module that reads a withheld file at import."""
    report = yield
    withheld = _withheld_module()
    if withheld is not None:
        withheld.skip_collect_report_if_withheld(report)
    return report


def pytest_terminal_summary(terminalreporter) -> None:
    with contextlib.suppress(ImportError):    # this conftest copied alone, as in _withheld_module
        from tests import _missing_tools
        _missing_tools.report(terminalreporter)
    if not _cwd_events():
        return
    terminalreporter.write_sep("=", "SR-931 working-directory recoveries", red=True)
    for nodeid, prev, detail in _cwd_events():
        terminalreporter.write_line(
            f"[{_worker_id()}] CWD died before {nodeid} (previous test: {prev}) — {detail}")


# --- SR-810: the session-exit watchdog -----------------------------------------
#
# The nightly-heavy `remainder` shard finished ALL its tests in ~55-58 min on
# 08-20 and 08-22 (90/91 completions, last at T+~58 min) and then sat IDLE
# until its 180-min cap killed it — the runner cleanup terminated 5 orphan
# python processes (the xdist master + workers), and no pytest summary was
# ever printed. The shard was never slow; pytest fails to EXIT after the last
# test, and the hang has been billed as "the tail is > cap" for weeks.
#
# This watchdog is the SR-943 pattern at session scope: when armed (env
# ``KICAD_MCP_EXIT_WATCHDOG_S``, seconds; unset = off, so local runs are
# untouched), every process — master and each xdist worker runs this hook —
# arms ``faulthandler.dump_traceback_later(timeout, exit=True)`` at
# sessionfinish. A healthy process exits long before the timer and nothing
# fires. A hung one dumps EVERY thread's stack to stderr (which reaches the
# job log) and hard-exits, so the job completes ~timeout after its last test
# with the guilty thread NAMED, instead of burning silently to the cap.
#
# Deliberately no cancel: exit is expected within seconds, the timer dies
# with the process, and a cancel registered via atexit would run FIRST (LIFO)
# and disarm the watchdog before a hanging atexit callback — the one place it
# must still be armed.

def pytest_sessionfinish(session, exitstatus) -> None:
    raw = os.environ.get("KICAD_MCP_EXIT_WATCHDOG_S")
    if not raw:
        return
    try:
        timeout = float(raw)
    except ValueError:
        return
    import faulthandler
    import sys
    print(f"SR-810: exit watchdog armed ({timeout:.0f}s) on "
          f"[{_worker_id()}] — a hang past that dumps all stacks and exits",
          file=sys.stderr, flush=True)
    faulthandler.dump_traceback_later(timeout, exit=True)


# --- SR-810: the PER-TEST watchdog ---------------------------------------------
#
# The session-exit watchdog above covers a hang AFTER the last test. It cannot
# cover the hang that actually killed `remainder` on seven consecutive nights:
# SR-1084 diffed the dispatched-vs-reported xdist node ids on the 08-16..08-22
# logs and found TWO tests still inside ``pytest_runtest_protocol`` when the
# 180-min cap fired. ``pytest_sessionfinish`` is never reached on a run with
# that shape, so ``KICAD_MCP_EXIT_WATCHDOG_S`` never arms and the banner it
# prints never appears. The shard is cancelled with nothing to show — which is
# exactly the state SR-810's exit criterion forbids.
#
# So: a second instrument, scoped to ONE TEST. When armed (env
# ``KICAD_MCP_TEST_WATCHDOG_S``, seconds; unset = off, so local runs and the PR
# lane are untouched), a test that has been running longer than that gets its
# node id, its worker id and EVERY thread's stack written to the job log while
# it is still hanging. The job may still burn to its cap — but it burns with
# the guilty test NAMED.
#
# Three deliberate choices, each measured rather than assumed:
#
# 1. IT DOES NOT KILL ANYTHING (no ``exit=True``, no ``os._exit``). Under
#    ``--dist=loadfile`` a dead worker takes its whole queued file list with
#    it, and xdist re-dispatches the hung test to a replacement worker, which
#    hangs and dies too. Measured with pytest-timeout's ``--timeout-method=
#    thread`` on a 2-test toy: NINE crash/restart cycles (the default
#    ``--max-worker-restart`` budget), every one of them burning the full
#    timeout, and — because the dump died with the process — not one line of
#    stack in the output. A dump that names the hang and then lets the cap do
#    its job is strictly more informative and costs the run nothing.
#
# 2. IT WRITES TO A PRE-CAPTURE COPY OF STDERR, not to ``sys.stderr``.
#    Measured: during a test, both ``sys.stderr`` and raw fd 2 ARE the
#    per-test capture buffer, which pytest only flushes when the test ends —
#    i.e. never, for the hang this exists to name. A dup of fd 2 taken
#    EARLIER, at configure time, still points at the job's stderr and shows up
#    in the log immediately, from an xdist worker as well as the master. See
#    :func:`_uncaptured_stderr_fd`. This is the single detail that decides
#    whether the instrument is visible or useless, and it is why
#    pytest-timeout's thread method printed nothing above.
#
# 3. IT USES BOTH A PYTHON THREAD AND ``faulthandler``. The Python thread is
#    what can name the NODE ID (faulthandler only knows frames). But a Python
#    thread needs the GIL, so it is mute exactly when the hang is a C
#    extension holding it — and this suite runs native solvers.
#    ``dump_traceback_later`` runs on a raw C thread that needs no GIL, so it
#    still dumps, and its traceback names the test function's frame. Belt and
#    braces, ~10 lines. ``repeat=True`` is the other half of the prize: two
#    identical dumps an interval apart prove STUCK rather than merely slow.
#
# The two watchdogs share faulthandler's single global timer, which is safe
# because they never overlap: the per-test timer is cancelled in the protocol
# wrapper's ``finally`` — i.e. before the last test returns — and the
# session-exit one is armed later, at ``pytest_sessionfinish``.

TEST_WATCHDOG_ENV = "KICAD_MCP_TEST_WATCHDOG_S"

#: Single-slot holder for this process's watchdog, filled by
#: :func:`pytest_configure`. A dict rather than a rebound module global for the
#: same reason ``_CWD_STATE`` above is one: no ``global`` statement.
_TEST_WATCHDOG: dict[str, _PerTestWatchdog | None] = {"watchdog": None}


def _uncaptured_stderr_fd() -> int:
    """A dup of the real stderr, taken at ``pytest_configure`` time.

    WHEN this runs is the whole trick, and it is measured, not assumed
    (serial and ``-n 2``, ``os.fstat`` on both ends):

      at pytest_configure : fd 2 -> the job's stderr pipe   (dev=15)
      during a test       : fd 2 -> the capture buffer file (dev=66313)

    pytest keeps global capture SUSPENDED outside collection and the test
    phases, so at configure time fd 2 is still the real thing and a plain dup
    of it is a permanently valid handle on the log. Take the same dup one
    phase later — lazily, at the moment the watchdog fires — and it is a
    handle on the per-test capture buffer, which pytest flushes when the test
    ENDS, i.e. never, for the hang this exists to name. That is the entire
    difference between an instrument and a silent one, and it is why
    pytest-timeout's thread method dumps nothing usable here.

    Under xdist this is the WORKER's fd 2, which execnet leaves inherited from
    the master — so a worker's writes land in the job log too (verified).
    """
    return os.dup(2)


class _PerTestWatchdog:
    """Names the test this process has been stuck inside for too long."""

    def __init__(self, timeout: float, fd: int) -> None:
        self._timeout = timeout
        self._fd = fd
        self._cv = threading.Condition()
        self._nodeid: str | None = None
        #: Bumped on every arm/disarm; the reporting thread uses it to notice
        #: that the test it was watching has moved on.
        self._gen = 0
        threading.Thread(target=self._run, name="kicad-mcp-test-watchdog",
                         daemon=True).start()

    # -- called from the main thread, around each test ------------------------
    def arm(self, nodeid: str) -> None:
        with self._cv:
            self._nodeid = nodeid
            self._gen += 1
            self._cv.notify_all()
        faulthandler.dump_traceback_later(self._timeout, repeat=True,
                                          file=self._fd, exit=False)

    def disarm(self) -> None:
        faulthandler.cancel_dump_traceback_later()
        with self._cv:
            self._nodeid = None
            self._gen += 1
            self._cv.notify_all()

    # -- the reporting thread -------------------------------------------------
    def _run(self) -> None:
        with self._cv:
            while True:
                while self._nodeid is None:
                    self._cv.wait()
                gen, nodeid, n = self._gen, self._nodeid, 0
                # A monotonic DEADLINE, not a bare ``wait(timeout)``: a
                # spurious wakeup would otherwise be indistinguishable from
                # the interval elapsing, and the instrument would cry wolf on
                # a healthy test.
                deadline = time.monotonic() + self._timeout
                while self._gen == gen:                   # else: test finished
                    now = time.monotonic()
                    if now < deadline:
                        self._cv.wait(deadline - now)
                        continue
                    n += 1
                    deadline = now + self._timeout
                    self._say(f"SR-810: per-test watchdog FIRED — [{_worker_id()}] "
                              f"has been inside {nodeid} for more than "
                              f"{self._timeout * n:.0f}s (dump {n}); the "
                              f"all-thread stack dump for it is adjacent in "
                              f"this log. Identical stacks across successive "
                              f"dumps mean STUCK, not merely slow.")

    def _say(self, msg: str) -> None:
        with contextlib.suppress(OSError):    # log pipe gone; nothing to do
            os.write(self._fd, (msg + "\n").encode())


def _arm_test_watchdog() -> None:
    """Start this process's per-test watchdog, if the env asks for one.

    Called from ``pytest_configure`` — see :func:`_uncaptured_stderr_fd` for
    why that timing is load-bearing rather than incidental. Every process runs
    it, the xdist master and each worker alike, so each one watches the test
    IT is running and reports under its own worker id.
    """
    raw = os.environ.get(TEST_WATCHDOG_ENV)
    if not raw:
        return
    try:
        timeout = float(raw)
    except ValueError:
        return
    if timeout <= 0:
        return
    fd = _uncaptured_stderr_fd()
    _TEST_WATCHDOG["watchdog"] = _PerTestWatchdog(timeout, fd)
    os.write(fd, (f"SR-810: per-test watchdog armed ({timeout:.0f}s) on "
                  f"[{_worker_id()}] — any test running longer than that is "
                  f"named in this log while it is still hanging\n").encode())


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None):
    """Arm the per-test watchdog for the whole of this test's protocol.

    ``pytest_runtest_protocol`` — not ``runtest_call`` — on purpose: SR-1084's
    two hangs are inside the protocol, and a fixture that never returns hangs
    the shard exactly as thoroughly as a test body that never returns.
    """
    watchdog = _TEST_WATCHDOG["watchdog"]
    if watchdog is None:
        return (yield)
    watchdog.arm(item.nodeid)
    try:
        return (yield)
    finally:
        watchdog.disarm()


# --- SR-1112: a REQUIRED toolchain that is missing must be red, not a skip -----
#
# A test that drives an external toolchain (KiCadRoutingTools, the
# openEMS/CSXCAD bindings, …) has to skip where the toolchain genuinely is not
# installed — the macOS runner has no KRT, most boxes have no CSXCAD. But on a
# lane that is *supposed* to carry it (nightly's Linux baseline) that same skip
# is a gate reading green without asserting its thing, which this guide calls a
# bug rather than a gap.
#
# The escape hatch is one env var per toolchain, ``KICAD_MCP_<TOOL>_REQUIRED``:
# set it on such a lane and "absent" becomes a hard FAILURE naming what was
# missing and why. SR-1088 introduced this for KRT but only ``test_pcb_toys.py``
# honoured it; SR-1112 lifted the logic here so there is ONE implementation and
# one convention, and SR-1087's openEMS wiring tests (a bare bindings ``skipif``
# in a module whose docstring calls itself the anti-vacuity gate) adopt it too.

#: Assert-this-lane-has-KiCadRoutingTools (SR-1088, wired into ``nightly.yml``).
KRT_REQUIRED_ENV = "KICAD_MCP_KRT_REQUIRED"

#: Assert-this-lane-has-the-openEMS/CSXCAD-bindings (SR-1112).
OPENEMS_REQUIRED_ENV = "KICAD_MCP_OPENEMS_REQUIRED"

#: Assert-a-solve-on-this-lane-actually-RAN (SR-1177). Deliberately a SECOND var,
#: not a reuse of the one above: "CSXCAD imports" and "the FDTD engine completed
#: a solve" are two different toolchain facts, and the acceptance tests that
#: bare-skipped on ``ok=False`` were declining for the second reason. Folding
#: them onto the bindings var would make ``KICAD_MCP_OPENEMS_REQUIRED=1`` assert
#: something it never promised — and would make a mesh/budget failure
#: indistinguishable from a missing install.
OPENEMS_SOLVER_REQUIRED_ENV = "KICAD_MCP_OPENEMS_SOLVER_REQUIRED"


def toolchain_required(env_var: str) -> bool:
    """Is *env_var* claiming "this lane HAS the toolchain"? ``""``/``"0"`` = no."""
    return os.environ.get(env_var, "") not in ("", "0")


def require_toolchain(name: str, available: bool, why: str, env_var: str) -> None:
    """Gate a test on an external toolchain — never quietly, never vacuously.

    Where the toolchain is genuinely absent this skips, but the reason names
    *what* was resolved (or why nothing was) instead of a bare "not installed".
    Where ``env_var`` is set the absence is a hard failure — the same "a missing
    tool must be a loud red, not a quiet skip" rule nightly-heavy applies to the
    Freerouting JDK (SR-307).
    """
    if available:
        return
    if toolchain_required(env_var):
        pytest.fail(f"{env_var} is set, but {name} is unavailable here: {why}")
    pytest.skip(f"{name} unavailable: {why} "
                f"(set {env_var}=1 to make this a hard failure)")


def toolchain_gate(name: str, state, env_var: str):
    """Decorator form of :func:`require_toolchain`, for a whole test function.

    The drop-in for a bare ``pytest.mark.skipif(not <tool>_available, …)``: a
    ``skipif`` mark can only ever *skip*, which is precisely the defect. This
    defers the verdict to call time so the ``KICAD_MCP_*_REQUIRED`` hatch
    applies, and ``functools.wraps`` carries ``pytestmark`` and the fixture
    signature through untouched (stack it above ``parametrize`` as usual).

    *state* is a zero-arg callable returning ``(available, why)``.
    """
    def decorate(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            available, why = state()
            require_toolchain(name, available, why, env_var)
            return fn(*args, **kwargs)
        return wrapper
    return decorate


# --- KiCadRoutingTools -------------------------------------------------------

#: Probe cache, keyed on the env that *selects* a checkout, so a test which
#: monkeypatches ``KICAD_ROUTING_TOOLS_DIR`` at an empty dir still sees the
#: forced-absent answer (the five lifted call sites re-probed every call) while
#: a repeat call in the same environment stays free (``test_pcb_toys`` probed
#: once per module). Keyed, not global: both behaviours survive the lift.
_KRT_PROBE: dict[tuple[str, str], tuple[bool, str]] = {}


def _probe_krt() -> tuple[bool, str]:
    try:
        from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
        backend = KiCadRoutingToolsBackend()
        ok, why = backend.available()
        return bool(ok), (f"KRT v{backend.version} at {backend.dir}"
                          if ok else str(why))
    except Exception as exc:  # import/probe failure reads as "absent", loudly
        return False, f"{type(exc).__name__}: {exc}"


def krt_state() -> tuple[bool, str]:
    """``(available, why)`` — ``why`` names the RESOLVED checkout either way.

    Which KRT answered matters as much as whether one did: the box carries two
    (the pinned ``references/KiCadRoutingTools`` submodule and the legacy
    ``~/.local/opt`` install), they are versions apart, and SR-1074 was a
    behaviour delta between them that only one of the two ever saw.
    """
    key = (os.environ.get("KICAD_ROUTING_TOOLS_DIR", ""),
           os.environ.get("KICAD_ROUTING_TOOLS_PYTHON", ""))
    hit = _KRT_PROBE.get(key)
    if hit is None:
        hit = _KRT_PROBE[key] = _probe_krt()
    return hit


@pytest.fixture
def fake_krt_interpreter_deps_ok(monkeypatch):
    """Exempt the TEST interpreter from ``available()``'s deps probe (SR-1615).

    The fake-KRT unit tests build a checkout under ``tmp_path``, hand it
    ``python=sys.executable`` and patch ``subprocess.run`` to assert on the
    command line — so the probe would run through the fake (or, unpatched,
    fail on kicad_mcp's venv, which has no shapely) and refuse the route
    before the command is built. Only ``sys.executable`` is exempted: a live
    KRT test in the same module resolves the checkout's own ``.venv``, which
    still gets the real probe."""
    from kicad_mcp.autorouter import krt_deps
    real = krt_deps._krt_deps_problem

    def probe(python, cwd=None):
        return "" if python == sys.executable else real(python, cwd=cwd)

    monkeypatch.setattr(krt_deps, "_krt_deps_problem", probe)


#: The test now in setup or call. Set by ``pytest_runtest_setup``.
_RUNNING: dict[str, pytest.Item | None] = {"item": None}

#: The marks the hosted ``routing`` lane collects (``.github/ci_shards.py``).
#: It is the only full lane with KRT: a KRT test with none of these skips in
#: every lane that sees it.
KRT_LANE_MARKS = frozenset({"krt", "freerouting", "bbox"})


def _require_krt_lane() -> None:
    """Fail a KRT test that no CI lane would run (#1008).

    67 of them had no mark: they skipped on every pull request, and the nightly
    lane never collected them. Checked before KRT is looked for, so the author
    sees it with or without KRT.
    """
    item = _RUNNING["item"]
    if item is None:
        pytest.fail("import the KRT gate from tests.conftest, not conftest: "
                    "this copy does not know which test is running")
    if not KRT_LANE_MARKS & {m.name for m in item.iter_markers()}:
        pytest.fail(f"{item.nodeid} needs KiCadRoutingTools but has no lane mark, so no "
                    "CI lane runs it: add @requires_krt or @pytest.mark.krt (#1008)")


def require_krt() -> None:
    """Skip (or, under ``KICAD_MCP_KRT_REQUIRED``, FAIL) without KRT. The test
    that calls this, itself or through a fixture, needs ``@pytest.mark.krt``."""
    _require_krt_lane()
    ok, why = krt_state()
    require_toolchain("KiCadRoutingTools", ok, why, KRT_REQUIRED_ENV)


def requires_krt(fn):
    """:func:`require_krt` as a decorator, with the ``krt`` mark it needs."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        require_krt()
        return fn(*args, **kwargs)
    return pytest.mark.krt(wrapper)


# --- openEMS / CSXCAD python bindings ----------------------------------------

def openems_bindings_state() -> tuple[bool, str]:
    """``(available, why)`` for the CSXCAD/openEMS *bindings* (no solver run)."""
    try:
        import CSXCAD  # noqa: F401
        import openEMS  # noqa: F401
    except Exception as exc:
        return False, (f"{type(exc).__name__}: {exc} — see "
                       "design/phase_7c_openems_scope.md")
    return True, "CSXCAD + openEMS bindings importable"


def require_openems_bindings() -> None:
    """Skip (or, under ``KICAD_MCP_OPENEMS_REQUIRED``, FAIL) without bindings."""
    ok, why = openems_bindings_state()
    require_toolchain("openEMS/CSXCAD python bindings", ok, why,
                      OPENEMS_REQUIRED_ENV)


#: Decorator replacing a bare ``skipif(not bindings_available(), …)``.
requires_openems_bindings = toolchain_gate(
    "openEMS/CSXCAD python bindings", openems_bindings_state,
    OPENEMS_REQUIRED_ENV)


# --- an openEMS solver RUN ---------------------------------------------------

def openems_solver_run_state(result: dict) -> tuple[bool, str]:
    """``(ran, why)`` for one solver result dict (``{"ok": …, "error": …}``).

    Not a probe like the two above — nothing can be asked in advance here. A
    solve is only known to have run once it has, so the "toolchain fact" is the
    result the caller already holds; this just reads it in the shared shape so
    it can go through :func:`require_toolchain` like everything else.
    """
    if result.get("ok"):
        return True, "the solver returned a result"
    return False, str(result.get("error")
                      or "the solver returned ok=False and named no error")


def require_openems_solver_run(result: dict) -> None:
    """Skip (or, under ``KICAD_MCP_OPENEMS_SOLVER_REQUIRED``, FAIL) on no solve.

    SR-1177: the two meander-acceptance modules guarded their engine runs with a
    bare ``pytest.skip(f"solver unavailable: …")``. That is the SR-1112 defect in
    its second flavour — the *bindings* were never the question there, and a
    skip meant the nightly ``-m openems`` tier, whose entire reason to exist is
    to run the engine, reported green having run nothing.
    """
    ran, why = openems_solver_run_state(result)
    require_toolchain("an openEMS solver run", ran, why,
                      OPENEMS_SOLVER_REQUIRED_ENV)


@pytest.fixture
def krt():
    """Fixture form of :func:`require_krt` — for ``usefixtures``/argument use."""
    require_krt()
    return krt_state()


@pytest.fixture
def openems_bindings():
    """Fixture form of :func:`require_openems_bindings`."""
    require_openems_bindings()
    return openems_bindings_state()
