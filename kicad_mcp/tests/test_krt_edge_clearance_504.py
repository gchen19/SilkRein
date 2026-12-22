"""#504 — every KRT run is told the board-edge clearance KiCad will grade.

``autoroute(engine="krt")`` on the 15-part STM32G030 board of #498 left 8
``copper_edge_clearance`` errors: the emitted ``.kicad_pro`` states no
``min_copper_edge_clearance``, so KRT read 0.0 and routed to its 0.2 mm fab
floor while KiCad's DRC graded the board at its 0.5 mm default. And the MCP
tool's ``board_edge_clearance_mm`` never reached the KRT arms, so 0.6 gave the
same board. These pin the resolution (:mod:`krt_edge`), that every KRT arm
gets it, that the MCP tool forwards it, and — where KRT is provisioned — the
board itself.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkroute.route.autorouter.krt_edge import krt_edge_options

from kicad_mcp.autorouter import engines
from kicad_mcp.tools import routing as routing_tools
from tests.test_pour_confirm_2802 import BOARD


def _project(tmp_path: Path, rules: dict | None = None, severities: dict | None = None) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    ds: dict = {}
    if rules is not None:
        ds["rules"] = rules
    if severities is not None:
        ds["rule_severities"] = severities
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({"board": {"design_settings": ds}}))
    return pcb


# --- the resolution -------------------------------------------------------------------

def test_a_project_with_no_edge_rule_gets_kicads_default(tmp_path):
    opts, info = krt_edge_options(_project(tmp_path), None, None)
    assert opts == {"board_edge_clearance": 0.5}
    assert info["passed_to_krt"] and info["clearance_mm"] == 0.5
    assert "default" in info["source"]


def test_the_projects_own_rule_is_passed(tmp_path):
    pcb = _project(tmp_path, rules={"min_copper_edge_clearance": 0.3})
    opts, info = krt_edge_options(pcb, {"grid_step": 0.1}, None)
    assert opts == {"grid_step": 0.1, "board_edge_clearance": 0.3}
    assert info["source"] == "project min_copper_edge_clearance"


def test_a_project_that_ignores_the_check_passes_nothing(tmp_path):
    pcb = _project(tmp_path, severities={"copper_edge_clearance": "ignore"})
    opts, info = krt_edge_options(pcb, None, None)
    assert opts is None and not info["passed_to_krt"]


def test_the_caller_wins_over_the_project(tmp_path):
    pcb = _project(tmp_path, rules={"min_copper_edge_clearance": 0.3})
    opts, info = krt_edge_options(pcb, None, 0.6)
    assert opts == {"board_edge_clearance": 0.6} and info["source"] == "caller"


def test_zero_from_the_caller_passes_nothing(tmp_path):
    opts, info = krt_edge_options(_project(tmp_path), {"x": 1}, 0)
    assert opts == {"x": 1} and not info["passed_to_krt"]


def test_a_negative_clearance_is_refused(tmp_path):
    with pytest.raises(ValueError, match=">= 0"):
        krt_edge_options(_project(tmp_path), None, -0.1)


def test_a_hand_set_krt_option_is_kept(tmp_path):
    opts, info = krt_edge_options(_project(tmp_path), {"board_edge_clearance": 0.25}, 0.6)
    assert opts == {"board_edge_clearance": 0.25} and info["source"] == "krt_options"


# --- the engine switch hands it to every KRT arm -------------------------------------

def _capture_krt(monkeypatch, ok: bool = True) -> list[dict]:
    seen: list[dict] = []

    def fake_krt(pcb, *, krt_options=None, **kw):
        seen.append(dict(krt_options or {}))
        return {"ok": ok, "unconnected_after": 0, "drc_errors_by_type": {}}
    monkeypatch.setattr(engines, "route_krt", fake_krt)
    return seen


@pytest.mark.parametrize(("given", "want"), [(None, 0.5), (0.6, 0.6), (1.0, 1.0)])
def test_route_krt_gets_the_clearance(monkeypatch, tmp_path, given, want):
    seen = _capture_krt(monkeypatch)
    res = engines.route_with_engine(_project(tmp_path), "krt", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=None, cli=object(),
                                    board_edge_clearance_mm=given)
    assert seen == [{"board_edge_clearance": want}]
    assert res["krt_edge_clearance"]["clearance_mm"] == want


def test_krt_then_fr_routes_its_krt_stage_to_the_clearance(monkeypatch, tmp_path):
    seen = _capture_krt(monkeypatch, ok=False)       # stop after the KRT stage
    engines.route_with_engine(_project(tmp_path), "krt_then_fr",
                              out_pcb=tmp_path / "o.kicad_pcb", fr_route=None, cli=object(),
                              fr_version="2.5.0", board_edge_clearance_mm=0.7)
    assert seen and seen[0]["board_edge_clearance"] == 0.7


def test_the_mcp_tool_forwards_board_edge_clearance_mm(monkeypatch, tmp_path):
    seen: dict = {}

    def fake_rwe(pcb_in, eng, **kw):
        seen.update(kw)
        return {"ok": True, "pcb_out": None}
    monkeypatch.setattr(engines, "route_with_engine", fake_rwe)
    pcb = _project(tmp_path)
    routing_tools.autoroute(str(pcb), engine="krt", cooperative=False, verify=False,
                            board_edge_clearance_mm=0.6)
    assert seen["board_edge_clearance_mm"] == 0.6
    routing_tools.autoroute(str(pcb), engine="krt", cooperative=False, verify=False)
    assert seen["board_edge_clearance_mm"] is None


# --- the board of #498, routed by the pinned KRT --------------------------------------

_SPEC = Path(__file__).parent / "fixtures" / "g0_node_504.json"


@pytest.mark.krt
def test_the_g0_board_routes_with_no_edge_errors(tmp_path):
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    ok, why = KiCadRoutingToolsBackend().available()
    if not ok:
        pytest.skip(f"KRT not available: {why}")
    from kicad_mcp.tools.authoring import build_project
    built = build_project(json.loads(_SPEC.read_text()), str(tmp_path), "g0_node",
                          schematic=False)
    assert built["ok"]
    res = routing_tools.autoroute(str(tmp_path / "g0_node.kicad_pcb"), engine="krt",
                                  timeout_s=300)
    errors = res.get("drc_errors_by_type") or {}
    assert res.get("unconnected_after") == 0, res.get("unconnected_after")
    assert errors.get("copper_edge_clearance", 0) == 0, errors
    assert res["krt_edge_clearance"]["clearance_mm"] == 0.5
