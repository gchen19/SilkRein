"""Phase 16: the electrically-aware authoring levers are reachable from MCP.

The Python ``build_project`` / ``build_pcb`` functions already accept the Phase-16
flags (copper pours, GND-via stitching, crosstalk / length-match ``.kicad_dru``
rules, switcher keep-outs), and ``analysis.pdn.analyze_reference_plane_continuity``
is the C5 grader. These tests pin that the MCP tool wrappers in ``server.py``:

* surface every Phase-16 flag with a default that *equals the underlying
  function's default* — so calling the tool with no Phase-16 args forwards the
  exact byte-identical-off defaults, and
* forward each flag through to ``_build_project`` / ``_build_pcb`` when set, and
* expose ``analyze_reference_plane_continuity`` as a tool that forwards its args.

The underlying functions are stubbed so the tests stay fast (no real KiCad /
Freerouting / file emission); we only assert the kwargs the wrapper passes.
"""
from __future__ import annotations

import inspect

from kicad_mcp import server
from kicad_mcp.authoring import build_pcb as _real_build_pcb
from kicad_mcp.authoring import build_project as _real_build_project


# --- the Phase-16 flags the wrappers must surface, with their underlying
#     default (the byte-identical-off value). Keep this in lockstep with the
#     authoring signatures; the *_defaults_match_underlying tests verify it.
_PROJECT_PHASE16 = {
    # #163: unset, not off — a 2-layer board then gets its ground pour and a board
    # with more layers gets none (tests/test_default_ground_pour_163.py).
    "generate_pours": None,
    "pour_copper_clearance_mm": None,
    "pour_power_planes": False,
    "generate_stitching": False,
    "stitch_pitch_mm": 5.0,
    "crosstalk_rules": False,
    "crosstalk_k_target": 0.1,
    "switcher_keepouts": False,
    "length_match": False,
    "bus_groups": None,
}

_PCB_PHASE16 = {
    "generate_pours": False,
    "pour_clearance_mm": 0.5,
    "pour_copper_clearance_mm": None,
    "pour_thermal": True,
    "pour_power_planes": False,
    "generate_stitching": False,
    "stitch_pitch_mm": 5.0,
    "switcher_keepouts": False,
}


def _underlying_default(func, name):
    return inspect.signature(func).parameters[name].default


# --- defaults match the underlying functions (the byte-identical-off contract) --

def test_project_tool_defaults_match_underlying():
    """Every Phase-16 param the build_project tool exposes defaults to the
    underlying build_project's default — so omitting them is a no-op."""
    tool_params = inspect.signature(server.build_project).parameters
    for name, expected in _PROJECT_PHASE16.items():
        assert name in tool_params, f"build_project tool is missing {name!r}"
        assert tool_params[name].default == expected
        assert _underlying_default(_real_build_project, name) == expected


def test_pcb_tool_defaults_match_underlying():
    tool_params = inspect.signature(server.build_pcb).parameters
    for name, expected in _PCB_PHASE16.items():
        assert name in tool_params, f"build_pcb tool is missing {name!r}"
        assert tool_params[name].default == expected
        assert _underlying_default(_real_build_pcb, name) == expected


# --- omitting Phase-16 args forwards the off defaults (default-off byte-id) ----

