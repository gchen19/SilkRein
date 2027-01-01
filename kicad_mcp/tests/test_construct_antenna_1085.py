"""Drawing an antenna as data, writing it, tuning it, and planning one (#1085).

Made-up sweeps stand in for the solver; the real solves are in
design/antenna_construction_1085_2026-12-29.md. The marked test solves one shape."""
from __future__ import annotations

import copy
import json
import math
import re
import shutil
import subprocess
from itertools import pairwise

import numpy as np
import pytest
from silkrein.analysis.traceability.verdicts import read_instead
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems import antenna_kit_tool as tool
from silkrein.em.openems import antenna_kit_tune as tune
from silkrein.em.openems import antenna_match_reading as matching
from silkrein.em.openems import antenna_plan, antenna_strip
from silkrein.em.openems.antenna_kit_board import write_kit_board
from silkrein.em.openems.antenna_kit_geometry import (
    distance,
    draw,
    evaluate,
    stroke_outline,
    tunable,
)
from silkrein.em.openems.antenna_kit_starters import STARTERS, starter
from silkrein.em.openems.dual_band_tune import Band
from silkrein.server.command.verdict import judge

BLE = Band(2.4e9, 2.4835e9, -10.0)
F0 = BLE.mid_hz
BRIEF = {"bands": [{"band_hz": [2.4e9, 2.4835e9]}], "starter": "ifa", "board_mm": [30, 50],
         "antenna_depth_mm": 8}


def ifa() -> dict:
    return copy.deepcopy(starter("ifa", [30, 50], 8, F0))


# --- arithmetic -----------------------------------------------------------------------

@pytest.mark.parametrize(("expr", "value"), [
    (3, 3), ("W/2 + arm", 24), ("max(W, 2*arm)", 30), ("-(arm - W)", 21), ("sqrt(16)", 4)])
def test_a_coordinate_is_arithmetic_over_the_names(expr, value):
    assert evaluate(expr, {"W": 30.0, "arm": 9.0}, "x") == pytest.approx(value)


@pytest.mark.parametrize("expr", [
    "__import__('os')", "W.real", "[1][0]", "W if W else 1", "2**9", "lambda: 1", "nope", "1/0",
    "W(1)", "'a'", True, None, "", "1e9", "(" * 200 + "1" + ")" * 200, "inf"])
def test_nothing_but_arithmetic_is_read(expr):
    with pytest.raises(ValueError, match=r"^here: "):
        evaluate(expr, {"W": 30.0}, "here")


def test_parameters_may_name_one_another_in_any_order_but_not_in_a_ring():
    s = ifa()
    s["params"] |= {"b": "a+1", "a": 2}
    assert draw(s, F0).values["b"] == 3
    s["params"] |= {"a": "b"}
    with pytest.raises(ValueError, match="through one another"):
        draw(s, F0)


# --- what cannot be built ---------------------------------------------------------------

def _radiator(**kw) -> dict:
    return {"role": "radiator", "layer": "F.Cu", **kw}


@pytest.mark.parametrize(("change", "said"), [
    (lambda s: s.update(colour="red"), "unknown"),
    (lambda s: s.update(board_mm=[30]), "board_mm"),
    (lambda s: s.pop("keepout"), "keepout"),
    (lambda s: s.pop("port"), "port: needed"),
    (lambda s: s["port"].update(at=[15, 45]), "it goes on feed copper over ground"),
    (lambda s: s["port"].update(axis="z"), "port.axis"),
    (lambda s: s["params"].update(arm={"value": 40, "min": 5, "max": 26}), "outside its"),
    (lambda s: s["params"].update(arm=40), "from the board's edge"),
    (lambda s: s["params"].update(arm={"value": 9, "min": 9, "max": 5}), "not under max"),
    (lambda s: s["params"].update(lam=4), "cannot be a parameter's name"),
    (lambda s: s["copper"].append(_radiator(rect=[20, 43, 25, 44], width=1)), "copper"),
    (lambda s: s["copper"].append(_radiator(rect=[20, 43, 25])), "x0, y0, x1, y1"),
    (lambda s: s["copper"].append(_radiator(rect=[20, 38, 25, 44])), "is not inside"),
    (lambda s: s["copper"].append(_radiator(rect=[20, 48.5, 25, 49.5])), None),
    (lambda s: s["copper"].append(_radiator(rect=[25, 48.6, 29.4, 48.65])), "wide"),
    (lambda s: s["copper"].append(_radiator(polygon=[[20, 43], [25, 46], [25, 43], [20, 46]])),
     "crosses itself"),
    (lambda s: s["copper"].append(_radiator(path=[[20, 44], [26, 44], [20, 44.3]], width=0.5)),
     None),
    (lambda s: s["copper"].append({"role": "feed", "layer": "F.Cu", "rect": [20, 43, 25, 44]}),
     "reaches into it"),
    (lambda s: s["vias"].append({"at": [20, 45], "net": "ground"}), "no copper"),
    (lambda s: s["vias"].append({"at": [20, 45], "net": "radiator"}), "no copper"),
    (lambda s: s["copper"].append({"role": "pad", "net": "feed", "layer": "F.Cu",
                                   "rect": [20, 42, 21, 42.5]}), "touches no"),
    (lambda s: s["copper"].append({"role": "ground", "layer": "F.Cu",
                                   "rect": [20, 30, 25, 55]}), "edge"),
    (lambda s: s.update(copper=[c for c in s["copper"] if c["role"] != "radiator"]), "radiator"),
    (lambda s: s.update(substrate="cheese"), "unknown substrate"),
])
def test_a_drawing_that_cannot_be_built_is_refused_by_item(change, said):
    s = ifa()
    change(s)
    if said is None:
        draw(s, F0)
        return
    with pytest.raises(ValueError, match=re.escape(said)):
        draw(s, F0)


def _no_via(s):
    s["vias"] = []


def _feed_stops_short(s):
    s["copper"][3]["rect"][3] = "g-3"


def _ground_via_in_the_feed_pad(s):
    s["copper"][4]["rect"][3] = s["copper"][5]["rect"][1] = "g-1.1"
    s["vias"].append({"at": ["xf", "g-0.5"], "net": "ground"})


def _via_across_a_fold(s):
    s["copper"] += [_radiator(width=0.2, path=[[18, 43], [18, 47], [18.4, 47], [18.4, 43],
                                               [18.8, 43], [18.8, 47]]),
                    {"role": "radiator", "layer": "B.Cu", "rect": [17, 43, 18.1, 44]}]
    s["vias"].append({"at": [18.05, 43.5], "net": "radiator"})


def _corner_on_corner(s):
    s["copper"][-1]["path"] = [["xf+w", "g+0.5"], ["xf+w", "top"]]


def _slot(s):
    s["copper"].append(_radiator(polygon=[[10, 44], [20, 44], [20, 46], [15.02, 46], [15.02, 44.5],
                                          [15, 44.5], [15, 46], [10, 46]]))


def _dipole_port(s, **port):
    s["copper"] += [_radiator(rect=[10, 45, 14.5, 46]), _radiator(rect=[15.5, 45, 20, 46])]
    s["port"] = {"at": [15, 45.5], "gap_mm": 1, "width_mm": 1, "direction": "x", **port}


