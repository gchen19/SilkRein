"""SR-3499 — a run that ends at its peak field energy returns no S-parameters.

The stub-notch fixture with two more z lines ended at 0 dB of its peak energy
(tail +6.4 dB, |S21| up to +6.5 dB, no notch) and ``simulate_ports`` returned
1001 points of it with ``verdict: "rising"``, ``healthy: None`` and a warning
string. The ruling (George, 12-11): such a run refuses; a run that merely
stops short of the end criteria keeps today's behaviour.

Everything here is solver-free: the verdict is a pure function of the energy
samples the engine printed (:func:`kicad_mcp.openems.health.ended_at_peak`),
the refusal is raised by ``run_engine_logged`` on a fake engine, and the
entry-point decorator turns it into the result.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.openems import health
from kicad_mcp.openems.health import (
    ENERGY_SAMPLE_SLACK_DB,
    EnergyNeverDecayed,
    ended_at_peak,
    never_decayed_refusal,
    parse_engine_log,
)
from kicad_mcp.openems.sparams import health_verdict
from kicad_mcp.openems.workdir import manages_sim_workdir
from tests.conftest import requires_openems_bindings
from tests.util.product_tree import product_files

REPO = Path(__file__).resolve().parents[2]
EXCITE = 5000


def _log(rows: list[tuple[int, float, float]], *, excite_ts: int | None = EXCITE,
         iterations: int | None = None) -> str:
    """A synthetic engine log in the engine's own format: ``rows`` are
    ``(timestep, raw energy, printed dB)``."""
    lines = []
    if excite_ts is not None:
        lines.append(f"Excitation signal length is: {excite_ts} timesteps (1.1e-09s)")
    lines.append("Max. number of timesteps: 30000 ( --> 6 * Excitation signal length)")
    for ts, raw, db in rows:
        lines.append(f"[@       40s] Timestep: {ts:>12} || Speed:  100.3 MC/s "
                     f"(4.402e-02 s/TS) || Energy: ~{raw:.2e} (- {abs(db):.2f}dB)")
    if iterations is not None:
        lines.append(f"Time for {iterations} iterations with 360045.00 cells : 57.8 sec")
    return "\n".join(lines) + "\n"


#: Energy traces, each ``(rows, ended_at_peak)``. The measured ones say where
#: they came from; the rest are the cases the rule has to tell apart.
TRACES = {
    # the issue's run: decays to -24 dB, then climbs back past its first peak
    "diverged_back_to_the_peak": (
        [(4000, 1e-16, 0.0), (9000, 4e-19, -24.0), (15000, 2e-17, -7.0),
         (22000, 2.3e-17, -6.4), (30000, 1e-16, 0.0)], True),
    # an unstable boundary from the start: every sample is the new peak
    "grew_throughout": (
        [(6000, 1e-16, 0.0), (12000, 1e-12, 0.0), (18000, 1e-8, 0.0),
         (30000, 1e-1, 0.0)], True),
    # a lossless box nothing leaves: flat at the peak after the source stops
    "never_lost_any": (
        [(4000, 1e-16, 0.0), (12000, 9.8e-17, -0.09), (21000, 9.7e-17, -0.13),
         (30000, 9.6e-17, -0.18)], True),
    "decayed_to_the_end_criteria": (
        [(4000, 4e-17, 0.0), (12000, 4e-19, -20.0), (17554, 3.3e-21, -40.9)], False),
    # stops short of -40 dB: today's behaviour, by the ruling
    "stopped_short_at_minus_30": (
        [(4000, 4e-17, 0.0), (12000, 4e-19, -20.0), (30000, 4e-20, -30.0)], False),
    # the stub-notch gate's own runs (SR-3352): a plateau at -25..-30 dB that
    # wobbles 2-3 dB, flagged "rising" on 7 of 23 healthy solves
    "wobbling_plateau_flagged_rising": (
        [(4000, 4e-17, 0.0), (10000, 6e-20, -28.2), (17000, 4.5e-20, -29.5),
         (24000, 5e-20, -29.0), (30000, 9e-20, -26.5)], False),
    # rising, 14 dB over the tail, from a low point and still well under the peak
    "rising_but_under_the_peak": (
        [(4000, 4e-17, 0.0), (10000, 4e-20, -30.0), (20000, 2e-19, -23.0),
         (30000, 1e-18, -16.0)], False),
    # SR-871: a short run prints one sample, and one sample is always "0.00 dB"
    "a_lone_sample": ([(12000, 4e-17, 0.0)], None),
    # the source was still injecting at every sample
    "samples_inside_the_excitation": (
        [(1500, 1e-18, 0.0), (3000, 2e-17, 0.0), (4500, 4e-17, 0.0)], None),
    # one sample past the excitation is not a trend
    "one_sample_past_the_excitation": (
        [(3000, 1e-17, 0.0), (9000, 4e-17, 0.0)], None),
}


@pytest.mark.parametrize("name", sorted(TRACES))
def test_ended_at_peak_on_a_synthetic_energy_trace(name):
    rows, want = TRACES[name]
    h = parse_engine_log(_log(rows, iterations=rows[-1][0]), end_criteria=1e-4)
    assert h["ended_at_peak"] is want, h
    assert (never_decayed_refusal(h) is not None) is (want is True)
    assert h["post_excitation_samples"] == sum(1 for ts, _r, _d in rows if ts > EXCITE)


def test_the_refusal_is_structured_and_carries_the_evidence():
    rows, _ = TRACES["diverged_back_to_the_peak"]
    h = parse_engine_log(_log(rows, iterations=30000), end_criteria=1e-4)
    h["log_path"] = "/somewhere/openems_engine.log"
    r = never_decayed_refusal(h)
    assert r["ok"] is False and r["refused"] == "energy_never_decayed"
    assert r["engine_health"] is h
    assert not {"s_db", "s_deg", "freq_hz", "z_in_freq_ohm"} & set(r)
    for needle in ("0.0 dB of its peak", "30000 timesteps",
                   "/somewhere/openems_engine.log", "z_air_above_mm"):
        assert needle in r["error"], (needle, r["error"])
    # the engine's own words for it are unchanged: still the "rising" flag
    assert h["verdict"] == "rising" and h["healthy"] is None


def test_the_threshold_is_the_slack_the_end_criteria_check_already_had():
    """No new tunable: "at the peak" is within the 0.5 dB the engine-log
    parser has always allowed ``reached_end_criteria`` for the sampling
    interval."""
    assert ENERGY_SAMPLE_SLACK_DB == 0.5
    ts = [4000, 12000, 30000]
    assert ended_at_peak(ts, [0.0, -3.0, -0.5], EXCITE) is True
    assert ended_at_peak(ts, [0.0, -3.0, -0.51], EXCITE) is False
    # the same slack, on the end-criteria side
    near = parse_engine_log(_log([(4000, 1e-16, 0.0), (20000, 1.1e-20, -39.5)]))
    far = parse_engine_log(_log([(4000, 1e-16, 0.0), (20000, 1.3e-20, -39.4)]))
    assert near["reached_end_criteria"] is True and far["reached_end_criteria"] is False


def test_an_unknown_excitation_length_is_not_measured():
    rows = [(4000, 1e-16, 0.0), (20000, 1e-12, 0.0), (30000, 1e-8, 0.0)]
    h = parse_engine_log(_log(rows, excite_ts=None))
    assert h["excite_timesteps"] is None and h["post_excitation_samples"] is None
    assert h["ended_at_peak"] is None and never_decayed_refusal(h) is None
    assert ended_at_peak([], [], EXCITE) is None


def test_an_unparsed_log_is_not_refused_here():
    """No samples is "no evidence", which ``health_verdict`` already does not
    trust; it is not a run that ended at its peak."""
    h = parse_engine_log("nothing the parser knows\n")
    assert h["parsed"] is False and never_decayed_refusal(h) is None


# --- the engine wrapper and the entry points ----------------------------------

class _FakeFDTD:
    """``openEMS.openEMS`` as far as ``run_engine_logged`` goes: ``Run``
    chdirs into the sim dir (SR-942) and leaves an engine log there."""

    def __init__(self, log_text: str):
        self.log_text = log_text

    def Run(self, sim_path, cleanup=False, **kw):  # the binding's own name
        os.chdir(sim_path)
        with open(os.path.join(sim_path, "openems_engine.log"), "a") as fh:
            fh.write(self.log_text)


def _fake(name: str) -> _FakeFDTD:
    rows, _ = TRACES[name]
    return _FakeFDTD(_log(rows, iterations=rows[-1][0]))


def test_run_engine_logged_raises_on_a_run_that_ended_at_its_peak(tmp_path):
    with pytest.raises(EnergyNeverDecayed, match="never decayed") as exc:
        health.run_engine_logged(_fake("diverged_back_to_the_peak"), tmp_path / "sim")
    r = exc.value.refusal
    assert r["refused"] == "energy_never_decayed"
    assert r["engine_health"]["log_path"] == str(tmp_path / "sim" / "openems_engine.log")
    assert Path(r["engine_health"]["log_path"]).is_file()      # the evidence stays


@pytest.mark.parametrize("name", ["stopped_short_at_minus_30",
                                  "wobbling_plateau_flagged_rising",
                                  "rising_but_under_the_peak", "a_lone_sample",
                                  "decayed_to_the_end_criteria"])
def test_run_engine_logged_returns_every_other_run_as_before(name, tmp_path):
    h = health.run_engine_logged(_fake(name), tmp_path / "sim")
    assert h["parsed"] and h["ended_at_peak"] is not True


def test_a_ringing_solve_can_opt_out_and_keeps_its_health(tmp_path):
    """A cavity run is read for its resonances, so it rings by design: with
    ``refuse_never_decayed=False`` the wrapper returns the health instead of
    raising, and the health still says the run ended at its peak."""
    h = health.run_engine_logged(_fake("diverged_back_to_the_peak"), tmp_path / "sim",
                                 refuse_never_decayed=False)
    assert h["ended_at_peak"] is True and never_decayed_refusal(h) is not None


def test_the_cavity_point_asks_for_a_ringing_solve(monkeypatch):
    """``run_cavity_point`` (a bare plane-pair resonator) opts out of the
    refusal; every other ``simulate_ports`` caller keeps the default."""
    import inspect

    import silkroute.em.openems.run as run_facade
    from silkroute.em.openems.cavity import run_cavity_point

    seen = {}

    def fake(*a, **k):
        seen.update(k)
        return {"ok": False, "error": "stop here"}

    monkeypatch.setattr(run_facade, "simulate_ports", fake)
    run_cavity_point("x.kicad_pcb", port_at_mm=(1.0, 1.0))
    assert seen["refuse_never_decayed"] is False
    from silkroute.em.openems.run_ports import simulate_ports
    for fn in (health.run_engine_logged, simulate_ports):
        assert inspect.signature(fn).parameters["refuse_never_decayed"].default is True


@manages_sim_workdir("kicad_mcp_test_3499_")
def _solve(*, sim_dir=None, trace="diverged_back_to_the_peak"):
    """A solver entry point's shape: run the engine, then read the ports."""
    engine_health = health.run_engine_logged(_fake(trace), sim_dir)
    return {"ok": True, "s_db": {"S21": [-0.1, -40.0, -0.1]},
            "engine_health": engine_health, "sim_path": str(sim_dir)}


