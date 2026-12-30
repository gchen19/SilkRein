"""Phase 18 #1 — KRT-backed placement routability oracle
(``authoring/pcb/routability_oracle.py``).

The oracle turns the read-only ``diagnose_routability`` diagnostic into a scalar
placement objective (lower = more routable, ``placement_bound`` weighted above
generic failures). These tests pin the score formula + the graceful-unavailable
contract hermetically, and exercise the live path on a committed placed board
(skips when KRT isn't installed). The "does it discriminate placement density"
measurement is the scratch experiment, not a unit test.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb.routability_oracle import (
    DEFAULT_DENSITY_SCALES, _PLACEMENT_BOUND_WEIGHT, density_sweep_configs,
    rank_placements, score_placement_routability,
    search_placement_routability, select_placement_by_routability)
from tests.conftest import require_krt

_FIXTURE_PCB = (Path(__file__).resolve().parents[1]
                / "examples/phase15_placement/buck_global.kicad_pcb")

# Small regulator spec the placer can floorplan (note: nets use "nodes", the
# key parse_spec reads — "connections" is silently ignored).
_SPEC = {
    "parts": [
        {"ref": "U1", "value": "reg", "footprint": "SOIC-8"},
        {"ref": "C1", "value": "10u", "footprint": "0805"},
        {"ref": "C2", "value": "10u", "footprint": "0805"},
        {"ref": "R1", "value": "100k", "footprint": "0402"},
        {"ref": "R2", "value": "100k", "footprint": "0402"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "1"], ["C1", "1"]]},
        {"name": "VOUT", "nodes": [["U1", "5"], ["C2", "1"], ["R1", "1"]]},
        {"name": "FB", "nodes": [["U1", "4"], ["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["U1", "8"], ["C1", "2"], ["C2", "2"], ["R2", "2"]]},
    ],
}


def test_unavailable_degrades_gracefully(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    out = score_placement_routability(pcb)
    assert out["ok"] is False and out["available"] is False
    assert "score" not in out          # no spurious objective when blind


@pytest.mark.krt
def test_score_formula_and_components_live(tmp_path):
    require_krt()
    assert _FIXTURE_PCB.exists(), _FIXTURE_PCB
    out = score_placement_routability(_FIXTURE_PCB, route_nets=["*", "!GND"])
    assert out["ok"] is True, out.get("reason")
    # score is exactly the documented weighting of its components
    assert out["score"] == (_PLACEMENT_BOUND_WEIGHT * out["placement_bound"]
                            + out["failed"])
    assert out["placement_bound"] == len(out["placement_bound_nets"])
    assert out["score"] >= 0 and out["routed"] >= 0
    # buck_global is a clean, routable placement → fully routable, score 0
    assert out["score"] == 0, out


@pytest.mark.krt
def test_rank_orders_best_first_and_sinks_unavailable(tmp_path):
    require_krt()
    bad = tmp_path / "bad.kicad_pcb"
    bad.write_text("(kicad_pcb)")  # KRT parses no nets → not ok → sorts last
    ranked = rank_placements([_FIXTURE_PCB, bad], route_nets=["*", "!GND"])
    assert ranked[0]["pcb"] == str(_FIXTURE_PCB)      # routable wins
    assert ranked[0]["score_sort"] == ranked[0]["score"]
    assert ranked[-1]["score_sort"] == float("inf")   # unavailable/failed last


# --- slice 2: oracle-as-selector over placer candidates ---------------------


def test_density_sweep_configs_scales_spacing_tightest_first():
    base = BoardPlacerConfig()
    cfgs = density_sweep_configs(scales=(0.5, 2.0), base=base)
    assert [lbl for lbl, _ in cfgs] == ["x0.5", "x2.0"]
    (_, tight), (_, loose) = cfgs
    assert tight.decoupler_proximity_mm == base.decoupler_proximity_mm * 0.5
    assert loose.inter_cluster_gap_mm == base.inter_cluster_gap_mm * 2.0
    # default sweep is tightest-first and includes the base density (1.0)
    assert DEFAULT_DENSITY_SCALES[0] < 1.0 and 1.0 in DEFAULT_DENSITY_SCALES


def test_select_graceful_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path / "nope"))
    res = select_placement_by_routability(
        _SPEC, density_sweep_configs(scales=(1.0,)), out_dir=tmp_path / "out")
    assert res["ok"] is False and res["available"] is False
    assert res["best"] is None
    assert res["ranking"]                       # candidates still attempted


@pytest.mark.krt
def test_select_picks_best_routability_live(tmp_path):
    require_krt()
    res = select_placement_by_routability(
        _SPEC, density_sweep_configs(scales=(0.5, 1.0, 2.0)),
        out_dir=tmp_path / "cand", route_nets=["*", "!GND"])
    assert res["ok"] is True
    assert res["available"] is True
    # ranking is best-first and the winner is ranking[0]
    sorts = [e["score_sort"] for e in res["ranking"]]
    assert sorts == sorted(sorts)
    assert res["best"]["label"] == res["ranking"][0]["label"]
    # the winner is a real, scored candidate with the documented score formula
    b = res["best"]
    assert b["ok"] and b["score"] == (_PLACEMENT_BOUND_WEIGHT * b["placement_bound"]
                                      + b["failed"])
    # every candidate emitted + scored (none crashed the sweep)
    assert all("score" in e or e.get("reason") for e in res["ranking"])


# --- slice 3: bounded local SEARCH over the density×seed knob space ----------


def test_search_respects_max_evals_and_returns_coherent_shape(tmp_path,
                                                               monkeypatch):
    # KRT-blind: candidates still emit + record, but score nothing. We only
    # assert the budget bound + the result shape (hermetic, no KRT needed).
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path / "nope"))
    res = search_placement_routability(
        _SPEC, out_dir=tmp_path / "s",
        scales=(0.5, 1.0, 2.0, 4.0), seeds=(0, 1, 2),
        max_evals=5, route_nets=["*", "!GND"])
    # budget is a hard ceiling on distinct oracle calls
    assert res["n_evals"] <= 5
    assert res["n_evals"] == len(res["evaluated"])
    # KRT absent ⇒ no winner, but the search never raised and reports blind
    assert res["available"] is False
    assert res["best"] is None and res["ok"] is False
    # every evaluated entry carries its knob coordinates + a unique cache key
    keys = [(e["scale"], e["seed"]) for e in res["evaluated"]]
    assert len(keys) == len(set(keys))            # no (scale,seed) re-scored
    for e in res["evaluated"]:
        assert "scale" in e and "seed" in e and "eval_index" in e
    # the initial sweep consumes the budget tightest-first before any refine
    assert res["evaluated"][0]["scale"] == 0.5


@pytest.mark.krt
def test_search_never_worse_than_density_sweep_live(tmp_path):
    require_krt()
    scales = (0.5, 1.0, 2.0, 4.0)
    # plain discrete sweep best (the bar the search must match or beat)
    sweep = select_placement_by_routability(
        _SPEC, density_sweep_configs(scales=scales),
        out_dir=tmp_path / "sweep", route_nets=["*", "!GND"])
    assert sweep["ok"] is True
    sweep_best = sweep["best"]["score"]

    res = search_placement_routability(
        _SPEC, out_dir=tmp_path / "search",
        scales=scales, seeds=(0, 1), max_evals=12,
        route_nets=["*", "!GND"])
    assert res["ok"] is True and res["available"] is True
    assert res["best"] is not None
    # the search's winner is never worse than the discrete sweep best
    assert res["best"]["score"] <= sweep_best, (res["best"], sweep_best)
    # it spent a bounded, positive number of distinct oracle calls
    assert 0 < res["n_evals"] <= 12
    # the winner is a real scored candidate obeying the documented formula
    b = res["best"]
    assert b["score"] == (_PLACEMENT_BOUND_WEIGHT * b["placement_bound"]
                          + b["failed"])
    # the winner's score is the minimum across everything evaluated
    ok_scores = [e["score"] for e in res["evaluated"] if e.get("ok")]
    assert b["score"] == min(ok_scores)
