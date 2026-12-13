"""Issue SR-265: full PCBA per-unit-volume cost rollup.

Board (analytical backend), assembly (parametric model + mocked JLC
catalog), components (mocked resolve_supply). No network.
"""
from __future__ import annotations

import pytest

from kicad_mcp.quoting import QuoteSpec
from kicad_mcp.quoting.pcba import bom_lines_from_circuit, estimate_pcba_cost

# RC low-pass + an extended-part op-amp + a DNP debug resistor.
CIRCUIT = {
    "parts": [
        {"ref": "R1", "value": "1k", "footprint": "0603",
         "properties": {"LCSC": "C21190"}},
        {"ref": "C1", "value": "100n", "footprint": "0603",
         "properties": {"LCSC": "C14663"}},
        {"ref": "C2", "value": "100n", "footprint": "0603",
         "properties": {"LCSC": "C14663"}},
        {"ref": "U1", "value": "LM358", "footprint": "SOIC-8",
         "mpn": "LM358DR", "properties": {"LCSC": "C7950"}},
        {"ref": "R9", "value": "0R", "footprint": "0603", "dnp": True},
    ],
    "nets": [],
}

JLC_DB = {
    "C21190": {"ok": True, "found": True, "source": "live", "part": {
        "library_type": "basic", "preferred": False, "assembly_stock": 5000,
        "price_tiers": [{"qty_from": 1, "qty_to": 199, "unit_price": 0.002},
                        {"qty_from": 200, "qty_to": None,
                         "unit_price": 0.001}]}},
    "C14663": {"ok": True, "found": True, "source": "live", "part": {
        "library_type": "basic", "preferred": False, "assembly_stock": 9000,
        "price_tiers": [{"qty_from": 1, "qty_to": None,
                         "unit_price": 0.003}]}},
    "C7950": {"ok": True, "found": True, "source": "live", "part": {
        "library_type": "extended", "preferred": False,
        "assembly_stock": 100,
        "price_tiers": [{"qty_from": 1, "qty_to": None,
                         "unit_price": 0.25}]}},
}


def _jlc_lookup(code: str) -> dict:
    return JLC_DB.get(code, {"ok": True, "found": False, "part": None,
                             "source": "live"})


def _supply_resolver(query: str) -> dict:
    return {"ok": True, "best": {
        "source": "digikey", "mpn": query, "unit_price": 0.5,
        "currency": "USD", "moq": 10,
        "price_breaks": [{"qty": 1, "unit_price": 0.5},
                         {"qty": 100, "unit_price": 0.3}],
        "display_only": False,
    }}


def _spec(qty: int = 10) -> QuoteSpec:
    return QuoteSpec(quantity=qty, board_width_mm=50.0, board_height_mm=40.0,
                     area_mm2=2000.0, layers=2)


def test_bom_extraction_groups_and_excludes_dnp():
    lines, dnp = bom_lines_from_circuit(CIRCUIT)
    assert dnp == ["R9"]
    by_key = {l["key"]: l for l in lines}
    assert by_key["C14663"]["qty_per_board"] == 2
    assert sorted(by_key["C14663"]["refs"]) == ["C1", "C2"]
    assert len(lines) == 3


@pytest.fixture(scope="module")
def rollup() -> dict:
    return estimate_pcba_cost(
        _spec(10), circuit=CIRCUIT, board_backend="analytical",
        jlc_lookup=_jlc_lookup, quantities=[1, 10, 100, 1000])


def test_rollup_shape_and_total(rollup):
    assert rollup["ok"] is True
    b = rollup["board_fab"]["unit_price"]
    a = rollup["assembly"]["unit_cost"]
    c = rollup["components"]["unit_cost"]
    assert rollup["total_unit_cost"] == pytest.approx(b + a + c, abs=0.001)
    assert rollup["board_fab"]["estimated"] is True
    assert rollup["assembly"]["estimated"] is True
    assert rollup["display_only"] is False


def test_components_priced_from_jlc_tiers(rollup):
    by_key = {l["key"]: l for l in rollup["components"]["lines"]}
    # qty 10 boards × 1 R1 = 10 pcs → 0.002 tier.
    assert by_key["C21190"]["unit_price"] == pytest.approx(0.002)
    assert by_key["C21190"]["source"] == "jlc_catalog"
    # 2 caps/board → 0.003 × 2 per board.
    assert by_key["C14663"]["cost_per_board"] == pytest.approx(0.006)
    assert rollup["components"]["missing"] == []
    assert rollup["components"]["dnp_refs"] == ["R9"]


