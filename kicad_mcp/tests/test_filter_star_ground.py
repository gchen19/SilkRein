"""FM5 star-ground convergence (SR-94) — pure-geometry units.

FM1–FM4 are exercised against built boards in
``test_filter_placement_baseline.py`` (whose shape/determinism gates now
carry the ``star_ground`` block for free). These units pin FM5's definition
directly on synthetic (spec, pads) inputs: the star-vs-chain discrimination
the metric exists for, the mst/radius reading, and the degenerate contract.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.filter_metrics import star_ground


def _spec(n_shunts: int) -> dict:
    """n 2-pin shunt parts C1..Cn, pad 1 on IN, pad 2 on GND."""
    return {
        "parts": [{"ref": f"C{i}"} for i in range(1, n_shunts + 1)],
        "nets": [
            {"name": "IN", "nodes": [[f"C{i}", "1"]
                                     for i in range(1, n_shunts + 1)]},
            {"name": "GND", "nodes": [[f"C{i}", "2"]
                                      for i in range(1, n_shunts + 1)]},
        ],
    }


def _pads(gnd_xy: list[tuple[float, float]]) -> dict:
    pads = {}
    for i, xy in enumerate(gnd_xy, start=1):
        pads[(f"C{i}", "1")] = (xy[0], xy[1] - 2.0)   # IN pad nearby
        pads[(f"C{i}", "2")] = xy
    return pads


def test_star_layout_scores_small_radius():
    """Four returns within 1 mm of a point: radius_max stays ~1 mm."""
    star = _spec(4)
    pads = _pads([(10.0, 10.0), (11.0, 10.0), (10.0, 11.0), (11.0, 11.0)])
    m = star_ground(star, pads)
    assert m["n"] == 4
    assert m["radius_max_mm"] < 1.0
    assert m["radius_mean_mm"] <= m["radius_max_mm"]
    assert m["mst_mm"] == pytest.approx(3.0)  # unit-square MST


def test_chain_layout_scores_large_radius():
    """The same four returns strung 30 mm along a line: consecutive hops are
    short (small MST) but the worst return sits far from the convergence
    point — exactly the chain signature FM5 exists to flag."""
    chain = _spec(4)
    pads = _pads([(0.0, 10.0), (10.0, 10.0), (20.0, 10.0), (30.0, 10.0)])
    m = star_ground(chain, pads)
    assert m["radius_max_mm"] == pytest.approx(15.0)
    assert m["mst_mm"] == pytest.approx(30.0)
    assert m["radius_max_pad"] in (["C1", "2"], ["C4", "2"])


def test_star_beats_chain_on_radius():
    star = star_ground(_spec(4), _pads(
        [(10.0, 10.0), (11.0, 10.0), (10.0, 11.0), (11.0, 11.0)]))
    chain = star_ground(_spec(4), _pads(
        [(0.0, 10.0), (10.0, 10.0), (20.0, 10.0), (30.0, 10.0)]))
    assert star["radius_max_mm"] < chain["radius_max_mm"] / 10


def test_alternate_gnd_net_names_count():
    """AGND/PGND etc. are ground (GND_NETS), not signal."""
    spec = _spec(2)
    spec["nets"][1]["name"] = "AGND"
    m = star_ground(spec, _pads([(0.0, 0.0), (4.0, 0.0)]))
    assert m["n"] == 2
    assert m["radius_max_mm"] == pytest.approx(2.0)


def test_degenerate_single_return():
    m = star_ground(_spec(1), _pads([(5.0, 5.0)]))
    assert m == {"n": 1, "star_xy": None, "radius_mean_mm": None,
                 "radius_max_mm": None, "mst_mm": None}


def test_degenerate_no_ground():
    spec = {"parts": [{"ref": "R1"}],
            "nets": [{"name": "IN", "nodes": [["R1", "1"]]},
                     {"name": "OUT", "nodes": [["R1", "2"]]}]}
    m = star_ground(spec, {("R1", "1"): (0.0, 0.0), ("R1", "2"): (5.0, 0.0)})
    assert m["n"] == 0 and m["radius_max_mm"] is None


def test_deterministic_ordering():
    """Same geometry handed over in any dict order → identical result
    (gnd keys are sorted before use)."""
    pads = _pads([(0.0, 10.0), (10.0, 10.0), (20.0, 10.0), (30.0, 10.0)])
    a = star_ground(_spec(4), pads)
    b = star_ground(_spec(4), dict(reversed(list(pads.items()))))
    assert a == b
