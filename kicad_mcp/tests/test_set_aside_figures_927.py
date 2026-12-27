"""#927: a supply current given at a higher supply counts for a lower one, and a figure that
was set aside is named. #928: without prices and stock no quantity picks a best part.

The parts are real; their tables are the ones of ``ec_bench_592``."""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.parts.footprints.compare.surface import compare_parts
from silkrein.parts.footprints.triage import triage_parts

TABLES = Path(__file__).parent / "datasets" / "ec_bench_592"
OPAMPS = ["LM358B", "OPA2350", "OPA333", "TLV9001", "TLV9062"]
CURRENT, NOISE = "quiescent_current_per_channel", "input_noise_density_nv_sqrthz"
MODES = ("lexicographic", "weighted", "pareto")


def _spec(supply, *priorities, **point):
    return {"part_class": "opamp", "priorities": list(priorities), "constraints": [
        {"field": "input_offset_voltage", "op": "<=", "value": 2, "unit": "mV"},
        {"field": "gain_bandwidth_hz", "op": ">=", "value": 0.5, "unit": "MHz"}],
        "operating_point": {"supply": {"unit": "V", **supply},
                            "ambient": {"value": 25, "unit": "C"}, **point}}


FIVE, ABOUT_FIVE = {"value": 5}, {"value": 5, "tolerance_pct": 10}


def _triage(spec, ranking="lexicographic", parts=OPAMPS):
    res = triage_parts(spec, [{"mpn": m} for m in parts], ranking=ranking,
                       electrical_characteristics=str(TABLES))
    assert res["ok"], res
    return res


# --- #927 -------------------------------------------------------------------

@pytest.mark.parametrize("supply", [FIVE, ABOUT_FIVE])
@pytest.mark.parametrize("ranking", MODES)
def test_the_part_that_draws_least_comes_first(supply, ranking):
    res = _triage(_spec(supply, CURRENT), ranking)
    assert res["best"]["mpn"] == "TLV9001"
    assert [r["candidate"]["mpn"] for r in res["ranked"]] == ["TLV9001", "TLV9062", "OPA2350"]


def test_a_current_at_a_lower_supply_may_flatter_the_part():
    rows = [{"quantity": CURRENT, "parameter": "Iq", "symbol": "IQ", "min": None, "typ": None,
             "max": most, "unit": "uA", "conditions": f"VS = {at} V, TA = 25 C", "page": 1}
            for most, at in ((50, 1.8), (90, 5.5))]
    tables = [{"format": "kicad_mcp.electrical_characteristics/1", "mpn": m, "reviewed": True,
               "parameters": [r]} for m, r in zip(("LOW", "HIGH"), rows, strict=True)]
    spec = {"part_class": "opamp", "priorities": [CURRENT],
            "constraints": [{"field": CURRENT, "op": "<=", "value": 100, "unit": "uA"}],
            "operating_point": {"supply": {"value": 3.3, "unit": "V"}}}
    res = triage_parts(spec, [{"mpn": "LOW"}, {"mpn": "HIGH"}], electrical_characteristics=tables)
    assert (res["best"]["mpn"], res["selection_ok"]) == ("HIGH", True)
    [low] = res["marginal"]
    assert low["field_sources"][CURRENT]["operating_point"]["optimistic"] == ["supply"]


def test_a_regulators_current_at_a_higher_input_is_still_another_figure():
    table = {"format": "kicad_mcp.electrical_characteristics/1", "mpn": "R", "reviewed": True,
             "parameters": [{"quantity": "quiescent_current", "parameter": "IQ", "symbol": None,
                             "min": None, "typ": None, "max": 10, "unit": "uA", "page": 1,
                             "conditions": "VIN = 5.5 V"}]}
    res = triage_parts({"part_class": "ldo", "constraints": [
        {"field": "quiescent_current", "op": "<=", "value": 100, "unit": "uA"}],
        "operating_point": {"input_voltage": {"value": 3.6, "unit": "V"}}},
        [{"mpn": "R"}], electrical_characteristics=[table])
    assert res["counts"]["marginal"] == 1


NOISES = {"NEAR": ("f = 1 kHz", 20), "FAR": ("f = 10 kHz", 9)}


def _noise(ranking, run=triage_parts, **kw):
    """FAR's smaller noise is given at another frequency than the project's."""
    tables = [{"format": "kicad_mcp.electrical_characteristics/1", "mpn": m, "reviewed": True,
               "parameters": [{"quantity": NOISE, "parameter": "en", "symbol": None, "min": None,
                               "typ": typ, "max": None, "unit": "nV/√Hz", "page": 1,
                               "conditions": f"VS = 5 V, TA = 25 C, {at}"}]}
              for m, (at, typ) in NOISES.items()]
    return run({**_spec(FIVE, NOISE, frequency={"value": 1, "unit": "kHz"}), "constraints": [
        {"field": "slew_rate_v_per_us", "op": ">=", "value": 1, "unit": "V/us"}]},
        [{"mpn": m} for m in NOISES], ranking=ranking, electrical_characteristics=tables, **kw)


@pytest.mark.parametrize("ranking", MODES)
def test_a_better_figure_that_was_set_aside_is_named(ranking):
    res = _noise(ranking)
    assert res["best"]["mpn"] == "NEAR"
    [said] = [w for w in res["warnings"] if w.startswith(NOISE)]
    assert "FAR has the better figure, 9e-09 V/sqrtHz against 2e-08 V/sqrtHz" in said
    assert "and comes after NEAR because it is not given at the operating point" in said


