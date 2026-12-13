"""SR-3401 — what the declared-net short checks (SR-3375, SR-3400) did not read.

Measured on kicad-cli 10.0.0 first, each kind bare (the nets have no pad) and
anchored (each net reaches a pad), and our report added only where KiCad is
silent:

* a ``gr_curve`` on copper takes a net and is re-netted like any board graphic:
  silent bare, ``shorting_items`` anchored — now drawn and checked;
* a CHAIN of no-net copper (graphics, tracks, vias) joining two nets: silent
  bare, two entries anchored — :mod:`silkroute.core.drc_nonet_chains`;
* a graphic inside a FOOTPRINT is not re-netted: KiCad reports it against any
  netted copper, pad or no pad. It is read now (placed by the footprint's
  position and rotation; a flipped footprint's items are stored mirrored
  already) because it is a link of a chain and because two netted graphics of
  one footprint are a pair KiCad never compares;
* copper TEXT cannot carry a net and KiCad reports it against anything it
  meets: left to KiCad, and pinned here so a release that stops is noticed.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import warnings
from itertools import pairwise
from pathlib import Path

import pytest
from silkroute.core import drc_graphic_shorts as gs
from silkroute.core import drc_nonet_chains as nc
from silkroute.core import drc_track_shorts as ts
from silkroute.core import sexpr
from silkroute.core.copper_raster import bezier_points

REPO = Path(__file__).resolve().parent.parent.parent
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
NAMES = {0: "", 1: "A", 2: "B", 3: "C"}
TIE = '\n\t\t(net_tie_pad_groups "1, 2")'

#: The probe curve: start, two controls, end. Its apex (t = 0.5) is at (10, 5.5),
#: so a 0.5 mm pen puts copper's upper edge at y = 5.25 there.
CURVE = [(5, 10), (8, 4), (12, 4), (15, 10)]


# -- a minimal four-layer board ---------------------------------------------------
class B:
    """Builds the items of a probe board; uuids count up from 1 in call order."""

    def __init__(self):
        self.n = 0

    def uu(self) -> str:
        self.n += 1
        return f"00000000-0000-0000-0000-{self.n:012d}"

    @staticmethod
    def _net(n: int) -> str:
        return f"(net {n})" if n else ""

    def poly(self, n, x0, y0, x1, y1, layer="F.Cu"):
        return (f'\t(gr_poly (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})) '
                f'(stroke (width 0) (type solid)) (fill yes) (layer "{layer}") {self._net(n)} '
                f'(uuid "{self.uu()}"))')

    def curve(self, n, pts=CURVE, w=0.5, layer="F.Cu"):
        xy = " ".join(f"(xy {x} {y})" for x, y in pts)
        return (f'\t(gr_curve (pts {xy}) (stroke (width {w}) (type solid)) (layer "{layer}") '
                f'{self._net(n)} (uuid "{self.uu()}"))')

    def text(self, s, x, y, size=4.0, th=0.6):
        return (f'\t(gr_text "{s}" (at {x} {y} 0) (layer "F.Cu") (uuid "{self.uu()}") '
                f'(effects (font (size {size} {size}) (thickness {th}))))')

    def seg(self, n, x0, y0, x1, y1, w=0.5, layer="F.Cu"):
        return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {w}) (layer "{layer}") '
                f'(net {n}) (uuid "{self.uu()}"))')

    def via(self, n, x, y, size=0.8, drill=0.4):
        return (f'\t(via (at {x} {y}) (size {size}) (drill {drill}) (layers "F.Cu" "B.Cu") '
                f'(net {n}) (uuid "{self.uu()}"))')

    def fp(self, x, y, body, ref="U1", layer="F.Cu", extra="", rot=0):
        silk = layer.replace("Cu", "SilkS")
        return (f'\t(footprint "probe:fp" (layer "{layer}") (uuid "{self.uu()}") '
                f'(at {x} {y} {rot})\n'
                f'\t\t(property "Reference" "{ref}" (at 0 -3 {rot}) (layer "{silk}") '
                f'(uuid "{self.uu()}") (effects (font (size 1 1) (thickness 0.15))))\n'
                f'\t\t(attr smd){extra}\n{body}\n\t)')

    def smd(self, n, px, py, w, h, num="1", layer="F.Cu"):
        mask = layer.replace("Cu", "Mask")
        net = f'(net {n} "{NAMES[n]}") ' if n else ""
        return (f'\t\t(pad "{num}" smd rect (at {px} {py}) (size {w} {h}) '
                f'(layers "{layer}" "{mask}") {net}(uuid "{self.uu()}"))')

    def tht(self, n, px, py, d, drill):
        return (f'\t\t(pad "1" thru_hole circle (at {px} {py}) (size {d} {d}) (drill {drill}) '
                f'(layers "*.Cu" "*.Mask") (net {n} "{NAMES[n]}") (uuid "{self.uu()}"))')

    def anchor(self, n, x, y, ref):
        """A small through-hole pad of net ``n``: a pad on every copper layer."""
        return self.fp(x, y, self.tht(n, 0, 0, 0.7, 0.3), ref=ref)

    # footprint graphics, in the footprint's own coordinates
    def _fp(self, body: str, layer: str, n: int = 0) -> str:
        return f'\t\t({body} (layer "{layer}") {self._net(n)} (uuid "{self.uu()}"))'

    def fp_poly(self, x0, y0, x1, y1, layer="F.Cu", n=0):
        pts = f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})"
        return self._fp(f"fp_poly (pts {pts}) (stroke (width 0) (type solid)) (fill yes)",
                        layer, n)

    def fp_rect(self, x0, y0, x1, y1, layer="F.Cu", n=0):
        return self._fp(f"fp_rect (start {x0} {y0}) (end {x1} {y1}) "
                        "(stroke (width 0) (type solid)) (fill yes)", layer, n)

    def fp_circle(self, cx, cy, r, layer="F.Cu", n=0):
        return self._fp(f"fp_circle (center {cx} {cy}) (end {cx + r} {cy}) "
                        "(stroke (width 0) (type solid)) (fill yes)", layer, n)

    def fp_line(self, x0, y0, x1, y1, w, layer="F.Cu", n=0):
        return self._fp(f"fp_line (start {x0} {y0}) (end {x1} {y1}) "
                        f"(stroke (width {w}) (type solid))", layer, n)

    def fp_arc(self, s, m, e, w, layer="F.Cu", n=0):
        return self._fp(f"fp_arc (start {s[0]} {s[1]}) (mid {m[0]} {m[1]}) (end {e[0]} {e[1]}) "
                        f"(stroke (width {w}) (type solid))", layer, n)

    def fp_curve(self, pts, w, layer="F.Cu", n=0):
        xy = " ".join(f"(xy {x} {y})" for x, y in pts)
        return self._fp(f"fp_curve (pts {xy}) (stroke (width {w}) (type solid))", layer, n)

    def board(self, items) -> str:
        edges = [f'\t(gr_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid)) '
                 f'(layer "Edge.Cuts") (uuid "{self.uu()}"))'
                 for a, b, c, d in ((0, 0, 40, 0), (40, 0, 40, 30), (40, 30, 0, 30), (0, 30, 0, 0))]
        return "\n".join([
            "(kicad_pcb", "\t(version 20241229)", '\t(generator "probe_3401")',
            "\t(general (thickness 1.6))", '\t(paper "A4")', "\t(layers",
            '\t\t(0 "F.Cu" signal)', '\t\t(4 "In1.Cu" signal)', '\t\t(6 "In2.Cu" signal)',
            '\t\t(2 "B.Cu" signal)', '\t\t(5 "F.SilkS" user)', '\t\t(7 "B.SilkS" user)',
            '\t\t(1 "F.Mask" user)', '\t\t(3 "B.Mask" user)', '\t\t(25 "Edge.Cuts" user)', "\t)",
            '\t(net 0 "")', '\t(net 1 "A")', '\t(net 2 "B")', '\t(net 3 "C")',
            *items, *edges, ")"]) + "\n"


def _text(make) -> str:
    b = B()
    return b.board(make(b))


def _all(tmp_path: Path, text: str, name: str = "b") -> dict:
    """The three checks merged into an empty report: everything they find."""
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(text)
    report: dict = {"violations": []}
    summary = ts.merge_into_report(p, report)
    return {"summary": summary, "violations": report["violations"]}


def _descs(v: dict) -> list[str]:
    return [i["description"] for i in v["items"]]


# -- the footprint graphics: the kinds, each reaching x = 19.85 on the board --------
#: ``{kind: (maker, KiCad's name)}``. The footprint sits at (10, 10); a 0.5 mm track
#: of net B runs down x = 20 (copper from 19.75), so each graphic overlaps it by
#: 0.1 mm, and a track of net A runs down x = 12.1 across each graphic's left end.
FP_KINDS = {
    "poly": (lambda b, n=0: b.fp_poly(2, -1, 9.85, 1, n=n), "Polygon"),
    "rect": (lambda b, n=0: b.fp_rect(2, -1, 9.85, 1, n=n), "Rectangle"),
    "circle": (lambda b, n=0: b.fp_circle(6, 0, 3.85, n=n), "Circle"),
    "line": (lambda b, n=0: b.fp_line(2, 0, 9.35, 0, 1.0, n=n), "Line"),
    "arc": (lambda b, n=0: b.fp_arc((2, 0), (5.675, -3.675), (9.35, 0), 1.0, n=n), "Arc"),
    "curve": (lambda b, n=0: b.fp_curve([(2, 0), (4, -4), (7.35, -4), (9.35, 0)], 1.0, n=n),
              "Curve"),
}


@pytest.mark.parametrize("kind", sorted(FP_KINDS))
def test_a_footprint_graphic_joining_two_nets_is_found_and_named(tmp_path, kind):
    make, name = FP_KINDS[kind]
    res = _all(tmp_path, _text(lambda b: [
        b.fp(10, 10, make(b)), b.seg(1, 12.1, 9, 12.1, 20), b.seg(2, 20, 9, 20, 20)]))
    assert res["summary"]["graphic"]["footprint_graphics"] == 1
    assert res["summary"]["graphic"]["not_checked"] == {}
    assert len(res["violations"]) == 1, res
    v = res["violations"][0]
    assert _descs(v) == [f"{name} [<no net>] of U1 on F.Cu", "Track [A] on F.Cu",
                         "Track [B] on F.Cu"]
    assert v["silkroute_short"]["nets"] == ["A", "B"] and v["silkroute_note"] == gs.NOTE
    assert res["summary"]["chain"]["shorts"] == 0          # the direct check's, not doubled


@pytest.mark.parametrize("kind", sorted(FP_KINDS))
def test_a_netted_footprint_graphic_is_checked_like_a_board_graphic(tmp_path, kind):
    make, name = FP_KINDS[kind]
    res = _all(tmp_path, _text(lambda b: [b.fp(10, 10, make(b, 1)), b.seg(2, 20, 9, 20, 20)]))
    assert [_descs(v) for v in res["violations"]] == [
        [f"{name} [A] of U1 on F.Cu", "Track [B] on F.Cu"]]


@pytest.mark.parametrize("gap_mm, shorts", [(-0.1, 1), (0.0, 1), (1e-6, 0), (0.01, 0), (0.2, 0)])
def test_a_footprint_graphic_clear_of_the_other_net_by_a_margin_is_no_short(
        tmp_path, gap_mm, shorts):
    """The polygon's right edge is ``gap_mm`` from the track's copper at x = 19.75."""
    edge = round(9.75 - gap_mm, 6)                         # footprint coordinates
    res = _all(tmp_path, _text(lambda b: [
        b.fp(10, 10, b.fp_poly(2, -1, edge, 1, n=1)), b.seg(2, 20, 9, 20, 20)]))
    assert len(res["violations"]) == shorts


#: Where the graphic's far end (footprint +x) lands for each rotation: KiCad's angles
#: turn counter-clockwise on a y-down board, so 90 degrees points +x up the board.
TRACKS = {"E": (20, 8, 20, 12), "N": (8, 0.3, 12, 0.3), "W": (0.3, 8, 0.3, 12),
          "S": (8, 20, 12, 20)}
FAR_END = {0: "E", 90: "N", 180: "W", 270: "S"}


def _flipped(rot: int, side: str, net: int = 1) -> str:
    """A footprint on the BACK at ``rot`` with a netted polygon reaching 9.85 mm
    along its own +x, and a net-B track on B.Cu on one side of the board."""
    return _text(lambda b: [
        b.fp(10, 10, b.fp_poly(2, -1, 9.85, 1, layer="B.Cu", n=net), layer="B.Cu", rot=rot),
        b.seg(2, *TRACKS[side], layer="B.Cu")])


@pytest.mark.parametrize("rot", sorted(FAR_END))
@pytest.mark.parametrize("side", sorted(TRACKS))
def test_a_rotated_flipped_footprints_graphic_is_placed_like_kicad_places_it(
        tmp_path, rot, side):
    """The file keeps a flipped footprint's items already mirrored, on their B.*
    layers, so position and rotation are the whole transform (the SR-3401 probes:
    KiCad names the pair on the side below and on no other)."""
    res = _all(tmp_path, _flipped(rot, side))
    if FAR_END[rot] == side:
        assert [_descs(v) for v in res["violations"]] == [
            ["Polygon [A] of U1 on B.Cu", "Track [B] on B.Cu"]]
        assert res["violations"][0]["silkroute_short"]["layer"] == "B.Cu"
    else:
        assert res["violations"] == []


def test_a_rotated_footprints_circle_keeps_its_centre(tmp_path):
    """A filled circle is kept exact, so its centre goes through the transform too."""
    def text(y):
        return _text(lambda b: [b.fp(10, 10, b.fp_circle(6, 0, 1.0, n=1), rot=90),
                                b.seg(2, 5, y, 15, y, 0.5)])
    # centre (10, 4), radius 1: copper down to y = 5; the track's edge is 0.25 off its axis
    assert len(_all(tmp_path, text(5.25), "touch")["violations"]) == 1
    assert _all(tmp_path, text(5.27), "clear")["violations"] == []
    assert _all(tmp_path, text(16.0), "far")["violations"] == []


def test_two_netted_graphics_of_one_footprint(tmp_path):
    """KiCad does not compare two graphics of the same footprint; the file's nets
    say they are shorted."""
    res = _all(tmp_path, _text(lambda b: [
        b.fp(10, 10, b.fp_poly(2, -1, 5, 1, n=1) + "\n" + b.fp_poly(4.9, -1, 8, 1, n=2))]))
    assert [_descs(v) for v in res["violations"]] == [
        ["Polygon [A] of U1 on F.Cu", "Polygon [B] of U1 on F.Cu"]]
    apart = _all(tmp_path, _text(lambda b: [
        b.fp(10, 10, b.fp_poly(2, -1, 5, 1, n=1) + "\n" + b.fp_poly(5.2, -1, 8, 1, n=2))]), "apart")
    assert apart["violations"] == []


def test_a_footprint_graphic_on_one_net_only_is_not_ours_to_report(tmp_path):
    """Copper with no net that touches ONE net shorts nothing. (KiCad calls a
    footprint graphic on its own pad ``shorting_items`` unless the pad is in a
    net-tie group; that verdict stays KiCad's.)"""
    res = _all(tmp_path, _text(lambda b: [
        b.fp(10, 10, b.smd(1, 2, 0, 1, 1) + "\n" + b.fp_poly(2, -1, 8, 1)),
        b.seg(1, 17, 5, 17, 15)]))
    assert res["violations"] == [] and res["summary"]["chain"]["groups"] == 1


def test_a_net_ties_own_copper_is_no_short(tmp_path):
    def text(extra):
        return _text(lambda b: [b.fp(
            10, 10, b.smd(1, 2, 0, 1, 1, "1") + "\n" + b.smd(2, 8, 0, 1, 1, "2") + "\n"
            + b.fp_poly(2, -0.2, 8, 0.2), extra=extra)])
    assert len(_all(tmp_path, text(""), "plain")["violations"]) == 1
    assert _all(tmp_path, text(TIE), "tied")["violations"] == []


# -- gr_curve ---------------------------------------------------------------------
def _bezier(t: float) -> tuple[float, float]:
    k = ((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3)
    return (sum(c * p[0] for c, p in zip(k, CURVE, strict=True)),
            sum(c * p[1] for c, p in zip(k, CURVE, strict=True)))


def test_the_flattened_bezier_stays_within_its_chord_error():
    err = 0.001
    pts = bezier_points(*CURVE, err)
    assert pts[0] == pytest.approx(CURVE[0], rel=1e-12, abs=1e-12)
    assert pts[-1] == pytest.approx(CURVE[-1], rel=1e-12, abs=1e-12)
    assert _bezier(0.5) == pytest.approx((10.0, 5.5), rel=1e-12)
    worst = 0.0
    for k in range(2001):                       # the true curve against the chords
        x, y = _bezier(k / 2000)
        best = min(_seg_dist(x, y, a, b) for a, b in pairwise(pts))
        worst = max(worst, best)
    assert worst <= err
    assert len(pts) < 200                       # a bound, not a thousand chords
    # a straight "curve" needs one chord
    assert len(bezier_points((0, 0), (1, 1), (2, 2), (3, 3), err)) == 2


def _seg_dist(x, y, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / ll)) if ll else 0.0
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


Pair = tuple[str, str, list[str]]


def _curve_pairs() -> dict[str, Pair]:
    """``{name: (bare board, anchored board, the items)}`` — a netted ``gr_curve``
    of net A (uuid …0001) against net B at its apex: kicad-cli 10.0.0 passes the
    bare board and reports the anchored one."""
    out: dict[str, Pair] = {}

    def add(name, make, anchors, items):
        out[name] = (_text(make), _text(lambda b: make(b) + anchors(b)), items)

    def ja(b):
        return [b.anchor(1, 5, 10, "JA")]

    add("curve_track", lambda b: [b.curve(1), b.seg(2, 9, 5.15, 30, 5.15)],
        lambda b: [*ja(b), b.anchor(2, 30, 5.15, "JB")],
        ["Curve [A] on F.Cu", "Track [B] on F.Cu"])
    add("curve_gr_poly", lambda b: [b.curve(1), b.poly(2, 8, 3, 12, 5.35)],
        lambda b: [*ja(b), b.fp(10, 4, b.smd(2, 0, 0, 0.6, 0.6), ref="JB")],
        ["Curve [A] on F.Cu", "Polygon [B] on F.Cu"])
    add("curve_via", lambda b: [b.curve(1), b.via(2, 10, 5.5)],
        lambda b: [*ja(b), b.seg(2, 10, 5.5, 30, 20, 0.3, layer="B.Cu"),
                   b.anchor(2, 30, 20, "JB")],
        ["Curve [A] on F.Cu", "Via [B] on F.Cu - B.Cu"])
    add("curve_pad", lambda b: [b.curve(1), b.fp(10, 5.5, b.smd(2, 0, 0, 1, 1), ref="U2")],
        ja, ["Curve [A] on F.Cu", "Pad 1 [B] of U2 on F.Cu"])
    add("curve_no_net_joins",
        lambda b: [b.curve(0), b.seg(1, 5, 10, 5, 20), b.seg(2, 15, 10, 15, 20)],
        lambda b: [b.anchor(1, 5, 20, "JA"), b.anchor(2, 15, 20, "JB")],
        ["Curve [<no net>] on F.Cu", "Track [A] on F.Cu", "Track [B] on F.Cu"])
    return out


CURVES = _curve_pairs()


@pytest.mark.parametrize("name", sorted(CURVES))
def test_a_curve_short_is_found_and_named(tmp_path, name):
    bare, _anchored, items = CURVES[name]
    res = _all(tmp_path, bare)
    assert [_descs(v) for v in res["violations"]] == [items]
    assert res["summary"]["graphic"]["shorts"] == 1
    assert res["summary"]["graphic"]["not_checked"] == {}


@pytest.mark.parametrize("gap_mm, shorts",
                         [(-0.1, 1), (-0.002, 1), (0.0, 1), (0.002, 0), (0.05, 0), (1.0, 0)])
def test_a_curve_clear_of_the_other_net_by_a_margin_is_no_short(tmp_path, gap_mm, shorts):
    """A horizontal track above the apex, its lower edge ``gap_mm`` from the curve's
    upper edge at y = 5.25. The chords lie within 1 um of the curve and that 1 um
    is the contact slack, so 2 um either way is decided."""
    y = round(5.25 - gap_mm - 0.25, 6)
    res = _all(tmp_path, _text(lambda b: [b.curve(1), b.seg(2, 9, y, 30, y)]))
    assert len(res["violations"]) == shorts


def test_a_curve_is_where_the_cubic_is_not_on_its_chord_or_its_control_polygon(tmp_path):
    def text(x0, y0, x1, y1):
        return _text(lambda b: [b.curve(1), b.seg(2, x0, y0, x1, y1, 0.2)])
    # across the straight line start-end (y = 10), 4 mm under the apex
    assert _all(tmp_path, text(10, 7, 10, 20), "chord")["violations"] == []
    # at the control points' height (y = 4), 1.5 mm over the apex
    assert _all(tmp_path, text(8, 4, 12, 4), "control")["violations"] == []
    # across the flank at t = 0.25, (7.40625, 6.625)
    assert len(_all(tmp_path, text(6, 6.625, 9, 6.625), "flank")["violations"]) == 1


def test_a_curve_with_no_pen_or_a_wrong_point_count(tmp_path):
    # stroke width 0 is a 0.1 mm pen to KiCad (SR-3479): kicad-cli 10.0.0 names this
    # curve and track as shorting_items once both nets have a pad, so the check does
    no_pen = _all(tmp_path, _text(lambda b: [b.curve(1, w=0), b.seg(2, 10, 1, 10, 8)]), "pen")
    assert [_descs(v) for v in no_pen["violations"]] == [
        ["Curve [A] on F.Cu", "Track [B] on F.Cu"]]
    odd = _all(tmp_path, _text(lambda b: [b.curve(1, pts=CURVE[:3]), b.poly(2, 20, 20, 25, 25)]),
               "odd")
    assert odd["violations"] == [] and odd["summary"]["graphic"]["not_checked"] == {
        "copper_curve": 1}


# -- chains through no-net copper ---------------------------------------------------
def _ends(b: B):
    return [b.anchor(1, 5, 2, "JA"), b.anchor(2, 25, 2, "JB")]


def _chains() -> dict[str, Pair]:
    """``{name: (bare board, anchored board, the items)}`` — net A's track at x = 5
    and net B's at x = 25, joined along y = 10 by two pieces of no-net copper.
    kicad-cli 10.0.0 passes each bare board and names each anchored one twice."""
    out: dict[str, Pair] = {}

    def add(name, make, items, anchors=_ends):
        out[name] = (_text(make), _text(lambda b: make(b) + anchors(b)), items)

    def rails(b, layer_b="F.Cu"):
        return [b.seg(1, 5, 2, 5, 10), b.seg(2, 25, 2, 25, 10, layer=layer_b)]

    add("poly_poly", lambda b: [*rails(b), b.poly(0, 5, 9, 15, 11), b.poly(0, 15, 9, 25, 11)],
        ["Polygon [<no net>] on F.Cu", "Track [A] on F.Cu",
         "Polygon [<no net>] on F.Cu", "Track [B] on F.Cu"])
    add("track_track", lambda b: [*rails(b), b.seg(0, 5, 10, 15, 10), b.seg(0, 15, 10, 25, 10)],
        ["Track [<no net>] on F.Cu", "Track [A] on F.Cu",
         "Track [<no net>] on F.Cu", "Track [B] on F.Cu"])
    add("track_via_track",
        lambda b: [*rails(b, "B.Cu"), b.seg(0, 5, 10, 15, 10), b.via(0, 15, 10),
                   b.seg(0, 15, 10, 25, 10, layer="B.Cu")],
        ["Track [<no net>] on F.Cu", "Track [A] on F.Cu",
         "Track [<no net>] on B.Cu", "Track [B] on B.Cu"])
    add("track_poly", lambda b: [*rails(b), b.seg(0, 5, 10, 15, 10), b.poly(0, 15, 9, 25, 11)],
        ["Track [<no net>] on F.Cu", "Track [A] on F.Cu",
         "Polygon [<no net>] on F.Cu", "Track [B] on F.Cu"])
    # one link, but between a GRAPHIC and a track: neither direct check pairs those
    add("track_from_gr_poly",
        lambda b: [b.poly(1, 3, 2, 7, 10.2), b.seg(2, 25, 2, 25, 10), b.seg(0, 6, 10, 25, 10)],
        ["Track [<no net>] on F.Cu", "Polygon [A] on F.Cu", "Track [B] on F.Cu"],
        anchors=lambda b: [b.fp(5, 5, b.smd(1, 0, 0, 0.6, 0.6), ref="JA"),
                           b.anchor(2, 25, 2, "JB")])
    return out


CHAINS = _chains()


@pytest.mark.parametrize("name", sorted(CHAINS))
def test_a_chain_of_no_net_copper_joining_two_nets_is_found_and_named(tmp_path, name):
    bare, _anchored, items = CHAINS[name]
    res = _all(tmp_path, bare)
    assert len(res["violations"]) == 1, res
    v = res["violations"][0]
    assert v["type"] == "shorting_items" and v["severity"] == "error"
    assert v["description"] == "Items shorting two nets (nets A and B)"
    assert _descs(v) == items
    assert v["silkroute_note"] == nc.NOTE and v["silkroute_short"]["nets"] == ["A", "B"]
    links = sum("<no net>" in d for d in items)
    assert v["silkroute_short"]["chain"]["links"] >= links
    assert all(i["uuid"] for i in v["items"])
    assert res["summary"]["chain"]["shorts"] == 1
    assert res["summary"]["graphic"]["shorts"] == res["summary"]["track"]["shorts"] == 0


def test_two_net_ties_whose_copper_overlaps(tmp_path):
    """Each tie's copper is legal on its own pads; together they join A and B, and
    KiCad compares a footprint graphic with netted copper only."""
    def text(x2):
        return _text(lambda b: [
            b.fp(10, 10, b.smd(1, 2, 0, 1, 1, "1") + "\n" + b.smd(1, 4, 0, 1, 1, "2") + "\n"
                 + b.fp_poly(2, -0.2, 9, 0.2), extra=TIE),
            b.fp(x2, 10, b.smd(2, 2, 0, 1, 1, "1") + "\n" + b.smd(2, 4, 0, 1, 1, "2") + "\n"
                 + b.fp_poly(-1.5, -0.2, 4, 0.2), ref="U2", extra=TIE)])
    res = _all(tmp_path, text(20))
    assert [_descs(v) for v in res["violations"]] == [[
        "Polygon [<no net>] of U1 on F.Cu", "Pad 1 [A] of U1 on F.Cu",
        "Polygon [<no net>] of U2 on F.Cu", "Pad 1 [B] of U2 on F.Cu"]]
    assert _all(tmp_path, text(20.7), "apart")["violations"] == []       # 0.2 mm apart


@pytest.mark.parametrize("case", ["gap", "one_net", "same_net", "other_layer", "tied"])
def test_a_chain_that_does_not_join_two_nets_is_no_short(tmp_path, case):
    def make(b: B):
        rails = [b.seg(1, 5, 2, 5, 10), b.seg(2, 25, 2, 25, 10)]
        if case == "gap":                       # the links are 0.2 mm apart
            return [*rails, b.poly(0, 5, 9, 14.9, 11), b.poly(0, 15.1, 9, 25, 11)]
        if case == "one_net":                   # the chain stops short of net B
            return [*rails, b.poly(0, 5, 9, 15, 11), b.poly(0, 15, 9, 24, 11)]
        if case == "same_net":                  # both ends on net A
            return [b.seg(1, 5, 2, 5, 10), b.seg(1, 25, 2, 25, 10),
                    b.poly(0, 5, 9, 15, 11), b.poly(0, 15, 9, 25, 11)]
        if case == "other_layer":               # the second link is on B.Cu, no via
            return [*rails, b.seg(0, 5, 10, 15, 10), b.seg(0, 15, 10, 25, 10, layer="B.Cu")]
        tie = b.fp(15, 20, b.smd(1, -1, 0, 1, 1, "1") + "\n" + b.smd(2, 1, 0, 1, 1, "2"),
                   ref="NT1", extra=TIE)
        return [*rails, b.poly(0, 5, 9, 15, 11), b.poly(0, 15, 9, 25, 11), tie]
    res = _all(tmp_path, _text(make))
    assert res["violations"] == []
    assert res["summary"]["chain"]["links"] == 2 and res["summary"]["chain"]["shorts"] == 0
    assert res["summary"]["chain"]["tied_nets"] == ([["A", "B"]] if case == "tied" else [])


def test_a_link_the_direct_checks_report_is_not_reported_again(tmp_path):
    """One no-net polygon across both tracks is SR-3375's; one no-net track across
    both is SR-3400's. A second link hanging off either changes nothing."""
    for name, link, where in (("poly", lambda b: b.poly(0, 5, 9, 25, 11), "graphic"),
                              ("track", lambda b: b.seg(0, 5, 10, 25, 10), "track")):
        res = _all(tmp_path, _text(lambda b, link=link: [
            b.seg(1, 5, 2, 5, 10), b.seg(2, 25, 2, 25, 10), link(b),
            b.poly(0, 14, 10.5, 16, 14)]), name)
        assert len(res["violations"]) == 1, res
        assert len(res["violations"][0]["items"]) == 3
        assert res["summary"][where]["shorts"] == 1 and res["summary"]["chain"]["shorts"] == 0
        assert res["summary"]["chain"]["links"] == 2


def test_a_pad_with_no_net_is_not_a_link(tmp_path):
    """KiCad reports a no-net pad against any netted copper and against a no-net
    graphic (measured), so the chain is not followed through one."""
    res = _all(tmp_path, _text(lambda b: [
        b.seg(1, 5, 2, 5, 10), b.seg(2, 25, 2, 25, 10), b.poly(0, 5, 9, 15, 11),
        b.fp(20, 10, b.smd(0, 0, 0, 10.2, 2), ref="U9")]))
    assert res["summary"]["chain"]["links"] == 1 and res["summary"]["chain"]["shorts"] == 0
    assert [v for v in res["violations"] if "<no net>" in " ".join(_descs(v))] == []


def test_a_board_with_no_copper_to_chain_costs_nothing():
    assert nc.find_chain_shorts(None)["links"] == 0
    assert nc.find_chain_shorts(None)["violations"] == []


# -- a ring KiCad has removed --------------------------------------------------------
def _ring(removed: bool) -> str:
    """A 1.2 mm via of net A with a 0.4 mm hole, and a net-B polygon on In1.Cu that
    starts 0.3 mm from the hole's wall: inside the ring's footprint, clear of the
    barrel. Each net reaches a pad."""
    extra = ("(remove_unused_layers yes) (keep_end_layers yes) " if removed
             else "(remove_unused_layers no) ")      # ``no``: every ring is there
    return _text(lambda b: [
        (f'\t(via (at 10 10) (size 1.2) (drill 0.4) (layers "F.Cu" "B.Cu") {extra}(net 1) '
         f'(uuid "{b.uu()}"))'),
        b.poly(2, 10.5, 9, 14, 11, layer="In1.Cu"), b.seg(1, 10, 10, 5, 10),
        b.anchor(1, 5, 10, "JA"), b.seg(2, 12, 10, 20, 10, 0.3, layer="In1.Cu"),
        b.anchor(2, 20, 10, "JB")])


def test_a_graphic_where_a_removed_inner_ring_was_is_no_short(tmp_path):
    """Found while measuring SR-3401: the graphic check drew the via's ring on every
    layer of its span, and reported a short KiCad (rightly) does not."""
    kept = _all(tmp_path, _ring(False), "kept")
    assert [_descs(v) for v in kept["violations"]] == [
        ["Polygon [B] on In1.Cu", "Via [A] on F.Cu - B.Cu"]]
    gone = _all(tmp_path, _ring(True), "gone")
    assert gone["violations"] == []
    assert gone["summary"]["graphic"]["not_checked"] == {"unused_ring_inner_layers": 1}
    assert gone["summary"]["track"]["not_checked"] == {"unused_ring_inner_layers": 1}


@needs_cli
def test_kicad_sees_no_short_where_a_removed_inner_ring_was(tmp_path):
    from kicad_mcp.drc import run_drc
    res = run_drc(_project(tmp_path, "gone", _ring(True)), schematic_parity=False)
    assert _errors(res.report) == []
    res = run_drc(_project(tmp_path, "kept", _ring(False)), schematic_parity=False)
    assert [v["type"] for v in _errors(res.report)] == ["shorting_items"]
    assert "silkroute_note" not in _errors(res.report)[0]


# -- a custom pad's arc ----------------------------------------------------------------
def _arc_pad(y_track: float, rot: int = 17) -> str:
    """A custom pad of net B at (10, 10) whose arc primitive (radius 2, pen 0.4) has
    its outer edge at y = 7.8 above the pad, and a net-A track along ``y_track``.
    The footprint is turned so the top of the arc is not a chord's end."""
    def make(b: B):
        pad = (f'\t\t(pad "1" smd custom (at 0 0 {rot}) (size 0.2 0.2) (layers "F.Cu") '
               '(net 2 "B") (options (clearance outline) (anchor circle)) (primitives '
               "(gr_arc (start -2 0) (mid 0 -2) (end 2 0) (width 0.4))) "
               f'(uuid "{b.uu()}"))')
        return [b.seg(1, 5, y_track, 15, y_track), b.fp(10, 10, pad, rot=rot)]
    return _text(make)


@pytest.mark.parametrize("gap_mm, shorts", [(-0.01, 1), (0.0, 1), (0.002, 0), (0.1, 0)])
def test_a_custom_pads_arc_touching_tangentially_is_a_contact(tmp_path, gap_mm, shorts):
    """The arc is flattened to chords that lie up to 1 um inside it; the pad now
    carries that as contact slack like every other flattened curve, so the exact
    tangent (gap 0) is found. 2 um clear is clear."""
    y = round(7.8 - gap_mm - 0.25, 6)           # the track's lower edge at 7.8 - gap
    res = _all(tmp_path, _arc_pad(y))
    assert len(res["violations"]) == shorts, res
    if shorts:
        assert _descs(res["violations"][0]) == ["Track [A] on F.Cu", "Pad 1 [B] of U1 on F.Cu"]


# -- the tracked boards ---------------------------------------------------------------
def test_no_tracked_board_has_a_chain_short():
    """Acceptance (SR-3401): on every ``.kicad_pcb`` in the repo the chain check adds
    nothing — the IFA boards' arms are footprint copper on one net (or a net tie)."""
    try:
        listed = subprocess.run(["git", "ls-files", "*.kicad_pcb"], cwd=REPO, text=True,
                                capture_output=True, check=True, timeout=60).stdout.split("\n")
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"git ls-files unavailable: {exc}")
    boards = [REPO / f for f in listed if f and (REPO / f).is_file()]
    assert len(boards) > 100
    with_links, found = 0, {}
    for pcb in boards:
        text = ts.without_zones(pcb.read_text(errors="replace"))
        if not gs.has_copper_graphics(text) and not ts._TRACK_RE.search(text):
            continue                            # nothing the merge would parse
        res = nc.find_chain_shorts(gs._Board(sexpr.loads(text)))
        with_links += bool(res["links"])
        if res["violations"]:
            found[str(pcb.relative_to(REPO))] = [v["silkroute_short"] for v in res["violations"]]
    assert with_links >= 10                     # the IFA boards
    assert found == {}


