"""Generic vendor-catalog search backend (issue SR-332).

The reference non-distributor SupplyBackend: a JSON/CSV catalog becomes a
first-class search source through the SR-327 registry, wired either in-tree or
as a SR-328 plugin. It is the first backend to declare ``parametric=True``.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.footprints.catalog_backend import CatalogFileBackend
from kicad_mcp.footprints.plugins import load_supply_plugins
from kicad_mcp.footprints.supply import find_parts_all, list_supply_backends
from kicad_mcp.footprints.supply_backends import registered_supply_backends
from kicad_mcp.footprints.triage import Constraint


_JSON_CATALOG = [
    {"mpn": "EXV-LDO-3V3", "manufacturer": "ExampleVendor",
     "description": "3.3V LDO regulator", "unit_price": 0.12,
     "quantity_available": 5000, "product_status": "Active",
     "parameters": {"Voltage - Output (Min/Fixed)": "3.3V",
                    "Package / Case": "SOT-23-5"}},
    {"mpn": "EXV-LDO-5V0", "manufacturer": "ExampleVendor",
     "description": "5.0V LDO regulator", "unit_price": 0.13,
     "quantity_available": 3000, "product_status": "Active",
     "parameters": {"Voltage - Output (Min/Fixed)": "5.0V",
                    "Package / Case": "SOT-23-5"}},
]


@pytest.fixture
def json_catalog(tmp_path):
    p = tmp_path / "vendor_catalog.json"
    p.write_text(json.dumps(_JSON_CATALOG))
    return str(p)


class _Q:
    """Duck-typed SupplyQuery (the SR-329 filters fields may not exist yet)."""
    def __init__(self, query="", limit=10, manufacturer=None,
                 filters=None, part_class=None):
        self.query = query
        self.limit = limit
        self.manufacturer = manufacturer
        self.filters = filters
        self.part_class = part_class


@pytest.fixture(autouse=True)
def _clean_registry():
    before = set(registered_supply_backends())
    yield
    from kicad_mcp.footprints import supply_backends as sb
    for name in list(sb._SUPPLY_FACTORIES):
        if name not in before:
            sb._SUPPLY_FACTORIES.pop(name, None)


# --- availability + capabilities -------------------------------------------


def test_unconfigured_is_unavailable():
    ok, why = CatalogFileBackend(None).available()
    assert not ok and "SILKROUTE_CATALOG_FILE" in why


def test_missing_file_is_unavailable(tmp_path):
    ok, why = CatalogFileBackend(str(tmp_path / "nope.json")).available()
    assert not ok and "not found" in why


def test_capabilities_are_parametric(json_catalog):
    caps = CatalogFileBackend(json_catalog).capabilities()
    assert caps.parametric and caps.keyword_search
    assert not caps.provides_cad


# --- JSON + CSV loading + keyword search -----------------------------------


def test_json_keyword_search(json_catalog):
    be = CatalogFileBackend(json_catalog)
    assert be.available()[0]
    cands, meta = be.search(_Q(query="3V3"))
    assert [c["mpn"] for c in cands] == ["EXV-LDO-3V3"]
    assert meta["total"] == 1 and cands[0]["source"] == "catalog"


def test_empty_query_returns_all(json_catalog):
    cands, _ = CatalogFileBackend(json_catalog).search(_Q(query=""))
    assert {c["mpn"] for c in cands} == {"EXV-LDO-3V3", "EXV-LDO-5V0"}


def test_csv_catalog_folds_unknown_columns_into_parameters(tmp_path):
    p = tmp_path / "cat.csv"
    p.write_text(
        "mpn,manufacturer,description,unit_price,"
        "Voltage - Output (Min/Fixed),Package / Case\n"
        "EXV-LDO-3V3,ExampleVendor,3.3V LDO,0.12,3.3V,SOT-23-5\n")
    cands, _ = CatalogFileBackend(str(p)).search(_Q(query="ldo"))
    assert len(cands) == 1
    row = cands[0]
    assert row["manufacturer"] == "ExampleVendor" and row["unit_price"] == 0.12
    assert row["parameters"]["Voltage - Output (Min/Fixed)"] == "3.3V"


# --- server-side parametric push-down (SR-329-ready) -------------------------


def test_parametric_push_down_filters_catalog(json_catalog):
    be = CatalogFileBackend(json_catalog)
    q = _Q(query="", part_class="ldo",
           filters=[Constraint("output_voltage", "<=", 3.5, "V")])
    cands, meta = be.search(q)
    assert [c["mpn"] for c in cands] == ["EXV-LDO-3V3"]   # 5.0V dropped
    assert meta["parametric_dropped"] == 1


# --- both wiring modes: registry + SR-328 plugin -----------------------------


def test_in_tree_registration_joins_fan_out(json_catalog):
    from kicad_mcp.footprints.supply_backends import register_supply_backend
    register_supply_backend("catalog", lambda bf: CatalogFileBackend(json_catalog))
    res = find_parts_all("ldo", sources=["catalog"])
    assert res["ok"]
    assert {c["mpn"] for c in res["candidates"]} == {"EXV-LDO-3V3", "EXV-LDO-5V0"}
    out = list_supply_backends(backend_factory=lambda n: None)
    cat = next(b for b in out["backends"] if b["name"] == "catalog")
    assert cat["available"] and cat["capabilities"]["parametric"] is True


def test_plugin_mode_via_entry_point(json_catalog):
    class _EP:
        name = "catalogvendor"
        def load(self):
            return lambda bf: CatalogFileBackend(json_catalog, name="catalogvendor")
    report = load_supply_plugins(force=True, entry_point_loader=lambda: [_EP()])
    assert report["loaded"] == ["catalogvendor"]
    res = find_parts_all("ldo", sources=["catalogvendor"])
    assert res["ok"] and res["count"] == 2


# --- ToS: a display_only catalog taints the merged result ------------------


def test_display_only_catalog_flags_result(json_catalog):
    from kicad_mcp.footprints.supply_backends import register_supply_backend
    register_supply_backend("catalog", lambda bf: CatalogFileBackend(
        json_catalog, display_only=True, attribution="ExampleVendor terms"))
    res = find_parts_all("ldo", sources=["catalog"])
    assert res.get("display_only") is True
    assert res.get("attribution") == "ExampleVendor terms"
