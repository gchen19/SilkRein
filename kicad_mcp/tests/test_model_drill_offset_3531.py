"""SR-3531 (item 1) — the catalog model carries a pad's drill offset.

A pad whose drill has ``(offset dx dy)`` keeps its position on the hole and has
its copper that far away, in the pad's frame (SR-3503). The board-file readers
apply it; a catalog entry stored the pad at its position only, so every box
built from the model before the file exists — the stitcher's via / pad rule,
the pad-collision shapes, the placer's pad rectangles, the net-class fit — sat
on the hole. On the chiral fixture's pad 11 that was 0.335 mm from the copper;
on stock ``Mini-Circuits_TTT167_LandPatternPL-079`` 3.19 mm (2.6 mm in x).

Each test here compares what the MODEL says with what the emitted FILE says,
the file read by ``pdn_parse._iter_pads`` + ``pad_rect_of`` (which SR-3503
pinned against ``kicad-cli pcb drc``): both sides of the board, the four
quarter turns and one oblique rotation.

The stock rows are the KiCad 10 library footprints with a NUMBERED pad that has
a drill offset, one per shape of the problem: a quarter-turned pad, a pad at
45°, a number with several apertures that do not share an offset, the largest
offset in the library. They are named, not searched for: a footprint that is
not installed skips its row.
"""
from __future__ import annotations

import math

import pytest
from silkroute.core.analysis.pdn_parse import pad_rect_of
from silkroute.layout.authoring.pcb.pad_pieces import Pieces
from silkroute.parts.authoring.pcb import back_side, pad_offsets
from silkroute.parts.authoring.pcb.footprint_registry import catalog_entry

from kicad_mcp import sexpr
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring import netclass_fit
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import pad_clash
from kicad_mcp.authoring.pcb.stitching import _circuit_pad_boxes
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, build_pcb, parse_spec
from tests import _pad_reader_oracle_3561 as oracle
from tests.test_backside_footprint_flip_3506 import CHIRAL, FIXTURE

TOL_MM = 1e-4                    # the emitter writes four decimals
ROTATIONS = (0, 90, 180, 270, 30)

# (footprint id, numbered pads with a drill offset, the longest offset in mm)
STOCK = [
    ("RF_Mini-Circuits:Mini-Circuits_TTT167_LandPatternPL-079", 3, 3.1889),   # 2.6 mm in x
    ("Oscillator:Oscillator_SMD_Abracon_ABLNO", 4, 1.25),         # pads at 270°
    ("Sensor_Audio:ST_HLGA-6_3.76x4.72mm_P1.65mm", 1, 0.1414),    # a pad at 45°
    ("Module:Adafruit_Feather_M0_RFM", 32, 0.3),                  # 0°, 90°, 180°
    ("Diode_SMD:D_MELF-RM10_Universal_Handsoldering", 2, 1.1),
    ("Package_TO_SOT_THT:TO-92_HandSolder", 3, 0.4),
    ("Package_DIP:Vishay_HVM-DIP-3_W7.62mm", 1, 0.5),             # one of two pads "1"
    ("RF_Mini-Circuits:Mini-Circuits_BK377_LandPatternPL-005", 10, 1.27),
    ("Connector_USB:USB_C_Receptacle_CNCTech_C-ARA1-AK51X", 2, 0.14),
    ("RF_Module:Jadak_Thingmagic_M6e-Nano", 1, 0.25),
]


def _stock_param(row):
    fp_id = row[0]
    missing = lf.resolve_library_footprint_path(fp_id)[0] is None
    return pytest.param(*row, id=fp_id.partition(":")[2], marks=pytest.mark.skipif(
        missing, reason=f"{fp_id} is not installed"))


def _spec(fp_id: str, side: str) -> dict:
    return {"nets": [], "parts": [{
        "ref": f"U{i + 1}", "value": "X", "footprint": fp_id,
        "layer": "B.Cu" if side == "back" else "F.Cu",
        "at_mm": [100 + i * 120, 100], "rotation_deg": rot,
    } for i, rot in enumerate(ROTATIONS)]}


