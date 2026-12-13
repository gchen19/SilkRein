"""SR-3400 — a track / via short that ``kicad-cli pcb drc`` cannot see.

kicad-cli 10.0.0 takes the net of every track and via from the pads of the
copper cluster it is joined to. A track or via whose cluster holds no pad of its
own net is given the net of what it touches before the rule checks run, so a
pad-less track crossing another net's track, running through another net's pad,
or a via dropped on either, passes with at most a ``track_dangling`` warning.
SR-3375 covered the pairs with a copper graphic in them; these have none.

Held here:

* :mod:`silkroute.core.drc_track_shorts` finds every such contact from the
  file's own nets, on the top, bottom and inner layers, naming the two items,
  the nets, the layer and the place;
* ``run_drc`` merges what KiCad did not report into its report as
  ``shorting_items`` errors and does not double a contact KiCad already names
  (the same board with a pad on each net);
* KiCad's own silence, so a release that reports these is noticed;
* the tracked boards: every declared-net contact on them is named (KiCad reports
  both itself now that ``run_drc`` passes ``--all-track-errors``, SR-3423).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import warnings
from pathlib import Path

import numpy as np
import pytest
from silkroute.core import drc_graphic_shorts as gs
from silkroute.core import drc_track_shorts as ts
from silkroute.core import sexpr

REPO = Path(__file__).resolve().parent.parent.parent
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
NAMES = {0: "", 1: "A", 2: "B", 3: "C"}


# -- a minimal four-layer board ---------------------------------------------------
class B:
    """Builds the items of a probe board; uuids count up from 1 in call order."""

    def __init__(self):
        self.n = 0

    def uu(self) -> str:
        self.n += 1
        return f"00000000-0000-0000-0000-{self.n:012d}"

    def seg(self, n, x0, y0, x1, y1, w=0.5, layer="F.Cu"):
        return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {w}) (layer "{layer}") '
                f'(net {n}) (uuid "{self.uu()}"))')

    def arc(self, n, x0, y0, xm, ym, x1, y1, w=0.5, layer="F.Cu"):
        return (f'\t(arc (start {x0} {y0}) (mid {xm} {ym}) (end {x1} {y1}) (width {w}) '
                f'(layer "{layer}") (net {n}) (uuid "{self.uu()}"))')

    def via(self, n, x, y, size=0.8, drill=0.4, span=("F.Cu", "B.Cu"), extra=""):
        kind = "" if span == ("F.Cu", "B.Cu") else "blind "
        return (f'\t(via {kind}(at {x} {y}) (size {size}) (drill {drill}) '
                f'(layers "{span[0]}" "{span[1]}") {extra}(net {n}) (uuid "{self.uu()}"))')

    def fp(self, x, y, body, ref="U1", layer="F.Cu", extra="", rot=0):
        return (f'\t(footprint "probe:fp" (layer "{layer}") (uuid "{self.uu()}") '
                f'(at {x} {y} {rot})\n'
                f'\t\t(property "Reference" "{ref}" (at 0 -3 0) (layer "F.SilkS") '
                f'(uuid "{self.uu()}") (effects (font (size 1 1) (thickness 0.15))))\n'
                f'\t\t(attr smd){extra}\n{body}\n\t)')

    def smd(self, n, px, py, w, h, layer="F.Cu", num="1", shape="rect"):
        mask = layer.replace("Cu", "Mask")
        return (f'\t\t(pad "{num}" smd {shape} (at {px} {py}) (size {w} {h}) '
                f'(layers "{layer}" "{mask}") (net {n} "{NAMES[n]}") (uuid "{self.uu()}"))')

    def tht(self, n, px, py, d, drill, num="1"):
        return (f'\t\t(pad "{num}" thru_hole circle (at {px} {py}) (size {d} {d}) (drill {drill}) '
                f'(layers "*.Cu" "*.Mask") (net {n} "{NAMES[n]}") (uuid "{self.uu()}"))')

    def anchor(self, n, x, y, ref):
        """A small through-hole pad of net ``n``: a pad on every copper layer."""
        return self.fp(x, y, self.tht(n, 0, 0, 0.7, 0.3), ref=ref)

    def zone(self, n, x0, y0, x1, y1, layer="F.Cu"):
        pts = f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})"
        return (f'\t(zone (net {n}) (net_name "{NAMES[n]}") (layer "{layer}") (uuid "{self.uu()}") '
                f'(hatch edge 0.5)\n\t\t(connect_pads (clearance 0.2))\n\t\t(min_thickness 0.2) '
                f'(filled_areas_thickness no)\n\t\t(fill yes (thermal_gap 0.5) '
                f'(thermal_bridge_width 0.5))\n\t\t(polygon (pts {pts}))\n'
                f'\t\t(filled_polygon (layer "{layer}") (pts {pts}))\n\t)')

    def board(self, items) -> str:
        edges = [f'\t(gr_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid)) '
                 f'(layer "Edge.Cuts") (uuid "{self.uu()}"))'
                 for a, b, c, d in ((0, 0, 40, 0), (40, 0, 40, 30), (40, 30, 0, 30), (0, 30, 0, 0))]
        return "\n".join([
            "(kicad_pcb", "\t(version 20241229)", '\t(generator "probe_3400")',
            "\t(general (thickness 1.6))", '\t(paper "A4")', "\t(layers",
            '\t\t(0 "F.Cu" signal)', '\t\t(4 "In1.Cu" signal)', '\t\t(6 "In2.Cu" signal)',
            '\t\t(2 "B.Cu" signal)', '\t\t(5 "F.SilkS" user)', '\t\t(1 "F.Mask" user)',
            '\t\t(3 "B.Mask" user)', '\t\t(25 "Edge.Cuts" user)', "\t)",
            '\t(net 0 "")', '\t(net 1 "A")', '\t(net 2 "B")', '\t(net 3 "C")',
            *items, *edges, ")"]) + "\n"


Pair = tuple[str, str, list[str], str, tuple[float, float]]


def _pairs() -> dict[str, Pair]:
    """``{name: (bare board, anchored board, the two items, layer, place)}`` — every
    pair kicad-cli 10.0.0 passes with no error while the net-A item has no pad of
    net A in its copper, and reports once each net has one. The net-A item is
    written first (uuid …0001)."""
    out: dict[str, Pair] = {}

    def add(name, make, anchors, items, layer, at):
        b = B()
        bare = b.board(make(b))
        b = B()
        out[name] = (bare, b.board(make(b) + anchors(b)), items, layer, at)

    def far_a(b, x, y):          # net A reaches its pad on a layer the pair is not on
        return [b.seg(1, x, y, 30, 20, 0.3, layer="In2.Cu"), b.anchor(1, 30, 20, "JA")]

    for layer in ("F.Cu", "B.Cu", "In1.Cu"):
        t = layer.split(".")[0]
        trk = [f"Track [A] on {layer}", f"Track [B] on {layer}"]
        via_trk = ["Via [A] on F.Cu - B.Cu", f"Track [B] on {layer}"]
        add(f"{t}_track_x_track",
            lambda b, L=layer: [b.seg(1, 5, 6, 15, 6, layer=L), b.seg(2, 10, 2, 10, 10, layer=L)],
            lambda b: [b.anchor(1, 5, 6, "JA"), b.anchor(2, 10, 2, "JB")], trk, layer, (10.0, 6.0))
        add(f"{t}_track_parallel_overlap",
            lambda b, L=layer: [b.seg(1, 5, 6, 15, 6, layer=L), b.seg(2, 8, 6.3, 22, 6.3, layer=L)],
            lambda b: [b.anchor(1, 5, 6, "JA"), b.anchor(2, 22, 6.3, "JB")], trk, layer,
            (15.0, 6.3))
        add(f"{t}_track_end_on_track",
            lambda b, L=layer: [b.seg(1, 5, 6, 15, 6, layer=L), b.seg(2, 10, 6, 10, 12, layer=L)],
            lambda b: [b.anchor(1, 5, 6, "JA"), b.anchor(2, 10, 12, "JB")], trk, layer,
            (10.0, 6.0))
        add(f"{t}_arc_x_track",
            lambda b, L=layer: [b.arc(1, 5, 6, 10, 4, 15, 6, layer=L),
                                b.seg(2, 10, 2, 10, 10, layer=L)],
            lambda b: [b.anchor(1, 5, 6, "JA"), b.anchor(2, 10, 10, "JB")], trk, layer, None)
        add(f"{t}_via_on_track",
            lambda b, L=layer: [b.via(1, 10, 6), b.seg(2, 5, 6, 15, 6, layer=L)],
            lambda b: [*far_a(b, 10, 6), b.anchor(2, 5, 6, "JB")], via_trk, layer, (10.0, 6.0))
        add(f"{t}_via_edge_on_track",
            lambda b, L=layer: [b.via(1, 10, 6.5), b.seg(2, 5, 6, 15, 6, layer=L)],
            lambda b: [*far_a(b, 10, 6.5), b.anchor(2, 5, 6, "JB")], via_trk, layer, (10.0, 6.0))
        tht = [f"Track [A] on {layer}", f"Pad 1 [B] of U1 on {layer}"]
        add(f"{t}_track_through_tht_pad",
            lambda b, L=layer: [b.seg(1, 5, 10, 15, 10, layer=L),
                                b.fp(10, 10, b.tht(2, 0, 0, 2, 1))],
            lambda b: [b.anchor(1, 5, 10, "JA")], tht, layer, (10.0, 10.0))
        add(f"{t}_track_grazes_tht_pad",
            lambda b, L=layer: [b.seg(1, 5, 10.9, 15, 10.9, layer=L),
                                b.fp(10, 10, b.tht(2, 0, 0, 2, 1))],
            lambda b: [b.anchor(1, 5, 10.9, "JA")], tht, layer, (10.0, 10.9))
        if layer == "In1.Cu":
            continue

        def pad(b, L=layer):
            return b.fp(10, 10, b.smd(2, 0, 0, 4, 2, layer=L), layer=L)
        smd = [f"Track [A] on {layer}", f"Pad 1 [B] of U1 on {layer}"]
        add(f"{t}_track_through_smd_pad",
            lambda b, L=layer: [b.seg(1, 5, 10, 15, 10, layer=L), pad(b)],
            lambda b: [b.anchor(1, 5, 10, "JA")], smd, layer, None)
        add(f"{t}_track_ends_in_smd_pad",
            lambda b, L=layer: [b.seg(1, 5, 10, 10, 10, layer=L), pad(b)],
            lambda b: [b.anchor(1, 5, 10, "JA")], smd, layer, None)
        add(f"{t}_track_grazes_smd_pad",
            lambda b, L=layer: [b.seg(1, 5, 11.1, 15, 11.1, layer=L), pad(b)],
            lambda b: [b.anchor(1, 5, 11.1, "JA")], smd, layer, None)
        add(f"{t}_via_in_smd_pad",
            lambda b: [b.via(1, 10, 10), pad(b)],
            lambda b: far_a(b, 10, 10),
            ["Via [A] on F.Cu - B.Cu", f"Pad 1 [B] of U1 on {layer}"], layer, None)
    add("blind_via_on_inner_track",
        lambda b: [b.via(1, 10, 6, span=("F.Cu", "In1.Cu")), b.seg(2, 5, 6, 15, 6, layer="In1.Cu")],
        lambda b: [b.seg(1, 10, 6, 30, 20, 0.3), b.anchor(1, 30, 20, "JA"),
                   b.anchor(2, 5, 6, "JB")],
        ["Via [A] on F.Cu - In1.Cu", "Track [B] on In1.Cu"], "In1.Cu", (10.0, 6.0))
    add("via_in_tht_pad_annulus",
        lambda b: [b.via(1, 10.9, 10, 0.6, 0.3), b.fp(10, 10, b.tht(2, 0, 0, 2.6, 0.8))],
        lambda b: [b.seg(1, 10.9, 10, 30, 10, 0.3), b.anchor(1, 30, 10, "JA")],
        ["Via [A] on F.Cu - B.Cu", "Pad 1 [B] of U1 on F.Cu"], "F.Cu", None)
    return out


PAIRS = _pairs()


def _find(tmp_path: Path, text: str, name: str = "b") -> dict:
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(text)
    return ts.find_track_shorts(p)


# -- the check itself (no kicad-cli) ----------------------------------------------
@pytest.mark.parametrize("name", sorted(PAIRS))
def test_every_silent_pair_is_reported_with_items_nets_layer_and_place(tmp_path, name):
    bare, _anchored, items, layer, at = PAIRS[name]
    res = _find(tmp_path, bare)
    assert res["checked"] is True
    assert len(res["violations"]) == 1, res
    v = res["violations"][0]
    assert v["type"] == "shorting_items" and v["severity"] == "error"
    assert v["description"] == "Items shorting two nets (nets A and B)"
    assert [i["description"] for i in v["items"]] == items
    assert v["items"][0]["uuid"] == "00000000-0000-0000-0000-000000000001"
    assert all(i["uuid"] for i in v["items"])
    short = v["silkroute_short"]
    assert short["layer"] == layer and short["nets"] == ["A", "B"]
    if at is not None:
        assert short["at"]["x"] == pytest.approx(at[0], rel=1e-12, abs=1e-12)
        assert short["at"]["y"] == pytest.approx(at[1], rel=1e-12, abs=1e-12)
    assert v["silkroute_note"] == ts.NOTE


@pytest.mark.parametrize("gap_mm, shorts", [(0.0, 1), (-1e-6, 1), (1e-6, 0), (0.001, 0), (1.0, 0)])
def test_contact_is_zero_gap_or_overlap_and_one_nanometre_is_not(tmp_path, gap_mm, shorts):
    """Two 0.5 mm tracks side by side. KiCad reports a 1 nm gap as ``clearance`` and a
    flush pair as ``shorting_items`` itself (flush copper is not *connected*, so it is
    not re-netted); the geometry is a contact from 0 down."""
    b = B()
    y = round(6.5 + gap_mm, 6)
    res = _find(tmp_path, b.board([b.seg(1, 5, 6, 15, 6), b.seg(2, 5, y, 15, y)]))
    assert len(res["violations"]) == shorts


def test_same_net_copper_may_touch(tmp_path):
    b = B()
    res = _find(tmp_path, b.board([b.seg(1, 5, 6, 15, 6), b.seg(1, 10, 2, 10, 10), b.via(1, 10, 6),
                                   b.fp(15, 6, b.smd(1, 0, 0, 1, 1))]))
    assert (res["tracks"], res["vias"], res["pads"]) == (2, 1, 1)
    assert res["candidates"] == 0 and res["violations"] == []


def test_contact_needs_a_shared_layer(tmp_path):
    """Crossing on different layers; and a blind via that stops above the track."""
    b = B()
    res = _find(tmp_path, b.board([
        b.seg(1, 5, 6, 15, 6), b.seg(2, 10, 2, 10, 10, layer="B.Cu"),
        b.via(1, 20, 6, span=("F.Cu", "In1.Cu")), b.seg(2, 18, 6, 22, 6, layer="In2.Cu")]))
    assert res["tracks"] == 3 and res["violations"] == []


def test_a_pair_that_meets_on_several_layers_is_one_short(tmp_path):
    """A via in a through-hole pad touches it on all four layers."""
    b = B()
    res = _find(tmp_path, b.board([b.via(1, 10.9, 10, 0.6, 0.3),
                                   b.fp(10, 10, b.tht(2, 0, 0, 2.6, 0.8))]))
    assert len(res["violations"]) == 1
    assert res["violations"][0]["silkroute_short"]["layer"] == "F.Cu"


def test_one_track_over_two_tracks_is_two_shorts(tmp_path):
    b = B()
    res = _find(tmp_path, b.board([b.seg(1, 5, 6, 25, 6), b.seg(2, 10, 2, 10, 10),
                                   b.seg(2, 20, 2, 20, 10)]))
    assert [v["silkroute_short"]["at"] for v in res["violations"]] == [
        {"x": 10.0, "y": 6.0}, {"x": 20.0, "y": 6.0}]


def test_pad_against_pad_is_left_to_kicad(tmp_path):
    """Both nets have a pad there, so KiCad reports it: not this check's pair."""
    b = B()
    res = _find(tmp_path, b.board([b.seg(1, 20, 20, 25, 20),
                                   b.fp(10, 10, b.smd(1, 0, 0, 2, 2), ref="U1"),
                                   b.fp(11, 10, b.smd(2, 0, 0, 2, 2), ref="U2")]))
    assert res["pads"] == 2 and res["violations"] == []


