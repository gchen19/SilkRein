"""SR-2032, second round — the pad-collision tests judge a TURNED pad as the
shape KiCad draws, and the placer's pad-short guard judges the same shapes.

1. :mod:`pad_clash` modelled a pad at a rotation that is not a multiple of 90°
   by the world bounding box of its core, so a 0603 at 45° was a 1.4x square
   around its diamond and a tactile switch's square lands at 45° were 1.7x
   boxes. Copper 0.25-0.28 mm apart (KiCad DRC clean) was ``pads_short``. The
   core is now an oriented box; the gap is the distance between the two turned
   rectangles. At a multiple of 90° the arithmetic is the first round's, to
   the bit.
2. A library pad drawn at its own angle (``(at x y 45)`` — the UDFN-4 exposed
   pad, the X2SON centre land) is recorded in the catalog (``pad_angles``) and
   turned on top of the footprint's rotation.
3. ``placer_legalize._resolve_pad_shorts`` (the "pad-short guard") still
   compared pad bounding rectangles, so it warned ``pinned pad-overlaps
   (review): J1/C1`` for a round header land whose square met a chip pad its
   copper was 0.37 mm from. It now uses the same shapes, and treats a cross-net
   TOUCH as the short KiCad reports it as.
"""
from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
import warnings

import pytest
from silkroute.layout.authoring.pcb.pad_pieces import Pieces

from kicad_mcp.authoring.pcb import pad_clash
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.emit_geom import _rotate2
from kicad_mcp.authoring.pcb.footprint_registry import catalog_entry
from kicad_mcp.authoring.pcb.placer_legalize import _resolve_pad_shorts
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._pads_only_footprint import PADS_ONLY_0603_KEY, pads_only_library_0603

# SR-2085: the catalog ``"0603"`` carries a courtyard now, and two of them this
# close are a ``courtyards_overlap`` before any pad is compared. The pad verdicts
# are held on a library pass-through with the same lands — pads (±0.825, 0)
# 0.9 x 1.0 mm, roundrect 0.25 — and no courtyard.
_PAD_ONLY = PADS_ONLY_0603_KEY
_SW = "Button_Switch_SMD:SW_SPST_TL3342"       # four 1.7 x 1.0 `smd rect` lands
_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical"
_UDFN = "Package_DFN_QFN:UDFN-4-1EP_1x1mm_P0.65mm_EP0.48x0.48mm"   # EP: rect at 45°

_ONE_NET_EACH = [{"name": n, "nodes": [[r, p]]}
                 for n, r, p in (("A", "C1", "1"), ("B", "C1", "2"), ("C", "C2", "1"),
                                 ("D", "C2", "2"))]
_SW_NETS = [{"name": n, "nodes": [[r, p]]}
            for n, r, p in (("A", "SW1", "1"), ("B", "SW1", "2"), ("C", "C1", "1"),
                            ("D", "C1", "2"))]


@pytest.fixture(scope="module", autouse=True)
def _pads_only_footprint(tmp_path_factory):
    with pads_only_library_0603(tmp_path_factory.mktemp("pads_only_2032r")):
        yield


def _spec(poses, nets, footprint, rots=None, size=(30, 30)) -> dict:
    fp = footprint if isinstance(footprint, dict) else dict.fromkeys(poses, footprint)
    rots = rots or {}
    spec = {"board": {"layers": 2, "size_mm": list(size)},
            "parts": [{"ref": r, "value": "x", "footprint": fp[r],
                       "pcb_at_mm": list(poses[r]),
                       "pcb_rotation_deg": float(rots.get(r, 0.0))} for r in poses],
            "nets": nets}
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    return spec


def _placed(tmp_path, poses, nets, footprint, rots=None) -> dict:
    """Lock every part at its pose AND rotation (the constraints sidecar) and
    let the placer take its verdict on the locked pair."""
    rots = rots or {}
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": r, "x_mm": x, "y_mm": y, "rotation_deg": float(rots.get(r, 0.0)),
         "lock": True} for r, (x, y) in poses.items()]}))
    spec = _spec(poses, nets, footprint, rots)
    for part in spec["parts"]:                 # the sidecar is the pose here
        part.pop("pcb_at_mm")
        part.pop("pcb_rotation_deg")
    return build_pcb(spec, pcb, place_board=True)


