"""SR-2014 — a power glyph grows the frame of the part whose PIN it is on.

``_expanded_subsystem_boxes`` unions every power glyph into a cluster box so the
title strip clears it. It used to pick the box by the nearest part-body CENTRE.
A tall body's centre is far from its own edge, so a glyph on the bottom pin of
a tall part was handed to whatever small part sat below it.

Measured carrier: ``rs485_node`` (``experiments/authoring_ab_1792/
runs_r5_example/rs485_node/E_opus/probes/repro_frame_lift_v2s.spec.json``). The
three GND glyphs on U1's bottom pins (U1 body 71 mm tall, centre 38 mm away)
went to R2's group (centre 26 mm away). That grew "Sensor + analog headers"
19 mm up to U1's foot and put its title strip on U1's body, and the SR-820
body lift then carried the box top a further 71 mm, over U1: a frame 133.9 mm
tall around parts spanning 10 mm, with 12 foreign parts inside it. With the
glyph on its owner the same frame is 45.8 mm tall and holds no foreign part.

These are unit tests of the attribution on real symbols — the geometry is the
carrier's, to scale: a tall part with a ground pin at its foot, and a small
group below it.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb.spec_model import PartSpec
from kicad_mcp.authoring.sch.emit import SUBSYSTEM_BOX_MARGIN as _SB_M
from kicad_mcp.authoring.sch.emit import SUBSYSTEM_TITLE_HEIGHT as _SB_TH
from kicad_mcp.authoring.sch.emit import compute_subsystem_bboxes
from kicad_mcp.authoring.sch.geometry import body_world_bbox, pin_world_position
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym
from kicad_mcp.authoring.sch_gd.serialize import _expanded_subsystem_boxes

_TALL = "Connector_Generic:Conn_01x40"   # 40 pins at 2.54 mm: a ~100 mm body


@pytest.fixture(scope="module")
def catalog():
    cat = SymbolCatalog()
    for lib in (_TALL, "Device:R", "Device:C"):
        cat.ensure(lib)
    return cat


def _part(ref, lib, at, group):
    return PartSpec(ref=ref, value="", footprint="0402", symbol=lib,
                    at_mm=at, subsystem=group)


def _sheet(catalog, *, below_group="hdr"):
    """A tall part (group ``mcu``) and two resistors 20 mm under its foot."""
    parts = {
        "J1": _part("J1", _TALL, (101.6, 101.6), "mcu"),
        "C1": _part("C1", "Device:C", (119.38, 60.96), "mcu"),
    }
    foot = pin_world_position(parts["J1"], "40", catalog)
    for i, ref in enumerate(("R1", "R2")):
        parts[ref] = _part(ref, "Device:R",
                           (foot[0] + 2.54 + 7.62 * i, foot[1] + 20.32), below_group)
    return parts, foot


def _drawn(box):
    """The rectangle ``emit_subsystem_box`` draws around a content box."""
    return (box[0] - _SB_M, box[1] - _SB_M - _SB_TH, box[2] + _SB_M, box[3] + _SB_M)


def test_fixture_reproduces_the_carrier_geometry(catalog):
    """The premise, asserted: the glyph is nearer the small part's centre than
    its own part's — the condition the old rule got wrong."""
    parts, foot = _sheet(catalog)

    def centre_dist(ref):
        b = body_world_bbox(parts[ref], parts[ref].symbol, catalog)
        return ((b[0] + b[2]) / 2 - foot[0]) ** 2 + ((b[1] + b[3]) / 2 - foot[1]) ** 2

    assert centre_dist("R1") < centre_dist("J1")