def test_a_no_net_track_is_a_short_only_when_it_joins_two_nets(tmp_path):
    """KiCad: silent bare, ``tracks_crossing`` against each net once anchored."""
    b = B()
    one = _find(tmp_path, b.board([b.seg(1, 5, 6, 15, 6), b.seg(0, 10, 6, 10, 12),
                                   b.fp(10, 12, b.smd(0, 0, 0, 1, 1))]), "one")
    assert one["candidates"] == 1 and one["violations"] == []
    b = B()
    two = _find(tmp_path, b.board([b.seg(1, 5, 6, 15, 6), b.seg(2, 5, 12, 15, 12),
                                   b.seg(0, 10, 6, 10, 12)]), "two")
    assert len(two["violations"]) == 1
    v = two["violations"][0]
    assert [i["description"] for i in v["items"]] == [
        "Track [<no net>] on F.Cu", "Track [A] on F.Cu", "Track [B] on F.Cu"]
    assert v["silkroute_short"]["nets"] == ["A", "B"]


def test_net_tie_pads_tie_their_nets(tmp_path):
    """KiCad's own marker: the pads of one ``net_tie_pad_groups`` group may be joined
    by copper, so a track of one tied net ending in the pad of the other is no short."""
    def text(extra):
        b = B()
        pads = b.smd(1, -3, 0, 1, 1, num="1") + "\n" + b.smd(2, 3, 0, 1, 1, num="2")
        return b.board([b.seg(1, 7, 10, 13, 10), b.fp(10, 10, pads, extra=extra)])
    plain = _find(tmp_path, text(""), "plain")
    assert [i["description"] for i in plain["violations"][0]["items"]] == [
        "Track [A] on F.Cu", "Pad 2 [B] of U1 on F.Cu"]
    tied = _find(tmp_path, text('\n\t\t(net_tie_pad_groups "1, 2")'), "tied")
    assert tied["violations"] == [] and tied["tied_nets"] == [["A", "B"]]


