"""Record/replay cassettes for the distributor supply backends (SR-463 P2).

The DigiKey/Mouser/LCSC search calls are quota'd, networked, and
non-deterministic — everything an eval harness or a hermetic test can't
tolerate. This module adds a cassette layer at the narrowest seam every call
path shares: the backend classes' own search methods. ``find_parts`` /
``find_parts_mouser`` / ``resolve_circuit_mpns`` construct the backend classes
directly while ``resolve_supply`` / ``find_parts_all`` go through the
registry, so wrapping any *factory* would miss half the callers; a decorator
on the class methods covers all of them with two lines of churn per backend.

Env contract (``KICAD_MCP_SUPPLY_CASSETTE``, checked at **call** time so a
long-lived server honors changes):

* unset — live behavior, unchanged (the wrapper delegates immediately).
* ``record:<dir>`` — call live, then write the normalized response as one
  JSON file per request into ``<dir>``. Errored responses (network failure,
  missing creds) pass through **unrecorded** so transient failures never
  poison a cassette. A Mouser response is not recorded either: Mouser's API terms
  (section 4) forbid storing it. The call warns, and a replay needs a hand-made entry.
* ``replay:<dir>`` — serve recorded responses only. A request with no
  matching entry raises :class:`CassetteMiss` — a hard, descriptive error,
  never a silent live fallback. ``available()`` reports ``(True, ...)`` in
  replay mode so replaying needs no credentials (and no easyeda2kicad).

Cassette file format (``kicad_mcp.supply_cassette.v1``)::

    {
      "schema": "kicad_mcp.supply_cassette.v1",
      "backend": "digikey",
      "method": "search_parts",
      "request": {"keywords": "NE555P", "limit": 10},
      "response": {"listings": [...], "meta": {...}}
    }

The lookup key is a stable SHA-256 over ``(backend, method, normalized
request)``; the *request stored in the file* is re-normalized at load time, so
hand-authored fixtures never need to compute a hash or match a filename —
recorded files are named ``<backend>__<method>__<key16>.json`` purely for
human diffing. Request normalization: bound arguments with defaults applied,
``self`` excluded, ``None``-valued entries dropped (recursively), dataclasses
(e.g. ``FootprintQuery``) expanded to dicts.

Response shapes:

* ``listing_cls`` given (DigiKey/Mouser ``search_parts``) —
  ``{"listings": [...], "meta": {...}}``. Listings may be written either in
  ``dataclasses.asdict`` form (``price_breaks`` as ``[[qty, price], ...]``)
  or in the friendlier ``to_dict`` form (``[{"qty": ..., "unit_price": ...}]``);
  replay reconstructs the backend's listing dataclass from either. Unknown
  keys are ignored, so ``to_dict``-only fields (``source``, ``attribution``)
  are harmless in hand-authored fixtures.
* no ``listing_cls`` (LCSC ``resolve_lcsc_id``) — ``{"result": [...],
  "tuple": true}``; the JSON-safe return value verbatim.

Enrolling another method is one decorator line; only ``search_parts`` (DigiKey
+ Mouser), ``resolve_lcsc_id`` (LCSC), and the three ``available()`` gates are
enrolled today.
"""
from __future__ import annotations

import dataclasses
import functools
import hashlib
import inspect
import json
import os
import warnings
from pathlib import Path
from typing import Any, Callable, Optional

ENV_VAR = "KICAD_MCP_SUPPLY_CASSETTE"
#: Backends whose terms forbid storing what they return.
_NEVER_RECORDED = frozenset({"mouser"})
SCHEMA = "kicad_mcp.supply_cassette.v1"


class CassetteError(RuntimeError):
    """Misconfigured or corrupt cassette layer (bad env value, duplicate
    entries, unreadable file). Distinct from a mere lookup miss."""


class CassetteMiss(CassetteError):
    """Replay mode had no entry for the request. Deliberately fatal — a
    silent live fallback would reintroduce the non-determinism the cassette
    exists to remove."""


def cassette_mode() -> Optional[tuple[str, Path]]:
    """Parse :data:`ENV_VAR` → ``None`` (live) or ``(mode, dir)``.

    Raises :class:`CassetteError` on a malformed value — a typo'd mode
    silently running live would defeat the whole point.
    """
    raw = os.environ.get(ENV_VAR)
    if not raw:
        return None
    mode, _, dir_str = raw.partition(":")
    if mode not in ("record", "replay") or not dir_str:
        raise CassetteError(
            f"{ENV_VAR} must be 'record:<dir>' or 'replay:<dir>', got {raw!r}"
        )
    return mode, Path(dir_str)


# --- request normalization / keying ----------------------------------------


