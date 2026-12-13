"""SR-1804: the board placer must use a footprint's REAL courtyard box, which is
offset from the footprint origin for every pin-1-origin footprint.

KiCad's stock pin headers, DIPs and axial/radial THT parts put the origin on
pin 1, so a 1x20 header's courtyard spans y = -1.8 … 50.05 mm about its origin.
``footprint_geom`` used to model the courtyard as a box SYMMETRIC about the
origin (max-abs per axis), which turned that header into a ~100 mm phantom:
the packer, legalizer, edge anchoring and the outline all worked against it.

Measured before the fix (origin/main e548242b):

* ``courtyard_rect_world(PinHeader_1x20, rot 0)`` = 4.09 x 100.61 mm
  (now 4.09 x 53.88; the library F.CrtYd + ref text is what it must cover);
* two headers alone, cascade: 10.09 x 100.61 mm board (now 10.09 x 53.88);
* two ``role="connector"`` headers: stacked into a 193 mm column (now 105 mm);
* ``edge="left"`` / ``edge="right"`` headers on a 30 x 60 mm board: both
  ``locked_off_board`` — the anchor centred the phantom, so the real part ran
  from y = 26 to y = 80 on a 60 mm board (now inside, 0 violations).
"""
from __future__ import annotations

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import place_board, placer_config
from kicad_mcp.authoring.pcb.placer_constraints import _part_center_half
from kicad_mcp.authoring.pcb.placer_legalize import _clamp_to_region, _legalize
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, parse_spec

ROTS = (0.0, 90.0, 180.0, 270.0)

# Stock KiCad library footprints whose origin is on pin 1 (offset courtyard).
PIN1_ORIGIN = ("PinHeader_1x20", "PinHeader_1x18", "PinHeader_1x03",
               "PinHeader_2x05", "DIP-8")
# Origin-centred catalog families: must be byte-identical to the old model.
CENTRED = ("0603", "0805", "SOIC-8", "SOT-23-5", "SOT-223", "QFN-32")

# How far the placer box may extend past the library F.CrtYd on any side. The
# box also covers silkscreen and the Reference text (SR-466), which rides ~2.3 mm
# off a header's pin-1 end; the phantom this guards against was ~48 mm.
MAX_PAST_COURTYARD_MM = 3.5


def _part(footprint: str, ref: str = "J1", **extra):
    spec = {"parts": [{"ref": ref, "value": "x", "footprint": footprint, **extra}],
            "nets": []}
    try:
        return parse_spec(spec).parts[0]
    except Exception as e:  # KiCad footprint libraries not installed
        pytest.skip(f"{footprint} not resolvable here: {e}")


def _library_courtyard_bbox(footprint_key: str):
    """F.CrtYd bbox of the raw ``.kicad_mod``, footprint-local — parsed here,
    independently of the envelope cache the placer reads."""
    src = FOOTPRINT_CATALOG[footprint_key].get("library_source_text")
    assert src, f"{footprint_key} carries no library source"
    xs, ys = [], []
    for child in sexpr.loads(src)[1:]:
        if not isinstance(child, list):
            continue
        if not str(sexpr.tag_of(child) or "").startswith("fp_"):
            continue
        if str(sexpr.value_of(child, "layer")) != "F.CrtYd":
            continue
        pts, _w = geom._graphic_local_points(child)
        xs += [p[0] for p in pts]
        ys += [p[1] for p in pts]
    assert xs, f"{footprint_key} has no F.CrtYd graphics"
    return (min(xs), min(ys), max(xs), max(ys))