# -- what is still not read -----------------------------------------------------------
def test_copper_text_is_counted_as_not_checked(tmp_path):
    res = _all(tmp_path, _text(lambda b: [b.poly(1, 20, 20, 25, 25), b.text("H", 10, 10),
                                          b.seg(2, 10, 6, 10, 14)]))
    assert res["violations"] == []
    assert res["summary"]["graphic"]["not_checked"] == {"copper_text": 1}


def test_the_text_scan_sees_footprint_copper_but_not_footprint_silk():
    silk = _text(lambda b: [b.fp(10, 10, b.fp_poly(0, 0, 1, 1, layer="F.SilkS"))])
    assert gs.has_copper_graphics(silk) is False
    assert gs.has_copper_graphics(_text(lambda b: [b.fp(10, 10, b.fp_poly(0, 0, 1, 1))])) is True
    assert gs.has_copper_graphics(_text(lambda b: [b.curve(1)])) is True


# -- against kicad-cli ------------------------------------------------------------------
def _project(tmp_path: Path, name: str, text: str) -> Path:
    from kicad_mcp.project_file import ensure_project_file
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(text)
    assert ensure_project_file(p, fab_profile=None)["ok"]
    return p


def _errors(report: dict) -> list[dict]:
    return [v for v in report["violations"] if v["severity"] == "error"]


