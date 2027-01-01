"""#914 — the pass that lays a net label level compares the two sides it can read to.

Rotation 0 and 180 draw one and the same text (KiCad takes the reading direction from
``justify``), so a pass that compares those two can never move a name off anything.
"""
from __future__ import annotations

import pytest
from silkrein.schematic.authoring.sch.obstacle_pool import ObstaclePool, make_wire_obstacle
from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from silkrein.schematic.authoring.sch_gd.label_side_swap import side_swap_candidates
from silkrein.schematic.authoring.sch_gd.layer1_geometry.label_side import part_leads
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


def _lead(x: float) -> tuple:
    """A capacitor's lower lead, ``x`` mm along the label's line, drawn across it."""
    return ((AT[0] + x, AT[1] + 3.0), (AT[0] + x, AT[1] - 3.0))


@pytest.mark.parametrize("net", [NET, "D-"])        # one longer, one shorter than the outline's pad
@pytest.mark.parametrize(("x", "free"), [(1.27, "right"), (-1.27, "left")])
def test_a_lead_through_the_text_turns_it_to_the_other_side(x, free, net):
    g = _sheet()
    g.labels[0].net = net
    assert _horizontalize_net_labels(g, {}, leads=[_lead(x)]) == 1
    assert _reads(g) == free


def test_a_clean_upright_label_is_not_laid_over_a_lead():
    """One side is a body, the other a lead that no outline shows (a strip dual LDO's
    ``VDD_3V3``, laid level through C2's lead)."""
    g = _sheet()
    assert _horizontalize_net_labels(g, {"U1": _text("left")}, leads=[_lead(-3.0)]) == 0
    assert g.labels[0].rotation == 90.0


@pytest.mark.parametrize("net", [NET, "D-"])
@pytest.mark.parametrize(("end", "free"), [(5.08, "right"), (-5.08, "left")])
def test_a_label_is_not_laid_back_over_its_own_wire(net, end, free):
    g = _sheet()
    g.labels[0].net = net
    g.wires.append(WireSeg(a=AT, b=(AT[0] + end, AT[1]), net=net))
    assert _horizontalize_net_labels(g, {}) == 1
    assert _reads(g) == free


def test_the_lead_a_label_stands_on_is_not_through_its_text():
    g = _sheet()
    assert _horizontalize_net_labels(g, {}, leads=[(AT, (AT[0], AT[1] + 3.0))]) == 1
    assert _reads(g) == "left"


def test_leads_are_those_of_two_pin_parts():
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    res = cached_run_once(gh.load_spec("rc_lowpass"), {})
    leads = part_leads(res.parts, res.catalog)
    assert leads
    two = [r for r, p in res.parts.items()
           if len(res.catalog.pin_numbers(p.symbol or "Device:R")) == 2]
    assert len(leads) == 2 * len(two)
    assert all((a[0] == b[0]) != (a[1] == b[1]) for a, b in leads)


# --- the other side of the anchor, for a label a foreign wire crosses ----------------

def _swaps(*foreign, own=(), **label) -> list[tuple]:
    """The swap offered to a level label whose own wire comes up from below."""
    g = _sheet(**{"rotation": 0.0, **label})
    g.wires.append(WireSeg(a=AT, b=(AT[0], AT[1] + 5.08), net=NET))
    g.wires.extend(WireSeg(a=a, b=b, net=NET) for a, b in own)
    pool = ObstaclePool()
    pool.add(make_wire_obstacle("wire/own", "", AT, (AT[0], AT[1] + 5.08)))
    for k, x in enumerate(foreign):
        pool.add(make_wire_obstacle(f"wire/{k}", "", (AT[0] + x, 90.0), (AT[0] + x, 110.0)))
    return side_swap_candidates(g, pool, 0, "label/x", frozenset())


def test_a_crossed_label_is_offered_its_clear_side():
    assert _swaps(3.0) == [(AT, 0, "right")]
    assert _swaps(-3.0, justify="right") == [(AT, 0, "")]


def test_no_swap_onto_another_wire():
    assert _swaps(3.0, -3.0) == []


def test_no_swap_along_the_labels_own_wire():
    assert _swaps(3.0, own=[(AT, (AT[0] - 10.16, AT[1]))]) == []
