"""SR-2657 — a static catalog family's courtyard covers its package body.

The static families are pad lists, so the courtyard the emitter wrote and the
placer kept apart was the pad union + 0.25 mm. A leaded package's leads stop
short of its body ends, so on TSSOP-28 / DFN-14 / HTSSOP-44 the body overhung
its own courtyard (HTSSOP-44 by 1.35 mm a side) and the placer could seat a
neighbour on the package with KiCad's ``courtyards_overlap`` passing it.

The body source is :data:`static_bodies.STATIC_BODY_MM` (SR-2608's table): every
static family declares one, or opts into the dashed estimate
(:data:`static_bodies.ESTIMATED_STATIC_FAMILIES`).
"""
from __future__ import annotations

import re
from itertools import pairwise

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import static_bodies
from kicad_mcp.authoring.pcb.fab_layer import fab_body
from kicad_mcp.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG, STATIC_FOOTPRINT_FAMILIES
from kicad_mcp.authoring.pcb.sexpr_emit import _courtyard_block
from kicad_mcp.authoring.pcb.spec_model import PartSpec

C = geom.COURTYARD_CLEARANCE_MM
BODIED = sorted(f for f in STATIC_FOOTPRINT_FAMILIES
                if static_bodies.static_body_bbox(f) is not None)


def _part(fam: str, rot: float = 0.0) -> PartSpec:
    return PartSpec(ref="U1", footprint=fam, value="x", rotation_deg=rot)


def _contains(outer, inner, tol=1e-9) -> bool:
    return (outer[0] <= inner[0] + tol and outer[1] <= inner[1] + tol
            and outer[2] >= inner[2] - tol and outer[3] >= inner[3] - tol)


def _grow(box, d):
    return (box[0] - d, box[1] - d, box[2] + d, box[3] + d)


def _pad_box(fam):
    xs, ys = [], []
    for _n, (px, py), (pw, ph) in FOOTPRINT_CATALOG[fam]["pads"]:
        xs += [px - pw / 2, px + pw / 2]
        ys += [py - ph / 2, py + ph / 2]
    return (min(xs), min(ys), max(xs), max(ys))


def test_every_static_family_declares_a_body_or_opts_into_the_estimate():
    undecided = (STATIC_FOOTPRINT_FAMILIES - set(static_bodies.STATIC_BODY_MM)
                 - set(static_bodies.STATIC_BODY_BBOX_MM)
                 - static_bodies.ESTIMATED_STATIC_FAMILIES)
    assert undecided == set()
    # A family cannot be both: the estimate is drawn INSTEAD of a body.
    assert not (static_bodies.ESTIMATED_STATIC_FAMILIES & set(BODIED))


@pytest.mark.parametrize("fam", BODIED)
def test_courtyard_contains_the_body_plus_its_excess(fam):
    """The courtyard KiCad sees (the emitted CrtYd) holds the body grown by the
    courtyard excess — and so the body itself, which is what SR-2657 was."""
    body = static_bodies.static_body_bbox(fam)
    crt = geom.emitted_courtyard_local(_part(fam))
    assert _contains(crt, body), (fam, crt, body)
    assert _contains(crt, _grow(body, C)), (fam, crt, body)
    assert _contains(crt, _grow(_pad_box(fam), C)), fam


@pytest.mark.parametrize("fam", sorted(STATIC_FOOTPRINT_FAMILIES))
def test_courtyard_is_exactly_union_of_pads_and_body_plus_excess(fam):
    """Not merely bigger: exactly ``union(pads, body) + 0.25``. (KiCad's
    generators also round outward to a 0.01 mm drafting grid; SR-2657 measured
    that 5 um step moving placements on 0603 boards and left it out.)"""
    pads = _pad_box(fam)
    body = static_bodies.static_body_bbox(fam) or pads
    u = _grow((min(pads[0], body[0]), min(pads[1], body[1]),
               max(pads[2], body[2]), max(pads[3], body[3])), C)
    crt = geom.emitted_courtyard_local(_part(fam))
    assert crt == pytest.approx(u, abs=1e-9), (fam, crt, u)


