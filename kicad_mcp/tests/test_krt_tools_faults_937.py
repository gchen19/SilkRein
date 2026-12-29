"""#937 — seven faults of the plane, prune and dogbone tools (``krt_tools/``).

1. a via inside another net's filled drawing, 2. a via inside a large pad whose centre
is far off, 3. the short end of a dead end and its arcs left behind, 4. dogbones placed
with the 5 % that is meant for grading, 5. escape vias at the board's edge, 6. a via
with no ring when only its size is given, 7. the board's own hole spacing (tested in
``test_krt_tools_boards_908.py``, which also has 1 and 2 by position). And what was seen
while fixing them: dogbones at the board's edge (#1055), a net whose first pads are the
ones off the pour (#1056), locked dead ends (#1057).

The first half needs no KRT: it calls the tools' own functions. The second half runs
the tools on small boards and lets KiCad's DRC judge.

Covers ``silkrein.route.autorouter.krt_tools.plane_escape``,
``silkrein.route.autorouter.krt_tools.stitch_planes``,
``silkrein.route.autorouter.krt_tools.prune_orphan_stubs``,
``silkrein.route.autorouter.krt_tools.qfp_dogbone_fanout`` and
``silkrein.route.autorouter.krt_tools.copper_geometry`` (written out so that a change to
one of them selects these tests, ``.github/ci_affected.py``).
"""
from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
from collections import Counter
from itertools import count, pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.route.autorouter import krt_tools

from kicad_mcp.autorouter.planes import stitch_planes
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from tests.util.product_tree import product_files

FOLDER = Path(krt_tools.__file__).resolve().parent
_SIBLINGS = tuple(p.stem for p in product_files("autorouter/krt_tools").values()
                  if p.stem != "__init__")


# --- without KRT ---------------------------------------------------------------

@pytest.fixture(scope="module")
def tools():
    """The tools as modules, the way they see each other: by bare name."""
    saved = {n: sys.modules.pop(n, None) for n in _SIBLINGS}
    sys.path.insert(0, str(FOLDER))
    try:
        yield SimpleNamespace(**{n: importlib.import_module(n) for n in _SIBLINGS})
    finally:
        sys.path.remove(str(FOLDER))
        for name, module in saved.items():
            sys.modules.pop(name, None)
            if module is not None:
                sys.modules[name] = module


def _seg(x1, y1, x2, y2, uuid="", **kw):
    return SimpleNamespace(**{"start_x": x1, "start_y": y1, "end_x": x2, "end_y": y2,
                              "width": 0.25, "layer": "F.Cu", "net_id": 1, "uuid": uuid,
                              "arc": 0, "graphic_ring": None, **kw})


def _pad(x, y, net=1, w=1.0, h=1.0, **kw):
    return SimpleNamespace(**{"global_x": x, "global_y": y, "size_x": w, "size_y": h,
                              "net_id": net, "layers": ["F.Cu"], "drill": 0.0,
                              "shape": "rect", "roundrect_rratio": 0.0, **kw})


def _drawn(net):
    """A filled 10 x 10 mm drawing as KRT reads it: its outline, and the ring."""
    ring = ((95, 95), (105, 95), (105, 105), (95, 105))
    return [_seg(*a, *b, net_id=net, layer="B.Cu", graphic_ring=ring)
            for a, b in zip(ring, ring[1:] + ring[:1], strict=True)]


def test_the_inside_of_a_drawing_is_copper(tools):
    inside = tools.copper_geometry.in_foreign_shape
    assert inside(100, 100, 1, _drawn(2))
    assert not inside(100, 100, 2, _drawn(2))               # its own net's
    assert not inside(106, 100, 1, _drawn(2))
    assert not inside(100, 100, 1, [_seg(95, 100, 96, 100, net_id=2)])


def test_a_large_pad_reaches_as_far_as_its_copper(tools):
    reach = tools.plane_escape._pad_reach
    assert reach(_pad(100, 100, w=10, h=10)) == pytest.approx(math.hypot(5, 5))
    assert reach(_pad(0, 0, polygons=[[(0, 0), (9, 0), (9, 1)]])) == pytest.approx(
        math.hypot(9, 1))


