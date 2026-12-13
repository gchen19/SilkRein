"""SR-2165 — a part's Reference/Value caption crowding ANOTHER part was unpriced in
every lens: the pairwise scan only sees overlapping boxes, so a caption drawn
0.04 mm from a foreign body, or set out under another part's Reference as if it
were that part's Value, scored nothing. Reporter-only SOFT
``annotation_crowds_foreign_part`` (``caption_crowding.py``), eyeball lens only.

Synthetic scenes are built straight into an :class:`ObstaclePool` the way the
parser registers a symbol: a BODY under the symbol uuid, its fields as FREE_TEXT
``{uuid}/prop/{reference|value}`` with a ``glyph_ink_bbox`` band. The sheets in
``fixtures/caption_crowding_2165/`` are the SR-2154 renders that opened the issue.
"""
from __future__ import annotations

import inspect
from pathlib import Path

from kicad_mcp.authoring.sch import caption_crowding as CC
from kicad_mcp.authoring.sch.boundary_score import Tier, ViolationKind, score_schematic
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle, ObstaclePool
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS, _lens_kwargs

FIX = Path(__file__).parent / "fixtures" / "caption_crowding_2165"
KIND = ViolationKind.ANNOTATION_CROWDS_FOREIGN_PART
H = 1.35          # a 1.27 mm caption's glyph band height


