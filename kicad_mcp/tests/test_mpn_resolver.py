"""Offline tests for Phase 11c MPN resolution.

Uses the REAL PartListing dataclass + the REAL search_parts return shape
(``(listings, meta)`` tuple) via a fake search function, so the resolver is
validated against the actual DigiKey backend contract — no API/network.
"""
from kicad_mcp.authoring.mpn_resolver import resolve_circuit_mpns
from kicad_mcp.footprints.digikey import PartListing


def _listing(mpn, *, manufacturer="ACME", unit_price=0.10, qty=1000,
             status="Active", package="0402"):
    return PartListing(
        mpn=mpn, digikey_pn=f"{mpn}-ND", manufacturer=manufacturer,
        description=f"{mpn} desc", unit_price=unit_price, currency="USD",
        quantity_available=qty, product_status=status,
        datasheet_url="http://ds",
        parameters={"Package / Case": package} if package else {},
    )


def _search_returning(listings):
    """Fake search_fn with the real (listings, meta) tuple shape."""
    def fn(keywords=None, *, limit=10, manufacturer=None):
        return (list(listings), {"total": len(listings), "returned": len(listings)})
    return fn


def _circuit():
    return {
        "part_number": "TPS62840",
        "parts": [
            {"ref": "U1", "type": "TPS62840", "value": "TPS62840", "role": "regulator"},
            {"ref": "C1", "type": "capacitor", "value": "10uF"},
            {"ref": "R1", "type": "resistor", "value": "100k"},   # design-dependent
        ],
        "design_dependent_values": ["R1"],
    }


def test_resolves_ic_and_passive_skips_design_dependent():
    def fake(keywords=None, *, limit=10, manufacturer=None):
        return ([_listing(f"{keywords}-PART")], {})

    annotated, rep = resolve_circuit_mpns(_circuit(), search_fn=fake)
    by_ref = {p["ref"]: p for p in annotated["parts"]}
    assert by_ref["U1"]["mpn"].startswith("TPS62840")
    assert by_ref["C1"]["mpn"].endswith("-PART")
    assert "mpn" not in by_ref["R1"]                       # design-dependent
    assert "R1" in rep.skipped_design_dependent
    assert rep.to_dict()["resolved_count"] == 2


def test_picks_in_stock_active_cheapest_deterministically():
    cands = [
        _listing("A", qty=0, unit_price=0.01, status="Active"),       # out of stock
        _listing("B", qty=500, unit_price=0.05, status="Obsolete"),   # obsolete
        _listing("C", qty=500, unit_price=0.08, status="Active"),     # good, pricier
        _listing("D", qty=500, unit_price=0.04, status="Active"),     # BEST
    ]
    one = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}]}
    a1, _ = resolve_circuit_mpns(one, search_fn=_search_returning(cands))
    a2, _ = resolve_circuit_mpns(one, search_fn=_search_returning(list(reversed(cands))))
    assert a1["parts"][0]["mpn"] == "D"
    assert a2["parts"][0]["mpn"] == "D"                    # order-independent


def test_manufacturer_preference_breaks_ties():
    cands = [
        _listing("X", manufacturer="No-Name Co", qty=100, unit_price=0.10),
        _listing("Y", manufacturer="Murata", qty=100, unit_price=0.10),
    ]
    one = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}]}
    annotated, _ = resolve_circuit_mpns(one, search_fn=_search_returning(cands))
    assert annotated["parts"][0]["mpn"] == "Y"            # Murata preferred


def test_package_pulled_from_parameters():
    cands = [_listing("P", package="0603")]
    one = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}]}
    annotated, rep = resolve_circuit_mpns(one, search_fn=_search_returning(cands))
    assert annotated["parts"][0]["package"] == "0603"
    assert rep.resolved[0].package == "0603"


def test_search_miss_left_generic_and_reported():
    one = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}]}
    annotated, rep = resolve_circuit_mpns(one, search_fn=_search_returning([]))
    assert "mpn" not in annotated["parts"][0]
    assert not rep.ok
    assert rep.unresolved[0]["ref"] == "C1"


def test_backend_error_never_raises():
    def boom(keywords=None, *, limit=10, manufacturer=None):
        raise RuntimeError("network down")

    one = {"parts": [{"ref": "U1", "type": "TPS62840", "value": "TPS62840"}]}
    annotated, rep = resolve_circuit_mpns(one, search_fn=boom)
    assert "mpn" not in annotated["parts"][0]
    assert "search error" in rep.unresolved[0]["reason"]


def test_bare_list_return_also_accepted():
    """A search_fn returning a bare list (not a tuple) still works."""
    def fn(keywords=None, *, limit=10, manufacturer=None):
        return [_listing("Z")]

    one = {"parts": [{"ref": "C1", "type": "capacitor", "value": "1uF"}]}
    annotated, _ = resolve_circuit_mpns(one, search_fn=fn)
    assert annotated["parts"][0]["mpn"] == "Z"


def test_resolve_passives_false_does_ic_only():
    def fake(keywords=None, *, limit=10, manufacturer=None):
        return ([_listing(f"{keywords}-PART")], {})

    annotated, rep = resolve_circuit_mpns(
        _circuit(), search_fn=fake, resolve_passives=False)
    by_ref = {p["ref"]: p for p in annotated["parts"]}
    assert by_ref["U1"]["mpn"].endswith("-PART")          # IC resolved
    assert "mpn" not in by_ref["C1"]                      # passive skipped
    assert all(c.ref != "C1" for c in rep.resolved)


def test_total_unit_cost_summed():
    def fake(keywords=None, *, limit=10, manufacturer=None):
        return ([_listing("P", unit_price=0.25)], {})

    c = {"parts": [
        {"ref": "U1", "type": "IC", "value": "IC1"},
        {"ref": "C1", "type": "capacitor", "value": "1uF"},
    ]}
    _, rep = resolve_circuit_mpns(c, search_fn=fake)
    assert abs(rep.total_unit_cost - 0.50) < 1e-9


def test_passive_without_value_unresolved():
    c = {"parts": [{"ref": "C1", "type": "capacitor", "value": None}]}
    annotated, rep = resolve_circuit_mpns(c, search_fn=_search_returning([]))
    assert rep.unresolved[0]["reason"] == "passive has no value"