def test_a_dogbone_via_stays_out_of_a_foreign_drawing(tools):
    qfp = tools.qfp_dogbone_fanout
    room = qfp._Obstacles(SimpleNamespace(footprints={}, vias=[], segments=_drawn(2)))
    assert not room.via_ok(qfp._Via(100, 100, 0.2, 0.1, 1), 0.2, 0.2)
    assert room.via_ok(qfp._Via(100, 100, 0.2, 0.1, 2), 0.2, 0.2)
    assert room.via_ok(qfp._Via(107, 100, 0.2, 0.1, 1), 0.2, 0.2)


@pytest.mark.parametrize(("gap", "fits"), [(0.191, False), (0.1999, False), (0.2, True)])
def test_a_dogbone_keeps_the_whole_clearance(tools, gap, fits):
    """0.191 mm at a 0.2 mm rule passed: 5 % was let go, as when grading a board."""
    qfp = tools.qfp_dogbone_fanout
    fp = SimpleNamespace(pads=[_pad(10, 10, net=2), _pad(30, 10, net=2, drill=0.4)])
    room = qfp._Obstacles(SimpleNamespace(
        footprints={"U1": fp}, segments=[_seg(10, 20, 14, 20, net_id=2)],
        vias=[SimpleNamespace(x=20, y=10, size=0.6, drill=0.3, net_id=1)]))
    clear, hole = 0.2, 0.2

    def via(x, y, net=1):
        return room.via_ok(qfp._Via(x, y, 0.2, 0.1, net), clear, hole)

    def stub(x, y):
        return room.stub_ok(qfp._Track(x, y, x + 1, y, 0.1, 1, "F.Cu"), clear)
    assert via(10.5 + 0.2 + gap, 10) is fits                 # a pad
    assert via(12, 20 + 0.125 + 0.2 + gap) is fits           # a track
    assert via(20.3 + 0.2 + gap, 10) is fits                 # a via, its own net's too
    assert via(30.2 + 0.1 + 0.5, 10, net=2)                  # hole to hole, on one net
    assert via(30.2 + 0.1 + gap, 10, net=2) is fits
    assert stub(10.5 + 0.1 + gap, 10) is fits
    assert stub(12, 20 + 0.125 + 0.1 + gap) is fits


def test_the_distance_to_the_boards_edge(tools):
    square = [(0, 0), (20, 0), (20, 20), (0, 20)]
    slot = [(8, 8), (12, 8), (12, 12), (8, 12)]
    edge = tools.copper_geometry.BoardEdge([square, slot], [square], [slot], 0.2)

    def via(x, y):
        return edge.clears(x, y, x, y, 0.15)
    assert not via(0.15 + 0.06, 5)                           # the case of the issue
    assert not via(0.15 + 0.16, 5)
    assert via(0.15 + 0.21, 5)
    assert not via(-1, 5)                                    # beside the board
    assert not via(10, 10)                                   # in the cut-out
    assert not via(7.7, 10)
    assert via(7.6, 10)
    assert not edge.clears(6, 10, 14, 10, 0.1)               # a track over the cut-out
    assert not edge.clears(1, 0.25, 19, 0.25, 0.1)
    assert edge.clears(1, 0.35, 19, 0.35, 0.1)
    # No outline in the file: nothing to measure against.
    assert tools.copper_geometry.BoardEdge([], None, [], 0.5).clears(0, 0, 1, 1, 0.1)


def test_a_dogbone_keeps_off_the_boards_edge(tools):
    """#1055, by the rule of the test above."""
    qfp, square = tools.qfp_dogbone_fanout, [(0, 0), (20, 0), (20, 20), (0, 20)]
    board = SimpleNamespace(footprints={}, vias=[], segments=[])
    room = qfp._Obstacles(board, edge=tools.copper_geometry.BoardEdge(
        [square], [square], [], 0.3))

    def via(y):
        return room.via_ok(qfp._Via(5, y, 0.2, 0.1, 1), 0.2, 0.2)

    def stub(x, y):
        return room.stub_ok(qfp._Track(10, 10, x, y, 0.1, 1, "F.Cu"), 0.2)
    assert [via(y) for y in (-1, 0.1, 0.45, 0.55)] == [False, False, False, True]
    assert [stub(5, y) for y in (0.35, 0.45)] == [False, True]


