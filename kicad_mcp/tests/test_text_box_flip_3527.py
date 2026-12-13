"""SR-3527 — a library footprint's text box on a back-side part is stored as KiCad's flip stores it.

A library ``fp_text_box`` went to the back with its corners mirrored (SR-3506)
and its ``(angle …)`` as the library wrote it. KiCad's flip leaves a text box
at ``180 - angle`` — a stock box, which has none, gets ``(angle 180)`` — so the
note in the box read turned by half a turn against KiCad's own flip of the same
footprint. A box on a side layer also missed the ``justify mirror`` the flip
sets, like any other text.

The oracle is pcbnew, the way SR-3506 and SR-3511 use it:
``fixtures/text_box_flip_3527/kicad_placed.kicad_pcb`` is the fixture
footprints placed by KiCad 10 itself at every pose in ``poses.json``
(``make_reference.py``, run under KiCad's own Python; the back poses through
the editor's Flip). The library has a box with no angle and, spelled by pcbnew,
boxes at 30°, 90°, 180° and 200°; each footprint has one box on ``Dwgs.User``
(what the stock libraries have) and one on ``F.SilkS``.

The board files are read with the SR-3506 test's own small reader.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkroute.parts.authoring.pcb import back_side

from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.pcb_writer import build_pcb
from tests import test_backside_footprint_flip_3506 as harness

FIXTURE = Path(__file__).parent / "fixtures" / "text_box_flip_3527"
POSES = json.loads((FIXTURE / "poses.json").read_text())
REFERENCE = FIXTURE / "kicad_placed.kicad_pcb"
BOXES_PER_PART = 2
BACK = [row[0] for row in POSES if row[5] == "back"]
FRONT = [row[0] for row in POSES if row[5] == "front"]
# The stock footprints that carry a text box (KiCad 10.0.0 libraries: 2 of 15,428).
STOCK = ["RF_Module:Raytac_MDBT42Q", "Sensor_Pressure:Honeywell_ABPDAN"]

_kids, _kid, _xy = harness._kids, harness._kid, harness._xy


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(FIXTURE / "lib"))


def _spec(poses=POSES) -> dict:
    return {"parts": [{"ref": ref, "value": "X", "footprint": fp_id,
                       "layer": "B.Cu" if side == "back" else "F.Cu",
                       "at_mm": [x, y], "rotation_deg": rot}
                      for ref, fp_id, x, y, rot, side in poses],
            "nets": []}


def _emit(tmp_path, poses=POSES, name="b") -> Path:
    out = tmp_path / f"{name}.kicad_pcb"
    build_pcb(_spec(poses), out, place_board=False, center_on_page=False)
    return out


def _corners(box) -> tuple:
    """The box's four corners in the footprint's frame, as one canonical ring.
    KiCad writes them as ``start`` / ``end`` or as four ``pts`` depending on
    the pose, starting from whichever corner; the rectangle is the same."""
    pts = _kid(box, "pts")
    ring = ([_xy(p) for p in _kids(pts, "xy")] if pts is not None
            else harness._rect_corners(box))
    assert len(ring) == 4, box[1]
    return harness._cyclic(ring)


def _angle(box) -> float:
    node = _kid(box, "angle")
    return (float(node[1]) if node else 0.0) % 360.0


def _justify(box) -> tuple[str, ...]:
    node = _kid(_kid(box, "effects"), "justify")
    return tuple(sorted(node[1:])) if node else ()


def _text_boxes(fp) -> list[tuple]:
    """Each text box as KiCad reads it: text, layer, corners, angle, margins,
    justification (``mirror`` included)."""
    return sorted((box[1], _kid(box, "layer")[1], _corners(box), _angle(box),
                   tuple(float(v) for v in _kid(box, "margins")[1:]), _justify(box))
                  for box in _kids(fp, "fp_text_box"))


# --- against pcbnew ----------------------------------------------------------


@pytest.fixture(scope="module")
def reference() -> dict:
    return harness._footprints(REFERENCE)


@pytest.fixture
def emitted(tmp_path) -> dict:
    return harness._footprints(_emit(tmp_path))


def test_the_reference_holds_every_pose(reference):
    assert set(reference) == {row[0] for row in POSES}
    for ref, _fp_id, x, y, rot, side in POSES:
        fp = reference[ref]
        fx, fy, frot = harness._pose(fp)
        assert (fx, fy) == (x, y) and (frot - rot) % 360 == 0, ref
        assert _kid(fp, "layer")[1] == ("B.Cu" if side == "back" else "F.Cu"), ref
        assert len(_kids(fp, "fp_text_box")) == BOXES_PER_PART, ref


@pytest.mark.parametrize("ref", BACK)
def test_back_side_text_boxes_are_what_kicads_flip_stores(emitted, reference, ref):
    assert _kid(emitted[ref], "layer")[1] == "B.Cu"
    assert _text_boxes(emitted[ref]) == _text_boxes(reference[ref]), ref


@pytest.mark.parametrize("ref", FRONT)
def test_front_side_text_boxes_are_what_pcbnew_stores(emitted, reference, ref):
    """Rotated or not: a front-side box keeps the library's corners and angle
    (pcbnew spells an off-axis one as four ``pts``, which is the same box)."""
    assert _text_boxes(emitted[ref]) == _text_boxes(reference[ref]), ref


def test_a_stock_style_box_gets_the_half_turn_at_every_rotation(emitted):
    """The issue's case: no angle in the library, ``(angle 180)`` on the back,
    whatever the part's rotation — a text box's angle is the footprint's own."""
    for ref, fp_id, *_pose, side in POSES:
        if fp_id != "Box3527:Boxes":
            continue
        angles = {_angle(b) for b in _kids(emitted[ref], "fp_text_box")}
        assert angles == ({180.0} if side == "back" else {0.0}), ref