def _rotated_bbox(bbox, rot):
    x0, y0, x1, y1 = bbox
    pts = [geom._rotate2(x, y, rot)
           for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


# --- the geometry gate -------------------------------------------------------

@pytest.mark.parametrize("footprint", PIN1_ORIGIN)
@pytest.mark.parametrize("rot", ROTS)
def test_placer_rect_matches_library_courtyard(footprint, rot):
    """At every rotation the placer rect CONTAINS the library F.CrtYd and is
    within a ref-text allowance of it — on every side, so no phantom half."""
    part = _part(footprint)
    cx0, cy0, cx1, cy1 = _rotated_bbox(_library_courtyard_bbox(part.footprint), rot)
    at = (100.0, 40.0)
    x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=at, rot_deg=rot)
    rel = (x0 - at[0], y0 - at[1], x1 - at[0], y1 - at[1])
    eps = 1e-6
    assert rel[0] <= cx0 + eps and rel[1] <= cy0 + eps, (rel, (cx0, cy0, cx1, cy1))
    assert rel[2] >= cx1 - eps and rel[3] >= cy1 - eps, (rel, (cx0, cy0, cx1, cy1))
    past = (cx0 - rel[0], cy0 - rel[1], rel[2] - cx1, rel[3] - cy1)
    assert max(past) <= MAX_PAST_COURTYARD_MM, (
        f"{footprint} rot {rot}: placer rect {rel} runs {max(past):.2f} mm past "
        f"the F.CrtYd {(cx0, cy0, cx1, cy1)}")
    # every pad the emitter will write sits inside the rect
    for (px, py) in geom.pad_world_positions(part, at=at, rot_deg=rot).values():
        assert x0 <= px <= x1 and y0 <= py <= y1


def test_header_courtyard_is_not_doubled():
    """The headline number: a 1x20 header is ~54 mm long to the placer, not ~100."""
    part = _part("PinHeader_1x20")
    _x0, y0, _x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=0.0)
    assert 51.0 < (y1 - y0) < 56.0, (y0, y1)
    assert y0 > -5.0, "nothing but ref text hangs off the pin-1 end"
    # ...and the box turns with the part instead of staying glued to the origin.
    _x0, y0, _x1, y1 = geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=180.0)
    assert y1 < 5.0 and y0 < -48.0, (y0, y1)


@pytest.mark.parametrize("footprint", CENTRED)
@pytest.mark.parametrize("rot", ROTS)
def test_origin_centred_footprint_is_unchanged(footprint, rot):
    """An origin-centred footprint keeps the exact pre-SR-1804 symmetric rect and
    has a zero box offset — bit for bit, so its placements cannot move."""
    part = _part(footprint, ref="U1")
    hw, hh = geom._half_extents_at(part, rot)
    assert geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot) == (
        -hw, -hh, hw, hh)
    off, half = _part_center_half(part, rot)
    assert off == (0.0, 0.0)
    assert half == (hw, hh)


# --- the passes that consume it ----------------------------------------------

def _two_header_spec(**j1_extra):
    return {
        "parts": [
            {"ref": "J1", "value": "H20", "footprint": "PinHeader_1x20", **j1_extra},
            {"ref": "J2", "value": "H18", "footprint": "PinHeader_1x18"},
        ],
        "nets": [{"name": "A", "nodes": [["J1", "1"], ["J2", "1"]]}],
    }


def _circuit(spec):
    try:
        return parse_spec(spec)
    except Exception as e:
        pytest.skip(f"header footprints not resolvable here: {e}")


def _courtyard_area_sum(circuit, placement):
    total = 0.0
    for p in circuit.parts:
        x0, y0, x1, y1 = geom.courtyard_rect_world(
            p, at=placement.positions[p.ref], rot_deg=placement.rotations[p.ref])
        total += (x1 - x0) * (y1 - y0)
    return total


@pytest.mark.parametrize("mode", ("cascade", "global"))
def test_two_long_headers_board_is_not_a_phantom_strip(mode):
    """Two long headers: board area within 1.5x of the courtyard-area sum, and
    no dimension anywhere near two header lengths plus their phantoms.

    Before: cascade 10.09 x 100.61 mm = 1015 mm², 2.4x the two real courtyards
    (420 mm²); now 544 mm² = 1.3x."""
    circuit = _circuit(_two_header_spec())
    pl = place_board(circuit, config=None if mode == "cascade"
                     else placer_config(mode))
    assert not pl.score.courtyard_overlaps
    assert not pl.score.off_board_parts
    x0, y0, x1, y1 = pl.report["outline_bbox"]
    area = (x1 - x0) * (y1 - y0)
    real = _courtyard_area_sum(circuit, pl)
    assert 380.0 < real < 460.0, real          # 2 real header courtyards
    assert area <= 1.5 * real, (area, real, pl.report["outline_bbox"])
    # the outline hugs the real courtyards — every part's rect is inside it
    for p in circuit.parts:
        r = geom.courtyard_rect_world(p, at=pl.positions[p.ref],
                                      rot_deg=pl.rotations[p.ref])
        assert r[0] >= x0 - 1e-6 and r[1] >= y0 - 1e-6
        assert r[2] <= x1 + 1e-6 and r[3] <= y1 + 1e-6


