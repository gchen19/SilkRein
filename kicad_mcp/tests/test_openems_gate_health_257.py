"""#257 — no openEMS gate grades a spectrum off a run it has not graded first.

SR-3352 found an FDTD gate that checked only passivity (``max |S| <= +0.5
dB``) PASSING a diverging run: the stub-notch fixture's energy climbed 30-41
dB back to the excitation peak and its spectrum still cleared the ceiling.
With loss in the rig a diverging spectrum sits well under 0 dB, so passivity
alone cannot be the run's grade. :mod:`silkrein.em.openems.run_health` is the
whole rule (passivity of every S-parameter sample the result keeps, plus the
engine's energy trace: unparsed log, under-integrated or aborted, ended at its
peak, a tail risen 18 dB+, and — for a gate — a verdict that measured
nothing).

Two halves, neither needs the solver:

* **Every gate class refuses a synthetic diverged run** — energy tail +30 dB,
  spectrum passive — and a NaN spectrum, and a run that measured nothing: the
  product gates (``antenna_gate``, the chip-antenna solve stage, the far-field
  and IFA controls, the microstrip agreement), and the test-side helper every
  solver-tier gate calls, on each result shape (``s_db``, ``s11_db`` /
  ``s21_db``, the coupled-line four-port, a calibration point, an antenna-gate
  report, an antenna solve, a cavity run graded as a resonator).
* **The guard** — every ``@pytest.mark.openems`` test in ``tests/`` reaches
  :func:`tests._fdtd_gate_health.run_health_misses` (or
  :func:`~tests._fdtd_gate_health.assert_run_healthy`) before its reading,
  through its own body, a module helper or a fixture it takes, or is named in
  :data:`EXEMPT` with the reason it grades no spectrum. It fails on a gate
  added without the check (shown on a planted source below).
"""
from __future__ import annotations

import ast
import math
import subprocess
from pathlib import Path

import pytest
from silkrein.em.openems.run_health import (
    RISING_TAIL_MAX_DB,
    engine_misses,
    run_health_check,
    spectrum_db,
)

import kicad_mcp  # noqa: F401 — puts packages/*/src on sys.path (SR-3087)
from tests._fdtd_gate_health import run_health_misses

TESTS = Path(__file__).resolve().parent

# --- synthetic runs ------------------------------------------------------------

#: The SR-3352 failure: energy back near its excitation peak, spectrum passive.
DIVERGED = {"parsed": True, "verdict": "rising", "healthy": None,
            "tail_slope_db": 30.0, "final_energy_db": -0.5,
            "ended_at_peak": False, "last_timestep": 30000}
UNDERSAMPLED = {"parsed": True, "verdict": "undersampled", "healthy": None,
                "tail_slope_db": None, "last_timestep": 31360}
UNDER_INTEGRATED = {"parsed": True, "verdict": "under_integrated",
                    "healthy": False, "tail_slope_db": 0.0}
AT_PEAK = {"parsed": True, "verdict": "ringing", "healthy": True,
           "tail_slope_db": 0.2, "ended_at_peak": True, "final_energy_db": 0.0}
HEALTHY = {"parsed": True, "verdict": "decayed", "healthy": True,
           "tail_slope_db": -9.3, "ended_at_peak": False,
           "last_timestep": 48000}
#: A healthy resonant board's benign tail (SR-3352: up to +3.0 dB measured).
RINGING_UP = {**HEALTHY, "verdict": "rising", "healthy": None,
              "tail_slope_db": 2.99}

UNHEALTHY = {"diverged": DIVERGED, "undersampled": UNDERSAMPLED,
             "under_integrated": UNDER_INTEGRATED, "ended_at_peak": AT_PEAK,
             "no_log": {"parsed": False, "verdict": "no_samples"}}


def _ports(engine, *, s21=-0.07):
    """A ``simulate_ports`` result: passive (lossy-rig) spectrum."""
    return {"ok": True, "engine_health": engine,
            "s_db": {"S11": [-20.0, -18.0], "S21": [-1.0, s21]}}