def test_an_entry_point_returns_the_refusal_not_s_parameters(tmp_path):
    mine = tmp_path / "mine"
    r = _solve(sim_dir=str(mine))
    assert r["ok"] is False and r["refused"] == "energy_never_decayed"
    assert "s_db" not in r
    assert r["engine_health"]["ended_at_peak"] is True
    assert r["sim_path"] == str(mine) and r["sim_dir_kept"] is True
    assert (mine / "openems_engine.log").is_file()
    assert Path.cwd() != mine                                  # SR-942 still holds


def test_a_refused_fallback_workdir_is_removed_and_says_how_to_keep_it(tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    r = _solve()
    assert r["refused"] == "energy_never_decayed"
    assert r["sim_path"] is None and r["sim_dir_kept"] is False
    assert "keep_sim_dir=True" in r["error"]
    assert list(tmp_path.iterdir()) == []


def test_an_entry_point_still_returns_a_run_that_stopped_short(tmp_path):
    r = _solve(sim_dir=str(tmp_path / "mine"), trace="stopped_short_at_minus_30")
    assert r["ok"] is True and r["s_db"]["S21"]
    assert r["engine_health"]["verdict"] == "ringing"
    assert r["engine_health"]["final_energy_db"] == -30.0


def test_every_product_engine_run_goes_through_the_logged_wrapper():
    """The refusal lives in ``run_engine_logged``, so it covers exactly the
    entry points that run the engine through it. ``simulate_microstrip`` and
    ``simulate_coupled_lines`` called ``engine_call`` bare until SR-3499 (no
    log, no verdict). The one bare call left is the ``setup_only`` PEC probe,
    which timesteps nothing; ``FDTD.Run`` itself is called in one place."""
    bare, runs = [], []
    for rel, path in sorted(product_files("openems").items()):
        for node in ast.walk(ast.parse(Path(path).read_text())):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if isinstance(fn, ast.Attribute) and fn.attr == "Run":
                runs.append(Path(str(rel)).name)
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
            setup_only = any(k.arg == "setup_only" and getattr(k.value, "value", None) is True
                             for k in node.keywords)
            if name == "engine_call" and not setup_only \
                    and Path(str(rel)).name != "health.py":
                bare.append(f"{rel}:{node.lineno}")
    assert bare == []
    assert runs == ["health.py"], runs


# --- the trust rule ---------------------------------------------------------------

def test_health_verdict_does_not_trust_a_result_that_ended_at_its_peak():
    """A result graded after the fact (recorded, or built by hand) gets the
    same answer the solver gives: passive S-parameters do not rescue it."""
    rows, _ = TRACES["never_lost_any"]
    engine = parse_engine_log(_log(rows, iterations=30000))
    assert engine["verdict"] == "ringing" and engine["healthy"] is True
    v = health_verdict({"s_db": {"S21": [-0.2, -3.0]}, "engine_health": engine})
    assert v["trusted"] is False and v["passive"] is True
    assert any("ended at its peak" in r for r in v["reasons"])
    short = parse_engine_log(_log(TRACES["stopped_short_at_minus_30"][0], iterations=30000))
    assert health_verdict({"s_db": {"S21": [-0.2]}, "engine_health": short})["trusted"]


# --- the runs already on record ---------------------------------------------------

def _refused_beside(record: dict) -> bool:
    """A run committed WITH the refusal that discards it: ``gate_health_misses``
    names the at-peak energy (#244 keeps its never-decayed 60k controls as
    the evidence for re-running at 180k). That record agrees with the rule."""
    return any("ended at its peak" in str(m)
               for m in record.get("gate_health_misses") or ())


def _recorded_healths() -> list[tuple[str, dict]]:
    files = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.json"], cwd=REPO, check=True,
        capture_output=True, text=True).stdout.split("\0")
    found: list[tuple[str, dict]] = []

    def walk(node, name: str) -> None:
        if isinstance(node, dict):
            if "final_energy_db" in node and "verdict" in node:
                found.append((name, node))
            for k, v in node.items():
                if k == "engine_health" and _refused_beside(node):
                    continue        # a discard kept as evidence, refusal named
                walk(v, name)
        elif isinstance(node, list):
            for v in node:
                walk(v, name)

    for rel in files:
        if not rel:
            continue
        path = REPO / rel
        try:
            if b"final_energy_db" not in path.read_bytes():
                continue
            walk(json.loads(path.read_text()), rel)
        except (OSError, ValueError):
            continue
    return found


