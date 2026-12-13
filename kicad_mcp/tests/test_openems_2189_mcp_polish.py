"""Issue SR-2189 — the MCP tool finishes the tune on the verdict mesh by default.

The eval that filed SR-2189 used only the MCP surface, and nothing on it reached
the SR-1127 polish (SR-2183), so every board shipped measured on a trace-width
cell and the gate refused it. ``openems_synthesize_ifa`` now carries
``polish`` (default on) and hands ``tune_ifa`` the gate recipe's mesh. No
solver: ``tune_ifa`` is replaced by a recorder.
"""
from __future__ import annotations

import pytest

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems.ifa_tune import VERDICT_MESH_RES_BG_MM, VERDICT_MESH_RES_FINE_MM


@pytest.fixture
def recorded_tune(monkeypatch):
    calls: list[dict] = []

    def fake_tune(**kw):
        calls.append(kw)
        return {"ok": True, "converged": True, "best": None, "history": []}

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": True})
    return calls


def test_the_mcp_tool_polishes_on_the_verdict_mesh_by_default(recorded_tune):
    r = srv.openems_synthesize_ifa(f0_hz=2.44175e9, trace_width_mm=1.5)
    assert r["ok"]
    (kw,) = recorded_tune
    assert kw["polish_res_fine_mm"] == VERDICT_MESH_RES_FINE_MM == 0.30
    assert kw["polish_res_bg_mm"] == VERDICT_MESH_RES_BG_MM == 1.5


def test_polish_false_leaves_the_coarse_rig_alone(recorded_tune):
    r = srv.openems_synthesize_ifa(f0_hz=2.44175e9, polish=False)
    assert r["ok"]
    (kw,) = recorded_tune
    assert kw["polish_res_fine_mm"] is None and kw["polish_res_bg_mm"] is None


def test_the_tool_docstring_warns_before_it_is_truncated():
    """SR-2196: clients cut tool descriptions at 2048 chars. The rig warning
    must sit inside the first 2048, not after the loss-model essay."""
    doc = srv.openems_synthesize_ifa.__doc__
    head = doc[:2048]
    assert "SR-2189" in head and "rig-dependent" in head and "polish" in head
