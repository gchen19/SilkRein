"""#192 — the readers before the board exists see a ``custom`` pad's copper.

Since #183 a custom pad's primitives reach the board, but the pad-on-pad test
(:mod:`pad_clash`), the placer's envelope and pad box (:mod:`footprint_geom`),
the stitching-via pad boxes and the net-class fit read the catalog entry's
``pads`` row — the ANCHOR, a 0.4 mm disc on the VQFN-HR-10 comb pad 8 (0.96 x 2.1 mm of
copper). A neighbour's pad could sit on the comb with no refusal.

The oracle for the shape is the board reader itself: the emitted board, read
by :func:`silkrein.core.pad_copper.iter_file_pad_copper` (SR-3462, measured
against KiCad's DRC), must hold copper at exactly the points the pre-board
pieces do — catalog path and library path, front and back, at a quarter turn
and an odd angle.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from silkrein.core.pad_copper import iter_file_pad_copper
from silkrein.layout.authoring.pcb import footprint_geom, pad_clash, stitching
from silkrein.layout.authoring.pcb.pad_pieces import (
    Pieces,
    box_pieces,
    pieces_from_shapes,
    pieces_gap,
)
from silkrein.parts.authoring.library_footprint import build_catalog_entry
from silkrein.parts.authoring.pcb.custom_pad import KEY
from silkrein.parts.authoring.pcb.pad_offsets import copper_pads, pad_angle

from kicad_mcp import sexpr
from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.netclass_fit import _pad_rects
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, register_footprint
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.test_custom_pad_primitives_183 import _MOD

# One square 0.1 mm probe pad, no courtyard: a neighbour to drop on the land.
_PROBE = {"pads": [("1", (0.0, 0.0), (0.1, 0.1))], "attr": "smd",
          "namespace": "Probe192"}


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "libs"
    (root / "T192.pretty").mkdir(parents=True)
    mod = root / "T192.pretty" / "Comb183.kicad_mod"
    mod.write_text(_MOD)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(root))
    return mod


@pytest.fixture
def comb(tmp_path):
    """The VQFN-HR-10 (tps56a37) entry the bundled generator draws: pad 8 is
    a 0.4 mm anchor under a 16-point comb polygon. Its drawn boxes are taken off,
    so the envelope is the pads alone (the courtyard would hide the question)."""
    from silkrein.parts.footprints.land_patterns_ti import vqfn_hr10_rpa0010a

    mod = tmp_path / "VQFN-HR-10_RPA.kicad_mod"
    vqfn_hr10_rpa0010a().write(mod)
    entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
    for key in ("courtyard_bbox", "body_bbox", "fab_source_text"):
        entry.pop(key, None)
    register_footprint("Comb192", entry)
    register_footprint("Probe192", dict(_PROBE))
    return entry


def _parts(rows):
    spec = {"parts": [{"ref": r, "value": "X", "footprint": fp, "pcb_at_mm": list(at),
                       "pcb_rotation_deg": rot, "layer": f"{side}.Cu"}
                      for r, fp, at, rot, side in rows],
            "nets": []}
    return {p.ref: p for p in parse_spec(spec).parts}


def _comb_pad8(entry):
    """Pad 8's ``pads`` row (the anchor) and its copper box, read off the
    entry's primitive polygon itself — not through any reader under test."""
    row = next(r for r in entry["pads"] if r[0] == "8")
    (x, y, _opts, prims), = entry[KEY]["8"]
    pts = sexpr.first(sexpr.loads(prims)[1], "pts")[1:]
    xs, ys = [x + p[1] for p in pts], [y + p[2] for p in pts]
    box = ("8", ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2),
           (max(xs) - min(xs), max(ys) - min(ys)))
    return row, box


def _shape(part, name):
    return next((c, r) for n, c, r in pad_clash.pad_shapes_world(part) if n == name)


# --- pad_clash ---------------------------------------------------------------