@pytest.mark.parametrize(("settings", "want"), [
    (None, 0.5), ({"rules": {}}, 0.5), ({"rules": {"min_copper_edge_clearance": 0.2}}, 0.2),
    ({"rules": {"min_copper_edge_clearance": 0}}, 0.0),
    ({"rules": {}, "rule_severities": {"copper_edge_clearance": "ignore"}}, 0.0)])
def test_the_edge_distance_is_the_boards_own(tools, tmp_path, settings, want):
    pcb = tmp_path / "a.kicad_pcb"
    if settings is not None:
        pcb.with_suffix(".kicad_pro").write_text(
            json.dumps({"board": {"design_settings": settings}}))
    assert tools.copper_geometry.edge_clearance(str(pcb)) == want


_DEFAULT = (0.45, 0.25)


@pytest.mark.parametrize(("size", "drill", "floor", "want"), [
    (None, None, {}, (0.45, 0.25)),
    (0.4, 0.4, {"drill": 0.4}, (0.4, 0.4)),                  # named in full: as named
    (0.6, None, {"drill": 0.4}, (0.6, 0.4)),
    (0.45, None, {}, (0.45, 0.25)),
    (0.4, None, {"drill": 0.2, "ring": 0.1}, (0.4, 0.2)),    # a smaller drill does it
    (None, 0.3, {}, (0.45, 0.3)),
    (None, 0.45, {}, (0.55, 0.45)),                          # was 0.45 / 0.45
    (None, 0.45, {"ring": 0.15}, (0.75, 0.45)),
])
def test_a_via_named_in_half_has_a_ring(tools, size, drill, floor, want):
    assert tools.plane_escape.via_to_lay(size, drill, _DEFAULT, floor) == pytest.approx(want)


@pytest.mark.parametrize(("size", "floor", "least"), [
    (0.4, {"drill": 0.4}, "0.5 mm or more"), (0.45, {"drill": 0.4, "ring": 0.1}, "0.6 mm"),
    (0.25, {}, "0.35 mm")])
def test_a_size_with_no_room_for_a_ring_is_refused(tools, size, floor, least):
    with pytest.raises(tools.krt_adapter.RefusedError, match=least):
        tools.plane_escape.via_to_lay(size, None, _DEFAULT, floor)


def _joined_as_said(net_id, segs, vias, pads, zones, *, return_graph, pcb_data):
    """KRT's ``check_net_connectivity`` for pads that say themselves which group they are
    in and on which piece of the pour, if any. Without a board it goes by the outline."""
    first: dict = {}
    edges = [(first.setdefault(p.group, i), i) for i, p in enumerate(pads)]
    on = [i for i, p in enumerate(pads) if p.fill or not pcb_data]
    return {"num_components": len(first), "graph": {
        "edges": edges, "pad_index_repr": {i: i for i in range(len(pads))},
        "via_index_repr": {}, "zone_index_repr": {0: on[0]} if on else {}}}


@pytest.mark.parametrize(("fills", "known", "bare", "off"), [
    ({"a": 0, "b": 1}, True, "aaa", "aaa"),                  # the first and largest is off
    ({"a": 1, "b": 0}, True, "b", "b"),
    ({"a": 0, "b": 0}, True, "aaab", "aaab"),                # nothing is on the pour yet
    ({"a": 1, "b": 2}, True, "", "b"),                       # a via does not mend a pour
    ({"a": 0, "b": 1}, False, "", "b"),
])
def test_the_reference_is_the_pour_and_not_the_first_pads(
        tools, monkeypatch, fills, known, bare, off):
    """#1056."""
    krt = vars(tools.krt_adapter)
    monkeypatch.setitem(krt, "check_net_connectivity", _joined_as_said)
    monkeypatch.setitem(krt, "get_zone_model", lambda _board, _zone: known or None)
    net = SimpleNamespace(net_id=1, pads=[
        _pad(i, 0, group=g, fill=fills[g]) for i, g in enumerate("aaab")])
    got = tools.plane_escape._pour_reach(
        SimpleNamespace(segments=[], vias=[]), net, [object()])
    assert ["".join(p.group for p in some) for some in (got.bare, got.off)] == [bare, off]
    assert got.fill_known is known