def _raw(tmp_path: Path, pcb: Path) -> dict:
    from kicad_mcp.cli import KiCadCli
    raw = KiCadCli()._drc_raw(pcb, report_path=tmp_path / f"{pcb.stem}.raw.json",
                              schematic_parity=False)
    assert raw.report is not None, raw.stderr
    return raw.report


SILENT = {**CURVES, **CHAINS}
#: which summary each pair's short is counted in
WHERE = {**dict.fromkeys(CURVES, "graphic"), **dict.fromkeys(CHAINS, "chain")}
NOTES = {"graphic": gs.NOTE, "chain": nc.NOTE}


@needs_cli
@pytest.mark.parametrize("name", sorted(SILENT))
def test_kicad_is_silent_on_the_bare_board_and_run_drc_reports_it(tmp_path, name):
    """The blind spot, pinned on the bare kicad-cli call (kicad-cli 10.0.0). If the
    first half fails a KiCad release reports the short: re-measure the SR-3401 table
    and retire the pair."""
    from kicad_mcp.drc import run_drc
    bare, _anchored, items = SILENT[name]
    pcb = _project(tmp_path, name, bare)
    raw = _raw(tmp_path, pcb)
    assert [v["type"] for v in _errors(raw)] == [], "kicad-cli now reports this by itself"
    assert raw["unconnected_items"] == []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = run_drc(pcb, schematic_parity=False)
    errors = _errors(res.report)
    assert [v["type"] for v in errors] == ["shorting_items"]
    assert _descs(errors[0]) == items
    where = WHERE[name]
    assert errors[0]["silkroute_note"] == NOTES[where]
    summary = {"graphic": res.graphic_shorts, "chain": res.chain_shorts}[where]
    assert summary["shorts"] == 1 and summary["already_reported"] == 0
    assert res.to_dict()["chain_shorts"]["checked"] is True
    on_disk = json.loads(Path(res.artifacts[0]).read_text())
    assert [v["type"] for v in _errors(on_disk)] == ["shorting_items"]
    assert any("kicad-cli does not report" in str(w.message) for w in caught)


