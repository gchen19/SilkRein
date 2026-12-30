"""#1054: the router brief — figures of a placed board that a router's design turns on.

Each board is a few lines of text with its answer worked out by hand. What the figures are
worth on real boards is measured in ``experiments/router_brief_1054``; the traps that
measurement found are held here: parts at 45 degrees, a gap exactly one track wide, nets a
small pour may join, and copper that is already on the board.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import math
from pathlib import Path

import numpy as np
import pytest
from silkrein.layout.authoring.pcb.router_brief import (
    SETS,
    access,
    cuts,
    export_router_brief,
    read_view,
    router_brief,
)

REPO = Path(__file__).resolve().parents[2]
HEAD = """(kicad_pcb (version 20241229) (generator "test") (general (thickness 1.6)) (paper "A4")
 (layers
  (0 "F.Cu" signal) {inner} (2 "B.Cu" signal) (5 "F.SilkS" user) (25 "Edge.Cuts" user))
 (setup (pad_to_mask_clearance 0))
"""
W, S = 0.2, 0.15                        # track width and clearance of every net here


def part(ref: str, at, pads, rot: float = 0) -> str:
    """``pads``: ``(number, net, x, y, w, h)`` in the footprint's frame."""
    body = "".join(
        f'  (pad "{n}" smd rect (at {x} {y} {rot}) (size {w} {h}) (layers "F.Cu" "F.Mask")'
        + (f' (net "{net}")' if net else "") + ")\n" for n, net, x, y, w, h in pads)
    return (f' (footprint "t:{ref}" (layer "F.Cu") (at {at[0]} {at[1]} {rot})\n'
            f'  (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS"))\n{body} )\n')


def pour(net: str, layer: str, box) -> str:
    x0, y0, x1, y1 = box
    return (f' (zone (net "{net}") (layer "{layer}") (hatch edge 0.5)'
            f' (connect_pads (clearance 0.2)) (min_thickness 0.25) (fill yes)'
            f' (polygon (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))))\n')


def write(tmp: Path, *items: str, size=(40, 30), inner="", classes=None, name="b",
          via=0.6) -> Path:
    w, h = size
    edge = (f' (gr_rect (start 0 0) (end {w} {h}) (stroke (width 0.1) (type solid)) (fill no)'
            f' (layer "Edge.Cuts"))\n')
    pcb = tmp / f"{name}.kicad_pcb"
    pcb.write_text(HEAD.format(inner=inner) + edge + "".join(items) + ")\n")
    row = {"name": "Default", "track_width": W, "clearance": S, "via_diameter": via,
           "via_drill": 0.3}
    project = {"board": {"design_settings": {"rules": {
        "min_clearance": 0.1, "min_track_width": 0.1, "min_via_diameter": 0.4,
        "min_through_hole_diameter": 0.2, "min_via_annular_width": 0.1,
        "min_hole_clearance": 0.2, "min_hole_to_hole": 0.25, "min_copper_edge_clearance": 0.3}}},
        "net_settings": {"classes": [row, *(classes or {}).get("classes", [])],
                         "meta": {"version": (classes or {}).get("version", 2)},
                         "netclass_assignments": (classes or {}).get("nets"),
                         "netclass_patterns": []}}
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(project))
    return pcb


def grid_part(gap: float, rot: float, at=(20, 15)) -> str:
    """5 x 5 lands, 0.4 square, ``gap`` apart: only the ring outside can always leave."""
    p = 0.4 + gap
    return part("U1", at, [(f"{r}{c}", f"N{r}{c}", (c - 2) * p, (r - 2) * p, 0.4, 0.4)
                           for r in range(5) for c in range(5)], rot)


def ends(at=(20, 27)) -> str:
    """A far pad for every net, so that each is a net to route."""
    return part("J1", at, [(f"{r}{c}", f"N{r}{c}", (r * 5 + c - 12) * 1.4, 0, 0.6, 0.6)
                           for r in range(5) for c in range(5)])


def exits(pcb: Path) -> dict[str, str]:
    v = read_view(pcb)
    found, pitch, _ = next(d for d in access.dense_parts(v) if d[0].ref == "U1")
    return {p.num: way for p, way in access.pad_exits(v, found, pitch)}


ONE_TRACK = W + 2 * S                   # the gap that holds exactly one track


@pytest.mark.parametrize("rot", [0, 30, 45, 90, 180])
def test_a_gap_of_exactly_one_track_is_a_way_out_at_any_angle(tmp_path, rot):
    got = exits(write(tmp_path, grid_part(ONE_TRACK, rot), ends()))
    assert set(got.values()) == {"surface"} and len(got) == 25


def test_all_four_sides_of_a_qfn_are_read_alike(tmp_path):
    """Pitch 0.4, lands 0.2 wide, track 0.2 and gap 0.2: every land can be left straight out,
    with nothing to spare. The upright sides lie 0.0125 off the lattice of the others, and
    lands 0.2 wide in front of the chip bar the way in."""
    rows = [(k - 3.5) * 0.4 for k in range(8)]
    pads = [(f"T{k}", f"N0{k}", x, -3.0, 0.2, 0.8) for k, x in enumerate(rows)]
    pads += [(f"L{k}", f"N1{k}", -3.0, y + 0.0125, 0.8, 0.2) for k, y in enumerate(rows)]
    far = part("J1", (20, 27), [(n, net, (i - 7.5) * 2, 0, 1, 1)
                                for i, (n, net, *_rest) in enumerate(pads)])
    pcb = write(tmp_path, part("U1", (20, 12), [*pads, ("E", "", 0, 0, 4.8, 4.8)]), far)
    v = read_view(pcb)
    v.project["rules"]["min_clearance"] = 0.2             # stricter than the class's 0.15
    chip, pitch, _ = next(d for d in access.dense_parts(v) if d[0].ref == "U1")
    assert pitch == pytest.approx(0.4)
    assert {way for _, way in access.pad_exits(v, chip, pitch)} == {"surface"}


@pytest.mark.parametrize(("via", "how"), [(0.6, "via_in_pad"), (1.2, "narrow")])
@pytest.mark.parametrize("rot", [0, 30, 45, 90])
def test_a_gap_one_hundredth_too_small_closes_the_inner_lands(tmp_path, rot, via, how):
    """The ring of 16 keeps its way out. The inner nine need a via, and the class via fits in
    the land when its radius and clearance end before the next land, 0.69 from the centre:
    0.3 + 0.15 does, 0.6 + 0.15 does not. Beside the land none fits."""
    got = exits(write(tmp_path, grid_part(ONE_TRACK - 0.01, rot), ends(), via=via))
    inner = {f"{r}{c}" for r in (1, 2, 3) for c in (1, 2, 3)}
    assert {n for n, how in got.items() if how == "surface"} == set(got) - inner
    assert {got[n] for n in inner} == {how}


def test_the_escape_set_counts_the_tracks_between_two_pads(tmp_path):
    row = router_brief(write(tmp_path, grid_part(ONE_TRACK, 45), ends()), "escape")["sets"][
        "escape"]["parts"][0]
    assert row["part"] == "U1" and row["tracks_between_two_pads"] == 1
    assert row["gap_between_pads"] == pytest.approx(ONE_TRACK, abs=0.001)


@pytest.mark.parametrize("rot", [0, 180])
def test_pads_on_a_tongue_the_connector_draws_are_on_the_board(tmp_path, rot):
    """The board is 40 x 30 with a gap in its lower side; the connector closes it with a
    tongue 10 wide and 5 deep, as a PCI Express card does."""
    side = 1 if rot == 0 else -1                          # the footprint may be drawn turned
    pads = [(str(k), f"N{k}", side * (k - 3.5), side * 2.5, 0.6, 3) for k in range(1, 7)]
    line = ('  (fp_line (start {} {}) (end {} {}) (stroke (width 0.1) (type solid))'
            ' (layer "Edge.Cuts"))\n')
    way = [(-5, 0), (-5, 5), (5, 5), (5, 0)]
    tongue = "".join(line.format(*(side * c for c in (*a, *b)))
                     for a, b in itertools.pairwise(way))
    card = part("U1", (20, 30), pads, rot)
    card = card.removesuffix(" )\n") + tongue + " )\n"
    far = part("J2", (20, 10), [(str(k), f"N{k}", (k - 3.5) * 3, 0, 1, 1) for k in range(1, 7)])
    pcb = write(tmp_path, card, far)
    edges = "".join(f' (gr_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid))'
                    f' (layer "Edge.Cuts"))\n' for a, b, c, d in
                    ((15, 30, 0, 30), (0, 30, 0, 0), (0, 0, 40, 0), (40, 0, 40, 30),
                     (40, 30, 25, 30)))
    whole = next(ln for ln in pcb.read_text().splitlines(keepends=True) if "gr_rect" in ln)
    pcb.write_text(pcb.read_text().replace(whole, edges))
    v = read_view(pcb)
    assert v.box == pytest.approx((0, 0, 40, 35)) and v.board_area == pytest.approx(1250)
    assert set(exits(pcb).values()) == {"surface"}


def pair_of(net: str, x0: float, x1: float, y: float, k: int, w: float = 1.0) -> str:
    return (part(f"R{k}", (x0, y), [("1", net, 0, 0, w, 1)])
            + part(f"R{k + 1}", (x1, y), [("1", net, 0, 0, w, 1)]))


