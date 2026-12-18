"""#310 — readers of a finished ``.kicad_pcb`` see a ``custom`` pad's copper.

#192 fixed the readers that run before the board exists. The ones that parse
the written board still took a custom pad as its ``(size …)``, which is only
the ANCHOR: 5 µm on the VQFN-HR-10 comb pad 8, whose copper is about
2.1 x 0.97 mm. ``read_placed_board`` (the placement checks) and ``pdn_parse``
(the PDN, thermal, openEMS and RF readers) saw a point.

The oracle is :func:`silkroute.core.pad_copper.iter_file_pad_copper` (SR-3462,
measured against KiCad's DRC) reading the same emitted board: every reader
under test must hold that copper, with its box at the pad's own angle tight
on it — size and centre from the same box. Library pass-through and catalog
paths, the bundled VQFN-HR-10 generator, front and back, at 0°, 90° and 33°.
"""
from __future__ import annotations

import math
from pathlib import Path

import networkx as nx
import pytest
from silkroute.analysis.analysis import pdn_graph
from silkroute.analysis.analysis.thermal import vias_under_pad
from silkroute.core.analysis.pdn_parse import _parse_pads, _Via, pad_rect_of
from silkroute.core.pad_copper import iter_file_pad_copper
from silkroute.core.pad_rect import PadRect
from silkroute.fab.authoring.panelize import _pad_rects, read_source_board
from silkroute.layout.authoring.pcb import orientation_audit, routability_oracle
from silkroute.layout.authoring.pcb.placement_board import _rotated_size, read_placed_board
from silkroute.parts.threed import heights

from kicad_mcp import sexpr
from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, register_footprint
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.test_custom_pad_primitives_183 import _MOD

# #183's comb footprint, with a Reference so the ref-keyed readers find it.
_MOD_REF = _MOD.replace(
    "(attr smd)", '(property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS"))\n\t(attr smd)')

ROTS = [0.0, 90.0, 33.0]
SIDES = ["F", "B"]
TOL = 1e-4          # a sampled circle sits within 1e-6 mm of its curve


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


@pytest.fixture
def footprints(tmp_path, monkeypatch):
    """``{path: footprint name}`` — #183's comb on the library and catalog
    paths, and the bundled VQFN-HR-10 (pad 8: a 5 µm anchor under a comb)."""
    from KicadModTree import KicadFileHandler

    from kicad_mcp.footprints import generators as G

    root = tmp_path / "libs"
    (root / "T310.pretty").mkdir(parents=True)
    mod = root / "T310.pretty" / "Comb183.kicad_mod"
    mod.write_text(_MOD_REF)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(root))
    entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
    register_footprint("Comb310_cat", entry)
    vqfn = tmp_path / "VQFN-HR-10_RPA.kicad_mod"
    KicadFileHandler(G.vqfn_hr10_rpa()).writeFile(str(vqfn))
    entry, _ = footprint_to_catalog_entry(parse_kicad_mod(vqfn))
    register_footprint("Vqfn310", entry)
    return {"library": "T310:Comb183", "catalog": "Comb310_cat", "vqfn": "Vqfn310"}


def _build(tmp_path: Path, footprint: str, rot: float, side: str) -> Path:
    out = tmp_path / "board" / "b.kicad_pcb"
    out.parent.mkdir(parents=True, exist_ok=True)
    entry = FOOTPRINT_CATALOG.get(footprint)
    nums = sorted({str(p[0]) for p in entry["pads"]}) if entry else ["1", "2", "3", "4"]
    build_pcb({"parts": [{"ref": "U1", "value": "X", "footprint": footprint,
                          "pcb_at_mm": [100.0, 80.0], "pcb_rotation_deg": rot,
                          "layer": f"{side}.Cu"}],
               "nets": [{"name": f"N{n}", "nodes": [["U1", n]]} for n in nums]},
              out, place_board=False, center_on_page=False)
    return out


def _circle(cx, cy, r, n=720):
    return [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n))
            for k in range(n)]