def test_a_teardrop_is_no_pour(tools):
    zone = SimpleNamespace(net_name="GND", layer="F.Cu", teardrop=True)
    pour = SimpleNamespace(net_name="GND", layer="B.Cu", teardrop=False)
    nets = tools.plane_escape.detect_plane_nets
    assert nets(SimpleNamespace(zones=[zone])) == {}
    assert nets(SimpleNamespace(zones=[zone, pour])) == {"GND": [pour]}


def _chords(uuid, *points):
    return [_seg(*a, *b, uuid=uuid, arc=1) for a, b in pairwise(points)]


_THROUGH = [_seg(0, 0, 10, 0, "a"), _seg(10, 0, 20, 0, "b")]
_STUB = _seg(10, 0, 10, 5, "s")
_ARC = [(10, 5), (10.1, 5.4), (10.4, 5.8), (11, 6)]


@pytest.mark.parametrize(("more", "gone"), [
    ([_STUB], "s"),
    ([_STUB, _seg(10, 5, 10, 5.03, "x")], "sx"),
    ([_STUB, _seg(10, 5, 10, 5.03, "x"), _seg(10, 5.03, 10, 5.055, "y")], "sxy"),
    ([_seg(5, 5, 5, 5.03, "x")], "x"),                       # nothing else beside it
    ([_STUB, *_chords("c", *_ARC)], "sc"),
    ([_STUB, *_chords("c", *_ARC), _seg(11, 6, 14, 6, "t")], "sct"),
    # The short piece reaches a pad, or joins two tracks: all of it stays.
    ([_STUB, _seg(10, 5, 10, 5.03, "x"), _seg(10, 5.03, 10, 9, "y")], ""),
    ([_seg(10, 0, 10, 8.47, "s"), _seg(10, 8.47, 10, 8.51, "x")], ""),
    # An arc between a pad and a track stays; so does one with a track off its middle.
    ([_seg(10, 9, 10, 5, "s"), *_chords("c", *_ARC), _seg(11, 6, 20, 0, "t")], ""),
    ([_seg(10, 9, 10.1, 5.4, "s"), *_chords("c", *_ARC), _seg(11, 6, 20, 0, "t")], ""),
])
def test_a_dead_end_goes_with_its_short_pieces_and_arcs(tools, more, gone):
    pads = [_pad(0, 0), _pad(20, 0), _pad(10, 9, w=0.7, h=0.7)]
    got = tools.prune_orphan_stubs.select_candidate_stubs(
        1, [*_THROUGH, *more], [], pads, [])
    assert got == set(gone)


_LOCKED_ARC = [SimpleNamespace(**{**vars(s), "locked": True}) for s in _chords("c", *_ARC)]


@pytest.mark.parametrize(("more", "gone", "kept"), [
    ([_seg(10, 0, 10, 5, "s", locked=True)], "", 1),
    # What leads to a locked one stays with it; what hangs on it does not.
    ([_STUB, _seg(10, 5, 14, 5, "t", locked=True)], "", 1),
    ([_seg(10, 0, 10, 5, "s", locked=True), _seg(10, 5, 14, 5, "t")], "t", 1),
    ([_STUB, _seg(10, 5, 10, 5.03, "x", locked=True)], "", 1),
    ([_STUB, *_LOCKED_ARC], "", 1),                          # an arc is one track
    # Locked and no dead end: nothing was kept because of the lock.
    ([_STUB, _seg(20, 0, 20.1, 0, "t", locked=True)], "s", 0),
])
def test_a_locked_dead_end_stays_and_is_counted(tools, more, gone, kept):
    """#1057."""
    prune, pads = tools.prune_orphan_stubs, [_pad(0, 0), _pad(20, 0)]
    segments = [*_THROUGH, *more]
    assert prune.select_candidate_stubs(1, segments, [], pads, []) == set(gone)
    assert prune.count_locked_dead_ends(segments, [], pads, []) == kept


