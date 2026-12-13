"""SR-820 — the subsystem title strip must lift clear of part BODIES that cross it.

``compute_subsystem_bboxes`` sizes a subsystem box from the parts that CARRY a
``subsystem``, but the rectangle it produces is DRAWN around the whole cluster.
A design whose grouping leaves parts unassigned can therefore have a TALL body
inside the drawn box yet outside the geometry that sized it — and that body
pokes out of the box top straight into the title strip
(``annotation_over_foreign_body`` HARD).

Measured carrier: ``adp5052`` — 11 of 34 parts (including U1, a 124.5 mm
``Conn_01x49`` placeholder) have ``subsystem is None``, so U1's body top sat
3.38 mm above the box top, inside the strip.

These are unit tests of the lift's GATE semantics (it is a pure geometry pass),
so they cost nothing: the corpus-level assertion is
``test_corpus_lethal_hard_floor[adp5052]``.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch import geometry as geo_mod
from kicad_mcp.authoring.sch.emit import SUBSYSTEM_BOX_MARGIN as _SB_M
from kicad_mcp.authoring.sch.emit import SUBSYSTEM_TITLE_HEIGHT as _SB_TH
from kicad_mcp.authoring.sch_gd.serialize import _lift_title_strips_clear_of_bodies


class _Part:
    """Minimal PartSpec stand-in: the lift only reads ``.symbol``/``.footprint``
    (to name the lib) and hands the part to ``body_world_bbox``."""

    def __init__(self, ref, bbox):
        self.ref = ref
        self.symbol = "Device:R"
        self.footprint = "0402"
        self.bbox = bbox


@pytest.fixture
def stub_bbox(monkeypatch):
    monkeypatch.setattr(geo_mod, "body_world_bbox",
                        lambda p, lib, cat: p.bbox)


def _strip_for(box):
    """(y0, y1) of the emitted title strip for a content box — mirrors
    ``emit_subsystem_box``."""
    ry0 = box[1] - _SB_M - _SB_TH
    return (ry0 + _SB_TH / 2.0, ry0 + 1.5 * _SB_TH)


def _run(box, parts):
    boxes = {"s": box}

    def union_into(sub, gbb):
        x0, y0, x1, y1 = boxes[sub]
        boxes[sub] = (min(x0, gbb[0]), min(y0, gbb[1]),
                      max(x1, gbb[2]), max(y1, gbb[3]))

    _lift_title_strips_clear_of_bodies(boxes, {p.ref: p for p in parts},
                                       object(), union_into)
    return boxes["s"]


def test_body_in_the_strip_lifts_the_box_top(stub_bbox):
    """A tall body whose top sits inside the strip lifts the box so the strip
    clears it — the adp5052 geometry, to scale."""
    box = (135.0, 89.74, 258.0, 208.0)
    sy0, sy1 = _strip_for(box)
    assert sy0 < 86.36 < sy1, "fixture must start with the body inside the strip"
    out = _run(box, [_Part("U1", (207.0, 86.36, 209.55, 210.8))])
    assert out[1] < box[1], "box top must lift"
    ny0, ny1 = _strip_for(out)
    assert ny1 <= 86.36, f"strip {ny0:.2f}..{ny1:.2f} still crosses the body top"


def test_clear_strip_is_byte_identical(stub_bbox):
    """No body in the strip ⇒ the box is returned untouched. This is what keeps
    the pass byte-safe on the 99 goldens that do not carry the defect."""
    box = (135.0, 89.74, 258.0, 208.0)
    _sy0, sy1 = _strip_for(box)
    assert sy1 < 100.0
    out = _run(box, [_Part("C1", (150.0, 100.0, 155.0, 105.0))])
    assert out == box


def test_sub_threshold_graze_does_not_churn(stub_bbox):
    """A body clipping the strip below the scorer's cosmetic/HARD area is left
    alone — the scorer would only ever call it cosmetic, and a lift there is
    pure churn with cascade risk (the SR-431 contract)."""
    from kicad_mcp.authoring.sch.boundary_score import (
        DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 as HARD_MM2,
    )
    box = (135.0, 89.74, 258.0, 208.0)
    _sy0, sy1 = _strip_for(box)
    # 0.1 mm wide × (sy1 - top) tall, kept under the threshold.
    top = sy1 - (HARD_MM2 / 0.1) / 2.0
    out = _run(box, [_Part("U1", (200.0, top, 200.1, 210.0))])
    assert out == box


def test_lift_never_widens_the_box(stub_bbox):
    """TOP-ONLY union, clamped to the box's own x-span: a body hanging off the
    side must not drag the rectangle out toward it."""
    box = (135.0, 89.74, 258.0, 208.0)
    out = _run(box, [_Part("U1", (150.0, 86.36, 300.0, 210.0))])
    assert out[0] == box[0] and out[2] == box[2]
    assert out[3] == box[3]
    assert out[1] < box[1]


# --- SR-2014: never lift a frame over a NEIGHBOUR's body ----------------------

def _run_boxes(boxes, parts):
    def union_into(sub, gbb):
        x0, y0, x1, y1 = boxes[sub]
        boxes[sub] = (min(x0, gbb[0]), min(y0, gbb[1]),
                      max(x1, gbb[2]), max(y1, gbb[3]))

    _lift_title_strips_clear_of_bodies(boxes, {p.ref: p for p in parts},
                                       object(), union_into)
    return boxes


def _grouped(ref, bbox, group):
    p = _Part(ref, bbox)
    p.subsystem = group
    return p


def test_foreign_boxed_body_in_the_strip_does_not_lift(stub_bbox):
    """SR-2014 (rs485_node): the RS-485 frame's strip crossed the Power block's
    LED, and the lift carried the frame over the Power block. A body of
    ANOTHER boxed group is a neighbour — the box stays put."""
    box = (135.0, 89.74, 258.0, 208.0)
    sy0, sy1 = _strip_for(box)
    led = _grouped("D4", (200.0, 70.0, 205.0, (sy0 + sy1) / 2.0), "power")
    boxes = _run_boxes({"s": box, "power": (190.0, 40.0, 260.0, 80.0)},
                       [led, _grouped("R1", (150.0, 100.0, 155.0, 105.0), "s")])
    assert boxes["s"] == box


def test_own_and_unboxed_bodies_still_lift(stub_bbox):
    """The SR-820 cases are unchanged: the box's own part, a part with no group,
    and a part whose group draws no box (single-part group) all still lift."""
    box = (135.0, 89.74, 258.0, 208.0)
    sy0, sy1 = _strip_for(box)
    mid = (sy0 + sy1) / 2.0
    for group in ("s", None, "lonely"):
        body = _grouped("U1", (207.0, mid, 209.55, 210.8), group)
        boxes = _run_boxes({"s": box, "power": (300.0, 40.0, 360.0, 80.0)}, [body])
        assert boxes["s"][1] < box[1], f"group {group!r} must still lift"