def test_a_neighbour_on_the_comb_is_refused(comb):
    """A probe pad 0.8 mm along the comb from its anchor: shared copper. On the
    anchor alone (main before #192) the two were 0.55 mm APART."""
    (_n, (ax, ay), _s), _box = _comb_pad8(comb)
    parts = _parts([("U1", "Comb192", (50.0, 50.0), 0.0, "F"),
                    ("P1", "Probe192", (50.0 + ax, 50.0 + ay + 0.8), 0.0, "F")])
    u8, p1 = _shape(parts["U1"], "8"), _shape(parts["P1"], "1")
    assert isinstance(u8[0], Pieces)
    assert pad_clash.pad_contact(u8, p1) == pad_clash.INTERPENETRATING


@pytest.mark.parametrize("rot", [0.0, 90.0, 180.0, 33.0])
def test_the_comb_turns_with_its_footprint(comb, rot):
    """The same probe, carried round the footprint origin with it."""
    (_n, (ax, ay), _s), _box = _comb_pad8(comb)
    off = footprint_geom._rotate2(ax, ay + 0.8, rot)
    parts = _parts([("U1", "Comb192", (50.0, 50.0), rot, "F"),
                    ("P1", "Probe192", (50.0 + off[0], 50.0 + off[1]), 0.0, "F")])
    assert pad_clash.pad_contact(_shape(parts["U1"], "8"),
                                 _shape(parts["P1"], "1")) == pad_clash.INTERPENETRATING


def test_a_neighbour_in_a_notch_of_the_comb_is_not_refused(comb):
    """The real shape, not its bounding box: a point inside the comb's box with
    no copper under it is apart from the pad, and its gap is the distance to
    the nearest tooth."""
    _anchor, (_m, (cx, cy), (w, h)) = _comb_pad8(comb)
    parts = _parts([("U1", "Comb192", (0.0, 0.0), 0.0, "F")])
    u8 = _shape(parts["U1"], "8")
    tiny = 0.002
    found = None
    for i in range(1, 60):
        for j in range(1, 30):
            x, y = cx - w / 2 + w * i / 60, cy - h / 2 + h * j / 30
            probe = (box_pieces([(x - tiny, y - tiny), (x + tiny, y - tiny),
                                 (x + tiny, y + tiny), (x - tiny, y + tiny)], 0.0), 0.0)
            gap = pad_clash.pad_gap(u8, probe)
            if gap > 0.05:
                found = (x, y, gap)
                break
        if found:
            break
    assert found is not None, "the comb's bounding box has no notch: wrong shape?"


def test_two_plain_pads_keep_the_box_arithmetic():
    """Pads without primitives take the pre-#192 path, to the bit."""
    a = ((0.0, 0.0, 0.5, 0.25, 0.0), 0.1)
    b = ((1.5, 0.0, 0.5, 0.25, 0.0), 0.1)
    assert pad_clash.pad_gap(a, b) == pytest.approx(1.5 - 1.0 - 0.2)


def test_pieces_gap_of_two_boxes_matches_the_box_arithmetic():
    """The convex-piece gap agrees with the oriented-box gap, apart and
    overlapping, at 0° and at 30°."""
    for th in (0.0, 30.0):
        for dx, dy in ((2.0, 0.3), (0.4, 0.1), (0.0, 0.0), (0.9, 0.9), (1.2, -0.2)):
            a = (0.0, 0.0, 0.6, 0.3, th)
            b = (dx, dy, 0.4, 0.2, 0.0)
            want = pad_clash.pad_gap((a, 0.05), (b, 0.02))
            got = pieces_gap(box_pieces(pad_clash._corners(a), 0.05),
                             box_pieces(pad_clash._corners(b), 0.02))
            assert got == pytest.approx(want, abs=1e-9), (th, dx, dy)


# --- the board reader is the oracle ------------------------------------------


@pytest.mark.parametrize("turn", [0.0, 30.0, 90.0])
@pytest.mark.parametrize(
    ("half", "gap"), [((0.0, 0.0), 98.5), ((0.0, 1.0), 98.5), ((1.0, 1.0), None)],
    ids=["round", "oval", "box"])
