"""SR-3556 — a library footprint's texts are stored at the angle pcbnew stores them.

In a ``.kicad_pcb`` the angle in a footprint text's ``(at x y angle)`` is
absolute, like a pad's: the library's angle plus the footprint's rotation. The
pass-through emitter added the rotation to pad angles only, so on a rotated
part the Reference, the Value, the Fab ``${REFERENCE}`` and every user text
were drawn at the library's angle whatever the part's rotation.

The oracle is pcbnew, the way SR-3506 and SR-3527 use it:
``fixtures/text_angle_3556/kicad_placed.kicad_pcb`` is the fixture footprints
placed by KiCad 10 itself at every pose in ``poses.json`` — front and back at
0 / 90 / 180 / 270 / 30 / 150 (``make_reference.py``, run under KiCad's own
Python; the back poses through the editor's Flip). Compared twice: the stored
text nodes, and what ``kicad-cli pcb export svg`` draws of the two boards.

The rule measured there (:mod:`silkrein.parts.authoring.pcb.text_angle`),
``a`` the library's angle and ``r`` the stored rotation:

* front: ``(a + r) mod 360``;
* back: ``(r - a + 180) mod 360``; text KiCad keeps upright (not
  ``unlocked``) is then stored 180 less when that is 180 or more, with its
  justification swapped left for right and top for bottom.

An ``fp_text_box`` is the other rule — its angle is relative to the footprint
(SR-3527) — and is pinned here beside this one so the two stay apart.

The board files are read with the SR-3506 test's own small reader.
"""
from __future__ import annotations

import collections
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import sexpdata
from silkrein.parts.authoring.pcb import back_side, text_angle

from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.pcb_writer import build_pcb
from tests import test_backside_footprint_flip_3506 as harness
from tests.conftest import seeded_footprints

FIXTURE = Path(__file__).parent / "fixtures" / "text_angle_3556"
BOX_FIXTURE = Path(__file__).parent / "fixtures" / "text_box_flip_3527"
POSES = json.loads((FIXTURE / "poses.json").read_text())
REFERENCE = FIXTURE / "kicad_placed.kicad_pcb"
REFS = [row[0] for row in POSES]
ROTATIONS = (0, 90, 180, 270, 30, 150)
# Fields pcbnew adds to every footprint it saves; the library has neither.
ADDED_BY_PCBNEW = {"Datasheet", "Description"}
STOCK_SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"

_kids, _kid = harness._kids, harness._kid
S = sexpdata.Symbol


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(FIXTURE / "lib"))


def _spec(poses=POSES) -> dict:
    # The Value is the footprint's name, as pcbnew leaves it, and the references stay where the
    # library has them (#1153).
    return {"board": {"silk_references": "library"},
            "parts": [{"ref": ref, "value": fp_id.split(":")[1], "footprint": fp_id,
                       "layer": "B.Cu" if side == "back" else "F.Cu",
                       "at_mm": [x, y], "rotation_deg": rot}
                      for ref, fp_id, x, y, rot, side in poses],
            "nets": []}


def _emit(tmp_path, poses=POSES, name="b") -> Path:
    out = tmp_path / f"{name}.kicad_pcb"
    build_pcb(_spec(poses), out, place_board=False, center_on_page=False)
    return out


def _text_nodes(fp) -> list:
    return _kids(fp, "property") + _kids(fp, "fp_text")


def _name(node) -> str:
    """A field by its name, a user text by its string."""
    return f"field:{node[1]}" if node[0] == "property" else f"text:{node[2]}"


def _flag(node, name) -> bool:
    child = _kid(node, name)
    return child is not None and (len(child) < 2 or child[1] != "no")


def _stored(node) -> tuple:
    """One text as KiCad reads it: anchor, angle, layer, justification
    (``mirror`` included), unlocked, hidden. ``(at x y)`` and ``(at x y 0)``
    are the same text."""
    at = _kid(node, "at")
    angle = float(at[3]) % 360.0 if len(at) > 3 else 0.0
    justify = _kid(_kid(node, "effects"), "justify")
    return (round(float(at[1]), 3) + 0.0, round(float(at[2]), 3) + 0.0, angle,
            _kid(node, "layer")[1], tuple(sorted(justify[1:])) if justify else (),
            _flag(node, "unlocked"), _flag(node, "hide"))