def test_a_rotated_footprints_pad_is_placed_like_kicad_places_it(tmp_path):
    """Pad (at 3 0) in a footprint at 90 degrees sits at (x, y - 3): KiCad's y is down."""
    b = B()
    hit = _find(tmp_path, b.board([b.seg(1, 5, 7, 15, 7),
                                   b.fp(10, 10, b.smd(2, 3, 0, 1, 1), rot=90)]), "hit")
    assert len(hit["violations"]) == 1
    b = B()
    miss = _find(tmp_path, b.board([b.seg(1, 5, 7, 15, 7),
                                    b.fp(10, 10, b.smd(2, 3, 0, 1, 1), rot=270)]), "miss")
    assert miss["violations"] == []


def test_oval_roundrect_and_trapezoid_pads_use_their_own_outline(tmp_path):
    """A track clipping the bounding-box corner of a 2 x 1 pad: a rect pad is hit, a
    roundrect / oval pad's rounded corner is not; a trapezoid goes through the general
    polygon path."""
    def shorts(shape, extra=""):
        b = B()
        pad = b.smd(2, 0, 0, 2, 1, shape=shape).replace("(layers", f"{extra}(layers")
        # a 0.1 mm track at 45 degrees whose centre line cuts 0.035 mm inside the
        # box corner (11, 10.5); a 0.25 mm corner radius stands 0.018 mm clear of it
        return len(_find(tmp_path, b.board([
            b.seg(1, 10.45, 11.0, 11.45, 10.0, 0.1), b.fp(10, 10, pad)]), shape)["violations"])
    assert shorts("rect") == 1
    assert shorts("roundrect", "(roundrect_rratio 0.25) ") == 0
    assert shorts("oval") == 0
    assert shorts("trapezoid", "(rect_delta 0 0) ") == 1


