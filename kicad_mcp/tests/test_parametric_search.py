"""Parametric filters over cross-vendor search (issue SR-329).

``find_parts_all(query, filters=[...], part_class=...)`` narrows keyword
candidates parametrically. A backend that can push filters down does so
(``filtered: "server"``); everyone else is filtered client-side via triage
(``filtered: "client"``). Default (no filters) is byte-identical.

Exercised with the existing ``ldo`` class (the wireless classes land in SR-331).
"""
from __future__ import annotations

import pytest

from kicad_mcp.footprints.supply import find_parts_all
from kicad_mcp.footprints.supply_backends import (
    SupplyCapabilities,
    SupplyQuery,
    register_supply_backend,
)


def _ldo_candidate(mpn, vout, *, pkg="SOT-23-5"):
    return {
        "mpn": mpn, "manufacturer": "TI", "description": "LDO",
        "unit_price": 0.30, "currency": "USD", "price_breaks": [],
        "quantity_available": 1000, "minimum_order_quantity": 1,
        "product_status": "Active", "datasheet_url": None, "product_url": None,
        "category": "PMIC", "rohs_status": "ROHS3",
        "parameters": {"Voltage - Output (Min/Fixed)": vout,
                       "Package / Case": pkg},
        "source": "fakevendor", "source_pn": mpn, "display_only": False,
    }


class _FakeLDOBackend:
    """Non-parametric keyword backend (ignores SupplyQuery.filters)."""
    name = "fakevendor"
    parametric = False

    def __init__(self):
        self.last_query = None

    def available(self):
        return (True, "ok")

    def capabilities(self):
        return SupplyCapabilities(keyword_search=True, parametric=self.parametric)

    def search(self, q: SupplyQuery):
        self.last_query = q
        cands = [_ldo_candidate("LDO-3V3", "3.3V"),
                 _ldo_candidate("LDO-5V0", "5.0V")]
        if self.parametric:
            # A parametric backend applies the filters server-side; simulate by
            # keeping only the 3.3V part when an output_voltage ceiling is set.
            cands = [c for c in cands
                     if c["mpn"] == "LDO-3V3"] or cands
        return cands, {"returned": len(cands), "total": len(cands)}


@pytest.fixture
def fake(monkeypatch):
    be = _FakeLDOBackend()
    register_supply_backend("fakevendor", lambda bf: be)
    try:
        yield be
    finally:
        from kicad_mcp.footprints import supply_backends as _sb
        _sb._SUPPLY_FACTORIES.pop("fakevendor", None)


_VOUT_LE_3V5 = [{"field": "output_voltage", "op": "<=", "value": 3.5, "unit": "V"}]


# --- validation ------------------------------------------------------------


def test_filters_without_part_class_is_error(fake):
    res = find_parts_all("ldo", sources=["fakevendor"], filters=_VOUT_LE_3V5)
    assert res["ok"] is False and "part_class" in res["error"]


def test_unknown_part_class_is_error(fake):
    res = find_parts_all("ldo", sources=["fakevendor"],
                         filters=_VOUT_LE_3V5, part_class="nonsuch")
    assert res["ok"] is False and "unknown part_class" in res["error"]


# --- client-side filtering -------------------------------------------------


def test_client_side_filter_drops_failing_candidate(fake):
    res = find_parts_all("ldo", sources=["fakevendor"],
                         filters=_VOUT_LE_3V5, part_class="ldo")
    assert res["ok"]
    mpns = {c["mpn"] for c in res["candidates"]}
    assert mpns == {"LDO-3V3"}                 # 5.0V dropped
    assert res["filters"]["dropped"] == 1
    assert res["filters"]["part_class"] == "ldo"
    kept = res["candidates"][0]
    assert kept["filter_status"] == "meets"
    assert any(ch["field"] == "output_voltage" for ch in kept["filter_checks"])
    assert res["sources"]["fakevendor"]["filtered"] == "client"
    # The non-parametric backend still *received* the filters (push-down ready).
    assert fake.last_query.filters and fake.last_query.part_class == "ldo"


def test_server_side_push_down_marks_source(fake):
    fake.parametric = True
    res = find_parts_all("ldo", sources=["fakevendor"],
                         filters=_VOUT_LE_3V5, part_class="ldo")
    assert res["ok"]
    assert res["sources"]["fakevendor"]["filtered"] == "server"
    assert {c["mpn"] for c in res["candidates"]} == {"LDO-3V3"}


# --- byte-identical default ------------------------------------------------


def test_no_filters_is_unchanged(fake):
    res = find_parts_all("ldo", sources=["fakevendor"])
    assert "filters" not in res
    assert all("filter_status" not in c for c in res["candidates"])
    assert "filtered" not in res["sources"]["fakevendor"]
    assert {c["mpn"] for c in res["candidates"]} == {"LDO-3V3", "LDO-5V0"}