@pytest.mark.parametrize(("change", "said"), [
    (_no_via, "is not joined to the ground at the port"),
    (_feed_stops_short, "is not joined to the feed at the port"),
    (_ground_via_in_the_feed_pad, "a ground via at"),
    (_via_across_a_fold, "bridge the gap"),
    (_corner_on_corner, "meet at a point"),
    (_slot, "a slot under 0.2 mm"),
    (lambda s: s["copper"].append(_radiator(polygon=[[10, 44], [12, 44], [14, 44]])), "no area"),
    (lambda s: s["port"].update(width_mm=15), "wider than the feed"),
    (lambda s: s["port"].update(axis="y", width_mm=25), "wider than the feed"),
    (lambda s: _dipole_port(s, gap_mm=-1), "port.gap_mm"),
    (lambda s: _dipole_port(s, at=[15, 40]), "there is no gap"),
    (lambda s: s["vias"].append({"at": ["xs+0.05", "g-0.7"], "net": "ground"}), "another via"),
])
def test_what_the_first_review_got_past_the_checks(change, said):
    """Each was accepted: a short to an island, a grounded port, a bridged fold (#1085)."""
    s = ifa()
    change(s)
    with pytest.raises(ValueError, match=re.escape(said)):
        draw(s, F0)


def test_a_mitre_an_arc_and_a_gap_port_are_no_faults():
    s = ifa()
    s["copper"].append(_radiator(width=0.8, path=[[19, 43], [19, 45.4], [19.6, 46], [25, 46],
                                                  [25, 43]]))
    draw(s, F0)
    s = ifa()
    arc = [[round(22 + 2 * math.cos(a), 4), round(44 + 2 * math.sin(a), 4)]
           for a in np.radians(np.arange(0, 181, 10))]
    s["copper"].append(_radiator(width=0.5, path=arc))
    legs = [x for x in draw(s, F0).shapes if x.item == "copper[8]"]
    assert len(legs) == 18 and len(stroke_outline(legs)) == 38
    s = ifa()
    _dipole_port(s)
    assert not any(f"copper[{k}]" in n for n in draw(s, F0).notes for k in (8, 9))


def _arc(cx, cy, r, a0, a1, step):
    n = round(abs(a1 - a0) / step)
    return [[cx + r * np.cos(np.radians(a0 + (a1 - a0) * i / n)),
             cy + r * np.sin(np.radians(a0 + (a1 - a0) * i / n))] for i in range(n + 1)]


def _on_a_feed(*radiator, **more):
    """A 30 x 50 board with a feed pad at x = 15 and ``radiator`` pieces on it."""
    return {"board_mm": [30, 50], "params": {}, "keepout": [0, 38, 30, 50],
            "copper": [{"role": "ground", "layer": "B.Cu", "rect": [0.5, 0.5, 29.5, 38]},
                       {"role": "feed", "rect": [14.6, 28, 15.4, 38]},
                       {"role": "pad", "net": "feed", "rect": [14.6, 38, 15.4, 38.5]},
                       *[{"role": "radiator", **r} for r in radiator]],
            "port": {"at": [15, 28], "width_mm": 0.8, "axis": "x"}, **more}


@pytest.mark.parametrize("step", [1, 3, 5, 10, 15, 30, 45])
@pytest.mark.parametrize("width", [0.3, 0.8, 1.5])
def test_an_arc_is_drawn_at_any_step(step, width):
    if width < 1 or step > 2:
        draw(_on_a_feed({"path": [[15, 38.4], *_arc(18, 41, 3, 180, 90, step), [25, 44]],
                         "width": width}), F0)
    into_a_plate = [{"path": [[15, 38.4], *_arc(18, 41, 3, 180, 90, step)], "width": width},
                    {"rect": [17.8, 43, 25, 46]}]
    draw(_on_a_feed(*into_a_plate), F0)


@pytest.mark.parametrize("step", [5, 10, 20])
def test_a_ring_is_drawn(step):
    ring = {"path": _arc(15, 43.2, 3.8, -90, 270, step), "width": 0.8}
    draw(_on_a_feed({"rect": [14.6, 38.4, 15.4, 39.6]}, ring), F0)


def test_a_corner_that_a_third_piece_covers_is_joined():
    draw(_on_a_feed({"rect": [14.6, 38.4, 15.6, 41]}, {"rect": [15.6, 41, 20, 42]},
                    {"rect": [15.1, 40.5, 16.1, 41.5]}), F0)


@pytest.mark.parametrize("pieces", [
    [{"path": [[15, 38.4], [15, 43], [24, 43], [24, 43.55], [18, 43.55]], "width": 0.5}],
    [{"rect": [14.6, 38.4, 15.4, 44.2]}, {"polygon": [[15, 44], [27, 44], [27, 44.05]]}],
    [{"rect": [14.6, 38.4, 15.4, 44]}, {"polygon": [
        [15.3, 43], [16.4, 43], [16.4, 39], [15.45, 39], [15.45, 42.5], [15.3, 42.5]]}],
    [{"rect": [14.6, 38.4, 16.6, 41]},
     {"polygon": [[14.6, 41], [15.6, 42.5], [16.6, 41], [17.6, 44], [14, 44]]}],
    [{"rect": [14.6, 38.4, 15.4, 41]}, {"path": [
        [14.6, 41.5], [22, 41.5], [22, 47], [14.1, 47], [14.1, 42]], "width": 1}],
], ids=["fold", "needle", "slot_beside_a_joint", "two_points", "ring_shut_at_a_corner"])
def test_copper_that_cannot_be_etched_is_refused(pieces):
    with pytest.raises(ValueError, match=r"near \[.*(a slot under|copper under)"):
        draw(_on_a_feed(*pieces), F0)


@pytest.mark.parametrize(("width", "gap"), [(0.3, 0.2), (0.4, 0.25), (0.5, 0.3), (0.3, 0.4)])
def test_a_meander_is_drawn_wherever_its_turns_lie(width, gap):
    """A turn that the window's edge cut to a sliver was read as a neck."""
    x = 15 + np.arange(3) * (width + gap)
    for top in np.arange(39.5, 39.75, 0.02):
        draw(_on_a_feed({"path": [[15, 38.4], [15, top], [x[1], top], [x[1], 38.9], [x[2], 38.9],
                                  [x[2], 45], [25, 45]], "width": width}), F0)


@pytest.mark.parametrize(("notch", "piece"), [
    (True, [[20.05, 47], [20.05, 46.25], [20, 46.25], [20, 47]]),
    (False, [[20.03, 47], [20.03, 47.7], [20, 47.7], [20, 47]])])
def test_a_hairline_is_refused_also_when_it_is_short(notch, piece):
    plate = {"polygon": [[10, 41], [28, 41], [28, 47], *piece, [10, 47]]}
    with pytest.raises(ValueError, match="slot under" if notch else "copper under"):
        draw(_on_a_feed({"rect": [14.6, 38.4, 15.4, 41.2]}, plate), F0)


@pytest.mark.parametrize("way", [-1, 1])
def test_a_via_at_the_end_of_a_path_joins_it_whichever_way_the_path_runs(way):
    end = 15 + 8 * way
    draw(_on_a_feed({"path": [[15, 38.4], [15, 45], [end, 45]], "width": 1},
                    {"path": [[end - way, 45], [end + way, 45], [end + way, 41]], "width": 1,
                     "layer": "B.Cu"}, vias=[{"at": [end, 45], "net": "radiator"}]), F0)


def test_a_via_does_not_bridge_a_polygons_slot():
    hairpin = [[14.6, 38.4], [15.4, 38.4], [15.4, 43.6], [15.65, 43.6], [15.65, 40], [16.05, 40],
               [16.05, 44], [14.6, 44]]
    with pytest.raises(ValueError, match="bridge the gap"):
        draw(_on_a_feed({"polygon": hairpin}, {"layer": "B.Cu", "rect": [14.7, 41.5, 15.6, 48]},
                        vias=[{"at": [15.35, 42], "net": "radiator"}]), F0)