def test_an_arc_leaves_the_file_as_one_block(tools):
    seg = '\t(segment (start 0 0) (uuid "s"))\n'
    arc = '\t(arc\n\t\t(start 0 0)\n\t\t(mid 1 1)\n\t\t(uuid "c")\n\t)\n'
    zone = '\t(zone (uuid "z") (polygon (pts (arc (start 0 0) (mid 1 1) (end 2 0)) (xy 0 0))))\n'
    cut = tools.prune_orphan_stubs.remove_segments_by_uuid
    assert cut(seg + arc + zone, {"c", "s"}) == (zone, 2)
    assert cut(seg + arc + zone, {"s"}) == (arc + zone, 1)


# --- on KRT, judged by KiCad ----------------------------------------------------

def live(test):
    return pytest.mark.krt(pytest.mark.usefixtures("krt")(test))


_ids = count(1)


def _uid() -> str:
    return f'(uuid "00000000-0000-4000-9000-{next(_ids):012d}")'


def _part(ref, x, y, *pads, layer="F.Cu") -> str:
    """``pads`` are ``(x, y, width, height, net)``."""
    names = {0: "", 1: "GND", 2: "SW"}
    body = "\n".join(
        f'(pad "{i}" smd rect (at {px} {py}) (size {w} {h}) (layers "{layer}") '
        f'(net {net} "{names.get(net, f"N{net}")}") {_uid()})'
        for i, (px, py, w, h, net) in enumerate(pads, 1))
    return (f'(footprint "t:{ref}" (layer "{layer}") {_uid()} (at {x} {y})\n'
            f'(property "Reference" "{ref}" (at 0 0 0) (layer "{layer[0]}.SilkS") {_uid()})\n'
            f'{body})\n')


def _track(x1, y1, x2, y2, *, net=1, layer="F.Cu", locked=False) -> str:
    return (f'(segment (start {x1} {y1}) (end {x2} {y2}) (width 0.25) '
            f'{"(locked yes) " if locked else ""}(layer "{layer}") (net {net}) {_uid()})\n')


def _zone(x1, y1, x2, y2) -> str:
    return (f'(zone (net 1) (net_name "GND") (layer "B.Cu") {_uid()} (hatch edge 0.5) '
            '(connect_pads (clearance 0.2)) (min_thickness 0.2) (fill yes) '
            f'(polygon (pts (xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2}))))\n')


#: A drilled GND pad, and the pour round it.
_IN_POUR = (f'(footprint "t:H1" (layer "F.Cu") {_uid()} (at 116 116)\n'
            f'(property "Reference" "H1" (at 0 0 0) (layer "F.SilkS") {_uid()})\n'
            '(pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") '
            f'(net 1 "GND") {_uid()}))\n')
_POUR = _zone(80, 80, 120, 120) + _IN_POUR


def _board(tmp_path, body: str, rules: dict | None = None, nets: int = 3) -> Path:
    pcb = tmp_path / "a.kicad_pcb"
    named = ["", "GND", "SW", *(f"N{i}" for i in range(3, nets))]
    pcb.write_text(
        '(kicad_pcb\n(version 20241229)\n(generator "test")\n(general (thickness 1.6))\n'
        '(paper "A4")\n(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user) '
        '(5 "F.SilkS" user) (7 "B.SilkS" user))\n'
        + "".join(f'(net {i} "{n}")\n' for i, n in enumerate(named))
        + f'(gr_rect (start 80 80) (end 120 120) (stroke (width 0.1) (type solid)) (fill no) '
          f'(layer "Edge.Cuts") {_uid()})\n{body})\n')
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {
            "min_copper_edge_clearance": 0.2, "min_via_diameter": 0.2, "min_track_width": 0.1,
            "min_through_hole_diameter": 0.15, "min_via_annular_width": 0.05,
            **(rules or {})}}},
        "meta": {"filename": "a.kicad_pro", "version": 3}}))
    KiCadCli().refill_zones(pcb)                # KiCad's own layout, and the pour filled
    return pcb