def test_a_via_that_drops_unused_rings_is_checked_on_its_outer_layers_only(tmp_path):
    """With ``remove_unused_layers`` only the barrel is left on an inner layer the via
    does not connect on; which layers those are is KiCad's to decide, so a track
    beside the barrel there is not called a short — and the cut is counted."""
    def text(extra):
        b = B()
        return b.board([b.via(1, 10, 6, extra=extra), b.seg(2, 5, 6.5, 15, 6.5, layer="In1.Cu")])
    assert len(_find(tmp_path, text(""), "kept")["violations"]) == 1
    res = _find(tmp_path, text("(remove_unused_layers yes) (keep_end_layers yes) "), "cut")
    assert res["violations"] == [] and res["not_checked"] == {"unused_ring_inner_layers": 1}
    b = B()                                 # …while its outer layers are still checked
    res = _find(tmp_path, b.board([b.via(1, 10, 6, extra="(remove_unused_layers yes) "),
                                   b.seg(2, 5, 6.5, 15, 6.5, layer="B.Cu")]), "outer")
    assert len(res["violations"]) == 1


def test_a_board_with_no_track_or_via_is_not_parsed(tmp_path, monkeypatch):
    b = B()
    text = b.board([b.fp(10, 10, b.smd(1, 0, 0, 2, 2)), b.zone(2, 20, 5, 30, 15)])

    def boom(_text):
        pytest.fail("parsed a board that has no track or via")
    monkeypatch.setattr(sexpr, "loads", boom)
    res = _find(tmp_path, text)
    assert res == {"checked": True, "tracks": 0, "vias": 0, "pads": 0, "candidates": 0,
                   "violations": [], "not_checked": {}, "tied_nets": [],
                   "elapsed_s": res["elapsed_s"]}


