"""Example third-party SilkRoute vendor-search plugin.

Copy this directory to build a real vendor plugin (a distributor API, a
manufacturer catalog, or — the lowest bar — a CSV/JSON catalog a small vendor
exports). ``pip install -e .`` this package and set ``SILKROUTE_LOAD_PLUGINS=1``;
``examplevendor`` then appears in ``list_supply_backends`` and joins
``find_parts_all`` with **zero edits to SilkRoute**.

The contract (issue SR-327): implement ``name`` / ``available()`` /
``capabilities()`` / ``search(SupplyQuery)`` and expose a factory
``make_backend(backend_factory) -> SupplyBackend`` via the
``silkroute.supply_backends`` entry point (see ``pyproject.toml``).
"""
from __future__ import annotations

# A stand-in for a real catalog (API response, DB rows, or a parsed CSV). Each
# row is a triage_parts-shaped candidate dict so find_parts_all can merge/rank
# it alongside the distributors.
_CATALOG = [
    {
        "mpn": "EX-LDO-3V3", "manufacturer": "ExampleVendor",
        "description": "3.3V 500mA LDO regulator",
        "unit_price": 0.12, "currency": "USD",
        "price_breaks": [{"qty": 1, "unit_price": 0.12}],
        "quantity_available": 8000, "minimum_order_quantity": 1,
        "product_status": "Active", "datasheet_url": None,
        "product_url": "https://example.test/EX-LDO-3V3",
        "category": "PMIC", "rohs_status": "ROHS3",
        "parameters": {"Voltage - Output (Min/Fixed)": "3.3V",
                       "Current - Output": "500mA",
                       "Package / Case": "SOT-23-5"},
        "source": "examplevendor", "source_pn": "EX-LDO-3V3",
        "display_only": False,
    },
    {
        "mpn": "EX-BUCK-5A", "manufacturer": "ExampleVendor",
        "description": "5A synchronous buck converter",
        "unit_price": 0.85, "currency": "USD",
        "price_breaks": [{"qty": 1, "unit_price": 0.85}],
        "quantity_available": 1200, "minimum_order_quantity": 1,
        "product_status": "Active", "datasheet_url": None,
        "product_url": "https://example.test/EX-BUCK-5A",
        "category": "PMIC", "rohs_status": "ROHS3",
        "parameters": {"Current - Output": "5A", "Package / Case": "QFN-20"},
        "source": "examplevendor", "source_pn": "EX-BUCK-5A",
        "display_only": False,
    },
]


class ExampleVendorBackend:
    """A self-contained, offline demo backend over ``_CATALOG``."""

    name = "examplevendor"

    def available(self):
        return (True, "example catalog (offline demo)")

    def capabilities(self):
        # Imported lazily so the plugin carries no import-time coupling beyond
        # the SilkRoute it plugs into.
        from kicad_mcp.footprints.supply_backends import SupplyCapabilities
        return SupplyCapabilities(
            keyword_search=True, parametric=False, provides_cad=False,
            note="example plugin — offline demo catalog",
        )

    def search(self, query):
        q = (query.query or "").lower().strip()
        hits = [
            dict(row) for row in _CATALOG
            if not q or q in row["mpn"].lower()
            or q in row["description"].lower()
        ]
        hits = hits[: max(1, int(query.limit))]
        return hits, {"returned": len(hits), "total": len(hits)}


def make_backend(backend_factory):
    """Entry-point factory: ``(backend_factory) -> SupplyBackend``.

    Self-contained, so the underlying footprint-backend resolver
    (``backend_factory``) is ignored — a plugin only needs it when it wraps a
    SilkRoute footprint backend the way the built-in adapters do.
    """
    return ExampleVendorBackend()
