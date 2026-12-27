"""Tests for file-based board queries (#873): no KiCad IPC / kipy required."""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import pytest
from silkrein.core import ipc, queries
from silkrein.server.tools import query as query_tools

BOARD = (Path(__file__).resolve().parent
         / "datasets/hand_authored_references/ams1117/good_placement.kicad_pcb")


@pytest.fixture
def no_ipc(monkeypatch):
    """Make any attempt to reach the live KiCad window fail loudly."""
    def _fail():
        return None, {"ok": False, "error": "kipy_unavailable",
                      "reason": "KiCad is not running"}
    monkeypatch.setattr(ipc, "_connect_board", _fail)


def test_all_four_queries_answer_from_a_file_with_no_ipc(no_ipc):
    assert BOARD.is_file() and BOARD.with_suffix(".kicad_pro").is_file()
    before = hashlib.sha256(BOARD.read_bytes()).hexdigest()

    summary = queries.board_summary(run_drc=False, pcb_path=str(BOARD))
    assert summary["ok"] and summary["source"] == "file"
    assert summary["counts"]["footprints"] == 3
    assert summary["counts"]["pads"] == 8
    assert summary["outline_mm"]["w_mm"] > 0

    fps = queries.find_footprints(pcb_path=str(BOARD))
    assert fps["ok"] and fps["source"] == "file"
    assert fps["count"] == 3
    assert queries.find_footprints(ref_prefix="U", pcb_path=str(BOARD))["count"] >= 1
    assert queries.find_footprints(on_net="GND", pcb_path=str(BOARD))["count"] >= 1

    net = queries.describe_net("GND", pcb_path=str(BOARD))
    assert net["ok"] and net["source"] == "file"
    assert net["counts"]["tracks"] == 4 and net["counts"]["pads"] == 3
    m = net["metrics"]
    assert m["track_length_by_layer_mm"]["F.Cu"] == pytest.approx(9.1101, abs=1e-3)
    assert m["total_track_length_mm"] == pytest.approx(9.1101, abs=1e-3)
    assert m["width_range_mm"] == [0.4, 0.4]
    assert m["pad_count"] == 3 and m["via_count"] == 0
    assert "open_islands" not in m  # removed until computed from real copper shapes

    o = summary["outline_mm"]
    region = queries.describe_region(o["x_mm"] - 1, o["y_mm"] - 1,
                                     o["w_mm"] + 2, o["h_mm"] + 2,
                                     pcb_path=str(BOARD))
    assert region["ok"] and region["source"] == "file"
    assert region["counts"]["footprints"] == 3
    assert region["counts"]["tracks"] == 7
    assert all(t["relation"] == "inside" for t in region["tracks"])

    assert hashlib.sha256(BOARD.read_bytes()).hexdigest() == before


def test_live_mode_names_the_file_alternative_when_kicad_is_closed(no_ipc):
    calls = (
        lambda: queries.describe_net("GND"),
        lambda: queries.board_summary(run_drc=False),
        lambda: queries.describe_region(0, 0, 10, 10),
        queries.find_footprints,
    )
    for call in calls:
        res = call()
        assert res["ok"] is False
        assert res.get("source") == "live"
        assert "pcb_path" in (res.get("hint") or res.get("reason") or "")


def test_missing_net_and_missing_file_are_structured_refusals(no_ipc):
    assert queries.describe_net("NO_SUCH_NET", pcb_path=str(BOARD))["ok"] is False
    assert queries.board_summary(run_drc=False,
                                 pcb_path=str(BOARD.with_name("missing.kicad_pcb")))["ok"] is False


def test_mcp_tools_expose_pcb_path():
    import kicad_mcp.server as server
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in ("find_footprints", "describe_net", "describe_region", "board_summary"):
        assert name in tools
        assert "pcb_path" in tools[name].inputSchema["properties"]
    assert callable(query_tools.describe_net)