#: One result of each shape a solver-tier gate grades, as a function of its
#: engine trace — the spectrum passive in every one.
SHAPES = {
    "simulate_ports": _ports,
    "simulate_microstrip": lambda e: {
        "ok": True, "engine_health": e, "s11_db": [-30.0, -25.0],
        "s21_db": [-0.01, -0.3]},
    "simulate_coupled_lines": lambda e: {
        "ok": True, "engine_health": e,
        "s4_db": {"S11": [-25.0], "S21": [-0.2], "S31": [-20.0], "S41": [-30.0]},
        "sdd_db": [[[-25.0, -0.2], [-0.2, -25.0]]]},
    "run_calibration_point": lambda e: {
        "ok": True, "engine_health": e,
        "validation": {"passive_max_gain_db": -0.05}},
    "antenna_gate_report": lambda e: {
        "ok": True, "engine_health": e, "s11": {"max_db": -0.4}},
    "antenna_solve": lambda e: {
        "ok": True, "engine_health": e, "s11_lin": 0.2,
        "resonance": {"s11_max_db": -0.3}},
}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_every_result_shape_passes_healthy_and_refuses_each_unhealthy_run(shape):
    make = SHAPES[shape]
    assert run_health_misses(make(HEALTHY)) == []
    assert run_health_misses(make(RINGING_UP)) == [], "a benign tail is not a fault"
    for name, engine in UNHEALTHY.items():
        misses = run_health_misses(make(engine))
        assert misses, (shape, name)


def test_the_sr3352_run_is_refused_though_its_spectrum_is_passive():
    result = _ports(DIVERGED)
    assert max(max(v) for v in result["s_db"].values()) < 0.0
    misses = run_health_misses(result)
    assert len(misses) == 1 and "rising 30.0 dB" in misses[0], misses
    # one dB under the line it is graded (benign); at the line it is not
    assert run_health_misses(_ports({**DIVERGED,
                                     "tail_slope_db": RISING_TAIL_MAX_DB - 1})) == []
    assert run_health_misses(_ports({**DIVERGED,
                                     "tail_slope_db": RISING_TAIL_MAX_DB}))


def test_a_nan_spectrum_is_a_diverged_run_not_a_missing_one():
    r = _ports(HEALTHY)
    r["s_db"]["S21"] = [-1.0, math.nan]
    assert any("non-finite" in m for m in run_health_misses(r))
    m = SHAPES["simulate_microstrip"](HEALTHY)
    m["s21_db"] = [float("nan")] * 2
    assert any("non-finite" in x for x in run_health_misses(m))
    # a far-field rig whose |S11| at f0 came back NaN
    assert any("non-finite" in x
               for x in run_health_misses({"engine_health": HEALTHY,
                                           "s11_lin": math.nan}))


def test_a_result_with_no_spectrum_at_all_is_not_a_pass():
    assert run_health_misses({"ok": True, "engine_health": HEALTHY}) == [
        "no S-parameter samples to grade"]


def test_a_resonator_keeps_its_ringing_but_not_a_divergence():
    """``run_cavity_point`` (a closed plane pair, meant to ring): a +1.1 dB
    |S11| on a run that lost energy is the structure; the rest of the rule
    stands, an energy that ended at its peak included (#284: the MUR crop
    cavity's grew 18-fold under a +0.3 dB tail, and the gate passed)."""
    ringing = {"ok": True, "engine_health": RINGING_UP,
               "s_db": {"S11": [1.1, -0.2]}}
    assert run_health_misses(ringing, resonator=True) == []
    assert run_health_misses(ringing)                    # not as a through line
    for name in UNHEALTHY:
        r = {"ok": True, "engine_health": UNHEALTHY[name], "s_db": {"S11": [0.3]}}
        assert run_health_misses(r, resonator=True), name
    nan = {"ok": True, "engine_health": HEALTHY, "s_db": {"S11": [math.nan]}}
    assert run_health_misses(nan, resonator=True)


def test_health_verdict_trusts_exactly_what_the_gate_rule_grades():
    """#284: ``rf_net_sparams``' ``health.trusted`` (``health_verdict``) used
    to treat ``undersampled`` / ``coverage_unknown`` as flags, so ``trusted``
    could be True on a run every gate refuses. It now agrees with the gate
    rule on every synthetic shape here, healthy and unhealthy."""
    from silkrein.em.openems.sparams import health_verdict
    coverage_unknown = {"parsed": True, "verdict": "coverage_unknown",
                        "healthy": None, "tail_slope_db": None}
    for name, engine in {"healthy": HEALTHY, "ringing_up": RINGING_UP,
                         "coverage_unknown": coverage_unknown,
                         **UNHEALTHY}.items():
        r = _ports(engine)
        assert health_verdict(r)["trusted"] is (run_health_misses(r) == []), name
    assert not health_verdict(_ports(coverage_unknown))["trusted"]
    assert engine_misses(UNDERSAMPLED) == []        # the loose call is still there
    assert engine_misses(UNDERSAMPLED, refuse_no_evidence=True)