def _normalize(value: Any) -> Any:
    """Canonical JSON-safe form for request keying.

    Dataclasses expand to dicts; dict entries whose value is ``None`` are
    dropped (recursively) so ``manufacturer=None`` and an omitted
    ``manufacturer`` key the same; anything non-JSON degrades via ``str``.
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def request_key(backend: str, method: str, request: dict) -> str:
    """Stable 16-hex-char key over ``(backend, method, normalized request)``."""
    blob = json.dumps(
        {"backend": backend, "method": method, "request": _normalize(request)},
        sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _load_entries(dir_: Path) -> dict[str, tuple[Path, dict]]:
    """key → (path, entry) for every ``*.json`` in the cassette dir.

    Keys are recomputed from each file's embedded ``request`` (re-normalized),
    so filenames are cosmetic and hand-authored fixtures need no hashes.
    """
    if not dir_.is_dir():
        raise CassetteError(f"cassette dir does not exist: {dir_}")
    entries: dict[str, tuple[Path, dict]] = {}
    for path in sorted(dir_.glob("*.json")):
        try:
            entry = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise CassetteError(f"unreadable cassette file {path}: {exc}") from exc
        if not isinstance(entry, dict) or "backend" not in entry:
            continue  # not a cassette entry (e.g. a stray README.json)
        key = request_key(entry["backend"], entry.get("method", ""),
                          entry.get("request") or {})
        if key in entries:
            raise CassetteError(
                f"duplicate cassette entries for one request: "
                f"{entries[key][0].name} and {path.name}"
            )
        entries[key] = (path, entry)
    return entries


# --- response (de)serialization --------------------------------------------


def _price_break_tuples(raw: Any) -> list[tuple[int, float]]:
    """Accept both stored forms: ``[[qty, price], ...]`` (asdict) and
    ``[{"qty": ..., "unit_price": ...}, ...]`` (to_dict)."""
    out: list[tuple[int, float]] = []
    for item in raw or []:
        if isinstance(item, dict):
            out.append((int(item["qty"]), float(item["unit_price"])))
        else:
            qty, price = item
            out.append((int(qty), float(price)))
    return out


def _encode(result: Any, listing_cls: Optional[type]) -> dict:
    if listing_cls is None:
        return {"result": list(result) if isinstance(result, tuple) else result,
                "tuple": isinstance(result, tuple)}
    listings, meta = result
    return {"listings": [dataclasses.asdict(li) for li in listings],
            "meta": meta}


def _decode(response: dict, listing_cls: Optional[type]) -> Any:
    if listing_cls is None:
        result = response.get("result")
        return tuple(result) if response.get("tuple") else result
    fields = {f.name for f in dataclasses.fields(listing_cls)}
    listings = []
    for d in response.get("listings") or []:
        kwargs = {k: v for k, v in d.items() if k in fields}
        if kwargs.get("price_breaks"):
            kwargs["price_breaks"] = _price_break_tuples(kwargs["price_breaks"])
        listings.append(listing_cls(**kwargs))
    return listings, dict(response.get("meta") or {})


def _has_error(result: Any, listing_cls: Optional[type]) -> bool:
    """True when a live response carries an error — record mode skips these."""
    meta = None
    if listing_cls is not None:
        meta = result[1]
    elif isinstance(result, tuple) and len(result) == 2:
        meta = result[1]
    return isinstance(meta, dict) and bool(meta.get("error"))


# --- decorators -------------------------------------------------------------


def supply_cassette(
    backend: str, *, listing_cls: Optional[type] = None,
) -> Callable:
    """Wrap a backend search method in the record/replay layer.

    ``listing_cls`` names the dataclass of the ``(listings, meta)`` return
    shape (``PartListing`` / ``MouserPartListing``); omit it for methods whose
    return value is already JSON-safe (``resolve_lcsc_id``). With the env var
    unset the wrapper delegates immediately — live behavior is unchanged.
    """
    def deco(fn: Callable) -> Callable:
        sig = inspect.signature(fn)
        method = fn.__name__

        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            mode = cassette_mode()
            if mode is None:
                return fn(self, *args, **kwargs)
            bound = sig.bind(self, *args, **kwargs)
            bound.apply_defaults()
            request = _normalize(
                {k: v for k, v in bound.arguments.items() if k != "self"}
            )
            kind, dir_ = mode
            key = request_key(backend, method, request)

            if kind == "replay":
                hit = _load_entries(dir_).get(key)
                if hit is None:
                    raise CassetteMiss(
                        f"no cassette entry in {dir_} for {backend}.{method} "
                        f"request {json.dumps(request, sort_keys=True)} "
                        f"(key {key}); replay never falls back to live — "
                        f"re-record with {ENV_VAR}=record:{dir_} or add a "
                        f"fixture entry"
                    )
                return _decode(hit[1].get("response") or {}, listing_cls)

            # record: live call, persist only clean responses.
            result = fn(self, *args, **kwargs)
            if backend in _NEVER_RECORDED:
                warnings.warn(f"{backend}.{method} was not recorded: its API terms forbid "
                              f"storing what it returns", stacklevel=2)
            elif not _has_error(result, listing_cls):
                dir_.mkdir(parents=True, exist_ok=True)
                entry = {
                    "schema": SCHEMA,
                    "backend": backend,
                    "method": method,
                    "request": request,
                    "response": _encode(result, listing_cls),
                }
                path = dir_ / f"{backend}__{method}__{key}.json"
                path.write_text(json.dumps(entry, indent=2, sort_keys=True) + "\n")
            return result

        return wrapper
    return deco


def cassette_available(backend: str) -> Callable:
    """Wrap ``available()``: replay mode reports usable without credentials
    (or optional deps) — a cassette *is* the availability. Record and live
    modes pass through untouched.
    """
    def deco(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(self):
            mode = cassette_mode()
            if mode and mode[0] == "replay":
                return (True, f"supply cassette replay ({mode[1]})")
            return fn(self)
        return wrapper
    return deco


__all__ = [
    "ENV_VAR",
    "SCHEMA",
    "CassetteError",
    "CassetteMiss",
    "cassette_available",
    "cassette_mode",
    "request_key",
    "supply_cassette",
]