def test_no_recorded_run_is_one_the_rule_refuses():
    """Every engine-health record committed to the repo (antenna verdicts,
    tune histories, the return-path study): none ended within 0.5 dB of its
    peak, so none of them is refused whatever its sample count was. Measured
    when this was written: 59 records in 35 files, the highest end energy
    -26.62 dB. A record whose ``gate_health_misses`` names the at-peak
    refusal is the rule applied, not escaped, and is skipped."""
    found = _recorded_healths()
    assert len(found) >= 50, len(found)
    finals = [(h["final_energy_db"], name) for name, h in found
              if h.get("final_energy_db") is not None]
    assert max(finals)[0] < -ENERGY_SAMPLE_SLACK_DB, max(finals)
    assert not [name for name, h in found if h.get("ended_at_peak") is True]


# --- the callers that re-shape a failed solve ------------------------------------

def _refusal() -> dict:
    rows, _ = TRACES["diverged_back_to_the_peak"]
    h = parse_engine_log(_log(rows, iterations=30000), end_criteria=1e-4)
    return {**never_decayed_refusal(h), "sim_path": None}


def test_refusal_of_keeps_the_code_and_nothing_else():
    from kicad_mcp.openems.workdir import refusal_of

    assert refusal_of(_refusal()) == {"refused": "energy_never_decayed"}
    assert refusal_of({"ok": False, "error": "geometry"}) == {}
    assert refusal_of({"ok": True}) == {}
    assert refusal_of(None) == {}


