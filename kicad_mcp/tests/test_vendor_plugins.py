"""Third-party vendor-plugin discovery (issue SR-328).

Covers the opt-in env gate, isolation (a broken plugin is skipped, not fatal),
and the ``examples/vendor_plugin/`` skeleton joining ``find_parts_all`` with no
edits to SilkRoute.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

from kicad_mcp.footprints.plugins import (
    last_plugin_report,
    load_supply_plugins,
    plugins_enabled,
)
from kicad_mcp.footprints.supply import find_parts_all, list_supply_backends
from kicad_mcp.footprints.supply_backends import (
    SupplyCapabilities,
    registered_supply_backends,
)


class _EP:
    """Stand-in for importlib.metadata.EntryPoint (name + load())."""
    def __init__(self, name, loader):
        self.name = name
        self._loader = loader

    def load(self):
        return self._loader()


class _FakeBackend:
    name = "goodplugin"

    def available(self):
        return (True, "ok")

    def capabilities(self):
        return SupplyCapabilities(keyword_search=True)

    def search(self, q):
        return [], {"returned": 0}


def _good_factory(backend_factory):
    return _FakeBackend()


@pytest.fixture(autouse=True)
def _clean_registry():
    before = set(registered_supply_backends())
    yield
    from kicad_mcp.footprints import supply_backends as sb
    for name in list(sb._SUPPLY_FACTORIES):
        if name not in before:
            sb._SUPPLY_FACTORIES.pop(name, None)


# --- env gate --------------------------------------------------------------


def test_plugins_enabled_parsing(monkeypatch):
    monkeypatch.delenv("SILKROUTE_LOAD_PLUGINS", raising=False)
    assert not plugins_enabled()
    for v in ("1", "true", "yes", "on", "TRUE"):
        monkeypatch.setenv("SILKROUTE_LOAD_PLUGINS", v)
        assert plugins_enabled(), v
    for v in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("SILKROUTE_LOAD_PLUGINS", v)
        assert not plugins_enabled(), v


def test_disabled_discovery_is_noop(monkeypatch):
    monkeypatch.delenv("SILKROUTE_LOAD_PLUGINS", raising=False)
    report = load_supply_plugins(
        entry_point_loader=lambda: [_EP("x", lambda: _good_factory)])
    assert report == {"enabled": False, "loaded": [], "failed": {}}
    assert "x" not in registered_supply_backends()


# --- isolation -------------------------------------------------------------


def test_broken_plugin_is_skipped_not_fatal():
    def _bad():
        raise ImportError("boom")
    report = load_supply_plugins(force=True, entry_point_loader=lambda: [
        _EP("goodplugin", lambda: _good_factory),
        _EP("badplugin", _bad),
    ])
    assert report["loaded"] == ["goodplugin"]
    assert "badplugin" in report["failed"]
    assert "ImportError" in report["failed"]["badplugin"]
    # built-ins untouched, good plugin registered
    assert {"digikey", "mouser", "lcsc", "goodplugin"} <= set(
        registered_supply_backends())
    assert last_plugin_report()["loaded"] == ["goodplugin"]


def test_discovery_error_is_captured():
    def _explode():
        raise RuntimeError("no metadata")
    report = load_supply_plugins(force=True, entry_point_loader=_explode)
    assert report["enabled"] and report["loaded"] == []
    assert "<discovery>" in report["failed"]


# --- the example skeleton end-to-end ---------------------------------------


def test_example_plugin_joins_fan_out():
    ex_dir = (pathlib.Path(__file__).resolve().parents[1]
              / "examples" / "vendor_plugin")
    sys.path.insert(0, str(ex_dir))
    try:
        import silkroute_example_vendor as ev
        report = load_supply_plugins(force=True, entry_point_loader=lambda: [
            _EP("examplevendor", lambda: ev.make_backend)])
        assert report["loaded"] == ["examplevendor"]

        res = find_parts_all("ldo", sources=["examplevendor"])
        assert res["ok"]
        assert any(c["mpn"] == "EX-LDO-3V3" for c in res["candidates"])
        assert res["sources"]["examplevendor"]["searched"] is True

        out = list_supply_backends(backend_factory=lambda n: None)
        ex = next(b for b in out["backends"] if b["name"] == "examplevendor")
        assert ex["available"] is True
        assert ex["capabilities"]["keyword_search"] is True
    finally:
        sys.path.remove(str(ex_dir))
        sys.modules.pop("silkroute_example_vendor", None)
