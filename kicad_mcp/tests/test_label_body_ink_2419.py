"""SR-2419 — label text is priced against a body's DRAWN ink, not its bbox.

``Device:LED``'s emission arrows widen the body bbox 0.76 mm past the cathode
pin tip. A label at that tip whose text reads away from the diode clears every
stroke, yet its text zone still overlapped the box by 1.20 mm² — a HARD
``label_inside_body`` the render contradicts (led_single_sink's STAT after
SR-2409's flip). The pool now carries each body's strokes (``Obstacle.ink_shapes``)
and the ink-frame rule counts text as inside a body only when it touches a
stroke or sits inside a closed outline.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from kicad_mcp.authoring.sch.body_ink import rect_touches_ink, world_ink_shapes
from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    score_schematic,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    ObstaclePool,
    make_body_obstacle,
    make_label_obstacle,
)
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_IN_BODY = ViolationKind.LABEL_INSIDE_BODY


# --- the geometry --------------------------------------------------------------

def test_a_rect_in_an_empty_corner_of_the_box_touches_no_ink():
    # A triangle (closed) + a diagonal arrow (open) whose bbox corner is empty.
    shapes = (("poly", ((0.0, 0.0), (0.0, 4.0), (4.0, 2.0), (0.0, 0.0)), True),
              ("poly", ((1.0, 5.0), (3.0, 7.0)), False))
    assert not rect_touches_ink((4.5, 5.0, 6.0, 7.0), shapes)   # the empty corner
    assert rect_touches_ink((1.5, 5.0, 2.5, 7.0), shapes)       # across the arrow
    assert rect_touches_ink((1.0, 1.5, 1.5, 2.0), shapes)       # inside the triangle
    assert rect_touches_ink((3.5, 1.8, 5.0, 2.2), shapes)       # over the triangle's tip
    assert not rect_touches_ink((3.0, 0.0, 5.0, 0.5), shapes)   # below the hypotenuse


def test_circles_and_arcs_count_as_ink():
    circle = (("circle", 0.0, 0.0, 1.0),)
    assert rect_touches_ink((0.9, -0.1, 2.0, 0.1), circle)
    assert not rect_touches_ink((1.1, 1.1, 2.0, 2.0), circle)
    # A half circle from (-1,0) through (0,1) to (1,0): its crown is at y=1.
    arc = (("arc", (-1.0, 0.0), (0.0, 1.0), (1.0, 0.0)),)
    assert rect_touches_ink((-0.1, 0.9, 0.1, 1.5), arc)
    assert not rect_touches_ink((-0.1, -1.5, 0.1, -0.5), arc)   # the missing half


def test_world_ink_shapes_follow_the_emitter_transform():
    # Lib Y is up: a stroke at lib (0, 1) lands at screen y - 1 of the anchor.
    shapes = (("poly", ((0.0, 1.0), (2.0, 1.0)), False),)
    (kind, pts, closed), = world_ink_shapes(shapes, (10.0, 20.0), 0, None)
    assert (kind, closed) == ("poly", False)
    assert pts == ((10.0, 19.0), (12.0, 19.0))
    # (mirror x) reflects screen Y after the rotation, as pin_world_position does.
    (_, pts_m, _), = world_ink_shapes(shapes, (10.0, 20.0), 0, "x")
    assert pts_m == ((10.0, 21.0), (12.0, 21.0))


# --- the rule, on a pool -----------------------------------------------------------

def _score_pool_label_x_body(label_bbox, anchor, justify, ink_shapes):
    from kicad_mcp.authoring.sch.boundary_score import score_pool
    pool = ObstaclePool()
    # A 2 x 2 mm diode-ish body whose bbox reaches 1 mm left of its drawn outline.
    body = make_body_obstacle("sym/0", "Device:LED", (9.0, 9.0, 12.0, 11.0),
                              anchor=(10.5, 10.0), ink_shapes=ink_shapes)
    pool.add(body)
    lab = make_label_obstacle("label/0", "STAT", anchor, 180, {180: label_bbox})
    pool.add(replace(lab, justify=justify))
    sc = score_pool(pool, detect_ink_overlaps=True)
    return [v for v in sc.hard if v.kind is _IN_BODY]


# The drawn outline starts 1.5 mm inside the bbox's left edge (x 10.5, not 9).
_OUTLINE = (("poly", ((10.5, 9.0), (12.0, 9.0), (12.0, 11.0), (10.5, 11.0), (10.5, 9.0)), True),)


def test_text_in_the_empty_corner_of_the_box_is_not_inside_the_body():
    # Text zone x 5..10 (justify right reads toward -x from the anchor at 10):
    # it overlaps the body bbox over x 9..10 (2 mm² — above the cosmetic
    # threshold) but touches no stroke.
    assert _score_pool_label_x_body((4.0, 9.0, 10.0, 11.0), (10.0, 10.0), "right",
                                    _OUTLINE) == []


def test_text_over_a_stroke_is_still_inside_the_body():
    # Same label 1 mm further right: its text zone now crosses the outline's
    # left edge at x = 10.5.
    found = _score_pool_label_x_body((5.0, 9.0, 11.0, 11.0), (11.0, 10.0), "right",
                                     _OUTLINE)
    assert [v.tier for v in found] == [Tier.HARD]


def test_a_body_without_strokes_is_priced_by_its_box_as_before():
    found = _score_pool_label_x_body((4.0, 9.0, 10.0, 11.0), (10.0, 10.0), "right",
                                     None)
    assert [v.tier for v in found] == [Tier.HARD]


# --- the parser + the shipped sheet ----------------------------------------------------

@pytest.fixture(scope="module")
def led_sheet(tmp_path_factory):
    combo = json.loads(gh._combo_path("led_single_sink").read_text())["combo"]
    p = tmp_path_factory.mktemp("2419") / "led_single_sink.kicad_sch"
    p.write_text(gh.emit_fixed("led_single_sink", combo))
    return p


def test_the_pool_carries_the_leds_arrows_as_strokes(led_sheet):
    pool = build_pool_from_sch(led_sheet)
    led = next(b for b in pool.iter_kind(Kind.BODY) if b.name == "Device:LED")
    assert led.ink_shapes is not None
    kinds = [s[0] for s in led.ink_shapes]
    assert kinds.count("poly") == 5           # 2 arrows, axis, bar, triangle
    closed = [s for s in led.ink_shapes if s[0] == "poly" and s[2]]
    assert len(closed) == 1                   # the triangle is the only outline
    # The arrows reach past the cathode pin tip (the bbox's left edge) …
    assert min(p[0] for s in led.ink_shapes for p in s[1]) == pytest.approx(led.bbox[0])
    # … and every stroke lies inside the bbox the parser already took.
    for s in led.ink_shapes:
        for x, y in s[1]:
            assert led.bbox[0] - 1e-6 <= x <= led.bbox[2] + 1e-6
            assert led.bbox[1] - 1e-6 <= y <= led.bbox[3] + 1e-6


def test_led_single_sink_stat_is_no_longer_inside_the_led(led_sheet):
    """The repro: STAT at D1's cathode, flipped to read away (SR-2409), measured
    1.20 mm² "inside" the LED against the arrows' empty bbox corner."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    sc = score_schematic(led_sheet, spec=parse_spec(gh.load_spec("led_single_sink"),
                                                    strict=False))
    assert [v for v in sc.hard if v.kind is _IN_BODY] == []
    assert sc.lex_tuple()[:2] == (0, 0)