def test_zone_blocks_are_cut_before_the_parse_and_nothing_else_is(tmp_path):
    """The stored fills are most of a poured board's bytes and neither check reads a
    zone. The cut must leave every other node exactly as the full parse has it."""
    b = B()
    text = b.board([b.seg(1, 5, 6, 15, 6), b.zone(2, 5, 5, 25, 15), b.seg(2, 10, 2, 10, 10),
                    b.zone(1, 5, 5, 25, 15, layer="B.Cu"), b.via(1, 30, 20)])
    cut = ts.without_zones(text)
    assert "(zone" not in cut and "filled_polygon" not in cut
    full = [n for n in sexpr.loads(text) if sexpr.tag_of(n) != "zone"]
    assert sexpr.loads(cut) == full and len(full) < len(sexpr.loads(text))
    # a block that does not balance on KiCad's own layout is left in
    odd = text.replace('(net_name "B")', '(net_name "B)")')
    assert ts.without_zones(odd).count("(zone") == 1
    assert ts.without_zones("(kicad_pcb (zone (net 1)))") == "(kicad_pcb (zone (net 1)))"
    solar = REPO / "solar_charger" / "solar_charger.kicad_pcb"
    if solar.is_file():
        text = solar.read_text()
        cut = ts.without_zones(text)
        assert len(cut) < 0.6 * len(text)
        assert sexpr.loads(cut) == [n for n in sexpr.loads(text) if sexpr.tag_of(n) != "zone"]