def _samples(cu) -> list[tuple[float, float]]:
    """Points on the outer edge of the pad's copper as ``pad_copper`` reads it:
    the anchor, every polygon vertex, every circle and capsule end sampled."""
    r = cu.rect
    pts = _circle(r.cx, r.cy, r.w / 2.0) if cu.anchor_circle else list(r.corners())
    for s in cu.primitives:
        if s.op == "circle":
            pts += _circle(*s.args)
        elif s.op == "capsule":
            a, b, width = s.args
            pts += _circle(*a, width / 2.0) + _circle(*b, width / 2.0)
        else:
            pts += list(s.args[0])
    return pts


def _oracle(path: Path) -> dict[str, tuple[list, float]]:
    """``{number: (copper samples, pad angle)}`` for every custom pad whose
    number is unique on the board."""
    rows = [(str(pad[1]), cu) for _fp, pad, cu in iter_file_pad_copper(sexpr.load(path))]
    counts: dict[str, int] = {}
    for n, _cu in rows:
        counts[n] = counts.get(n, 0) + 1
    return {n: (_samples(cu), cu.rect.angle_deg) for n, cu in rows
            if cu.is_custom and counts[n] == 1}


def _oracle_box(samples, angle: float) -> PadRect:
    """The smallest rectangle at ``angle`` round the samples."""
    frame = PadRect(0.0, 0.0, 0.0, 0.0, angle)
    loc = [frame.to_local(x, y) for x, y in samples]
    u0, u1 = min(u for u, _ in loc), max(u for u, _ in loc)
    v0, v1 = min(v for _, v in loc), max(v for _, v in loc)
    corners = PadRect((u0 + u1) / 2, (v0 + v1) / 2, u1 - u0, v1 - v0, 0.0).corners()
    # back to the board: corners of the local box, turned by the frame
    c = math.cos(math.radians(angle))
    s = math.sin(math.radians(angle))
    world = [(u * c + v * s, -u * s + v * c) for u, v in corners]
    cx = sum(x for x, _ in world) / 4
    cy = sum(y for _, y in world) / 4
    return PadRect(cx, cy, u1 - u0, v1 - v0, angle)


def _holds(box, samples, tol=TOL) -> bool:
    x0, y0, x1, y1 = box
    return all(x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol for x, y in samples)


def _close(a, b, tol=TOL) -> bool:
    return all(abs(p - q) <= tol for p, q in zip(a, b, strict=True))


CASES = [(p, r, s) for p in ("library", "catalog", "vqfn") for r in ROTS for s in SIDES]


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_pdn_parse_reads_the_copper_box(footprints, tmp_path, path, rot, side):
    """``pdn_parse``'s pad, through :func:`pad_rect_of`, is the rectangle at the
    pad's angle that is tight on the copper on all four sides — the anchor was
    5 µm to 0.2 mm."""
    board = _build(tmp_path, footprints[path], rot, side)
    oracle = _oracle(board)
    assert oracle, "the board carries no custom pad"
    pads = _parse_pads(sexpr.load(board))
    for num, (samples, _angle) in oracle.items():
        pad = pads[("U1", num)]
        rect = pad_rect_of(pad)
        loc = [rect.to_local(x, y) for x, y in samples]
        got = (min(u for u, _ in loc), max(u for u, _ in loc),
               min(v for _, v in loc), max(v for _, v in loc))
        want = (-rect.w / 2, rect.w / 2, -rect.h / 2, rect.h / 2)
        assert _close(got, want), (num, got, want)
        # and the shape itself rides along for the readers that can take it
        assert pad.copper is not None and pad.copper.is_custom


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_read_placed_board_reads_the_copper_box(footprints, tmp_path, path, rot, side):
    """``read_placed_board``: the world box, the gap core and the
    footprint-frame box are all the copper's, centre and size together."""
    board = _build(tmp_path, footprints[path], rot, side)
    oracle = _oracle(board)
    part = read_placed_board(board).parts["U1"]
    pads = {p.num: p for p in part.pads}
    for num, (samples, angle) in oracle.items():
        pad = pads[num]
        want = _oracle_box(samples, angle)
        assert _holds(pad.rect, samples), num
        assert _close(pad.rect, want.aabb()), (num, pad.rect, want.aabb())
        assert pad.core == pad.rect and pad.radius == 0.0
        assert _close(part.to_world(*pad.copper_local_at), (want.cx, want.cy)), num
        assert _close(pad.local_size, _rotated_size(want.w, want.h, angle - part.rot)), num