def _close(a, b, tol=TOL_MM) -> bool:
    return len(a) == len(b) and all(abs(p - q) <= tol for p, q in zip(a, b, strict=True))


def _same_boxes(model: list, file: list) -> bool:
    """Two lists of boxes agree, whatever order a number's apertures come in."""
    left = list(file)
    for box in model:
        hit = next((i for i, other in enumerate(left) if _close(box, other)), None)
        if hit is None:
            return False
        left.pop(hit)
    return not left


def _box_error(model: list, file: list) -> float:
    """How far the worst model box is from the nearest file box (mm)."""
    return max(min(max(abs(p - q) for p, q in zip(box, other, strict=True))
                   for other in file) for box in model)


class _Sides:
    """One footprint built on both sides: the model and the file, per part."""

    def __init__(self, tmp_path, fp_id: str):
        self.rows = []                       # (side, part, {num: [file _Pad]})
        self.stitch: dict = {}               # (side, "REF.PAD") -> [the stitcher's boxes]
        self.custom: dict = {}               # (side, ref, num) -> [a custom pad's box, #192]
        for side in ("front", "back"):
            spec = _spec(fp_id, side)
            out = tmp_path / f"{side}.kicad_pcb"
            build_pcb(spec, out, place_board=False, center_on_page=False)
            for ref, fpads in oracle.read_file_pads(out).items():
                for fpad in fpads:
                    if fpad.custom:
                        self.custom.setdefault((side, ref, fpad.num), []).append(fpad.rect)
            read: dict = {}
            for pad in _iter_file_pads(out):
                read.setdefault((pad.ref, pad.number), []).append(pad)
            circuit = parse_spec(spec)
            for *box, _net, name in _circuit_pad_boxes(circuit):
                self.stitch.setdefault((side, name), []).append(tuple(box))
            for part in circuit.parts:
                self.rows.append((side, part, {
                    num: pads for (ref, num), pads in read.items() if ref == part.ref}))


def _core_centre(core, at, rot) -> tuple[float, float]:
    """A pad-clash core's centre. A custom pad's pieces (#192) are its real
    copper: their centre is that of their box in the footprint frame, the box
    the other readers model."""
    if not isinstance(core, Pieces):
        return (core[0], core[1])
    local = [(*geom._rotate2(x - at[0], y - at[1], -rot), r)
             for pts, r in core.items for x, y in pts]
    cx = (min(u - r for u, _v, r in local) + max(u + r for u, _v, r in local)) / 2
    cy = (min(v - r for _u, v, r in local) + max(v + r for _u, v, r in local)) / 2
    ox, oy = geom._rotate2(cx, cy, rot)
    return (at[0] + ox, at[1] + oy)


def _iter_file_pads(path):
    """Every numbered pad of the board, apertures of one number kept apart
    (``analysis.pdn._parse_pads`` keys on ``(ref, number)`` and keeps one)."""
    from silkroute.core.analysis.pdn_parse import _iter_pads
    for pad in _iter_pads(sexpr.load(path), None):
        if pad.number:
            yield pad