@pytest.mark.parametrize(("gap", "width", "taken"), [
    (0.5, 1.0, True), (0.5, 0.6, True), (1.0, 1.0, False), (6.0, 1.0, False), (0.5, 12.0, False)])
def test_a_gap_port_is_as_long_and_wide_as_its_gap(gap, width, taken):
    s = _on_a_feed(
                   copper=[{"role": "ground", "layer": "B.Cu", "rect": [0.5, 0.5, 29.5, 38]},
                           {"role": "radiator", "rect": [8, 43, 14.75, 44]},
                           {"role": "radiator", "rect": [15.25, 43, 22, 44]}],
                   port={"at": [15, 43.5], "gap_mm": gap, "width_mm": width, "direction": "x"})
    if taken:
        draw(s, F0)
    else:
        with pytest.raises(ValueError, match="there is no gap"):
            draw(s, F0)


def test_a_radiator_via_grounds_no_pad_and_lands_in_none():
    s = ifa()
    s["copper"] = [c for c in s["copper"] if not (c["role"] == "ground" and c["layer"] == "F.Cu")]
    s["vias"] = []
    with pytest.raises(ValueError, match="touches no ground"):
        draw(s, F0)
    s = ifa()
    s["copper"].append({"role": "radiator", "layer": "B.Cu",
                        "rect": ["xs-0.4", "g+0.3", "xs+0.4", "g+3"]})
    pad = next(c for c in s["copper"] if c.get("net") == "ground")
    pad["rect"] = ["xs-0.4", "g", "xs+0.4", "g+1.4"]
    s["vias"].append({"at": ["xs", "g+0.9"], "net": "radiator"})
    with pytest.raises(ValueError, match="lands in a pad"):
        draw(s, F0)


def test_an_inverted_l_cut_to_its_board_says_so():
    s = starter("inverted_l", [40, 60], 8, 1.2e9)
    assert "does not resonate" in s["note"]
    with pytest.raises(ValueError, match="'ifa' folds it"):
        starter("inverted_l", [20, 60], 8, 8.665e8)
    assert "note" not in starter("inverted_l", [40, 60], 8, F0)


def test_an_inverted_l_a_little_short_is_not_said_to_need_parts():
    note = starter("inverted_l", [30, 60], 6, 1.9e9)["note"]
    assert "high" in note and "does not resonate" not in note


@pytest.mark.parametrize(("board", "depth", "f0", "sub"), [
    ([14, 80], 30, 1.6e9, "fr4"),
    ([30, 40], 8, 5.5e9, {"base": "fr4", "thickness_mm": 3.2})])
def test_a_starter_with_room_is_drawn(board, depth, f0, sub):
    draw(starter("ifa", board, depth, f0, sub), f0)


def test_a_mitred_corner_may_come_as_near_the_edge_as_it_is_drawn():
    s = ifa()
    s["copper"][-2]["path"] = [["xs", "g+0.5"], ["xs", "top-1.2"], ["xs+1.2", "top"],
                               ["xs+12", "top"]]
    draw(s, F0)


def test_a_radiator_too_near_the_feed_line_or_itself():
    s = ifa()
    s["copper"].append(_radiator(rect=["xs+w/2+0.1", "g+1", "xs+w/2+0.3", "g+2"]))
    with pytest.raises(ValueError, match=r"slot under 0\.2 mm"):
        draw(s, F0)
    s = ifa()
    s["copper"].append(_radiator(width=0.5, path=[[20, 43], [20, 46], [20.6, 46], [20.6, 43]]))
    with pytest.raises(ValueError, match=r"slot under 0\.2 mm"):
        draw(s, F0)


def test_copper_joined_to_nothing_is_named_as_parasitic():
    s = ifa()
    s["copper"].append(_radiator(rect=[20, 43, 25, 44]))
    assert any("copper[" in n and "parasitic" in n for n in draw(s, F0).notes)
    assert not draw(ifa(), F0).notes


def test_distance_between_outlines():
    a = ((0, 0), (1, 0), (1, 1), (0, 1))
    assert distance(a, ((3, 0), (4, 0), (4, 1), (3, 1))) == pytest.approx(2)
    assert distance(a, ((0.2, 0.2), (0.4, 0.2), (0.4, 0.4))) == 0
    assert distance(a, ((1, 0), (2, 0), (2, 1), (1, 1))) == 0


def test_a_path_is_one_outline_that_stays_in_the_copper_that_was_checked():
    s = ifa()
    legs = [p for p in draw(s, F0).of("radiator") if p.item == draw(s, F0).of("radiator")[0].item]
    ring = stroke_outline(legs)
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx((
        min(p.box[0] for p in legs), max(p.box[2] for p in legs),
        min(p.box[1] for p in legs), max(p.box[3] for p in legs)))
    s["copper"].append(_radiator(width=0.5, path=[[15, 43], [25, 43], [18, 46.5]]))
    sharp = [p for p in draw(s, F0).of("radiator") if p.item == f"copper[{len(s['copper']) - 1}]"]
    assert stroke_outline(sharp) is None         # its corner would reach past the checked legs


# --- the starters -----------------------------------------------------------------------

@pytest.mark.parametrize(("name", "board", "depth", "f0"), [
    ("ifa", [30, 50], 8, F0), ("ifa", [40, 80], 15, 915e6), ("loop", [40, 60], 8, F0),
    ("inverted_l", [40, 60], 8, F0), ("element", [60, 100], 12, 830e6)])
def test_a_starter_is_a_board_the_solvers_read_whole(tmp_path, name, board, depth, f0):
    s = starter(name, board, depth, f0)
    made = write_kit_board(draw(s, f0), f0, tmp_path / "a.kicad_pcb")
    model = est.board_model(made["path"], made["port"], f0_hz=f0)
    assert model["omitted"]["counts"] == {} and made["board_mm"] == board
    assert next(iter(tunable(s))) in ("arm", "limb", "span", "wide")     # sets the frequency
    json.dumps(s)


@pytest.mark.parametrize(("name", "board", "depth", "f0", "said"), [
    ("ifa", [12, 40], 4, 830e6, "needs"), ("loop", [20, 40], 8, 915e6, "loop"),
    ("element", [30, 50], 3, F0, "deep"), ("tree", [30, 50], 8, F0, "known")])
def test_a_starter_that_does_not_fit_says_what_it_needs(name, board, depth, f0, said):
    with pytest.raises(ValueError, match=said):
        starter(name, board, depth, f0)


@pytest.mark.parametrize("name", sorted(STARTERS))
def test_a_starter_on_a_thin_film_draws_a_line_that_can_be_etched(tmp_path, name):
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), BRIEF["bands"], starter=name,
                                 board_mm=[40, 60], antenna_depth_mm=10, substrate="flex",
                                 max_solves=0)
    assert out["ok"], out
    assert out["board"]["port"]["width_mm"] == 0.1


@pytest.mark.parametrize(("depth", "f0", "quarter"), [(20, 5.5e9, 10.7), (10, 7e9, 8.4)])
def test_the_ifa_stays_a_quarter_wave_in_a_strip_that_is_deeper(depth, f0, quarter):
    d = draw(starter("ifa", [40, 60], depth, f0), f0)
    height = d.values["top"] - d.values["g"]
    assert height + d.values["arm"] == pytest.approx(quarter, abs=0.2)


