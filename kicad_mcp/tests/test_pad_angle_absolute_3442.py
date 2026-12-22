"""SR-3442 — a board file's pad angle is ABSOLUTE; the footprint's is not added again.

``(footprint … (at fx fy F) (pad … (at px py A) (size w h)))``: ``F`` places the
pad's centre, ``A`` alone orients its rectangle. KiCad writes ``A`` with the
footprint's rotation already in it and so does our emitter. Five readers
computed the orientation from ``F + A`` instead, so on a footprint at 90 / 270
every pad was read with width and height exchanged:

* ``recipes.hot_loop_drc._pad_short_filter`` — the via pad guard (every recipe
  via generator): a via 0.15 mm from a pad was kept at 0.2 mm clearance, and a
  via 0.25 mm clear was refused;
* ``pcb.via_pad_shorts.via_pad_shorts`` — the audit that grades built boards;
* ``recipes.hot_loop_escape.generate_sw_escape`` — the SW run's obstacles;
* ``recipes.hot_loop_stubs._ic_pad_geometry`` — pin-stub / inner-link pad boxes;
* ``recipes.ground_truth_runner.pad_world_poly`` — the E-rubric's pad polygons.

All five now go through :mod:`silkroute.core.pad_rect`.

The oracle is KiCad 10's own DRC: with a 2.5 mm clearance rule it reports the
``actual`` copper gap from each of eight vias round a 0.6 x 1.6 mm pad.
``_MEASURED`` is a slice of that run (51 footprints: rotations 0 / 90 / 180 /
270 / 45, pad angles 0 / 30 / 90 / F / F + 90, F.Cu and B.Cu, four pad shapes);
``test_the_helper_agrees_with_kicad_drc`` re-measures when kicad-cli is present.
"""
from __future__ import annotations

import json
import math
import re
import subprocess

import pytest

from kicad_mcp.authoring.pcb.via_pad_shorts import via_pad_shorts
from kicad_mcp.authoring.recipes.hot_loop_drc import _pad_short_filter
from kicad_mcp.autorouter.dsn_si import FixedVia
from tests.conftest import seeded_footprints

VIA_MM = 0.6
_PAD_AT = (1.2, 0.3)          # footprint-local, in every probe below
_PAD_SIZE = (0.6, 1.6)

#: ``(side, F, A, shape, footprint at) -> [(via x, via y, DRC actual gap mm)]``
#: — KiCad 10.0.0, ``kicad-cli pcb drc``, 0.6 mm vias, pad (size 0.6 1.6) at
#: local (1.2, 0.3). Circle pads are (size 0.6 0.6).
_MEASURED = {
    ("F", 90, 90, "rect", (68, 20)): [
        (69.9742, 19.0952, 0.5742), (69.2751, 20.1926, 0.8065),
        (68.0048, 20.4742, 1.0742), (66.9074, 19.7751, 0.5983)],
    ("F", 270, 270, "rect", (104, 32)): [
        (105.3742, 33.4952, 0.5742), (104.6751, 34.5926, 0.8065),
        (103.4048, 34.8742, 1.0742), (102.3074, 34.1751, 0.5983)],
    ("F", 45, 45, "rect", (56, 44)): [
        (58.7348, 43.6588, 0.5982), (58.0357, 44.7562, 0.5742),
        (56.7655, 45.0378, 0.8065), (55.6681, 44.3387, 1.0742)],
    ("F", 0, 30, "rect", (44, 20)): [
        (46.8742, 20.5952, 0.7442), (46.1751, 21.6926, 0.5936),
        (44.9048, 21.9742, 0.6385), (43.8074, 21.2751, 1.0936)],
    ("B", 90, 180, "rect", (56, 56)): [
        (57.9742, 55.0952, 1.0742), (57.2751, 56.1926, 0.5983),
        (56.0048, 56.4742, 0.5742), (54.9074, 55.7751, 0.8065)],
    ("B", 45, 135, "rect", (32, 80)): [
        (34.7348, 79.6588, 0.8065), (34.0357, 80.7562, 1.0742),
        (32.7655, 81.0378, 0.5983), (31.6681, 80.3387, 0.5742)],
}
#: Rounded shapes lie INSIDE their rectangle: DRC's gap is never smaller.
_MEASURED_ROUNDED = {
    ("F", 90, 90, "roundrect", (44, 80)): [
        (45.9742, 79.0952, 0.5844), (45.2751, 80.1926, 0.8344),
        (44.0048, 80.4742, 1.0742), (42.9074, 79.7751, 0.6601)],
    ("F", 45, 45, "oval", (92, 80)): [
        (94.7348, 79.6588, 0.7219), (94.0357, 80.7562, 0.6107),
        (92.7655, 81.0378, 0.8714), (91.6681, 80.3387, 1.0742)],
}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def _board(footprints: list[str], vias: list[str] = ()) -> str:
    return ('(kicad_pcb (version 20241229) (generator "test")\n'
            '  (net 0 "") (net 1 "A") (net 2 "C")\n'
            + "\n".join(footprints) + "\n" + "\n".join(vias) + "\n)\n")


