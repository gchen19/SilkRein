"""SR-3506 — a part the placer moves to the back keeps the area it was packed in.

Three placer paths decide a part's side AFTER it has been packed as a
front-side part: a ``side="opposite"`` companion, ``relocate_backside``, and
the enclosure head-room flip. Each "keeps the part's 2-D pose and flips its
layer". That was exact while a back-side part was emitted un-mirrored. Now
that a back-side footprint is stored the way KiCad's flip stores it, the same
``(at, rotation)`` on the back is the footprint mirrored about its own local
x axis through the ORIGIN — and a footprint whose body is not centred on its
origin (a pin header, a DIP, an off-centre courtyard) would swing out of the
room the placer cleared for it.

``footprint_geom.back_pose_in_place`` picks the back-side pose that occupies
the packed envelope exactly, moving as few pads as a mirror allows.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_score import BoardScore
from kicad_mcp.authoring.pcb.placer_types import BoardPlacement
from kicad_mcp.authoring.pcb_writer import parse_spec

LIB = Path(__file__).parent / "fixtures" / "backside_flip_3506" / "lib"
CHIRAL = "Flip3506:Chiral"          # courtyard centre 0.35, -0.15 off the origin
FOOTPRINTS = ["0603", "0402", "SOT-23-6", "SOIC-8", "SOT-223", "QFN-16", CHIRAL]


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(LIB))


def _part(fp: str, layer: str = "F.Cu"):
    spec = {"parts": [{"ref": "U1", "value": "X", "footprint": fp, "layer": layer,
                       "at_mm": [40, 30]}], "nets": []}
    return parse_spec(spec).parts[0]


def _winding(pts: dict) -> int:
    seq = [pts[k] for k in sorted((k for k in pts if k.isdigit()), key=int)]
    if len(seq) < 3:
        return 0
    area = sum(seq[i][0] * seq[(i + 1) % len(seq)][1]
               - seq[(i + 1) % len(seq)][0] * seq[i][1] for i in range(len(seq)))
    return 0 if abs(area) < 1e-9 else (1 if area > 0 else -1)


@pytest.mark.parametrize("fp", FOOTPRINTS)
@pytest.mark.parametrize("rot", [0.0, 90.0, 180.0, 270.0])
def test_the_back_pose_occupies_the_packed_envelope(fp, rot):
    front = _part(fp)
    at = (40.0, 30.0)
    packed = geom.courtyard_rect_world(front, at=at, rot_deg=rot)
    back_at, back_rot = geom.back_pose_in_place(front, at=at, rot_deg=rot)
    back = replace(front, layer="B.Cu")
    placed = geom.courtyard_rect_world(back, at=back_at, rot_deg=back_rot)
    assert placed == pytest.approx(packed, abs=1e-9)
    # … and it is the mirror image: the pads now wind the other way round as
    # drawn, which is the same way round seen from the side it is mounted on.
    was = _winding(geom.pad_world_positions(front, at=at, rot_deg=rot))
    now = _winding(geom.pad_world_positions(back, at=back_at, rot_deg=back_rot))
    assert now == -was


@pytest.mark.parametrize("fp", ["0603", "0402"])
@pytest.mark.parametrize("rot", [0.0, 90.0, 180.0, 270.0])
def test_a_chip_passive_does_not_move_at_all(fp, rot):
    """What every late flip has been so far (a boot cap, a strap resistor, an
    under-BGA decoupler): same pose, and each pad where the placer put it."""
    front = _part(fp)
    at = (40.0, 30.0)
    assert geom.back_pose_in_place(front, at=at, rot_deg=rot) == (at, rot)
    back = replace(front, layer="B.Cu")
    assert geom.pad_world_positions(back, at=at, rot_deg=rot) == \
        geom.pad_world_positions(front, at=at, rot_deg=rot)


def test_an_off_centre_footprint_is_mirrored_about_its_body_not_its_origin():
    front = _part(CHIRAL)
    at = (40.0, 30.0)
    back = replace(front, layer="B.Cu")
    packed = geom.courtyard_rect_world(front, at=at, rot_deg=0.0)
    naive = geom.courtyard_rect_world(back, at=at, rot_deg=0.0)
    assert max(abs(a - b) for a, b in zip(naive, packed, strict=True)) > 0.2
    back_at, back_rot = geom.back_pose_in_place(front, at=at, rot_deg=0.0)
    assert (back_at, back_rot) != (at, 0.0)


def test_apply_to_gives_a_late_flipped_part_that_pose():
    circuit = parse_spec({"parts": [
        {"ref": "U1", "value": "X", "footprint": CHIRAL, "at_mm": [40, 30]},
        {"ref": "U2", "value": "X", "footprint": CHIRAL, "at_mm": [60, 30], "layer": "B.Cu"},
        {"ref": "C1", "value": "X", "footprint": "0603", "at_mm": [80, 30]},
        {"ref": "U3", "value": "X", "footprint": CHIRAL, "at_mm": [90, 30]},
    ], "nets": []})
    positions = {"U1": (40.0, 30.0), "U2": (60.0, 30.0), "C1": (80.0, 30.0), "U3": (90.0, 30.0)}
    rotations = {"U1": 90.0, "U2": 90.0, "C1": 270.0, "U3": 90.0}
    placement = BoardPlacement(positions=positions, rotations=rotations,
                               outline_bbox=(0.0, 0.0, 120.0, 60.0), score=BoardScore(),
                               backside_refs=frozenset({"U1", "U2", "C1"}))
    by_ref = {p.ref: p for p in placement.apply_to(circuit).parts}
    front_u1 = next(p for p in circuit.parts if p.ref == "U1")
    want_at, want_rot = geom.back_pose_in_place(front_u1, at=positions["U1"], rot_deg=90.0)
    assert by_ref["U1"].layer == "B.Cu"
    assert by_ref["U1"].pcb_at_mm == pytest.approx(want_at)
    assert by_ref["U1"].pcb_rotation_deg == pytest.approx(want_rot)
    # already on the back in the spec: it was packed as a back-side part
    assert by_ref["U2"].layer == "B.Cu"
    assert (tuple(by_ref["U2"].pcb_at_mm), by_ref["U2"].pcb_rotation_deg) == ((60.0, 30.0), 90.0)
    # a chip passive: exactly the packed pose, as before
    assert by_ref["C1"].layer == "B.Cu"
    assert (tuple(by_ref["C1"].pcb_at_mm), by_ref["C1"].pcb_rotation_deg) == ((80.0, 30.0), 270.0)
    # not flipped: untouched
    assert by_ref["U3"].layer == "F.Cu"
    assert (tuple(by_ref["U3"].pcb_at_mm), by_ref["U3"].pcb_rotation_deg) == ((90.0, 30.0), 90.0)
