"""SR-2168 — ``autoroute`` with no ``out_pcb`` must return a ``pcb_out`` that EXISTS.

Before the fix the Freerouting path defaulted ``pcb_out`` to a file inside the
orchestrator's own ``tempfile.TemporaryDirectory``: ``ok: True`` and a path
that was deleted before the caller could read it. The default is now the
sibling ``<stem>.routed.kicad_pcb`` beside the input, the same default every
other routing tool (and every non-Freerouting ``engine``) already used.

Runs in the default suite: the backend, the SES import and kicad-cli are the
fakes of ``test_autoroute_stages_1840``; the design-file export runs for real.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.autorouter import orchestrator
from kicad_mcp.tools import routing as routing_tools

from .test_autoroute_stages_1840 import FakeCli, StubBackend
from .test_autoroute_stages_1840 import board as board  # the fixture


def _outside_tempdir(p: Path) -> bool:
    return not any(part.startswith("kicad_mcp_autoroute_") for part in p.parts)


def test_orchestrator_default_pcb_out_is_the_durable_sibling(board):
    board.with_suffix(".kicad_pro").write_text("{}\n")  # the input's project file
    r = orchestrator.autoroute(board, StubBackend())
    assert r["ok"] is True
    out = Path(r["pcb_out"])
    assert out.exists(), f"pcb_out {out} is gone after the call returned"
    assert out == board.resolve().with_name("vd.routed.kicad_pcb")
    assert _outside_tempdir(out)
    # The project file ships beside it, so a DRC the caller runs reads real rules.
    assert Path(r["pro_out"]).exists()
    assert Path(r["pro_out"]) == out.with_suffix(".kicad_pro")
    assert Path(r["pro_out"]).read_text() == "{}\n"


def test_orchestrator_default_survives_the_edge_forced_single_route(board):
    r = orchestrator.autoroute(board, StubBackend(), board_edge_clearance_mm=0)
    assert r["ok"] is True and Path(r["pcb_out"]).exists()


def test_mcp_tool_default_pcb_out_exists_after_return(board, monkeypatch):
    """The MCP ``autoroute`` tool's default engine (freerouting), no ``out_pcb``."""
    monkeypatch.setattr(routing_tools, "FreeroutingJarBackend", StubBackend)
    board.with_suffix(".kicad_pro").write_text("{}\n")  # SR-2386: the tool refuses a bare board
    r = routing_tools.autoroute(str(board), cooperative=False)
    assert r["ok"] is True
    out = Path(r["pcb_out"])
    assert out.exists(), f"pcb_out {out} is gone after the call returned"
    assert out == board.with_name("vd.routed.kicad_pcb").resolve()
    assert FakeCli.seen  # graded by the (fake) DRC, not skipped