def _footprint(ref: str, at, frot: float, pad_angle: float, *, side: str = "F",
               shape: str = "rect", size=_PAD_SIZE) -> str:
    """One footprint with ONE pad on net C at local ``_PAD_AT``. ``pad_angle``
    is the angle as the file stores it — absolute."""
    fat = f"{at[0]} {at[1]}" + (f" {frot:g}" if frot else "")
    pat = f"{_PAD_AT[0]} {_PAD_AT[1]}" + (f" {pad_angle:g}" if pad_angle else "")
    extra = " (roundrect_rratio 0.25)" if shape == "roundrect" else ""
    return (f'  (footprint "t:P" (layer "{side}.Cu") (at {fat})\n'
            f'    (property "Reference" "{ref}" (at 0 0) (layer "{side}.SilkS")\n'
            f'      (effects (font (size 1 1) (thickness 0.15))))\n'
            f'    (pad "1" smd {shape} (at {pat}) (size {size[0]} {size[1]})'
            f' (layers "{side}.Cu" "{side}.Mask"){extra} (net 2 "C")))')


#: A far-away pad on net A. A via is written ``(net 1)``; the audit learns the
#: name of net 1 from a pad that carries it.
_NET_A_PAD = ('  (footprint "t:P" (layer "F.Cu") (at 150 150)\n'
              '    (property "Reference" "Q9" (at 0 0) (layer "F.SilkS")\n'
              '      (effects (font (size 1 1) (thickness 0.15))))\n'
              '    (pad "1" smd rect (at 0 0) (size 0.5 0.5)'
              ' (layers "F.Cu" "F.Mask") (net 1 "A")))')


def _via(x: float, y: float, net_id: int = 1) -> str:
    return (f'  (via (at {x} {y}) (size {VIA_MM}) (drill 0.3)'
            f' (layers "F.Cu" "B.Cu") (net {net_id}))')


def _rect(key):
    from silkroute.core.pad_rect import file_pad_rect
    _side, frot, pad_angle, _shape, at = key
    return file_pad_rect((at[0], at[1], frot), (*_PAD_AT, pad_angle), _PAD_SIZE)


# ---- the helper against the oracle -------------------------------------------

@pytest.mark.parametrize("key", list(_MEASURED), ids=lambda k: f"{k[0]}-F{k[1]}-A{k[2]}")
def test_the_rectangle_reading_matches_kicads_measured_gap(key):
    """Exact for a rect pad, at quarter turns and off them, front and back."""
    rect = _rect(key)
    for vx, vy, actual in _MEASURED[key]:
        assert rect.distance(vx, vy) - VIA_MM / 2 == pytest.approx(actual, abs=2e-4)


@pytest.mark.parametrize("key", [k for k in _MEASURED if k[1] % 180],
                         ids=lambda k: f"{k[0]}-F{k[1]}-A{k[2]}")
def test_adding_the_footprint_rotation_again_does_not_match(key):
    """The reading this issue removes — ``F + A`` — is wrong wherever ``F`` is
    not a half turn, by up to 0.5 mm on this pad."""
    from silkroute.core.pad_rect import PadRect
    rect = _rect(key)
    doubled = PadRect(rect.cx, rect.cy, rect.w, rect.h, key[1] + key[2])
    worst = max(abs(doubled.distance(vx, vy) - VIA_MM / 2 - actual)
                for vx, vy, actual in _MEASURED[key])
    assert worst > 0.2