def _texts(fp) -> dict[str, tuple]:
    out = {_name(n): _stored(n) for n in _text_nodes(fp)
           if not (n[0] == "property" and n[1] in ADDED_BY_PCBNEW)}
    assert len(out) == len([n for n in _text_nodes(fp)
                            if not (n[0] == "property" and n[1] in ADDED_BY_PCBNEW)])
    return out


def _library_texts(fp_id: str) -> dict[str, tuple]:
    path, _tried = lf.resolve_library_footprint_path(fp_id)
    return _texts(harness._parse(path.read_text()))


@pytest.fixture(scope="module")
def reference() -> dict:
    return harness._footprints(REFERENCE)


@pytest.fixture
def emitted(tmp_path) -> dict:
    return harness._footprints(_emit(tmp_path))


# --- against pcbnew: the stored text ------------------------------------------


def test_the_reference_holds_every_pose(reference):
    assert set(reference) == set(REFS)
    assert {(row[1], row[4], row[5]) for row in POSES} == {
        (fp_id, rot, side) for fp_id in ("Text3556:Texts", "Text3556:Turned")
        for rot in ROTATIONS for side in ("front", "back")}
    for ref, fp_id, x, y, rot, side in POSES:
        fp = reference[ref]
        fx, fy, frot = harness._pose(fp)
        assert (fx, fy) == (x, y) and (frot - rot) % 360 == 0, ref
        assert _kid(fp, "layer")[1] == ("B.Cu" if side == "back" else "F.Cu"), ref
        assert set(_texts(fp)) == set(_library_texts(fp_id)), ref


@pytest.mark.parametrize("ref", REFS)
def test_texts_are_what_pcbnew_stores(emitted, reference, ref):
    ours, kicad = _texts(emitted[ref]), _texts(reference[ref])
    # The Reference and Value strings are the part's own on both boards.
    assert ours == kicad, {k: (ours.get(k), kicad[k]) for k in kicad if ours.get(k) != kicad[k]}


def test_the_reference_covers_every_kind_of_text(reference):
    """Guard on the fixture: the comparison above is of fields and user texts,
    shown and hidden, upright and unlocked, centred and justified, on side,
    drawing and comment layers — and the back poses did fold some of them."""
    stored = [t for ref in REFS for t in _texts(reference[ref]).values()]
    assert any(t[5] for t in stored) and any(not t[5] for t in stored)      # unlocked
    assert any(t[6] for t in stored) and any(not t[6] for t in stored)      # hidden
    assert {"F.SilkS", "B.SilkS", "F.Fab", "B.Fab", "Dwgs.User", "Cmts.User"} <= {
        t[3] for t in stored}
    assert any(t[2] % 90 for t in stored)
    front = {row[1]: _texts(reference[row[0]]) for row in POSES if row[4:] == [0, "front"]}
    swapped = 0
    for ref, fp_id, *_pose, side in POSES:
        if side != "back":
            continue
        for name, text in _texts(reference[ref]).items():
            was = set(front[fp_id][name][4]) - {"mirror"}
            swapped += (set(text[4]) - {"mirror"}) != was
    assert swapped >= 6


@pytest.mark.parametrize("ref", REFS)
def test_the_rule(emitted, ref):
    """The measured rule, spelled out against the library's own angles."""
    _ref, fp_id, _x, _y, rot, side = next(r for r in POSES if r[0] == ref)
    library = _library_texts(fp_id)
    for name, got in _texts(emitted[ref]).items():
        lib = library[name]
        if side == "front":
            assert got[2] == (lib[2] + rot) % 360.0, (ref, name)
            assert got[:2] == lib[:2] and got[3:] == lib[3:], (ref, name)
            continue
        want = (rot - lib[2] + 180.0) % 360.0
        folded = not lib[5] and want >= 180.0      # kept upright
        assert got[2] == (want - 180.0 if folded else want), (ref, name)
        assert got[:2] == (lib[0], -lib[1] + 0.0), (ref, name)
        assert got[3] == back_side.swap_side_layer(lib[3]), (ref, name)
        swap = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
        justify = {swap.get(j, j) if folded else j for j in lib[4]} - {"mirror"}
        if got[3].startswith("B."):
            justify.add("mirror")
        assert set(got[4]) == justify, (ref, name)


