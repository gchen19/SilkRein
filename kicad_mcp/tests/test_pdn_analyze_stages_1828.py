"""SR-1828 — ``pdn_analyze.analyze_pdn`` is a driver over named ``_pdn_*`` stages.

The byte gate is SR-1666's identity harness (``scratchpad/identity_1666_pdn.py``: every public pdn
entry point over the repo's routed boards, 253 rows, PYTHONHASHSEED pinned). These tests pin the
seam: the stage order, that the delegating spies leave the report identical, which stages each
mode takes, and that the per-sink function's loop-carried total adds up.
"""
from __future__ import annotations

import ast
import inspect

from kicad_mcp.analysis import pdn_analyze
from kicad_mcp.analysis.pdn_analyze import analyze_pdn
from tests.test_pdn import _write_synthetic_pcb

# #239: the driver builds through ``_pdn_build_refined``, which calls
# ``_pdn_build_graph`` once per mesh step (once, on a board with no fill to refine).
DRIVER = ["_pdn_discover", "_pdn_self_heating", "_pdn_build_refined", "_pdn_sink_setup",
          "_pdn_sink_paths", "_pdn_report"]
LOAD = {"net": "TEST", "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
        "rail_voltage_v": 5.0, "max_drop_pct": 10.0}


def _spied(monkeypatch):
    calls: list[str] = []
    for name in (*DRIVER, "_pdn_build_graph", "_pdn_sink_report"):
        real = getattr(pdn_analyze, name)

        def spy(*a, _real=real, _name=name, **k):
            calls.append(_name)
            return _real(*a, **k)
        monkeypatch.setattr(pdn_analyze, name, spy)
    return calls


def test_the_stage_list_is_the_driver():
    fn = ast.parse(inspect.getsource(analyze_pdn)).body[0]
    calls = sorted((c for c in ast.walk(fn) if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Name) and c.func.id.startswith("_pdn_")),
                   key=lambda c: c.lineno)
    assert [c.func.id for c in calls] == DRIVER


def test_analyze_pdn_is_a_short_driver():
    assert len(inspect.getsource(analyze_pdn).splitlines()) < 400


def test_the_plain_path_runs_the_four_stages_and_reports_identically(tmp_path, monkeypatch):
    pcb = tmp_path / "hand.kicad_pcb"
    _write_synthetic_pcb(pcb)
    plain = analyze_pdn(pcb, LOAD)
    calls = _spied(monkeypatch)
    spied = analyze_pdn(pcb, LOAD)
    assert calls == ["_pdn_build_refined", "_pdn_build_graph", "_pdn_sink_setup",
                     "_pdn_sink_paths", "_pdn_sink_report", "_pdn_report"]
    assert spied == plain


def test_self_heating_returns_its_stage_and_reenters_the_plain_path(tmp_path, monkeypatch):
    pcb = tmp_path / "hand.kicad_pcb"
    _write_synthetic_pcb(pcb)
    calls = _spied(monkeypatch)
    out = analyze_pdn(pcb, LOAD, solve_self_heating=True)
    assert out["ok"]
    assert calls[0] == "_pdn_self_heating"
    # every iteration re-enters with self-heating off, i.e. down the plain path
    assert calls.count("_pdn_self_heating") == 1
    assert calls.count("_pdn_report") >= 1
    assert "_pdn_discover" not in calls


def test_discover_with_an_explicit_load_is_refused_before_touching_the_board(monkeypatch):
    calls = _spied(monkeypatch)
    out = analyze_pdn("/nonexistent.kicad_pcb", LOAD, discover={"net_pattern": "X"})
    assert out["ok"] is False and "error" in out
    assert calls == ["_pdn_discover"]


def test_the_carried_total_sums_every_reachable_sink(tmp_path):
    pcb = tmp_path / "hand.kicad_pcb"
    _write_synthetic_pcb(pcb)
    two = dict(LOAD, sinks=[{"ref": "R2", "pad": "1", "current_a": 1.0},
                            {"ref": "R2", "pad": "1", "current_a": 0.25}])
    out = analyze_pdn(pcb, two)
    assert out["ok"], out
    assert out["total_current_a"] == 1.25