def test_the_vectorised_distances_agree_with_the_general_one():
    """Segment / segment and segment / rectangle are batched; ``core_distance`` (the
    SR-3375 pair test) is the reference. Points, crossings, shared ends, collinear
    overlaps and a segment inside the rectangle are all in the sample."""
    rng = np.random.default_rng(3400)
    n = 400
    a1, a2, b1, b2 = (np.round(rng.uniform(0, 4, (n, 2)), 1) for _ in range(4))
    a2[:40] = a1[:40]                         # points
    b1[40:80] = a1[40:80]                     # a shared end
    b1[80:120, 1] = b2[80:120, 1] = a1[80:120, 1] = a2[80:120, 1]      # collinear
    got = ts.seg_seg_distance(a1, a2, b1, b2)
    for k in range(n):
        want = gs.core_distance(np.array([a1[k], a2[k]]), np.array([b1[k], b2[k]]))[0]
        assert abs(got[k] - want) <= 1e-12, (k, got[k], want)
    assert (got == 0.0).sum() > 30 and (got > 0.0).sum() > 100
    centre, half = rng.uniform(1, 3, (n, 2)), rng.uniform(0.2, 1.2, (n, 2))
    turn = rng.uniform(0, np.pi, n)
    c, s = np.cos(turn), np.sin(turn)
    quad = np.empty((n, 4, 2))
    for k, (u, v) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
        du, dv = u * half[:, 0], v * half[:, 1]
        quad[:, k, 0] = centre[:, 0] + c * du - s * dv
        quad[:, k, 1] = centre[:, 1] + s * du + c * dv
    a1[:60] = centre[:60]                     # wholly inside: a short segment at the centre
    a2[:60] = centre[:60] + 0.01
    got = ts.seg_quad_distance(a1, a2, quad)
    for k in range(n):
        want = gs.core_distance(np.array([a1[k], a2[k]]), quad[k])[0]
        assert abs(got[k] - want) <= 1e-12, (k, got[k], want)
    assert (got[:60] == 0.0).all() and (got > 0.0).sum() > 50


#: The declared-net contacts the check finds on the tracked boards — each one read
#: off the board by hand. Empty since SR-3419: the one entry was the bq ground-truth
#: recipe board, whose 0.6 mm SW via on U1's 0.2 mm pad 16 (0.4 mm pitch) reached
#: pad 17 (PMID) and pad 15 (GND) at 0 mm; that set was regenerated with the fixed
#: emitter and ``test_wide_net_via_ring_3419`` holds the stored board to it. The
#: contact itself is rebuilt in a temp dir where a test needs it
#: (``JUNE_BQ_CONTACTS`` below).
TRACKED_CONTACTS: dict[str, list] = {}


def test_the_tracked_boards_hold_only_the_contacts_verified_by_hand():
    """Acceptance (SR-3400): every declared-net contact on a ``.kicad_pcb`` in the repo
    is a known, hand-verified one. A new one is either a real short in a fixture
    (file it) or a false positive (fix the check) — never something to add here
    unread."""
    try:
        listed = subprocess.run(["git", "ls-files", "*.kicad_pcb"], cwd=REPO, text=True,
                                capture_output=True, check=True, timeout=60).stdout.split("\n")
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"git ls-files unavailable: {exc}")
    boards = [REPO / f for f in listed if f and (REPO / f).is_file()]
    assert len(boards) > 100
    routed, found = 0, {}
    for pcb in boards:
        res = ts.find_track_shorts(pcb)
        assert res["checked"] is True
        routed += bool(res["tracks"] + res["vias"])
        if res["violations"]:
            found[str(pcb.relative_to(REPO))] = [
                ([i["description"] for i in v["items"]], sorted(v["silkroute_short"]["nets"]))
                for v in res["violations"]]
    assert routed >= 100
    assert found == TRACKED_CONTACTS


# -- through run_drc --------------------------------------------------------------
def _project(tmp_path: Path, name: str, text: str) -> Path:
    from kicad_mcp.project_file import ensure_project_file
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(text)
    assert ensure_project_file(p, fab_profile=None)["ok"]
    return p


