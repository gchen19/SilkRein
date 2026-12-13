"""Offline tests for the Mouser BOM sourcing rollup (display-only).

The resolver takes an injectable ``search_fn`` with the
``search_part_numbers(mpns, *, exact, customs_paid) -> (listings, meta)`` shape,
so these run with no API key / network using the real ``MouserPartListing``.
"""
from __future__ import annotations

from kicad_mcp.authoring.mouser_sourcing import (
    BomSourcingReport, price_bom_mouser,
)
from kicad_mcp.footprints.mouser import MouserPartListing


def _listing(mpn, *, manufacturer="ACME", breaks=None, stock=1000,
             status="Active", currency="USD", alternates=None):
    return MouserPartListing(
        mpn=mpn, mouser_pn=f"x-{mpn}", manufacturer=manufacturer,
        description=f"{mpn} desc",
        price_breaks=breaks if breaks is not None else [(1, 0.10), (100, 0.02)],
        quantity_available=stock, product_status=status, currency=currency,
        lead_time="70 Days", alternate_mpns=alternates or [],
    )


def _search(db):
    """Fake search_part_numbers: returns listings for known MPNs + a meta dict."""
    def fn(mpns, *, exact=True, customs_paid=False):
        out = [db[m] for m in mpns if m in db]
        return (out, {"calls": 1, "requested": len(list(mpns)), "returned": len(out)})
    return fn


def test_rollup_costs_at_build_quantity():
    db = {"C1MPN": _listing("C1MPN", breaks=[(1, 0.10), (100, 0.02), (1000, 0.012)])}
    rep = price_bom_mouser(
        [{"mpn": "C1MPN", "qty": 4, "ref": "C1"}],
        search_fn=_search(db), build_qty=10)
    line = rep.lines[0]
    assert line.total_qty == 40              # 4 * 10
    assert line.unit_price == 0.10           # 40 falls in the [1,100) tier
    assert line.extended_price == 4.0
    assert rep.total_cost == 4.0
    assert rep.ok is True


def test_rollup_flags_not_found_and_out_of_stock():
    db = {
        "OK": _listing("OK", stock=100000),
        "LOW": _listing("LOW", stock=3),
    }
    rep = price_bom_mouser(
        [{"mpn": "OK", "qty": 1}, {"mpn": "LOW", "qty": 10}, {"mpn": "GONE", "qty": 1}],
        search_fn=_search(db), build_qty=1)
    assert rep.not_found == ["GONE"]
    assert rep.out_of_stock == ["LOW"]       # stock 3 < needed 10
    assert rep.ok is False
    by = {l.mpn: l for l in rep.lines}
    assert by["GONE"].found is False
    assert by["LOW"].in_stock_sufficient is False


def test_rollup_dedupes_repeated_mpn_but_quotes_each_line():
    db = {"R": _listing("R", stock=100000)}
    calls = {"n": 0}

    def counting_fn(mpns, *, exact=True, customs_paid=False):
        calls["n"] += 1
        return ([db[m] for m in mpns if m in db],
                {"calls": 1, "requested": len(list(mpns))})

    rep = price_bom_mouser(
        [{"mpn": "R", "ref": "R1"}, {"mpn": "R", "ref": "R2"}],
        search_fn=counting_fn, build_qty=1)
    assert calls["n"] == 1                    # one lookup for the unique MPN
    assert len(rep.lines) == 2                # but both lines quoted
    assert all(l.found for l in rep.lines)


def test_rollup_picks_in_stock_cheapest_candidate():
    # Two variants of the same MPN: one OOS+cheap, one in-stock+pricier.
    db_listings = [
        _listing("M", stock=0, breaks=[(1, 0.01)]),
        _listing("M", stock=500, breaks=[(1, 0.05)]),
    ]

    def fn(mpns, *, exact=True, customs_paid=False):
        return (db_listings, {"calls": 1})

    rep = price_bom_mouser([{"mpn": "M", "qty": 1}], search_fn=fn, build_qty=1)
    assert rep.lines[0].stock == 500          # in-stock variant chosen
    assert rep.lines[0].unit_price == 0.05


def test_rollup_surfaces_lookup_error():
    def boom(mpns, *, exact=True, customs_paid=False):
        raise RuntimeError("network down")

    rep = price_bom_mouser([{"mpn": "X", "qty": 1}], search_fn=boom)
    assert any("network down" in e for e in rep.errors)
    assert rep.ok is False


def test_rollup_is_display_only_and_attributed():
    db = {"A": _listing("A")}
    rep = price_bom_mouser([{"mpn": "A"}], search_fn=_search(db))
    d = rep.to_dict()
    assert d["display_only"] is True          # ToS §4
    assert d["source"] == "mouser"
    assert "Mouser Electronics" in d["attribution"]  # §5
    assert d["lines"][0]["alternate_mpns"] == []


def test_rollup_carries_alternates():
    db = {"A": _listing("A", alternates=["A-REEL", "A-CUT"])}
    rep = price_bom_mouser([{"mpn": "A"}], search_fn=_search(db))
    assert rep.lines[0].alternate_mpns == ["A-REEL", "A-CUT"]


def test_empty_bom_is_ok_empty():
    rep = price_bom_mouser([], search_fn=_search({}))
    assert isinstance(rep, BomSourcingReport)
    assert rep.lines == []
    assert rep.total_cost is None
    assert rep.ok is True