def _drc_errors(tmp_path) -> set:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(tmp_path / "b.kicad_pcb")],
                   capture_output=True, check=False)
    return {v["type"] for v in json.loads(out.read_text()).get("violations", [])
            if v["severity"] == "error"}


def _aabb_gap(a, b) -> float:
    """The FIRST round's model of a turned pad: the world bounding box of its
    core. What ``pad_gap`` returned before this change at a non-right angle."""
    def box(core):
        pts = pad_clash._corners(pad_clash._core(core))
        return (min(p[0] for p in pts), min(p[1] for p in pts),
                max(p[0] for p in pts), max(p[1] for p in pts))
    return pad_clash.pad_gap((box(a[0]), a[1]), (box(b[0]), b[1]))


def _shapes(part) -> dict:
    return {n: (core, r) for n, core, r in pad_clash.pad_shapes_world(part)}


# ── 1. the turned core ───────────────────────────────────────────────────────

def test_a_turned_square_is_its_diamond_not_its_bounding_square():
    """A unit square at 45° (tips at ±0.7071) and a unit square 1.5 mm away
    along the diagonal: the diamond reaches 0.5 along that line, the square's
    corner 0.7071, so 0.2929 mm of board lies between them. Their bounding
    squares overlap by 0.146 mm on both axes."""
    diamond = (pad_clash.core_box(0.0, 0.0, 0.5, 0.5, 45.0), 0.0)
    far = (pad_clash.core_box(1.5 / math.sqrt(2), 1.5 / math.sqrt(2), 0.5, 0.5, 0.0), 0.0)
    assert pad_clash.pad_gap(diamond, far) == pytest.approx(1.5 - 0.5 - math.sqrt(0.5))
    assert pad_clash.pad_contact(diamond, far) == pad_clash.APART
    assert _aabb_gap(diamond, far) == pytest.approx(-(math.sqrt(0.5) - 1.5 / math.sqrt(2) + 0.5))
    assert _aabb_gap(diamond, far) < 0                  # the old verdict: a short
    # 1.1 mm away the diamond's tip is 0.1071 into the square's corner: the
    # shallowest separating translation, not the 0.43 along the square's axes
    near = (pad_clash.core_box(1.1 / math.sqrt(2), 1.1 / math.sqrt(2), 0.5, 0.5, 0.0), 0.0)
    assert pad_clash.pad_gap(diamond, near) == pytest.approx(-(0.5 + math.sqrt(0.5) - 1.1))
    assert pad_clash.pad_contact(diamond, near) == pad_clash.INTERPENETRATING


def test_a_round_land_against_a_turned_rect_is_the_point_to_rectangle_distance():
    land = ((5.0, 5.0, 0.0, 0.0, 0.0), 0.85)            # a 1.7 mm round land
    rect = (pad_clash.core_box(7.0, 5.0, 1.0, 0.5, 30.0), 0.0)
    edge = []
    for i in range(-400, 401):
        t = i / 400.0
        for lx, ly in ((t * 1.0, -0.5), (t * 1.0, 0.5), (-1.0, t * 0.5), (1.0, t * 0.5)):
            rx, ry = _rotate2(lx, ly, 30.0)
            edge.append(math.hypot(5.0 - (7.0 + rx), 5.0 - (5.0 + ry)))
    assert pad_clash.pad_gap(land, rect) == pytest.approx(min(edge) - 0.85, abs=1e-5)