def test_every_pad_has_its_own_number_and_all_are_tied(tmp_path):
    s = ifa()
    s["copper"].append(_radiator(rect=[15, 44, 20, 46]) | {"layer": "B.Cu"})
    s["copper"].append(_radiator(rect=[15, 44, 20, 46]))
    s["vias"].append({"at": [17, 45], "net": "radiator"})
    write_kit_board(draw(s, F0), F0, tmp_path / "a.kicad_pcb")
    text = (tmp_path / "a.kicad_pcb").read_text()
    pads = re.findall(r'\(pad "(\d+)"', text)
    assert pads == ["1", "2", "3"]
    assert '(net_tie_pad_groups "1,2,3")' in text


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_drc_is_clean_on_a_starter(tmp_path):
    from silkrein.authoring.project_file import ensure_project_file
    pcb = tmp_path / "a.kicad_pcb"
    write_kit_board(draw(ifa(), F0), F0, pcb)
    ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error",
                    "-o", str(tmp_path / "drc.json"), str(pcb)], check=True, capture_output=True)
    drc = json.loads((tmp_path / "drc.json").read_text())
    assert drc["violations"] == [] and drc["unconnected_items"] == []


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
@pytest.mark.parametrize(("kind", "said"), [
    ("ifa", []), ("loop", []),
    # Nothing on these ties the ground pour to a pad: the ground is half of the antenna.
    ("inverted_l", ["isolated_copper"]), ("element", ["isolated_copper"])])
def test_what_drc_says_of_every_starter(tmp_path, kind, said):
    from silkrein.authoring.project_file import ensure_project_file
    pcb = tmp_path / "a.kicad_pcb"
    write_kit_board(draw(starter(kind, [30, 50], 9.0, F0), F0), F0, pcb)
    ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
    for refill in ([], ["--refill-zones"]):
        subprocess.run(["kicad-cli", "pcb", "drc", *refill, "--format", "json", "--severity-all",
                        "-o", str(tmp_path / "drc.json"), str(pcb)], check=True,
                       capture_output=True)
        drc = json.loads((tmp_path / "drc.json").read_text())
        assert [v["type"] for v in drc["violations"]] == said
        assert all(v["severity"] == "warning" for v in drc["violations"])
        assert drc["unconnected_items"] == []


# --- the tuner ---------------------------------------------------------------------------

LIMITS = {"arm": {"min": 10.0, "max": 28.0}, "tap": {"min": 1.0, "max": 8.0}}


def made_up(values: dict, points: list | None = None) -> dict:
    """A resonator: the arm sets where, the tap how well it is matched."""
    f = np.linspace(min(points or [1.6e9]), max(points or [3.4e9]), 801)     # as EMerge's fit
    f0 = 2.45e9 * 18.0 / values["arm"]
    r = 50 * (values["tap"] / 4.0) ** 2
    z = r * (1 + 1j * 8 * (f / f0 - f0 / f))
    return {"ok": True, "freq_hz": f, "s11": (z - 50) / (z + 50)}


def test_the_tuner_brings_a_far_resonance_into_the_band():
    t = tune.tune([BLE], LIMITS, {"arm": 23.0, "tap": 2.0}, made_up, lambda _v: None,
                  max_solves=12)
    assert t["best"]["met"] and t["stop_reason"] == "goal reached"
    assert t["best"]["values"]["arm"] == pytest.approx(18.0, abs=1.0)
    per_mm = t["sensitivities"]["arm"]["dip_pct"][0]
    assert -7 < per_mm < -4                       # a longer arm is lower: -1/18 a millimetre
    assert t["sensitivities"]["tap"]["z_mid_ohm"][0][0] > 0


def test_every_band_is_solved_at_its_ends_and_middle_however_close():
    bands = [Band(865.6e6, 867.6e6, -10.0), Band(868e6, 868.6e6, -10.0)]
    points = tune.solve_points(bands)
    assert {b.mid_hz for b in bands} | {b.lo_hz for b in bands} <= set(points)
    wide = Band(5.15e9, 7.125e9, -10.0)
    inside = [f for f in tune.solve_points([wide]) if wide.lo_hz <= f <= wide.hi_hz]
    assert max(b / a for a, b in pairwise(inside)) < 1.06


def _two_resonances(v: dict, points: list | None = None) -> dict:
    """The arm and, at 2.7 GHz, the ground."""
    f = made_up(v, points)["freq_hz"]
    f0, r = 2.45e9 * 18 / v["arm"], 50 * (v["tap"] / 4) ** 1.6
    z = r / (1 + 10j * (f / f0 - f0 / f)) + r / (1 + 4j * (f / 2.7e9 - 2.7e9 / f)) + 2
    return {"ok": True, "freq_hz": f, "s11": (z - 50) / (z + 50)}


def test_a_tune_that_gets_stuck_tries_again_from_the_centred_drawing():
    """A start far off its band had the lower cost, and every step after was made from it."""
    def solve(v, points=None):
        f = made_up(v, points)["freq_hz"]
        f0, r = 2.45e9 * 18 / v["arm"], 50 * (v["tap"] / 4) ** 1.6
        z = r / (1 + 6j * (f / f0 - f0 / f)) + r / (1 + 4j * (f / 2.7e9 - 2.7e9 / f)) + 2
        return {"ok": True, "freq_hz": f, "s11": (z - 50) / (z + 50)}
    lim = {"arm": {"min": 8.0, "max": 30.0}, "tap": {"min": 1.2, "max": 10.0}}
    met = [tune.tune([BLE], lim, start, solve, lambda _v: None, max_solves=12)["best"]["met"]
           for start in ({"arm": 13.0, "tap": 6.0}, {"arm": 23.0, "tap": 2.0},
                         {"arm": 17.0, "tap": 3.0})]
    assert all(met)


def test_sensitivities_are_those_of_the_tuned_drawing():
    """Far solves gave a dR of the wrong sign."""
    def solve(v, points=None):
        f = made_up(v, points)["freq_hz"]
        f0 = 2.45e9 * 18 / (v["arm"] + 0.45 * (v["tap"] - 4))
        r = 50 * (v["tap"] / 4) ** 1.6 * 18 / v["arm"]
        z = r / (1 + 12j * (f / f0 - f0 / f)) + 2j * np.pi * f * 1.5e-9
        return {"ok": True, "freq_hz": f, "s11": (z - 50) / (z + 50)}

    def z_mid(v):
        r = solve(v)
        s = np.interp(BLE.mid_hz, r["freq_hz"], r["s11"].real) + 1j * np.interp(
            BLE.mid_hz, r["freq_hz"], r["s11"].imag)
        return 50 * (1 + s) / (1 - s)
    t = tune.tune([BLE], LIMITS, {"arm": 13.0, "tap": 6.0}, solve, lambda _v: None, max_solves=12)
    at = t["best"]["values"]
    assert t["best"]["met"]
    for k in ("arm", "tap"):
        true = (z_mid({**at, k: at[k] + 0.05}) - z_mid({**at, k: at[k] - 0.05})) / 0.1
        said = complex(*t["sensitivities"][k]["z_mid_ohm"][0])
        assert abs(said - true) < 0.5 * abs(true)


def test_a_length_with_little_room_is_tuned_too():
    lim = {**LIMITS, "tap": {"min": 2.0, "max": 2.16}}
    t = tune.tune([BLE], lim, {"arm": 18.0, "tap": 2.08}, made_up, lambda _v: None, max_solves=8)
    assert "tap" in t["sensitivities"]


