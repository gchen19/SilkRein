"""#914 — the pass that lays a net label level compares the two sides it can read to.

Rotation 0 and 180 draw one and the same text (KiCad takes the reading direction from
``justify``), so a pass that compares those two can never move a name off anything.
"""
from __future__ import annotations

import pytest

from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from silkrein.schematic.authoring.sch_gd.layer1_geometry import label_side
from silkrein.schematic.authoring.sch_gd.layer1_geometry.wire_label import (
    _horizontalize_net_labels,
    _label_bbox,
)

AT = (101.6, 101.6)
NET = "SW_5V"


def _sheet(**label) -> Geometry:
    g = Geometry()
    g.labels.append(LabelGlyph(at=AT, net=NET, **{"rotation": 90.0, **label}))
    return g


def _text(side: str) -> tuple[float, float, float, float]:
    """The part of the outline that only a label reading to ``side`` covers."""
    x0, y0, x1, y1 = _label_bbox(NET, AT, 0, side)
    return (AT[0] + 2.6, y0, x1, y1) if side == "left" else (x0, y0, AT[0] - 2.6, y1)


def _reads(g: Geometry) -> str:
    lab = g.labels[0]
    assert round(lab.rotation) % 180 == 0
    return lab.justify or "left"


def test_the_two_rotations_are_one_outline_and_the_two_sides_are_not():
    for side in ("left", "right"):
        assert _label_bbox(NET, AT, 0, side) == _label_bbox(NET, AT, 180, side)
    assert _label_bbox(NET, AT, 0, "left") != _label_bbox(NET, AT, 0, "right")


@pytest.mark.parametrize("was", ["", "right"])
@pytest.mark.parametrize(("blocked", "free"), [("left", "right"), ("right", "left")])
def test_a_label_with_one_free_side_reads_to_it(blocked, free, was):
    g = _sheet(justify=was)
    assert _horizontalize_net_labels(g, {"U1": _text(blocked)}) == 1
    assert _reads(g) == free


def test_the_name_on_the_next_label_moves_to_the_free_side():
    """Benchmark project H's F079: one name drawn over another."""
    g = _sheet()
    g.labels.append(LabelGlyph(at=(AT[0] + 8.0, AT[1]), net="FB_5V", rotation=180.0,
                               justify="right"))
    _horizontalize_net_labels(g, {})
    assert _reads(g) == "right"


def test_pin_text_counts():
    g = _sheet()
    _horizontalize_net_labels(g, {}, pin_text_zones=[_text("left")])
    assert _reads(g) == "right"


def test_a_wire_under_the_text_counts():
    """F081: a wire through the name."""
    g = _sheet()
    y = AT[1] - 0.5
    g.wires.append(WireSeg(a=(AT[0] + 2.0, y), b=(AT[0] + 20.0, y), net="OTHER"))
    _horizontalize_net_labels(g, {})
    assert _reads(g) == "right"


@pytest.mark.parametrize("was", ["", "right"])
def test_a_tie_keeps_the_side_the_label_has(was):
    g = _sheet(justify=was)
    # its own upright wire ends at the anchor: under neither text
    g.wires.append(WireSeg(a=AT, b=(AT[0], AT[1] + 5.08), net=NET))
    _horizontalize_net_labels(g, {})
    assert _reads(g) == (was or "left")


def test_a_label_stays_upright_only_when_both_sides_cover_something():
    g = _sheet()
    assert _horizontalize_net_labels(g, {"U1": _text("left"), "U2": _text("right")}) == 0
    assert g.labels[0].rotation == 90.0
    assert g.labels[0].justify == ""


def test_a_boundary_port_keeps_the_side_it_was_given():
    g = _sheet(is_port=True)
    _horizontalize_net_labels(g, {"U1": _text("left")})
    assert (g.labels[0].justify or "left") == "left"


@pytest.mark.parametrize(("a", "b", "want"), [
    ((-5, 1), (5, 1), 4.0),          # along the text, longer than it
    ((2, -5), (2, 5), 2.0),          # across it
    ((0, -5), (0, 5), 0.0),          # on its edge
    ((1, 1), (3, 1), 2.0),           # inside
    ((-5, 9), (5, 9), 0.0),          # clear of it
])
def test_length_inside(a, b, want):
    assert label_side.length_inside(a, b, (0.0, 0.0, 4.0, 2.0)) == pytest.approx(want)
