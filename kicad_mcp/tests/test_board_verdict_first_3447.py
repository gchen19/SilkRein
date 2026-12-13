"""SR-3447 — the board verdict before the schematic search, and only the late one.

``build_project`` used to report "placement does not fit the requested W x H mm
outline" from its board tail, after the whole schematic stage (about 180 s on the
SR-3260 panel's ``soc_bringup_straps``). ``board_verdict_first.outline_error_first``
now runs the first half of ``build_pcb`` — the same parse, pin binding, placement
and fit check, with the tail's own keywords, no-connect names and clearance rules —
before the schematic, and an ``error`` there sends the build down its
``schematic=False`` tail. These pin the two promises that makes:

* the early verdict IS the late one — on a board that fits, the pre-check's
  ``outline_fit`` equals the one the build returns; on one that does not, the early
  result carries the late result's ``reason`` and ``outline_fit``, word for word;
* it never refuses what the full build accepts — a pre-check that wrongly said
  ``error`` falls through to the full build (the board-only tail re-judges first).

The schematic search is pinned (``sch_gd_levers={}``) only to keep these quick: the
board tail does not read the drawing.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from silkroute.authoring.authoring import board_verdict_first, project_builder
from silkroute.layout.authoring.pcb import board_emit

from kicad_mcp.authoring import build_project

pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")

_CASE = json.loads((Path(__file__).parent / "data" / "build_latency_3260"
                    / "rc_filter_masked.json").read_text())


# A hand layout for ``place_board=False`` (the spec gives no position at all, so
# unplaced it is one stack): a row across a 30 x 20 mm board.
_HAND = {"J1": (5.0, 10.0), "R1": (12.0, 10.0), "C1": (18.0, 10.0), "J2": (25.0, 10.0)}


def _spec(size, *, hand=False):
    spec = copy.deepcopy(_CASE["spec"])
    spec["board"]["size_mm"] = list(size)
    if hand:
        for p in spec["parts"]:
            p["pcb_at_mm"] = list(_HAND[p["ref"]])
    return spec


def _build(size, out, *, place_board=True):
    return build_project(_spec(size, hand=not place_board), out, project_name="rc_filter",
                         place_board=place_board, sch_gd_levers={})


@pytest.fixture
def seen(monkeypatch):
    """Every ``outline_fit`` the pre-check computed, whatever its severity."""
    got = []
    orig = board_emit.board_outline_verdict

    def spy(*a, **k):
        fit = orig(*a, **k)
        got.append(copy.deepcopy(fit))
        return fit
    monkeypatch.setattr(board_emit, "board_outline_verdict", spy)
    return got


@pytest.mark.parametrize("place_board", [True, False])
def test_on_a_board_that_fits_the_precheck_is_the_late_verdict(tmp_path, seen, place_board):
    res = _build((30, 20), tmp_path / "p", place_board=place_board)
    assert "board_verdict_first" not in res
    assert res["files"]["sch"] and Path(res["files"]["sch"]).is_file()
    assert len(seen) == 1 and seen[0] == res["outline_fit"]


@pytest.mark.parametrize("place_board", [True, False])
def test_an_early_refusal_says_what_the_late_one_said(tmp_path, monkeypatch, place_board):
    early = _build((6, 4), tmp_path / "early", place_board=place_board)
    assert early["ok"] is False and early["board_verdict_first"] is True
    assert early["files"]["sch"] is None and not early.get("pipeline_runs")
    assert early["warnings"][-1] == board_verdict_first.BOARD_VERDICT_FIRST_WARNING
    # the build as it was before SR-3447: no pre-check, the verdict from the board tail
    monkeypatch.setattr(project_builder, "outline_error_first", lambda *a, **k: None)
    late = _build((6, 4), tmp_path / "late", place_board=place_board)
    assert late["files"]["sch"] and "board_verdict_first" not in late
    assert late["ok"] is False
    assert early["reason"] == late["reason"]
    assert early["outline_fit"] == late["outline_fit"]
    assert early["outline_ok"] is late["outline_ok"] is False
    # the board tail ran from the same placement: the same board, byte for byte
    assert (Path(early["files"]["pcb"]).read_bytes()
            == Path(late["files"]["pcb"]).read_bytes())


def test_a_precheck_that_wrongly_says_error_never_refuses(tmp_path, monkeypatch):
    """The board-only tail re-judges before anything is returned; a board that fits
    there goes on to the full build, as before SR-3447."""
    monkeypatch.setattr(project_builder, "outline_error_first",
                        lambda *a, **k: {"severity": "error"})
    res = _build((30, 20), tmp_path / "p")
    assert res["ok"] is True and "board_verdict_first" not in res
    assert res["files"]["sch"] and Path(res["files"]["sch"]).is_file()


def test_no_requested_outline_runs_no_precheck(tmp_path, seen):
    spec = copy.deepcopy(_CASE["spec"])
    spec["board"].pop("size_mm")
    build_project(spec, tmp_path / "p", project_name="rc_filter", place_board=True,
                  sch_gd_levers={})
    assert seen == []


def test_a_board_only_build_runs_no_precheck(tmp_path, seen):
    res = build_project(_spec((6, 4)), tmp_path / "p", project_name="rc_filter",
                        place_board=True, schematic=False)
    assert seen == [] and res["ok"] is False and "board_verdict_first" not in res