def test_a_drawing_that_holds_the_bar_behind_its_parts_is_not_passed_over_for_one_that_does_not():
    got = iter([(-0.61, True)] + 9 * [(-0.6, False)])
    t = tune.tune([BLE], LIMITS, {"arm": 18.0, "tap": 7.5}, made_up, lambda _v: None,
                  max_solves=4, matched=lambda _f, _s: next(got))
    assert len(t["rows"]) > 1 and t["best"] is t["rows"][0]


def test_the_end_of_the_sweep_is_not_a_resonance():
    lim = {"arm": {"min": 27.0, "max": 34.0}, "tap": LIMITS["tap"]}
    t = tune.tune([BLE], lim, {"arm": 32.0, "tap": 4.0}, made_up, lambda _v: None, max_solves=5)
    seen = [r["bands"][0]["dip_hz"] for r in t["rows"]]
    assert seen[0] is None and 1.68e9 not in seen
    assert t["sensitivities"]["arm"]["dip_pct"] == [None]


def test_no_solve_repeats_another():
    for start in ({"arm": 13.0, "tap": 6.0}, {"arm": 23.0, "tap": 2.0}):
        t = tune.tune([Band(2.4e9, 2.4835e9, -40.0)], LIMITS, start, made_up, lambda _v: None,
                      max_solves=20)
        at = [r["values"] for r in t["rows"]]
        assert all(max(abs(a[k] - b[k]) for k in a) >= 0.029
                   for i, a in enumerate(at) for b in at[:i])


def test_the_tuner_keeps_to_the_limits_and_the_solves_it_may_use():
    lim = {**LIMITS, "arm": {"min": 20.0, "max": 28.0}}
    t = tune.tune([BLE], lim, {"arm": 23.0, "tap": 2.0}, made_up, lambda _v: None, max_solves=5)
    assert len(t["rows"]) <= 5 and not t["best"]["met"]
    assert all(20 <= r["values"]["arm"] <= 28 for r in t["rows"])


def test_the_tuner_never_solves_a_drawing_that_cannot_be_built():
    def check(v):
        if v["tap"] > 2.6:
            raise ValueError("no")
    t = tune.tune([BLE], LIMITS, {"arm": 19.0, "tap": 2.0}, made_up, check, max_solves=8)
    assert max(r["values"]["tap"] for r in t["rows"]) <= 2.6


def test_a_solve_that_fails_ends_the_tune_and_keeps_what_there_is():
    calls = []

    def solve(v):
        calls.append(v)
        return made_up(v) if len(calls) < 3 else {"ok": False, "error": "out of memory"}
    t = tune.tune([BLE], LIMITS, {"arm": 23.0, "tap": 2.0}, solve, lambda _v: None)
    assert len(t["rows"]) == 2 and "out of memory" in t["stop_reason"]
    with pytest.raises(RuntimeError, match="broken"):
        tune.tune([BLE], LIMITS, {"arm": 23.0, "tap": 2.0},
                  lambda _v: {"ok": False, "error": "broken"}, lambda _v: None)


# --- the tool ----------------------------------------------------------------------------

@pytest.fixture
def solver(monkeypatch):
    """:func:`made_up` in EMerge's place, on the board that was written."""
    seen = []

    def solve(model, *, f0_hz, mesh, points_hz, also_hz):
        x0, _y0, x1, _y1 = _box(model)
        seen.append((x1 - x0, mesh))
        r = made_up({"arm": x1 - x0, "tap": 4.0}, points_hz)
        z = 50 * (1 + r["s11"]) / (1 - r["s11"])
        eff = {"radiation_efficiency": 0.9, "total_efficiency": 0.85}
        return {"ok": True, "freq_hz": r["freq_hz"].tolist(), "re": z.real.tolist(),
                "im": z.imag.tolist(), "efficiency": eff, "efficiency_also": [eff] * len(also_hz),
                "size": {"tets": 1}, "engine_version": "made up"}

    def _box(model):
        pts = [p for ly in model["layers"] if ly["name"] == "F.Cu"
               for q in (*ly["top"], *ly["base"], *ly["pads"]) for p in q["outer"] if p[1] > 47]
        return (min(p[0] for p in pts), 0, max(p[0] for p in pts), 0)
    monkeypatch.setattr(est, "emerge_solve", solve)
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": True})
    return seen


def test_the_tool_tunes_the_board_it_writes(solver, tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    out = tool.construct_antenna(str(pcb), max_solves=8, **BRIEF)
    assert out["ok"] and out["met"] and out["is_verdict"] is False
    assert len(out["history"]) == len(solver) <= 8
    band = out["bands"][0]
    assert band["worst_db"] <= -10 and band["q"] > 0 and band["total_efficiency"] == 0.85
    assert out["matched"]["parts"] and set(out["if_shifted"]) == {"-2 %", "+2 %"}
    assert out["drawing"]["params"]["arm"]["value"] == out["values"]["arm"]
    assert "openems_antenna_gate(" in out["next"][-2] and str(pcb) in out["next"][-2]
    side = json.loads((tmp_path / "a.antenna_result.json").read_text())
    assert side["schema"] == "silkrein.constructed_antenna/1" and side["met"]
    assert (tmp_path / "a.antenna_solved.s1p").is_file()
    assert band["met_by_shape"] and band["expected_error"]["n"] and not out["at_limit"]


def test_a_plate_too_short_to_be_a_trace_has_no_measured_error(tmp_path):
    """A 16 mm plate at 829 MHz was given the error of the one 915 MHz trace on the bench."""
    def error(board, depth, f0=829e6):
        port = write_kit_board(draw(starter("element", board, depth, f0), f0), f0, pcb)["port"]
        return tool._error(est.board_model(pcb, port, f0_hz=f0), f0)
    pcb = tmp_path / "a.kicad_pcb"
    assert error([30, 60], 4) == {"structure_class": "trace_sub_ghz+unmeasured_arm", "n": 0}
    assert error([60, 125], 14)["n"] == 1


def test_a_drawing_of_many_pieces_says_what_the_solve_left_out(solver, tmp_path, monkeypatch):
    """From ``ROUTED_PIECES`` on the solver drops detail over the ground, and no bench board
    has such copper: its error is not known."""
    plain = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), max_solves=1, **BRIEF)
    assert plain["bands"][0]["expected_error"]["n"]
    assert not any("left out" in n for n in plain["notes"])
    solve = est.emerge_solve
    monkeypatch.setattr(est, "ROUTED_PIECES", 1)
    monkeypatch.setattr(est, "emerge_solve", lambda *a, **k: {
        **solve(*a, **k), "left_out": "7 pads and tracks were left out"})
    out = tool.construct_antenna(str(tmp_path / "b.kicad_pcb"), max_solves=1, **BRIEF)
    assert any(n.startswith("7 pads and tracks were left out") for n in out["notes"])
    error = out["bands"][0]["expected_error"]
    assert error["n"] == 0 and "routed" in error["structure_class"]
    assert any("error here is not known" in n for n in out["notes"])


def test_a_solve_that_fails_on_the_way_is_said_first_and_blames_no_length(
        solver, tmp_path, monkeypatch):
    solve, calls = est.emerge_solve, []

    def third_fails(*a, **k):
        calls.append(1)
        return {"ok": False, "error": "no memory"} if len(calls) == 3 else solve(*a, **k)
    monkeypatch.setattr(est, "emerge_solve", third_fails)
    brief = {**BRIEF, "bands": [{"band_hz": [2.4e9, 2.4835e9], "s11_max_db": -30}]}
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), max_solves=8, **brief)
    assert out["ok"] and not out["met"] and len(out["history"]) == 2 and out["never_moved"]
    assert out["notes"][0].startswith("a solve failed: ") and "no memory" in out["notes"][0]
    assert not any("never moved" in n for n in out["notes"])