def test_project_tool_no_phase16_args_forwards_off_defaults(tmp_path, monkeypatch):
    captured = {}

    def _stub(spec, out_dir, **kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_project", _stub)
    server.build_project({"parts": [], "nets": []}, str(tmp_path / "p"))
    for name, expected in _PROJECT_PHASE16.items():
        assert captured[name] == expected, f"{name} forwarded as {captured[name]!r}"


def test_pcb_tool_no_phase16_args_forwards_off_defaults(tmp_path, monkeypatch):
    captured = {}

    def _stub(spec, out_path, **kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_pcb", _stub)
    server.build_pcb({"parts": [], "nets": []}, str(tmp_path / "b.kicad_pcb"))
    for name, expected in _PCB_PHASE16.items():
        assert captured[name] == expected, f"{name} forwarded as {captured[name]!r}"


# --- each Phase-16 arg is forwarded when set ----------------------------------

def test_project_tool_forwards_each_phase16_arg(monkeypatch):
    captured = {}

    def _stub(spec, out_dir, **kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_project", _stub)
    sentinel = {
        "generate_pours": True,
        "pour_copper_clearance_mm": 0.6,
        "pour_power_planes": True,
        "generate_stitching": True,
        "stitch_pitch_mm": 3.0,
        "crosstalk_rules": True,
        "crosstalk_k_target": 0.05,
        "switcher_keepouts": True,
        "length_match": True,
        "bus_groups": {"BUS": ["D0", "D1"]},
    }
    # sanity: every sentinel is a genuine override of the off default
    for name, val in sentinel.items():
        assert val != _PROJECT_PHASE16[name]
    server.build_project({"parts": [], "nets": []}, "out", **sentinel)
    for name, val in sentinel.items():
        assert captured[name] == val, f"{name} not forwarded ({captured.get(name)!r})"


def test_pcb_tool_forwards_each_phase16_arg(monkeypatch):
    captured = {}

    def _stub(spec, out_path, **kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_pcb", _stub)
    sentinel = {
        "generate_pours": True,
        "pour_clearance_mm": 0.3,
        "pour_copper_clearance_mm": 0.4,
        "pour_thermal": False,
        "pour_power_planes": True,
        "generate_stitching": True,
        "stitch_pitch_mm": 2.5,
        "switcher_keepouts": True,
    }
    for name, val in sentinel.items():
        assert val != _PCB_PHASE16[name]
    server.build_pcb({"parts": [], "nets": []}, "b.kicad_pcb", **sentinel)
    for name, val in sentinel.items():
        assert captured[name] == val, f"{name} not forwarded ({captured.get(name)!r})"


# --- the reference-plane-continuity grader is exposed + forwards its args ------

def test_reference_plane_continuity_tool_exists():
    assert hasattr(server, "analyze_reference_plane_continuity_tool")
    assert callable(server.analyze_reference_plane_continuity_tool)


def test_reference_plane_continuity_tool_default_args():
    """The tool's defaults mirror the underlying grader's defaults."""
    from kicad_mcp.analysis.pdn import analyze_reference_plane_continuity
    tool = inspect.signature(server.analyze_reference_plane_continuity_tool).parameters
    under = inspect.signature(analyze_reference_plane_continuity).parameters
    assert tool["reference_nets"].default == under["reference_nets"].default == ("GND",)
    assert tool["sample_step_mm"].default == under["sample_step_mm"].default == 0.5


def test_reference_plane_continuity_tool_forwards_args(monkeypatch):
    captured = {}

    def _stub(pcb_path, signal_nets, **kwargs):
        captured["pcb_path"] = pcb_path
        captured["signal_nets"] = signal_nets
        captured.update(kwargs)
        return {"ok": True, "all_continuous": True}

    # SR-604: the tool body moved to kicad_mcp/tools/signal_integrity.py and
    # imports the symbol into THAT module's namespace, so patch it there.
    monkeypatch.setattr(
        "kicad_mcp.tools.signal_integrity.analyze_reference_plane_continuity",
        _stub)

    # defaults forwarded
    server.analyze_reference_plane_continuity_tool("/tmp/x.kicad_pcb", ["HS_CLK"])
    assert captured["pcb_path"] == "/tmp/x.kicad_pcb"
    assert captured["signal_nets"] == ["HS_CLK"]
    assert captured["reference_nets"] == ("GND",)
    assert captured["sample_step_mm"] == 0.5

    # overrides forwarded
    captured.clear()
    server.analyze_reference_plane_continuity_tool(
        "/tmp/y.kicad_pcb", ["A", "B"],
        reference_nets=("GND", "GNDA"), sample_step_mm=0.25)
    assert captured["reference_nets"] == ("GND", "GNDA")
    assert captured["sample_step_mm"] == 0.25