def _body(pool, uid, box):
    pool.add(Obstacle(uuid=uid, kind=Kind.BODY, name="Device:R",
                      anchor=((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), bbox=box))


def _cap(pool, uid, field, text, x, y, w=2.8, rot=0):
    """A caption whose glyph band's top-left is (x, y); ``w`` wide (horizontal)."""
    band = (x, y, x + w, y + H) if rot % 180 == 0 else (x, y, x + H, y + w)
    pad = (band[0] - 0.3, band[1] - 0.15, band[2] + 0.3, band[3] + 0.15)
    label = "Reference" if field == "reference" else "Value"
    pool.add(Obstacle(uuid=f"{uid}/prop/{field}", kind=Kind.FREE_TEXT,
                      name=f"[{label}] {text}", anchor=(x, y), bbox=pad,
                      rotation_deg=rot, glyph_ink_bbox=band))


def _part(pool, uid, ref, value, body, ref_at, value_at):
    _body(pool, uid, body)
    _cap(pool, uid, "reference", ref, *ref_at)
    _cap(pool, uid, "value", value, *value_at)


def _r1(pool):
    """R1: a vertical resistor body with its own Ref-over-Value stack to its right
    (1.19 mm of band gap between the two lines — the routine 2.54 mm stack)."""
    _part(pool, "r1", "R1", "4k7", (10.0, 10.0, 11.5, 15.0), (13.0, 11.0), (13.0, 13.54))


def _found(pool):
    return CC.detect_caption_crowding(pool)


# ---- the three cases the issue names --------------------------------------

def test_caption_against_a_foreign_body_is_soft():
    """tps65263 on SR-2154's branch: L3's "4.7uH" 0.04 mm from R1's body."""
    pool = ObstaclePool()
    _r1(pool)
    _part(pool, "l3", "L3", "4.7uH", (2.0, 10.0, 3.5, 15.0), (4.5, 8.0), (10.0 - 0.04 - 2.8, 12.0))
    vs = _found(pool)
    assert [(v.tier, v.kind) for v in vs] == [(Tier.SOFT, KIND)]
    assert "L3's caption '[Value] 4.7uH' is 0.04 mm from R1's body" in vs[0].description
    assert vs[0].items == ("l3/prop/value", "r1")


def test_caption_touching_a_foreign_caption_is_soft():
    """t_filter on main: L2's "1uH" 0.38 mm under "C1"."""
    pool = ObstaclePool()
    _r1(pool)
    _part(pool, "c1", "C1", "100nF", (30.0, 10.0, 31.5, 15.0), (20.0, 20.0), (33.0, 12.0))
    _part(pool, "l2", "L2", "1uH", (40.0, 20.0, 45.0, 21.5), (41.0, 17.0), (20.5, 20.0 + H + 0.38))
    vs = _found(pool)
    assert len(vs) == 1 and vs[0].tier is Tier.SOFT and vs[0].kind is KIND
    assert ("C1's caption '[Reference] C1' is 0.38 mm from L2's caption '[Value] 1uH'"
            in vs[0].description)


def test_value_stacked_under_a_foreign_reference_reads_as_its_value():
    """i2c_pullup_pair on SR-2154's branch: C1's "100nF" one line under "R1" (1.24 mm,
    column-aligned) while R1's own "4k7" sits elsewhere — reads as R1 = 100nF."""
    pool = ObstaclePool()
    _part(pool, "r1", "R1", "4k7", (10.0, 10.0, 11.5, 15.0), (13.0, 11.0), (4.0, 11.0))
    _part(pool, "c1", "C1", "100nF", (10.0, 30.0, 15.0, 31.5), (12.0, 33.0),
          (13.0, 11.0 + H + 1.24))
    vs = _found(pool)
    assert len(vs) == 1 and vs[0].kind is KIND
    assert "stacked with R1's caption '[Reference] R1' 1.24 mm away" in vs[0].description


def test_value_on_one_line_with_a_foreign_reference_reads_as_its_value():
    """adp5052 on SR-2154's branch: C1's "10uF" a word-space before "C10" ("10uF C10")."""
    pool = ObstaclePool()
    _part(pool, "c1", "C1", "10uF", (2.0, 0.0, 6.0, 1.5), (8.0, 0.0), (20.0, 5.0))
    _part(pool, "c10", "C10", "100nF", (40.0, 0.0, 44.0, 1.5), (20.0 + 2.8 + 1.52, 5.0),
          (46.0, 0.0))
    vs = _found(pool)
    assert len(vs) == 1 and "on one line with C10's caption" in vs[0].description


# ---- clean separation: no finding -------------------------------------------

def test_clean_separation_is_not_a_finding():
    pool = ObstaclePool()
    _r1(pool)
    # a neighbour whose captions clear R1's body and captions by 0.6 mm and more
    _part(pool, "r2", "R2", "10k", (20.0, 10.0, 21.5, 15.0), (16.4, 11.0), (16.4, 16.5))
    assert _found(pool) == []


def test_two_references_stacked_are_not_a_borrowed_pair():
    """Only a Value next to a foreign Reference mimics one part's pair."""
    pool = ObstaclePool()
    _r1(pool)
    _part(pool, "r2", "R2", "10k", (20.0, 10.0, 21.5, 15.0), (13.0, 11.0 - H - 1.19), (23.0, 12.0))
    assert _found(pool) == []


def test_a_parts_own_stack_and_own_body_are_never_foreign():
    pool = ObstaclePool()
    # own Reference touching own body, own Value one line under it
    _part(pool, "r1", "R1", "4k7", (10.0, 10.0, 11.5, 15.0), (11.5, 11.0), (11.5, 11.0 + H + 1.19))
    assert _found(pool) == []


def test_units_of_one_part_are_not_foreign():
    pool = ObstaclePool()
    _part(pool, "u1a", "U1", "LM358", (10.0, 10.0, 15.0, 15.0), (16.0, 11.0), (16.0, 13.54))
    _part(pool, "u1b", "U1", "LM358", (15.2, 10.0, 20.0, 15.0), (21.0, 11.0), (21.0, 13.54))
    assert _found(pool) == []


def test_an_overprint_the_pairwise_rule_prices_is_not_double_counted():
    """A caption inside a foreign body is ``annotation_over_foreign_body`` already."""
    pool = ObstaclePool()
    _r1(pool)
    _part(pool, "c1", "C1", "100nF", (30.0, 10.0, 31.5, 15.0), (32.0, 11.0), (9.0, 12.0))
    assert _found(pool) == []


# ---- the issue's own sheets, and the lenses ---------------------------------

def _crowding(sch, **kw):
    return [v for v in score_schematic(sch, **kw).soft if v.kind is KIND]


def test_the_2154_sheets_carry_what_the_issue_saw():
    eye = _lens_kwargs("eyeball", detect_net_merge=True, detect_annotation_stack=True)
    assert _crowding(FIX / "i2c_pullup_pair.main.kicad_sch", **eye) == []
    i2c = _crowding(FIX / "i2c_pullup_pair.2154.kicad_sch", **eye)
    assert [v.description.split(" is ")[0] for v in i2c] == ["C1's caption '[Value] 100nF'"]
    tps = [v.description for v in _crowding(FIX / "tps65263.2154.kicad_sch", **eye)]
    assert any("L3's caption '[Value] 4.7uH' is 0.04 mm from R1's body" in d for d in tps)


def test_only_the_eyeball_lens_prices_it():
    sch = FIX / "i2c_pullup_pair.2154.kicad_sch"
    kinds = {ln: _crowding(sch, **_lens_kwargs(ln, detect_net_merge=True,
                                               detect_annotation_stack=False))
             for ln in ("eyeball", "production")}
    assert len(kinds["eyeball"]) == 1
    assert kinds["production"] == []
    # the frame every emission-deciding diagnose() call pins
    assert _crowding(sch, **{**EYEBALL_SCORE_KWARGS, "detect_ink_overlaps": False}) == []


def test_diagnose_reports_it_and_the_pinned_frame_does_not():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    sch = FIX / "i2c_pullup_pair.2154.kicad_sch"
    kinds = lambda d: [v["kind"] for v in d["violations"]]  # noqa: E731
    assert kinds(diagnose(sch, None)).count(KIND.value) == 1
    assert KIND.value not in kinds(diagnose(sch, None, ink_overlaps=False))


def test_reporter_only_flag_shape():
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
    )
    assert inspect.signature(score_schematic).parameters["detect_caption_crowding"].default is False
    assert EYEBALL_SCORE_KWARGS["detect_caption_crowding"] is True
    assert KIND.value not in LEGIBILITY_KINDS | RESCUE_KINDS


def test_found_on_a_parsed_pool_matches_the_scorer():
    sch = FIX / "tps65263.2154.kicad_sch"
    direct = CC.detect_caption_crowding(build_pool_from_sch(sch, drop_hidden_pin_names=True))
    via = _crowding(sch, **EYEBALL_SCORE_KWARGS)
    assert [v.description for v in direct] == [v.description for v in via]