def must_cross(pcb: Path) -> int:
    v = read_view(pcb)
    return next(c for c in cuts.cuts(v, 1) if c["line"].startswith("x"))["nets_that_must_cross"]


def test_a_cut_counts_only_nets_that_are_sure_to_cross(tmp_path):
    """The cut is x = 20. A: one pad each side. B: both left of it. C: a pad lies on the line,
    so its other pad may be reached from there. D: a small pour of its own may join it."""
    items = [pair_of("A", 5, 35, 5, 1), pair_of("B", 5, 15, 10, 3), pair_of("C", 19.8, 35, 15, 5),
             pair_of("D", 5, 35, 20, 7)]
    assert must_cross(write(tmp_path, *items)) == 2
    assert must_cross(write(tmp_path, *items, pour("D", "F.Cu", (4, 19, 36, 21)))) == 1


def test_layer_roles_say_what_they_rest_on(tmp_path):
    whole = (1, 1, 39, 29)
    pcb = write(tmp_path, pair_of("GND", 5, 35, 5, 1), pair_of("VCC", 5, 35, 10, 3),
                pair_of("SIG", 5, 35, 15, 5), pour("GND", "In1.Cu", whole),
                pour("VCC", "In2.Cu", whole), pour("GND", "B.Cu", whole),
                inner='(4 "In1.Cu" power) (6 "In2.Cu" signal)')
    got = router_brief(pcb, "planes")["sets"]["planes"]
    rows = {ly["layer"]: ly for ly in got["layers"]}
    assert rows["In1.Cu"]["called_a_plane_because"] == "declared_power"
    assert rows["In2.Cu"]["called_a_plane_because"] == "zone_coverage"
    assert rows["B.Cu"]["role"] == "signal, shared with a pour"
    assert got["signal_layers"] == ["F.Cu", "B.Cu"]
    need = {p["net"]: p["vias_or_tracks_needed"] for p in got["pours"]}
    assert need == {"GND": 2, "VCC": 2}             # surface pads on F.Cu, pours below
    assert list(read_view(pcb).signals) == ["SIG"]


def test_a_net_put_in_a_class_by_hand_keeps_that_class(tmp_path):
    wide = {"name": "Power", "track_width": 1.0, "clearance": 0.3, "via_diameter": 0.8,
            "via_drill": 0.4, "priority": 0}
    pcb = write(tmp_path, pair_of("A", 5, 35, 5, 1), pair_of("B", 5, 35, 15, 3),
                classes={"classes": [wide], "nets": {"B": ["Power"]}})
    got = {c["class"]: c for c in router_brief(pcb, "rules")["sets"]["rules"]["classes"]}
    assert got["Power"]["net_names"] == ["B"] and got["Power"]["track_width"] == 1.0
    assert got["Default"]["nets"] == 1


def test_tracks_and_vias_on_the_board_change_no_figure_but_the_inventory(tmp_path):
    items = [grid_part(ONE_TRACK, 0), ends()]
    bare = write(tmp_path, *items, name="bare")
    laid = write(tmp_path, *items,
                 f' (segment (start 5 5) (end 30 5) (width {W}) (layer "F.Cu") (net "N00"))\n',
                 ' (via (at 30 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "N00"))\n',
                 name="laid")
    a, b = (router_brief(p)["sets"] for p in (bare, laid))
    assert b["features"].pop("copper_already_on_the_board") == {
        "tracks": 1, "vias": 1, "graphics": 0}
    a["features"].pop("copper_already_on_the_board")
    assert a == b


def test_the_problem_file_has_the_board_as_numbers(tmp_path):
    pcb = write(tmp_path, part("U1", (10, 10), [("1", "A", 2, 0, 1.0, 0.5)], 90),
                part("U2", (30, 10), [("1", "A", 0, 0, 1, 1)]))
    out = export_router_brief(pcb, "nets", tmp_path / "out")
    got = json.loads(Path(out["files"]["problem"]).read_text())
    assert json.loads(Path(out["files"]["brief"]).read_text())["sets"] == out["sets"]
    pad = next(p for p in got["pads"] if p["ref"] == "U1")
    # KiCad turns counter-clockwise on screen: +x of the footprint points up, to smaller y
    assert pad["at"] == [10, 8] and pad["copper"]["angle"] == 90
    assert pad["copper"]["size"] == [1.0, 0.5] and pad["layers"] == ["F.Cu"]
    assert got["nets"][pad["net"]] == {"name": "A", "class": "Default", "role": "signal",
                                       "pads": 2, "track_width": W, "clearance": S,
                                       "keep": S, "via_keep": S,
                                       "via_diameter": 0.6, "via_drill": 0.3}
    (net, a, b, length), = got["connections"]
    assert (net, a, b) == (0, 0, 1) and got["pads"][1]["ref"] == "U2"
    assert length == pytest.approx(math.hypot(20, 2), abs=1e-3)


# --- the MCP seam -----------------------------------------------------------------

def _call(args):
    from silkrein.server import server
    return asyncio.run(server.mcp._tool_manager.call_tool("export_router_brief", args))


def test_mcp_seam_returns_the_sets_asked_for(tmp_path):
    pcb = write(tmp_path, grid_part(ONE_TRACK, 0), ends())
    assert list(_call({"pcb_path": str(pcb)})["sets"]) == list(SETS)
    res = _call({"pcb_path": str(pcb), "sets": ["order", "rules"]})
    assert res["ok"] and list(res["sets"]) == ["rules", "order"] and "files" not in res
    json.dumps(res)


def test_mcp_seam_says_why_it_cannot(tmp_path):
    res = _call({"pcb_path": str(tmp_path / "nope.kicad_pcb")})
    assert res["ok"] is False and res["reason"]
    pcb = write(tmp_path, pair_of("A", 5, 35, 5, 1))
    res = _call({"pcb_path": str(pcb), "sets": ["heat"]})
    assert res["ok"] is False and "heat" in res["reason"] and "escape" in res["reason"]


def problem_file(pcb: Path) -> dict:
    out = export_router_brief(pcb, "nets", pcb.parent / "out")
    return json.loads(Path(out["files"]["problem"]).read_text())


def two(net: str, a, b, size=0.6) -> str:
    """Net ``net`` from a land at ``a`` to a land at ``b``."""
    return (part(f"A{net}", a, [("1", net, 0, 0, size, size)])
            + part(f"B{net}", b, [("1", net, 0, 0, size, size)]))


def test_the_larger_of_two_clearances_holds_between_two_nets(tmp_path):
    """The outer ring asks for 0.2, so its gaps, made for 0.15, let no inner net by."""
    ring = [f"N{r}{c}" for r in range(5) for c in range(5) if {r, c} & {0, 4}]
    pcb = write(tmp_path, grid_part(ONE_TRACK, 0), ends(), classes={
        "classes": [{"name": "Wide", "clearance": 0.2}], "nets": {n: ["Wide"] for n in ring}})
    got = exits(pcb)
    assert {n for n, how in got.items() if how == "surface"} == {n[1:] for n in ring}


def test_lands_that_touch_are_one_piece_to_join(tmp_path):
    """A chip's ground land with a via land in it, and one pad elsewhere: one connection."""
    chip = part("U1", (10, 10), [("9", "GND", 0, 0, 3, 3), ("9", "GND", 0.5, 0.5, 0.6, 0.6)])
    pcb = write(tmp_path, chip, part("J1", (30, 10), [("1", "GND", 0, 0, 1, 1)]))
    v = read_view(pcb)
    assert len(v.pieces["GND"]) == 2 and len(v.nets["GND"]) == 3
    assert router_brief(pcb, "nets")["sets"]["nets"]["connections"] == 1


def test_lands_side_by_side_are_two_pieces(tmp_path):
    """Their boxes meet when the part is turned by 45 degrees; their copper does not."""
    pcb = write(tmp_path, part("U1", (20, 15), [("1", "A", 0, 0, 2, 0.3),
                                                ("2", "A", 0, 0.8, 2, 0.3)], 45))
    assert len(read_view(pcb).pieces["A"]) == 2


def test_a_pad_outside_the_outline_of_a_pour_is_not_under_it(tmp_path):
    pcb = write(tmp_path, two("GND", (5, 5), (35, 5)), pour("GND", "F.Cu", (1, 1, 30, 29)),
                pour("GND", "B.Cu", (1, 1, 39, 29)))
    row, = (p for p in router_brief(pcb, "planes")["sets"]["planes"]["pours"]
            if p["net"] == "GND")
    assert (row["pads"], row["pads_under_the_pour"]) == (2, 1)


def test_what_is_left_to_join_counts_every_pour(tmp_path):
    """Four ground pads on top and a plane on the back. A small pour on top joins two of them,
    so three ways down are needed, not four; KiCad agreed on eight boards to within 7 %. The
    same pour on a net without a plane leaves that net one connection."""
    ground = part("U1", (0, 0), [(str(x), "GND", x, 5, 1, 1) for x in (5, 10, 20, 30)])
    supply = part("U2", (0, 0), [(str(x), "VIN", x, 15, 1, 1) for x in (5, 10, 20)])
    pcb = write(tmp_path, ground, supply, pour("GND", "B.Cu", (1, 1, 39, 29)),
                pour("GND", "F.Cu", (4, 4, 12, 6)), pour("VIN", "F.Cu", (4, 14, 12, 16)))
    got = router_brief(pcb, "planes")["sets"]["planes"]
    row, = got["pours"]
    assert (row["net"], row["pads_under_the_pour"], row["vias_or_tracks_needed"]) == ("GND", 0, 3)
    assert got["local_pours"] == [{"net": "VIN", "pours": 1, "pads": 3, "connections_left": 1}]


