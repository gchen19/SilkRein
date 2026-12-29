"""#913: the own-body repair never redraws a run across a foreign pin's drawn line.

``repair_own_member_body_runs`` boxed 2.54 mm of each foreign pin for its router.
A USB-C receptacle's pins are 5.08 mm long, so a free column was left beside the
body; the detour took it, down across every pin on that side, and the build then
refused its own sheet (``strict_wire_on_pin``).
"""
from __future__ import annotations

import pytest
from silkrein.schematic.authoring.sch_gd.layer1_geometry.foreign_pin_line import (
    foreign_pin_lines,
    touches_pin_line,
)

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.member_body_repair import (
    repair_own_member_body_runs,
)

_BODY = (0.0, -20.32, 15.24, 20.32)
_ROWS = [round(-15.24 + 2.54 * i, 2) for i in range(13)]


def _scene(pin_len: float, *, walled: bool = False):
    """J1 with a column of pins ``pin_len`` long on its right side. Net CC leaves
    the middle one and ends at R1.2, left of J1: the run cuts through the body."""
    x = round(_BODY[2] + pin_len, 2)
    tips = {("J1", str(i)): (x, y) for i, y in enumerate(_ROWS)}
    outward = dict.fromkeys(tips.values(), (1.0, 0.0))
    start, end = (x, 0.0), (-7.62, 0.0)
    own = {("J1", str(_ROWS.index(0.0))), ("R1", "2")}
    tips["R1", "2"] = end
    outward[end] = (1.0, 0.0)
    boxes = {"J1": _BODY, "R1": (-12.7, -1.0, -8.89, 1.0)}
    if walled:
        # A part one grid step beyond the tips: the way out past them is shut.
        boxes["U9"] = (x + 1.0, -60.0, x + 20.0, 60.0)
    geo = Geometry()
    geo.wires = [WireSeg(a=start, b=end, net="CC")]
    lines = foreign_pin_lines(tips, own, boxes, outward)
    counts = repair_own_member_body_runs(
        geo, ref_bboxes=boxes, net_members={"CC": {"J1", "R1"}}, pin_tips=tips,
        net_pins={"CC": own}, pin_outward=outward, score=lambda: (0, 0, 0, 0))
    return geo, counts, lines


@pytest.mark.parametrize("pin_len", [2.54, 3.81, 5.08, 7.62, 12.7])
def test_the_detour_keeps_off_foreign_pins_of_any_length(pin_len):
    geo, counts, lines = _scene(pin_len)
    assert len(lines) == len(_ROWS) - 1
    assert counts["detour"] == 1
    assert [w for w in geo.wires if touches_pin_line([w.a, w.b], lines)] == []


@pytest.mark.parametrize("pin_len", [5.08, 7.62])
def test_no_way_past_the_tips_gives_labels_not_a_wire_on_the_pins(pin_len):
    geo, counts, _lines = _scene(pin_len, walled=True)
    assert counts["detour"] == 0 and counts["label"] == 1
    assert geo.wires == [] and len(geo.labels) == 2


def test_a_pin_line_is_the_whole_pin():
    """Tip to body edge; a corner pin by its outward direction; the net's own pins
    are not foreign; a pin of a part with no known body counts one pitch."""
    tips = {("J1", "1"): (20.32, 0.0), ("J1", "2"): (20.32, 2.54),
            ("J1", "3"): (20.32, 25.4), ("X", "1"): (50.0, 0.0)}
    out = dict.fromkeys(tips.values(), (1.0, 0.0))
    assert foreign_pin_lines(tips, {("J1", "2")}, {"J1": _BODY}, out) == [
        ((20.32, 0.0), (15.24, 0.0)), ((20.32, 25.4), (15.24, 25.4)),
        ((50.0, 0.0), (47.46, 0.0))]


@pytest.mark.parametrize(("points", "touches"), [
    ([(17.78, -5.0), (17.78, 5.0)], True),                 # across
    ([(16.51, 0.0), (19.05, 0.0)], True),                  # along
    ([(17.78, 0.0), (17.78, 5.0)], True),                  # a corner on it
    ([(21.59, -5.0), (21.59, 5.0)], False),                # past the tip
])
def test_touching_a_pin_line(points, touches):
    assert touches_pin_line(points, [((20.32, 0.0), (15.24, 0.0))]) is touches