def test_turned_roundrects_butted_along_their_own_axis_touch():
    """Two 1.0 x 0.5 roundrect pads (radius 0.1) at 30°, the second moved
    1.0 mm along their shared long axis: outlines tangent. 0.05 mm more is
    board; 0.05 mm less is shared copper."""
    r = 0.1

    def pad(along):
        ox, oy = _rotate2(along, 0.0, 30.0)
        return (pad_clash.core_box(ox, oy, 0.5 - r, 0.25 - r, 30.0), r)
    assert pad_clash.pad_contact(pad(0.0), pad(1.0)) == pad_clash.TOUCHING
    assert pad_clash.pad_gap(pad(0.0), pad(1.05)) == pytest.approx(0.05)
    assert pad_clash.pad_gap(pad(0.0), pad(0.95)) == pytest.approx(-0.05)
    assert pad_clash.pad_contact(pad(0.0), pad(0.95)) == pad_clash.INTERPENETRATING


def test_core_box_reads_right_angles_as_axis_aligned():
    assert pad_clash.core_box(1.0, 2.0, 0.3, 0.1, 0.0) == (1.0, 2.0, 0.3, 0.1, 0.0)
    assert pad_clash.core_box(1.0, 2.0, 0.3, 0.1, 90.0) == (1.0, 2.0, 0.1, 0.3, 0.0)
    assert pad_clash.core_box(1.0, 2.0, 0.3, 0.1, 180.0) == (1.0, 2.0, 0.3, 0.1, 0.0)
    assert pad_clash.core_box(1.0, 2.0, 0.3, 0.1, -90.0) == (1.0, 2.0, 0.1, 0.3, 0.0)
    assert pad_clash.core_box(1.0, 2.0, 0.3, 0.1, 450.0) == (1.0, 2.0, 0.1, 0.3, 0.0)
    assert pad_clash.core_box(1.0, 2.0, 0.3, 0.1, 225.0) == (1.0, 2.0, 0.3, 0.1, 45.0)
    assert pad_clash.core_box(1.0, 2.0, 0.3, 0.1, 45.0)[4] == 45.0


def _old_gap(a, b) -> float:
    """``pad_gap`` as the first SR-2032 round wrote it, on ``(x0, y0, x1, y1)`` cores."""
    (ca, ra), (cb, rb) = a, b
    dx = max(ca[0] - cb[2], cb[0] - ca[2])
    dy = max(ca[1] - cb[3], cb[1] - ca[3])
    if dx < 0.0 and dy < 0.0:
        return max(dx, dy) - ra - rb
    return math.hypot(max(dx, 0.0), max(dy, 0.0)) - ra - rb


def test_right_angle_cores_keep_the_first_rounds_arithmetic():
    """At 0 / 90 / 180 / 270 the gap is the old axis arithmetic — and the old
    ``(x0, y0, x1, y1)`` core is still accepted — so no committed board (all of
    them at right angles) can read differently. The oriented path, forced on
    the same axis-aligned data, agrees too."""
    rng = random.Random(2032)
    for _ in range(3000):
        old, new = [], []
        for _k in range(2):
            cx, cy = rng.uniform(-3, 3), rng.uniform(-3, 3)
            hw, hh = rng.uniform(0, 1.5), rng.uniform(0, 1.5)
            r, rot = rng.uniform(0, 0.3), rng.choice([0, 90, 180, 270, -90, 450])
            pts = [_rotate2(x, y, rot) for x, y in ((cx - hw, cy - hh), (cx + hw, cy - hh),
                                                    (cx - hw, cy + hh), (cx + hw, cy + hh))]
            old.append(((min(p[0] for p in pts), min(p[1] for p in pts),
                         max(p[0] for p in pts), max(p[1] for p in pts)), r))
            c = _rotate2(cx, cy, rot)
            new.append((pad_clash.core_box(c[0], c[1], hw, hh, rot), r))
        want = _old_gap(old[0], old[1])
        assert pad_clash.pad_gap(new[0], new[1]) == pytest.approx(want, abs=1e-9)
        assert pad_clash.pad_gap(old[0], old[1]) == pytest.approx(want, abs=1e-12)
        assert pad_clash.pad_gap(old[0], new[1]) == pytest.approx(want, abs=1e-9)
        forced = pad_clash._oriented_gap(new[0][0], new[1][0]) - new[0][1] - new[1][1]
        assert forced == pytest.approx(want, abs=1e-9)