@pytest.mark.parametrize("what", ["slot", "rule area"])
def test_a_cut_counts_no_track_through_a_slot_or_a_rule_area(tmp_path, what):
    box = "(start 19 5) (end 21 25)"
    slot = (f' (gr_rect {box} (stroke (width 0.1) (type solid)) (fill no)'
            f' (layer "Edge.Cuts"))\n')
    area = (' (zone (net 0) (layers "F.Cu" "B.Cu") (hatch edge 0.5) (keepout (tracks not_allowed)'
            ' (vias not_allowed) (pads allowed) (copperpour allowed) (footprints allowed))'
            ' (polygon (pts (xy 19 5) (xy 21 5) (xy 21 25) (xy 19 25))))\n')
    nets = two("A", (5, 15), (35, 15))
    v, w = (read_view(write(tmp_path, nets, *x, name=n))
            for n, x in (("open", ()), ("shut", (slot if what == "slot" else area,))))
    a, b = (next(c for c in cuts.cuts(q, 1) if c["line"] == "x=20.0")["tracks_that_fit"]
            for q in (v, w))
    assert b < 0.4 * a


def test_a_rule_area_that_frames_the_board_leaves_its_middle_free(tmp_path):
    """KiCad writes the hole of an area as a second polygon. Read without it, a frame along
    the board edge bars every track: 120 balls of one real board read as walled in."""
    corners = [((0, 0), (40, 0), (40, 30), (0, 30)), ((1, 1), (39, 1), (39, 29), (1, 29))]
    polys = "".join("(polygon (pts " + " ".join(f"(xy {x} {y})" for x, y in c) + "))"
                    for c in corners)
    frame = (' (zone (net 0) (layers "F.Cu" "B.Cu") (hatch edge 0.5) (keepout (tracks not_allowed)'
             ' (vias not_allowed) (pads allowed) (copperpour allowed) (footprints allowed))'
             f' {polys})\n')
    got = exits(write(tmp_path, grid_part(ONE_TRACK, 0), ends(), frame))
    assert set(got.values()) == {"surface"}


def _wall(x0: float, x1: float, layers='"F.Cu" "B.Cu"') -> str:
    """A rule area that bars tracks from edge to edge of the board."""
    return (f' (zone (net 0) (layers {layers}) (hatch edge 0.5) (keepout (tracks not_allowed)'
            ' (vias not_allowed) (pads allowed) (copperpour allowed) (footprints allowed))'
            f' (polygon (pts (xy {x0} -1) (xy {x1} -1) (xy {x1} 31) (xy {x0} 31))))\n')


def test_a_cut_without_any_room_is_the_fullest_and_cannot_hold(tmp_path):
    """No room at all read as "exactly full" (1.0), so the worst cut was in no list."""
    nets = two("A", (5, 10), (35, 10)) + two("B", (5, 20), (15, 20))
    full = cuts.congestion_set(read_view(write(tmp_path, nets, _wall(19, 21))))
    assert sorted(full["cuts_that_cannot_hold"]) == ["x=19.17", "x=20.83"]
    for row in full["fullest_cuts"][:2]:
        assert row["line"] in full["cuts_that_cannot_hold"]
        assert (row["nets_that_must_cross"], row["tracks_that_fit"]) == (1, 0)
        assert row["fill"] is row["least_fill"] is None
    json.dumps(full, allow_nan=False)
    # nothing has to cross: no room there is no trouble
    v = read_view(write(tmp_path, two("B", (5, 20), (15, 20)), _wall(19, 21)))
    assert cuts.congestion_set(v)["cuts_that_cannot_hold"] == []
    calm, = (c for c in cuts.cuts(v) if c["line"] == "x=19.17")
    assert (calm["tracks_that_fit"], calm["fill"], calm["least_fill"]) == (0, 0.0, 0.0)
    # one layer is left open
    half = cuts.congestion_set(read_view(write(tmp_path, nets, _wall(19, 21, '"F.Cu"'))))
    assert half["cuts_that_cannot_hold"] == []


def test_room_for_too_few_tracks_cannot_hold_and_room_for_all_can(tmp_path):
    """The wall leaves 0.7 at the lower edge, on two layers; the edge takes 0.3 of it."""
    def over(n):
        nets = "".join(two(f"N{k}", (5, 3 + 2 * k), (35, 3 + 2 * k)) for k in range(n))
        wall = _wall(19, 21).replace("31)", "29.3)")
        return cuts.congestion_set(read_view(write(tmp_path, nets, wall)))
    assert over(2)["cuts_that_cannot_hold"] == []
    tight = over(8)
    assert sorted(tight["cuts_that_cannot_hold"]) == ["x=19.17", "x=20.83"]
    assert all(c["least_fill"] > 1 for c in tight["fullest_cuts"][:2])


def test_a_board_without_a_project_says_so_everywhere(tmp_path):
    from silkrein.layout.authoring.pcb.router_brief.problem import problem
    pcb = write(tmp_path, chip(), far_ends())
    assert problem(read_view(pcb))["rules_from"] == "project"
    assert "warnings" not in router_brief(pcb, "nets")
    pcb.with_suffix(".kicad_pro").unlink()
    got = _call({"pcb_path": str(pcb), "sets": ["nets"], "out_dir": str(tmp_path / "out")})
    assert ".kicad_pro" in got["warnings"][0]
    told = json.loads(Path(got["files"]["problem"]).read_text())
    assert told["rules_from"].startswith("KiCad defaults") and "rules_from" in told["fields"]
    assert json.loads(Path(got["files"]["brief"]).read_text())["warnings"] == got["warnings"]


def test_a_turned_pad_blocks_a_cut_by_its_copper_not_its_box(tmp_path):
    """A 10 x 0.4 bar at 45 degrees covers 0.57 of the line through it, its box 7.4."""
    bar = part("U1", (20, 15), [("1", "A", 0, 0, 10, 0.4)], 45)
    v = read_view(write(tmp_path, bar, two("B", (5, 5), (35, 5))))
    (a, b), = cuts._on_pad(v, next(p for p in v.pads if p.ref == "U1"), 0, 20.0, 0.0)
    assert b - a == pytest.approx(0.4 * math.sqrt(2), abs=1e-3)


def test_nets_of_one_class_with_different_values_are_listed_apart(tmp_path):
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)), two("B", (5, 15), (30, 15)), classes={
        "classes": [{"name": "P", "priority": 1, "clearance": 0.3},
                    {"name": "Q", "priority": 2, "track_width": 0.5}],
        "nets": {"A": ["P"], "B": ["P", "Q"]}})
    rows = router_brief(pcb, "rules")["sets"]["rules"]["classes"]
    assert sorted(r["track_width"] for r in rows if r["class"] == "P") == [W, 0.5]


def test_a_class_below_the_board_minimum_is_raised_to_it(tmp_path):
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)), via=0.3)
    v = read_view(pcb)
    assert v.of("A")["via_diameter"] == pytest.approx(0.5)      # drill 0.3 and a ring of 0.1
    v = read_view(pcb)
    v.project["rules"]["min_via_diameter"] = 0.7
    assert v.of("A")["via_diameter"] == 0.7


def test_a_round_board_has_a_round_outline(tmp_path):
    pcb = write(tmp_path, two("A", (15, 15), (25, 15)))
    text = pcb.read_text()
    a, b = text.index(" (gr_rect"), text.index("\n", text.index(" (gr_rect"))
    pcb.write_text(text[:a] + ' (gr_circle (center 20 15) (end 30 15) (stroke (width 0.1)'
                   ' (type solid)) (fill no) (layer "Edge.Cuts"))' + text[b:])
    assert read_view(pcb).board_area == pytest.approx(math.pi * 100, rel=0.01)


def test_copper_without_a_net_is_in_the_problem_file(tmp_path):
    """KiCad 10 writes ``(net "")``, and a mechanical track or an antenna has no net at all."""
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)),
                ' (segment (start 5 20) (end 30 20) (width 0.3) (layer "F.Cu") (net ""))\n',
                ' (arc (start 5 10) (mid 10 15) (end 15 10) (width 0.3) (layer "B.Cu")'
                ' (net "A"))\n',
                ' (gr_poly (pts (xy 1 1) (xy 3 1) (xy 3 3)) (layer "F.Cu") (fill yes))\n')
    got = problem_file(pcb)
    tracks = got["existing"]["tracks"]
    assert [t[0] for t in tracks if t[1] == "F.Cu"] == [-1]
    chords = [t for t in tracks if t[1] == "B.Cu"]
    assert len(chords) > 4 and max(t[5] for t in chords) == pytest.approx(15, abs=0.05)
    assert len(got["existing"]["graphics"]) == 1


def test_the_problem_file_says_how_a_pour_fills_and_what_its_fields_are(tmp_path):
    zone = pour("A", "B.Cu", (1, 1, 39, 29)).replace(
        "(fill yes)", "(fill yes (thermal_gap 0.4) (thermal_bridge_width 0.6))")
    got = problem_file(write(tmp_path, two("A", (5, 5), (30, 5)), zone))
    row, = got["zones"]
    assert (row["min_thickness"], row["thermal_gap"], row["spoke_width"]) == (0.25, 0.4, 0.6)
    assert {"zones", "keepouts", "existing.tracks", "existing.vias"} <= set(got["fields"])
    assert all(key in got["fields"]["zones"] for key in row)