def test_the_tuned_spec_draws_the_same_board_again(solver, tmp_path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    out = tool.construct_antenna(str(a), max_solves=4, **BRIEF)
    again = tool.construct_antenna(str(b), BRIEF["bands"], drawing=out["drawing"], max_solves=0)
    assert again["values"] == out["values"]
    poly = r"\(fp_poly .*"
    assert re.findall(poly, a.read_text()) == re.findall(poly, b.read_text())
    # the sidecar of a run is a drawing too
    third = tool.construct_antenna(str(b), BRIEF["bands"], drawing=out["result_file"], max_solves=0)
    assert third["values"] == out["values"]


def test_without_solving_it_says_so(tmp_path):
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), max_solves=0, **BRIEF)
    assert out["ok"] and not out["met"] and out["history"] == []
    assert out["stop_reason"].startswith("not solved") and out["notes"][0].startswith("NOT SOLVED")


def test_a_board_already_there_is_kept(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text("(kicad_pcb mine)")
    out = tool.construct_antenna(str(pcb), max_solves=0, **BRIEF)
    kept = [p for p in tmp_path.iterdir() if "replaced" in p.name]
    assert out["replaced"] and kept and kept[0].read_text() == "(kicad_pcb mine)"


def test_two_close_bands_each_get_their_efficiency(solver, tmp_path):
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"),
                                 [[865.6e6, 867.6e6], [868e6, 868.6e6]], starter="ifa",
                                 board_mm=[60, 120], antenna_depth_mm=15, max_solves=1)
    assert out["ok"] and [b["total_efficiency"] for b in out["bands"]] == [0.85, 0.85]


def test_for_the_matched_goal_met_is_behind_the_parts(solver, tmp_path):
    """``inverted_l`` misses the bar bare and holds it behind a pi: that is what was asked."""
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), BRIEF["bands"],
                                 starter="inverted_l", board_mm=[40, 60], antenna_depth_mm=10,
                                 goal="matched", max_solves=4)
    row = out["bands"][0]
    assert row["met_with_parts"] == (out["matched"]["s11_worst_db"] <= -10) == out["met"]
    assert "matched" in out["next"][0] or "matched" in out["next"][1]


def test_shifted_figures_speak_of_what_was_asked(solver, tmp_path):
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), BRIEF["bands"],
                                 starter="inverted_l", board_mm=[40, 60], antenna_depth_mm=10,
                                 goal="matched", max_solves=1)
    assert out["met"] and not out["bands"][0]["met_by_shape"]
    assert not out["history"][0]["met_by_shape"]
    # the board has no such parts on it: neither reader of a verdict takes it for a pass
    assert out["met_by_shape"] is False and judge("construct_antenna", out)[2] == 3
    assert read_instead("construct_antenna", "ok") == "met_by_shape"
    f = np.linspace(1.68e9, 3.35e9, 801)
    z = 8 + 2j * np.pi * f * 1.2e-9
    rig, span = matching.matching_rig(1.53, 4.4), [[2.4e9, 2.4835e9]]
    got = matching.match_reading(f, z, span, rig, [-10.0], shifts=(-0.02, 0.02))
    assert max(v[0] for v in got["shifted_s11_by_band_db"]) < -10


def test_the_parts_that_hold_every_bar_come_first():
    f = np.linspace(1.2e9, 3.4e9, 801)
    z = 51 / (1 + 12.1j * (f / 1.914e9 - 1.914e9 / f)) + 29.3 / (
        1 + 5.36j * (f / 2.515e9 - 2.515e9 / f)) + 3
    spans, bars = [[1.71e9, 1.88e9], [2.4e9, 2.4835e9]], [-6.0, -14.0]
    rig = matching.matching_rig(1.53, 4.4)
    free, held = (matching.match_reading(f, z, spans, rig, b) for b in (None, bars))
    assert free["s11_by_band_db"][1] > -14
    assert all(v <= b for v, b in zip(held["s11_by_band_db"], bars, strict=True))
    assert held["delivered_worst_db"] > free["delivered_worst_db"] - 0.2


def test_every_network_is_looked_at_before_the_bar_is_called_missed():
    f = np.linspace(1.68e9, 3.35e9, 801)
    z = 174.5 / (1 + 21.9j * (f / 2.38326e9 - 2.38326e9 / f)) + 2 + 2j * np.pi * f * 1.512e-9
    got = matching.match_reading(f, z, [[2.4e9, 2.4835e9]], matching.matching_rig(1.53, 4.5),
                                 [-10.0])
    assert got["s11_worst_db"] <= -10


def test_the_call_for_matching_parts_carries_the_bar(solver, tmp_path):
    drawing = ifa()
    drawing["params"]["arm"] = 11.0
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), [
        {"band_hz": [2.4e9, 2.4835e9], "s11_max_db": -6}], drawing=drawing, max_solves=1)
    call = next(n for n in out["next"] if n.startswith("tune_antenna_match("))
    assert "bar_db=-6)" in call


def test_another_synthesizer_keeps_the_constructed_antennas_record(solver, tmp_path):
    from silkrein.em.openems.dual_band_tool import synthesize_dual_band_antenna
    pcb = tmp_path / "a.kicad_pcb"
    tool.construct_antenna(str(pcb), max_solves=1, **BRIEF)
    record = (tmp_path / "a.antenna_result.json").read_bytes()
    pcb.rename(tmp_path / "best.kicad_pcb")
    out = synthesize_dual_band_antenna(str(pcb), [30, 50], 8, max_solves=0)
    assert out["ok"] and len(out["replaced"]["files"]) == 2
    assert (tmp_path / "a.replaced-1.antenna_result.json").read_bytes() == record
    assert not (tmp_path / "a.antenna_solved.s1p").exists()      # it is of the other antenna


def test_the_records_of_a_board_that_was_renamed_are_kept(solver, tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    tool.construct_antenna(str(pcb), max_solves=1, **BRIEF)
    sweep = (tmp_path / "a.antenna_solved.s1p").read_bytes()
    pcb.rename(tmp_path / "best.kicad_pcb")
    (tmp_path / "a.replaced-1.antenna_solved.s1p").write_text("MINE")
    out = tool.construct_antenna(str(pcb), max_solves=0, **BRIEF)
    assert (tmp_path / "a.replaced-1.antenna_solved.s1p").read_text() == "MINE"
    assert (tmp_path / "a.replaced-2.antenna_solved.s1p").read_bytes() == sweep
    assert len(out["replaced"]["files"]) == 2
    tool.construct_antenna(str(pcb), max_solves=0, **BRIEF)      # now with a board there
    assert (tmp_path / "a.replaced-1.antenna_solved.s1p").read_text() == "MINE"


def test_a_limit_the_tune_ran_into_is_named_also_when_it_started_there(solver, tmp_path):
    drawing = ifa()
    drawing["params"]["arm"] = {"value": 17.12344, "min": 12.0, "max": 17.12344}
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), BRIEF["bands"], drawing=drawing,
                                 max_solves=6)
    assert out["ok"] and out["at_limit"] == ["arm"]
    assert out["values"]["arm"] == 17.1234