def test_spectrum_db_prefers_the_full_matrix_over_summaries():
    r = {"s_db": {"S11": [-1.0]}, "s11": {"max_db": 9.0}, "s11_lin": 5.0}
    assert spectrum_db(r) == {"S11": [-1.0]}
    assert set(spectrum_db({"s11_lin": 0.5, "resonance": {"s11_max_db": -1.0}})) == {
        "s11_lin", "resonance.s11_max_db"}


# --- the product gates -----------------------------------------------------------

def test_the_control_check_leads_and_fails_an_unhealthy_run():
    """Far-field dipole / patch and ``simulate_ifa`` controls put this first
    in ``control.checks`` — ``control.passed`` is ``all(...)`` over them."""
    ok = run_health_check({"engine_health": HEALTHY, "s11_lin": 0.3})
    assert ok["name"] == "run_health" and ok["pass"] is True
    for name, engine in UNHEALTHY.items():
        c = run_health_check({"engine_health": engine, "s11_lin": 0.3})
        assert c["pass"] is False and c["detail"], name
    gain = run_health_check({"engine_health": HEALTHY, "s11_lin": 1.2})
    assert gain["pass"] is False and "non-passive" in gain["detail"]


def test_the_farfield_and_ifa_controls_carry_the_check():
    """Source-level: each control builds its checks and then inserts the
    run-health check at the head, before ``control.passed`` is computed."""
    import silkrein.em.openems.farfield as ff
    import silkrein.em.openems.ifa_sim as ifa
    src = Path(ff.__file__).read_text()
    assert src.count("checks.insert(0, run_health_check(") == 2
    # the IFA builder leads with it when handed the solve's run
    lead = ifa._ifa_control_checks.__code__.co_varnames
    assert "run" in lead
    assert "run={\"engine_health\": engine_health" in Path(ifa.__file__).read_text()


def _fake_pcb(tmp_path):
    from tests.test_antenna_gate import _fake_pcb as make
    return make(tmp_path)


@pytest.mark.parametrize("name", sorted(UNHEALTHY))
def test_the_antenna_gate_refuses_a_matched_antenna_on_an_unhealthy_run(
        monkeypatch, tmp_path, name):
    """The antenna gate used to refuse only ``healthy is False``: a matched,
    on-frequency antenna on a run whose energy rose 30 dB PASSED."""
    from kicad_mcp.openems import antenna_gate as ag
    from kicad_mcp.openems import run as run_mod
    from tests.test_antenna_gate import BLE, F0, _series, _sweep_result
    from tests.util.rebind import rebind_everywhere

    def sim(*a, **k):
        r = _sweep_result(_series(F0, 50.0), F0)
        r["engine_health"] = UNHEALTHY[name]
        return r
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", sim)
    port = {"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"}
    r = ag.antenna_gate(_fake_pcb(tmp_path), antenna_ref="E1", f0_hz=F0,
                        band_hz=BLE, port=port, write_verdict=False)
    assert r["passed"] is False, r["reasons"]
    assert r["refused_on"] == "rig", r["reasons"]       # the measurement is void
    assert all(x.startswith("engine health") for x in r["reasons"]), r["reasons"]

    # control: the same matched antenna on a healthy run passes
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports",
                      lambda *a, **k: _sweep_result(_series(F0, 50.0), F0))
    ok = ag.antenna_gate(_fake_pcb(tmp_path), antenna_ref="E1", f0_hz=F0,
                         band_hz=BLE, port=port, write_verdict=False)
    assert ok["passed"] is True, ok["reasons"]