@pytest.mark.parametrize("key", list(_MEASURED_ROUNDED), ids=lambda k: k[3])
def test_a_rounded_pad_is_bounded_by_its_rectangle(key):
    """roundrect / oval copper is inside the ``(size w h)`` rectangle, so the
    rectangle's gap can only be the smaller one — the guard refuses early."""
    rect = _rect(key)
    for vx, vy, actual in _MEASURED_ROUNDED[key]:
        gap = rect.distance(vx, vy) - VIA_MM / 2
        assert gap <= actual + 2e-4
        assert actual - gap < 0.13


def test_within_reach_is_the_true_distance_at_any_angle():
    """The guard's rule: refused exactly when the ring would be within the
    clearance of the rectangle — on a face AND off a corner, turned or not."""
    from silkroute.core.pad_rect import PadRect
    for angle in (0, 17, 30, 45, 90, 123.4, 270):
        rect = PadRect(10.0, 20.0, 0.6, 1.6, angle)
        for i in range(72):
            for dist in (0.2, 0.6, 0.9, 1.1, 1.3, 1.6, 2.0):
                t = math.radians(5 * i)
                x, y = 10.0 + dist * math.cos(t), 20.0 + dist * math.sin(t)
                for clearance in (0.0, 0.127, 0.2, 0.5):
                    gap = rect.distance(x, y) - 0.3
                    if abs(gap - clearance) > 1e-9:
                        assert rect.within_reach(x, y, 0.3 + clearance) == (
                            gap < clearance), (angle, x, y, clearance)


def test_off_a_corner_the_distance_is_to_the_corner():
    """A via diagonal to a pad corner: 0.4 mm out on each axis is 0.566 mm from
    the corner — 0.266 mm of gap for a 0.6 mm ring. The square-cornered grown
    box (the rule before SR-3442) refused it at 0.2 mm clearance."""
    from silkroute.core.pad_rect import PadRect
    rect = PadRect(0.0, 0.0, 0.8, 1.0, 0.0)
    assert rect.distance(0.8, 0.9) - 0.3 == pytest.approx(0.2657, abs=1e-4)
    assert not rect.within_reach(0.8, 0.9, 0.3 + 0.2)
    assert rect.within_reach(0.8, 0.9, 0.3 + 0.27)
    assert rect.within_reach(0.75, 0.85, 0.3 + 0.2)       # 0.195 mm: inside


def test_quarter_turns_are_exact_and_the_box_is_the_true_bounding_box():
    from silkroute.core.pad_rect import PadRect
    assert PadRect(0, 0, 0.6, 1.6, 0).aabb_half() == (0.3, 0.8)
    assert PadRect(0, 0, 0.6, 1.6, 90).aabb_half() == (0.8, 0.3)
    assert PadRect(0, 0, 0.6, 1.6, 180).aabb_half() == (0.3, 0.8)
    assert PadRect(0, 0, 0.6, 1.6, 270).aabb_half() == (0.8, 0.3)
    rect = PadRect(5, 5, 0.6, 1.6, 30)
    xs, ys = zip(*rect.corners(), strict=True)
    assert rect.aabb() == pytest.approx((min(xs), min(ys), max(xs), max(ys)))
    # KiCad's sense: a positive angle is clockwise on the y-down board, so the
    # long (h) axis of a pad at +30 leans towards +x as y grows (DRC-measured:
    # the F0-A30 rows of ``_MEASURED``).
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    assert rect.to_local(5 + 0.8 * s, 5 + 0.8 * c) == pytest.approx((0.0, 0.8))