@needs_cli
@pytest.mark.parametrize("name", sorted(SILENT))
def test_a_short_kicad_names_on_the_anchored_board_is_not_doubled(tmp_path, name):
    """With a pad on each net KiCad reports the contact itself; the merged report
    holds KiCad's entries and none of ours."""
    from kicad_mcp.drc import run_drc
    _bare, anchored, _items = SILENT[name]
    res = run_drc(_project(tmp_path, name, anchored), schematic_parity=False)
    collisions = [v for v in _errors(res.report)
                  if v["type"] in ("shorting_items", "tracks_crossing", "clearance")]
    assert collisions and all("silkroute_note" not in v for v in collisions)
    assert res.graphic_shorts["shorts"] == res.track_shorts["shorts"] == 0
    assert res.chain_shorts["shorts"] == 0
    where = {"graphic": res.graphic_shorts, "chain": res.chain_shorts}[WHERE[name]]
    assert where["already_reported"] == 1


@needs_cli
@pytest.mark.parametrize("kind", sorted(FP_KINDS))
def test_kicad_reports_a_footprint_graphic_itself_and_nothing_is_added(tmp_path, kind):
    """Why footprint copper needs no report of ours against netted copper: KiCad
    does not re-net it. No pad anywhere on this board (the bare case); the graphic
    crosses a track of each net and KiCad names both."""
    from kicad_mcp.drc import run_drc
    make, _name = FP_KINDS[kind]
    pcb = _project(tmp_path, kind, _text(lambda b: [
        b.fp(10, 10, make(b)), b.seg(1, 12.1, 9, 12.1, 20), b.seg(2, 20, 9, 20, 20)]))
    raw = _raw(tmp_path, pcb)
    # (the arc's round end over net B reads as a 14 um ``clearance``, not a short)
    assert sorted(v["type"] for v in _errors(raw)) == (
        ["clearance", "shorting_items"] if kind == "arc" else ["shorting_items"] * 2)
    assert all(" of U1 on F.Cu" in " ".join(_descs(v)) for v in _errors(raw))
    res = run_drc(pcb, schematic_parity=False)
    assert len(_errors(res.report)) == 2
    assert all("silkroute_note" not in v for v in _errors(res.report))
    assert res.graphic_shorts["shorts"] == 0 and res.graphic_shorts["already_reported"] == 1
    assert res.chain_shorts["shorts"] == 0