def _errors(pcb: Path) -> tuple[Counter, int]:
    """What KiCad's DRC finds by kind, and how many connections are open."""
    out = pcb.with_name("out.kicad_pcb")
    project = out.with_suffix(".kicad_pro")
    project.write_text(pcb.with_suffix(".kicad_pro").read_text())
    cli = KiCadCli()
    cli.refill_zones(out)
    report = cli.drc(out, report_path=out.with_suffix(".json"),
                            schematic_parity=False).report
    kinds = Counter(v["type"] for v in report["violations"])
    kinds.pop("lib_footprint_issues", None)
    return kinds, len(report["unconnected_items"])


def _run(name: str, pcb: Path, *flags) -> subprocess.CompletedProcess:
    krt = KiCadRoutingToolsBackend()
    return subprocess.run(
        [str(krt.python), str(krt_tools.tool_path(name)), str(pcb),
         str(pcb.with_name("out.kicad_pcb")), *map(str, flags)],
        capture_output=True, text=True, timeout=280, check=False, cwd=str(krt.dir),
        env=krt._tool_env(), stdin=subprocess.DEVNULL)


_SW_PAD = _part("J1", 100, 100, (0, 0, 10, 10, 2), layer="B.Cu")
_SW_DRAWING = ('(gr_poly (pts (xy 95 95) (xy 105 95) (xy 105 105) (xy 95 105)) '
               f'(stroke (width 0) (type solid)) (fill yes) (layer "B.Cu") (net 2) {_uid()})\n')


@live
@pytest.mark.parametrize("copper", [_SW_PAD, _SW_DRAWING], ids=["pad", "drawing"])
def test_a_stitch_beside_large_foreign_copper_shorts_nothing(tmp_path, copper):
    pcb = _board(tmp_path, copper + _POUR + _part(
        "U1", 104, 100, (0, 0, 0.4, 0.4, 1)))
    got = stitch_planes(pcb, out_pcb=tmp_path / "out.kicad_pcb")
    assert got["ok"], got.get("reason")
    assert got["stitch"]["escape_vias"] >= 1
    kinds = Counter(v["type"] for v in got["drc_after"]["violations"]
                    if v["severity"] == "error")
    assert not kinds, got["drc_after"]["violations"]
    assert not got["drc_after"]["unconnected_items"]


@live
def test_escape_vias_keep_off_the_boards_edge(tmp_path):
    """The pads end at the 0.2 mm, so the outermost place in each is too near."""
    pads = [(-7 + 2 * i, -19.0, 0.3, 1.6, 1) for i in range(6)]
    pcb = _board(tmp_path, _POUR + _part("U1", 100, 100, *pads))
    ran = _run("plane_escape.py", pcb, "--clearance", 0.2)
    assert ran.returncode == 0, ran.stderr
    assert '"escaped_pads": 6, "attempted_pads": 6' in ran.stdout, ran.stdout
    assert _errors(pcb) == (Counter(), 0)


@live
def test_a_dead_end_with_a_short_tail_and_an_arc_goes_whole(tmp_path):
    pads = _part("U1", 90, 100, (0, 0, 1, 1, 1), (20, 0, 1, 1, 1))
    arc = (f'(arc (start 104 105) (mid 104.2929 105.7071) (end 105 106) (width 0.25) '
           f'(layer "F.Cu") (net 1) {_uid()})\n')
    pcb = _board(tmp_path, pads + _track(90, 100, 96, 100) + _track(96, 100, 104, 100)
                 + _track(104, 100, 110, 100)
                 + _track(96, 100, 96, 105) + _track(96, 105, 96, 105.03)
                 + _track(104, 100, 104, 105) + arc)
    ran = _run("prune_orphan_stubs.py", pcb)
    assert "Removed 4 segment(s)" in ran.stdout, ran.stdout + ran.stderr
    assert _errors(pcb) == (Counter(), 0)