def test_the_helper_agrees_with_kicad_drc(tmp_path):
    """Live re-measurement: the whole probe, through KiCad's DRC, against the
    product reader. Skips without kicad-cli."""
    from silkroute.core import sexpr
    from silkroute.core.pad_rect import iter_file_pad_rects

    from kicad_mcp.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except (OSError, RuntimeError):
        pytest.skip("kicad-cli not found — the DRC oracle is unavailable")
    footprints, vias, n = [], [], 0
    for side in ("F", "B"):
        for frot in (0, 90, 180, 270, 45):
            for pad_angle in sorted({0, 90, 30, frot, (frot + 90) % 360}):
                at = (20 + 12 * (n % 8), 20 + 12 * (n // 8))
                footprints.append(_footprint(f"Q{n}", at, frot, pad_angle, side=side))
                n += 1
    for shape in ("roundrect", "oval"):
        for frot, pad_angle in ((90, 90), (45, 45), (0, 30)):
            at = (20 + 12 * (n % 8), 20 + 12 * (n // 8))
            footprints.append(_footprint(f"Q{n}", at, frot, pad_angle, shape=shape))
            n += 1
    pcb = tmp_path / "probe.kicad_pcb"
    pcb.write_text(_board(footprints))
    rects = {}
    for fp, pad, rect in iter_file_pad_rects(sexpr.load(pcb)):
        ref = next(str(c[2]).strip('"') for c in fp
                   if isinstance(c, list) and sexpr.tag_of(c) == "property")
        rects[ref] = (rect, str(sexpr._sym(pad[3]) or pad[3]))
        for k in range(8):
            t = math.radians(45 * k + 10)
            vias.append(_via(round(rect.cx + 1.7 * math.cos(t), 4),
                             round(rect.cy + 1.7 * math.sin(t), 4)))
    pcb.write_text(_board(footprints, vias))
    (tmp_path / "probe.kicad_pro").write_text("{}")
    (tmp_path / "probe.kicad_dru").write_text(
        "(version 1)\n(rule wide (constraint clearance (min 2.5mm)))\n")
    report = tmp_path / "drc.json"
    subprocess.run([cli, "pcb", "drc", "--format", "json", "--severity-all",
                    "--units", "mm", "-o", str(report), str(pcb)],
                   capture_output=True, check=False, timeout=300)
    if not report.exists():
        pytest.skip("kicad-cli could not load the probe board")
    seen = 0
    for v in json.loads(report.read_text())["violations"]:
        if v["type"] != "clearance":
            continue
        actual = float(re.search(r"actual ([\d.]+) mm", v["description"]).group(1))
        pad = next(i for i in v["items"] if i["description"].startswith("Pad"))
        via = next(i for i in v["items"] if i["description"].startswith("Via"))
        rect, shape = rects[re.search(r"of (Q\d+)", pad["description"]).group(1)]
        gap = rect.distance(via["pos"]["x"], via["pos"]["y"]) - VIA_MM / 2
        if shape == "rect":
            assert gap == pytest.approx(actual, abs=2e-4), (pad, via)
        else:
            assert gap <= actual + 2e-4, (pad, via)
        seen += 1
    assert seen == n * 8


# ---- the guard ---------------------------------------------------------------
#
# One pad of net C, size 0.8 x 1.0, footprint at (100, 100). A net-A 0.6 mm via,
# board clearance 0.2 mm. ``gap`` is the true ring-to-pad copper gap.

_GUARD_PAD = (0.8, 1.0)


def _guard_board(tmp_path, frot, pad_angle, side="F"):
    pcb = tmp_path / f"rot{frot}_{pad_angle}_{side}.kicad_pcb"
    pcb.write_text(_board([_footprint("Q1", (100, 100), frot, pad_angle,
                                      side=side, size=_GUARD_PAD)]))
    return pcb


@pytest.mark.parametrize("frot, pad_angle, side, at, gap", [
    # unrotated: both rules agree
    (0, 0, "F", (102.05, 100.3), 0.15), (0, 0, "F", (101.2, 101.25), 0.15),
    (0, 0, "F", (102.15, 100.3), 0.25), (0, 0, "F", (101.2, 101.35), 0.25),
    # footprint at 90, as the emitter writes it (pad angle 90): the pad is 1.0
    # wide x 0.8 tall, centred (100.3, 98.8)
    (90, 90, "F", (101.25, 98.8), 0.15),     # was KEPT, read as 0.25
    (90, 90, "F", (100.3, 99.75), 0.25),     # was REFUSED, read as 0.15
    (90, 90, "F", (101.35, 98.8), 0.25), (90, 90, "F", (100.3, 99.65), 0.15),
    # 270, and the back side: the same reading
    (270, 270, "F", (98.75, 101.2), 0.15),   # was KEPT
    (270, 270, "F", (99.7, 100.25), 0.25),   # was REFUSED
    (90, 90, "B", (101.25, 98.8), 0.15), (90, 90, "B", (100.3, 99.75), 0.25),
    # a pad with its OWN quarter turn inside an unrotated footprint, and inside
    # a footprint at 90 (file angle 180: back to 0.8 wide x 1.0 tall)
    (0, 90, "F", (102.15, 100.3), 0.15), (0, 90, "F", (101.2, 101.25), 0.25),
    (90, 180, "F", (101.25, 98.8), 0.25), (90, 180, "F", (100.3, 99.75), 0.15),
    # half turn: nothing to exchange
    (180, 180, "F", (97.95, 99.7), 0.15), (180, 180, "F", (98.8, 98.65), 0.25),
])
def test_pad_guard_reads_the_pad_angle_as_the_file_stores_it(
        tmp_path, frot, pad_angle, side, at, gap):
    pcb = _guard_board(tmp_path, frot, pad_angle, side)
    declined: list = []
    kept = _pad_short_filter(pcb, [FixedVia(net="A", at_mm=at)], via_size_mm=VIA_MM,
                             clearance_mm=0.2, declined=declined)
    if gap < 0.2:
        assert kept == []
        assert declined[0]["conflicts"][0]["pad"] == "Q1.1"
        assert declined[0]["conflicts"][0]["gap_mm"] == pytest.approx(gap, abs=1e-4)
    else:
        assert len(kept) == 1
        assert declined == []


@pytest.mark.parametrize("frot, pad_angle", [(0, 0), (90, 90), (270, 270), (45, 45),
                                             (0, 30), (90, 120)])
def test_pad_guard_keeps_a_via_that_clears_by_a_margin(tmp_path, frot, pad_angle):
    """1.5 mm from the pad centre is at least 0.56 mm of copper gap whichever
    way the 0.8 x 1.0 pad is turned; a via on the pad is refused at any angle."""
    pcb = _guard_board(tmp_path, frot, pad_angle)
    a = math.radians(-frot)
    cx = 100 + _PAD_AT[0] * math.cos(a) - _PAD_AT[1] * math.sin(a)
    cy = 100 + _PAD_AT[0] * math.sin(a) + _PAD_AT[1] * math.cos(a)
    ring = [FixedVia(net="A", at_mm=(cx + 1.5 * math.cos(math.radians(t)),
                                     cy + 1.5 * math.sin(math.radians(t))))
            for t in range(0, 360, 30)]
    assert _pad_short_filter(pcb, ring, via_size_mm=VIA_MM, clearance_mm=0.2) == ring
    declined: list = []
    assert _pad_short_filter(pcb, [FixedVia(net="A", at_mm=(cx, cy))],
                             via_size_mm=VIA_MM, clearance_mm=0.2,
                             declined=declined) == []
    assert declined[0]["conflicts"][0]["gap_mm"] == pytest.approx(-0.3)
    # its own net's pad is not an obstacle
    assert len(_pad_short_filter(pcb, [FixedVia(net="C", at_mm=(cx, cy))],
                                 via_size_mm=VIA_MM, clearance_mm=0.2)) == 1


def test_pad_guard_at_a_non_orthogonal_angle_follows_the_turned_rectangle(tmp_path):
    """Footprint at 45 (pad angle 45), pad 0.6 x 1.6 — KiCad's measured gaps
    from ``_MEASURED``. The guard refuses exactly the vias inside the clearance
    and reports the measured gap; none is kept inside it."""
    key = ("F", 45, 45, "rect", (56, 44))
    pcb = tmp_path / "f45.kicad_pcb"
    pcb.write_text(_board([_footprint("Q1", key[4], 45, 45)]))
    for vx, vy, actual in _MEASURED[key]:
        for clearance in (0.5, 0.58, 0.7, 0.9, 1.2):
            declined: list = []
            kept = _pad_short_filter(pcb, [FixedVia(net="A", at_mm=(vx, vy))],
                                     via_size_mm=VIA_MM, clearance_mm=clearance,
                                     declined=declined)
            if actual < clearance:
                assert kept == [], (vx, vy, clearance)
                assert declined[0]["conflicts"][0]["gap_mm"] == pytest.approx(
                    actual, abs=2e-4)
            else:
                assert len(kept) == 1, (vx, vy, clearance)
                assert declined == []


@pytest.mark.parametrize("frot, pad_angle", [(0, 0), (90, 90), (270, 270), (45, 45)])
def test_pad_guard_off_a_corner_measures_to_the_corner(tmp_path, frot, pad_angle):
    """Diagonally off a corner of the 0.8 x 1.0 pad, in the pad's own frame:
    (0.4, 0.4) out is 0.266 mm of gap — kept at 0.2 mm clearance (the square-
    cornered box refused it); (0.35, 0.35) out is 0.195 mm — refused."""
    pcb = _guard_board(tmp_path, frot, pad_angle)
    a, t = math.radians(-frot), math.radians(-pad_angle)
    cx = 100 + _PAD_AT[0] * math.cos(a) - _PAD_AT[1] * math.sin(a)
    cy = 100 + _PAD_AT[0] * math.sin(a) + _PAD_AT[1] * math.cos(a)

    def at(u, v):                       # pad frame -> board
        return (cx + u * math.cos(t) - v * math.sin(t),
                cy + u * math.sin(t) + v * math.cos(t))

    for su, sv in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
        clear = FixedVia(net="A", at_mm=at(su * 0.8, sv * 0.9))
        close = FixedVia(net="A", at_mm=at(su * 0.75, sv * 0.85))
        declined: list = []
        kept = _pad_short_filter(pcb, [clear, close], via_size_mm=VIA_MM,
                                 clearance_mm=0.2, declined=declined)
        assert kept == [clear]
        assert declined[0]["conflicts"][0]["gap_mm"] == pytest.approx(0.195, abs=1e-4)


# ---- the audit ---------------------------------------------------------------

@pytest.mark.parametrize("frot, pad_angle, at, shorts", [
    # footprint at 90, pad 1.0 wide x 0.8 tall at (100.3, 98.8)
    (90, 90, (101.05, 98.8), True),     # ring overlaps the pad's real end — was MISSED
    (90, 90, (100.3, 99.55), False),    # 0.05 mm clear of its real edge — was REPORTED
    (270, 270, (98.95, 101.2), True), (270, 270, (99.7, 100.45), False),
    (0, 0, (101.85, 100.3), True), (0, 0, (101.95, 100.3), False),
    (0, 0, (101.2, 101.05), True), (0, 0, (101.2, 101.15), False),
    # off a corner of the unrotated pad (corner at (101.6, 100.8)): a 0.3 mm
    # ring radius reaches it from 0.297 mm away and not from 0.311 mm (the
    # square-cornered box called both a short)
    (0, 0, (101.81, 101.01), True), (0, 0, (101.82, 101.02), False),
])
def test_the_audit_reads_the_pad_angle_as_the_file_stores_it(
        tmp_path, frot, pad_angle, at, shorts):
    pcb = tmp_path / "audit.kicad_pcb"
    pcb.write_text(_board([_footprint("Q1", (100, 100), frot, pad_angle,
                                      size=_GUARD_PAD), _NET_A_PAD], [_via(*at)]))
    expect = [("Q1.1", "C", "A")] if shorts else []
    assert via_pad_shorts(pcb) == expect
    assert via_pad_shorts(pcb.read_text()) == expect


def test_the_filter_and_the_audit_agree_on_every_probe_via(tmp_path):
    """One rule, two callers (SR-1353): a via the filter keeps at zero clearance
    is one the audit does not report, and the reverse, at every angle."""
    for frot, pad_angle in ((0, 0), (90, 90), (270, 270), (45, 45), (0, 30), (90, 180)):
        fp = _footprint("Q1", (100, 100), frot, pad_angle, size=_GUARD_PAD)
        a = math.radians(-frot)
        cx = 100 + _PAD_AT[0] * math.cos(a) - _PAD_AT[1] * math.sin(a)
        cy = 100 + _PAD_AT[0] * math.sin(a) + _PAD_AT[1] * math.cos(a)
        for i in range(24):
            for dist in (0.5, 0.75, 0.85, 1.0):
                t = math.radians(15 * i)
                at = (round(cx + dist * math.cos(t), 4), round(cy + dist * math.sin(t), 4))
                pcb = tmp_path / "agree.kicad_pcb"
                pcb.write_text(_board([fp, _NET_A_PAD], [_via(*at)]))
                kept = _pad_short_filter(pcb, [FixedVia(net="A", at_mm=at)],
                                         via_size_mm=VIA_MM, clearance_mm=0.0)
                assert bool(kept) == (via_pad_shorts(pcb) == []), (frot, pad_angle, at)


# ---- the other three readers -------------------------------------------------

def test_ic_pad_geometry_half_extents_on_a_quarter_turned_ic(tmp_path):
    from kicad_mcp.authoring.recipes.hot_loop_stubs import _ic_pad_geometry
    for frot, pad_angle, half in ((0, 0, (0.4, 0.5)), (90, 90, (0.5, 0.4)),
                                  (270, 270, (0.5, 0.4)), (180, 180, (0.4, 0.5)),
                                  (90, 180, (0.4, 0.5))):
        pcb = _guard_board(tmp_path, frot, pad_angle)
        (geo,) = _ic_pad_geometry(pcb, "Q1")
        assert geo["half"] == pytest.approx(half), (frot, pad_angle)


def test_ground_truth_pad_polygon_on_a_quarter_turned_footprint():
    from kicad_mcp.authoring.recipes.ground_truth_runner import pad_world_poly, parse_pcb
    for frot, pad_angle, (hx, hy), centre in (
            (0, 0, (0.4, 0.5), (101.2, 100.3)), (90, 90, (0.5, 0.4), (100.3, 98.8)),
            (270, 270, (0.5, 0.4), (99.7, 101.2)), (90, 180, (0.4, 0.5), (100.3, 98.8))):
        pcb = parse_pcb(_board([_footprint("Q1", (100, 100), frot, pad_angle,
                                           size=_GUARD_PAD)]))
        fp = pcb["footprints"]["Q1"]
        xs, ys = zip(*pad_world_poly(fp, fp["pads"][0]), strict=True)
        assert (min(xs), max(xs)) == pytest.approx((centre[0] - hx, centre[0] + hx))
        assert (min(ys), max(ys)) == pytest.approx((centre[1] - hy, centre[1] + hy))


def test_no_reader_under_recipes_adds_the_footprint_rotation_to_a_pad_angle():
    """The pattern itself, so a sixth copy does not come back: a product file
    that sums a footprint rotation and a pad rotation read from a board."""
    from tests.util.product_tree import product_files
    pat = re.compile(r"frot\s*\+\s*prot|prot\s*\+\s*frot|_fp_rot\.get\([^)]*\)\s*\+"
                     r"|math\.radians\(prot\)\s*\+\s*fr\b")
    hits = [f"{rel}:{n}" for rel, path in product_files().items()
            for n, line in enumerate(path.read_text().splitlines(), 1)
            if pat.search(line) and not line.lstrip().startswith("#")]
    assert hits == []


def test_sw_escape_obstacles_on_quarter_turned_parts_have_their_real_extents():
    """``generate_sw_escape`` hands its clearance guard every other part's pads
    as ``(x, y, half_w, half_h)``. On the tracked tps61235 board the parts at
    90 / 270 used to arrive with the two halves exchanged. The expected boxes
    are read the way ``test_sw_escape_board_wide_1463`` reads them (catalog
    pads carry no angle of their own, so the footprint's quarter turn alone
    swaps the size) — not through the helper under test."""
    from kicad_mcp import sexpr
    from kicad_mcp.analysis.pdn import _parse_at, _parse_pads
    from tests import test_sw_escape_board_wide_1463 as base

    bound, circuit, pcb = base._tps61235()
    _out, seen = base._capture(bound, circuit, pcb)
    obst = {(round(x, 4), round(y, 4)): (hx, hy)
            for x, y, hx, hy in seen["kwargs"]["board_obst"]}
    doc = sexpr.load(pcb)
    rot = {}
    for fp in sexpr.find_all(doc, "footprint"):
        ref = next(str(p[2]) for p in sexpr.find_all(fp, "property")
                   if len(p) >= 3 and str(p[1]) == "Reference")
        rot[ref] = _parse_at(fp)[2]
    turned = 0
    for (ref, _num), pad in _parse_pads(doc).items():
        key = (round(pad.world_at[0], 4), round(pad.world_at[1], 4))
        if key not in obst:
            continue
        w, h = pad.size_mm
        quarter = round(rot[ref] % 180.0, 6) == 90.0
        if quarter:
            w, h = h, w
        assert obst[key] == pytest.approx((w / 2, h / 2)), (ref, _num, rot[ref])
        turned += quarter and abs(w - h) > 1e-6
    assert turned >= 2, "the board no longer has a non-square pad on a turned part"


# ---- the emitter's own dialect -----------------------------------------------

@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_file_reading_matches_the_emitters_own_boxes_at_every_quarter_turn(
        tmp_path, layer):
    """``build_pcb`` writes each pad's angle as the footprint's rotation; the
    reader must get back the box the emitter placed (``_circuit_pad_boxes``,
    the SR-3419 inline guard — the one reading the issue found right). Checked
    for a chip part and an SOIC at 0 / 90 / 180 / 270, front and back, and the
    wide-net conflict rule and the file filter must then agree on a via."""
    from silkroute.core import sexpr
    from silkroute.core.pad_rect import iter_file_pad_rects

    from kicad_mcp.authoring.pcb.board_emit import build_pcb
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    from kicad_mcp.authoring.pcb.stitching import _circuit_pad_boxes, _wide_via_conflicts

    parts, nets = [], []
    for i, (fp, rot) in enumerate((f, r) for f in ("0805", "SOIC-8")
                                  for r in (0, 90, 180, 270)):
        part = {"ref": f"X{i}", "value": "x", "footprint": fp,
                "pcb_at_mm": [20 + 15 * (i % 4), 20 + 15 * (i // 4)],
                "pcb_rotation_deg": float(rot)}
        if layer == "B.Cu":
            part["layer"] = layer
        parts.append(part)
        nets += [{"name": f"N{i}_{pad}", "nodes": [[f"X{i}", pad]]} for pad in ("1", "2")]
    spec = {"board": {"layers": 2, "size_mm": [80, 50]}, "parts": parts, "nets": nets}
    pcb = tmp_path / "emit.kicad_pcb"
    build_pcb(spec, pcb, place_board=False)

    want = {name: box for *box, _net, name in _circuit_pad_boxes(parse_spec(spec))}
    got = {}
    for fp, pad, rect in iter_file_pad_rects(sexpr.load(pcb)):
        ref = next(str(c[2]).strip('"') for c in fp
                   if isinstance(c, list) and sexpr.tag_of(c) == "property")
        got[f"{ref}.{str(pad[1]).strip(chr(34))}"] = rect.aabb()
    assert set(got) == set(want)
    assert len(got) == 4 * 2 + 4 * 8
    turned = 0
    for name, box in want.items():
        assert got[name] == pytest.approx(tuple(box), abs=1e-6), name
        w, h = box[2] - box[0], box[3] - box[1]
        turned += abs(w - h) > 1e-6
    assert turned >= 16
    # the same verdict from the circuit and from the file, at the face of X1.1
    # (an 0805 at 90): 0.15 mm and 0.25 mm of gap against 0.2 mm clearance
    _x0, y0, x1, y1 = want["X1.1"]
    cy = (y0 + y1) / 2
    boxes = _circuit_pad_boxes(parse_spec(spec))
    for gap in (0.15, 0.25):
        at = (x1 + VIA_MM / 2 + gap, cy)
        in_memory = _wide_via_conflicts(boxes, "N1_2", *at, via_size_mm=VIA_MM,
                                        clearance_mm=0.2)
        from_file = _pad_short_filter(pcb, [FixedVia(net="N1_2", at_mm=at)],
                                      via_size_mm=VIA_MM, clearance_mm=0.2)
        assert bool(in_memory) == (from_file == []) == (gap < 0.2), gap