def test_edge_header_fits_the_board_it_fits_on():
    """An ``edge="left"`` 1x20 header on a 30 x 60 mm board sits flush inside
    the outline. Before: the anchor centred the ~100 mm phantom on the edge,
    so the real header ran y = 26 … 80 on a 60 mm board (``locked_off_board``)."""
    spec = _two_header_spec(edge="left")
    spec["parts"].append({"ref": "U1", "value": "X", "footprint": "SOIC-8"})
    spec["nets"].append({"name": "B", "nodes": [["J1", "2"], ["U1", "1"]]})
    spec["board"] = {"size_mm": [30, 60]}
    circuit = _circuit(spec)
    pl = place_board(circuit)
    assert not pl.score.constraint_violations, [
        v.detail for v in pl.score.constraint_violations]
    assert not pl.score.off_board_parts, [
        v.detail for v in pl.score.off_board_parts]
    j1 = next(p for p in circuit.parts if p.ref == "J1")
    x0, y0, _x1, y1 = geom.courtyard_rect_world(
        j1, at=pl.positions["J1"], rot_deg=pl.rotations["J1"])
    assert 0.0 <= x0 <= 1.0, "courtyard flush to the left edge"
    assert y0 >= 0.0 and y1 <= 60.0, (y0, y1)
    # every pad of the header is on the board
    for (px, py) in geom.pad_world_positions(
            j1, at=pl.positions["J1"], rot_deg=pl.rotations["J1"]).values():
        assert 0.0 < px < 30.0 and 0.0 < py < 60.0, (px, py)


def test_legalize_separates_real_boxes_not_phantoms():
    """Two headers whose REAL courtyards are already clear are left alone (the
    phantoms overlap); two that really overlap are separated."""
    j1 = _part("PinHeader_1x20", ref="J1")
    j2 = _part("PinHeader_1x20", ref="J2")
    parts = [j1, j2]
    cfg = BoardPlacerConfig()
    boxes = {p.ref: _part_center_half(p, 0.0) for p in parts}
    half = {r: b[1] for r, b in boxes.items()}
    offsets = {r: b[0] for r, b in boxes.items()}

    def overlap(pos):
        return geom.aabb_overlap_area(
            geom.courtyard_rect_world(j1, at=pos["J1"], rot_deg=0.0),
            geom.courtyard_rect_world(j2, at=pos["J2"], rot_deg=0.0))

    # end to end: J2's pin 1 just past J1's last pin. Real boxes clear; the
    # origin-centred phantoms (±50 mm) overlap by ~45 mm.
    clear = {"J1": (10.0, 10.0), "J2": (10.0, 65.0)}
    assert overlap(clear) == 0.0
    pos = dict(clear)
    _legalize(parts, pos, half, cfg, offsets=offsets)
    assert pos == clear

    # genuinely stacked: must come apart, by a few mm (not a phantom length)
    pos = {"J1": (10.0, 10.0), "J2": (11.0, 10.0)}
    assert overlap(pos) > 0.0
    _legalize(parts, pos, half, cfg, offsets=offsets)
    assert overlap(pos) == 0.0
    assert abs(pos["J1"][0] - pos["J2"][0]) < 6.0
    assert pos["J1"][1] == pos["J2"][1] == 10.0


def test_clamp_to_region_keeps_the_real_box_inside():
    """Region keep-in clamps the courtyard, then reports the footprint origin."""
    j1 = _part("PinHeader_1x20")
    off, (hw, hh) = _part_center_half(j1, 0.0)
    rect = (0.0, 0.0, 30.0, 60.0)
    pos = _clamp_to_region((15.0, 55.0), rect, hw, hh, off)
    _x0, y0, _x1, y1 = geom.courtyard_rect_world(j1, at=pos, rot_deg=0.0)
    assert y1 == pytest.approx(60.0) and y0 >= 0.0
    assert pos[0] == 15.0
    # default offset = the historical origin-centred clamp, bit for bit
    assert _clamp_to_region((1.0, 2.0), rect, 3.0, 4.0) == (3.0, 4.0)
    assert _clamp_to_region((12.5, 20.25), rect, 3.0, 4.0) == (12.5, 20.25)
