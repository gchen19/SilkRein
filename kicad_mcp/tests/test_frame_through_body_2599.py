"""SR-2599 — a subsystem frame's border drawn through a symbol body.

The reported sheet (``tests/datasets/pin_map_2585/nrf52832_uart_i2c``, 9 parts)
drew a two-part LED group's grey frame with its left edge at x = 87.2 through
the nRF52832 body (x 76.2 … 116.8). The frame had grown to enclose the MCU's
rail glyphs and pin labels — parts of NO boxed group, which the nearest-centre
rule handed to the only box on the sheet — and nothing in its sizing looked at
the bodies it ended inside. Four of the 101 emit goldens carried
the same defect (lt8640, mcu_decoupling_congestion, tps546c23, tps59124).

Pinned here:

* the reporter ``frame_through_body`` (geometry, tiering, and that it rides the
  eyeball lens only — the ranking frames never see it);
* the emitter: a frame's drawn border is grown round any body it would cut;
* the committed nRF sheet is clean, and the same sheet with a frame cut through
  the MCU is reported.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score_model import Tier, ViolationKind
from kicad_mcp.authoring.sch.frame_through_body import (
    EDGE_TOL_MM,
    border_crossings,
    detect_frame_through_body,
)
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

DATA = Path(__file__).parent / "datasets" / "pin_map_2585"
NRF_SCH = DATA / "nrf52832_uart_i2c.kicad_sch"
NRF_SPEC = DATA / "nrf52832_uart_i2c.spec.json"

FRAME = (100.0, 50.0, 200.0, 150.0)


# --------------------------------------------------------------------------- geometry

@pytest.mark.parametrize("body,edges", [
    ((90.0, 80.0, 110.0, 120.0), ["left"]),            # straddles the left edge
    ((190.0, 80.0, 210.0, 120.0), ["right"]),
    ((120.0, 40.0, 140.0, 60.0), ["top"]),
    ((120.0, 140.0, 140.0, 160.0), ["bottom"]),
    ((90.0, 40.0, 110.0, 60.0), ["left", "top"]),       # a corner
    ((90.0, 80.0, 210.0, 120.0), ["left", "right"]),    # wider than the frame
])
def test_an_edge_through_a_body_is_a_crossing(body, edges):
    assert [h[0] for h in border_crossings(FRAME, body)] == edges


@pytest.mark.parametrize("body", [
    (120.0, 80.0, 140.0, 120.0),                         # wholly inside
    (20.0, 80.0, 40.0, 120.0),                           # wholly outside
    (80.0, 80.0, 100.0, 120.0),                          # touches the left edge
    (100.0 - EDGE_TOL_MM / 2, 80.0, 120.0, 120.0),       # pokes out by < tolerance
    (90.0, 150.0 - EDGE_TOL_MM / 2, 110.0, 170.0),       # edge run overlaps < tolerance
])
def test_inside_outside_and_grazes_are_not(body):
    assert border_crossings(FRAME, body) == []


# --------------------------------------------------------------------------- the sheet

def _rect_through_biggest_body(sch_text: str, pool) -> tuple[str, tuple]:
    """``sch_text`` with one more sheet frame whose left edge runs vertically
    through the middle of the sheet's biggest symbol body (the MCU)."""
    body = max(pool.iter_kind(Kind.BODY),
               key=lambda b: (b.bbox[2] - b.bbox[0]) * (b.bbox[3] - b.bbox[1]))
    x0, y0, x1, y1 = body.bbox
    cx = round((x0 + x1) / 2.0, 2)
    rect = (f"\t(rectangle\n\t\t(start {cx} {y0 - 5:.2f}) (end {cx + 40:.2f} {y1 + 5:.2f})\n"
            "\t\t(stroke (width 0.15) (type solid) (color 120 120 120 180))\n"
            "\t\t(fill (type none))\n"
            '\t\t(uuid "25990000-0000-4000-8000-000000002599")\n\t)\n')
    i = sch_text.index("\t(symbol\n")      # first placed symbol, after lib_symbols
    return sch_text[:i] + rect + sch_text[i:], body


def test_the_committed_nrf_sheet_has_no_frame_through_a_body():
    pool = build_pool_from_sch(NRF_SCH)
    assert list(pool.iter_kind(Kind.SUBSYSTEM_REGION)), "fixture lost its frame"
    assert list(detect_frame_through_body(pool)) == []


def test_a_frame_cut_through_the_mcu_is_reported(tmp_path):
    text, body = _rect_through_biggest_body(
        NRF_SCH.read_text(), build_pool_from_sch(NRF_SCH))
    assert body.name == "MCU_Nordic:nRF52832-QFxx"
    out = tmp_path / "cut.kicad_sch"
    out.write_text(text)
    vs = [v for v in detect_frame_through_body(build_pool_from_sch(out))
          if body.uuid in v.items]
    assert len(vs) == 1
    (v,) = vs
    assert v.tier is Tier.HARD and v.kind is ViolationKind.FRAME_THROUGH_BODY
    assert "left edge" in v.description and "nRF52832" in v.description


# --------------------------------------------------------------------------- lenses

def _kinds(sc) -> set:
    return {v.kind for tier in ("lethal", "hard", "soft", "cosmetic")
            for v in getattr(sc, tier)}


def test_reporter_only_off_by_default_on_in_the_eyeball_lens(tmp_path):
    """Report, never re-rank: ``score_schematic``'s default (the selection
    frame) and ``diagnose(..., ink_overlaps=False)`` (every emission-deciding
    call) do not see the kind; the eyeball lens does."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS

    text, _ = _rect_through_biggest_body(
        NRF_SCH.read_text(), build_pool_from_sch(NRF_SCH))
    out = tmp_path / "cut.kicad_sch"
    out.write_text(text)
    ftb = ViolationKind.FRAME_THROUGH_BODY
    assert ftb not in _kinds(score_schematic(out))
    assert ftb in _kinds(score_schematic(out, detect_frame_through_body=True))
    assert EYEBALL_SCORE_KWARGS["detect_frame_through_body"] is True

    circuit = parse_spec(json.loads(NRF_SPEC.read_text()), strict=False)
    ink = {v["kind"] for v in diagnose(out, circuit)["violations"]}
    pinned = {v["kind"] for v in diagnose(out, circuit, ink_overlaps=False)["violations"]}
    assert "frame_through_body" in ink
    assert "frame_through_body" not in pinned


# --------------------------------------------------------------------------- the emitter

def _drawn_frames(sch_text: str) -> list[tuple[float, ...]]:
    return [tuple(map(float, m)) for m in re.findall(
        r"\(rectangle\n\t\t\(start ([\d.\-]+) ([\d.\-]+)\) \(end ([\d.\-]+) ([\d.\-]+)\)",
        sch_text)]


def test_lt8640_golden_frame_no_longer_cuts_u1(tmp_path):
    """lt8640's frame right edge ran through U1 (a 22-pin connector-style body)
    on main; the emitter now draws round it."""
    from kicad_mcp.authoring.sch_gd.verification import golden

    combo = json.loads(golden._combo_path("lt8640").read_text()).get("combo", {})
    text = golden.emit_fixed("lt8640", combo)
    assert _drawn_frames(text), "lt8640 lost its frame"
    out = tmp_path / "lt8640.kicad_sch"
    out.write_text(text)
    assert list(detect_frame_through_body(build_pool_from_sch(out))) == []
