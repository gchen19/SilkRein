"""#460: ``triage_parts(ranking=...)`` — lexicographic (default), weighted, pareto.

A fixed, offline op-amp candidate list built so that each mode picks a
different winner:

* OPA-A — best offset, worst quiescent current and price (lexicographic wins
  on ``input_offset_voltage`` alone).
* OPA-B — the trade-off part (weighted with equal weights wins).
* OPA-B2 — identical to OPA-B under another MPN (the tie).
* OPA-C — dominated by OPA-B on every axis (Pareto layer 2).
* OPA-D — no offset published (the missing attribute): marginal, so it ranks
  after every part that meets the spec, and its row says the value is missing.
"""
from __future__ import annotations

import json
import math

import pytest

from kicad_mcp.footprints.triage import triage_parts


def _opamp(mpn, offset, iq, price, stock=1000):
    params = {"Current - Supply": iq, "Gain Bandwidth Product": "1MHz"}
    if offset is not None:
        params["Voltage - Input Offset"] = offset
    return {"mpn": mpn, "manufacturer": "Acme", "quantity_available": stock,
            "product_status": "Active", "unit_price": price,
            "currency": "USD", "parameters": params}


CANDIDATES = [
    _opamp("OPA-A", "100µV", "900µA", 2.00),
    _opamp("OPA-B", "300µV", "100µA", 0.50),
    _opamp("OPA-B2", "300µV", "100µA", 0.50),
    _opamp("OPA-C", "500µV", "500µA", 1.00),
    _opamp("OPA-D", None, "100µA", 0.40),
]