def test_a_redrawn_board_does_not_keep_the_old_boards_sweep(solver, tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    tool.construct_antenna(str(pcb), max_solves=1, **BRIEF)
    old = (tmp_path / "a.antenna_solved.s1p").read_bytes()
    out = tool.construct_antenna(str(pcb), max_solves=0, **{**BRIEF, "starter": "loop"})
    assert not (tmp_path / "a.antenna_solved.s1p").exists()
    assert (tmp_path / "a.replaced-1.antenna_solved.s1p").read_bytes() == old
    assert any("antenna_solved" in f for f in out["replaced"]["files"])


def test_a_fault_after_the_solves_leaves_the_board_that_was_there(solver, monkeypatch, tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text("(kicad_pcb mine)")

    def broken(*_a, **_k):
        msg = "late"
        raise RuntimeError(msg)
    monkeypatch.setattr(tool, "match_reading", broken)
    out = tool.construct_antenna(str(pcb), max_solves=1, **BRIEF)
    assert out == {"ok": False, "error": "late"}
    assert pcb.read_text() == "(kicad_pcb mine)" and len(list(tmp_path.iterdir())) == 1


def test_a_thin_laminate_has_no_measured_error(solver, tmp_path):
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), max_solves=1, **{
        **BRIEF, "substrate": {"base": "fr4", "thickness_mm": 0.2}})
    assert out["bands"][0]["expected_error"] == {"structure_class": "trace+film", "n": 0}
    assert any("is not known" in n for n in out["notes"])


@pytest.mark.parametrize(("kw", "said"), [
    ({"bands": []}, "bands"), ({"bands": [{"band_hz": [2.5e9, 2.4e9]}]}, "bands[0]"),
    ({"bands": [{"band_hz": [2.4e9, 2.5e9], "s11_max_db": 3}]}, "s11_max_db"),
    ({"bands": [[2.4e9, 2.5e9], [2.45e9, 2.6e9]]}, "overlap"),
    ({"bands": [{"band_hz": [2.4e9, 2.5e9], "bar": 1}]}, "unknown"),
    ({"starter": None}, "either drawing or starter"),
    ({"drawing": {}}, "either drawing or starter"),
    ({"starter": "tree"}, "unknown starter"), ({"antenna_depth_mm": 45}, "antenna_depth_mm"),
    ({"board_mm": None}, "board_mm"), ({"tune": ["nose"]}, "tunable"), ({"goal": "loud"}, "goal"),
    ({"max_solves": 99}, "max_solves"), ({"out_pcb": "a.txt"}, "out_pcb"),
])
def test_a_bad_request_is_refused_and_nothing_is_written(tmp_path, kw, said):
    out = tool.construct_antenna(**{"out_pcb": str(tmp_path / "a.kicad_pcb"), "max_solves": 0,
                                    **BRIEF, **kw})
    assert not out["ok"] and said in out["error"]
    assert not list(tmp_path.iterdir())


def test_without_the_solver_it_says_what_to_install(monkeypatch, tmp_path):
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": False, "why": "no EMerge"})
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), **BRIEF)
    assert not out["ok"] and "no EMerge; max_solves=0" in out["error"]


# --- the plan ----------------------------------------------------------------------------

def test_the_band_a_resonance_holds_is_the_closed_forms():
    """One resonance, the reference chosen for the widest band: Lopez's formula."""
    f = np.linspace(0.6e9, 1.4e9, 801)
    for r, q in ((20.0, 20.0), (90.0, 12.0)):
        z = r * (1 + 1j * q * (f / 1e9 - 1e9 / f))
        for bar in (-10.0, -6.0):
            got = antenna_strip.held(f, z, bar)
            assert got["alone"] == pytest.approx(antenna_strip.bandwidth_match(q, bar), rel=0.05)
            assert got["with_parts"] > 1.8 * got["alone"]


def test_the_band_grows_where_the_bar_is_lower_and_ends_with_the_solved_sizes():
    def at(ground, depth, f, bar=-10.0):
        return antenna_strip.strip_band(ground, depth, f, bar)
    alone = [at([80, 50], 12, 9e8, b)["alone"] for b in (-6.0, -8.0, -10.0)]
    assert alone == sorted(alone, reverse=True) and len(set(alone)) == 3
    # beyond the two bars solved it says which one it speaks for
    assert at([80, 50], 12, 9e8, -15.0) == at([80, 50], 12, 9e8)
    assert at([80, 50], 12, 9e8, -15.0)["bar_db"] == -10.0
    assert at([42, 30], 8, 2.44e9)["inside"]
    for ground, depth in (([600, 30], 8), ([42, 400], 8), ([42, 30], 1), ([42, 30], 30),
                          ([10, 30], 8)):
        assert not at(ground, depth, 2.44e9)["inside"]


def test_the_study_data_says_what_its_average_misses():
    """The error in the file is that of a board foretold by the others, worked out again here."""
    doc = antenna_strip._doc()
    y = np.array(doc["points"])[:, 3:]
    assert doc["boards"] == len(y) >= 29
    for way, cols in (("alone", [0, 2]), ("with_parts", [1, 3])):
        miss = np.concatenate([[y[i, c] - np.delete(y[:, c], i).mean() for i in range(len(y))]
                               for c in cols])
        assert doc["left_out_factor"][way]["p90"] == pytest.approx(
            math.exp(np.percentile(np.abs(miss), 90)), abs=0.02)
    got = antenna_strip.strip_band([42, 30], 8, 2.44e9, -10.0)
    assert got["alone"] == pytest.approx(math.exp(y[:, 0].mean()))
    assert got["with_parts"] == pytest.approx(math.exp(y[:, 1].mean()))


def test_the_plan_does_not_pretend_to_rank_outlines():
    """An earlier plan named a strip depth that would do; the boards did not support it."""
    rows = [antenna_plan.plan_antenna([30, 50], [[2.4e9, 2.7e9]], d)
            for d in (6, 10)]
    assert rows[0]["bands"][0]["holds_pct"] == rows[1]["bands"][0]["holds_pct"]
    assert all("it_takes" not in r["bands"][0] for r in rows)
    assert any("solve both sizes" in n for n in rows[0]["notes"])


def test_an_easy_board_gets_a_trace_and_a_hard_one_says_why_not():
    easy = antenna_plan.plan_antenna([30, 50], [[2.4e9, 2.4835e9]], 8)
    assert easy["ok"] and easy["bands"][0]["shape_alone"] != antenna_plan.NO
    assert "starter='ifa'" in easy["next"][0] and "goal" not in easy["next"][0]
    assert any(o["antenna"].startswith("ceramic") for o in easy["options"])
    hard = antenna_plan.plan_antenna([60, 125], [[698e6, 960e6]], 14)
    row = hard["bands"][0]
    assert row["shape_alone"] == antenna_plan.NO
    assert row["holds_pct"]["alone"] < row["asked_pct"]
    assert any("starter 'ifa'" in o["antenna"] for o in hard["ruled_out"])


def test_the_error_says_which_boards_it_does_not_count():
    error = antenna_plan.plan_antenna([30, 50], [[2.4e9, 2.4835e9]], 8)["method_error"]
    assert (error["boards"], error["unmatched_left_out"]) == (29, 10)
    assert set(error["cut_boards"]) == {"-10 dB", "-6 dB"}


def test_each_way_is_called_with_its_own_error(monkeypatch):
    asked = 100 / math.sqrt(2400 * 2500)
    monkeypatch.setattr(antenna_plan, "band_error", dict)
    for holds, calls in ((1.35, (antenna_plan.CLOSE, antenna_plan.FITS)),
                         (0.75, (antenna_plan.CLOSE, antenna_plan.NO))):
        _holds(monkeypatch, lambda _f, h=holds: h * asked)
        row = antenna_plan.plan_antenna([30, 50], [[2.4e9, 2.5e9]], 8)["bands"][0]
        assert (row["shape_alone"], row["shape_and_parts"]) == calls