GBW = "gain_bandwidth_hz"


def _two_figures(ranking, noise, bandwidth, **kw):
    """NEAR and FAR with a noise and a bandwidth each; only FAR's noise is given elsewhere."""
    tables = [{"format": "kicad_mcp.electrical_characteristics/1", "mpn": m, "reviewed": True,
               "parameters": [
                   {"quantity": q, "parameter": q, "symbol": None, "min": None, "typ": typ,
                    "max": None, "unit": unit, "page": 1,
                    "conditions": f"VS = 5 V, TA = 25 C{at}"}
                   for q, typ, unit, at in ((NOISE, noise[m], "nV/√Hz", f", {NOISES[m][0]}"),
                                            (GBW, bandwidth[m], "MHz", ""))]} for m in NOISES]
    res = triage_parts({**_spec(FIVE, NOISE, frequency={"value": 1, "unit": "kHz"}),
                        "constraints": [], **kw.pop("spec", {})},
                       [{"mpn": m} for m in NOISES], ranking=ranking,
                       electrical_characteristics=tables, **kw)
    assert res["ok"], res
    return res["ranked"][0]["candidate"]["mpn"], [
        w for w in res.get("warnings", []) if "has the better figure" in w]


@pytest.mark.parametrize("weights", [{GBW: 1}, {GBW: 1, NOISE: 0}])
def test_a_figure_that_was_not_ranked_is_not_the_reason(weights):
    first, said = _two_figures("weighted", {"NEAR": 20, "FAR": 9}, {"NEAR": 10, "FAR": 1},
                               weights=weights)
    assert (first, said) == ("NEAR", [])


def test_a_part_that_loses_with_the_figure_counted_too_is_not_named():
    """FAR has half the noise and a tenth of the bandwidth: it scores less either way."""
    both = {"weights": {NOISE: 1, GBW: 1}}
    assert _two_figures("weighted", {"NEAR": 20, "FAR": 10}, {"NEAR": 10, "FAR": 1}, **both) == (
        "NEAR", [])
    first, [said] = _two_figures("weighted", {"NEAR": 20, "FAR": 10}, {"NEAR": 10, "FAR": 9},
                                 **both)
    assert first == "NEAR" and said.startswith(f"{NOISE}: FAR has the better figure")


def test_a_pareto_part_is_named_where_the_figure_would_free_it():
    spec = {"spec": {"priorities": [NOISE, GBW]}}
    first, [said] = _two_figures("pareto", {"NEAR": 20, "FAR": 10}, {"NEAR": 10, "FAR": 1}, **spec)
    assert first == "NEAR" and said.startswith(f"{NOISE}: FAR has the better figure")


def test_a_later_priority_is_not_the_reason():
    first, said = _two_figures("lexicographic", {"NEAR": 20, "FAR": 9}, {"NEAR": 10, "FAR": 1},
                               spec={"priorities": [GBW, NOISE]})
    assert (first, said) == ("NEAR", [])


def test_nothing_is_said_of_figures_that_were_compared():
    for ranking in MODES:
        assert not any("has the better figure" in w
                       for w in _triage(_spec(FIVE, CURRENT), ranking).get("warnings", []))


def test_a_pareto_reason_claims_only_what_was_compared(tmp_path):
    res = _noise("pareto", compare_parts, out_dir=str(tmp_path))
    [far] = [c for c in res["candidates"] if c["mpn"] == "FAR"]
    assert far["why"][0].startswith(
        "NEAR is at least as good on every attribute that was compared. Not compared: its input "
        "noise density (9 nV/√Hz, not given at the operating point)")
    assert "better on one" not in far["why"][0]
    assert "unknown" not in far["why"][0]            # no part has a price
    why = _noise("pareto")["ranked"][0]["why_over_next"]
    assert f"{NOISE} not given at the operating point for FAR" in why
    assert "unknown" not in why


def test_three_real_parts_share_the_first_place():
    res = _triage(_spec(FIVE, CURRENT, NOISE), "pareto")
    assert res["best"] is None and res["selection_ok"]
    assert {r["candidate"]["mpn"] for r in res["ranked"] if r["pareto_layer"] == 1} == {
        "OPA2350", "TLV9001", "TLV9062"}


# --- #928 -------------------------------------------------------------------

BARE = {**_spec({"value": 1.8}, "gain_bandwidth_hz"), "constraints": [
    {"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "MHz"},
    {"field": "supply_voltage_v", "op": "==", "value": 1.8, "unit": "V"}]}


@pytest.mark.parametrize("ranking", MODES)
def test_no_quantity_is_named_without_a_price_or_a_stock(ranking):
    res = _triage(BARE, ranking)
    assert res["price_basis"]["basis"] == "none"
    assert "best_at_quantity" not in res["price_basis"]
    assert not any("pieces" in w or "price" in w for w in res.get("warnings", []))


def test_the_comparison_page_names_no_quantity_either(tmp_path):
    res = compare_parts(BARE, OPAMPS, out_dir=str(tmp_path),
                        electrical_characteristics=str(TABLES))
    assert not any("pieces" in n for n in res["verdict"]["notes"])


@pytest.mark.parametrize("known", [{"unit_price": 1.0}, {"quantity_available": 0},
                                   {"minimum_order_quantity": 3000}])
def test_one_known_figure_is_enough_to_look(known):
    res = triage_parts(BARE, [{"mpn": "TLV9001", **known}, {"mpn": "TLV9062"}],
                       electrical_characteristics=str(TABLES))
    assert res["price_basis"]["basis"] == "one_off"