SPEC = {
    "part_class": "opamp",
    "constraints": [
        {"field": "input_offset_voltage", "op": "<=", "value": 1, "unit": "mV"},
        {"field": "quiescent_current", "op": "<=", "value": 1, "unit": "mA"},
        {"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "MHz"},
    ],
    "availability": {"min_stock": 1, "lifecycle": "active"},
    "priorities": ["input_offset_voltage", "quiescent_current", "price"],
}


def _mpns(res):
    return [r["candidate"]["mpn"] for r in res["ranked"]]


def _row(res, mpn):
    return next(r for r in res["ranked"] if r["candidate"]["mpn"] == mpn)


# -- lexicographic (the default) ----------------------------------------------

def test_default_is_lexicographic_and_unchanged():
    res = triage_parts(SPEC, CANDIDATES)
    assert res["ok"]
    assert res["counts"] == {"candidates": 5, "meets": 4, "marginal": 1,
                             "fails": 0}
    assert _mpns(res) == ["OPA-A", "OPA-B", "OPA-B2", "OPA-C", "OPA-D"]
    # the default output carries none of the ranking keys (``field_sources`` is
    # #462's, on every entry in the bundle)
    assert "ranking" not in res
    assert all(set(r) - {"field_sources"}
               == {"candidate", "evaluation", "rank", "why_over_next"}
               for r in res["ranked"])
    assert _row(res, "OPA-A")["why_over_next"] == (
        "better input_offset_voltage than OPA-B (0.0001 V vs 0.0003 V)")
    assert _row(res, "OPA-B")["why_over_next"] == "ties with OPA-B2; MPN order"


def test_explicit_lexicographic_is_byte_identical_to_the_default():
    a = json.dumps(triage_parts(SPEC, CANDIDATES), sort_keys=False, default=str)
    b = json.dumps(triage_parts(SPEC, CANDIDATES, ranking="lexicographic"),
                   sort_keys=False, default=str)
    assert a == b


# -- weighted -----------------------------------------------------------------

def test_weighted_equal_weights_picks_the_trade_off():
    res = triage_parts(SPEC, CANDIDATES, ranking="weighted")
    assert res["ok"]
    # B and B2 tie on score and fall to MPN order; the marginal D is last. A before C
    # (#713): C's 1.8 times less current at half the price do not make up for 5 times
    # A's offset
    assert _mpns(res) == ["OPA-B", "OPA-B2", "OPA-A", "OPA-C", "OPA-D"]
    assert res["best"]["mpn"] == "OPA-B"
    meta = res["ranking"]
    assert meta["mode"] == "weighted"
    assert meta["weights_source"] == "equal (default)"
    assert list(meta["weights"]) == ["input_offset_voltage",
                                     "quiescent_current", "price", "stock",
                                     "lifecycle"]
    # the fifth root of each part's ratios to the best (100 uV, 100 uA, 0.40): stock and
    # lifecycle are all equal -> 1
    for mpn, ratios in {"OPA-B": (3, 1, 1.25), "OPA-B2": (3, 1, 1.25), "OPA-C": (5, 5, 2.5),
                        "OPA-A": (1, 9, 5)}.items():
        assert _row(res, mpn)["score"] == pytest.approx(
            math.prod(ratios) ** (-1 / 5), rel=1e-3), mpn


def test_weighted_rows_say_why():
    res = triage_parts(SPEC, CANDIDATES, ranking="weighted")
    b = _row(res, "OPA-B")
    off = b["attributes"]["input_offset_voltage"]
    assert off["value"] == "0.0003 V"
    assert off["margin"] == pytest.approx(0.7)   # (1 mV - 0.3 mV) / 1 mV
    assert off["score"] == pytest.approx(1 / 3, abs=1e-4)      # 3 times the best offset
    assert off["missing"] is False
    assert b["missing"] == []
    # the tie is said to be a tie
    assert b["why_over_next"] == "ties with OPA-B2 on score 0.768; MPN order"
    assert _row(res, "OPA-B2")["why_over_next"].startswith(
        "score 0.768 vs 0.467 over OPA-A; largest gains: quiescent_current x1.55")
    assert res["rationale"].startswith("OPA-B: meets; ties with OPA-B2")


def test_weighted_missing_attribute_is_not_best_or_zero_valued():
    res = triage_parts(SPEC, CANDIDATES, ranking="weighted")
    d = _row(res, "OPA-D")
    off = d["attributes"]["input_offset_voltage"]
    assert off == {"value": "unknown", "margin": None, "score": 0.001,
                   "missing": True}
    assert d["missing"] == ["input_offset_voltage"]
    # stated in the result, per attribute
    attr = next(a for a in res["ranking"]["attributes"]
                if a["attribute"] == "input_offset_voltage")
    assert attr["direction"] == "lower"
    assert attr["requirement"] == "<= 1 mV"
    assert "never imputed" in attr["missing_policy"]
    # the ends are those of the candidates that HAVE the value (the worst present
    # margin is OPA-C's 0.5)
    assert attr["scale"]["worst"] == pytest.approx(0.5)
    assert attr["scale"]["best"] == pytest.approx(0.9)
    # the marginal D, though cheapest, still ranks after every part that meets
    assert _mpns(res)[-1] == "OPA-D"
    assert _row(res, "OPA-C")["why_over_next"] == (
        "meets all constraints while OPA-D is marginal")


def test_weighted_caller_weights_change_the_winner():
    res = triage_parts(SPEC, CANDIDATES, ranking="weighted",
                       weights={"input_offset_voltage": 3, "price": 1})
    assert _mpns(res)[:2] == ["OPA-A", "OPA-B"]
    assert res["ranking"]["weights"] == {"input_offset_voltage": 3.0,
                                         "price": 1.0}
    assert res["ranking"]["weights_source"] == "caller"
    # the best offset, and 5 times the best price at a quarter of the weight
    assert _row(res, "OPA-A")["score"] == pytest.approx(5 ** -0.25, rel=1e-3)
    # only the weighted attributes are scored
    assert set(_row(res, "OPA-A")["attributes"]) == {"input_offset_voltage",
                                                     "price"}


# -- pareto -------------------------------------------------------------------

def test_pareto_front_and_dominated_rows():
    res = triage_parts(SPEC, CANDIDATES, ranking="pareto")
    assert res["ok"]
    meta = res["ranking"]
    assert meta["mode"] == "pareto"
    # D's missing offset ranks below every present offset, but its lower price
    # keeps it off the dominated list: nobody beats it on every axis.
    assert meta["pareto_front"] == ["OPA-A", "OPA-B", "OPA-B2", "OPA-D"]
    assert meta["dominated"] == [{"mpn": "OPA-C",
                                  "dominated_by": ["OPA-B", "OPA-B2"]}]
    assert _mpns(res) == ["OPA-A", "OPA-B", "OPA-B2", "OPA-C", "OPA-D"]
    assert [r["pareto_layer"] for r in res["ranked"]] == [1, 1, 1, 2, 1]
    assert _row(res, "OPA-C")["dominated_by"] == ["OPA-B", "OPA-B2"]
    assert _row(res, "OPA-D")["missing"] == ["input_offset_voltage"]
    # several parts that meet the spec share the front: no single best (#577).
    # OPA-D is on it too, but marginal, so it is not one of the choices
    assert res["best"] is None
    assert res["rationale"].startswith(
        "no single best: none of OPA-A, OPA-B, OPA-B2 beats another")


def test_pareto_why_names_trade_offs_ties_and_dominance():
    res = triage_parts(SPEC, CANDIDATES, ranking="pareto")
    assert _row(res, "OPA-A")["why_over_next"] == (
        "trade-off with OPA-B on the same layer (better input_offset_voltage; "
        "worse quiescent_current, price); MPN order")
    assert _row(res, "OPA-B")["why_over_next"] == (
        "ties with OPA-B2 on every attribute; MPN order")
    assert _row(res, "OPA-B2")["why_over_next"] == (
        "dominates OPA-C (better input_offset_voltage, quiescent_current, "
        "price; no worse elsewhere)")
    assert _row(res, "OPA-C")["why_over_next"] == (
        "meets all constraints while OPA-D is marginal")


def test_pareto_weights_keys_pick_the_axes():
    # on price alone the layers are just the price order: D, then B / B2
    # (tied, one layer), then C, then A
    res = triage_parts(SPEC, CANDIDATES, ranking="pareto",
                       weights={"price": 1})
    assert res["ranking"]["pareto_front"] == ["OPA-D"]
    layers = {r["candidate"]["mpn"]: r["pareto_layer"] for r in res["ranked"]}
    assert layers == {"OPA-D": 1, "OPA-B": 2, "OPA-B2": 2, "OPA-C": 3,
                      "OPA-A": 4}
    assert set(_row(res, "OPA-A")["attributes"]) == {"price"}


def test_pareto_layer_why_names_the_dominators():
    cands = [_opamp("OPA-B", "300µV", "100µA", 0.50),
             _opamp("OPA-X", "300µV", "100µA", 0.90),
             _opamp("OPA-Y", "900µV", "800µA", 1.80)]
    res = triage_parts(SPEC, cands, ranking="pareto")
    assert [r["pareto_layer"] for r in res["ranked"]] == [1, 2, 3]
    # X is dominated by B and dominates Y
    assert _row(res, "OPA-X")["why_over_next"].startswith("dominates OPA-Y")


# M1 and M2 are marginal. Y meets the spec and only M1 dominates it; X meets it
# and only M1 and M2 do, so X is a layer below Y although Y does not beat it
_LAYERED = {"M1": ("0.31V", "1µA", "1A"), "M2": ("0.31V", "5µA", "900mA"),
            "Y": ("0.2V", "2µA", "100mA"), "X": ("0.2V", "6µA", "800mA"),
            "Z": ("0.2V", "7µA", "700mA")}


def _ldos(*mpns, rename=None):
    return [{"mpn": (rename or {}).get(m, m), "unit_price": 1.0, "currency": "USD",
             "quantity_available": 100_000, "product_status": "Active",
             "parameters": dict(zip(("Voltage Dropout (Max)", "Current - Quiescent (Iq)",
                                     "Current - Output"), _LAYERED[m], strict=True))}
            for m in mpns]


def _pareto_ldos(cands, **spec):
    return triage_parts(
        {"part_class": "ldo", "priorities": ["quiescent_current", "output_current"],
         "constraints": [{"field": "dropout_voltage", "op": "<=", "value": 0.3, "unit": "V"}],
         **spec}, cands, ranking="pareto",
        weights={"quiescent_current": 1, "output_current": 1})


def test_marginal_parts_do_not_decide_between_parts_that_meet_the_spec():
    res = _pareto_ldos(_ldos("M1", "M2", "Y", "X", "Z"))
    assert [(r["candidate"]["mpn"], r["evaluation"]["status"], r["pareto_layer"])
            for r in res["ranked"]] == [
        ("Y", "meets", 2), ("X", "meets", 3), ("Z", "meets", 4),
        ("M1", "marginal", 1), ("M2", "marginal", 2)]
    # X beats Z, so Z is no choice; nothing that meets the spec beats Y or X
    assert res["best"] is None
    assert res["rationale"].startswith("no single best: none of Y, X beats another")
    # the same choice as without the marginal parts, and the same at quantity
    assert _pareto_ldos(_ldos("Y", "X", "Z"))["best"] is None
    assert "best_at_quantity" not in res["price_basis"]
    # one part that meets the spec is the best, whatever marginal parts beat it
    assert _pareto_ldos(_ldos("M1", "M2", "X", "Z"))["best"]["mpn"] == "X"
    # and marginal parts alone are judged among themselves
    assert _pareto_ldos(_ldos("M1", "M2"))["best"]["mpn"] == "M1"


def test_the_pareto_best_does_not_go_by_mpn():
    """A marginal listing may share its MPN with one that meets the spec."""
    res = _pareto_ldos(_ldos("M1", "M2", "Y", "X", rename={"M1": "Y"}))
    assert _row(res, "X")["dominated_by"] == ["M2", "Y"]
    assert res["best"] is None


# -- validation ---------------------------------------------------------------

@pytest.mark.parametrize(("kwargs", "msg"), [
    ({"ranking": "best"}, "unknown ranking"),
    ({"weights": {"price": 1}}, "weights apply only"),
    ({"ranking": "weighted", "weights": {"colour": 1}}, "unknown fields"),
    ({"ranking": "weighted", "weights": {"price": -1}}, ">= 0"),
    ({"ranking": "weighted", "weights": {"price": 0}}, "at least one"),
    ({"ranking": "weighted", "weights": {}}, "non-empty"),
])
def test_bad_ranking_arguments_are_structured_errors(kwargs, msg):
    res = triage_parts(SPEC, CANDIDATES, **kwargs)
    assert res["ok"] is False
    assert msg in res["error"]


def test_no_survivors_still_states_the_ranking():
    spec = dict(SPEC, constraints=[{"field": "input_offset_voltage", "op": "<=",
                                    "value": 1, "unit": "µV"}])
    res = triage_parts(spec, CANDIDATES[:1], ranking="weighted")
    assert res["ok"] and res["ranked"] == [] and res["best"] is None
    assert res["ranking"]["attributes"][0]["scale"]["best"] is None


# -- the MCP tool -------------------------------------------------------------

def test_the_mcp_tool_passes_ranking_and_weights_through():
    from kicad_mcp import server
    res = server.triage_parts(SPEC, CANDIDATES, ranking="weighted",
                              weights={"input_offset_voltage": 3, "price": 1})
    assert res["ok"] and res["best"]["mpn"] == "OPA-A"
    assert "ranking" not in server.triage_parts(SPEC, CANDIDATES)
