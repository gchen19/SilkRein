"""Generic vendor-catalog search backend (SR-332).

The lowest-bar way to add a vendor: point SilkRoute at a catalog the vendor
exports (JSON list-of-parts or a CSV) and it becomes a first-class part-search
source. This is the reference non-distributor ``SupplyBackend`` — it proves the
SR-327 registry + SR-328 plugin seam end-to-end against something other than the
three built-in distributors.

Two wiring modes (both demonstrated in tests):
  * **in-tree** — set ``SILKROUTE_CATALOG_FILE`` and ``supply.py`` registers a
    ``catalog`` backend at import (env-gated, so the default registry is
    unchanged when unconfigured);
  * **plugin** — ship a SR-328 entry point whose factory returns a
    ``CatalogFileBackend(path)``.

Unlike the distributor adapters it declares ``parametric=True``: it can honor a
``SupplyQuery``'s typed ``filters`` (SR-329) against the catalog's parametrics
authoritatively, so ``find_parts_all`` marks its source ``filtered: "server"``.
Filter reading is defensive (``getattr``) so the backend works whether or not
the SR-329 ``SupplyQuery`` fields are present.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Optional

# Top-level candidate keys pulled directly from a CSV column; every other
# column folds into ``parameters`` (the triage-consumable ParameterText map).
_CSV_TOP_LEVEL = {
    "mpn", "manufacturer", "description", "unit_price", "currency",
    "quantity_available", "minimum_order_quantity", "product_status",
    "datasheet_url", "product_url", "category", "rohs_status", "source_pn",
}
_CSV_NUMERIC = {"unit_price", "quantity_available", "minimum_order_quantity"}


def _coerce_num(v: str) -> Any:
    v = (v or "").strip()
    if not v:
        return None
    try:
        return int(v) if v.isdigit() else float(v)
    except ValueError:
        return v


def _load_catalog(path: Path, source: str) -> list[dict]:
    """Load a JSON (list of candidate dicts) or CSV catalog into normalized
    candidate dicts tagged with ``source``. Rows without an ``mpn`` are dropped.
    """
    suffix = path.suffix.lower()
    rows: list[dict] = []
    if suffix == ".json":
        data = json.loads(path.read_text())
        if isinstance(data, dict):
            data = data.get("parts") or data.get("catalog") or []
        for r in data:
            if isinstance(r, dict) and r.get("mpn"):
                rows.append(dict(r))
    elif suffix == ".csv":
        with path.open(newline="") as fh:
            for raw in csv.DictReader(fh):
                mpn = (raw.get("mpn") or raw.get("MPN") or "").strip()
                if not mpn:
                    continue
                params: dict = {}
                rec: dict = {"mpn": mpn}
                for k, v in raw.items():
                    if k is None or k.strip().lower() == "mpn":
                        continue
                    key = k.strip()
                    if key in _CSV_TOP_LEVEL:
                        rec[key] = _coerce_num(v) if key in _CSV_NUMERIC else v
                    else:
                        params[key] = v
                rec["parameters"] = params
                rows.append(rec)
    else:
        raise ValueError(f"unsupported catalog format {suffix!r} "
                         f"(expected .json or .csv)")
    for r in rows:
        r.setdefault("parameters", {})
        r["source"] = source
        r.setdefault("source_pn", r.get("mpn"))
        r.setdefault("display_only", False)
    return rows


def _apply_catalog_filters(
    rows: list[dict], part_class: str, filters: list,
) -> tuple[list[dict], int]:
    """Drop catalog rows that FAIL any constraint, using triage's field
    extraction + checks. Returns ``(kept, dropped)``."""
    from silkroute.parts.footprints import triage
    cons = [f if isinstance(f, triage.Constraint) else triage.Constraint.from_dict(f)
            for f in filters]
    req = triage.PartRequirement(part_class=part_class, constraints=cons)
    kept: list[dict] = []
    dropped = 0
    for r in rows:
        if triage.evaluate_candidate(req, r).status == "fails":
            dropped += 1
            continue
        kept.append(r)
    return kept, dropped


class CatalogFileBackend:
    """A ``SupplyBackend`` over a vendor-exported catalog file."""

    def __init__(self, path: Optional[str], *, name: str = "catalog",
                 display_only: bool = False, attribution: Optional[str] = None):
        self.name = name
        self._path = Path(path) if path else None
        self._display_only = display_only
        self._attribution = attribution
        self._cache: Optional[list[dict]] = None

    def available(self) -> tuple[bool, str]:
        if self._path is None:
            return (False, "set SILKROUTE_CATALOG_FILE to a .json/.csv catalog path")
        if not self._path.exists():
            return (False, f"catalog file not found: {self._path}")
        return (True, f"catalog {self._path.name}")

    def capabilities(self):
        from silkroute.parts.footprints.supply_backends import SupplyCapabilities
        return SupplyCapabilities(
            keyword_search=True, parametric=True, provides_cad=False,
            display_only=self._display_only, attribution=self._attribution,
            note="vendor catalog file — keyword + server-side parametric filter",
        )

    def _rows(self) -> list[dict]:
        if self._cache is None:
            self._cache = _load_catalog(self._path, self.name)
        return self._cache

    def search(self, query) -> tuple[list[dict], dict]:
        rows = self._rows()
        q = (getattr(query, "query", "") or "").lower().strip()
        if q:
            rows = [r for r in rows
                    if q in (r.get("mpn") or "").lower()
                    or q in (r.get("description") or "").lower()]
        meta: dict = {}
        # Server-side parametric push-down (SR-329) — defensive so it also works
        # on a SupplyQuery that predates the filters fields.
        filters = getattr(query, "filters", None)
        part_class = getattr(query, "part_class", None)
        if filters and part_class:
            rows, dropped = _apply_catalog_filters(rows, part_class, filters)
            meta["parametric_dropped"] = dropped
        limit = max(1, int(getattr(query, "limit", 10) or 10))
        total = len(rows)
        out = [dict(r) for r in rows[:limit]]
        meta["returned"] = len(out)
        meta["total"] = total
        return out, meta
