"""Does a test module leave the footprint tables as it found them? (#621)

``FOOTPRINT_CATALOG`` and ``DEFAULT_SYMBOL_FOR_FOOTPRINT`` are process-global, so
an entry a module leaves behind is seen by every module after it on the same
worker: on #545 a vendor land left in the catalog moved another file's corpus
hash and cost a red run. The ``_footprint_tables_guard`` fixture in
``tests/conftest.py`` takes a :func:`snapshot` before each module's first
fixture and calls :func:`check` after its last.

KiCad library footprints are the one exception. The emitter caches them on first
use (see the comment at ``FOOTPRINT_CATALOG``), collecting this suite already
caches about a hundred, and a module may add, refresh or drop one.
"""
from __future__ import annotations

import copy
import json
import os
from typing import NamedTuple

import pytest

#: Path of a file to append one JSON line per module that changed a table,
#: library footprints included, instead of failing it: how to measure a suite.
LOG_ENV = "SILKROUTE_CATALOG_GUARD_LOG"


class Tables(NamedTuple):
    catalog: dict[str, dict]
    symbols: dict[str, str]


def _live() -> Tables:
    from silkroute.parts.authoring.pcb.footprint_registry import (
        DEFAULT_SYMBOL_FOR_FOOTPRINT,
        FOOTPRINT_CATALOG,
    )
    return Tables(FOOTPRINT_CATALOG, DEFAULT_SYMBOL_FOR_FOOTPRINT)


def _is_library(entry: object) -> bool:
    from silkroute.parts.authoring.library_footprint import _FromFile
    return isinstance(entry, _FromFile)


def snapshot() -> Tables:
    """Both tables. A built-in or registered entry is copied deep, so that a test
    that edits one in place is seen; a library entry is kept as it is."""
    live = _live()
    return Tables({k: e if _is_library(e) else copy.deepcopy(e)
                   for k, e in live.catalog.items()}, dict(live.symbols))


def changes(before: Tables) -> dict[str, list[str]]:
    """The keys that differ now: ``catalog`` and ``symbols`` are a test's own
    doing, ``library`` is the emitter's cache."""
    live = _live()
    out: dict[str, list[str]] = {"catalog": [], "symbols": [], "library": []}
    for key in sorted({*live.catalog, *before.catalog}):
        sides = [t[key] for t in (live.catalog, before.catalog) if key in t]
        if len(sides) == 2 and sides[0] == sides[1]:
            continue
        out["library" if all(map(_is_library, sides)) else "catalog"].append(key)
    out["symbols"] = sorted(k for k in {*live.symbols, *before.symbols}
                            if live.symbols.get(k) != before.symbols.get(k))
    return {kind: keys for kind, keys in out.items() if keys}


def _put_back(table: dict, saved: dict, keys: list[str]) -> None:
    for key in keys:
        if key in saved:
            table[key] = saved[key]
        else:
            table.pop(key, None)


def check(module: str, before: Tables) -> None:
    """Fail when ``module`` changed a table, and undo the change so that the red
    names this module and not the next one to trip over it."""
    found = changes(before)
    live = _live()
    _put_back(live.catalog, before.catalog, found.get("catalog", []))
    _put_back(live.symbols, before.symbols, found.get("symbols", []))
    log = os.environ.get(LOG_ENV)
    if log and found:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"module": module, **found}) + "\n")
        return
    leaks = {kind: keys for kind, keys in found.items() if kind != "library"}
    if leaks:
        pytest.fail(
            f"{module} left the process-global footprint tables changed: {leaks}. "
            "Every later module on this worker sees that. Restore them with "
            "tests.conftest.seeded_footprints, or monkeypatch.setitem.",
            pytrace=False)