@live
def test_a_size_that_leaves_no_ring_is_refused_before_a_board_is_written(tmp_path):
    pcb = _board(tmp_path, _POUR + _part("U1", 100, 100, (0, 0, 0.3, 0.3, 1)),
                 {"min_through_hole_diameter": 0.4})
    for tool, flag in (("stitch_planes.py", "--via-size"),
                       ("stitch_planes.py", "--plane-via-size"),
                       ("plane_escape.py", "--plane-via-size")):
        ran = _run(tool, pcb, flag, 0.4)
        assert ran.returncode == 4
        line, = ran.stderr.splitlines()
        assert line.startswith(f"{tool}: a 0.4 mm via with a 0.4 mm drill")
        assert "ask for 0.5 mm or more" in line
        assert not pcb.with_name("out.kicad_pcb").exists()
    got = stitch_planes(pcb, out_pcb=tmp_path / "out.kicad_pcb", via_size_mm=0.4)
    assert not got["ok"]
    assert "ask for 0.5 mm or more" in got["reason"]
    assert _run("plane_escape.py", pcb, "--plane-via-size", 0.6).returncode == 0


@live
def test_dogbones_keep_the_whole_clearance_in_kicads_eyes(tmp_path):
    """Eight pads 0.5 mm apart with a via of another net off every dogbone's side, at
    0.191 mm from the straight place of some."""
    pads = [(0.5 * i, y, 0.25, 1.0, 3 + i) for y in (0, 6) for i in range(8)]
    at_y = 100 - 0.5 - 0.2 - 0.2                             # of a first-row via
    lone = _part("J1", 100 - 0.2 - 0.191 - 0.25, at_y, (0, 0, 0.5, 0.5, 2))
    pcb = _board(tmp_path, _part("U1", 100, 100, *pads) + lone, nets=11)
    ran = _run("qfp_dogbone_fanout.py", pcb, "--components", "U1", "--via-size", 0.4,
               "--via-drill", 0.2, "--clearance", 0.2, "--retry")
    assert ran.returncode == 0, ran.stderr
    assert "dogbones placed" in ran.stdout
    kinds, _ = _errors(pcb)
    assert not {k: n for k, n in kinds.items() if k in ("clearance", "shorting_items")}, kinds


@live
def test_dogbones_keep_off_the_boards_edge_in_kicads_eyes(tmp_path):
    """#1055: the straight places of the first row are 0.1 mm from the edge and off the
    board, at 0.2 mm asked for. The second row is as before."""
    pads = [(0.5 * i, y, 0.25, 1.0, 3 + i) for y in (0, 6) for i in range(8)]
    pcb = _board(tmp_path, _part("U1", 100, 81.2, *pads), nets=11)
    ran = _run("qfp_dogbone_fanout.py", pcb, "--components", "U1", "--via-size", 0.4,
               "--via-drill", 0.2, "--clearance", 0.2)
    assert ran.returncode == 0, ran.stderr
    assert "copper_edge_clearance" not in _errors(pcb)[0], _errors(pcb)
    assert "dogbones placed: 8\n" in ran.stdout, ran.stdout
    assert "pads skipped (no clear place): 8\n" in ran.stdout, ran.stdout


def _escaped(pcb: Path) -> dict:
    ran = _run("plane_escape.py", pcb, "--clearance", 0.2)
    assert ran.returncode == 0, ran.stderr
    line, = [ln for ln in ran.stdout.splitlines() if ln.startswith("ESCAPE_SUMMARY: ")]
    return json.loads(line.split(": ", 1)[1])