def _errors(report: dict) -> list[dict]:
    return [v for v in report["violations"] if v["severity"] == "error"]


#: The pairs run through real DRC: each kind of pair on the top layer, and the
#: bottom and an inner layer for a track pair, a via and a pad.
DRC_PAIRS = ["F_track_x_track", "F_track_parallel_overlap", "F_track_end_on_track",
             "F_arc_x_track", "F_track_through_smd_pad", "F_track_ends_in_smd_pad",
             "F_via_in_smd_pad", "F_via_on_track", "F_track_grazes_tht_pad",
             "B_track_x_track", "B_via_in_smd_pad", "B_track_through_smd_pad",
             "In1_track_x_track", "In1_via_on_track", "In1_track_through_tht_pad",
             "blind_via_on_inner_track"]

#: What kicad-cli 10.0.0 reports for the same pair once each net has a pad: the
#: copper-collision errors (``solder_mask_bridge`` / ``hole_clearance`` ride along).
ANCHORED = {"F_track_x_track": ["tracks_crossing"], "F_track_parallel_overlap": ["shorting_items"],
            "F_track_end_on_track": ["tracks_crossing"], "F_arc_x_track": ["shorting_items"],
            "F_track_through_smd_pad": ["shorting_items"],
            "F_track_ends_in_smd_pad": ["shorting_items"], "F_via_in_smd_pad": ["clearance"],
            "F_via_on_track": ["shorting_items"], "F_track_grazes_tht_pad": ["shorting_items"],
            "B_track_x_track": ["tracks_crossing"], "B_via_in_smd_pad": ["clearance"],
            "B_track_through_smd_pad": ["shorting_items"],
            "In1_track_x_track": ["tracks_crossing"], "In1_via_on_track": ["shorting_items"],
            "In1_track_through_tht_pad": ["shorting_items"],
            "blind_via_on_inner_track": ["shorting_items"]}
_COLLISIONS = ("shorting_items", "clearance", "tracks_crossing")


@needs_cli
@pytest.mark.parametrize("name", DRC_PAIRS)
def test_kicad_itself_reports_nothing_for_the_pair(tmp_path, name):
    """The blind spot, pinned on the bare kicad-cli call (kicad-cli 10.0.0). If this
    fails a KiCad release reports the short: re-measure the SR-3400 matrix and retire
    the pairs it covers from ``drc_track_shorts``."""
    from kicad_mcp.cli import KiCadCli
    pcb = _project(tmp_path, name, PAIRS[name][0])
    for refill in (False, True):
        raw = KiCadCli()._drc_raw(pcb, report_path=tmp_path / f"raw{int(refill)}.json",
                                  schematic_parity=False, refill_zones=refill)
        assert raw.report is not None, raw.stderr
        assert [v["type"] for v in _errors(raw.report)] == [], (
            "kicad-cli now reports this pair by itself (SR-3400)")
        assert raw.report["unconnected_items"] == []


@needs_cli
@pytest.mark.parametrize("name", DRC_PAIRS)
@pytest.mark.parametrize("refill", [False, True], ids=["stored", "refilled"])
def test_run_drc_reports_the_short_kicad_misses(tmp_path, name, refill):
    from kicad_mcp.drc import run_drc
    bare, _anchored, items, layer, _at = PAIRS[name]
    pcb = _project(tmp_path, name, bare)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = run_drc(pcb, schematic_parity=False, refill_zones=refill)
    errors = _errors(res.report)
    assert [v["type"] for v in errors] == ["shorting_items"]
    assert [i["description"] for i in errors[0]["items"]] == items
    assert errors[0]["silkroute_note"] == ts.NOTE
    assert errors[0]["silkroute_short"]["layer"] == layer
    assert res.track_shorts["shorts"] == 1 and res.track_shorts["already_reported"] == 0
    assert res.graphic_shorts["shorts"] == 0
    assert res.to_dict()["track_shorts"]["checked"] is True
    # the report FILE carries it too: consumers that re-read the JSON see the error
    on_disk = json.loads(Path(res.artifacts[0]).read_text())
    assert [v["type"] for v in _errors(on_disk)] == ["shorting_items"]
    assert any("shorting_items" in str(w.message) and "SR-3400" not in str(w.message)
               for w in caught)


@needs_cli
@pytest.mark.parametrize("name", DRC_PAIRS)
def test_a_short_kicad_already_names_is_not_doubled(tmp_path, name):
    """With a pad on each net KiCad sees the same contact and names the same two
    items; the merged report holds KiCad's one entry and nothing of ours."""
    from kicad_mcp.drc import run_drc
    res = run_drc(_project(tmp_path, name, PAIRS[name][1]), schematic_parity=False)
    collisions = [v for v in _errors(res.report) if v["type"] in _COLLISIONS]
    assert [v["type"] for v in collisions] == ANCHORED[name]
    assert not any("silkroute_note" in v for v in res.report["violations"])
    assert res.track_shorts["shorts"] == 0 and res.track_shorts["already_reported"] == 1