@pytest.mark.parametrize("fam", BODIED)
@pytest.mark.parametrize("rot", [90.0, 180.0, 270.0])
def test_placer_envelope_holds_the_rotated_body(fam, rot):
    """The placer's box (``courtyard_offset_rect``) at a rotation holds the body
    turned the same way — the placer and KiCad judge one rectangle."""
    x0, y0, x1, y1 = static_bodies.static_body_bbox(fam)
    corners = [geom._rotate2(x, y, rot) for x, y in ((x0, y0), (x1, y1))]
    body_r = (min(c[0] for c in corners), min(c[1] for c in corners),
              max(c[0] for c in corners), max(c[1] for c in corners))
    assert _contains(geom.courtyard_offset_rect(_part(fam, rot)), body_r), (fam, rot)


@pytest.mark.parametrize("fam", ["TSSOP-28", "HTSSOP-44", "DFN-14"])
def test_emitted_crtyd_text_is_the_envelope(fam):
    """The three families SR-2657 named: the ``fp_rect`` on ``F.CrtYd`` the board
    carries is the body-covering envelope, to the 0.1 um the emitter prints."""
    m = re.search(r"\(start (\S+) (\S+)\)\s+\(end (\S+) (\S+)\)",
                  _courtyard_block(_part(fam)))
    got = tuple(float(v) for v in m.groups())
    want = geom.courtyard_offset_rect(_part(fam), rot_deg=0.0)
    assert got == pytest.approx(want, abs=1e-4)
    _w, h = static_bodies.STATIC_BODY_MM[fam]
    assert got[3] - got[1] >= h + 2 * C - 1e-9, (fam, got)


def test_the_three_named_families_courtyards_are_the_stock_kicad_heights():
    """Cross-check against KiCad 10's stock footprints of the same packages
    (Package_SO / Package_DFN_QFN): CrtYd height = body + 2 x 0.25."""
    h = {f: (lambda r: round(r[3] - r[1], 4))(geom.emitted_courtyard_local(_part(f)))
         for f in ("TSSOP-28", "HTSSOP-44", "DFN-14", "SOIC-8", "SOT-23-5")}
    assert h == {"TSSOP-28": 10.2, "HTSSOP-44": 14.5, "DFN-14": 4.5,
                 "SOIC-8": 5.4, "SOT-23-5": 3.4}


def test_fab_outline_and_courtyard_read_the_same_body():
    for fam in BODIED:
        box, src = fab_body(_part(fam))
        assert src == "package"
        assert box == pytest.approx(FOOTPRINT_CATALOG[fam]["body_bbox"]), fam


def test_estimated_families_stay_pad_only():
    for fam in static_bodies.ESTIMATED_STATIC_FAMILIES:
        assert "body_bbox" not in FOOTPRINT_CATALOG[fam]
        assert fab_body(_part(fam))[1] == "pad_courtyard"


def test_htssop44_is_ti_ddw0044g_land():
    """TI SNVSCU9B p54-55 (DDW0044G): 22 leads a side at 0.635 mm (span
    13.335), 1.45 x 0.4 lands on a 7.5 mm row-to-row centre span, pad 45 the
    3.54 x 9.24 exposed thermal pad. It was laid out at 0.5 mm (span 10.5)."""
    pads = {n: (xy, wh) for n, xy, wh in FOOTPRINT_CATALOG["HTSSOP-44"]["pads"]}
    assert len(pads) == 45
    left = sorted(pads[str(i)][0][1] for i in range(1, 23))
    steps = {round(b - a, 4) for a, b in pairwise(left)}
    assert steps == {0.635}
    assert left[-1] - left[0] == pytest.approx(13.335)
    assert {pads[str(i)][0][0] for i in range(1, 23)} == {-3.75}
    assert {pads[str(i)][0][0] for i in range(23, 45)} == {3.75}
    assert {pads[str(i)][1] for i in range(1, 45)} == {(1.45, 0.4)}
    assert pads["45"] == ((0.0, 0.0), (3.54, 9.24))
    # Pin 1 top-left, pin 23 bottom-right (CCW), as the datasheet numbers them.
    assert pads["1"][0] == pytest.approx((-3.75, -6.6675))
    assert pads["23"][0] == pytest.approx((3.75, 6.6675))