def test_the_mask_opening_of_a_pad_is_in_the_problem_file(tmp_path):
    """In the pilot it was only in the figures; a router that did not read them left 167
    solder-mask errors on one board. KiCad wants the margin, not margin plus mask web."""
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)))
    text = pcb.read_text().replace("(pad_to_mask_clearance 0)", "(pad_to_mask_clearance 0.2)")
    pcb.write_text(text.replace('(net "A")', '(solder_mask_margin 0.3) (net "A")', 1))
    assert [p["mask_margin"] for p in problem_file(pcb)["pads"]] == [0.3, 0.2]
    mask = router_brief(pcb, "rules")["sets"]["rules"]["mask"]
    assert mask["pads_by_margin"] == [{"margin": 0.2, "pads": 1}, {"margin": 0.3, "pads": 1}]
    assert mask["pads_that_need_more_than_clearance"] == 2


def thru(num: str, net: str, x, y, d, shape="circle", drill=0.3, more="") -> str:
    return (f'  (pad "{num}" thru_hole {shape} (at {x} {y}) (size {d} {d}) (drill {drill})'
            f' (layers "*.Cu" "*.Mask") (net "{net}"){more})\n')


def loose(*pads: str) -> str:
    return (' (footprint "t:J1" (layer "F.Cu") (at 10 10)\n'
            '  (property "Reference" "J1" (at 0 0) (layer "F.SilkS"))\n' + "".join(pads) + " )\n")


def test_a_second_larger_pad_at_one_place_is_kept(tmp_path):
    """praline's U40: a small land and a large one with the same number at the same place."""
    small = '  (pad "7" smd rect (at 0 0) (size 0.3 0.3) (layers "F.Cu") (net "A"))\n'
    large = '  (pad "7" smd rect (at 0 0) (size 1.2 1.1) (layers "F.Cu") (net "A"))\n'
    pcb = write(tmp_path, loose(small, small, large),
                part("R1", (30, 10), [("1", "A", 0, 0, 1, 1)]))
    got = problem_file(pcb)
    assert sorted(p["copper"]["size"] for p in got["pads"] if p["ref"] == "J1") == [
        [0.3, 0.3], [1.2, 1.1]]
    assert len(got["connections"]) == 1


@pytest.mark.parametrize("shape,x,y,joined", [
    ("circle", 0.45, 0.45, False), ("circle", 0.34, 0.34, True), ("rect", 0.45, 0.45, True),
    ("oval", 0.45, 0.45, False)])
def test_round_pads_touch_where_their_copper_does(tmp_path, shape, x, y, joined):
    """reworkctf: two circles whose boxes overlap were one piece, and their net was gone."""
    pads = (thru("1", "A", 0, 0, 0.5, shape), thru("2", "A", x, y, 0.5, shape))
    pcb = write(tmp_path, loose(*pads))
    assert len(problem_file(pcb)["connections"]) == (0 if joined else 1)


def test_a_custom_pad_touches_with_its_own_shape(tmp_path):
    """An L: its box holds the second pad, its copper does not."""
    ell = ('  (pad "1" smd custom (at 0 0) (size 0.2 0.2) (layers "F.Cu") (net "A")'
           ' (options (clearance outline) (anchor rect)) (primitives (gr_poly (pts (xy -0.1 -0.1)'
           ' (xy 3 -0.1) (xy 3 0.1) (xy 0.1 0.1) (xy 0.1 3) (xy -0.1 3)) (width 0) (fill yes))))\n')
    def dot(x, y):
        return f'  (pad "2" smd rect (at {x} {y}) (size 0.4 0.4) (layers "F.Cu") (net "A"))\n'
    count = [len(problem_file(write(tmp_path, loose(ell, dot(*at))))["connections"])
             for at in ((2, 2), (2, 0.2))]
    assert count == [1, 0]


def test_nets_listed_in_their_class_have_its_values_in_an_old_project(tmp_path):
    """ecp5-mini: a project of an older KiCad, read as all Default. From version 3 of the net
    settings on, KiCad no longer looks there."""
    power = {"name": "Power", "track_width": 0.4, "clearance": 0.2, "via_diameter": 0.8,
             "via_drill": 0.4, "nets": ["A"]}
    net, = problem_file(write(tmp_path, two("A", (5, 5), (30, 5)),
                              classes={"classes": [power]}))["nets"]
    assert (net["class"], net["track_width"], net["via_diameter"]) == ("Power", 0.4, 0.8)
    new, = problem_file(write(tmp_path, two("A", (5, 5), (30, 5)), name="new",
                              classes={"classes": [power], "version": 3}))["nets"]
    assert (new["class"], new["track_width"]) == ("Default", W)


def test_drawn_copper_is_solid_where_it_is_and_text_is_a_box(tmp_path):
    poly = ('(pts (xy 10 10) (xy 14 10) (xy 14 13)) (stroke (width 0.1) (type solid))'
            ' (fill {}) (layer "F.Cu")')
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)), f' (gr_poly {poly.format("yes")})\n',
                f' (gr_poly {poly.format("no")})\n',
                ' (gr_text "HELLO" (at 20 20) (layer "B.Cu") (effects (font (size 1 1)'
                ' (thickness 0.2))))\n')
    drawn = problem_file(pcb)["existing"]["graphics"]
    full, text, line = sorted(drawn, key=lambda g: (not g["solid"], g["layers"] != ["F.Cu"]))
    assert (full["solid"], full["width"], len(full["outline"])) == (True, 0.1, 3)
    assert (line["solid"], line["width"], len(line["outline"])) == (False, 0.1, 4)
    assert text["layers"] == ["B.Cu"] and text["solid"]
    xs = [p[0] for p in text["outline"]]
    assert min(xs) < 17.5 and max(xs) > 22.5


def test_a_pour_on_both_outer_layers_and_one_without_a_net(tmp_path):
    both = pour("A", "F.Cu", (1, 1, 39, 29)).replace('(layer "F.Cu")', '(layers "F&B.Cu")')
    none = pour("X", "B.Cu", (2, 20, 9, 28)).replace('(net "X") ', "")
    got = problem_file(write(tmp_path, two("A", (5, 5), (30, 5)), both, none))
    assert [(z["net"], z["layers"]) for z in got["zones"]] == [
        (0, ["F.Cu", "B.Cu"]), (-1, ["B.Cu"])]


def test_a_track_with_an_open_mask_has_its_layer(tmp_path):
    bare = (' (segment (start 5 20) (end 15 20) (width 0.3) (layers "B.Cu" "B.Mask")'
            ' (net "A"))\n')
    track, = problem_file(write(tmp_path, two("A", (5, 5), (30, 5)), bare))["existing"]["tracks"]
    assert track[1] == "B.Cu"


def test_a_pad_with_another_land_on_a_layer_says_so(tmp_path):
    stack = (' (padstack (mode front_inner_back) (layer "Inner" (shape circle) (size 0.6 0.6))'
             ' (layer "B.Cu" (shape rect) (size 1.2 2.4)))')
    pcb = write(tmp_path, loose(thru("1", "A", 0, 0, 1.0, more=stack), thru("2", "A", 9, 0, 1.0)),
                inner='(1 "In1.Cu" signal)')
    first, second = problem_file(pcb)["pads"]
    assert {ly: c["size"] for ly, c in first["copper_on"].items()} == {
        "In1.Cu": [0.6, 0.6], "B.Cu": [1.2, 2.4]}
    assert "copper_on" not in second


def chip(*more: str, rot: float = 0, wide: float = 0.4) -> str:
    """Six lands in a row, 1 mm apart; the third is net M. ``more`` is written into it."""
    body = part("U1", (20, 15), [(str(k), "M" if k == 2 else f"N{k}", k - 2, 0, wide, 0.4)
                                 for k in range(6)], rot)
    return body.replace(" )\n", "".join(more) + " )\n") if more else body


def far_ends() -> str:
    return part("J1", (20, 27), [(str(k), "M" if k == 2 else f"N{k}", (k - 2) * 3, 0, 1, 1)
                                 for k in range(6)])


def hole(x, y, w, h, kind="np_thru_hole") -> str:
    shape, drill = ("circle", f"{w}") if w == h else ("oval", f"oval {w} {h}")
    return (f'  (pad "" {kind} {shape} (at {x} {y}) (size {w} {h}) (drill {drill})'
            ' (layers "*.Cu" "*.Mask"))\n')


def test_a_slot_that_is_not_plated_is_board_edge(tmp_path):
    """A corridor 0.7 wide between two slots: a 0.2 track keeps 0.25 from each, more than the
    0.2 to a hole, less than the 0.3 to the edge. KiCad has two errors there."""
    def pcb(kind):
        return write(tmp_path, chip(hole(-0.75, 0, 0.8, 3), hole(0.75, 0, 0.8, 3),
                                    wide=0.2).replace('(at 1 0 0)', '(at 9 0 0)')
                     .replace('(at -1 0 0)', '(at -9 0 0)'), far_ends(), via=2.0)
    assert exits(pcb("np_thru_hole"))["2"] == "narrow"


