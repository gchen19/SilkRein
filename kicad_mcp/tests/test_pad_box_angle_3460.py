"""SR-3460 — pad boxes read off a board with the pad's angle ignored or mis-applied.

A board file's pad angle is ABSOLUTE and orients the pad's ``(size w h)``
rectangle by ``R(-A)`` about its centre (SR-3442, measured against KiCad 10's
DRC; :mod:`silkroute.core.pad_rect` is that reading). The sites below did
something else, in three ways:

* took ``(size w h)`` as if every pad were at 0° — width and height exchanged
  on every pad of a quarter-turned footprint: the exposed-pad extent (the
  thermal via field's rectangle), the antenna radiator bbox of the keep-out
  rule and of its generator, the chip-antenna pads bbox, the pad-port axis;
* used the footprint's rotation and ignored the pad's own angle — right for
  our emitter, wrong for a library pad drawn at 90° inside its footprint: the
  silk-over-pad audit, and one test's own obstacle boxes;
* turned by the right angle the wrong way, or in the wrong frame: the 3D
  height record's footprint-local pad box, ``vias_under_pad``.

Each test builds a board with a non-square pad, reads the site, and compares
with ``pad_rect``. The cases are ``(footprint angle F, pad angle A as the file
stores it)``; ``A = F`` is a pad drawn at 0° in a turned footprint, ``A = F +
90`` a library pad drawn at 90°.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest
from silkroute.core import sexpr
from silkroute.core.pad_rect import PadRect, file_pad_rect

_AT = (50.0, 40.0)
#: (F, A): unturned control, the quarter turns, 45°, and a library pad drawn at
#: 90° inside a footprint at 0° and at 90° (270° inside one at 90° is A = 0).
CASES = [(0, 0), (90, 90), (270, 270), (45, 45), (0, 90), (90, 180), (90, 0)]
_IDS = [f"F{f}-A{a}" for f, a in CASES]
TURNED = [c for c in CASES if c != (0, 0)]


def _pad(num, at, angle, size, net=(2, "C"), side="F") -> str:
    pat = f"{at[0]} {at[1]}" + (f" {angle:g}" if angle else "")
    return (f'    (pad "{num}" smd rect (at {pat}) (size {size[0]} {size[1]})'
            f' (layers "{side}.Cu" "{side}.Mask") (net {net[0]} "{net[1]}"))')


def _footprint(ref, frot, pads, at=_AT, extra="") -> str:
    fat = f"{at[0]} {at[1]}" + (f" {frot:g}" if frot else "")
    return (f'  (footprint "t:P" (layer "F.Cu") (at {fat})\n'
            f'    (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")\n'
            f'      (effects (font (size 1 1) (thickness 0.15))))\n'
            + extra + "\n".join(pads) + ")")


def _board(tmp_path, *footprints, extra="") -> object:
    text = ('(kicad_pcb (version 20241229) (generator "test")\n'
            '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
            '  (net 0 "") (net 1 "GND") (net 2 "C") (net 3 "D")\n'
            + "\n".join(footprints) + "\n" + extra + ")\n")
    path = tmp_path / "b.kicad_pcb"
    path.write_text(text)
    return path


def _want(frot, local, angle, size, at=_AT) -> tuple:
    """The pad's world AABB under the DRC-verified reading."""
    return file_pad_rect((*at, frot), (*local, angle), size).aabb()


def _union(boxes) -> tuple:
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def test_the_cases_would_show_an_exchanged_pad():
    """The control on the probe: at every turned case the true box differs, by
    far more than the tolerance used below, from at least one of the wrong
    readings (angle ignored, the footprint's angle, the two added)."""
    for frot, angle in TURNED:
        true = _want(frot, (0.0, 0.0), angle, (2.0, 3.4))
        wrong = [_want(frot, (0.0, 0.0), a, (2.0, 3.4))
                 for a in (0.0, frot, frot + angle)]     # ignored / footprint's / SR-3442
        assert max(abs(a - b) for w in wrong
                   for a, b in zip(true, w, strict=True)) > 0.3


# ---- size taken as if the pad were at 0° -------------------------------------

_EP_SIZE = (2.0, 3.4)
_LEADS = [(f"{i + 1}", (sx * 1.9, -1.2 + 0.8 * (i % 4))) for i, sx in
          enumerate((-1, -1, -1, -1, 1, 1, 1, 1))]


