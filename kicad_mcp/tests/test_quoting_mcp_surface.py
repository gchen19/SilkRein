"""Issue SR-264: MCP tool surface for fab quoting.

Calls the underlying tool functions directly (the FastMCP decorator wraps
but doesn't hide them — same pattern as the other server-surface tests).
No live network: PCBWay stays unconfigured, so auto resolution exercises
the skip → OSHPark/analytical path.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp import server

_PHASE17_PCB = str(Path(__file__).parent / "datasets" / "phase17_tps61235"
                   / "recipe.routed.kicad_pcb")

BOARD_SPEC = {
    "board": {
        "layers": 2,
        "size_mm": [50, 40],
        "fab_profile": "jlcpcb_2layer",
    }
}


@pytest.fixture(autouse=True)
def _no_pcbway_key(monkeypatch):
    monkeypatch.delenv("PCBWAY_API_KEY", raising=False)


def test_list_fab_quote_backends():
    out = server.list_fab_quote_backends()
    assert out["ok"] is True
    by_key = {b["key"]: b for b in out["backends"]}
    assert by_key["analytical"]["available"] is True
    assert by_key["oshpark"]["available"] is True
    assert by_key["pcbway"]["available"] is False
    assert "PCBWAY_API_KEY" in by_key["pcbway"]["reason"]


def test_quote_board_from_spec_auto():
    out = server.quote_board(quantity=10, spec=BOARD_SPEC)
    assert out["ok"] is True
    # auto: pcbway skipped (no key) → OSHPark can price a 2-layer board.
    assert out["backend"] == "oshpark"
    assert out["quote"]["unit_price"] > 0
    assert out["quote"]["display_only"] is False
    assert any("pcbway" == a["backend"] for a in out["attempts"])
    assert out["spec"]["source"] == "board_spec"


def test_quote_board_named_backend():
    out = server.quote_board(quantity=10, spec=BOARD_SPEC,
                             backend="analytical")
    assert out["ok"] is True
    assert out["backend"] == "analytical"
    assert any("estimate" in w for w in out["quote"]["warnings"])


def test_quote_board_from_routed_pcb():
    out = server.quote_board(quantity=5, pcb=_PHASE17_PCB,
                             backend="analytical")
    assert out["ok"] is True
    assert out["spec"]["source"] == "routed_pcb"
    assert out["spec"]["layers"] == 4
    assert out["quote"]["qty"] == 5


def test_quote_board_input_validation():
    assert server.quote_board(quantity=10)["ok"] is False
    assert server.quote_board(quantity=10, spec=BOARD_SPEC,
                              pcb=_PHASE17_PCB)["ok"] is False
    out = server.quote_board(quantity=10, spec={"board": {"layers": 2}})
    assert out["ok"] is False
    assert "size_mm" in out["error"]


def test_quote_board_overrides():
    out = server.quote_board(quantity=10, spec=BOARD_SPEC,
                             backend="analytical",
                             overrides={"surface_finish": "ENIG"})
    assert out["ok"] is True
    assert out["spec"]["surface_finish"] == "ENIG"


def test_compare_fab_quotes():
    out = server.compare_fab_quotes(quantity=10, spec=BOARD_SPEC)
    assert out["ok"] is True
    prices = [q["unit_price"] for q in out["quotes"]]
    assert prices == sorted(prices)
    assert out["cheapest"] == out["quotes"][0]["backend"]
    assert any(f["backend"] == "pcbway" and f["available"] is False
               for f in out["failures"])


def test_compare_fab_quotes_hdi_refusal_reported():
    out = server.compare_fab_quotes(
        quantity=10, spec=BOARD_SPEC,
        overrides={"has_microvia": True})
    assert any(f["backend"] == "oshpark" and "microvia" in f["error"]
               for f in out["failures"])
    # The analytical model still prices it.
    assert any(q["backend"] == "analytical" for q in out["quotes"])


def test_estimate_process_cost_delta_tool():
    out = server.estimate_process_cost_delta(
        changes=[
            {"name": "4 layers", "overrides": {"layers": 4}},
            {"name": "ENIG", "overrides": {"surface_finish": "ENIG"}},
        ],
        spec=BOARD_SPEC,
        quantities=[10, 100],
        rank_at=100,
    )
    assert out["ok"] is True
    assert out["estimated"] is True
    assert len(out["changes"]) == 2
    four = out["changes"][0]
    assert four["delta_unit_price"][10] > 0
    names = [r["name"] for r in out["ranking"]]
    assert set(names) == {"4 layers", "ENIG"}


def test_estimate_process_cost_delta_infeasible():
    out = server.estimate_process_cost_delta(
        changes=[{"name": "HDI", "overrides": {"has_microvia": True}}],
        spec=BOARD_SPEC,
        quantities=[10],
        fab_profile="jlcpcb_2layer",
    )
    assert out["ok"] is True
    assert out["changes"][0]["feasible"] is False


def test_estimate_process_cost_delta_bad_change():
    out = server.estimate_process_cost_delta(
        changes=[{"name": "bad", "overrides": {"warp_factor": 9}}],
        spec=BOARD_SPEC, quantities=[10])
    assert out["ok"] is False
    assert "unknown QuoteSpec override" in out["error"]