def test_a_custom_pad_is_as_far_from_a_round_pad_as_it_is(half, gap, turn):
    """#1194: a round pad's core is one point, which read as a polygon that holds every point."""
    land = pieces_from_shapes([("polygon", ([(0, 0), (1, 0), (0, 1)],))], lambda x, y: (x, y))
    core = pad_clash.core_box(100.0, 0.0, *half, 0.0)
    got = pad_clash.pad_gap((land, 0.0), (core, 0.5))
    assert got == pytest.approx(gap if gap else 97.5)
    there = pad_clash.core_box(0.2, 0.2, *half, turn)
    assert pad_clash.pad_contact((land, 0.0), (there, 0.5)) == pad_clash.INTERPENETRATING
    away = pad_clash.core_box(100.0, 0.0, *half, turn)
    assert pad_clash.pad_contact((land, 0.0), (away, 0.5)) == pad_clash.APART


def _board_pads(path: Path) -> dict:
    return {str(pad[1]): pc for _fp, pad, pc in iter_file_pad_copper(sexpr.load(path))}


def _probe_gap(pieces, x, y) -> float:
    return pieces_gap(pieces, box_pieces([(x, y)], 0.0))


@pytest.mark.parametrize("side", ["F", "B"])
@pytest.mark.parametrize("rot", [0.0, 90.0, 33.0])
@pytest.mark.parametrize("path", ["catalog", "library"])
def test_pieces_hold_copper_where_the_board_does(lib, tmp_path, path, rot, side):
    """Every grid point round pads 2, 3 and 4 of ``Comb183`` (a 90° pad with a
    comb, a rect and a disc; a stroked triangle; a rect at a 30° pad angle):
    the pre-board pieces and the emitted board's :class:`PadCopper` give the
    same distance to the copper."""
    if path == "catalog":
        entry, _ = footprint_to_catalog_entry(parse_kicad_mod(lib))
        register_footprint("Comb192_cat", entry)
        fp = "Comb192_cat"
    else:
        fp = "T192:Comb183"
    at = (100.0, 80.0)
    out = tmp_path / "b.kicad_pcb"
    build_pcb({"parts": [{"ref": "U1", "value": "X", "footprint": fp, "pcb_at_mm": list(at),
                          "pcb_rotation_deg": rot, "layer": f"{side}.Cu"}],
               "nets": [{"name": f"N{i}", "nodes": [["U1", str(i)]]} for i in range(1, 5)]},
              out, place_board=False, center_on_page=False)
    board = _board_pads(out)
    part = _parts([("U1", fp, at, rot, side)])["U1"]
    shapes = {n: c for n, c, _r in pad_clash.pad_shapes_world(part)}
    for num in ("2", "3", "4"):
        pieces = shapes[num]
        assert isinstance(pieces, Pieces), num
        x0, y0, x1, y1 = pieces.box
        checked = 0
        for i in range(-4, 45):
            for j in range(-4, 45):
                x = x0 + (x1 - x0) * i / 40
                y = y0 + (y1 - y0) * j / 40
                want = board[num].distance(x, y)
                got = max(_probe_gap(pieces, x, y), 0.0)
                assert got == pytest.approx(want, abs=1e-6), (num, x, y)
                checked += 1
        assert checked == 49 * 49


def test_the_library_entry_carries_the_catalog_rows(lib):
    """#192 item 1: the library entry has the same ``pad_primitives``."""
    cat, _ = footprint_to_catalog_entry(parse_kicad_mod(lib))
    libe = build_catalog_entry("T192:Comb183", lib)
    assert libe[KEY] == cat[KEY]
    # pad 4's own 30° is inside its primitives and anchor: not turned twice
    assert libe["pad_angles"]["4"] == pytest.approx(30.0)
    assert pad_angle(libe, "4") == 0.0
    assert pad_angle({"pad_angles": {"9": 45.0}, "pads": []}, "9") == 45.0