def test_a_hole_without_copper_asks_for_the_hole_clearance_only(tmp_path):
    """Four 2 mm pegs, 0.7 apart, round a pad; the class asks 0.3, a hole 0.2. The straight
    track between two of them is 0.25 from each, and KiCad has no error."""
    pegs = [hole(x, y, 2, 2) for x in (-1.35, 1.35) for y in (-1.35, 1.35)]
    row = [(str(k), "M" if k == 2 else f"N{k}", 0 if k == 2 else 9 + k, 0, 0.3, 0.3)
           for k in range(6)]
    body = part("U1", (12, 15), row).replace(" )\n", "".join(pegs) + " )\n")
    own = {"name": "Wide", "clearance": 0.3, "nets": ["M"], "via_diameter": 2.0}
    pcb = write(tmp_path, body, far_ends(), classes={"classes": [own]})
    assert exits(pcb)["2"] == "surface"
    holes = [p for p in problem_file(pcb)["pads"] if p.get("plated") is False]
    assert len(holes) == 4 and all(p["layers"] == [] for p in holes)


def test_a_neighbour_at_another_angle_has_its_own_shape(tmp_path):
    """An upright pad beside a part at 45 degrees: every cell has its true distance to it, not
    the one to its box in the frame of the part, which reaches 0.29 further."""
    from silkrein.layout.authoring.pcb.router_brief.window import Window, turn
    wall = part("C1", (22, 13), [("1", "W", 0, 0, 1.4, 1.4)])
    v = read_view(write(tmp_path, chip(rot=45), wall, far_ends()))
    unit, pitch, _ = next(d for d in access.dense_parts(v) if d[0].ref == "U1")
    w = Window.around(v, unit, pitch)
    item, = [t for t in w.copper if t.key == "W"]
    (rows, cols), gap = w.gap(item)
    for i, j in itertools.product(range(0, gap.shape[0], 9), range(0, gap.shape[1], 9)):
        x, y = turn((w.xs[cols][j], w.ys[rows][i]), -w.deg)
        true = math.hypot(max(abs(x - 22) - 0.7, 0), max(abs(y - 13) - 0.7, 0))
        assert true > w.reach or gap[i, j] == pytest.approx(true, abs=1e-6)


def test_a_way_between_the_lines_of_the_raster_is_found(tmp_path):
    """0.012 to spare on each side of a track, off the lattice of the part."""
    room = W + 2 * S + 0.024
    wall = part("C1", (20, 13.2), [("1", "X", -2 - room / 2 + 0.0137, 0, 4, 0.8),
                                   ("2", "Y", 2 + room / 2 + 0.0137, 0, 4, 0.8)])
    back = part("C2", (20, 15.8), [("1", "X", 0, 0, 9, 0.6)])
    sides = part("C3", (20, 14.6), [("1", "X", -4.2, 0, 0.6, 3.6), ("2", "X", 4.2, 0, 0.6, 3.6)])
    pcb = write(tmp_path, chip(), wall, back, sides, far_ends(), via=2.5)
    assert exits(pcb)["2"] == "surface"


def test_a_via_that_drills_into_a_land_of_its_net_is_one_in_the_pad(tmp_path):
    """The land beside the pad is the only place for a via, but the hole would cut it."""
    ring = [("9", "X", 0, -0.9, 7, 0.4), ("9", "X", 0, 0.9, 7, 0.4)]
    ring += [("9", "X", -2.8, 0, 0.4, 2), ("9", "X", 3.4, 0, 0.4, 2)]
    lands = [(str(k), f"N{k}" if k else "M", 8 + k, 0, 0.3, 0.3) for k in range(6)]
    lands[0] = ("0", "M", -1.95, 0, 0.3, 0.3)
    big = [("8", "M", 0.6, 0, 4.4, 1.0)]
    pcb = write(tmp_path, part("U1", (14, 15), [*lands, *big, *ring]), far_ends())
    assert exits(pcb)["0"] == "via_in_pad"


def test_drawn_copper_bars_the_way_but_not_its_own_net(tmp_path):
    """A frame of 1.8 mm on F.Cu round one pad: KiCad has the track through it at 0.0000."""
    def framed(r):
        return write(tmp_path, chip().replace("(at 1 0 0)", "(at 9 0 0)")
                     .replace("(at -1 0 0)", "(at -9 0 0)"), far_ends(),
                     f' (gr_rect (start {20 - r} {15 - r}) (end {20 + r} {15 + r}) (stroke'
                     ' (width 0.2) (type solid)) (fill no) (layer "F.Cu"))\n')
    assert exits(framed(0.9))["2"] == "via"
    assert exits(framed(0.2))["2"] == "surface"         # it touches the pad: part of the pad


def test_a_round_pad_blocks_a_cut_by_its_round_shape(tmp_path):
    """One round 10 mm pad on a board 14 wide, and 22 nets past its shoulder, which KiCad
    finds clean on F.Cu alone: the line is no cut that cannot hold."""
    big = loose(thru("1", "Z", 0, 0, 10, drill=5)).replace("(at 10 10)", "(at 7 8)")
    cut = [c for c in cuts.cuts(read_view(write(
        tmp_path, big, two("Z", (7, 8), (7, 22)), size=(14, 24)))) if c["line"] == "y=12.5"]
    half = math.sqrt((5 + S) ** 2 - 4.5 ** 2)
    room = 7 - 0.3 - half
    assert cut[0]["fit_by_layer"]["F.Cu"] == 2 * int((room + S) / (W + S))


@pytest.mark.parametrize("second,left", [
    ((9, 1, 20, 9), 0), ((10, 1, 20, 9), 0), ((12, 1, 20, 9), 1)])
def test_pours_of_one_net_that_meet_are_one(tmp_path, second, left):
    """They overlap, share an edge, or lie 2 mm apart: KiCad has 0, 0 and 1 unconnected."""
    pcb = write(tmp_path, two("VIN", (5, 5), (15, 5)), pour("VIN", "F.Cu", (1, 1, 10, 9)),
                pour("VIN", "F.Cu", second))
    row, = router_brief(pcb, "planes")["sets"]["planes"]["local_pours"]
    assert row["connections_left"] == left


@pytest.mark.parametrize("end,left", [(15.5 + 0.03, 0), (15.5 + 0.005, 1)])
def test_a_pour_joins_a_pad_that_it_covers_in_part(tmp_path, end, left):
    """C-BISCUIT's /IS: 0.027 mm2 at the end of a pad is enough for KiCad."""
    lands = part("U1", (5, 5), [("1", "VIN", 0, 0, 1, 1), ("2", "VIN", 11, 0, 1, 1)])
    pcb = write(tmp_path, lands, pour("VIN", "F.Cu", (1, 1, end, 9)))
    row, = router_brief(pcb, "planes")["sets"]["planes"]["local_pours"]
    assert row["connections_left"] == left


def test_the_grid_offset_is_the_one_that_serves_most_pads():
    """pcb-ice40-vga: two groups 0.01 apart, one offset between them serves both."""
    from silkrein.layout.authoring.pcb.router_brief import sets
    xs = np.array([k * 0.254 + d for k in range(20) for d in (0.175, 0.185)])
    at, share = sets._phase(xs, 0.254)
    assert (at, share) == (pytest.approx(0.180), 1.0)
    at, share = sets._phase(np.array([0.099, 0.201, 0.35]), 0.1)      # over the end of the step
    assert (at % 0.1, share) == (pytest.approx(0.0, abs=1e-9), pytest.approx(2 / 3))


def test_two_lands_a_hair_apart_do_not_blow_up_the_raster(tmp_path):
    """dc25_spqr's P4 has a pad and a hole 0.0007 mm apart: it was the pitch, and the raster
    had 6e8 cells."""
    lands = [("0", "M", 0, 0, 0.4, 0.4), ("0", "M", 0.001, 0, 0.4, 0.4)]
    lands += [(str(k), f"N{k}", k, 0, 0.4, 0.4) for k in range(1, 6)]
    v = read_view(write(tmp_path, part("U1", (20, 15), lands), far_ends()))
    chip, pitch, _ = next(d for d in access.dense_parts(v) if d[0].ref == "U1")
    assert pitch == pytest.approx(0.999)
    from silkrein.layout.authoring.pcb.router_brief.window import Window
    w = Window.around(v, chip, 0.0007)
    assert len(w.xs) * len(w.ys) < 100_000


def test_a_pad_in_several_lands_has_no_pitch_with_itself(tmp_path):
    """LibreSolar's MOSFET: its tab is drawn in pieces 0.15 apart that overlap."""
    lands = [(str(k), "M" if k == 2 else f"N{k}", k * 0.8 - 2, 0, 0.3, 0.6) for k in range(6)]
    tab = [("9", "T", x, 2, 0.4, 1) for x in (-0.3, -0.15, 0, 0.15, 0.3)]
    pcb = write(tmp_path, part("U1", (20, 15), [*lands, *tab]), far_ends())
    row, = [p for p in router_brief(pcb, "escape")["sets"]["escape"]["parts"]
            if p["part"] == "U1"]
    assert (row["pitch"], row["gap_between_pads"]) == (0.8, 0.5)


