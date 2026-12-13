"""Issue SR-2954: via-in-pad (filled + capped) in the quote model.

No price may be invented. A cited 0.0 adder is allowed where a fab states
the process is free, which is JLCPCB at 6-20 layers. Every other layer count
must come back *unpriced*, with the reason, and never as a zero delta.
"""
from __future__ import annotations

import pytest

from kicad_mcp import server
from kicad_mcp.quoting import AnalyticalQuoteBackend, QuoteSpec
from kicad_mcp.quoting.delta import ProcessChange, estimate_cost_delta
from kicad_mcp.quoting.oshpark import OshparkQuoteBackend
from kicad_mcp.quoting.pcbway import PcbwayQuoteBackend
from kicad_mcp.quoting.via_in_pad import VIA_IN_PAD_SOURCES, via_in_pad_price

CHANGE = {"name": "via-in-pad", "overrides": {"via_in_pad": True}}


def _board(layers: int) -> dict:
    return {"board": {"layers": layers, "size_mm": [50, 40]}}


@pytest.fixture(autouse=True)
def _no_pcbway_key(monkeypatch):
    monkeypatch.delenv("PCBWAY_API_KEY", raising=False)


def _spec(layers: int, **kw) -> QuoteSpec:
    return QuoteSpec(quantity=10, board_width_mm=50, board_height_mm=40,
                     area_mm2=2000, layers=layers, **kw)


def test_every_source_is_cited():
    for key, src in VIA_IN_PAD_SOURCES.items():
        assert src["url"].startswith("https://"), key
        assert src["retrieved"], key
        assert src["quote"], key


def test_acceptance_call_six_layer_delta_carries_a_source_url():
    out = server.estimate_process_cost_delta(
        changes=[CHANGE], spec=_board(6), quantities=[5, 100])
    assert out["ok"] is True
    (ch,) = out["changes"]
    assert ch["priced"] is True
    assert ch["delta_unit_price"] == {5: 0.0, 100: 0.0}
    srcs = ch["price_sources"]["via_in_pad_adder"]["sources"]
    assert srcs and all(s["url"].startswith("https://jlcpcb.com/") for s in srcs)
    assert all(s["retrieved"] for s in srcs)


@pytest.mark.parametrize("layers", [2, 4, 22])
def test_unpriced_layer_counts_report_no_delta(layers):
    out = server.estimate_process_cost_delta(
        changes=[CHANGE], spec=_board(layers), quantities=[10], rank_at=10)
    assert out["ok"] is True
    (ch,) = out["changes"]
    assert ch["priced"] is False
    assert ch["delta_unit_price"] == {10: None}
    assert ch["unit_prices"] == {10: None}
    (u,) = ch["unpriced"]
    assert u["item"] == "via_in_pad" and u["reason"]
    assert all(s["url"].startswith("https://") for s in u["sources"])
    assert "unpriced" in ch["reason"]
    (row,) = out["ranking"]
    assert row["priced"] is False and row["delta_unit_price"] is None


def test_four_layer_reason_cites_jlc_charge_statement():
    vp = via_in_pad_price(4)
    assert vp["priced"] is False and vp["adder_usd"] is None
    assert any("4-layer PCBs still requires charges" in s["quote"]
               for s in vp["sources"])


def test_quote_marks_unit_price_a_lower_bound_when_unpriced():
    q = AnalyticalQuoteBackend().quote(_spec(4, via_in_pad=True))
    assert [u["item"] for u in q.unpriced] == ["via_in_pad"]
    assert "via_in_pad_adder" not in q.line_items
    assert any("lower bound" in w for w in q.warnings)
    base = AnalyticalQuoteBackend().quote(_spec(4))
    assert base.unpriced == [] and base.price_sources == {}


def test_quote_six_layer_has_cited_zero_line_item():
    q = AnalyticalQuoteBackend().quote(_spec(6, via_in_pad=True))
    assert q.unpriced == []
    assert q.line_items["via_in_pad_adder"] == 0.0
    assert q.price_sources["via_in_pad_adder"]["sources"]


def test_base_already_unpriced_still_prices_other_changes():
    base = _spec(4, via_in_pad=True)
    out = estimate_cost_delta(base, [ProcessChange("ENIG", {"surface_finish": "ENIG"})],
                              quantities=[10])
    (ch,) = out["changes"]
    assert ch["priced"] is True and ch["delta_unit_price"][10] > 0


def test_fab_profile_without_via_in_pad_vetoes():
    out = server.estimate_process_cost_delta(
        changes=[CHANGE], spec={"board": {"layers": 2, "size_mm": [50, 40],
                                          "fab_profile": "jlcpcb_2layer"}},
        quantities=[10], fab_profile="jlcpcb_2layer")
    (ch,) = out["changes"]
    assert ch["feasible"] is False
    assert any(v["rule"] == "via_in_pad" for v in ch["violations"])


@pytest.mark.parametrize("backend", [OshparkQuoteBackend, PcbwayQuoteBackend])
def test_vendor_backends_refuse_rather_than_under_quote(backend):
    with pytest.raises(ValueError, match="via-in-pad"):
        backend().quote(_spec(4, via_in_pad=True))


def test_bga_escape_names_the_change_to_pass():
    from kicad_mcp.authoring.pcb.bga_escape import _report

    rep = _report([], {}, {}, "test", None, "not given", ["F.Cu", "B.Cu"], [],
                  set(), __import__("collections").Counter())
    change = rep["via_in_pad_cost"]["change"]
    out = server.estimate_process_cost_delta(
        changes=[change], spec=_board(6), quantities=[10])
    assert out["ok"] is True and out["changes"][0]["priced"] is True