@needs_cli
@pytest.mark.parametrize("rot, side, hit", [(90, "N", True), (90, "E", False),
                                            (270, "S", True), (270, "N", False)])
def test_kicad_places_a_rotated_flipped_footprints_graphic_where_we_do(
        tmp_path, rot, side, hit):
    from kicad_mcp.drc import run_drc
    pcb = _project(tmp_path, f"r{rot}{side}", _flipped(rot, side))
    shorting = [v for v in _errors(_raw(tmp_path, pcb)) if v["type"] == "shorting_items"]
    assert [sorted(d.split(",")[0] for d in _descs(v)) for v in shorting] == (
        [["Polygon [A] of U1 on B.Cu", "Track [B] on B.Cu"]] if hit else [])
    res = run_drc(pcb, schematic_parity=False)
    assert res.graphic_shorts["shorts"] == 0
    assert res.graphic_shorts["already_reported"] == int(hit)


@needs_cli
def test_kicad_does_not_compare_two_graphics_of_one_footprint(tmp_path):
    from kicad_mcp.drc import run_drc
    pcb = _project(tmp_path, "same", _text(lambda b: [
        b.fp(10, 10, b.fp_poly(2, -1, 5, 1, n=1) + "\n" + b.fp_poly(4.9, -1, 8, 1, n=2))]))
    assert _errors(_raw(tmp_path, pcb)) == [], "kicad-cli now reports this by itself"
    res = run_drc(pcb, schematic_parity=False)
    assert [_descs(v) for v in _errors(res.report)] == [
        ["Polygon [A] of U1 on F.Cu", "Polygon [B] of U1 on F.Cu"]]