def _qfn(frot, angle) -> str:
    """An 8-lead package with an exposed pad ``9``, every pad at file angle
    ``angle`` (leads keep their own 0° drawing: only the EP is the subject)."""
    pads = [_pad(n, at, frot, (0.3, 0.8), net=(3, "D")) for n, at in _LEADS]
    pads.append(_pad("9", (0.1, -0.2), angle, _EP_SIZE, net=(1, "GND")))
    return _footprint("U1", frot, pads)


@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_exposed_pad_extent_is_the_turned_pad(tmp_path, frot, angle):
    """``thermal_geometry.exposed_pad_extent`` — the rectangle the thermal via
    field is laid in and the considerations grader counts vias in."""
    from kicad_mcp.analysis.pdn import _parse_pads
    from kicad_mcp.analysis.thermal_geometry import exposed_pad_extent

    pads = _parse_pads(sexpr.load(_board(tmp_path, _qfn(frot, angle))))
    assert exposed_pad_extent(pads, "U1") == pytest.approx(
        _want(frot, (0.1, -0.2), angle, _EP_SIZE), abs=1e-9)


def test_exposed_pad_extent_still_reads_a_pad_with_no_angle_field():
    """Callers hand in duck-typed pads (a ``size_mm`` and a ``world_at``); one
    without ``rot_deg`` is a pad at 0°."""
    from kicad_mcp.analysis.thermal_geometry import exposed_pad_extent

    pads = {("U1", "9"): SimpleNamespace(size_mm=(2.0, 3.4), world_at=(5.0, 5.0))}
    pads.update({("U1", str(i)): SimpleNamespace(size_mm=(0.3, 0.8), world_at=(8.0, i))
                 for i in range(1, 9)})
    assert exposed_pad_extent(pads, "U1") == pytest.approx((4.0, 3.3, 6.0, 6.7))


_ANT_PADS = [("1", (-1.5, 0.2), (0.5, 2.0)), ("2", (1.5, 0.2), (0.6, 1.4))]


def _antenna(frot, angle) -> str:
    return _footprint("AE1", frot, [
        _pad(n, at, angle, size, net=(2 + i, "CD"[i]))
        for i, (n, at, size) in enumerate(_ANT_PADS)])


def _antenna_want(frot, angle) -> tuple:
    return _union(_want(frot, at, angle, size) for _n, at, size in _ANT_PADS)


@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_antenna_rule_radiator_bbox_is_the_turned_pads(tmp_path, frot, angle):
    """``antenna_rules._antenna_geometry`` — what the keep-out rule samples."""
    from kicad_mcp.analysis.antenna_rules import _antenna_geometry
    from kicad_mcp.analysis.pdn import _parse_pcb

    path = _board(tmp_path, _antenna(frot, angle))
    geo = _antenna_geometry(sexpr.load(path), _parse_pcb(path), "AE1")
    assert geo["radiator"] == pytest.approx(_antenna_want(frot, angle), abs=1e-9)


@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_antenna_keepout_generator_sizes_from_the_turned_pads(tmp_path, frot, angle):
    """``antenna_keepout._antenna_boxes`` — what the generated rule area is
    sized from; it must be the box the rule above samples."""
    from kicad_mcp.analysis.antenna_rules import _antenna_geometry
    from kicad_mcp.analysis.pdn import _parse_pcb
    from kicad_mcp.authoring.antenna_keepout import _antenna_boxes

    path = _board(tmp_path, _antenna(frot, angle))
    pcb = _parse_pcb(path)
    got = _antenna_boxes(path, pcb, "AE1")["radiator"]
    assert got == pytest.approx(_antenna_want(frot, angle), abs=1e-9)
    assert got == pytest.approx(
        _antenna_geometry(sexpr.load(path), pcb, "AE1")["radiator"], abs=1e-12)


@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_chip_antenna_pads_bbox_is_the_turned_pads(tmp_path, frot, angle):
    """``chip_antenna_static._chip_from_pads`` — ``pads_bbox`` is the box the
    mounting rule measures to the board edge."""
    from kicad_mcp.analysis.pdn import _parse_pcb
    from kicad_mcp.openems.chip_antenna_static import _chip_from_pads

    pcb = _parse_pcb(_board(tmp_path, _antenna(frot, angle)))
    pads = {num: p for (ref, num), p in pcb["pads"].items() if ref == "AE1"}
    _chip, bbox = _chip_from_pads(pads, "1", "AE1", True, [])
    # the module rounds its rectangles to 6 decimals
    assert tuple(bbox) == pytest.approx(_antenna_want(frot, angle), abs=1e-6)