@pytest.mark.parametrize("name", sorted(UNHEALTHY))
def test_the_chip_antenna_solve_stage_refuses_an_unhealthy_run(tmp_path, name):
    from kicad_mcp.openems.chip_antenna_static import (
        emit_chip_antenna_board,
        evaluate_chip_antenna,
    )
    from tests.test_chip_antenna import MPN, _fake_solve, _record

    path = _record(tmp_path)
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb",
                                board_mm=(50.0, 30.0))
    bad = _fake_solve(2.391e9, bw=150e6, eta=0.58)
    bad["engine_health"] = UNHEALTHY[name]
    r = evaluate_chip_antenna(b["path"], MPN, "AE1", stage="solve",
                              simulate=lambda *a, **k: bad, calibration_path=path)
    assert r["passed"] is False, r
    assert any(x.startswith("engine health") for x in r["reasons"]), r["reasons"]


def test_the_microstrip_agreement_is_gated_on_the_run(monkeypatch):
    """``simulate_microstrip``'s ``within_5pct`` is computed with the run's
    health: source-level, since the figure is built inside the solve."""
    import silkrein.em.openems.run_microstrip as rm
    src = Path(rm.__file__).read_text()
    assert "and not run_health)" in src and '"run_health": run_health' in src


# --- the guard -------------------------------------------------------------------

#: The calls that grade a run (``tests/_fdtd_gate_health.py``).
HEALTH_CALLS = frozenset({"run_health_misses", "assert_run_healthy"})

#: ``file::test`` → why this ``openems``-marked test grades no spectrum.
EXEMPT = {
    "test_antenna_estimate.py::test_emerge_finds_a_strip_dipole_where_theory_has_it":
        "solved by EMerge, a frequency-domain FEM engine: there is no FDTD run to grade",
    "test_dual_band_antenna_924.py::test_the_start_shape_solved_for_real":
        "solved by EMerge too",
    "test_construct_antenna_1085.py::test_the_ifa_starter_solved_for_real":
        "solved by EMerge too",
    "test_compare_ceramic_antennas_1086.py::test_one_vendor_board_solved_for_real":
        "solved by EMerge too",
    "test_openems_diagnose.py::test_solar_shipped_model_passes_gate":
        "setup-only (PEC dump of the operator, no timestepping): no run, no "
        "energy trace, no spectrum",
    "test_openems_diagnose.py::test_solar_iteration3_model_fails_gate_with_localized_bridges":
        "setup-only connectivity check (PEC dump), no timestepping",
    "test_openems_diagnose.py::test_solar_iteration3_fill_model_passes_gate":
        "setup-only connectivity check (PEC dump), no timestepping",
    "test_openems_3029_via_pad.py::test_the_engine_drops_nothing_on_the_emitted_board":
        "setup-only (engine_call setup_only=True): reads the engine's "
        "unused-primitive lines, no timestepping",
    "test_openems_3029_via_pad.py::test_a_mesh_that_loses_a_barrel_is_still_reported_and_refused":
        "setup-only (engine_call setup_only=True), no timestepping",
    "test_openems_clearance_cuts_666.py::test_the_engine_finds_nothing_lost":
        "setup-only (_unused of test_openems_tht_pads_659), no timestepping",
    "test_openems_region_cut_681.py::test_the_engine_keeps_a_cut_track_off_the_pour":
        "setup-only (engine_call setup_only=True), no timestepping",
    "test_openems_tht_pads_659.py::test_the_engine_keeps_every_land_and_barrel":
        "setup-only (engine_call setup_only=True), no timestepping",
    "test_openems_tht_pads_659.py::test_the_engine_has_nothing_to_drop":
        "setup-only (engine_call setup_only=True), no timestepping",
    "test_openems_via_width_945.py::test_the_engine_drops_no_pad_beside_a_wider_barrel":
        "setup-only (_unused of test_openems_tht_pads_659), no timestepping",
    "test_openems_1613_conductor_fallback.py::test_live_coarse_solve_has_zero_fallback_and_the_control_does_not":
        "a mechanism test of the engine LOG (the conducting-sheet fallback "
        "census) on a deliberately 300-step run: it reads no figure off the "
        "spectrum, and the run is meant to be too short to grade",
    "test_eps_eff_thick_copper_3160.py::test_a_35um_copper_box_reads_the_thick_form_and_a_sheet_the_thin_one":
        "a bespoke probe rig (tests/_eps_eff_thick_copper_rig.py) with no "
        "engine log or port spectrum; it grades its own decay first "
        "(tail_over_peak < 1e-4, i.e. 40 dB down) before reading eps_eff",
    "test_evals_inprocess_solve_516.py::test_a_real_solve_is_seen_only_while_the_engine_runs":
        "reads the process table, not the result: the solve only has to run "
        "long enough to be seen, and its box is a cavity that never decays",
}