def test_extended_feeder_fee_counted_once(rollup):
    asm = rollup["assembly"]
    assert asm["jlc_summary"]["extended"] == 1
    assert asm["jlc_summary"]["extended_feeder_fee_usd"] == pytest.approx(3.0)
    # $3 fee amortized over 10 boards.
    assert asm["line_items"]["feeder_fees_amortized"] == pytest.approx(0.3)
    # DNP part not placed: 4 populated parts per board.
    assert asm["parts_per_board"] == 4


def test_curve_decreases_with_volume(rollup):
    curve = rollup["curve"]
    vals = [curve[q] for q in [1, 10, 100, 1000]]
    assert all(v is not None for v in vals)
    assert all(x >= y - 1e-9 for x, y in zip(vals, vals[1:]))
    # Volume tier kicks in for R1 at 200+ pieces (qty 1000 × 1/board).
    assert rollup["components"]["curve"][1000] < \
        rollup["components"]["curve"][10]


def test_supply_resolver_moq_and_breaks():
    circuit = {"parts": [{"ref": "U2", "value": "XYZ", "mpn": "XYZ-123",
                          "footprint": "SOIC-8"}]}
    res = estimate_pcba_cost(
        _spec(4), circuit=circuit, board_backend="analytical",
        supply_resolver=_supply_resolver, quantities=[4])
    line = res["components"]["lines"][0]
    # Need 4, MOQ 10 → buy 10 at the qty-1 break price.
    assert line["buy_qty"] == 10
    assert line["unit_price"] == pytest.approx(0.5)
    # 10 × $0.5 spread over 4 boards.
    assert line["cost_per_board"] == pytest.approx(1.25)
    assert line["source"] == "digikey"


def test_display_only_taints_rollup():
    def mouser_resolver(query):
        return {"ok": True, "best": {
            "source": "mouser", "unit_price": 1.0, "currency": "USD",
            "price_breaks": [], "display_only": True}}

    circuit = {"parts": [{"ref": "U2", "value": "XYZ", "mpn": "XYZ-1",
                          "footprint": "SOIC-8"}]}
    res = estimate_pcba_cost(
        _spec(4), circuit=circuit, board_backend="analytical",
        supply_resolver=mouser_resolver, quantities=[4])
    assert res["display_only"] is True
    assert any("display-only" in w for w in res["warnings"])


def test_unpriced_lines_reported_not_guessed():
    res = estimate_pcba_cost(
        _spec(10), circuit=CIRCUIT, board_backend="analytical",
        quantities=[10])
    assert set(res["components"]["missing"]) == {"C21190", "C14663",
                                                 "C7950"}
    assert res["components"]["unit_cost"] == 0.0
    assert res["components"]["estimated"] is True
    assert any("no price source" in w for w in res["warnings"])
    # No jlc_lookup → feeder exposure unknown, flagged.
    assert any("feeder" in w for w in res["warnings"])


def test_assembly_can_be_disabled():
    res = estimate_pcba_cost(
        _spec(10), circuit=CIRCUIT, board_backend="analytical",
        assembly=False, jlc_lookup=_jlc_lookup, quantities=[10])
    assert res["assembly"]["enabled"] is False
    assert res["assembly"]["unit_cost"] == 0.0


def test_explicit_bom_lines_with_prices():
    bom = [
        {"mpn": "RES-1", "qty_per_board": 2, "unit_price": 0.01},
        {"mpn": "IC-1", "qty_per_board": 1,
         "price_breaks": [{"qty": 1, "unit_price": 2.0},
                          {"qty": 100, "unit_price": 1.0}]},
        {"ref": "R9", "mpn": "DNP-1", "qty_per_board": 1, "dnp": True},
    ]
    res = estimate_pcba_cost(
        _spec(100), bom=bom, board_backend="analytical", quantities=[100])
    by_key = {l["key"]: l for l in res["components"]["lines"]}
    assert by_key["RES-1"]["cost_per_board"] == pytest.approx(0.02)
    # 100 boards × 1 = 100 pcs → $1.00 break.
    assert by_key["IC-1"]["unit_price"] == pytest.approx(1.0)
    assert res["components"]["dnp_refs"] == ["R9"]


def test_input_validation():
    with pytest.raises(ValueError, match="exactly one"):
        estimate_pcba_cost(_spec(), circuit=CIRCUIT, bom=[])
    with pytest.raises(ValueError, match="exactly one"):
        estimate_pcba_cost(_spec())


def test_mcp_tool_wrapper():
    from kicad_mcp import server

    out = server.estimate_pcba_cost(
        quantity=10,
        spec={"board": {"layers": 2, "size_mm": [50, 40]},
              **CIRCUIT},
        board_backend="analytical",
        quantities=[10, 100],
    )
    assert out["ok"] is True
    assert out["total_unit_cost"] is not None
    assert out["components"]["dnp_refs"] == ["R9"]


def test_json_friendly(rollup):
    import json

    json.dumps(rollup)
