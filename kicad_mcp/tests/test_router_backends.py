"""Standardized router-backend protocol + registry (the SilkRoute "plugin"
interface).

Every router SilkRoute orchestrates conforms to ``AutorouterBackend``
(``route_pcb`` = pcb-in/pcb-out + ``capabilities()``). Freerouting additionally
exposes the low-level DSN entry (``DsnRouterBackend``); KiCadRoutingTools is
pcb-native and does not. These tests pin conformance, the capability
declarations the orchestrator dispatches on, the registry, and that each
backend's ``route_pcb`` maps results correctly — without needing a live router
for the hermetic cases.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.autorouter import (
    AutorouterBackend, AutorouterResult, BackendCapabilities, DsnRouterBackend,
    FreeroutingJarBackend, KiCadRoutingToolsBackend, get_backend, list_backends)
from kicad_mcp.autorouter import orchestrator as _orch
from tests.conftest import require_krt

_FIXTURE_PCB = (Path(__file__).resolve().parents[1]
                / "examples/phase15_placement/buck_global.kicad_pcb")


def test_both_backends_satisfy_the_standard_protocol():
    fr, krt = FreeroutingJarBackend(), KiCadRoutingToolsBackend()
    assert isinstance(fr, AutorouterBackend)
    assert isinstance(krt, AutorouterBackend)
    for b in (fr, krt):
        assert isinstance(b.name, str) and isinstance(b.version, str)
        assert callable(b.available) and callable(b.route_pcb)
        assert isinstance(b.capabilities(), BackendCapabilities)


def test_fr_is_a_dsn_backend_krt_is_native():
    # Freerouting carries the extra DSN→SES entry; KRT works on .kicad_pcb only.
    assert isinstance(FreeroutingJarBackend(), DsnRouterBackend)
    assert not isinstance(KiCadRoutingToolsBackend(), DsnRouterBackend)


def test_capabilities_declare_the_dispatch_axes():
    fr = FreeroutingJarBackend().capabilities()
    krt = KiCadRoutingToolsBackend().capabilities()
    # FR: the dense-board full-board router, DSN, no per-net surface.
    assert fr.native_format == "dsn"
    assert fr.full_board and not fr.per_net and not fr.respects_locked
    # KRT: pcb-native, per-net, locked-aware, diagnostic — the finish-pass tools.
    assert krt.native_format == "kicad_pcb"
    assert krt.per_net and krt.respects_locked and krt.diagnose and krt.guide_corridor


def test_registry_get_and_unknown():
    assert get_backend("freerouting").name == FreeroutingJarBackend().name
    assert get_backend("kicad-routing-tools").name == KiCadRoutingToolsBackend().name
    with pytest.raises(KeyError):
        get_backend("no-such-router")


def test_list_backends_menu():
    menu = {b["name"]: b for b in list_backends()}
    assert {"freerouting", "kicad-routing-tools"} <= set(menu)
    for entry in menu.values():
        assert "available" in entry and "capabilities" in entry
        assert "native_format" in entry["capabilities"]


def test_result_and_caps_to_dict_roundtrip():
    r = AutorouterResult(ok=True, backend="x", pcb_out=Path("/tmp/o.kicad_pcb"),
                         stats={"routed_single": ["A"]})
    d = r.to_dict()
    assert d["ok"] and d["backend"] == "x" and d["pcb_out"].endswith("o.kicad_pcb")
    caps = BackendCapabilities(native_format="kicad_pcb", per_net=True).to_dict()
    assert caps["per_net"] is True and caps["full_board"] is False


def test_fr_route_pcb_delegates_to_autoroute_and_maps(tmp_path, monkeypatch):
    # FR's standardized route_pcb wraps orchestrator.autoroute (the tested DSN
    # round-trip). Stub it to assert the mapping + that whole-board FR records
    # (and ignores) the per-net/locked args rather than silently honoring them.
    calls = {}

    def fake_autoroute(pcb, backend, **kw):
        calls["pcb"], calls["kw"] = pcb, kw
        return {"ok": True, "pcb_out": str(tmp_path / "out.kicad_pcb"),
                "backend_result": {"ses_path": str(tmp_path / "x.ses"),
                                   "log": "ok", "stats": {"unrouted": 0}}}

    monkeypatch.setattr(_orch, "autoroute", fake_autoroute)
    fr = FreeroutingJarBackend()
    res = fr.route_pcb(tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb",
                       nets=["VIN"], locked_nets=["GND"], timeout_s=42.0)
    assert res.ok and res.backend == fr.name
    assert res.pcb_out == tmp_path / "out.kicad_pcb"
    assert res.ses_path == tmp_path / "x.ses"
    assert calls["kw"]["verify"] is False and calls["kw"]["timeout_s"] == 42.0
    assert res.stats["nets_arg_ignored"] == ["VIN"]
    assert res.stats["locked_nets_arg_ignored"] == ["GND"]


def test_krt_route_pcb_live(tmp_path):
    """KRT's native route_pcb routes a real board, writes pcb_out, never touches
    the input. Skips without KRT, FAILS under KICAD_MCP_KRT_REQUIRED=1 (SR-1112)."""
    require_krt()
    before = _FIXTURE_PCB.read_text()
    out = tmp_path / "routed.kicad_pcb"
    res = KiCadRoutingToolsBackend().route_pcb(
        _FIXTURE_PCB, out, nets=["*", "!GND"])
    assert res.ok, res.reason
    assert res.pcb_out == out and out.exists()
    assert _FIXTURE_PCB.read_text() == before          # input untouched
    assert res.stats["routed_single"]                   # routed some nets
    assert out.read_text().count("(segment") > before.count("(segment")


def test_krt_capabilities_survive_no_checkout(monkeypatch):
    """SR-858: with no KRT checkout resolvable, ``self.dir`` is None and the
    capability sniffer used to do ``None / "route.py"`` — a TypeError that
    ``except OSError`` never caught, so ``capabilities()`` RAISED instead of
    reporting reduced capability.

    A backend with nothing installed must report *not available*, never blow
    up: ``available()`` is the channel for "no checkout", and every other
    accessor has to stay callable so the registry can still list it.
    """
    # ``__init__`` lives in ``routability_backend`` and resolves the checkout THERE (SR-1686):
    # a rebind on the façade is out of its call path and ``krt.dir`` comes back real.
    monkeypatch.setattr(
        "kicad_mcp.autorouter.routability_backend._find_krt_dir", lambda: None)
    krt = KiCadRoutingToolsBackend()
    assert krt.dir is None

    caps = krt.capabilities()                      # must not raise
    assert isinstance(caps, BackendCapabilities)
    assert krt._script_speaks("route.py", "--bus") is False
    ok, reason = krt.available()
    assert ok is False and "KiCadRoutingTools" in reason

    # and the registry entry stays well-formed rather than carrying a traceback
    entry = next(e for e in list_backends()
                 if e["name"] == "kicad-routing-tools")
    assert "available" in entry and "capabilities" in entry
