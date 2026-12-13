"""SupplyBackend search protocol + registry (issue SR-327).

The search fan-out (``find_parts_all``) iterates a registry instead of
hard-wiring digikey/mouser/lcsc. These tests pin the registry surface, the
built-in adapters' capabilities, ``list_supply_backends``, and the headline
acceptance criterion: a fake backend can join the fan-out with **zero edits to
supply.py**.
"""
from __future__ import annotations

import pytest

from kicad_mcp.footprints.supply import (
    find_parts_all,
    list_supply_backends,
)
from kicad_mcp.footprints.supply_backends import (
    SupplyBackend,
    SupplyCapabilities,
    SupplyQuery,
    get_supply_backend,
    register_supply_backend,
    registered_supply_backends,
)


# --- registry surface ------------------------------------------------------


def test_default_backends_registered():
    assert registered_supply_backends() == ["digikey", "lcsc", "mouser"]


def test_unknown_backend_raises_with_known_names():
    with pytest.raises(KeyError) as exc:
        get_supply_backend("nonesuch", lambda name: None)
    assert "digikey" in str(exc.value) and "nonesuch" in str(exc.value)


# --- built-in adapter capabilities ----------------------------------------


class _Stub:
    """Minimal underlying backend the adapters wrap (never called here)."""
    def available(self):
        return (False, "stub")


def _bf(name):
    return _Stub()


def test_digikey_capabilities():
    caps = get_supply_backend("digikey", _bf).capabilities()
    assert caps.keyword_search and caps.provides_cad
    assert not caps.display_only and not caps.resolve_only

def test_mouser_capabilities_display_only_with_attribution():
    caps = get_supply_backend("mouser", _bf).capabilities()
    assert caps.display_only and caps.attribution
    assert not caps.provides_cad

def test_lcsc_capabilities_resolve_only():
    caps = get_supply_backend("lcsc", _bf).capabilities()
    assert caps.resolve_only and not caps.keyword_search
    assert caps.provides_cad and caps.note


def test_builtins_satisfy_protocol():
    for name in registered_supply_backends():
        assert isinstance(get_supply_backend(name, _bf), SupplyBackend)


# --- list_supply_backends --------------------------------------------------


def test_list_supply_backends_shape():
    out = list_supply_backends(backend_factory=_bf)
    names = {b["name"] for b in out["backends"]}
    assert names == {"digikey", "mouser", "lcsc"}
    for b in out["backends"]:
        assert set(b) >= {"name", "available", "detail", "capabilities"}
        assert "keyword_search" in b["capabilities"]


# --- the headline: a fake joins the fan-out with zero supply.py edits ------


class FakeVendorBackend:
    """A self-contained SupplyBackend (ignores the underlying factory) — the
    shape a SR-328 plugin ships."""
    name = "fakevendor"

    def available(self):
        return (True, "ok")

    def capabilities(self):
        return SupplyCapabilities(keyword_search=True, parametric=True)

    def search(self, q: SupplyQuery):
        return ([{
            "mpn": "FV-1000", "manufacturer": "FakeVendor",
            "description": q.query, "unit_price": 1.23, "currency": "USD",
            "price_breaks": [], "quantity_available": 42,
            "minimum_order_quantity": 1, "product_status": "Active",
            "datasheet_url": None, "product_url": None, "category": None,
            "rohs_status": None, "parameters": {}, "source": "fakevendor",
            "source_pn": "FV-1000", "display_only": False,
        }], {"returned": 1, "total": 1})


@pytest.fixture
def fake_vendor_registered():
    register_supply_backend("fakevendor", lambda bf: FakeVendorBackend())
    try:
        yield
    finally:
        # Registry is process-global; remove the fake so it can't leak.
        from kicad_mcp.footprints import supply_backends as _sb
        _sb._SUPPLY_FACTORIES.pop("fakevendor", None)


def test_fake_backend_joins_fan_out(fake_vendor_registered):
    res = find_parts_all("op amp", sources=["fakevendor"])
    assert res["count"] == 1
    cand = res["candidates"][0]
    assert cand["mpn"] == "FV-1000"
    assert cand["sources"] == ["fakevendor"]
    assert res["sources"]["fakevendor"] == {"searched": True,
                                            "returned": 1, "total": 1}
    # Not display-only: the fake declares no ToS restriction.
    assert "display_only" not in res


def test_fake_backend_parametric_capability_visible(fake_vendor_registered):
    out = list_supply_backends(backend_factory=lambda n: None)
    fake = next(b for b in out["backends"] if b["name"] == "fakevendor")
    assert fake["available"] is True
    assert fake["capabilities"]["parametric"] is True