@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_pad_port_axis_follows_the_pad_as_it_lies_on_the_board(tmp_path, frot, angle):
    """``run_nets.pad_ports`` — with no trace ending on the pad, the port is
    transverse to the pad's long side AS IT LIES ON THE BOARD. A (size 0.6 1.6)
    pad at 90° is long in x. At 45° neither axis is longer and the tie goes
    where an equal-sided pad always went (``"y"``)."""
    from kicad_mcp.openems.run_nets import pad_ports

    path = _board(tmp_path, _footprint("J1", frot, [_pad("1", (1.2, 0.3), angle, (0.6, 1.6))]))
    hx, hy = PadRect(0.0, 0.0, 0.6, 1.6, angle).aabb_half()
    (port,) = pad_ports(path, "C")
    assert port["axis"] == ("y" if hx >= hy - 1e-9 else "x")
    assert port["width_mm"] == pytest.approx(0.6)
    if angle % 180 == 90:
        assert port["axis"] == "y"
    if angle % 180 == 0:
        assert port["axis"] == "x"


# ---- footprint rotation used, the pad's own angle ignored --------------------

@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_silk_audit_pad_boxes_use_the_pads_own_angle(tmp_path, frot, angle):
    """``orientation_audit._read_parts`` — the pad AABBs the silk-over-pad
    audit grades against."""
    from kicad_mcp.authoring.pcb import orientation_audit

    path = _board(tmp_path, _antenna(frot, angle))
    (part,) = orientation_audit._read_parts(sexpr, sexpr.load(path))
    want = [_want(frot, at, angle, size) for _n, at, size in _ANT_PADS]
    assert len(part["pads_world"]) == len(want)
    for got, box in zip(part["pads_world"], want, strict=True):
        assert got == pytest.approx(box, abs=1e-9)


@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_the_sw_escape_tests_own_obstacle_boxes(tmp_path, frot, angle):
    """``test_sw_escape_board_wide_1463._foreign_pad_boxes`` — a test's ruler is
    a pad-box builder too."""
    from tests.test_sw_escape_board_wide_1463 import _foreign_pad_boxes

    path = _board(tmp_path, _antenna(frot, angle))
    boxes = _foreign_pad_boxes(path, SimpleNamespace(nets=[]), "SW")
    for num, at, size in _ANT_PADS:
        assert boxes[("AE1", num)] == pytest.approx(_want(frot, at, angle, size), abs=1e-9)


# ---- the right angle, the wrong frame or the wrong way -----------------------

@pytest.mark.parametrize(("frot", "angle"), CASES, ids=_IDS)
def test_height_record_pad_box_is_footprint_local(tmp_path, frot, angle):
    """``threed.heights._pad_bbox_local`` — a footprint-LOCAL box, so the size
    turns by the pad's LOCAL angle ``A − F``; ``world_bbox`` then turns the box
    by ``F``. At a quarter turn the world box must be the pads' own."""
    from kicad_mcp.threed.heights import iter_pcb_footprints

    (rec,) = iter_pcb_footprints(_board(tmp_path, _antenna(frot, angle)))
    local = _union(PadRect(at[0], at[1], size[0], size[1], angle - frot).aabb()
                   for _n, at, size in _ANT_PADS)
    assert rec.pad_bbox_local == pytest.approx(local, abs=1e-9)
    if frot % 90 == 0:
        assert rec.world_bbox() == pytest.approx(_antenna_want(frot, angle), abs=1e-9)


@pytest.mark.parametrize("angle", [0, 30, 45, 90, 120, 210])
def test_vias_under_pad_turns_the_point_the_right_way(angle):
    """``thermal.vias_under_pad`` — the via's offset goes into the pad's frame
    by ``R(+A)`` (the inverse of ``R(-A)``). ``R(-A)`` agrees at multiples of
    90° and tests the pad's mirror image at any other angle."""
    from kicad_mcp.analysis.thermal import vias_under_pad

    rect = PadRect(10.0, 20.0, 0.6, 3.0, float(angle))
    pad = SimpleNamespace(world_at=(10.0, 20.0), size_mm=(0.6, 3.0), rot_deg=float(angle))
    # a ring of points 1.3 mm out: inside along the long axis only
    vias = [SimpleNamespace(at=(10.0 + 1.3 * math.cos(math.radians(t)),
                                20.0 + 1.3 * math.sin(math.radians(t))))
            for t in range(0, 360, 5)]
    want = [v.at for v in vias if rect.distance(*v.at) == 0.0]
    assert want, "the probe ring misses the pad"
    assert [v.at for v in vias_under_pad(pad, vias)] == want
    grown = PadRect(10.0, 20.0, 0.6 + 0.4, 3.0 + 0.4, float(angle))
    assert [v.at for v in vias_under_pad(pad, vias, margin_mm=0.2)] == [
        v.at for v in vias if grown.distance(*v.at) == 0.0]