@pytest.mark.parametrize(("path", "rot", "side"), CASES)
def test_the_other_box_readers_hold_the_copper(footprints, tmp_path, path, rot, side):
    """The 3D-height pad hull, the panel's pad boxes and the orientation
    audit's pad boxes each hold every custom pad's copper."""
    board = _build(tmp_path, footprints[path], rot, side)
    oracle = _oracle(board)
    samples = [p for s, _a in oracle.values() for p in s]
    doc = sexpr.load(board)
    fp = next(c for c in doc if isinstance(c, list) and sexpr.tag_of(c) == "footprint")
    fx, fy, frot = [*sexpr.first(fp, "at")[1:], 0.0][:3]
    frame = PadRect(fx, fy, 0.0, 0.0, frot)
    assert _holds(heights._pad_bbox_local(fp), [frame.to_local(x, y) for x, y in samples])

    src = read_source_board(board)
    rects = {r.number: r.rect for r in _pad_rects(src)}
    for num, (pts, _a) in oracle.items():
        shifted = [(x - src.bbox[0], y - src.bbox[1]) for x, y in pts]
        assert _holds(rects[num], shifted), num

    part, = orientation_audit._read_parts(sexpr, doc)
    for pts, _a in oracle.values():
        assert any(_holds(box, pts) for box in part["pads_world"])


# --- consumers of pdn_parse's pad ----------------------------------------------


def _vqfn_pad8(footprints, tmp_path, rot=33.0, side="F"):
    """Pad 8 as ``pdn_parse`` reads it, and its copper as the oracle does."""
    board = _build(tmp_path, footprints["vqfn"], rot, side)
    doc = sexpr.load(board)
    cu = next(c for _fp, pad, c in iter_file_pad_copper(doc) if str(pad[1]) == "8")
    return _parse_pads(doc)[("U1", "8")], cu


def _far_tooth(pad, cu):
    """A point on pad 8's copper as far from its anchor as the copper goes."""
    pts = [p for s in cu.primitives if s.op == "poly" for p in s.args[0]]
    x, y = max(pts, key=lambda q: math.dist(q, pad.world_at))
    assert cu.distance(x, y) <= 1e-9
    return x, y


def test_routability_box_is_the_copper_box(footprints, tmp_path):
    pad, cu = _vqfn_pad8(footprints, tmp_path)
    assert _holds(routability_oracle._pad_world_aabb(pad), [_far_tooth(pad, cu)])
    assert _close(routability_oracle._pad_world_aabb(pad), pad_rect_of(pad).aabb())


def test_a_via_on_a_far_tooth_is_under_the_pad(footprints, tmp_path):
    """The thermal via array of a custom pad is the vias on its copper: one on
    a far tooth is in it, one in the comb's box but off the copper is not."""
    pad, cu = _vqfn_pad8(footprints, tmp_path)
    tooth = _far_tooth(pad, cu)
    box = _oracle_box(_samples(cu), cu.rect.angle_deg)
    gap = next(pt for pt in box.corners() if cu.distance(*pt) > 0.05)
    vias = [_Via(at=tooth, layers=["F.Cu", "B.Cu"], net_id=1),
            _Via(at=gap, layers=["F.Cu", "B.Cu"], net_id=1)]
    assert vias_under_pad(pad, vias) == [vias[0]]


def test_the_pdn_snaps_a_track_on_a_far_tooth(footprints, tmp_path):
    """A track that ends on the comb millimetres from the anchor connects:
    the snap reads the copper, not a disc round the anchor."""
    pad, cu = _vqfn_pad8(footprints, tmp_path)
    tooth = _far_tooth(pad, cu)
    assert math.dist(tooth, pad.world_at) > pdn_graph._PAD_SNAP_TOL_MM
    g = nx.Graph()
    end = pdn_graph._qkey(*tooth, "F.Cu")
    g.add_edge(end, pdn_graph._qkey(tooth[0] + 5.0, tooth[1], "F.Cu"))
    assert pdn_graph._snap_pad_to_graph(pad, g, ["F.Cu"]) == end
