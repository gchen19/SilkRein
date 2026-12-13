"""Search-side backend protocol + registry for cross-vendor part search.

The CAD-*fetch* side is already pluggable — a ``FootprintBackend`` protocol
(``backends.py``) plus a name→factory registry (``registry.py``). Part
*search* — the ``find_parts_all`` fan-out — had its distributors hard-wired.
This module gives search the same seam: a ``SupplyBackend`` protocol and a
name→factory registry, so a new distributor, silicon vendor, or third-party
plugin (issue SR-328) can join the fan-out without editing ``supply.py``.

**Shape note.** The *search* path yields ``triage_parts``-consumable candidate
dicts (``mpn`` / ``quantity_available`` / ``parameters`` …) — what
``find_parts_all`` merges and ranks. That is distinct from the ``SupplyOffer``
the *resolve* path (``resolve_supply``) uses. Both are "normalized"; they
serve different callers. The parametric-filter work (SR-329) builds on the
candidate shape.

**Factory contract.** A registered factory takes the underlying
footprint-backend *resolver* (``backend_factory``: name→backend, defaulting to
the footprint registry's ``get_backend``) and returns a ready
``SupplyBackend``. The built-in adapters use it to reuse ``DigiKeyBackend`` /
``MouserBackend`` / ``LCSCBackend`` (and to let tests inject fakes); a
self-contained plugin backend simply ignores the argument.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, runtime_checkable


@dataclass
class SupplyQuery:
    """Normalized part-search input.

    ``in_stock_only`` is carried for backends that can filter server-side; the
    built-in adapters ignore it and ``find_parts_all`` applies the filter
    post-merge (unchanged behaviour).

    ``filters`` / ``part_class`` (SR-329): a parametric backend (one whose
    ``capabilities().parametric`` is True) may honor ``filters`` server-side —
    each is a ``triage.Constraint`` and ``part_class`` names the triage class
    whose canonical fields they target. Backends that can't push them down
    simply ignore both; ``find_parts_all`` then applies the same constraints
    client-side via ``triage`` after the merge. ``filters`` is opaque here
    (typed as a plain list) so this module needs no triage import.
    """
    query: str
    limit: int = 10
    manufacturer: Optional[str] = None
    in_stock_only: bool = False
    filters: Optional[list] = None
    part_class: Optional[str] = None


@dataclass
class SupplyCapabilities:
    """What a search backend can do — surfaced by ``list_supply_backends`` and
    consulted by the fan-out (ToS / attribution)."""
    keyword_search: bool = True     # honors free-text keyword search
    parametric: bool = False        # honors server-side parametric filters (SR-329)
    resolve_only: bool = False      # only resolves to a single best PN (LCSC)
    display_only: bool = False      # ToS: results must not be persisted (Mouser)
    provides_cad: bool = False      # the same vendor can also fetch a footprint
    attribution: Optional[str] = None   # required attribution string, if any
    note: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "keyword_search": self.keyword_search,
            "parametric": self.parametric,
            "resolve_only": self.resolve_only,
            "display_only": self.display_only,
            "provides_cad": self.provides_cad,
            **({"attribution": self.attribution} if self.attribution else {}),
            **({"note": self.note} if self.note else {}),
        }


BackendFactory = Callable[[str], Any]


@runtime_checkable
class SupplyBackend(Protocol):
    """A cross-vendor part-search backend.

    ``search`` returns ``(candidates, meta)`` where each candidate is a
    ``triage_parts``-shaped dict and ``meta`` carries per-source diagnostics
    (``returned``, ``total``, ``error`` …). Implementations must not raise on a
    network/parse error — surface it in ``meta`` (the fan-out also guards).
    """
    name: str

    def available(self) -> tuple[bool, str]:
        ...

    def capabilities(self) -> SupplyCapabilities:
        ...

    def search(self, query: SupplyQuery) -> tuple[list[dict], dict]:
        ...


# --- registry (mirrors footprints/registry.py) -----------------------------

SupplyFactory = Callable[[BackendFactory], "SupplyBackend"]

_SUPPLY_FACTORIES: dict[str, SupplyFactory] = {}


def register_supply_backend(name: str, factory: SupplyFactory) -> None:
    """Register ``factory`` (``backend_factory -> SupplyBackend``) under
    ``name`` (lower-cased). Re-registering overwrites — lets a test inject a
    fake over a built-in without monkeypatching the module dict."""
    _SUPPLY_FACTORIES[name.lower().strip()] = factory


def registered_supply_backends() -> list[str]:
    """Sorted list of registered supply-backend names."""
    return sorted(_SUPPLY_FACTORIES)


def get_supply_backend(
    name: str, backend_factory: BackendFactory,
) -> "SupplyBackend":
    """Construct the supply backend registered under ``name``.

    Raises :class:`KeyError` with the known names when ``name`` isn't
    registered — a clear diagnostic beats a bare KeyError.
    """
    key = name.lower().strip()
    try:
        factory = _SUPPLY_FACTORIES[key]
    except KeyError:
        known = ", ".join(registered_supply_backends()) or "(none registered)"
        raise KeyError(
            f"unknown supply backend {name!r}; registered: {known}"
        ) from None
    return factory(backend_factory)
