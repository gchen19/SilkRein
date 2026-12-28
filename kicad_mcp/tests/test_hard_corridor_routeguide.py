"""Hard Route Guide / Keepin corridor — DSN keep-out walls and copper compliance."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from silkrein.route.autorouter.hard_corridor import (
    check_corridor_compliance,
    compile_hard_corridor,
)
from silkrein.route.intent import validate_intent
from silkrein.route.intent_dsn import compile_intent_dsn
from silkrein.route.intent_krt import compile_intent_krt

from kicad_mcp import server


def _board(path: Path, body: str) -> Path:
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "test")\n'
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        '  (net 0 "") (net 1 "SIG")\n'
        + body + ')\n', encoding="utf-8")
    return path


def test_hard_corridor_compiles_corridors_and_net_blind_walls():
    intent, report = compile_hard_corridor(
        [(0, 0), (10, 0)], nets=("SIG",), width_mm=1.0, wall_width_mm=2.0)
    assert report["hard"] is True and report["walls"] == 2
    assert len(intent.corridors) == 1 and len(intent.keepouts) == 2
    assert all(k.hard and k.nets == () for k in intent.keepouts)
    restored, errors = validate_intent(intent.to_json())
    assert errors == [] and len(restored.keepouts) == 2

    # Freerouting's DSN emits the walls as real keep-out geometry.
    dsn = ('\t(dsn (structure (layer "F.Cu" (type signal)) '
           '(boundary (polygon F.Cu 0 0 0 100 0 100 60 0 60))))')
    compiled, ignored = compile_intent_dsn(restored, dsn)
    assert "keepout" in compiled.text
    assert compiled.text.count('(keepout "intent_routeWall_') == 2
    assert not any("keepouts[" in e["field"] for e in ignored)

    # KRT cannot express a wall and says so.
    _krt, krt_ignored = compile_intent_krt(restored)
    assert any("hard" in e["field"] for e in krt_ignored)


def _point_in_poly(x, y, poly) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def test_outside_keepouts_cover_board_and_leave_corridor_free():
    outline = {"x_mm": 0.0, "y_mm": 0.0, "w_mm": 20.0, "h_mm": 10.0}
    intent, report = compile_hard_corridor(
        [(10, 2), (10, 8)], nets=("SIG",), width_mm=2.0,
        board_outline_mm=outline)
    assert report["keepin"] == "outside_keepouts" and report["walls"] >= 1
    corridors = [c.polygon_mm for c in intent.corridors]
    keepouts = [k.polygon_mm for k in intent.keepouts]
    for gx in [0.25 + 0.5 * i for i in range(39)]:
        for gy in [0.25 + 0.5 * j for j in range(19)]:
            in_corr = any(_point_in_poly(gx, gy, c) for c in corridors)
            in_keep = any(_point_in_poly(gx, gy, k) for k in keepouts)
            assert in_corr != in_keep, (gx, gy, in_corr, in_keep)
    assert not any(_point_in_poly(10, 5, k) for k in keepouts)


def test_bent_corridor_complement_is_exact():
    outline = {"x_mm": 0.0, "y_mm": 0.0, "w_mm": 20.0, "h_mm": 10.0}
    intent, report = compile_hard_corridor(
        [(4, 2), (4, 7), (15, 7)], nets=("SIG",), width_mm=2.0,
        board_outline_mm=outline)
    assert report["keepin"] == "outside_keepouts"
    corridors = [c.polygon_mm for c in intent.corridors]
    keepouts = [k.polygon_mm for k in intent.keepouts]
    for gx in [0.25 + 0.5 * i for i in range(39)]:
        for gy in [0.25 + 0.5 * j for j in range(19)]:
            in_corr = any(_point_in_poly(gx, gy, c) for c in corridors)
            in_keep = any(_point_in_poly(gx, gy, k) for k in keepouts)
            assert in_corr != in_keep, (gx, gy, in_corr, in_keep)


def test_end_extension_keeps_end_pads_inside_the_corridor():
    outline = {"x_mm": 0.0, "y_mm": 0.0, "w_mm": 20.0, "h_mm": 10.0}
    tight, _ = compile_hard_corridor([(10, 5), (10, 7)], nets=("SIG",),
                                     width_mm=2.0, board_outline_mm=outline,
                                     end_extension_mm=0.0)
    opened, report = compile_hard_corridor([(10, 5), (10, 7)], nets=("SIG",),
                                           width_mm=2.0,
                                           board_outline_mm=outline,
                                           end_extension_mm=1.0)
    assert report["end_extension_mm"] == 1.0
    ys_tight = [p[1] for p in tight.corridors[0].polygon_mm]
    ys_open = [p[1] for p in opened.corridors[0].polygon_mm]
    assert min(ys_open) == pytest.approx(min(ys_tight) - 1.0)
    assert max(ys_open) == pytest.approx(max(ys_tight) + 1.0)
    # a pad sitting just past the first waypoint is inside a keep-out in the
    # tight corridor and inside the corridor once the end is extended
    assert any(_point_in_poly(10, 4.25, k.polygon_mm) for k in tight.keepouts)
    assert not any(_point_in_poly(10, 4.25, k.polygon_mm)
                   for k in opened.keepouts)


def test_route_in_corridor_uses_outline_keepouts_and_route_nets(tmp_path, monkeypatch):
    from silkrein.server.tools import routing
    from silkrein.server.tools.routing_guide import route_in_corridor

    pcb = _board(tmp_path / "o.kicad_pcb",
                 '\t(gr_rect (start 0 0) (end 20 10) (stroke (width 0.1)) '
                 '(fill none) (layer "Edge.Cuts"))\n')
    redge = pcb.read_text().replace(
        '(44 "Edge.Cuts" user)\n  (net 0 "") (net 1 "SIG")',
        '(44 "Edge.Cuts" user)\n  (net 0 "") (net 1 "SIG")')
    pcb.write_text(redge, encoding="utf-8")
    seen = {}

    def fake_route_with_intent(_pcb, intent, **kw):
        seen.update(kw)
        seen["intent"] = intent
        return {"ok": True, "pcb_out": str(pcb)}

    monkeypatch.setattr(routing, "route_with_intent", fake_route_with_intent)
    got = route_in_corridor(str(pcb), [(10, 2), (10, 8)], ["SIG"],
                            width_mm=2.0)
    assert seen["route_nets"] == ["SIG"]
    assert seen["engine"] == "freerouting"
    # The KRT finish cannot hold a keep-out: it must be off for the hard path.
    assert seen["cooperative"] is False
    assert got["hard_corridor"]["keepin"] == "outside_keepouts"
    assert got["hard_corridor"]["walls"] >= 1
    assert got["hard_corridor"]["pads_outside_corridor"] == []


def test_pads_outside_corridor_lists_guided_pad_beyond_the_corridor(tmp_path):
    from silkrein.route.autorouter.hard_corridor import (
        compile_hard_corridor,
        pads_outside_corridor,
    )

    pcb = _board(tmp_path / "p.kicad_pcb",
                 '\t(footprint "t:P" (layer "F.Cu") (at 18 8) '
                 '(property "Reference" "J1" (at 0 0) (layer "F.Fab")) '
                 '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") '
                 '(net 1 "SIG")))\n')
    intent, _ = compile_hard_corridor([(2, 2), (8, 2)], nets=("SIG",),
                                      width_mm=1.6)
    outside = pads_outside_corridor(pcb, [c.polygon_mm for c in intent.corridors],
                                    ("SIG",))
    assert outside == [{"ref": "J1", "pad": "1", "net": "SIG",
                        "at_mm": [18.0, 8.0], "why": "centre outside"}]


def test_pads_outside_corridor_reports_pad_copper_wider_than_the_corridor(tmp_path):
    from silkrein.route.autorouter.hard_corridor import (
        compile_hard_corridor,
        pads_outside_corridor,
    )

    pcb = _board(tmp_path / "wide.kicad_pcb",
                 '\t(footprint "t:P" (layer "F.Cu") (at 0 0) '
                 '(property "Reference" "J1" (at 0 0) (layer "F.Fab")) '
                 '(pad "1" smd rect (at 0 0) (size 1.0 1.2) (layers "F.Cu") '
                 '(net 1 "SIG")))\n')
    narrow, _ = compile_hard_corridor([(0, 0), (10, 0)], nets=("SIG",),
                                      width_mm=0.8)
    # centre is on the corridor centreline, but the pad is 1.2 mm wide across it
    got = pads_outside_corridor(pcb, [c.polygon_mm for c in narrow.corridors],
                                ("SIG",))
    assert got == [{"ref": "J1", "pad": "1", "net": "SIG",
                    "at_mm": [0.0, 0.0], "why": "copper outside"}]
    wide, _ = compile_hard_corridor([(0, 0), (10, 0)], nets=("SIG",),
                                    width_mm=1.3)
    assert pads_outside_corridor(pcb, [c.polygon_mm for c in wide.corridors],
                                 ("SIG",)) == []


def test_bend_walls_overlap_on_the_outer_corner():
    intent, report = compile_hard_corridor(
        [(-10, 0), (0, 0), (0, 10)], width_mm=1.0, wall_width_mm=3.0)
    assert report["walls"] == 4
    # Point (1.5, -1.5) sits on the outside of the 90-degree bend: both walls
    # meeting there must cover it, or the router could slip through the corner.
    covers = [k.polygon_mm for k in intent.keepouts
              if _fits_rect(1.5, -1.5, 0.0, k.polygon_mm)]
    assert len(covers) >= 2


def _fits_rect(px, py, half_item, rect):
    a, b, c, d = rect
    import math
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    ux, uy = dx / L, dy / L
    nx, ny = -uy, ux
    a0 = ((a[0] + d[0]) / 2.0, (a[1] + d[1]) / 2.0)
    rx, ry = px - a0[0], py - a0[1]
    along, across = rx * ux + ry * uy, rx * nx + ry * ny
    half_w = math.hypot(c[0] - b[0], c[1] - b[1]) / 2.0
    return -1e-6 <= along <= L + 1e-6 and abs(across) + half_item <= half_w + 1e-6


def test_compliance_erodes_track_width_and_checks_vias(tmp_path):
    intent, _ = compile_hard_corridor([(0, 0), (20, 0)], width_mm=2.0)
    rects = [c.polygon_mm for c in intent.corridors]
    ok = _board(tmp_path / "ok.kicad_pcb",
                '\t(segment (start 2 0.8) (end 18 0.8) (width 0.2) '
                '(layer "F.Cu") (net 1) (uuid "s1"))\n'
                '\t(via (at 10 0) (size 0.6) (drill 0.3) '
                '(layers "F.Cu" "B.Cu") (net 1) (uuid "v1"))\n')
    got = check_corridor_compliance(ok, rects, ("SIG",))
    assert got["checked"] == 2 and got["all_inside"] is True

    bad = _board(tmp_path / "bad.kicad_pcb",
                 '\t(segment (start 2 0.99) (end 18 0.99) (width 0.2) '
                 '(layer "F.Cu") (net 1) (uuid "s2"))\n')
    got = check_corridor_compliance(bad, rects, ("SIG",))
    assert got["all_inside"] is False
    assert got["violations"] == 1 and got["items"][0]["kind"] == "segment"

    bad_via = _board(tmp_path / "via.kicad_pcb",
                     '\t(via (at 10 0.9) (size 0.6) (drill 0.3) '
                     '(layers "F.Cu" "B.Cu") (net 1) (uuid "v2"))\n')
    got = check_corridor_compliance(bad_via, rects, ("SIG",))
    assert got["all_inside"] is False and got["items"][0]["kind"] == "via"


def test_compliance_checks_whole_arc_bulge(tmp_path):
    intent, _ = compile_hard_corridor([(0, 0), (20, 0)], width_mm=2.0)
    rects = [c.polygon_mm for c in intent.corridors]
    # Arc from (2,0) through (10,0.9) to (18,0) bulges just inside; one through
    # (10,1.8) leaves the 2 mm corridor even though its endpoints are inside.
    inside = _board(tmp_path / "arc_ok.kicad_pcb",
                    '\t(arc (start 2 0) (mid 10 0.9) (end 18 0) '
                    '(width 0.2) (layer "F.Cu") (net 1) (uuid "a1"))\n')
    assert check_corridor_compliance(inside, rects, ("SIG",))["all_inside"] is True
    outside = _board(tmp_path / "arc_bad.kicad_pcb",
                     '\t(arc (start 2 0) (mid 10 1.8) (end 18 0) '
                     '(width 0.2) (layer "F.Cu") (net 1) (uuid "a2"))\n')
    got = check_corridor_compliance(outside, rects, ("SIG",))
    assert got["all_inside"] is False and got["items"][0]["kind"] == "arc"


def test_arc_samples_adapt_to_radius_so_bulge_cannot_hide():
    import math

    from silkrein.route.autorouter.hard_corridor import _arc_samples

    # R=100 mm, 90-degree arc: fixed 9 points sag by ~0.48 mm between samples.
    c, r = (0.0, 0.0), 100.0
    start = (r, 0.0)
    mid = (r * math.cos(math.pi / 4), r * math.sin(math.pi / 4))
    end = (0.0, r)
    pts = _arc_samples(start, mid, end)
    assert len(pts) > 9
    from itertools import pairwise
    for a, b in pairwise(pts):
        mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
        assert abs(math.hypot(mx - c[0], my - c[1]) - r) <= 0.006
    coarse = _arc_samples(start, mid, end, sagitta_mm=0.2)
    assert len(coarse) < len(pts)
    assert len(coarse) >= 3


def test_compliance_resolves_net_spelling_and_reports_unknown_net(tmp_path):
    intent, _ = compile_hard_corridor([(0, 0), (20, 0)], width_mm=2.0)
    rects = [c.polygon_mm for c in intent.corridors]
    pcb = _board(tmp_path / "n.kicad_pcb",
                 '\t(segment (start 2 0) (end 18 0) (width 0.2) '
                 '(layer "F.Cu") (net 1) (uuid "s1"))\n')
    got = check_corridor_compliance(pcb, rects, ("/SIG",))
    assert got["status"] == "pass" and got["checked"] == 1
    missing = check_corridor_compliance(pcb, rects, ("NO_SUCH",))
    assert missing["status"] == "not_checked" and missing["checked"] == 0
    assert missing["not_checked"][0]["net"] == "NO_SUCH"


def test_route_in_corridor_reports_not_checked_without_copper(tmp_path, monkeypatch):
    from silkrein.server.tools import routing
    from silkrein.server.tools.routing_guide import route_in_corridor

    board = _board(tmp_path / "other.kicad_pcb",
                   '\t(segment (start 1 0) (end 9 0) (width 0.2) '
                   '(layer "F.Cu") (net 1) (uuid "s1"))\n')
    monkeypatch.setattr(routing, "route_with_intent",
                        lambda *_a, **_kw: {"ok": True, "pcb_out": str(board)})
    got = route_in_corridor("in.kicad_pcb", [(0, 0), (10, 0)], ["MISSING"],
                            width_mm=1.0, wall_width_mm=2.0)
    assert got["corridor_check"]["status"] == "not_checked"
    assert got["corridor_check"]["checked"] == 0

    monkeypatch.setattr(routing, "route_with_intent",
                        lambda *_a, **_kw: {"ok": False,
                                            "pcb_out": str(tmp_path / "nope.kicad_pcb")})
    gone = route_in_corridor("in.kicad_pcb", [(0, 0), (10, 0)], ["SIG"])
    assert gone["corridor_check"]["status"] == "not_checked"
    assert "not found" in gone["corridor_check"]["reason"]


def test_route_in_corridor_refuses_krt_and_stamps_compliance(tmp_path, monkeypatch):
    from silkrein.server.tools import routing
    from silkrein.server.tools.routing_guide import route_in_corridor

    assert route_in_corridor("x.kicad_pcb", [(0, 0), (10, 0)], [],
                             engine="freerouting")["error"] == "no_nets"
    # Only the DSN engine holds the keep-outs; every arm with a KRT stage is
    # refused rather than leaking through the finish.
    for engine in ("krt", "best", "krt_then_fr"):
        refused = route_in_corridor("x.kicad_pcb", [(0, 0), (10, 0)], ["SIG"],
                                    engine=engine)
        assert refused["ok"] is False
        assert refused["error"] == "hard_corridor_needs_dsn"

    board = _board(tmp_path / "routed.kicad_pcb",
                   '\t(segment (start 1 0) (end 9 0) (width 0.2) '
                   '(layer "F.Cu") (net 1) (uuid "s3"))\n')
    seen = {}

    def fake_route(_pcb, _intent, **kw):
        seen.update(kw)
        return {"ok": True, "pcb_out": str(board), "intent_ignored": []}

    monkeypatch.setattr(routing, "route_with_intent", fake_route)
    got = route_in_corridor("in.kicad_pcb", [(0, 0), (10, 0)], ["SIG"],
                            width_mm=1.0, wall_width_mm=2.0)
    assert seen["cooperative"] is False and seen["engine"] == "freerouting"
    assert got["hard_corridor"]["hard"] is True
    assert got["corridor_check"]["status"] == "pass"
    assert got["corridor_check"]["checked"] == 1


def test_hard_corridor_default_width_and_too_narrow_refusal(tmp_path, monkeypatch):
    from silkrein.server.tools import routing
    from silkrein.server.tools.routing_guide import route_in_corridor

    _intent, report = compile_hard_corridor([(0, 0), (10, 0)], nets=("SIG",))
    assert report["width_source"] == "default"
    assert report["min_width_mm"] == pytest.approx(0.5)
    assert report["width_mm"] == pytest.approx(0.6)
    # An explicit corridor that leaves no room for Freerouting's keep-out
    # clearance is refused with the minimum named.
    with pytest.raises(ValueError, match=r"at least 0\.500 mm"):
        compile_hard_corridor([(0, 0), (10, 0)], nets=("SIG",), width_mm=0.2275)
    narrow = route_in_corridor("x.kicad_pcb", [(0, 0), (10, 0)], ["SIG"],
                               width_mm=0.2275)
    assert narrow["ok"] is False and narrow["error"] == "corridor_too_narrow"
    assert narrow["min_width_mm"] == pytest.approx(0.5)
    assert "0.500" in narrow["reason"]

    # The default width reaches route_with_intent and is recorded.
    board = _board(tmp_path / "routed.kicad_pcb",
                   '\t(segment (start 1 0) (end 9 0) (width 0.2) '
                   '(layer "F.Cu") (net 1) (uuid "s4"))\n')
    monkeypatch.setattr(routing, "route_with_intent",
                        lambda *_a, **_kw: {"ok": True, "pcb_out": str(board)})
    got = route_in_corridor("in.kicad_pcb", [(0, 0), (10, 0)], ["SIG"],
                            wall_width_mm=2.0)
    assert got["hard_corridor"]["width_mm"] == pytest.approx(0.6)
    assert got["hard_corridor"]["width_source"] == "default"


def test_default_width_rises_to_fit_the_guided_pads(tmp_path, monkeypatch):
    from silkrein.server.tools import routing
    from silkrein.server.tools.routing_guide import route_in_corridor

    pcb = _board(tmp_path / "pad.kicad_pcb",
                 '\t(footprint "t:P" (layer "F.Cu") (at 0 0) '
                 '(property "Reference" "J1" (at 0 0) (layer "F.Fab")) '
                 '(pad "1" smd rect (at 0 0) (size 1.2 1.0) (layers "F.Cu") '
                 '(net 1 "SIG")))\n'
                 '\t(segment (start 1 0) (end 9 0) (width 0.2) '
                 '(layer "F.Cu") (net 1) (uuid "s1"))\n')
    # pad across the corridor is 1.0 mm wide -> 2*(0.5 + 0.05) = 1.1 mm
    monkeypatch.setattr(routing, "route_with_intent",
                        lambda *_a, **_kw: {"ok": True, "pcb_out": str(pcb)})
    got = route_in_corridor(str(pcb), [(0, 0), (10, 0)], ["SIG"],
                            wall_width_mm=2.0)
    hc = got["hard_corridor"]
    assert hc["width_source"] == "default"
    assert hc["pad_width_mm"] == pytest.approx(1.1)
    assert hc["width_mm"] == pytest.approx(1.1)
    assert hc["pads_outside_corridor"] == []

    # an explicit width below the pad fit is refused with that minimum named
    narrow = route_in_corridor(str(pcb), [(0, 0), (10, 0)], ["SIG"],
                               width_mm=0.8)
    assert narrow["error"] == "corridor_too_narrow"
    assert narrow["min_width_mm"] == pytest.approx(1.1)
    assert "guided pads" in narrow["reason"]


def test_a_bend_is_filled_to_half_the_width_and_open_ends_are_extended():
    _intent, _report = compile_hard_corridor(
        [(0, 0), (10, 0), (10, 10)], nets=("SIG",), width_mm=2.0,
        end_extension_mm=1.0)
    polys = [c.polygon_mm for c in _intent.corridors]

    def inside(x, y):
        return any(_point_in_poly(x, y, p) for p in polys)

    # open ends extended by 1 mm
    assert inside(-0.5, 0.0) and inside(10.0, 10.5)
    # the outer corner of the bend is inside, and nothing past half the width is
    assert inside(10.9, -0.9)
    assert max(p[0] for p in polys[0]) == pytest.approx(11.0)
    assert min(p[1] for p in polys[1]) == pytest.approx(-1.0)


def test_compliance_catches_chord_leaving_bent_corridor(tmp_path):
    intent, _ = compile_hard_corridor(
        [(0, 0), (10, 0), (10, 4), (20, 4)], nets=("SIG",), width_mm=2.0)
    rects = [c.polygon_mm for c in intent.corridors]
    # Ends (2, 0) and (18, 4) and the midpoint (10, 2) are all inside, but the
    # straight chord is outside at (8, 1.5).
    chord = _board(tmp_path / "chord.kicad_pcb",
                   '\t(segment (start 2 0) (end 18 4) (width 0.2) '
                   '(layer "F.Cu") (net 1) (uuid "c1"))\n')
    got = check_corridor_compliance(chord, rects, ("SIG",))
    assert got["all_inside"] is False and got["violations"] == 1
    assert got["items"][0]["kind"] == "segment"


def test_compliance_erodes_via_and_track_at_corridor_end(tmp_path):
    tight, _ = compile_hard_corridor([(0, 0), (20, 0)], nets=("SIG",),
                                     width_mm=2.0, end_extension_mm=0.0)
    rects = [c.polygon_mm for c in tight.corridors]
    end_via = _board(tmp_path / "endvia.kicad_pcb",
                     '\t(via (at 0 0) (size 0.6) (drill 0.3) '
                     '(layers "F.Cu" "B.Cu") (net 1) (uuid "ve"))\n')
    got = check_corridor_compliance(end_via, rects, ("SIG",))
    assert got["all_inside"] is False and got["items"][0]["kind"] == "via"
    end_seg = _board(tmp_path / "endseg.kicad_pcb",
                     '\t(segment (start 0 0) (end 10 0) (width 0.2) '
                     '(layer "F.Cu") (net 1) (uuid "se"))\n')
    got = check_corridor_compliance(end_seg, rects, ("SIG",))
    assert got["all_inside"] is False and got["items"][0]["kind"] == "segment"
    # The default 1 mm end extension leaves room for the same via at the waypoint.
    opened, _ = compile_hard_corridor([(0, 0), (20, 0)], nets=("SIG",),
                                      width_mm=2.0, end_extension_mm=1.0)
    assert check_corridor_compliance(
        end_via, [c.polygon_mm for c in opened.corridors], ("SIG",)
    )["all_inside"] is True


def test_route_in_corridor_is_registered():
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert "route_in_corridor" in names