# --- the box readers -----------------------------------------------------------


def test_copper_pads_is_the_union_box(comb):
    (_n, _pos, size), (_m, centre, box) = _comb_pad8(comb)
    assert size == (0.4, 0.4)
    assert box == pytest.approx((0.955, 2.1), abs=1e-6)
    _k, got_centre, got_box = next(r for r in copper_pads(comb) if r[0] == "8")
    assert got_box == pytest.approx(box, abs=1e-9)
    assert got_centre == pytest.approx(centre, abs=1e-9)


def test_the_envelope_covers_the_comb(comb):
    """The placer's envelope reaches the comb's far edge, not its anchor. Pad 8
    alone, so no other pad's box covers the comb for it."""
    row, (_m, (cx, cy), (w, h)) = _comb_pad8(comb)
    register_footprint("Comb192_pad8", {"pads": [row], KEY: {"8": comb[KEY]["8"]},
                                        "attr": "smd", "namespace": "Comb192_pad8"})
    part = _parts([("U1", "Comb192_pad8", (50.0, 50.0), 0.0, "F")])["U1"]
    x0, y0, x1, y1 = footprint_geom._envelope_raw_rect(part, 0.0)
    assert x0 <= cx - w / 2 + 1e-9 and x1 >= cx + w / 2 - 1e-9
    assert y0 <= cy - h / 2 + 1e-9 and y1 >= cy + h / 2 - 1e-9


@pytest.mark.parametrize("rot", [0.0, 90.0])
def test_pad_rect_world_is_the_union_box(comb, rot):
    _anchor, (_m, (cx, cy), (w, h)) = _comb_pad8(comb)
    part = _parts([("U1", "Comb192", (50.0, 50.0), rot, "F")])["U1"]
    centre = footprint_geom.pad_world_positions(part, at=(50.0, 50.0), rot_deg=rot)["8"]
    x0, y0, x1, y1 = footprint_geom.pad_rect_world(part, "8", centre, rot)
    want_w, want_h = (w, h) if rot == 0.0 else (h, w)
    assert (x1 - x0, y1 - y0) == pytest.approx((want_w, want_h), abs=1e-9)
    ox, oy = footprint_geom._rotate2(cx, cy, rot)
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((50.0 + ox, 50.0 + oy), abs=1e-9)


def test_stitching_and_netclass_boxes_are_the_union_box(comb):
    _anchor, (_m, (cx, _cy), (w, h)) = _comb_pad8(comb)
    spec = {"parts": [{"ref": "U1", "value": "X", "footprint": "Comb192",
                       "pcb_at_mm": [50.0, 50.0]}],
            "nets": [{"name": "SW", "nodes": [["U1", "8"]]}]}
    boxes = {b[5]: b[:4] for b in stitching._circuit_pad_boxes(parse_spec(spec))}
    x0, y0, x1, y1 = boxes["U1.8"]
    assert (x1 - x0, y1 - y0) == pytest.approx((w, h), abs=1e-9)
    rects = {r[0]: r[1:] for r in _pad_rects(comb)}
    rx0, ry0, rx1, ry1 = rects["8"]
    assert (rx1 - rx0, ry1 - ry0) == pytest.approx((w, h), abs=1e-9)
    assert math.isclose((rx0 + rx1) / 2, cx, abs_tol=1e-9)


def test_the_net_neck_is_not_the_anchor(comb):
    """SR-546's neck default (the narrowest pad on the net) read the anchor (0.4 mm here)."""
    from silkrein.layout.authoring.net_settings import _pad_neck_resolver

    spec = {"parts": [{"ref": "U1", "value": "X", "footprint": "Comb192",
                       "pcb_at_mm": [50.0, 50.0]}],
            "nets": [{"name": "SW", "nodes": [["U1", "8"]]}]}
    neck = _pad_neck_resolver(parse_spec(spec))("SW")
    assert neck == pytest.approx(0.955, abs=1e-6)
