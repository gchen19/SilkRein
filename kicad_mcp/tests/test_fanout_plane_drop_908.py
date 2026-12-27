"""#908 — supply balls KRT leaves to a later plane tap get their drop.

On ``bga100_stm32f103`` KRT 0.25.0's ``auto`` method keeps its channel result,
with escape tracks under G1 and H1 (GND), and leaves those two plane drops to a
later tap the fanout stage does not have. The stage then runs the under-pad
engine too and stamps the result with more balls escaped. The live board is
``test_fanout_block_order_3013``; these need no KRT.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape
from kicad_mcp.autorouter import fanout_repair, fanout_stage

from .test_bga_fixtures_2549 import _spec, _stock_libraries
from .test_fanout_stage_2551 import _fake_krt, _seg, _via

FX = "bga100_stm32f103"


@pytest.fixture(scope="module")
def board(tmp_path_factory) -> Path:
    if not _stock_libraries():
        pytest.skip("KiCad stock symbol / footprint libraries not installed")
    out = tmp_path_factory.mktemp("drop_908")
    res = pb.build_project(_spec(FX), out, project_name=FX, schematic=False,
                           generate_pours=True, pour_power_planes=True, pour_thermal=False)
    assert res["ok"], res.get("error")
    return Path(res["files"]["pcb"])


@pytest.fixture
def tool(board, monkeypatch):
    """A stand-in fanout tool. ``tool(**{method: (pads that get a via, plane
    drops it reports as failed, extra copper)})``; returns the methods called."""
    rows = {r["pad"]: r for r in report_bga_escape(board)["parts"][0]["rows"]}
    monkeypatch.setattr(fanout_repair, "repair", lambda *a, **k: ({}, []))
    monkeypatch.setattr(fanout_stage, "_find_krt_dir", lambda: Path("/nonexistent/krt"))
    monkeypatch.setattr(fanout_stage, "_resolve_script", lambda d, n: Path("/nonexistent") / n)
    monkeypatch.setattr(fanout_stage, "_find_krt_python", lambda d: "python-not-run")

    def plant(**by_method) -> list[str]:
        called: list[str] = []

        def run(cmd, **kw):
            method = cmd[cmd.index("--escape-method") + 1]
            called.append(method)
            pads, failed, extra = by_method[method]
            done = _fake_krt("".join(_via(rows[p]["net"], rows[p]["at"], i)
                                     for i, p in enumerate(pads)) + extra)(cmd, **kw)
            summary = {"requested": 3, "escaped": 3, "failed": 0,
                       "plane_drop": {"failed": failed}}
            return subprocess.CompletedProcess(
                cmd, done.returncode, stdout=f"JSON_SUMMARY: {json.dumps(summary)}\n", stderr="")
        monkeypatch.setattr(fanout_stage.subprocess, "run", run)
        return called
    return plant


def _fan(board, tmp_path, **kw):
    kw = {"allow_via_in_pad": True, "verify": False, **kw}
    r = fanout_stage.public(fanout_stage.fanout_board(board, tmp_path / "f" / board.name, **kw))
    (part,) = [p for p in r["parts"] if p["kind"] == "area_array"]
    return r, part


def test_supply_balls_without_a_drop_get_the_under_pad_result(board, tool, tmp_path):
    called = tool(auto=(["E4"], 2, ""), underpad=(["E4", "G1", "H1"], 0, ""))
    r, part = _fan(board, tmp_path)
    assert called == ["auto", "underpad"]
    rows = {x["pad"]: x for x in part["rows"]}
    for pad in ("G1", "H1"):
        assert rows[pad]["net"] == "GND" and rows[pad]["method"] == "via_in_pad", rows[pad]
    assert part["escape_method"] == "underpad" and r["copper"]["vias"] == 3
    assert part["under_pad_retry"] == {"plane_drops_failed": 2, "escaped_before": 1,
                                       "escaped": 3, "given_up": [], "kept": True}


def test_a_ball_the_kept_retry_gives_up_is_named(board, tool, tmp_path):
    tool(auto=(["E4"], 2, ""), underpad=(["G1", "H1"], 0, ""))
    _r, part = _fan(board, tmp_path)
    assert part["under_pad_retry"]["kept"] is True
    assert part["under_pad_retry"]["given_up"] == ["E4"]


def test_a_retry_that_escapes_no_more_balls_changes_nothing(board, tool, tmp_path):
    """The tool's own choice stands on a tie, and what the oracle refused of the
    other run is no warning about this board."""
    g2 = {q["pad"]: q for q in report_bga_escape(board)["parts"][0]["rows"]}["G2"]
    x, y = g2["at"]
    bad = _seg(g2["net"], (x, y), (x - 0.8, y), 90)     # across the next ball's land
    called = tool(auto=(["E4", "G1"], 1, ""), underpad=(["E4", "H1"], 0, bad))
    r, part = _fan(board, tmp_path)
    assert called == ["auto", "underpad"]
    rows = {q["pad"]: q for q in part["rows"]}
    assert rows["G1"]["escaped"] is True and rows["H1"]["escaped"] is False
    assert part["escape_method"] == "auto" and part["under_pad_retry"]["kept"] is False
    assert not any("NOT stamped" in w for w in r["warnings"]), r["warnings"]


@pytest.mark.parametrize("kw", [{"escape_method": "channel"}, {"allow_via_in_pad": False}])
def test_no_retry_against_the_callers_choice(board, tool, tmp_path, kw):
    """An engine the caller named is the engine used, and without consent the
    under-pad engine could stamp no drop."""
    called = tool(auto=(["E4"], 2, ""), channel=(["E4"], 2, ""), underpad=(["E4", "G1"], 0, ""))
    _r, part = _fan(board, tmp_path, **kw)
    assert len(called) == 1 and "under_pad_retry" not in part


def test_no_retry_when_every_drop_was_laid(board, tool, tmp_path):
    called = tool(auto=(["E4"], 0, ""))
    _r, part = _fan(board, tmp_path)
    assert called == ["auto"] and "under_pad_retry" not in part


def test_a_retry_that_fails_keeps_the_first_result(board, tool, tmp_path, monkeypatch):
    tool(auto=(["E4"], 2, ""))
    planted = fanout_stage.subprocess.run

    def run(cmd, **kw):
        if "underpad" in cmd:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return planted(cmd, **kw)
    monkeypatch.setattr(fanout_stage.subprocess, "run", run)
    r, part = _fan(board, tmp_path)
    assert part["ok"] is True and part["escaped"] == 1 and r["copper"]["vias"] == 1
    assert part["under_pad_retry"]["kept"] is False
    assert "timed out" in part["under_pad_retry"]["reason"]