def test_a_pour_on_two_layers_is_two_sheets(tmp_path):
    """One zone on F.Cu and B.Cu over a pad on each side: KiCad has 1 unconnected item."""
    front = part("C1", (5, 5), [("1", "VIN", 0, 0, 1, 1)])
    back = part("C2", (9, 5), [("1", "VIN", 0, 0, 1, 1)]).replace("F.Cu", "B.Cu")
    zone = pour("VIN", "F.Cu", (1, 1, 20, 9)).replace(
        '(layer "F.Cu")', '(layers "F.Cu" "B.Cu")').replace(
        '(layers "F.Cu")', '(layers "F.Cu" "B.Cu")')
    assert '"F.Cu" "B.Cu"' in zone
    def left(*more):
        row, = router_brief(write(tmp_path, front, back, zone, *more), "planes")["sets"][
            "planes"]["local_pours"]
        return row["connections_left"]
    assert left() == 1
    assert left(loose(thru("1", "VIN", 0, 0, 1, drill=0.5)).replace("(at 10 10)", "(at 7 7)")) == 0


@pytest.mark.parametrize("where", ["pad", "zone"])
def test_a_pour_that_may_not_join_a_pad_does_not(tmp_path, where):
    """``zone_connect 0`` on a land, ``connect_pads no`` on the zone: KiCad has 1 open."""
    lands, zone = two("VIN", (5, 5), (15, 5)), pour("VIN", "F.Cu", (1, 1, 20, 9))
    if where == "pad":
        lands = lands.replace("(net ", "(zone_connect 0) (net ", 1)
    else:
        assert "(connect_pads" in zone
        zone = zone.replace("(connect_pads", "(connect_pads no")
    pcb = write(tmp_path, lands, zone)
    row, = router_brief(pcb, "planes")["sets"]["planes"]["local_pours"]
    assert row["connections_left"] == 1
    if where == "pad":
        assert [p.get("pour") for p in problem_file(pcb)["pads"]].count("none") == 1


def raster(pcb: Path, ref: str = "U1"):
    from silkrein.layout.authoring.pcb.router_brief.window import Window
    v = read_view(pcb)
    unit, pitch, _ = next(d for d in access.dense_parts(v) if d[0].ref == ref)
    return v, unit, Window.around(v, unit, pitch)


def test_a_via_keeps_its_hole_from_a_pad_that_asks_for_less_than_its_class(tmp_path):
    """T962A: a pad with clearance 0.01. The via's copper may come that near, its hole keeps
    the hole clearance: KiCad reported 0.1625 of 0.25."""
    near = part("C1", (20, 13), [("1", "X", 0, 0, 2, 0.6)]).replace(
        "(net ", "(clearance 0.01) (net ", 1)
    v, unit, w = raster(write(tmp_path, chip(), near, far_ends(), via=0.35))
    pad = next(p for p in unit.pads if p.num == "2")
    v.project["rules"]["min_clearance"] = 0.0
    _, site = access._ways(w, pad, v.of("M"))
    to = w.foreign("*", "M")
    assert site.any()
    assert to[site].min() >= 0.15 + v.project["rules"]["min_hole_clearance"] - 1e-6


def test_a_hole_with_a_clearance_of_its_own_gets_it(tmp_path):
    """KiCad: 'Hole clearance violation (pad clearance 0.5000 mm; actual 0.3000 mm)'."""
    def ways(own):
        peg = hole(0, -1.5, 1, 1).replace("(layers", f"{own} (layers")
        v, unit, w = raster(write(tmp_path, chip(peg), far_ends()))
        pad = next(p for p in unit.pads if p.num == "2")
        return w.holes()[access._ways(w, pad, v.of("M"))[0]].min() - W / 2
    assert ways("") < 0.3 and ways("(clearance 0.5)") >= 0.5 - 1e-6


def test_the_raster_sees_as_far_as_the_hole_to_hole_rule(tmp_path):
    v, unit, w = raster(write(tmp_path, chip(hole(0, -1.5, 0.4, 0.4)), far_ends()))
    from silkrein.layout.authoring.pcb.router_brief.window import Window
    v.floors["via_hole_to_hole"] = 1.0
    w = Window.around(v, unit, 1.0)
    _, site = access._ways(w, next(p for p in unit.pads if p.num == "2"), v.of("M"))
    assert site.any() and w.holes()[site].min() >= v.of("M")["via_drill"] / 2 + 1.0 - 1e-6


def test_a_negative_clearance_is_none(tmp_path):
    v = read_view(write(tmp_path, chip().replace("(net ", "(clearance -0.000001) (net "),
                        far_ends()))
    assert {p.own_clearance_mm for p in v.pads} == {None}


def test_a_minimum_out_of_range_is_kicads_default(tmp_path):
    """maxwell-main has a least track of -1518 mm, and KiCad holds its tracks to 0.2."""
    pcb = write(tmp_path, chip(), far_ends())
    pro = pcb.with_suffix(".kicad_pro")
    project = json.loads(pro.read_text())
    design = project.setdefault("board", {}).setdefault("design_settings", {})
    rules = design.setdefault("rules", {})
    rules |= {"min_track_width": -1518.5, "min_clearance": 0.1}
    pro.write_text(json.dumps(project))
    got = read_view(pcb).project["rules"]
    assert (got["min_track_width"], got["min_clearance"]) == (0.2, 0.1)


def test_a_hole_is_told_by_itself_and_taken_out_once(tmp_path):
    """The shared readers join a hole to its outline (#1069). A router reads the two apart, and
    a net pour with a hole keeps its own rings, not those of a rule area of the same shape."""
    rings = [((0, 0), (40, 0), (40, 30), (0, 30)), ((5, 5), (35, 5), (35, 25), (5, 25))]
    polys = "".join("(polygon (pts " + " ".join(f"(xy {x} {y})" for x, y in c) + "))"
                    for c in rings)
    bars = ("(keepout (tracks not_allowed) (vias not_allowed) (pads allowed)"
            " (copperpour allowed) (footprints allowed))")
    pcb = write(tmp_path, chip(), far_ends(),
                f' (zone (net 0) (layers "F&B.Cu") (hatch edge 0.5) {bars} {polys})\n',
                f' (zone (layers "F&B.Cu") (hatch edge 0.5) (min_thickness 0.3) {polys})\n')
    v = read_view(pcb)
    for area in (*v.placed.keepouts, *v.zones):
        assert [sorted(r) for r in v.shape(area)] == [
            sorted((float(x), float(y)) for x, y in r) for r in rings]
    assert len(v.placed.keepouts) == len(v.zones) == 1
    assert v.zones[0].layers == ["F.Cu", "B.Cu"]
    assert v.zone_more(v.zones[0])["min_thickness"] == 0.3


def test_copper_keeps_from_a_line_on_margin_as_from_the_edge(tmp_path):
    line = ' (gr_line (start 10 14) (end 30 14) (stroke (width 0.1) (type solid)) (layer "{}"))\n'
    def nearest(layer):
        v, unit, w = raster(write(tmp_path, chip(), far_ends(), line.format(layer)))
        free, _ = access._ways(w, next(p for p in unit.pads if p.num == "2"), v.of("M"))
        rows = np.nonzero(free.any(1))[0]
        return np.abs(w.ys[rows] - 14).min(), v
    from_it, v = nearest("Margin")
    edge = v.project["rules"]["min_copper_edge_clearance"]
    assert from_it >= W / 2 + edge - 1e-6 and nearest("F.SilkS")[0] < 0.05
    assert v.edge_lines == [[(10.0, 14.0), (30.0, 14.0)]]


def test_an_outline_that_does_not_close_still_has_its_lines(tmp_path):
    slot = ' (gr_line (start 15 13.5) (end 25 13.5) (stroke (width 0.1)) (layer "Edge.Cuts"))\n'
    pcb = write(tmp_path, chip(), far_ends(), slot)
    v = read_view(pcb)
    assert not v.closed and [(15.0, 13.5), (25.0, 13.5)] in v.edge_lines
    assert [15.0, 13.5, 25.0, 13.5] in problem_file(pcb)["edge_lines"]


def test_finely_drawn_pours_are_compared_where_they_meet():
    """Two circles of 6,000 points took 3 GB."""
    from silkrein.layout.authoring.pcb.router_brief.copper import shapes_meet
    def ring(x, r=5.0, n=6000):
        return [(x + r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n))
                for k in range(n)]
    assert shapes_meet([ring(0)], [ring(9.99)]) and not shapes_meet([ring(0)], [ring(10.01)])
    assert shapes_meet([ring(0)], [ring(0, 1)])                                 # one in the other
    assert not shapes_meet([ring(0), ring(0, 2)], [ring(0, 1)])                 # in its hole


def test_connections_name_pads_by_place_when_names_repeat(tmp_path):
    """Two mounting pads share the number MP; a connection must still say which is meant."""
    pcb = write(tmp_path, part("J1", (10, 10), [("MP", "A", 0, 0, 1, 1), ("MP", "A", 9, 0, 1, 1)]))
    got = problem_file(pcb)
    (_, i, j, mm), = got["connections"]
    assert mm == pytest.approx(9)
    assert {got["pads"][k]["at"][0] for k in (i, j)} == {10, 19}


def test_a_board_with_nothing_to_route_is_answered(tmp_path):
    res = export_router_brief(write(tmp_path, part("R1", (5, 5), [("1", "A", 0, 0, 1, 1)])))
    assert res["ok"] and res["sets"]["nets"]["signal_connections"] == 0


