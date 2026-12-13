"""Issue SR-263: advanced-process cost-delta estimator.

All under the offline analytical model (plus OSHPark for the
backend-refusal path) — no network.
"""
from __future__ import annotations

import pytest

from kicad_mcp.quoting import AnalyticalQuoteBackend, QuoteSpec
from kicad_mcp.quoting.delta import (
    ProcessChange,
    estimate_cost_delta,
    rank_process_options,
)
from kicad_mcp.quoting.oshpark import OshparkQuoteBackend


def _base(**kw) -> QuoteSpec:
    d = dict(quantity=10, board_width_mm=50.0, board_height_mm=40.0,
             area_mm2=2000.0, layers=2, surface_finish="HASL",
             thickness_mm=1.6)
    d.update(kw)
    return QuoteSpec(**d)


UPGRADES = [
    ProcessChange("4 layers", {"layers": 4, "inner_copper_oz": 1.0}),
    ProcessChange("HDI microvia", {"has_microvia": True,
                                   "min_drill_mm": 0.1}),
    ProcessChange("ENIG", {"surface_finish": "ENIG"}),
    ProcessChange("2 oz copper", {"outer_copper_oz": 2.0}),
    ProcessChange("0.4 mm board", {"thickness_mm": 0.4}),
    ProcessChange("impedance control", {"controlled_impedance": True}),
    ProcessChange("fine track/space", {"min_track_mm": 0.09,
                                       "min_space_mm": 0.09}),
]

QTYS = [1, 10, 100, 1000]


@pytest.fixture(scope="module")
def result() -> dict:
    return estimate_cost_delta(_base(), UPGRADES, quantities=QTYS)


def test_result_shape(result):
    assert result["ok"] is True
    assert result["backend"] == "analytical"
    assert result["estimated"] is True
    assert result["quantities"] == QTYS
    assert set(result["base"]["unit_prices"]) == set(QTYS)
    assert len(result["changes"]) == len(UPGRADES)


def test_every_upgrade_costs_nonnegative_at_every_qty(result):
    for entry in result["changes"]:
        assert entry["feasible"] is True, entry["name"]
        for q in QTYS:
            assert entry["delta_unit_price"][q] >= -1e-9, \
                (entry["name"], q)


def test_base_curve_monotone_decreasing(result):
    prices = [result["base"]["unit_prices"][q] for q in QTYS]
    assert all(a >= b - 1e-9 for a, b in zip(prices, prices[1:]))


def test_setup_heavy_adders_amortize(result):
    # HDI's $60 tooling dominates at qty 1 and vanishes per-unit at 1000.
    hdi = next(e for e in result["changes"] if e["name"] == "HDI microvia")
    deltas = [hdi["delta_unit_price"][q] for q in QTYS]
    assert deltas[0] > deltas[-1]
    assert deltas[0] > 10.0          # tooling barely amortized at qty 1
    assert deltas[-1] < 1.0          # amortized away at qty 1000


def test_line_item_attribution(result):
    hdi = next(e for e in result["changes"] if e["name"] == "HDI microvia")
    items = hdi["line_item_deltas"][10]
    assert "hdi_adder" in items
    assert items["hdi_adder"] > 0
    assert "setup_amortized" in items

    enig = next(e for e in result["changes"] if e["name"] == "ENIG")
    assert "finish_adder" in enig["line_item_deltas"][10]


def test_infeasible_change_vetoed_by_profile():
    res = estimate_cost_delta(
        _base(), [ProcessChange("HDI microvia", {"has_microvia": True})],
        quantities=[10], fab_profile="generic_2layer")
    entry = res["changes"][0]
    assert entry["feasible"] is False
    assert any(v["rule"] == "microvia" for v in entry["violations"])
    assert "unit_prices" not in entry


def test_feasible_on_hdi_capable_profile():
    res = estimate_cost_delta(
        _base(layers=4), [ProcessChange("HDI", {"has_microvia": True})],
        quantities=[10], fab_profile="jlcpcb_4layer")
    assert res["changes"][0]["feasible"] is True


def test_unsupported_layer_count_vetoed_by_profile():
    res = estimate_cost_delta(
        _base(), [ProcessChange("4 layers", {"layers": 4})],
        quantities=[10], fab_profile="jlcpcb_2layer")
    entry = res["changes"][0]
    assert entry["feasible"] is False
    assert any(v["rule"] == "layers" for v in entry["violations"])


def test_backend_refusal_becomes_infeasible():
    # OSHPark raises on microvia; the estimator turns that into
    # feasible=False instead of aborting the sweep.
    res = estimate_cost_delta(
        _base(quantity=3),
        [ProcessChange("HDI", {"has_microvia": True}),
         ProcessChange("4 layers", {"layers": 4})],
        quantities=[3, 30], backend=OshparkQuoteBackend())
    assert res["estimated"] is False
    hdi, four = res["changes"]
    assert hdi["feasible"] is False
    assert "cannot quote" in hdi["violations"][0]["message"]
    assert four["feasible"] is True
    assert four["delta_unit_price"][3] > 0


def test_empty_overrides_rejected():
    with pytest.raises(ValueError, match="no overrides"):
        estimate_cost_delta(_base(), [ProcessChange("noop", {})],
                            quantities=[10])


def test_unknown_override_field_rejected():
    with pytest.raises(TypeError, match="unknown QuoteSpec override"):
        estimate_cost_delta(
            _base(), [ProcessChange("bad", {"warp_factor": 9})],
            quantities=[10])


def test_preexisting_base_violation_does_not_veto_changes():
    # A routed board whose clearance already sits below the profile floor
    # (solar_charger's real net-class clearance is 0.1 mm vs jlcpcb's
    # 0.127) must not make unrelated upgrades read as infeasible.
    base = _base(layers=4, min_space_mm=0.1)
    res = estimate_cost_delta(
        base,
        [ProcessChange("ENIG", {"surface_finish": "ENIG"}),
         ProcessChange("6 layers", {"layers": 6})],
        quantities=[10], fab_profile="jlcpcb_4layer")
    # Pre-existing violation surfaced once at base level…
    assert any(v["rule"] == "min clearance"
               for v in res["base"]["violations"])
    enig, six = res["changes"]
    # …but ENIG (which doesn't touch clearance) still prices.
    assert enig["feasible"] is True
    assert enig["delta_unit_price"][10] > 0
    # A change that introduces its OWN violation is still vetoed.
    assert six["feasible"] is False
    assert any(v["rule"] == "layers" for v in six["violations"])


def test_rank_process_options():
    res = rank_process_options(
        _base(), UPGRADES, target_qty=100, fab_profile="jlcpcb_4layer")
    assert res["ok"] is True
    assert res["target_qty"] == 100
    names = [r["name"] for r in res["ranking"]]
    assert set(names) == {u.name for u in UPGRADES}
    deltas = [r["delta_unit_price"] for r in res["ranking"] if r["feasible"]]
    assert deltas == sorted(deltas)
    # Infeasible rows (2-oz copper is fine, but fine track/space is below
    # the JLC standard floor → vetoed) sink to the bottom.
    feas = [r["feasible"] for r in res["ranking"]]
    assert feas == sorted(feas, reverse=True)


def test_json_friendly():
    import json

    json.dumps(estimate_cost_delta(_base(), UPGRADES[:2], quantities=[10]))