def test_the_gap_does_not_depend_on_the_board_frame():
    rng = random.Random(7)
    for _ in range(1000):
        a = [rng.uniform(-3, 3), rng.uniform(-3, 3), rng.uniform(0, 1.5), rng.uniform(0, 1.5),
             rng.uniform(0, 360)]
        b = [rng.uniform(-3, 3), rng.uniform(-3, 3), rng.uniform(0, 1.5), rng.uniform(0, 1.5),
             rng.uniform(0, 360)]
        g0 = pad_clash.pad_gap((pad_clash.core_box(*a), 0.1), (pad_clash.core_box(*b), 0.2))
        for phi in (37.0, 90.0, 213.0):
            ax, ay = _rotate2(a[0], a[1], phi)
            bx, by = _rotate2(b[0], b[1], phi)
            g1 = pad_clash.pad_gap((pad_clash.core_box(ax, ay, a[2], a[3], a[4] + phi), 0.1),
                                   (pad_clash.core_box(bx, by, b[2], b[3], b[4] + phi), 0.2))
            assert g1 == pytest.approx(g0, abs=1e-9)


# ── 2. a library pad drawn at its own angle ─────────────────────────────────

def test_a_library_pad_drawn_at_an_angle_is_turned():
    """The UDFN-4's exposed pad is a 0.48 mm square drawn at 45° — a diamond
    with tips 0.339 mm out. A point 0.3 mm out on both axes is inside its
    bounding square and 0.184 mm from its copper."""
    spec = _spec({"U1": (10.0, 10.0)}, [], _UDFN)
    part = parse_spec(spec).parts[0]
    assert catalog_entry(part)["pad_angles"] == {"5": 45.0}
    got = _shapes(part)
    assert got["5"] == ((10.0, 10.0, pytest.approx(0.24), pytest.approx(0.24), 45.0), 0.0)
    # pads 1-4 are custom: their real copper (#192), not a box
    assert all(isinstance(core, Pieces) for n, (core, _r) in got.items() if n != "5")
    probe = ((10.3, 10.3, 0.0, 0.0, 0.0), 0.0)
    assert pad_clash.pad_gap(got["5"], probe) == pytest.approx(0.3 * math.sqrt(2) - 0.24)
    assert _aabb_gap(got["5"], probe) < 0
    # turned with the footprint: at 45° the exposed pad is square to the board
    spec["parts"][0]["pcb_rotation_deg"] = 45.0
    turned = _shapes(parse_spec(spec).parts[0])
    assert turned["5"] == ((10.0, 10.0, pytest.approx(0.24), pytest.approx(0.24), 0.0), 0.0)
    assert all(isinstance(core, Pieces) for n, (core, _r) in turned.items() if n != "5")


def test_pad_shapes_world_takes_a_trial_pose():
    spec = _spec({"C1": (10.0, 10.0)}, [], _PAD_ONLY)
    at_origin = parse_spec(spec).parts[0]
    spec["parts"][0]["pcb_at_mm"] = [12.5, 7.0]
    spec["parts"][0]["pcb_rotation_deg"] = 30.0
    moved = parse_spec(spec).parts[0]
    assert pad_clash.pad_shapes_world(at_origin, at=(12.5, 7.0), rot=30.0) == \
        pad_clash.pad_shapes_world(moved)
    assert pad_clash.pad_shapes_world(moved, rot=0.0) == \
        pad_clash.pad_shapes_world(at_origin, at=(12.5, 7.0))


# ── 1b. on the board, against KiCad ─────────────────────────────────────────

# C1 pad 2 (0.9 x 1.0 roundrect) at (10.825, 10); C2 at 45° with its pad 1
# 1.28 mm down the (+x, -y) diagonal. The copper is 0.251 mm apart — over the
# 0.2 mm rule — and the first round's bounding box of the turned pad reached
# 0.022 mm into C1 pad 2's: ``pads_short`` on a board KiCad passes.
_CHIP_45_APART = {"C1": (10.0, 10.0), "C2": (12.3135, 8.5115)}
_CHIP_45_OVERLAP = {"C1": (10.0, 10.0), "C2": (12.0448, 8.7802)}    # 0.129 mm shared
_CHIP_ROT = {"C2": 45.0}