def test_tool_is_registered_grouped_and_its_description_names_every_set():
    from silkrein.server import server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["export_router_brief"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    assert all(f"``{name}``" in tool.description for name in SETS)
    assert set(tool.inputSchema["properties"]) == {"pcb_path", "sets", "out_dir"}
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "export_router_brief" in groups["routing"]["tools"]


def with_minima(pcb, **rules):
    pro = pcb.with_suffix(".kicad_pro")
    project = json.loads(pro.read_text())
    project["board"]["design_settings"]["rules"] |= rules
    pro.write_text(json.dumps(project))
    return pcb


def test_a_minimum_is_never_rounded_down(tmp_path):
    """kit-dev-coldfire asks for 0.19812 mm: tracks of 0.1981 are 199 errors in KiCad."""
    own = {"name": "Fine", "track_width": 0.15, "clearance": 0.12342, "nets": ["A"]}
    pcb = with_minima(write(tmp_path, two("A", (5, 5), (30, 5)), classes={"classes": [own]}),
                      min_track_width=0.19812)
    out = problem_file(pcb)
    assert out["minima"]["min_track_width"] == out["nets"][0]["track_width"] == 0.1982
    assert out["nets"][0]["clearance"] == 0.1235
    rules = router_brief(pcb, ("rules",))["sets"]["rules"]
    assert rules["board_minima"]["min_track_width"] == 0.1982
    assert rules["classes"][0]["track_width"] == 0.1982


def test_a_least_track_width_of_zero_is_the_narrowest_class(tmp_path):
    """Three routers of the pilot necked their tracks to it and wrote a width of 0."""
    pcb = with_minima(write(tmp_path, two("A", (5, 5), (30, 5))), min_track_width=0.0)
    assert problem_file(pcb)["minima"]["min_track_width"] == W


@pytest.mark.parametrize("own, doubtful", [
    ({"track_width": 6.4516, "via_diameter": 22.58, "via_drill": 0.635}, True),
    ({"track_width": 0.3, "via_diameter": 0.8, "via_drill": 0.4}, False)])
def test_sizes_the_board_cannot_have_been_drawn_with_are_named(tmp_path, own, doubtful):
    """HID_PID_controller: vias of 22.6 mm on a board of 50 x 50."""
    own = {"name": "Odd", "clearance": 0.2, "nets": ["A"], **own}
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)), classes={"classes": [own]})
    assert problem_file(pcb)["classes_with_doubtful_sizes"] == ["Odd"] * doubtful
    assert router_brief(pcb, ("rules",))["sets"]["rules"]["classes_with_doubtful_sizes"] == \
        ["Odd"] * doubtful


def test_keep_is_the_largest_of_the_rules_at_each_pad(tmp_path):
    """The class asks 0.15, a hole 0.2, the edge 0.3. A router that has to put clearance, mask
    and hole together itself forgets one: 7,300 of 9,811 errors in ``causes/CAUSES.md``."""
    pads = [thru("1", "A", 0, 0, 0.36), thru("2", "B", 4, 0, 1.0),
            thru("3", "C", 8, 0, 1.0, more=" (solder_mask_margin 0.4)"),
            thru("4", "D", 12, 0, 1.0, more=" (clearance 0.5)"),
            ('  (pad "5" smd rect (at 16 0) (size 1 1) (layers "F.Cu" "F.Mask") (net "E")'
             ' (solder_mask_margin 0.25))\n'), hole(4, 6, 1, 1), hole(8, 6, 1, 3)]
    far = part("R1", (20, 25), [(n, n, 3 * k, 0, 1, 1) for k, n in enumerate("ABCDE")])
    pcb = write(tmp_path, loose(*pads), far, inner='(1 "In1.Cu" signal)')
    got = problem_file(pcb)
    keeps = [(p["keep"], p.get("keep_inner")) for p in got["pads"] if p["ref"] == "J1"]
    assert keeps == [(0.17, None), (0.15, None), (0.4, 0.15), (0.5, None), (0.25, None),
                     (0.2, None), (0.3, None)]
    assert {(n["keep"], n["via_keep"]) for n in got["nets"]} == {(0.15, 0.15)}
    assert got["keep_edge"] == 0.31 and got["keep_no_net"] == 0.15
    small = problem_file(write(tmp_path, loose(*pads), far, via=0.36))
    assert {(n["keep"], n["via_keep"]) for n in small["nets"]} == {(0.15, 0.15)}


def test_a_via_with_a_thin_ring_keeps_the_hole_distance(tmp_path):
    """The ring is 0.1 and a hole asks for 0.3 from its wall: 0.2 from the via's copper."""
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)), via=0.5)
    pro = pcb.with_suffix(".kicad_pro")
    text = pro.read_text()
    pro.write_text(text.replace('"min_hole_clearance": 0.2', '"min_hole_clearance": 0.3'))
    net, = problem_file(pcb)["nets"]
    assert (net["keep"], net["via_keep"]) == (0.15, 0.2) and "via_hole_keep" not in net
    lands = two("A", (5, 5), (30, 5)).replace("(net ", "(clearance 0.16) (net ")
    pro = write(tmp_path, lands, via=0.5).with_suffix(".kicad_pro")
    pro.write_text(pro.read_text().replace('"min_hole_clearance": 0.2',
                                           '"min_hole_clearance": 0.3'))
    assert problem_file(pcb)["nets"][0]["via_hole_keep"] == 0.2


def test_a_pad_cannot_ask_for_less_than_the_board_minimum(tmp_path):
    """gatematea1-evb: pads with clearance 0.0508 on a board that asks for 0.1118. KiCad holds the
    board's figure, and 23 of the 24 routers of the trial came too near."""
    pcb = write(tmp_path, two("A", (5, 5), (30, 5)).replace("(net ", "(clearance 0.05) (net "))
    least = read_view(pcb).minima["min_clearance"]
    assert least > 0.05
    for pad in problem_file(pcb)["pads"]:
        assert (pad["clearance"], pad["keep"]) == (least, least)


def test_a_bare_hole_does_not_get_the_clearance_of_copper(tmp_path):
    """A hole that names copper layers has no copper: KiCad holds the hole clearance there, and
    not the board's larger minimum for copper (nothing at 0.15 with 0.2 and 0.1)."""
    peg = hole(0, 0, 1, 1).replace("(layers", "(clearance 0.05) (layers")
    pcb = write(tmp_path, loose(peg), two("A", (5, 5), (30, 5)))
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text().replace('"min_hole_clearance": 0.2', '"min_hole_clearance": 0.1')
                   .replace('"min_clearance": 0.1', '"min_clearance": 0.2'))
    bare, = (p for p in problem_file(pcb)["pads"] if p["ref"] == "J1")
    assert bare["layers"] == [] and bare["keep"] == 0.1


# --- what the checkers of the pull request found ----------------------------------

def _told(pcb: Path) -> dict:
    from silkrein.layout.authoring.pcb.router_brief.problem import problem
    return problem(read_view(pcb))


def _rules(pcb: Path, **rules) -> Path:
    """The board with these board rules set besides its own."""
    pro = pcb.with_suffix(".kicad_pro")
    project = json.loads(pro.read_text())
    project["board"]["design_settings"]["rules"] |= rules
    pro.write_text(json.dumps(project))
    return pcb


def _setup(pcb: Path, setup: str) -> Path:
    pcb.write_text(pcb.read_text().replace("(setup (pad_to_mask_clearance 0))", f"(setup {setup})"))
    return pcb


def test_a_slit_too_narrow_for_a_track_is_no_room(tmp_path):
    """0.05 mm is left beside the wall on each layer. It counted as 0.2 with its clearance."""
    slit = _wall(19, 21).replace("31)", "29.65)")
    full = cuts.congestion_set(read_view(write(tmp_path, two("A", (5, 10), (35, 10)), slit)))
    assert sorted(full["cuts_that_cannot_hold"]) == ["x=19.17", "x=20.83"]
    assert [c["least_fill"] for c in full["fullest_cuts"][:2]] == [None, None]
    # a gap of exactly one track is room
    door = _wall(19, 21).replace("31)", "29.5)")
    v = read_view(write(tmp_path, two("A", (5, 10), (35, 10)), door))
    row, = (c for c in cuts.cuts(v) if c["line"] == "x=19.17")
    assert row["least_fill"] == pytest.approx(0.5) and row["tracks_that_fit"] == 2


def test_the_map_has_no_free_area_in_a_rule_area_or_a_cutout(tmp_path):
    net = two("A", (5, 16), (35, 16))
    hole = (' (gr_rect (start 16 1) (end 24 29) (stroke (width 0.1) (type solid)) (fill no)'
            ' (layer "Edge.Cuts"))\n')
    for bar in (_wall(16, 24), hole):
        v = read_view(write(tmp_path, net, bar))
        rows = cuts.congestion_set(v)["map"]
        k = next(i for i, y in enumerate(rows["y_edges"]) if y > 16) - 1
        assert rows["rows_from_y0"][k][5:7] == [None, None]           # x 16.67 to 23.33
        assert all(c is not None and c > 0 for c in rows["rows_from_y0"][k][2:4])
    xs, ys = cuts.cell_axes(v)
    assert cuts.open_map(v, xs, ys).sum() == pytest.approx(2 * (40 * 30 - 8 * 28), rel=0.01)