@needs_cli
def test_kicad_is_silent_on_two_overlapping_net_ties_and_run_drc_reports_them(tmp_path):
    from kicad_mcp.drc import run_drc
    pcb = _project(tmp_path, "ties", _text(lambda b: [
        b.fp(10, 10, b.smd(1, 2, 0, 1, 1, "1") + "\n" + b.smd(1, 4, 0, 1, 1, "2") + "\n"
             + b.fp_poly(2, -0.2, 9, 0.2), extra=TIE),
        b.fp(20, 10, b.smd(2, 2, 0, 1, 1, "1") + "\n" + b.smd(2, 4, 0, 1, 1, "2") + "\n"
             + b.fp_poly(-1.5, -0.2, 4, 0.2), ref="U2", extra=TIE)]))
    assert _errors(_raw(tmp_path, pcb)) == [], "kicad-cli now reports this by itself"
    res = run_drc(pcb, schematic_parity=False)
    assert [v["type"] for v in _errors(res.report)] == ["shorting_items"]
    assert res.chain_shorts["shorts"] == 1


@needs_cli
@pytest.mark.parametrize("case", ["track", "two_nets", "in_gr_poly", "footprint_text"])
def test_kicad_reports_copper_text_itself(tmp_path, case):
    """Why copper text is left to KiCad: it cannot carry a net (a netted ``gr_text``
    does not load), it is not re-netted, and every netted item it meets is a
    ``shorting_items`` of KiCad's own — with no pad on the board."""
    from kicad_mcp.drc import run_drc

    def make(b: B):
        if case == "track":                     # down the middle of the H's bar
            return [b.text("H", 10, 10), b.seg(2, 10, 6, 10, 14)]
        if case == "two_nets":                  # one track into each leg
            return [b.text("H", 10, 10), b.seg(1, 4, 9, 9.5, 9), b.seg(2, 10.5, 9, 16, 9)]
        if case == "in_gr_poly":
            return [b.text("H", 10, 10), b.poly(2, 4, 4, 16, 16)]
        text = (f'\t\t(fp_text user "H" (at 0 0 0) (layer "F.Cu") (uuid "{b.uu()}") '
                "(effects (font (size 4 4) (thickness 0.6))))")
        return [b.fp(10, 10, text), b.seg(2, 10, 6, 10, 14)]
    pcb = _project(tmp_path, case, _text(make))
    raw = _errors(_raw(tmp_path, pcb))
    assert [v["type"] for v in raw] == ["shorting_items"] * (2 if case == "two_nets" else 1)
    assert all("text" in " ".join(_descs(v)).lower() for v in raw)
    res = run_drc(pcb, schematic_parity=False)
    assert len(_errors(res.report)) == len(raw)
    assert all("silkroute_note" not in v for v in _errors(res.report))