def _check_every_reader(sides: _Sides) -> int:
    """Assert the four model readers against the file; return how many
    (part, pad) rows had copper off the pad's position."""
    moved = 0
    for side, part, by_num in sides.rows:
        rot = part.rotation_deg
        at = tuple(part.at_mm)
        where = (side, part.ref, rot)
        assert by_num, where
        shapes: dict = {}
        for num, core, radius in pad_clash.pad_shapes_world(part):
            shapes.setdefault(num, []).append((core, radius))
        positions = geom.pad_world_positions(part, at=at, rot_deg=rot)
        oblique = set(catalog_entry(part).get("pad_angles") or ())
        for num, pads in by_num.items():
            copper = sides.custom.get((side, part.ref, num)) or [pad_rect_of(p) for p in pads]
            file_boxes = [c.aabb() for c in copper]
            # 1. the stitcher's via / pad boxes
            assert _same_boxes(sides.stitch[(side, f"{part.ref}.{num}")], file_boxes), (
                where, num, sides.stitch[(side, f"{part.ref}.{num}")], file_boxes)
            # 2. the pad-collision shapes: the core is centred on the copper
            centres = [_core_centre(core, at, rot) for core, _r in shapes[num]]
            assert _same_boxes(centres, [(c.cx, c.cy) for c in copper]), (where, num)
            # 3. the placer's pad rectangle, from the pad's position. It has
            # never read a pad's own off-axis angle (``pad_angles``): not this issue.
            if num not in oblique:
                rect = geom.pad_rect_world(part, num, positions[num], rot)
                assert any(_close(rect, box) for box in file_boxes), (
                    where, num, rect, file_boxes)
            if (side, part.ref, num) in sides.custom:
                continue                    # a custom pad's box is its land, not a hole
            moved += any(math.dist((c.cx, c.cy), p.world_at) > TOL_MM
                         for c, p in zip(copper, pads, strict=True))
    return moved


def _check_netclass_rects(sides: _Sides, fp_id: str) -> None:
    """``netclass_fit._pad_rects`` is footprint-local: against the front-side
    part at rotation 0, moved to the origin. (It reads no off-axis pad angle.)"""
    entry = FOOTPRINT_CATALOG[fp_id]
    _side, part, by_num = next(
        r for r in sides.rows if r[0] == "front" and r[1].rotation_deg == 0)
    ax, ay = part.at_mm
    local: dict = {}
    for num, x0, y0, x1, y1 in netclass_fit._pad_rects(entry):
        local.setdefault(num, []).append((x0 + ax, y0 + ay, x1 + ax, y1 + ay))
    oblique = set(entry.get("pad_angles") or ())
    for num, pads in by_num.items():
        if num in oblique:
            continue
        file_rects = (sides.custom.get(("front", part.ref, num))
                      or [pad_rect_of(p) for p in pads])
        assert _same_boxes(local[num], [r.aabb() for r in file_rects]), (fp_id, num)


# --- the hand-written fixture -------------------------------------------------

@pytest.fixture
def own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(FIXTURE / "lib"))


def test_the_entry_carries_the_offset_and_the_back_entry_mirrors_it(own_library):
    parse_spec(_spec(CHIRAL, "front"))
    entry = FOOTPRINT_CATALOG[CHIRAL]
    pos = next(p for num, p, _s in entry["pads"] if num == "11")
    size = next(s for num, _p, s in entry["pads"] if num == "11")
    # (drill 0.6 (offset 0.3 0.15)) on a pad drawn at 0°
    assert entry["pad_shape_offsets"] == {"11": [(*pos, *size, 0.3, 0.15)]}
    assert pad_offsets.shape_offset(entry, "11", pos, size) == (0.3, 0.15)
    assert pad_offsets.shape_offset(entry, "1", pos, size) == (0.0, 0.0)
    # the position is untouched: a net still lands on the hole
    moved = {num: p for num, p, _s in pad_offsets.copper_pads(entry)}
    assert moved["11"] == pytest.approx((pos[0] + 0.3, pos[1] + 0.15))
    # pad 10 is custom: its copper row is its land's box (#192), not the anchor
    assert [p for p in pad_offsets.copper_pads(entry) if p[0] not in ("10", "11")] == [
        p for p in entry["pads"] if p[0] not in ("10", "11")]

    back = back_side.back_entry(entry)
    assert back["pad_shape_offsets"] == {"11": [(pos[0], -pos[1], *size, 0.3, -0.15)]}
    bpos = next(p for num, p, _s in back["pads"] if num == "11")
    assert pad_offsets.shape_offset(back, "11", bpos, size) == (0.3, -0.15)


