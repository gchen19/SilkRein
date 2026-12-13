"""Issue SR-867 — who owns an openEMS simulation working directory.

The leak this pins down had no test, no CI signal and no user-visible symptom
until ``/`` hit 99 % full: every solve that did **not** name a ``sim_dir``
fell back to ``tempfile.mkdtemp()`` and nothing ever removed the directory
(``FDTD.Run(cleanup=True)`` cleans openEMS's own intermediates *inside* it).
2,673 dirs / 837 MB were swept off the dev box on 2026-08-04.

So the tests here are about *directory lifetime*, not physics, and none of
them needs the solver — the ownership lives entirely in
:func:`~kicad_mcp.openems.workdir.manages_sim_workdir`, and a stubbed body is
a sharper instrument than a 30-minute FDTD run for asking "what is left in
TMPDIR when this returns".

Three cases, all three asserted, because the fix is a *contract* and the
middle one is the one a careless fix breaks:

1. no ``sim_dir`` → removed on return (the leak),
2. explicit ``sim_dir`` → **kept, untouched** (the debugging workflow: an
   explicit directory is a deliberate keep-the-artifacts request that several
   study scripts under ``scripts/`` depend on),
3. no ``sim_dir`` + ``keep_sim_dir=True`` → kept (declared retention).

Plus the anti-regression guard: every solver entry point in the package must
carry the decorator, and no module may reach for ``mkdtemp`` on its own again.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.openems import diagnose, farfield, ifa, run
from kicad_mcp.openems.workdir import manages_sim_workdir
from tests.util.product_tree import product_files
from tests.util.rebind import rebind_everywhere

#: Every solver entry point that owns a fallback workdir, with the prefix it
#: must use. Adding a solve without adding it here is the failure mode the
#: guard test exists to catch.
SOLVER_ENTRY_POINTS = [
    (run.simulate_microstrip, "kicad_mcp_openems_"),
    (run.simulate_ports, "kicad_mcp_openems_ports_"),
    (run.simulate_coupled_lines, "kicad_mcp_openems_diff_"),
    (farfield.simulate_dipole_farfield, "kicad_mcp_dipole_"),
    (farfield.simulate_patch_farfield, "kicad_mcp_patch_"),
    (ifa.simulate_ifa, "kicad_mcp_ifa_"),
    (diagnose.check_rasterized_connectivity, "kicad_mcp_pec_gate_"),
]


@pytest.fixture()
def tmpdir_root(tmp_path, monkeypatch):
    """Point ``tempfile.mkdtemp`` at an empty directory we can count."""
    root = tmp_path / "tmproot"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def _entries(root: Path) -> int:
    return len(list(root.iterdir()))


class EngineExploded(RuntimeError):
    """What an FDTD run raising mid-solve looks like to the decorator."""


@manages_sim_workdir("kicad_mcp_test_")
def _fake_solve(*, sim_dir=None, fail=False, ok=True):
    """A solve-shaped body: writes an artifact, reports the path it used."""
    (Path(sim_dir) / "fields.dump").write_text("x" * 64)
    if fail:
        raise EngineExploded
    return {"ok": ok, "sim_path": str(sim_dir),
            **({} if ok else {"error": f"no PEC dump in {sim_dir}"})}


# ---------------------------------------------------------------------------
# The three cases of the contract
# ---------------------------------------------------------------------------


def test_fallback_workdir_is_removed_and_leaves_tmpdir_unchanged(tmpdir_root):
    """N runs without a ``sim_dir`` leave the TMPDIR entry count unchanged.

    The count, not the existence of one path: an unbounded leak is only
    visible as growth, which is exactly why it went unnoticed for months.
    """
    before = _entries(tmpdir_root)
    for _ in range(5):
        res = _fake_solve()
        assert res["ok"]
        assert res["sim_dir_kept"] is False
        # A removed directory must not be reported as if it still existed.
        assert res["sim_path"] is None
    assert _entries(tmpdir_root) == before == 0


def test_explicit_sim_dir_is_kept_untouched(tmpdir_root, tmp_path):
    """The debugging workflow: a caller-named directory survives with its
    artifacts, and nothing in TMPDIR is created on its behalf."""
    mine = tmp_path / "my_sim"
    mine.mkdir()
    (mine / "pre_existing.txt").write_text("do not touch")

    res = _fake_solve(sim_dir=str(mine))

    assert res["sim_dir_kept"] is True
    assert res["sim_path"] == str(mine)
    assert mine.is_dir()
    assert (mine / "pre_existing.txt").read_text() == "do not touch"
    assert (mine / "fields.dump").is_file()          # the engine's output
    assert _entries(tmpdir_root) == 0                # no fallback was made


def test_keep_sim_dir_keeps_the_fallback(tmpdir_root):
    """Declared retention: no ``sim_dir``, but the caller asked to keep it."""
    res = _fake_solve(keep_sim_dir=True)

    assert res["sim_dir_kept"] is True
    kept = Path(res["sim_path"])
    assert kept.is_dir()
    assert kept.parent == tmpdir_root
    assert kept.name.startswith("kicad_mcp_test_")
    assert (kept / "fields.dump").is_file()
    assert _entries(tmpdir_root) == 1


# ---------------------------------------------------------------------------
# Edges: exceptions, failed results, kwargs pass-through
# ---------------------------------------------------------------------------


def test_exception_removes_the_fallback_and_propagates(tmpdir_root):
    with pytest.raises(EngineExploded):
        _fake_solve(fail=True)
    assert _entries(tmpdir_root) == 0


def test_exception_leaves_an_explicit_sim_dir_alone(tmpdir_root, tmp_path):
    mine = tmp_path / "keepme"
    mine.mkdir()
    with pytest.raises(EngineExploded):
        _fake_solve(sim_dir=str(mine), fail=True)
    assert (mine / "fields.dump").is_file()


def test_failed_result_that_names_the_path_gets_the_rerun_hint(tmpdir_root):
    """A dead path in an error message is worse than no path: say how to keep
    it. (The removal is deliberately unconditional on ``ok`` — a contract that
    depends on the result is one nobody can state.)"""
    res = _fake_solve(ok=False)
    assert res["ok"] is False
    assert "keep_sim_dir=True" in res["error"]
    assert _entries(tmpdir_root) == 0


def test_body_that_chdirs_into_sim_dir_is_rescued_before_rmtree(tmpdir_root):
    """Issue SR-942 defense-in-depth.

    ``FDTD.Run`` (the installed openEMS bindings, not this package) chdirs
    into the sim directory and never chdirs back on any exit path. Every
    call site is now guarded with ``preserve_cwd()``, but
    ``manages_sim_workdir`` should not depend on every call site getting
    that right forever — it should notice the CWD is inside the directory
    it is about to remove and step out *before* the ``rmtree``, so the
    process is never left standing in a directory that no longer exists.

    No real FDTD run needed: a stub body that ``os.chdir``'s into its
    ``sim_dir`` reproduces the exact shape an unguarded ``Run`` leaves
    behind, cheaply.
    """
    orig_cwd = os.getcwd()
    captured: dict = {}

    @manages_sim_workdir("kicad_mcp_test_chdir_")
    def _chdir_and_return(*, sim_dir=None):
        captured["path"] = str(sim_dir)
        os.chdir(sim_dir)
        return {"ok": True, "sim_path": str(sim_dir)}

    try:
        res = _chdir_and_return()
        # Must succeed at all — if the wrapper left us in a deleted
        # directory, os.getcwd() itself raises FileNotFoundError here.
        cwd_after = os.getcwd()
        assert os.path.isdir(cwd_after)
        assert not cwd_after.startswith(captured["path"])
    finally:
        os.chdir(orig_cwd)

    assert res["sim_dir_kept"] is False
    assert not os.path.isdir(captured["path"])


def test_body_that_chdirs_into_sim_dir_is_rescued_on_exception(tmpdir_root):
    """Same rescue, on the exception path — a solve that chdirs in and then
    raises must not strand the process either."""
    orig_cwd = os.getcwd()
    captured: dict = {}

    @manages_sim_workdir("kicad_mcp_test_chdir_exc_")
    def _chdir_and_raise(*, sim_dir=None):
        captured["path"] = str(sim_dir)
        os.chdir(sim_dir)
        raise EngineExploded

    try:
        with pytest.raises(EngineExploded):
            _chdir_and_raise()
        cwd_after = os.getcwd()
        assert os.path.isdir(cwd_after)
        assert not cwd_after.startswith(captured["path"])
    finally:
        os.chdir(orig_cwd)

    assert not os.path.isdir(captured["path"])


def test_positional_and_keyword_arguments_survive_the_wrapper(tmpdir_root):
    @manages_sim_workdir("kicad_mcp_test_args_")
    def solve(a, b, *, c=0, sim_dir=None):
        assert Path(sim_dir).is_dir()
        return {"ok": True, "sum": a + b + c, "sim_path": sim_dir}

    assert solve(1, 2, c=3)["sum"] == 6
    assert _entries(tmpdir_root) == 0


# ---------------------------------------------------------------------------
# The anti-regression guard: this class cannot silently come back
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("fn", "prefix"), SOLVER_ENTRY_POINTS,
                         ids=lambda v: v if isinstance(v, str) else v.__name__)
def test_every_solver_entry_point_owns_its_workdir(fn, prefix):
    assert getattr(fn, "manages_sim_workdir", None) == prefix, (
        f"{fn.__name__} lost @manages_sim_workdir — every solve that can fall "
        "back to a temp directory needs an owner (SR-867)")


def test_no_openems_module_reaches_for_mkdtemp_itself():
    """``workdir.py`` is the only place in the package allowed to make one.

    Grepping the source is crude, but it is the check that would have caught
    all six original sites at once — and a new ``sim_dir or mkdtemp()`` in a
    seventh is exactly how the leak came back the first time.
    """
    offenders = []
    for path in product_files("openems", recursive=False).values():   # moved code too (SR-3087)
        if path.name == "workdir.py":
            continue
        for n, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]          # prose may name it freely
            if re.search(r"\bmkdtemp\s*\(", code):
                offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert not offenders, (
        "openEMS modules must take their workdir from @manages_sim_workdir, "
        "not mkdtemp directly (SR-867): " + "; ".join(offenders))


# ---------------------------------------------------------------------------
# The real entry points, with the engine stubbed out
# ---------------------------------------------------------------------------


class _NoBackend:
    """Stands in for ``OpenEMSBackend`` so the real decorated function runs
    end-to-end (workdir created, body entered, workdir released) in
    milliseconds instead of minutes."""

    @staticmethod
    def available():
        return {"available": False, "reason": "stubbed for SR-867 workdir test"}


def test_real_simulate_microstrip_leaves_nothing_behind(tmpdir_root,
                                                        monkeypatch):
    rebind_everywhere(monkeypatch, run, "OpenEMSBackend", _NoBackend)
    for _ in range(5):
        res = run.simulate_microstrip("nonexistent.kicad_pcb")
        assert res["ok"] is False
    assert _entries(tmpdir_root) == 0


def test_real_simulate_microstrip_keeps_an_explicit_sim_dir(tmpdir_root,
                                                            tmp_path,
                                                            monkeypatch):
    rebind_everywhere(monkeypatch, run, "OpenEMSBackend", _NoBackend)
    mine = tmp_path / "explicit"
    mine.mkdir()
    res = run.simulate_microstrip("nonexistent.kicad_pcb", sim_dir=str(mine))
    assert res["sim_dir_kept"] is True
    assert mine.is_dir()
    assert _entries(tmpdir_root) == 0


def test_full_matrix_gives_every_excitation_its_own_workdir(tmpdir_root,
                                                            monkeypatch):
    """SR-867 secondary: the N×N path used to pass ``sim_dir=None`` for *every*
    drive — so an explicit ``sim_dir`` was silently ignored and an N-port
    matrix leaked N directories. Each drive now gets a suffixed sibling of the
    caller's directory (and the fallback is owned per drive)."""
    seen = []

    def _fake_ports(pcb_path, ports, *, driven_port=0, sim_dir=None,
                    keep_sim_dir=False, **kw):
        seen.append((driven_port, sim_dir, keep_sim_dir))
        i = driven_port + 1
        return {"ok": True, "s_db": {f"S1{i}": [0.0]}, "s_deg": {f"S1{i}": [0.0]},
                "engine_health": {"healthy": True}, "freq_hz": [1e9],
                "mesh": {}, "geometry": {}, "warnings": [], "sim_path": sim_dir}

    rebind_everywhere(monkeypatch, run, "OpenEMSBackend", _AvailableBackend)
    rebind_everywhere(monkeypatch, run, "auto_ports",
        lambda *a, **k: [{"at": [0, 0]}, {"at": [1, 0]}])
    rebind_everywhere(monkeypatch, run, "simulate_ports", _fake_ports)

    res = run.simulate_net("board.kicad_pcb", "RF", f_max_hz=5e9,
                           full_matrix=True, sim_dir="/somewhere/mine")
    assert res["ok"]
    assert [s[1] for s in seen] == ["/somewhere/mine_drive0",
                                    "/somewhere/mine_drive1"]

    seen.clear()
    run.simulate_net("board.kicad_pcb", "RF", f_max_hz=5e9, full_matrix=True)
    assert [s[1] for s in seen] == [None, None]      # each drive owns its own
    assert _entries(tmpdir_root) == 0


