"""Third-party vendor-plugin discovery for part search (SR-328).

A distributor, silicon vendor, or user can ship a pip package that registers a
``SupplyBackend`` (issue SR-327) **without forking SilkRein** — by declaring a
``silkrein.supply_backends`` entry point whose value resolves to a factory
``(backend_factory) -> SupplyBackend``. See ``examples/vendor_plugin/`` for the
copy-me skeleton.

Two safety properties:

* **Opt-in.** Discovery only runs when ``SILKREIN_LOAD_PLUGINS`` is set to a
  truthy value, so the default test/CI process stays hermetic — an installed
  plugin never changes behaviour unless the operator asks for it (entry-point
  plugins run in-process; only install ones you trust).
* **Isolated.** A plugin that fails to import or load is captured in the report
  and skipped — it never raises out of discovery and never sinks the built-in
  backends.
"""
from __future__ import annotations

import os
from importlib.metadata import entry_points
from typing import Any, Callable, Optional

from silkrein.parts.footprints.supply_backends import register_supply_backend

SUPPLY_ENTRY_POINT_GROUP = "silkrein.supply_backends"
#: The group plugins declared before the rename to SilkRein; still discovered.
LEGACY_ENTRY_POINT_GROUP = "silkroute.supply_backends"  # legacy-name
_ENV_GATE = "SILKREIN_LOAD_PLUGINS"
_FALSEY = {"", "0", "false", "no", "off"}

# Last discovery report, for surfacing via list_supply_backends / diagnostics.
_LAST_REPORT: dict = {"enabled": False, "loaded": [], "failed": {}}


def plugins_enabled() -> bool:
    """True when ``SILKREIN_LOAD_PLUGINS`` is set to a truthy value."""
    return os.environ.get(_ENV_GATE, "").strip().lower() not in _FALSEY


def last_plugin_report() -> dict:
    """The most recent :func:`load_supply_plugins` report."""
    return dict(_LAST_REPORT)


def load_supply_plugins(
    *,
    force: bool = False,
    entry_point_loader: Optional[Callable[[], Any]] = None,
) -> dict:
    """Discover + register supply-backend plugins from entry points.

    No-op unless plugins are enabled (or ``force=True``). Each entry point's
    value must resolve to a factory ``(backend_factory) -> SupplyBackend``; the
    factory is registered under the entry point's ``name``. A load failure for
    one plugin is recorded and skipped — discovery never raises.

    ``entry_point_loader`` (testing seam) returns the iterable of entry points;
    it defaults to ``importlib.metadata.entry_points(group=...)``.

    Returns ``{"enabled", "loaded": [names], "failed": {name: reason}}`` and
    caches it for :func:`last_plugin_report`.
    """
    global _LAST_REPORT
    if not force and not plugins_enabled():
        _LAST_REPORT = {"enabled": False, "loaded": [], "failed": {}}
        return dict(_LAST_REPORT)

    loader = entry_point_loader or (
        lambda: [*entry_points(group=LEGACY_ENTRY_POINT_GROUP),
                 *entry_points(group=SUPPLY_ENTRY_POINT_GROUP)])
    loaded: list = []
    failed: dict = {}
    try:
        eps = list(loader())
    except Exception as exc:  # noqa: BLE001 — a broken environment is not fatal
        _LAST_REPORT = {"enabled": True, "loaded": [],
                        "failed": {"<discovery>": f"{type(exc).__name__}: {exc}"}}
        return dict(_LAST_REPORT)

    for ep in eps:
        name = getattr(ep, "name", "<unknown>")
        try:
            factory = ep.load()
            register_supply_backend(name, factory)
            loaded.append(name)
        except Exception as exc:  # noqa: BLE001 — a bad plugin is skipped, not fatal
            failed[name] = f"{type(exc).__name__}: {exc}"

    _LAST_REPORT = {"enabled": True, "loaded": sorted(loaded), "failed": failed}
    return dict(_LAST_REPORT)