@needs_cli
def test_a_clean_board_stays_clean_and_a_warnings_only_run_is_left_alone(tmp_path):
    from kicad_mcp.drc import run_drc
    b = B()
    clean = _project(tmp_path, "clean", b.board([
        b.seg(1, 5, 6, 15, 6), b.seg(2, 5, 7.5, 15, 7.5), b.via(1, 15, 6),
        b.seg(2, 10, 2, 10, 10, layer="B.Cu"), b.fp(20, 7.5, b.smd(2, 0, 0, 1, 1))]))
    res = run_drc(clean, schematic_parity=False)
    assert _errors(res.report) == []
    assert res.track_shorts["tracks"] == 3 and res.track_shorts["shorts"] == 0
    shorted = _project(tmp_path, "shorted", PAIRS["F_track_x_track"][0])
    res = run_drc(shorted, schematic_parity=False, severity="warning")
    assert res.track_shorts is None and _errors(res.report) == []


#: The June bq ground-truth board's contact (SR-3419), rebuilt for the two tests below
#: by ``with_june_via``: a 0.6 mm SW via on U1's 0.2 mm pad 16 at 0.4 mm pitch
#: reaches exactly to pad 17 (PMID) on one side and pad 15 (GND) on the other.
JUNE_BQ_CONTACTS = [
    (["Via [SW] on F.Cu - B.Cu", "Pad 17 [PMID] of U1 on F.Cu"], ["PMID", "SW"]),
    (["Via [SW] on F.Cu - B.Cu", "Pad 15 [GND] of U1 on F.Cu"], ["GND", "SW"]),
]


def test_the_june_bq_via_is_the_two_contacts_by_the_declared_nets(tmp_path):
    """The fixture is what it says: on the stored board nothing, with the via back
    exactly the two contacts the tracked board used to be listed for."""
    from tests.util.bq_reference_board import BOARD, with_june_via
    assert ts.find_track_shorts(BOARD)["violations"] == []
    res = ts.find_track_shorts(with_june_via(tmp_path / "bq.kicad_pcb"))
    found = [(sorted(i["description"] for i in v["items"]), sorted(v["silkroute_short"]["nets"]))
             for v in res["violations"]]
    assert sorted(found) == sorted((sorted(items), nets) for items, nets in JUNE_BQ_CONTACTS)


@needs_cli
def test_kicad_names_both_contacts_of_the_bq_via_and_run_drc_adds_none(tmp_path):
    """A board with a real declared-net contact (SR-3419). ``run_drc`` passes
    ``--all-track-errors`` (SR-3423), so KiCad names via × pad 17 AND via × pad 15 as
    ``shorting_items`` itself; each is there once and nothing of ours is added."""
    from kicad_mcp.drc import run_drc
    from tests.util.bq_reference_board import with_june_via
    pcb = with_june_via(tmp_path / "bq.kicad_pcb")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        res = run_drc(pcb, schematic_parity=False, report_path=tmp_path / "bq.drc.json")
    assert not any(v.get("silkroute_note") for v in res.report["violations"])
    shorts = [sorted(i["description"] for i in v["items"]) for v in _errors(res.report)
              if v["type"] == "shorting_items"]
    assert sorted(shorts) == sorted(sorted(c[0]) for c in JUNE_BQ_CONTACTS)
    assert res.track_shorts["shorts"] == 0 and res.track_shorts["already_reported"] == 2


@needs_cli
def test_a_bare_kicad_cli_names_one_side_of_the_bq_via(tmp_path):
    """The early exit the flag removes, pinned on kicad-cli 10.0.0: without
    ``--all-track-errors`` the via is left at its first short (pad 17) and the pad 15
    side shows as a ``hole_clearance`` only. If this fails KiCad reports every pair by
    default and ``DRC_COMPLETENESS_ARGS`` can be retired."""
    from tests.util.bq_reference_board import with_june_via
    work = tmp_path / "bq"
    work.mkdir()
    with_june_via(work / "bq.kicad_pcb")
    rep = work / "bare.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error",
                    "-o", str(rep), str(work / "bq.kicad_pcb")],
                   capture_output=True, text=True, timeout=300, check=False)
    shorts = [sorted(i["description"] for i in v["items"])
              for v in json.loads(rep.read_text())["violations"] if v["type"] == "shorting_items"]
    assert shorts == [sorted(JUNE_BQ_CONTACTS[0][0])]
