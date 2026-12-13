"""Issue SR-262 (OSHPark half): reproduce the published rate sheet exactly.

OSHPark's pricing is public and closed-form, so these tests assert to the
cent. No network anywhere.
"""
from __future__ import annotations

import pytest

from kicad_mcp.quoting import FabQuoteBackend, QuoteSpec
from kicad_mcp.quoting.oshpark import OshparkQuoteBackend

_IN2_MM2 = 25.4 * 25.4


def _spec(area_in2: float = 2.0, **kw) -> QuoteSpec:
    side = (area_in2 * _IN2_MM2) ** 0.5
    base = dict(quantity=3, board_width_mm=side, board_height_mm=side,
                area_mm2=area_in2 * _IN2_MM2, layers=2,
                surface_finish="ENIG", thickness_mm=1.6)
    base.update(kw)
    return QuoteSpec(**base)


@pytest.fixture(scope="module")
def backend() -> OshparkQuoteBackend:
    return OshparkQuoteBackend()


def test_protocol_and_availability(backend):
    assert isinstance(backend, FabQuoteBackend)
    ok, _ = backend.available()
    assert ok is True


def test_published_2layer_price(backend):
    # Docs example: 2 in² 2-layer = $10 for three copies.
    q = backend.quote(_spec(area_in2=2.0))
    assert q.total_price == pytest.approx(10.00, abs=0.01)
    assert q.unit_price == pytest.approx(10.00 / 3, abs=0.01)
    assert q.meta["service"] == "2layer_prototype"
    assert q.display_only is False


def test_published_4layer_price(backend):
    # Docs example: 2 in² 4-layer = $20 for three copies.
    q = backend.quote(_spec(area_in2=2.0, layers=4))
    assert q.total_price == pytest.approx(20.00, abs=0.01)
    assert q.meta["service"] == "4layer_prototype"


def test_published_6layer_price(backend):
    # Docs example: 2 in² 6-layer = $30 for three copies.
    q = backend.quote(_spec(area_in2=2.0, layers=6))
    assert q.total_price == pytest.approx(30.00, abs=0.01)


def test_sets_of_three_rounding(backend):
    # qty 4 → two sets (6 boards) charged; warning says so.
    q = backend.quote(_spec(area_in2=1.0, quantity=4))
    assert q.total_price == pytest.approx(10.00, abs=0.01)
    assert q.meta["boards_charged"] == 6
    assert any("multiples of" in w for w in q.warnings)


def test_medium_run_wins_at_volume(backend):
    # 100 boards × 2 in² 2-layer: prototype = 34 sets × $10 = $340;
    # medium run = 100 × 2 × $1 = $200 (≥100 in², multiple of 10) → wins.
    q = backend.quote(_spec(area_in2=2.0, quantity=100))
    assert q.meta["service"] == "2layer_medium_run"
    assert q.total_price == pytest.approx(200.00, abs=0.01)

    # Same volume on 4-layer: qty rounds to 102 (multiple of 3) →
    # 102 × 2 in² × $2 = $408, vs 34 prototype sets × $20 = $680.
    q4 = backend.quote(_spec(area_in2=2.0, quantity=100, layers=4))
    assert q4.meta["service"] == "4layer_medium_run"
    assert q4.meta["boards_charged"] == 102
    assert q4.total_price == pytest.approx(408.00, abs=0.01)


def test_medium_run_needs_min_area(backend):
    # 10 boards × 2 in² = 20 in² < 100 in² floor → prototype still wins.
    q = backend.quote(_spec(area_in2=2.0, quantity=10))
    assert q.meta["service"] == "2layer_prototype"


def test_pinned_service():
    swift = OshparkQuoteBackend(service="2layer_super_swift")
    q = swift.quote(_spec(area_in2=2.0))
    assert q.total_price == pytest.approx(20.00, abs=0.01)
    assert q.lead_time_days == 5

    with pytest.raises(ValueError, match="unknown OSHPark service"):
        OshparkQuoteBackend(service="9layer_warp_drive")
    with pytest.raises(ValueError, match="2-layer"):
        swift.quote(_spec(area_in2=2.0, layers=4))


def test_unsupported_specs_raise(backend):
    with pytest.raises(ValueError, match="2/4/6-layer"):
        backend.quote(_spec(layers=8))
    with pytest.raises(ValueError, match="microvia"):
        backend.quote(_spec(has_microvia=True))


def test_capability_mismatch_warnings(backend):
    q = backend.quote(_spec(thickness_mm=0.8, outer_copper_oz=2.0,
                            controlled_impedance=True,
                            solder_mask_color="black"))
    joined = " ".join(q.warnings)
    assert "0.8" in joined                 # thickness fixed at 1.6
    assert "2oz" in joined.replace(" oz", "oz")   # heavy-copper pointer
    assert "impedance" in joined
    assert "purple" in joined


def test_price_breaks_monotone_per_unit(backend):
    q = backend.quote(_spec(area_in2=2.0))
    prices = [b["unit_price"] for b in q.price_breaks]
    assert all(a >= b - 1e-9 for a, b in zip(prices, prices[1:]))