@pytest.mark.parametrize("rot", ROTATIONS)
def test_a_reference_turns_with_its_part(emitted, rot):
    """The issue's first row: a Reference the library draws at 0 is stored at
    the part's rotation — on the back at 180 more, which the upright fold
    brings back under 180."""
    for ref, fp_id, _x, _y, r, side in POSES:
        if r == rot and fp_id == "Text3556:Texts":
            want = rot if side == "front" else rot % 180
            assert _texts(emitted[ref])["field:Reference"][2] == want, ref


# --- against pcbnew: the drawing ----------------------------------------------

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
_LAYERS = "F.SilkS,B.SilkS,F.Fab,B.Fab,Dwgs.User,Cmts.User"
_SHAPE = re.compile(r"<(?:path|circle|rect|polyline|polygon)\b[^>]*>")
_NUMBER = re.compile(r"-?\d+\.\d+")


def _strokes(pcb: Path, out: Path) -> collections.Counter:
    """Every drawn element of the board's text and graphic layers, as a
    multiset (coordinates to 10 µm)."""
    subprocess.run(["kicad-cli", "pcb", "export", "svg", "--layers", _LAYERS,
                    "--exclude-drawing-sheet", "--page-size-mode", "0",
                    "--black-and-white", "-o", str(out), str(pcb)],
                   check=True, capture_output=True, timeout=180)
    return collections.Counter(
        _NUMBER.sub(lambda m: f"{float(m.group(0)):.2f}", shape)
        for shape in _SHAPE.findall(out.read_text()))


@needs_cli
def test_kicad_draws_the_two_boards_alike(tmp_path):
    ours = _strokes(_emit(tmp_path), tmp_path / "ours.svg")
    kicad = _strokes(REFERENCE, tmp_path / "kicad.svg")
    assert sum(kicad.values()) > 5000
    differing = (ours - kicad) + (kicad - ours)
    assert not differing, (sum(differing.values()), sum(kicad.values()))


@needs_cli
def test_the_drawing_tells_a_turned_text_from_one_that_is_not(tmp_path, monkeypatch):
    """Guard on the comparison: with the rotation left off the text angles
    (what was emitted before), the same drawing check fails."""
    monkeypatch.setattr(text_angle, "store_text_angle", lambda node, brot, *, back: None)
    ours = _strokes(_emit(tmp_path), tmp_path / "ours.svg")
    kicad = _strokes(REFERENCE, tmp_path / "kicad.svg")
    assert sum(((ours - kicad) + (kicad - ours)).values()) > 1000


# --- what does not move --------------------------------------------------------


def _without_uuid(node) -> str:
    return json.dumps([c for c in node if not (isinstance(c, list) and c[0] == "uuid")])


@pytest.mark.parametrize("fp_id", ["Text3556:Texts", "Text3556:Turned"])
def test_a_front_side_part_at_rotation_0_keeps_the_librarys_nodes(tmp_path, fp_id):
    """Only the uuid (SR-3461) and the Reference / Value strings are the part's."""
    row = next(r for r in POSES if r[1] == fp_id and r[4:] == [0, "front"])
    fp = harness._footprints(_emit(tmp_path, [row]))[row[0]]
    path, _tried = lf.resolve_library_footprint_path(fp_id)
    library = harness._parse(path.read_text())
    for node in _kids(library, "property"):
        if node[1] == "Reference":
            node[2] = row[0]
    assert [_without_uuid(n) for n in _text_nodes(fp)] == \
        [_without_uuid(n) for n in _text_nodes(library)]


def test_a_text_box_keeps_the_footprint_relative_rule(tmp_path, monkeypatch):
    """SR-3527's rule beside this one, on the same parts: the Reference of a
    rotated part is stored at the rotation, its text boxes at the library's
    angle on the front and ``180 - angle`` on the back, whatever the rotation."""
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(BOX_FIXTURE / "lib"))
    poses = [["U1", "Box3527:Boxes", 40, 40, 30, "front"],
             ["U2", "Box3527:Boxes90", 80, 40, 150, "front"],
             ["U3", "Box3527:Boxes", 40, 80, 30, "back"],
             ["U4", "Box3527:Boxes90", 80, 80, 150, "back"]]
    fps = harness._footprints(_emit(tmp_path, poses))
    box_angles = {ref: {(float(_kid(b, "angle")[1]) if _kid(b, "angle") else 0.0)
                        for b in _kids(fps[ref], "fp_text_box")} for ref in fps}
    assert box_angles == {"U1": {0.0}, "U2": {90.0}, "U3": {180.0}, "U4": {90.0}}
    reference_angles = {ref: _texts(fps[ref])["field:Reference"][2] for ref in fps}
    assert reference_angles == {"U1": 30.0, "U2": 150.0, "U3": 30.0, "U4": 150.0}