@live
@pytest.mark.parametrize("pads", [1, 3])
@pytest.mark.parametrize("anchored", [True, False], ids=["pad in pour", "bare pour"])
def test_the_first_pads_of_a_net_are_tied_to_the_pour(tmp_path, pads, anchored):
    """#1056: the largest group, or the first of equals, was taken for the one on the
    pour. Here it is a part's, joined by a track; the pour has a pad of its own, or none
    and a second part is off it as well."""
    first = _part("U1", 90, 100, *((3 * i, 0, 0.6, 0.6, 1) for i in range(pads)))
    if pads > 1:
        first += _track(90, 100, 96, 100)
    pcb = _board(tmp_path, first + (_POUR if anchored else _zone(80, 80, 120, 120) + _part(
        "U2", 110, 110, (0, 0, 0.6, 0.6, 1))))
    got = _escaped(pcb)
    assert _errors(pcb) == (Counter(), 0)
    assert got["escaped_pads"] == pads + (not anchored)
    assert got["pads_off_pour"] == {}


@live
def test_pads_that_stay_off_the_pour_are_named(tmp_path):
    """#1056: U1 is too far from the pour for a via, U2 is on the pour's layer beside it,
    and U3 has a via into a pocket of it that a track of another net shuts in."""
    ring = [(103, 103), (107, 103), (107, 107), (103, 107), (103, 103)]
    pcb = _board(tmp_path, _part("U1", 85, 85, (0, 0, 0.6, 0.6, 1)) + _part(
        "U2", 85, 110, (0, 0, 0.6, 0.6, 1), layer="B.Cu") + _part(
        "U3", 105, 105, (0, 0, 0.6, 0.6, 1)) + _zone(95, 95, 119, 119) + _IN_POUR
        + "".join(_track(*a, *b, net=2, layer="B.Cu") for a, b in pairwise(ring))
        + '(via (at 105 105) (size 0.5) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) '
        + f'{_uid()})\n')
    got = _escaped(pcb)
    assert got["pads_off_pour"] == {"GND": ["U1.1", "U2.1", "U3.1"]}
    assert (got["attempted_pads"], got["escaped_pads"], got["vias"]) == (1, 0, 0)
    assert _errors(pcb)[1] == 3
    got = stitch_planes(pcb, out_pcb=tmp_path / "out.kicad_pcb", verify=False)
    assert got["stitch"]["pads_off_pour"] == {"GND": ["U1.1", "U2.1", "U3.1"]}


@live
def test_a_locked_dead_end_is_kept_and_counted(tmp_path):
    """#1057: at 96 mm an open stub, at 104 mm one that leads to a locked track."""
    pads = _part("U1", 90, 100, (0, 0, 1, 1, 1), (20, 0, 1, 1, 1))
    pcb = _board(tmp_path, pads + _track(90, 100, 96, 100) + _track(96, 100, 104, 100)
                 + _track(104, 100, 110, 100) + _track(96, 100, 96, 105)
                 + _track(104, 100, 104, 105) + _track(104, 105, 104, 108, locked=True))
    out = pcb.with_name("out.kicad_pcb")
    got = KiCadRoutingToolsBackend().prune_orphan_stubs(pcb, out)
    assert got.ok, got.reason
    assert out.read_text().count("(segment") == 5
    assert "(locked yes)" in out.read_text()
    assert (got.stats["removed"], got.stats["locked_kept"]) == (1, 1)


def test_a_project_that_starts_with_a_byte_order_mark_keeps_its_rules(tmp_path):
    """KiCad reads such a project; json.load on plain utf-8 does not, and the board's own
    edge clearance and minimums were silently KiCad's defaults."""
    import json

    from silkrein.route.autorouter.krt_tools import copper_geometry

    pcb = tmp_path / "b.kicad_pcb"
    project = {"board": {"design_settings": {"rules": {"min_copper_edge_clearance": 0.8}}}}
    pcb.with_suffix(".kicad_pro").write_bytes(b"\xef\xbb\xbf" + json.dumps(project).encode())
    assert copper_geometry._board_settings(str(pcb), "rules") == {"min_copper_edge_clearance": 0.8}