def test_a_chip_pad_at_45_degrees_apart_from_another_is_not_a_short(tmp_path):
    p = _placed(tmp_path, _CHIP_45_APART, _ONE_NET_EACH, _PAD_ONLY, _CHIP_ROT)["placement"]
    assert p["locked_collisions"] == []
    assert p["legal"] is True
    assert _drc_errors(tmp_path) == set()


def test_a_chip_pad_at_45_degrees_on_another_is_still_a_short(tmp_path):
    p = _placed(tmp_path, _CHIP_45_OVERLAP, _ONE_NET_EACH, _PAD_ONLY, _CHIP_ROT)["placement"]
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_short", "pads": [["2", "1"]]}]
    assert p["legal"] is False
    assert "shorting_items" in _drc_errors(tmp_path)


# SW1 (square 1.7 x 1.0 lands) at 45°, C1 (0603, square to the board) with
# its pad 1 up the diagonal from a land: copper 0.280 mm apart, the land's
# bounding box 0.443 mm into the chip pad's.
_SW_45_APART = {"SW1": (10.0, 10.0), "C1": (12.6705, 7.3908)}
_SW_45_OVERLAP = {"SW1": (10.0, 10.0), "C1": (13.0241, 7.7443)}     # 0.083 mm shared
_SW_ROT = {"SW1": 45.0}


def test_a_square_land_at_45_degrees_beside_a_chip_pad_is_not_a_short(tmp_path):
    p = _placed(tmp_path, _SW_45_APART, _SW_NETS, {"SW1": _SW, "C1": _PAD_ONLY},
                _SW_ROT)["placement"]
    assert p["locked_collisions"] == []
    assert p["legal"] is True
    assert _drc_errors(tmp_path) == set()


def test_a_square_land_at_45_degrees_on_a_chip_pad_is_a_short(tmp_path):
    p = _placed(tmp_path, _SW_45_OVERLAP, _SW_NETS, {"SW1": _SW, "C1": _PAD_ONLY},
                _SW_ROT)["placement"]
    assert [h["kind"] for h in p["locked_collisions"]] == ["pads_short"]
    assert "shorting_items" in _drc_errors(tmp_path)


def test_the_turned_fixtures_are_the_ones_the_bounding_box_got_wrong():
    """The two APART fixtures were ``pads_short`` under the first round's
    bounding boxes; the two OVERLAP fixtures are shorts under both."""
    def worst(poses, nets, fps, rots, gap):
        parts = parse_spec(_spec(poses, nets, fps, rots)).parts
        a, b = (_shapes(p) for p in parts)
        return min(gap(a[i], b[j]) for i in a for j in b)
    for poses, nets, fps, rots, old_short, new_short in (
            (_CHIP_45_APART, _ONE_NET_EACH, _PAD_ONLY, _CHIP_ROT, True, False),
            (_CHIP_45_OVERLAP, _ONE_NET_EACH, _PAD_ONLY, _CHIP_ROT, True, True),
            (_SW_45_APART, _SW_NETS, {"SW1": _SW, "C1": _PAD_ONLY}, _SW_ROT, True, False),
            (_SW_45_OVERLAP, _SW_NETS, {"SW1": _SW, "C1": _PAD_ONLY}, _SW_ROT, True, True)):
        assert (worst(poses, nets, fps, rots, _aabb_gap) < -pad_clash.EPS_MM) is old_short
        assert (worst(poses, nets, fps, rots, pad_clash.pad_gap) < -pad_clash.EPS_MM) is new_short
        if not new_short:
            assert worst(poses, nets, fps, rots, pad_clash.pad_gap) > 0.2    # the rule


# ── 3. the placer's pad-short guard judges the same shapes ──────────────────