def test_glyph_on_a_tall_parts_pin_grows_that_parts_frame(catalog):
    parts, foot = _sheet(catalog)
    body_only = compute_subsystem_bboxes(parts, catalog)
    geometry = Geometry(power_symbols=[PowerSym(at=foot, net="GND")])

    boxes = _expanded_subsystem_boxes(parts, catalog, geometry)

    # its own frame encloses the glyph ...
    assert boxes["mcu"][3] > body_only["mcu"][3], "the mcu frame must reach its glyph"
    assert boxes["mcu"][3] >= foot[1] + 1.7
    # ... and the neighbour's frame is not dragged up to it, nor lifted over the
    # tall body: its drawn rectangle stays below the tall part's body.
    j1 = body_world_bbox(parts["J1"], _TALL, catalog)
    hdr = _drawn(boxes["hdr"])
    assert hdr[1] > j1[3], (
        f"'hdr' frame top {hdr[1]:.2f} is above J1's foot {j1[3]:.2f} — "
        f"the frame covers a part of another group")
    assert boxes["hdr"][3] == body_only["hdr"][3]


def test_no_lift_stage_agrees(catalog):
    """The attribution, isolated from the title-strip lift: the neighbour's box
    is not grown by a glyph it does not own even before any lift runs."""
    parts, foot = _sheet(catalog)
    geometry = Geometry(power_symbols=[PowerSym(at=foot, net="GND")])
    with_glyph = _expanded_subsystem_boxes(parts, catalog, geometry, lift_strips=False)
    without = _expanded_subsystem_boxes(parts, catalog, Geometry(), lift_strips=False)
    assert with_glyph["hdr"] == without["hdr"]
    assert with_glyph["mcu"] != without["mcu"]


def test_glyph_on_an_unboxed_part_keeps_the_nearest_centre_rule(catalog):
    """A glyph whose pin is on a part with NO box (ungrouped here) has no frame
    of its own to grow; the old rule still decides, so sheets that never had the
    defect keep their boxes byte for byte."""
    parts, foot = _sheet(catalog)
    parts["J1"] = _part("J1", _TALL, (101.6, 101.6), None)
    parts["C2"] = _part("C2", "Device:C", (127.0, 60.96), "mcu")
    geometry = Geometry(power_symbols=[PowerSym(at=foot, net="GND")])
    with_glyph = _expanded_subsystem_boxes(parts, catalog, geometry, lift_strips=False)
    without = _expanded_subsystem_boxes(parts, catalog, Geometry(), lift_strips=False)
    assert with_glyph["mcu"] == without["mcu"]
    assert with_glyph["hdr"][1] < without["hdr"][1]


def test_glyph_off_any_pin_keeps_the_nearest_centre_rule(catalog):
    """``PowerSym.at`` on no pin (a glyph hung on a wire) — same fallback."""
    parts, foot = _sheet(catalog)
    off_pin = (foot[0] + 1.27, foot[1] + 5.08)
    geometry = Geometry(power_symbols=[PowerSym(at=off_pin, net="GND")])
    with_glyph = _expanded_subsystem_boxes(parts, catalog, geometry, lift_strips=False)
    without = _expanded_subsystem_boxes(parts, catalog, Geometry(), lift_strips=False)
    assert with_glyph["mcu"] == without["mcu"]
    assert with_glyph["hdr"][1] < without["hdr"][1]


def test_pins_of_two_groups_on_one_point_pick_the_nearer_owner(catalog):
    """Two groups' pins stacked on the glyph's point: both own it, and the
    nearest centre among the OWNERS decides — never a third group."""
    parts, foot = _sheet(catalog)
    r1_pin1 = pin_world_position(parts["R1"], "1", catalog)
    dx, dy = foot[0] - r1_pin1[0], foot[1] - r1_pin1[1]
    parts["R1"] = _part("R1", "Device:R",
                        (parts["R1"].at_mm[0] + dx, parts["R1"].at_mm[1] + dy), "hdr")
    # a third group whose centre is nearer the glyph than either owner's
    for i, ref in enumerate(("R8", "R9")):
        parts[ref] = _part(ref, "Device:R", (foot[0] + 1.27 + 2.54 * i, foot[1] + 2.54), "other")
    geometry = Geometry(power_symbols=[PowerSym(at=foot, net="GND")])
    with_glyph = _expanded_subsystem_boxes(parts, catalog, geometry, lift_strips=False)
    without = _expanded_subsystem_boxes(parts, catalog, Geometry(), lift_strips=False)
    assert with_glyph["other"] == without["other"]