def test_the_cavity_and_crosstalk_wrappers_keep_the_refusal_code(monkeypatch):
    """``run_cavity_point`` / ``run_calibration_point`` turn a failed solve
    into their own ``{ok: False, error}``; the structured code rides along."""
    import silkroute.em.openems.run as run_facade
    from silkroute.em.openems.cavity import run_cavity_point
    from silkroute.em.openems.xtalk import run_calibration_point

    monkeypatch.setattr(run_facade, "simulate_ports", lambda *a, **k: _refusal())
    monkeypatch.setattr(run_facade, "simulate_coupled_lines",
                        lambda *a, **k: _refusal())
    cav = run_cavity_point("x.kicad_pcb", port_at_mm=(1.0, 1.0))
    xt = run_calibration_point("x.kicad_pcb")
    for r in (cav, xt):
        assert r["ok"] is False and r["refused"] == "energy_never_decayed"
        assert "never decayed" in r["error"]
        assert "s_db" not in r


@pytest.mark.parametrize("tune_tap", [False, True])
def test_the_ifa_tune_stops_on_a_refused_solve_and_says_so(monkeypatch, tune_tap):
    import silkroute.em.openems.ifa_tune as tune_mod
    from silkroute.em.openems.ifa import tune_ifa

    calls = []

    def refuse(**kw):
        calls.append(kw)
        return _refusal()

    monkeypatch.setattr(tune_mod, "simulate_ifa", refuse)
    t = tune_ifa(f0_hz=2.45e9, max_iter=3, tol_pct=1.0, height_mm=5.0,
                 tune_tap=tune_tap)
    assert len(calls) == 1
    assert t["ok"] is False and t["refused"] == "energy_never_decayed"
    assert "never decayed" in t["error"]


@requires_openems_bindings
def test_simulate_ifa_refuses_with_its_mask_basis(monkeypatch, tmp_path):
    """SR-3558 wrapped ``simulate_ifa``'s return in ``mask_choice.label``; a
    refused run never reaches that return, so the refusal is labelled where
    it is raised — the bare-by-default warning is not lost with the numbers."""
    from silkroute.core.authoring.mask_default import RESULT_KEY
    from silkroute.em.openems.ifa_sim import simulate_ifa

    def never_decays(fdtd, sim_path, **kw):
        raise EnergyNeverDecayed(never_decayed_refusal(
            parse_engine_log(_log(TRACES["grew_throughout"][0], iterations=30000))))

    monkeypatch.setattr(health, "run_engine_logged", never_decays)
    r = simulate_ifa(f0_hz=2.45e9, excitation_multiple=None,
                     sim_dir=str(tmp_path / "ifa"))
    assert r["ok"] is False and r["refused"] == "energy_never_decayed"
    assert "resonance" not in r and "metrics" not in r
    assert r[RESULT_KEY]["source"] == "undeclared"
    assert any("bare" in w.lower() or "mask" in w.lower() for w in r["warnings"])