# --- the transform -------------------------------------------------------------


def _text(angle=None, *, tag="fp_text", layer="F.SilkS", justify=(), unlocked=False) -> list:
    at = [S("at"), 1, 2] + ([] if angle is None else [angle])
    effects = [S("effects"), [S("font"), [S("size"), 1, 1]]]
    if justify:
        effects.append([S("justify"), *(S(j) for j in justify)])
    head = [S("property"), "Reference", "U1"] if tag == "property" else [S(tag), S("user"), "x"]
    return [*head, at, *([[S("unlocked"), S("yes")]] if unlocked else []),
            [S("layer"), layer], effects]


def _at(node) -> list[str]:
    return _kid(harness._parse(lf._dump_node(node, 0)), "at")[1:]


def _justify(node) -> list[str]:
    found = _kid(_kid(harness._parse(lf._dump_node(node, 0)), "effects"), "justify")
    return found[1:] if found else []


@pytest.mark.parametrize("library, rot, stored", [
    (0, 150, "150"), (90, 150, "240"), (180, 150, "330"), (None, 90, "90"),
    (270, 90, None), (90, 270, None), (200, 180, "20"), (22.5, 45, "67.5"),
    (0, -90, "270"), (-90, 0, "-90"), (30, 0, "30"), (None, 0, None),
])
def test_front_adds_the_rotation(library, rot, stored):
    """In [0, 360), left out at 0; at rotation 0 the node is not rewritten."""
    for tag in ("fp_text", "property"):
        node = _text(library, tag=tag, justify=("left",), unlocked=True)
        text_angle.store_text_angle(node, rot, back=False)
        assert _at(node) == ["1", "2"] + ([] if stored is None else [stored]), tag
        assert _justify(node) == ["left"], tag


@pytest.mark.parametrize("library, rot, unlocked, stored, swapped", [
    (0, 0, False, None, True),          # 180, folded to 0
    (0, 0, True, "180", False),
    (90, 0, False, "90", False),
    (270, 0, False, "90", True),        # 270, folded
    (270, 0, True, "270", False),
    (30, 0, False, "150", False),
    (200, 0, False, "160", True),       # 340, folded
    (0, 90, False, "90", True),         # 270, folded
    (0, 180, False, None, False),
    (0, 150, False, "150", True),       # 330, folded
    (90, 150, False, "60", True),       # 240, folded
    (45, 30, True, "165", False),
    (None, 30, True, "210", False),
])
def test_back_is_the_flip_then_the_rotation_then_the_fold(library, rot, unlocked, stored, swapped):
    node = _text(library, justify=("left", "bottom"), unlocked=unlocked)
    back_side.flip_node(node)
    text_angle.store_text_angle(node, rot, back=True)
    assert _at(node) == ["1", "-2"] + ([] if stored is None else [stored])
    assert _justify(node) == (["right", "top", "mirror"] if swapped
                              else ["left", "bottom", "mirror"])


def test_a_centred_text_has_no_justification_to_swap():
    node = _text(0)
    back_side.flip_node(node)
    text_angle.store_text_angle(node, 90, back=True)
    assert _at(node) == ["1", "-2", "90"] and _justify(node) == ["mirror"]


def test_a_text_box_is_not_this_rule():
    box = [S("fp_text_box"), "NOTE", [S("start"), -4, -5], [S("end"), 2, -2],
           [S("angle"), 30], [S("layer"), "Dwgs.User"]]
    before = lf._dump_node(box, 0)
    text_angle.store_text_angle(box, 150, back=False)
    text_angle.store_text_angle(box, 150, back=True)
    assert lf._dump_node(box, 0) == before
    pad = [S("pad"), "1", S("smd"), S("rect"), [S("at"), 1, 2, 90]]
    text_angle.store_text_angle(pad, 150, back=False)
    assert pad[4][1:] == [1, 2, 90]