def test_an_entry_without_an_offset_pad_is_read_as_before():
    entry = FOOTPRINT_CATALOG["SOIC-8"]
    assert "pad_shape_offsets" not in entry
    assert pad_offsets.copper_pads(entry) is entry["pads"]
    assert pad_offsets.shape_offset(entry, "1", *entry["pads"][0][1:]) == (0.0, 0.0)


@pytest.mark.parametrize("angle, want", [
    (0, (0.3, 0.15)), (90, (0.15, -0.3)), (180, (-0.3, -0.15)), (270, (-0.15, 0.3)),
    (45, ((0.3 + 0.15) / math.sqrt(2), (0.15 - 0.3) / math.sqrt(2))),
])
def test_the_offset_turns_with_the_pad_as_the_file_reader_turns_it(angle, want):
    """``R(-A)·(dx, dy)`` — the rule of ``pad_rect.file_pad_rect``, asked of that
    reader itself: a pad at the origin of an unrotated footprint."""
    from silkroute.core.pad_rect import file_pad_rect
    got = pad_offsets.local_shape_offset((0.3, 0.15), angle)
    assert got == pytest.approx(want, abs=1e-12)
    rect = file_pad_rect((0.0, 0.0, 0.0), (0.0, 0.0, float(angle)), (1.0, 1.0), (0.3, 0.15))
    assert got == pytest.approx((rect.cx, rect.cy), abs=1e-12)


def test_every_model_reader_boxes_the_fixtures_offset_pad_on_its_copper(tmp_path, own_library):
    sides = _Sides(tmp_path, CHIRAL)
    moved = _check_every_reader(sides)
    assert moved == 2 * len(ROTATIONS)          # pad 11, each side, each rotation
    _check_netclass_rects(sides, CHIRAL)


def test_without_the_offset_the_fixtures_box_is_the_whole_offset_out(tmp_path, own_library,
                                                                     monkeypatch):
    """The measurement behind the fix: the same comparison with the entry's
    offsets hidden is 0.3 mm out on the box (0.335 mm centre to centre) — so the
    equalities above are not passing on a pad that has no offset."""
    sides = _Sides(tmp_path, CHIRAL)
    entry = FOOTPRINT_CATALOG[CHIRAL]
    monkeypatch.delitem(entry, "pad_shape_offsets")
    circuit = parse_spec(_spec(CHIRAL, "front"))
    boxes = {name: tuple(box) for *box, _net, name in _circuit_pad_boxes(circuit)}
    _side, part, by_num = next(
        r for r in sides.rows if r[0] == "front" and r[1].rotation_deg == 0)
    copper = pad_rect_of(by_num["11"][0])
    assert _box_error([boxes[f"{part.ref}.11"]], [copper.aabb()]) == pytest.approx(0.3, abs=TOL_MM)
    assert math.dist((copper.cx, copper.cy), by_num["11"][0].world_at) == pytest.approx(
        math.hypot(0.3, 0.15), abs=TOL_MM)
    assert catalog_entry(part) is entry


# --- the stock library ----------------------------------------------------------

@pytest.mark.parametrize("fp_id, offset_pads, largest_mm", [_stock_param(r) for r in STOCK])
def test_stock_offset_footprints_model_and_file_agree(tmp_path, fp_id, offset_pads, largest_mm):
    sides = _Sides(tmp_path, fp_id)
    entry = FOOTPRINT_CATALOG[fp_id]
    rows = [row for rows in entry["pad_shape_offsets"].values() for row in rows]
    assert len(rows) == offset_pads
    assert max(math.hypot(dx, dy) for *_at, dx, dy in rows) == pytest.approx(
        largest_mm, abs=1e-3)
    moved = _check_every_reader(sides)
    # every (side, rotation) part has at least one number whose copper is off its hole
    assert moved >= 2 * len(ROTATIONS)
    _check_netclass_rects(sides, fp_id)