def test_no_call_is_made_where_no_board_was_solved():
    """A bar of -15 dB read "fits" for a band that a third of the solved boards miss there."""
    def plan(board, band, depth, bar):
        return antenna_plan.plan_antenna(board, [{"band_hz": band, "s11_max_db": bar}], depth)
    def calls(out):
        return {out["bands"][0][k] for k in ("shape_alone", "shape_and_parts")}
    ble = [2.42e9, 2.46e9]
    assert calls(plan([30, 50], ble, 8, -10)) == {antenna_plan.FITS}
    strict = plan([30, 50], ble, 8, -15)
    assert calls(strict) == {antenna_plan.CLOSE} and strict["bands"][0]["holds_at_db"] == -10
    assert any("no board was solved for -15 dB" in n for n in strict["notes"])
    # what does not fit at the bar solved does not at a stricter one, nor turn "no" at an easier one
    wide = [1.9e9, 3.15e9]
    assert calls(plan([40, 60], wide, 10, -15)) == {antenna_plan.NO}
    assert any("than small boards hold" in n for n in plan([40, 60], wide, 10, -15)["notes"])
    assert antenna_plan.NO not in calls(plan([40, 60], wide, 10, -3))
    for board, depth in (([30, 60], 20), ([300, 300], 8)):
        for band in (ble, wide):
            out = plan(board, band, depth, -10)
            assert calls(out) == {antenna_plan.CLOSE}
            assert any("outside the solved boards" in n for n in out["notes"])


def test_two_bands_name_the_tool_made_for_them():
    out = antenna_plan.plan_antenna([30, 50], [[2.4e9, 2.4835e9], [5.15e9, 5.85e9]], 8)
    call = next(o["call"] for o in out["options"] if "synthesize_dual_band" in o["call"])
    assert "antenna_depth_mm=8" in call and "high_band_hz=[5150000000.0, 5850000000.0]" in call
    assert len(out["bands"]) == 2


_OFF = {"alone": 1.5, "with_parts": 1.2}


def _holds(monkeypatch, alone, parts=None):
    monkeypatch.setattr(antenna_plan, "strip_band", lambda _g, _d, f, bar: {"bar_db": bar,
        "alone": alone(f), "with_parts": (parts or alone)(f), "error_factor": _OFF, "inside": True})
    monkeypatch.setattr(antenna_plan, "band_error", dict)


def test_the_dual_band_trace_is_offered_only_where_its_tool_takes_the_board(monkeypatch):
    bands = [[2.4e9, 2.4835e9], [5.15e9, 5.85e9]]
    _holds(monkeypatch, lambda f: 0.05 if f < 3e9 else 0.2)
    for depth, taken in ((4, False), (8, True)):
        out = antenna_plan.plan_antenna([30, 50], bands, depth)
        assert any("dual_band" in o["call"] for o in out["options"]) is taken
    _holds(monkeypatch, lambda _f: 0.02, lambda _f: 0.5)         # nothing without parts
    out = antenna_plan.plan_antenna([30, 50], bands, 8)
    assert not any(o["parts"] == "none" for o in out["options"])


def test_two_close_bands_are_one_to_one_resonance(monkeypatch):
    _holds(monkeypatch, lambda _f: 0.034)
    out = antenna_plan.plan_antenna([60, 120], [[865.6e6, 867.6e6], [868e6, 868.6e6]], 15)
    assert "starter='ifa'" in out["next"][0] and "goal" not in out["next"][0]
    out = antenna_plan.plan_antenna([60, 120], [[8.6e8, 8.7e8], [9.6e8, 9.7e8]], 15)
    assert any("second arm" in o["why"] for o in out["ruled_out"])


def test_bands_far_apart_are_not_given_to_one_resonance():
    """The span's middle lay outside the solved boards, which had counted as a maybe."""
    for board, depth, bands in (([70, 150], 8, [[2.4e9, 2.4835e9], [5.925e9, 7.125e9]]),
                                ([100, 160], 10, [[1.55e9, 1.61e9], [5.15e9, 5.85e9]])):
        out = antenna_plan.plan_antenna(board, bands, depth)
        assert not any(o["parts"] == "none" and "starter 'ifa'" in o["antenna"]
                       for o in out["options"])
        assert any("second arm" in o["why"] for o in out["ruled_out"])


def test_an_easier_board_does_not_lose_the_trace_with_parts(monkeypatch):
    for alone in (0.035, 0.2):
        _holds(monkeypatch, lambda _f, a=alone: a, lambda _f: 0.2)
        out = antenna_plan.plan_antenna([40, 60], [[1.71e9, 1.75e9], [2.4e9, 2.4835e9]], 10)
        assert any("'ifa'" in o["antenna"] and o["parts"] != "none" for o in out["options"])


def test_nothing_is_offered_that_the_bands_row_rules_out(monkeypatch):
    """No option contradicts the row, and every trace offered can be drawn."""
    monkeypatch.setattr(antenna_plan, "band_error", dict)
    for alone in (0.005, 0.02, 0.035, 0.1):
        for more in (1, 2, 8):
            monkeypatch.setattr(antenna_plan, "strip_band", lambda *g, a=alone, m=more: {
                "bar_db": g[3], "alone": a, "with_parts": a * m, "error_factor": _OFF,
                "inside": True})
            for depth in (2.5, 8.0):
                out = antenna_plan.plan_antenna([30, 50], [[2.4e9, 2.4835e9]], depth)
                row = out["bands"][0]
                if row["shape_and_parts"] == antenna_plan.NO:
                    assert not out["options"] and not out["next"]
                for o in out["options"]:
                    if not o["call"].startswith("construct_antenna"):
                        continue
                    way = "shape_and_parts" if "goal" in o["call"] else "shape_alone"
                    assert depth >= 3 and row[way] != antenna_plan.NO
                    if "'ifa'" in o["call"]:
                        assert o["says"] == row[way]
                    else:
                        assert o["says"] == antenna_plan.CLOSE


@pytest.mark.parametrize("kw", [{"board_mm": [30]}, {"antenna_depth_mm": 48}, {"bands": "2.4GHz"},
                                {"substrate": "cheese"}])
def test_a_plan_refuses_what_it_cannot_read(kw):
    out = antenna_plan.plan_antenna(**{"board_mm": [30, 50], "bands": [[2.4e9, 2.5e9]],
                                       "antenna_depth_mm": 8, **kw})
    assert not out["ok"] and out["error"]


# --- the server and the solver -------------------------------------------------------------

def test_the_server_registers_them():
    from silkrein.server.tools import antenna
    fns = {f.__name__: f for f in antenna._TOOLS}
    assert fns["construct_antenna"].one_solve_at_a_time
    for name in ("construct_antenna", "plan_antenna"):
        assert len(fns[name].__doc__) <= 2000
    assert set(STARTERS) == {"ifa", "loop", "inverted_l", "element"}


@pytest.mark.openems
@pytest.mark.skipif(not est.emerge_status()["available"], reason="no EMerge on this machine")
def test_the_ifa_starter_solved_for_real(tmp_path):
    out = tool.construct_antenna(str(tmp_path / "a.kicad_pcb"), max_solves=1, **BRIEF)
    assert out["ok"] and 2.0e9 < out["history"][0]["dip_hz"][0] < 2.9e9
