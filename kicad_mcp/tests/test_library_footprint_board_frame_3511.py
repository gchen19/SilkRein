"""SR-3511 — a library footprint's keep-out zones and points are emitted where the part is.

A ``.kicad_pcb`` stores a footprint's rule areas and its ``(point …)`` items in
BOARD coordinates; everything else in the footprint is footprint-local. The
library pass-through copied all of it as the library wrote it, so a keep-out
drawn around the footprint's origin was read by KiCad at the board origin —
on either side, at any rotation.

Pinned against something that is not our own reader of our own file:

* **pcbnew's placement** — ``fixtures/board_frame_3511/kicad_placed.kicad_pcb``
  is the hand-written fixture footprint placed by KiCad 10 itself at every
  pose in ``poses.json`` (``make_reference.py``, run under KiCad's own Python:
  seven front poses, five back ones through the editor's Flip). An emission
  of the same poses must have the same zones — outline, arc segments, layers —
  and the same points on every part;
* **identity** — every zone and point has a uuid of its own, the same on
  every build, including the ones the library gives none;
* **the readers** — the keep-out parser the PDN, stitching and thieving code
  share sees each keep-out at its part, and none at the board origin.

The files are read here by a small s-expression reader of its own.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

import pytest
from silkroute.parts.authoring.pcb import board_frame

from kicad_mcp.analysis.pdn import _parse_pcb
from kicad_mcp.authoring.pcb_writer import build_pcb

FIXTURE = Path(__file__).parent / "fixtures" / "board_frame_3511"
POSES = json.loads((FIXTURE / "poses.json").read_text())
REFERENCE = FIXTURE / "kicad_placed.kicad_pcb"
LIBRARY_UUIDS = {"35110000-0000-4000-8000-000000000001", "35110000-0000-4000-8000-000000000002"}
# The fixture footprint: three zones (one with no uuid in the library), two points.
ZONES_PER_PART, POINTS_PER_PART = 3, 2
# Nothing in it is further from the footprint's origin than its (-4, 5) corner.
REACH_MM = 6.5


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


# --- an independent reading of a board file --------------------------------

_TOKEN = re.compile(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()]+')


def _parse(text: str):
    stack: list[list] = [[]]
    for m in _TOKEN.finditer(text):
        t = m.group(0)
        if t == "(":
            stack.append([])
        elif t == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(t[1:-1] if t.startswith('"') else t)
    return stack[0][0]


def _kids(node, tag):
    return [c for c in node if isinstance(c, list) and c and c[0] == tag]


def _footprints(path: Path) -> dict[str, list]:
    out = {}
    for fp in _kids(_parse(path.read_text()), "footprint"):
        ref = next(p[2] for p in _kids(fp, "property") if p[1] == "Reference")
        out[ref] = fp
    return out


def _xy(node) -> tuple[float, float]:
    return (round(float(node[1]), 4) + 0.0, round(float(node[2]), 4) + 0.0)


def _outline(zone) -> list:
    """A zone's outline as a canonical ring: vertices and arc segments in
    order, rotated and reversed to one spelling (KiCad may start it anywhere
    and its flip reverses the winding)."""
    ring = []
    for item in _kids(zone, "polygon")[0][1][1:]:
        if item[0] == "xy":
            ring.append(("xy", _xy(item)))
        else:
            ends = sorted((_xy(_kids(item, "start")[0]), _xy(_kids(item, "end")[0])))
            ring.append(("arc", ends[0], _xy(_kids(item, "mid")[0]), ends[1]))
    spellings = []
    for seq in (ring, ring[::-1]):
        spellings.extend(seq[k:] + seq[:k] for k in range(len(seq)))
    return min(spellings)


def _layers(node) -> tuple[str, ...]:
    found = _kids(node, "layers") or _kids(node, "layer")
    return tuple(sorted(found[0][1:]))


def _zones(fp) -> list:
    return sorted((_kids(z, "name")[0][1], _layers(z), _outline(z)) for z in _kids(fp, "zone"))


def _points(fp) -> list:
    return sorted((_xy(_kids(p, "at")[0]), float(_kids(p, "size")[0][1]), _layers(p))
                  for p in _kids(fp, "point"))


def _uuids(fp, tag) -> list[str]:
    return [_kids(c, "uuid")[0][1] for c in _kids(fp, tag) if _kids(c, "uuid")]


# --- against pcbnew ----------------------------------------------------------

def test_the_reference_is_what_the_poses_say():
    """``kicad_placed.kicad_pcb`` was made from ``poses.json``; if the poses
    change, ``make_reference.py`` has to be run again."""
    kicad = _footprints(REFERENCE)
    assert sorted(kicad) == sorted(p[0] for p in POSES)
    for ref, _fp_id, x, y, rot, side in POSES:
        at = _kids(kicad[ref], "at")[0]
        assert (float(at[1]), float(at[2])) == (x, y), ref
        assert (float(at[3]) if len(at) > 3 else 0.0) % 360.0 == pytest.approx(rot % 360.0), ref
        assert _kids(kicad[ref], "layer")[0][1] == ("B.Cu" if side == "back" else "F.Cu"), ref
        assert len(_kids(kicad[ref], "zone")) == ZONES_PER_PART
        assert len(_kids(kicad[ref], "point")) == POINTS_PER_PART


@pytest.mark.parametrize("ref", [p[0] for p in POSES])
def test_zones_are_where_pcbnew_puts_them(tmp_path, ref):
    ours, kicad = _footprints(_emit(tmp_path))[ref], _footprints(REFERENCE)[ref]
    assert len(_kids(ours, "zone")) == ZONES_PER_PART
    assert _zones(ours) == _zones(kicad)


@pytest.mark.parametrize("ref", [p[0] for p in POSES])
def test_points_are_where_pcbnew_puts_them(tmp_path, ref):
    ours, kicad = _footprints(_emit(tmp_path))[ref], _footprints(REFERENCE)[ref]
    assert len(_kids(ours, "point")) == POINTS_PER_PART
    assert _points(ours) == _points(kicad)


def test_a_keep_out_is_not_left_at_the_board_origin(tmp_path):
    """The defect itself: every part off the origin had its zones and points
    within a few millimetres of (0, 0)."""
    poses = [p for p in POSES if (p[2], p[3]) != (0, 0)]
    for ref, fp in _footprints(_emit(tmp_path, poses)).items():
        at = _kids(fp, "at")[0]
        fx, fy = float(at[1]), float(at[2])
        marks = [v[1] for _n, _l, ring in _zones(fp) for v in ring] + [p[0] for p in _points(fp)]
        assert marks
        for x, y in marks:
            assert math.hypot(x - fx, y - fy) <= REACH_MM, (ref, x, y)


# --- the transform -----------------------------------------------------------

def test_a_part_at_the_origin_unrotated_keeps_the_library_coordinates():
    for local in [(1.0, -3.0), (-4.0, 5.0), (3.3, 3.1)]:
        assert board_frame.local_to_board(local, (0.0, 0.0), 0.0) == local


@pytest.mark.parametrize(("rot", "back", "want"), [
    (0, False, (51.0, 37.0)), (90, False, (47.0, 39.0)), (180, False, (49.0, 43.0)),
    (270, False, (53.0, 41.0)), (0, True, (51.0, 43.0)), (90, True, (53.0, 39.0)),
])
def test_right_angles_are_exact(rot, back, want):
    """``board = at + R(-rot)·local``, local ``y`` negated first on the back —
    and no ``6e-17`` left over at a right angle."""
    got = board_frame.local_to_board((1.0, -3.0), (50.0, 40.0), rot, back=back)
    assert got == want
    assert "-0.0" not in repr(got)


def test_only_zones_and_points_are_moved():
    from sexpdata import Symbol
    pad = [Symbol("pad"), "1", Symbol("smd"), [Symbol("at"), 1.0, 2.0]]
    line = [Symbol("fp_line"), [Symbol("start"), 1.0, 2.0], [Symbol("end"), 3.0, 4.0]]
    for node in (pad, line):
        before = repr(node)
        assert board_frame.place_node(node, (50.0, 40.0), 30.0) is False
        assert repr(node) == before


# --- identity ----------------------------------------------------------------

def test_every_zone_and_point_has_its_own_uuid(tmp_path):
    fps = _footprints(_emit(tmp_path))
    seen = Counter()
    for ref, fp in fps.items():
        zones, points = _uuids(fp, "zone"), _uuids(fp, "point")
        assert len(zones) == ZONES_PER_PART, ref       # the KiCad 6 zone got one too
        assert len(points) == POINTS_PER_PART, ref     # the library gives a point none
        seen.update(zones + points)
    assert len(seen) == len(fps) * (ZONES_PER_PART + POINTS_PER_PART)
    assert set(seen.values()) == {1}                    # no two parts share one
    assert not LIBRARY_UUIDS & set(seen)                # SR-3461: not the library's


def test_the_uuids_are_the_same_on_every_build(tmp_path):
    a = _footprints(_emit(tmp_path, name="a"))
    b = _footprints(_emit(tmp_path, name="b"))
    for ref in a:
        for tag in ("zone", "point"):
            assert _uuids(a[ref], tag) == _uuids(b[ref], tag)
    assert (tmp_path / "a.kicad_pcb").read_bytes() == (tmp_path / "b.kicad_pcb").read_bytes()


# --- the readers -------------------------------------------------------------

def test_the_keep_out_reader_sees_each_keep_out_at_its_part(tmp_path):
    """``pdn._parse_pcb`` reads rule areas off the whole file, footprints
    included. It used to report every one of them near the board origin."""
    poses = [p for p in POSES if (p[2], p[3]) != (0, 0)]
    pcb = _emit(tmp_path, poses)
    keepouts = _parse_pcb(pcb)["keepouts"]
    assert len(keepouts) == len(poses) * ZONES_PER_PART
    centres = [(p[2], p[3]) for p in poses]
    for ko in keepouts:
        xs = [x for x, _y in ko.outline]
        ys = [y for _x, y in ko.outline]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        assert min(math.hypot(cx - px, cy - py) for px, py in centres) <= REACH_MM, (cx, cy)
        assert math.hypot(cx, cy) > 4 * REACH_MM        # none is left at the origin