def test_the_reference_tells_a_flipped_box_from_an_unflipped_one(reference):
    """Guard on the fixture: on every back-side part the flip changed a box."""
    front_of = {}
    for ref, fp_id, *_pose, side in POSES:
        if side == "front":
            front_of.setdefault(fp_id, ref)
    for ref, fp_id, *_pose, side in POSES:
        if side == "back":
            assert _text_boxes(reference[ref]) != _text_boxes(reference[front_of[fp_id]]), ref


def test_a_back_side_box_on_silk_is_mirrored_and_one_on_a_drawing_layer_is_not(emitted):
    for ref in BACK:
        by_layer = {_kid(b, "layer")[1]: "mirror" in _justify(b)
                    for b in _kids(emitted[ref], "fp_text_box")}
        assert by_layer == {"B.SilkS": True, "Dwgs.User": False}, ref


# --- the front side is not touched --------------------------------------------


def _library_boxes(fp_id: str) -> list[str]:
    path, _tried = lf.resolve_library_footprint_path(fp_id)
    root = harness._parse(path.read_text())
    return [json.dumps(b) for b in _kids(root, "fp_text_box")]


def _without_uuid(box) -> str:
    return json.dumps([c for c in box if not (isinstance(c, list) and c[0] == "uuid")])


@pytest.mark.parametrize("ref", FRONT)
def test_a_front_side_box_is_the_librarys_node(tmp_path, ref):
    """Front-side emission copies the library's node: only the uuid is the
    part's own (SR-3461)."""
    row = next(r for r in POSES if r[0] == ref)
    fp = harness._footprints(_emit(tmp_path, [row]))[ref]
    library = [_without_uuid(json.loads(b)) for b in _library_boxes(row[1])]
    assert [_without_uuid(b) for b in _kids(fp, "fp_text_box")] == library


# --- the transform -------------------------------------------------------------


def _box(*extra) -> list:
    import sexpdata
    S = sexpdata.Symbol
    return [S("fp_text_box"), "NOTE", [S("start"), -4, -5], [S("end"), 2, -2],
            [S("margins"), 0.1, 0.2, 0.3, 0.4], *extra, [S("layer"), "Dwgs.User"],
            [S("effects"), [S("font"), [S("size"), 1, 1]]]]


def _dumped(node) -> list:
    return harness._parse(lf._dump_node(node, 0))


@pytest.mark.parametrize("library, stored", [
    (None, "180"), (30, "150"), (90, "90"), (200, "340"), (-90, "270"),
    (22.5, "157.5"), (180, None), (-180, None), (0, "180"),
])
def test_flip_turns_a_text_box_angle_to_180_minus_it(library, stored):
    import sexpdata
    extra = [] if library is None else [[sexpdata.Symbol("angle"), library]]
    node = _box(*extra)
    back_side.flip_node(node)
    out = _dumped(node)
    angles = _kids(out, "angle")
    assert [a[1] for a in angles] == ([] if stored is None else [stored])
    if stored is not None:
        # … written where KiCad writes it: after ``margins``, before ``layer``.
        tags = [c[0] for c in out[2:]]
        assert tags.index("angle") == tags.index("layer") - 1 == tags.index("margins") + 1
    assert _xy(_kid(out, "start")) == (-4.0, 5.0) and _xy(_kid(out, "end")) == (2.0, 2.0)
    assert _kid(out, "margins")[1:] == ["0.1", "0.2", "0.3", "0.4"]


def test_flipping_twice_is_the_library_box():
    import sexpdata
    for extra in ([], [[sexpdata.Symbol("angle"), 30]], [[sexpdata.Symbol("angle"), 90]]):
        node = _box(*extra)
        before = lf._dump_node(node, 0)
        back_side.flip_node(node)
        assert lf._dump_node(node, 0) != before
        back_side.flip_node(node)
        assert lf._dump_node(node, 0) == before


# --- the stock footprints ------------------------------------------------------


@pytest.mark.parametrize("fp_id", STOCK)
def test_stock_text_boxes_get_the_flips_angle(tmp_path, monkeypatch, fp_id):
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR")
    if lf.resolve_library_footprint_path(fp_id)[0] is None:
        pytest.skip(f"{fp_id} not installed")
    library = [json.loads(b) for b in _library_boxes(fp_id)]
    assert library and all(_kid(b, "angle") is None for b in library)
    poses = [["U1", fp_id, 40, 40, 0, "front"], ["U2", fp_id, 80, 40, 150, "front"],
             ["U3", fp_id, 40, 80, 150, "back"], ["U4", fp_id, 80, 80, 180, "back"]]
    fps = harness._footprints(_emit(tmp_path, poses))
    want = sorted((b[1], _corners(b)) for b in library)
    mirrored = sorted((b[1], harness._cyclic([(x, -y + 0.0) for x, y in _corners(b)]))
                      for b in library)
    for ref, _fp_id, _x, _y, _rot, side in poses:
        boxes = _kids(fps[ref], "fp_text_box")
        assert len(boxes) == len(library), ref
        assert {_angle(b) for b in boxes} == ({180.0} if side == "back" else {0.0}), ref
        assert sorted((b[1], _corners(b)) for b in boxes) == \
            (mirrored if side == "back" else want), ref
        # A drawing-layer note is not mirrored text on either side.
        assert not any("mirror" in _justify(b) for b in boxes), ref
