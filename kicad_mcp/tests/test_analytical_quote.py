"""Issue SR-260: FabQuoteBackend protocol + analytical local cost model.

Gates are *relative*, not to-the-cent: the model's contract is monotonicity
(more process ⇒ more money, more volume ⇒ cheaper units) and
order-of-magnitude agreement with the one clean published anchor (OSHPark's
flat per-area rate). No network anywhere in this file.
"""
from __future__ import annotations

import pytest

from kicad_mcp.quoting import (
    AnalyticalQuoteBackend,
    FabQuote,
    FabQuoteBackend,
    QuoteSpec,
)


def _spec(**kw) -> QuoteSpec:
    base = dict(quantity=10, board_width_mm=50.0, board_height_mm=40.0,
                area_mm2=2000.0, layers=2, surface_finish="HASL")
    base.update(kw)
    return QuoteSpec(**base)


@pytest.fixture(scope="module")
def backend() -> AnalyticalQuoteBackend:
    return AnalyticalQuoteBackend()


def test_protocol_conformance(backend):
    assert isinstance(backend, FabQuoteBackend)
    ok, reason = backend.available()
    assert ok is True
    assert reason


def test_quote_shape(backend):
    q = backend.quote(_spec())
    assert isinstance(q, FabQuote)
    assert q.backend == "analytical"
    assert q.currency == "USD"
    assert q.qty == 10
    assert q.unit_price > 0
    assert q.total_price == pytest.approx(q.unit_price * q.qty, abs=0.01)
    assert q.display_only is False
    assert any("estimate" in w for w in q.warnings)
    assert q.lead_time_days >= 2
    # Breaks are sorted by qty and unit price is non-increasing with volume.
    qtys = [b["qty"] for b in q.price_breaks]
    prices = [b["unit_price"] for b in q.price_breaks]
    assert qtys == sorted(qtys)
    assert all(a >= b - 1e-9 for a, b in zip(prices, prices[1:]))


def test_line_items_reconstruct_unit_price(backend):
    q = backend.quote(_spec(surface_finish="ENIG", controlled_impedance=True))
    per_unit = {k: v for k, v in q.line_items.items()
                if not k.endswith("_per_order")}
    assert sum(per_unit.values()) == pytest.approx(q.unit_price, abs=0.01)


def test_more_layers_cost_more(backend):
    prices = [backend.quote(_spec(layers=n)).unit_price
              for n in (2, 4, 6, 8, 12)]
    assert all(a < b for a, b in zip(prices, prices[1:]))


def test_larger_area_costs_more(backend):
    small = backend.quote(_spec(quantity=100))
    big = backend.quote(_spec(quantity=100, board_width_mm=100.0,
                              board_height_mm=100.0, area_mm2=10000.0))
    assert big.unit_price > small.unit_price


def test_higher_qty_lowers_unit_price(backend):
    prices = [backend.quote(_spec(quantity=n)).unit_price
              for n in (1, 5, 25, 100, 1000)]
    assert all(a >= b - 1e-9 for a, b in zip(prices, prices[1:]))
    # And strictly cheaper from 1 → 100 (setup amortization must bite).
    assert prices[0] > prices[3]


def test_process_upgrades_cost_more(backend):
    base = backend.quote(_spec()).unit_price
    assert backend.quote(_spec(surface_finish="ENIG")).unit_price > base
    assert backend.quote(_spec(has_microvia=True)).unit_price > base
    assert backend.quote(_spec(controlled_impedance=True)).unit_price > base
    assert backend.quote(_spec(outer_copper_oz=2.0)).unit_price > base
    assert backend.quote(_spec(thickness_mm=2.4)).unit_price > base
    assert backend.quote(_spec(thickness_mm=0.4)).unit_price > base
    assert backend.quote(_spec(min_track_mm=0.09)).unit_price > base
    # OSP prices at the HASL baseline.
    assert backend.quote(_spec(surface_finish="OSP")).unit_price \
        == pytest.approx(base)


def test_enig_beats_hasl_at_every_break(backend):
    hasl = backend.quote(_spec(surface_finish="HASL"))
    enig = backend.quote(_spec(surface_finish="ENIG"))
    for bh, be in zip(hasl.price_breaks, enig.price_breaks):
        assert be["unit_price"] > bh["unit_price"] - 1e-9


def test_oshpark_anchor_order_of_magnitude(backend):
    # OSHPark 2-layer: $5.00/in² including 3 copies → $1.667/in² per board.
    # 1 in² = 645.16 mm². The analytical model must land within 3× either way.
    spec = _spec(quantity=3, board_width_mm=25.4, board_height_mm=25.4,
                 area_mm2=645.16)
    unit = backend.quote(spec).unit_price
    oshpark_unit = 5.00 / 3
    assert oshpark_unit / 3 < unit < oshpark_unit * 3

    # 4-layer: $10/in² incl 3 copies → $3.333/board.
    spec4 = _spec(quantity=3, board_width_mm=25.4, board_height_mm=25.4,
                  area_mm2=645.16, layers=4)
    unit4 = backend.quote(spec4).unit_price
    assert 10.0 / 3 / 3 < unit4 < 10.0 / 3 * 3


def test_min_order_floor(backend):
    # A tiny cheap board can't undercut the minimum order value.
    q = backend.quote(_spec(quantity=1, board_width_mm=5.0,
                            board_height_mm=5.0, area_mm2=25.0))
    assert q.total_price >= 5.0 - 1e-9

    # With the setup fee zeroed out the clamp itself must engage (the
    # standard 2-layer setup already exceeds the floor, so it never binds
    # on the stock model).
    free_setup = AnalyticalQuoteBackend(model={"setup_usd": {2: 0.0}})
    q2 = free_setup.quote(_spec(quantity=1, board_width_mm=5.0,
                                board_height_mm=5.0, area_mm2=25.0))
    assert q2.total_price == pytest.approx(5.0, abs=0.01)
    assert "min_order_clamp" in q2.line_items


def test_spec_warnings_carried_into_quote(backend):
    spec = _spec()
    spec.warnings.append("upstream extraction note")
    q = backend.quote(spec)
    assert "upstream extraction note" in q.warnings


def test_coefficient_override_seam():
    custom = AnalyticalQuoteBackend(model={"min_order_usd": 50.0})
    q = custom.quote(_spec(quantity=1))
    assert q.total_price >= 50.0 - 1e-9


def test_quote_to_dict_json_friendly(backend):
    import json

    json.dumps(backend.quote(_spec()).to_dict())
