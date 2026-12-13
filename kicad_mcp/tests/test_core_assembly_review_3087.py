"""The assembly reviews left core; the fab check as a whole did not change (SR-3087).

``stencil_review`` and ``check_test_coverage`` read analysis and layout code,
so they moved out of the core ``validate_against_fab`` into
``authoring.pcb.assembly_review.validate_against_fab``, which runs the core one
and then the reviews. The MCP tool calls the full one. These pin down that the
split is a split: the same result for the same call, and a loud refusal rather
than a silently skipped review when the core function gets a review flag.
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

import kicad_mcp
from kicad_mcp.authoring import board_spec
from kicad_mcp.authoring.board_spec import parse_board_spec
from kicad_mcp.authoring.pcb import assembly_review

# A plain two-layer routed board: one footprint, one track, one via.
_BOARD = """(kicad_pcb (version 20241229)
  (footprint "Resistor_SMD:R_0603" (layer "F.Cu") (at 10 10)
    (property "Reference" "R1")
    (pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask"))
    (pad "2" smd rect (at 0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Mask")))
  (segment (start 0 0) (end 5 0) (width 0.25) (layer "F.Cu"))
  (via (at 5 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu"))
)
"""


def _spec():
    return parse_board_spec({"layers": 2, "fab_profile": "jlcpcb_2layer"})


@pytest.fixture()
def board(tmp_path: Path) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_BOARD)
    return pcb


def test_the_tool_calls_the_full_check():
    # Read, not imported: importing mcp_app needs kicad-cli on PATH. It lives in
    # the silkroute bundle since SR-3092; its legacy file is an alias.
    origin = importlib.util.find_spec("silkroute.server.mcp_app").origin
    src = Path(origin).read_text()
    homes = {node.module for node in ast.walk(ast.parse(src))
             if isinstance(node, ast.ImportFrom)
             and any((a.asname or a.name) == "_validate_against_fab" for a in node.names)}
    assert homes == {"silkroute.layout.authoring.pcb.assembly_review"}


def test_core_refuses_a_review_flag_rather_than_skipping_it():
    for flag in ("stencil_review", "check_test_coverage", "test_method"):
        with pytest.raises(TypeError):
            board_spec.validate_against_fab(_spec(), **{flag: True})


def test_without_a_review_flag_both_return_the_same_result(board):
    for kw in ({}, {"routed_pcb": board}, {"routed_pcb": board, "check_fiducials": True},
               {"passive_packages": ["0402"]}):
        assert assembly_review.validate_against_fab(_spec(), **kw) == \
            board_spec.validate_against_fab(_spec(), **kw), kw


def test_reviews_without_a_board_warn(board):
    res = assembly_review.validate_against_fab(
        _spec(), stencil_review=True, check_test_coverage=True)
    rules = [w["rule"] for w in res["warnings"]]
    assert "stencil review" in rules and "test_coverage" in rules
    assert "stencil" not in res and "test_coverage" not in res


def test_stencil_review_lands_after_the_core_findings(board):
    core = board_spec.validate_against_fab(_spec(), routed_pcb=board)
    full = assembly_review.validate_against_fab(_spec(), routed_pcb=board,
                                                stencil_review=True)
    n = len(core["violations"])
    assert full["violations"][:n] == core["violations"]
    assert full["warnings"][:len(core["warnings"])] == core["warnings"]
    assert list(full)[:len(core)] == list(core)
    assert "stencil" in full
    # Pad 2 has copper and mask but no paste: the stencil review's one error.
    assert any(v["ref"] == "R1" for v in full["violations"][n:])
    assert full["ok"] is (not full["violations"])