def test_kicad_7_spells_unlocked_inside_at():
    node = [S("fp_text"), S("user"), "x", [S("at"), 1, 2, 270, S("unlocked")],
            [S("layer"), "B.SilkS"], [S("effects"), [S("font"), [S("size"), 1, 1]]]]
    assert not text_angle.is_kept_upright(node)
    text_angle.store_text_angle(node, 0, back=True)
    assert _at(node) == ["1", "2", "270", "unlocked"]
    assert text_angle.is_kept_upright(_text(0))
    assert not text_angle.is_kept_upright(_text(0, unlocked=True))


# --- the ingested footprint's Fab texts (the catalog emitter's pass-through) ----

_INGESTED = "t3556:ingested"
_INGESTED_ENTRY = {
    "pads": [("1", (-1.0, 0.0), (0.8, 1.2)), ("2", (1.0, 0.0), (0.8, 1.2))],
    "attr": "smd",
    "namespace": "kicad_mcp:T3556_INGESTED",
    "fab_source_text": [
        ('(fp_text user "${REFERENCE}" (at 0 0.5 90) (layer "F.Fab")'
         ' (effects (font (size 0.5 0.5) (thickness 0.08))))'),
        ('(fp_text user "NOTE" (at 0 -2 0) (unlocked yes) (layer "F.Fab")'
         ' (effects (font (size 0.5 0.5) (thickness 0.08)) (justify left)))'),
    ],
}


@pytest.mark.parametrize("rot, side, reference, note", [
    (0, "front", (0.0, 0.5, 90.0, ()), (0.0, -2.0, 0.0, ("left",))),
    (150, "front", (0.0, 0.5, 240.0, ()), (0.0, -2.0, 150.0, ("left",))),
    (270, "front", (0.0, 0.5, 0.0, ()), (0.0, -2.0, 270.0, ("left",))),
    (0, "back", (0.0, -0.5, 90.0, ("mirror",)), (0.0, 2.0, 180.0, ("left", "mirror"))),
    (150, "back", (0.0, -0.5, 60.0, ("mirror",)), (0.0, 2.0, 330.0, ("left", "mirror"))),
])
def test_an_ingested_footprints_fab_texts_follow_the_same_rule(tmp_path, rot, side,
                                                               reference, note):
    with seeded_footprints(_INGESTED):
        pcb_writer.FOOTPRINT_CATALOG[_INGESTED] = dict(_INGESTED_ENTRY)
        out = tmp_path / "ingested.kicad_pcb"
        build_pcb({"parts": [{"ref": "U1", "value": "x", "footprint": _INGESTED,
                              "layer": "B.Cu" if side == "back" else "F.Cu",
                              "at_mm": [40, 40], "rotation_deg": rot}], "nets": []},
                  out, place_board=False, center_on_page=False)
    texts = {n[2]: _stored(n) for n in _kids(harness._footprints(out)["U1"], "fp_text")}
    fab = "B.Fab" if side == "back" else "F.Fab"
    assert texts["${REFERENCE}"][:5] == (*reference[:3], fab, reference[3])
    assert texts["NOTE"][:5] == (*note[:3], fab, note[3])


# --- the stock footprint of the issue -------------------------------------------


def test_the_issues_soic_8(tmp_path, monkeypatch):
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR")
    if lf.resolve_library_footprint_path(STOCK_SOIC)[0] is None:
        pytest.skip(f"{STOCK_SOIC} not installed")
    poses = [["U1", STOCK_SOIC, 40, 40, 0, "front"], ["U2", STOCK_SOIC, 80, 40, 150, "front"],
             ["U3", STOCK_SOIC, 40, 80, 150, "back"]]
    fps = harness._footprints(_emit(tmp_path, poses))
    library = _library_texts(STOCK_SOIC)
    assert library["field:Reference"][:3] == (0.0, -3.4, 0.0)
    assert library["text:${REFERENCE}"][:3] == (0.0, 0.0, 90.0)
    assert _texts(fps["U1"]) == {**library, "field:Reference": library["field:Reference"]}
    front, back = _texts(fps["U2"]), _texts(fps["U3"])
    # pcbnew 10.0.0, from the issue: (at 0 -3.4 150), (at 0 0 240); back (at 0 3.4 150), (at 0 0 60)
    assert front["field:Reference"][:3] == (0.0, -3.4, 150.0)
    assert front["text:${REFERENCE}"][:3] == (0.0, 0.0, 240.0)
    assert back["field:Reference"][:3] == (0.0, 3.4, 150.0)
    assert back["text:${REFERENCE}"][:3] == (0.0, 0.0, 60.0)