class _AvailableBackend:
    @staticmethod
    def available():
        return {"available": True}


# ---------------------------------------------------------------------------
# SR-907: the suite's own bare mkdtemp() dirs
# ---------------------------------------------------------------------------


def test_suite_temp_dirs_land_under_pytest_basetemp(tmp_path_factory):
    """34 sites across 17 test modules call bare ``tempfile.mkdtemp()`` and
    never clean up — 2,604 generic ``tmp*`` dirs were swept off the dev box on
    2026-08-04, and the CI runner's ``~/.runner-tmp`` held 34,755 entries two
    days later. ``tests/conftest.py`` redirects the process-level
    ``tempfile.tempdir`` into pytest's basetemp, which pytest garbage-collects,
    so the leak is bounded without touching a single sch_gd test (or the 35th
    site somebody adds next week).

    Asserts the *session* redirect, so it deliberately does not use the
    ``tmpdir_root`` fixture that monkeypatches the same attribute.
    """
    import os
    import shutil
    import tempfile
    from pathlib import Path

    from tests.conftest import NO_REDIRECT_ENV

    if os.environ.get(NO_REDIRECT_ENV):
        pytest.skip(f"{NO_REDIRECT_ENV} set — this is the probe's control arm")
    base = tmp_path_factory.getbasetemp()
    made = Path(tempfile.mkdtemp())
    try:
        assert base in made.parents, (
            f"bare mkdtemp() escaped pytest's basetemp: {made} (SR-907)")
    finally:
        shutil.rmtree(made, ignore_errors=True)