def _is_openems_mark(node: ast.AST) -> bool:
    """``pytest.mark.openems`` (bare or called)."""
    if isinstance(node, ast.Call):
        node = node.func
    return (isinstance(node, ast.Attribute) and node.attr == "openems"
            and isinstance(node.value, ast.Attribute) and node.value.attr == "mark")


def _module_marked(tree: ast.Module) -> bool:
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "pytestmark"
                        for t in node.targets)):
            vals = (node.value.elts if isinstance(node.value, (ast.List, ast.Tuple))
                    else [node.value])
            if any(_is_openems_mark(v) for v in vals):
                return True
    return False


def _calls_health(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", None)
            if name in HEALTH_CALLS:
                return True
    return False


def _referenced(fn: ast.FunctionDef) -> set[str]:
    """Names ``fn`` uses, plus its parameters (pytest fixtures)."""
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    names |= {a.arg for a in fn.args.args + fn.args.kwonlyargs}
    return names


def _module_defs(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {n.name: n for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def openems_tests(tree: ast.Module) -> list[tuple[str, ast.FunctionDef]]:
    """The ``openems``-marked tests of a module: by decorator, by class
    decorator or by the module's ``pytestmark``."""
    module_marked = _module_marked(tree)
    out = []
    for node in tree.body:
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test")
                and (module_marked
                     or any(_is_openems_mark(d) for d in node.decorator_list))):
            out.append((node.name, node))
        elif isinstance(node, ast.ClassDef):
            class_marked = module_marked or any(
                _is_openems_mark(d) for d in node.decorator_list)
            out += [(f"{node.name}::{item.name}", item) for item in node.body
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and item.name.startswith("test")
                    and (class_marked or any(_is_openems_mark(d)
                                             for d in item.decorator_list))]
    return out


def _reaches_health(fn: ast.FunctionDef, defs: dict) -> bool:
    """Does ``fn`` — or a module function / fixture it names, transitively —
    call a run-health check?"""
    seen: set[str] = set()
    todo = [fn]
    while todo:
        f = todo.pop()
        if _calls_health(f):
            return True
        for ref in _referenced(f):
            if ref in defs and ref not in seen:
                seen.add(ref)
                todo.append(defs[ref])
    return False


def _helper_module(node: ast.ImportFrom, root: Path) -> Path | None:
    """The test-tree file an ``from tests.X import …`` / ``from .X import …``
    names, when it exists under ``root``."""
    mod = node.module or ""
    if node.level == 0 and mod.startswith("tests."):
        mod = mod[len("tests."):]
    elif node.level != 1:
        return None
    path = root / (mod.replace(".", "/") + ".py")
    return path if mod and path.is_file() else None


def _imported_defs(tree: ast.Module, root: Path, _seen: set | None = None
                   ) -> dict[str, ast.FunctionDef]:
    """Functions ``tree`` imports from other test modules under ``root``,
    under the name it binds them to (#284: the guard used to follow helpers
    only inside one module). Anywhere in the module — a test's own
    ``from tests.test_x import _helper`` counts — and transitively: a helper
    module's own defs and imports are in scope for the helper."""
    seen = set() if _seen is None else _seen
    out: dict[str, ast.FunctionDef] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        path = _helper_module(node, root)
        if path is None or path in seen:
            continue
        seen.add(path)
        other = ast.parse(path.read_text(encoding="utf-8"))
        scope = {**_imported_defs(other, root, seen), **_module_defs(other)}
        for alias in node.names:
            if alias.name in scope:
                out[alias.asname or alias.name] = scope[alias.name]
        # the helper's own callees, by their names in its module
        out.update({k: v for k, v in scope.items() if k not in out})
    return out


def unchecked_gates(source: str, root: Path | None = None) -> list[str]:
    """The ``openems``-marked tests in ``source`` that never reach a run-health
    call — through their body, or (transitively) a module-level function or
    fixture they name, or one imported from another test module under
    ``root`` (the tests directory by default)."""
    tree = ast.parse(source)
    defs = {**_imported_defs(tree, TESTS if root is None else root),
            **_module_defs(tree)}
    return [name for name, fn in openems_tests(tree)
            if not _reaches_health(fn, defs)]


def _test_files() -> list[Path]:
    try:
        listed = subprocess.run(
            ["git", "ls-files", "test_*.py"], cwd=TESTS, capture_output=True,
            text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        listed = [p.name for p in TESTS.iterdir()        # no git: every file
                  if p.name.startswith("test_") and p.suffix == ".py"]
    return [TESTS / n for n in sorted(listed)]


#: How many ``openems``-marked tests the scan found when #257 landed (45 in 28
#: files). A scan that finds far fewer is broken, not clean.
MIN_GATES = 40


def test_every_openems_gate_grades_its_run_first():
    missing, marked_seen, n_marked = [], set(), 0
    for path in _test_files():
        src = path.read_text(encoding="utf-8")
        if "openems" not in src:
            continue
        n_marked += len(openems_tests(ast.parse(src)))
        for name in unchecked_gates(src):
            key = f"{path.name}::{name}"
            marked_seen.add(key)
            if key not in EXEMPT:
                missing.append(key)
    assert not missing, (
        "openems-marked tests that grade no run health (#257) — call "
        "tests._fdtd_gate_health.assert_run_healthy(result) before the "
        "reading, or add the test to EXEMPT with why it grades no spectrum:\n  "
        + "\n  ".join(missing))
    assert n_marked >= MIN_GATES, f"the scan found only {n_marked} openems tests"
    stale = sorted(set(EXEMPT) - marked_seen)
    assert not stale, f"EXEMPT entries that no longer need it (or are gone): {stale}"


PLANTED = '''
import pytest
from tests._fdtd_gate_health import assert_run_healthy


@pytest.fixture
def solved():
    r = simulate()
    assert_run_healthy(r)
    return r


def _graded(board):
    r = simulate(board)
    assert_run_healthy(r)
    return r


@pytest.mark.openems
def test_reads_through_a_fixture(solved):
    assert solved["z0"] == 50


@pytest.mark.openems
def test_reads_through_a_helper():
    assert _graded("b")["z0"] == 50


@pytest.mark.openems
def test_new_gate_without_the_check():
    r = simulate()
    assert max(r["s_db"]["S21"]) <= 0.5      # passivity only — SR-3352's trap
    assert r["z0"] == 50


def test_unmarked_is_not_a_gate_here():
    assert simulate()["z0"] == 50


class TestClassGate:
    @pytest.mark.openems
    def test_in_a_class(self):
        assert simulate()["z0"] == 50
'''


def test_the_guard_fails_on_a_gate_added_without_the_check():
    assert unchecked_gates(PLANTED) == ["test_new_gate_without_the_check",
                                        "TestClassGate::test_in_a_class"]
    marked_module = ("import pytest\npytestmark = [pytest.mark.openems]\n"
                     "def test_x():\n    assert simulate()['k'] > 0\n")
    assert unchecked_gates(marked_module) == ["test_x"]


HELPER = '''
from tests._fdtd_gate_health import assert_run_healthy


def solve_and_grade(board):
    r = simulate(board)
    _grade(r)
    return r


def _grade(r):
    assert_run_healthy(r)


def solve_only(board):
    return simulate(board)
'''


def test_the_guard_follows_a_helper_imported_from_another_test_module(tmp_path):
    """#284: a gate that grades its run in a helper from another test module
    is seen as graded; one whose imported helper grades nothing is not."""
    (tmp_path / "test_helpers_x.py").write_text(HELPER, encoding="utf-8")
    src = (
        "import pytest\n"
        "from tests.test_helpers_x import solve_and_grade, solve_only as raw\n"
        "@pytest.mark.openems\n"
        "def test_graded_elsewhere():\n"
        "    assert solve_and_grade('b')['z0'] == 50\n"
        "@pytest.mark.openems\n"
        "def test_not_graded_elsewhere():\n"
        "    assert raw('b')['z0'] == 50\n"
        "@pytest.mark.openems\n"
        "def test_imports_inside_the_test():\n"
        "    from tests.test_helpers_x import solve_and_grade\n"
        "    assert solve_and_grade('b')['z0'] == 50\n")
    assert unchecked_gates(src, root=tmp_path) == ["test_not_graded_elsewhere"]
    # without the helper module on disk, nothing is followed
    assert unchecked_gates(src, root=tmp_path / "absent") == [
        "test_graded_elsewhere", "test_not_graded_elsewhere",
        "test_imports_inside_the_test"]