@pytest.mark.parametrize("own", [0.0, 45.0, 30.0])
@pytest.mark.parametrize("rot", [0.0, 90.0])
def test_inline_wide_net_guard_reads_the_catalogs_pad_angle(monkeypatch, own, rot):
    """``stitching._circuit_pad_boxes`` (SR-3419) — the circuit frame: a library
    pad drawn at a non-quarter angle is listed in the catalog's ``pad_angles``
    with its size un-swapped, and its box is that rectangle's bounding box."""
    from kicad_mcp.authoring.pcb import stitching
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec

    entry = {"pads": [("1", (0.0, 0.0), (0.6, 1.6)), ("2", (3.0, 0.0), (0.6, 1.6))],
             "attr": "smd", "namespace": "t",
             "pad_angles": ({"1": own} if own else {})}
    monkeypatch.setitem(stitching.FOOTPRINT_CATALOG, "T_3460", entry)
    circuit = parse_spec({
        "board": {"layers": 2, "size_mm": [40, 30]},
        "parts": [{"ref": "X1", "value": "x", "footprint": "T_3460",
                   "pcb_at_mm": [10.0, 12.0], "pcb_rotation_deg": rot}],
        "nets": [{"name": "A", "nodes": [["X1", "1"]]},
                 {"name": "B", "nodes": [["X1", "2"]]}]})
    boxes = {name: box for *box, _net, name in stitching._circuit_pad_boxes(circuit)}
    assert boxes["X1.1"] == pytest.approx(
        PadRect(10.0, 12.0, 0.6, 1.6, rot + own).aabb(), abs=1e-9)
    hx, hy = PadRect(0.0, 0.0, 0.6, 1.6, rot).aabb_half()
    x0, y0, x1, y1 = boxes["X1.2"]
    assert ((x1 - x0) / 2, (y1 - y0) / 2) == pytest.approx((hx, hy), abs=1e-9)


# ---- openEMS readers: a pad off the quarter turns ----------------------------

@pytest.mark.parametrize("angle", [0.0, 90.0, 45.0, 30.0])
def test_diagnose_signal_copper_is_the_turned_rectangle(angle):
    """``openems.diagnose._signal_polys`` — the signal net's pad as a polygon.
    A polygon can be the turned rectangle itself, at any angle."""
    from kicad_mcp.openems.diagnose import _GEOM_TOL_MM, _signal_polys

    pad = SimpleNamespace(net_id=2, world_at=(10.0, 20.0), size_mm=(0.6, 1.6),
                          rot_deg=angle)
    (poly,) = _signal_polys({"tracks": [], "pads": {("J1", "1"): pad}}, 2)
    want = PadRect(10.0, 20.0, 0.6 + _GEOM_TOL_MM, 1.6 + _GEOM_TOL_MM, angle).corners()
    assert len(poly) == 4
    assert [c for pt in sorted(poly) for c in pt] == pytest.approx(
        [c for pt in sorted(want) for c in pt], abs=1e-9)


@pytest.mark.parametrize("angle", [0.0, 90.0, 45.0, 30.0])
def test_region_pad_lattice_covers_the_turned_pad(angle):
    """``openems.region._corridor_refine_lines`` — the pad launch lattice spans
    the pad's bounding box as it lies on the board (plus the halo)."""
    from kicad_mcp.openems.region import _corridor_refine_lines

    pad = SimpleNamespace(world_at=(10.0, 20.0), size_mm=(0.6, 1.6), rot_deg=angle)
    lines = _corridor_refine_lines([], 0.5, cells_across=3, halo_mm=0.0, pads=[pad])
    x0, y0, x1, y1 = PadRect(10.0, 20.0, 0.6, 1.6, angle).aabb()
    step = 0.6 / 3
    assert lines["x"][0] == pytest.approx(x0, abs=1e-4)
    assert lines["y"][0] == pytest.approx(y0, abs=1e-4)
    assert x1 - 1e-4 <= lines["x"][-1] <= x1 + step + 1e-4
    assert y1 - 1e-4 <= lines["y"][-1] <= y1 + step + 1e-4
