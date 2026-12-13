"""SR-1012 — the route-free routability proxies over a placed ``.kicad_pcb``.

These are the *candidate selection keys* the placer may one day rank on, so what
matters is not a magic number but the direction each one moves: a proxy whose
sign is unstable cannot break a tie. Every assertion below is a **direction or a
contract**, measured on the SR-1045 toys (they build in ~0.1-1 s and route-free
scoring is milliseconds, so this is a default-lane test).

The correlation-with-the-router question — whether any of these deserves to
drive selection — is NOT settled here. It is measured by
``scripts/rho_proxy_vs_fr.py`` and reported on issue SR-1012; see
``design/rho_proxy_vs_fr_1012_2026-08-22.md``.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb import routability_oracle as ro
from kicad_mcp.authoring.pcb import toys

SCORERS = (
    ro.score_placement_rudy,
    ro.score_placement_crossings,
    ro.score_placement_escape_deficit,
)


@pytest.fixture(scope="module")
def decap(tmp_path_factory):
    return toys.build_toy("decap_ladder", tmp_path_factory.mktemp("decap"))


@pytest.fixture(scope="module")
def crossing(tmp_path_factory):
    return toys.build_toy("crossing_2l", tmp_path_factory.mktemp("cross"))


@pytest.mark.parametrize("fn", SCORERS, ids=lambda f: f.__name__)
def test_contract(fn, decap):
    """Every proxy answers the arbiter contract the placer's selection code
    reads: ``ok`` / ``available`` / a numeric ``score``."""
    d = fn(decap.pcb)
    assert d["ok"] is True, d
    assert d["available"] is True
    assert isinstance(d["score"], (int, float))
    assert d["score"] >= 0.0


@pytest.mark.parametrize("fn", SCORERS, ids=lambda f: f.__name__)
def test_deterministic(fn, decap):
    """Same board, same score — a stochastic key would make selection
    unreproducible across a re-run (the SR-594 tie-order lesson)."""
    assert fn(decap.pcb)["score"] == fn(decap.pcb)["score"]


@pytest.mark.parametrize("fn", SCORERS, ids=lambda f: f.__name__)
def test_missing_board_is_not_ok_and_does_not_raise(fn, tmp_path):
    """A candidate that failed to emit must degrade to ``ok:False``, never take
    the whole sweep down with it."""
    d = fn(tmp_path / "nope.kicad_pcb")
    assert d["ok"] is False and "reason" in d


def test_crossings_sees_a_crossing_and_its_absence(crossing, decap):
    """``crossing_2l`` is the toy built AROUND a cross-net crossing (it is the
    one toy the ledger records routing with vias); the decap ladder is a star
    with none. If the count could not tell those apart it would be measuring
    nothing."""
    assert ro.score_placement_crossings(crossing.pcb)["score"] > 0
    assert ro.score_placement_crossings(decap.pcb)["score"] == 0


def test_crossings_declares_a_binding_cap(decap):
    """A truncated count must never be readable as a complete one."""
    d = ro.score_placement_crossings(decap.pcb, max_nets=1)
    assert d["truncated_to_nets"] == 1 and "warning" in d
    assert "truncated_to_nets" not in ro.score_placement_crossings(decap.pcb)


def test_rudy_falls_as_the_placement_spreads(tmp_path):
    """RUDY is wire demand per unit area, so spreading the same netlist over more
    board MUST lower it. That direction is what makes it a congestion estimate at
    all — and, note, it is the direction that puts RUDY in direct OPPOSITION to
    HPWL, which rises as the board spreads. Both cannot be minimised."""
    from dataclasses import replace

    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    base = BoardPlacerConfig()
    tight, loose = [
        toys.build_toy("decap_ladder", tmp_path / f"s{s}", build_kw={"placer": replace(
            base,
            decoupler_proximity_mm=base.decoupler_proximity_mm * s,
            cluster_gap_mm=base.cluster_gap_mm * s,
            inter_cluster_gap_mm=base.inter_cluster_gap_mm * s,
            rel_anchor_gap_mm=base.rel_anchor_gap_mm * s)})
        for s in (0.5, 3.0)]
    assert (ro.score_placement_rudy(tight.pcb)["score"]
            > ro.score_placement_rudy(loose.pcb)["score"])
    assert (toys.board_score_of(tight)["hpwl"]
            < toys.board_score_of(loose)["hpwl"])


def test_escape_deficit_is_inert_on_a_toy_but_fires_on_the_sabotage_arm(tmp_path):
    """The Phase-15-validated term saturates: at toy density every pad already
    has its ``target_mm`` of foreign clearance, so the score is a flat 0 and the
    term cannot rank those arms at all. It is not blind — the ``c1_far`` sabotage
    crowds C1 against a neighbour and the deficit fires — but a key that reads 0
    on every legal arm cannot break a tie between them, which is the whole reason
    SR-1012 went looking for another one."""
    good = toys.build_toy("decap_ladder", tmp_path / "good")
    bad = toys.build_toy("decap_ladder", tmp_path / "bad", arm="c1_far")
    assert ro.score_placement_escape_deficit(good.pcb)["score"] == 0.0
    assert ro.score_placement_escape_deficit(bad.pcb)["score"] > 0.0


def test_excluded_nets_are_dropped_from_demand(decap):
    """``route_nets=["*", "!GND"]``: a plane-escaped net makes no lateral routing
    demand, so excluding it must not leave its pads in the congestion map."""
    full = ro.score_placement_rudy(decap.pcb)
    ex = ro.score_placement_rudy(decap.pcb, route_nets=["*", "!GND"])
    assert ex["nets"] < full["nets"]