def test_a_cell_under_a_foreign_pad_is_full_on_any_number_of_layers(tmp_path):
    big = part("U1", (20, 15), [("1", "Z", 0, 0, 10, 10)]).replace('smd', 'thru_hole').replace(
        '(layers "F.Cu"', '(drill 1) (layers "*.Cu"')
    inner = " ".join(f'({4 + 2 * k} "In{k}.Cu" signal)' for k in range(1, 5))
    v = read_view(write(tmp_path, big, two("A", (5, 16), (35, 16)), inner=inner))
    assert len(v.signal_layers) == 6
    rows = cuts.congestion_set(v)["map"]["rows_from_y0"]
    assert None in {c for row in rows for c in row}


def test_an_outline_that_does_not_close_is_said_in_every_set_that_measures_it(tmp_path):
    pcb = write(tmp_path, two("A", (5, 10), (35, 10)))
    assert "outline" not in router_brief(pcb, "nets")["sets"]["nets"]
    rect = '(gr_rect (start 0 0) (end 40 30)'
    text = pcb.read_text()
    assert rect in text
    line = (' (gr_line (start {} {}) (end {} {}) (stroke (width 0.1) (type solid))'
            ' (layer "Edge.Cuts"))')
    sides = [(0, 0, 40, 0), (40, 0, 40, 30), (40, 30, 0, 30), (0, 30, 0, 0.5)]
    slot = [(19, .5, 21, .5), (21, .5, 21, 29.5), (21, 29.5, 19, 29.5), (19, 29.5, 19, .5)]
    whole = next(ln for ln in text.splitlines() if rect in ln)
    pcb.write_text(text.replace(whole, "\n".join(line.format(*s) for s in sides + slot)))
    got = router_brief(pcb, "nets,congestion")["sets"]
    assert all("not one closed shape" in got[s]["outline"] for s in ("nets", "congestion"))
    # what is known of the slot, its sides, still bars the cuts beside them
    assert "x=19.17" in got["congestion"]["cuts_that_cannot_hold"]


def test_planes_are_seen_in_an_outline_that_a_footprint_draws(tmp_path):
    inner = '(4 "In1.Cu" signal) (6 "In2.Cu" signal)'
    pcb = write(tmp_path, two("GND", (5, 5), (35, 5)), two("A", (5, 20), (35, 20)),
                pour("GND", "In1.Cu", (0, 0, 40, 30)), inner=inner)
    assert list(read_view(pcb).planes) == ["In1.Cu"]
    text = pcb.read_text()
    whole = next(ln for ln in text.splitlines() if "gr_rect" in ln)
    frame = (' (footprint "t:edge" (layer "F.Cu") (at 0 0)\n  (property "Reference" "E1" (at 0 0)'
             ' (layer "F.SilkS"))\n ' + whole.replace("gr_rect", "fp_rect") + " )")
    pcb.write_text(text.replace(whole, frame))
    v = read_view(pcb)
    assert v.closed and v.planes == {"In1.Cu": ["GND"]}
    assert v.plane_reason == {"In1.Cu": "zone_coverage"} and v.signal_layers[1] == "In2.Cu"


def test_a_project_without_rules_is_no_source_of_them(tmp_path):
    pcb = write(tmp_path, two("A", (5, 10), (35, 10)))
    assert router_brief(pcb, "rules")["sets"]["rules"]["source"] == "project"
    pcb.with_suffix(".kicad_pro").write_text("{}")
    got = router_brief(pcb, "rules")
    assert "sets no net class" in got["sets"]["rules"]["source"]
    assert "sets no net class" in got["warnings"][0]


def test_a_via_without_a_hole_in_the_file_has_that_of_its_class(tmp_path):
    vias = "".join(f' (via (at {x} 10) (size 0.6) {drill} (layers "F.Cu" "B.Cu") (net "A"))\n'
                   for x, drill in ((20, ""), (22, "(drill 0.25)")))
    told = _told(write(tmp_path, two("A", (5, 10), (35, 10)), vias))
    assert [v[4] for v in told["existing"]["vias"]] == [0.3, 0.25]


def test_copper_of_a_net_with_one_pad_keeps_the_distance_of_its_class(tmp_path):
    """It was given as copper without a net, with the distance of the Default class."""
    ant = part("U1", (10, 10), [("1", "ANT", 0, 0, 0.6, 0.6)])
    track = (' (segment (start 10 10) (end 25 10) (width 0.2) (layer "F.Cu") (net "ANT"))\n')
    high = {"classes": [{"name": "HV", "track_width": 0.2, "clearance": 0.6, "via_diameter": 0.6,
                         "via_drill": 0.3}], "nets": {"ANT": ["HV"]}}
    pcb = write(tmp_path, ant, two("S", (5, 20), (35, 20)), track, classes=high)
    told = _told(pcb)
    net, = {t[0] for t in told["existing"]["tracks"]}
    assert told["nets"][net] | {"name": "ANT", "role": "nothing_to_join", "keep": 0.6,
                                "pads": 1} == told["nets"][net]
    assert net == len(told["nets"]) - 1 and net not in {c[0] for c in told["connections"]}
    assert next(p for p in told["pads"] if p["ref"] == "U1")["net"] == net
    assert [n["name"] for n in _told(write(tmp_path, ant, two("S", (5, 20), (35, 20)),
                                           classes=high))["nets"]] == ["S"]


@pytest.mark.parametrize(("rule", "margin", "keep"), [(0.2, 0.05, 0.25), (0.1, 0.3, 0.4),
                                                      (0.1, 0.0, S)])
def test_the_boards_mask_to_copper_distance_is_in_keep(tmp_path, rule, margin, keep):
    """KiCad 10.0.9 counts it from the opening: 0.1 and a margin of 0.3 are clean from 0.4."""
    pcb = _rules(write(tmp_path, two("A", (5, 10), (35, 10))),
                 solder_mask_to_copper_clearance=rule)
    told = _told(_setup(pcb, f"(pad_to_mask_clearance {margin})"))
    lands = [p for p in told["pads"] if p.get("mask_margin")]
    assert lands and {p["keep"] for p in lands} == {keep}
    assert all(p["mask_margin"] == pytest.approx(rule + margin) for p in lands)


@pytest.mark.parametrize(("tenting", "keep"), [
    ("", S), ("(tenting front back)", S), ("(tenting (front yes) (back yes))", S),
    ("(tenting none)", 0.3), ("(tenting front)", 0.3), ("(tenting (front no) (back yes))", 0.3)])
def test_a_via_with_an_open_mask_keeps_the_mask_margin(tmp_path, tenting, keep):
    pcb = _setup(write(tmp_path, two("A", (5, 10), (35, 10))),
                 f"(pad_to_mask_clearance 0.3) {tenting}")
    net, = _told(pcb)["nets"]
    assert (net["via_keep"], net["keep"]) == (keep, S)


def test_an_unplated_slot_with_a_land_keeps_the_edge_clearance(tmp_path):
    """The slot ends 0.3 inside its land, and the edge asks for 0.6: 0.3 is left outside it."""
    slot = part("H1", (20, 15), [("1", "", 0, 0, 2.6, 1.6)]).replace(
        "smd rect", "np_thru_hole oval").replace(
        '(layers "F.Cu"', '(drill oval 2 1) (layers "*.Cu"')
    pcb = _rules(write(tmp_path, slot, two("A", (5, 5), (35, 5))), min_copper_edge_clearance=0.6)
    land, = (p for p in _told(pcb)["pads"] if p["ref"] == "H1")
    assert land["layers"] and not land["plated"] and land["keep"] == pytest.approx(0.3, abs=1e-3)


def test_a_minimum_of_nothing_is_the_smallest_class(tmp_path):
    """A via of 0.1 that is all hole made nine closed pads ways out."""
    pcb = write(tmp_path, grid_part(0.08, 0), ends(), via=1.2)
    walled = exits(pcb)
    assert "walled" in walled.values()
    _rules(pcb, min_via_diameter=0, min_through_hole_diameter=0, min_via_annular_width=0)
    assert exits(pcb) == walled
    assert (_told(pcb)["minima"]["min_via_diameter"],
            _told(pcb)["minima"]["min_through_hole_diameter"]) == (1.2, 0.3)


def test_the_share_of_pads_on_pours_counts_every_pad_with_a_net(tmp_path):
    lone = part("U1", (20, 25), [("1", "GND", 0, 0, 0.6, 0.6)])
    flood = pour("GND", "B.Cu", (0, 0, 40, 30))
    share = "share_of_pads_on_pours"
    pcb = write(tmp_path, lone, two("A", (5, 10), (35, 10)), flood)
    assert router_brief(pcb, "planes")["sets"]["planes"][share] == pytest.approx(1 / 3, abs=1e-3)


def test_features_name_every_signal_layer_with_a_pour(tmp_path):
    small = pour("A", "F.Cu", (2, 2, 12, 12))
    pcb = write(tmp_path, two("A", (5, 10), (35, 10)), small)
    assert router_brief(pcb, "features")["sets"]["features"]["pours_on_signal_layers"] == ["F.Cu"]


def test_every_name_in_the_problem_file_is_explained(tmp_path):
    told = _told(write(tmp_path, two("A", (5, 10), (35, 10)), pour("A", "F.Cu", (2, 2, 12, 12))))
    guide = " ".join(f"{k} {v}" for k, v in told["fields"].items())
    plain = {"ref", "pad", "name", "class", "track_width", "via_diameter", "via_drill", "net"}
    used = {k for part in ("nets", "pads", "layers", "zones") for row in told[part] for k in row}
    assert {k for k in used - plain if k not in guide} == set()
    assert {n["role"] for n in told["nets"]} <= {"signal", "poured", "nothing_to_join"}