# From test_pad_clash_shapes_2032: J1 pad 2 is a 1.7 mm round land whose
# square C1 pad 1's square enters by 0.05 mm; the copper is 0.37 mm apart.
_HDR_CORNER = {"J1": (10.0, 10.0), "C1": (12.075, 13.84)}
_HDR_NETS = [{"name": "A", "nodes": [["J1", "2"]]}, {"name": "B", "nodes": [["C1", "1"]]},
             {"name": "C", "nodes": [["C1", "2"]]}]


def _guard(poses, nets, fps, rots=None, pinned=frozenset()):
    circuit = parse_spec(_spec(poses, nets, fps, rots))
    parts = list(circuit.parts)
    positions = {r: tuple(float(v) for v in xy) for r, xy in poses.items()}
    rotations = {r: float((rots or {}).get(r, 0.0)) for r in poses}
    notes = _resolve_pad_shorts(parts, {p.ref: p for p in parts}, positions, rotations,
                                circuit.nets, pinned=frozenset(pinned))
    return notes, positions


def test_the_guard_leaves_a_round_land_beside_a_chip_pad_alone():
    notes, positions = _guard(_HDR_CORNER, _HDR_NETS, {"J1": _HDR, "C1": _PAD_ONLY},
                              pinned={"J1", "C1"})
    assert notes == []
    assert positions == {"J1": (10.0, 10.0), "C1": (12.075, 13.84)}
    notes, positions = _guard(_HDR_CORNER, _HDR_NETS, {"J1": _HDR, "C1": _PAD_ONLY},
                              pinned={"J1"})
    assert notes == [] and positions["C1"] == (12.075, 13.84)


def test_the_guard_no_longer_warns_on_the_round_land(tmp_path):
    with warnings.catch_warnings(record=True) as got:
        warnings.simplefilter("always")
        _placed(tmp_path, _HDR_CORNER, _HDR_NETS, {"J1": _HDR, "C1": _PAD_ONLY})
    assert [str(w.message) for w in got if "pad-short guard" in str(w.message)] == []


def test_the_guard_leaves_turned_copper_that_is_apart_alone():
    for poses, nets, fps, rots in ((_CHIP_45_APART, _ONE_NET_EACH, _PAD_ONLY, _CHIP_ROT),
                                   (_SW_45_APART, _SW_NETS, {"SW1": _SW, "C1": _PAD_ONLY},
                                    _SW_ROT)):
        notes, positions = _guard(poses, nets, fps, rots)
        assert notes == []
        assert positions == {r: tuple(v) for r, v in poses.items()}


def test_the_guard_still_slides_turned_copper_that_shares_a_land():
    notes, positions = _guard(_CHIP_45_OVERLAP, _ONE_NET_EACH, _PAD_ONLY, _CHIP_ROT,
                              pinned={"C1"})
    assert notes and notes[0].startswith("resolved pad-shorts: C1/C2")
    assert positions["C2"] != (12.0448, 8.7802)
    notes, _ = _guard(_SW_45_OVERLAP, _SW_NETS, {"SW1": _SW, "C1": _PAD_ONLY}, _SW_ROT,
                      pinned={"SW1", "C1"})
    assert notes == ["pinned pad-overlaps (review): SW1/C1"]


def test_the_guard_slides_apart_cross_net_pads_that_butt():
    """Two pad-only 0603s at 1.0 mm pitch: 1.0 mm tall pads butted edge to
    edge, which KiCad reports as ``shorting_items`` (SR-2009). The bounding-
    rectangle guard required area > 0 and let it through."""
    poses = {"C1": (10.0, 10.0), "C2": (10.0, 11.0)}
    notes, positions = _guard(poses, _ONE_NET_EACH, _PAD_ONLY, pinned={"C1"})
    assert notes and notes[0].startswith("resolved pad-shorts: C1/C2")
    assert positions["C2"][1] >= 11.0 + 0.25 - 1e-6
    # 0.26 mm apart is not a contact and is left alone (byte-identical contract)
    notes, positions = _guard({"C1": (10.0, 10.0), "C2": (10.0, 11.26)}, _ONE_NET_EACH,
                              _PAD_ONLY, pinned={"C1"})
    assert notes == [] and positions["C2"] == (10.0, 11.26)
