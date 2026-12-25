"""#688 — a length match compares pad-to-pad routes, not the copper on the nets.

``analyze_length_match`` summed every track of a net, so a leg that stopped 2 mm
short of its pad matched as soon as 2 mm of orphan copper lay elsewhere. And
``nets[].length_class: "matched"`` built a class no rule or router read, silently.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from silkrein.authoring.authoring import build_project
from silkrein.core.analysis.length_match import analyze_length_match
from silkrein.core.analysis.net_route_path import RoutePath, net_route_path
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.route.autorouter.length_match import _retry_holds
from silkrein.server import design_review_rows as rows
from silkrein.server.design_review_table import Review

NETS = {"D_P": 1, "D_N": 2}


def _pad(ref, x, y, net, size=0.6, kind="smd", layers='"F.Cu"', number="1"):
    drill = "(drill 0.3)" if kind == "thru_hole" else ""
    return (f'(footprint "t:P" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}" '
            f'(at 0 0) (layer "F.Fab")) (pad "{number}" {kind} rect (at 0 0) (size {size} {size}) '
            f'{drill} (layers {layers}) (net {NETS[net]} "{net}")))')


def _seg(x0, y0, x1, y1, net, layer="F.Cu", width=0.2):
    return (f'(segment (start {x0} {y0}) (end {x1} {y1}) (width {width}) (layer "{layer}") '
            f"(net {NETS[net]}))")


def _via(x, y, net, ends=("F.Cu", "B.Cu")):
    return (f'(via (at {x} {y}) (size 0.5) (drill 0.3) (layers "{ends[0]}" "{ends[1]}") '
            f"(net {NETS[net]}))")


def _zone(net, attr=""):
    return (f'(zone (net {NETS[net]}) (net_name "{net}") (layer "F.Cu") {attr} (polygon (pts '
            "(xy 15 13) (xy 18 13) (xy 18 15) (xy 15 15))))")


STACK = ('(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.04)) '
         '(layer "d1" (type "prepreg") (thickness 0.2) (epsilon_r 4.4)) '
         '(layer "In1.Cu" (type "copper") (thickness 0.02)) '
         '(layer "d2" (type "core") (thickness 1.0) (epsilon_r 4.4)) '
         '(layer "In2.Cu" (type "copper") (thickness 0.02)) '
         '(layer "d3" (type "prepreg") (thickness 0.2) (epsilon_r 4.4)) '
         '(layer "B.Cu" (type "copper") (thickness 0.04))))')

#: ``D_P`` is one 14 mm run between two pads; ``D_N`` has its two pads 14 mm apart.
GOOD = [_pad("J1", 10, 10, "D_P"), _pad("U1", 24, 10, "D_P"), _seg(10, 10, 24, 10, "D_P")]
PADS_N = [_pad("J2", 10, 14, "D_N"), _pad("U2", 24, 14, "D_N")]


def _board(tmp_path: Path, *items, stack="") -> Path:
    path = tmp_path / "b.kicad_pcb"
    layers = " ".join(f'({i} "{ly}" signal)' for i, ly in enumerate(
        ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")))
    path.write_text("\n".join([
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))',
        f"(layers {layers})", stack, '(net 0 "")',
        *(f'(net {i} "{n}")' for n, i in NETS.items()), *GOOD, *items, ")"]))
    return path


def _match(pcb: Path, **kw) -> dict:
    return analyze_length_match(pcb, {"d": ["D_P", "D_N"]}, **{"tolerance_mm": 0.1, **kw})


def _path(tmp_path: Path, *items, stack="") -> RoutePath | str:
    from silkrein.core.analysis.board_stackup import resolve_board_stackup
    pcb = _board(tmp_path, *items, stack=stack)
    return net_route_path(_parse_pcb(pcb), 2, resolve_board_stackup(pcb).layers if stack else ())


# --- the defect ---------------------------------------------------------------

def test_the_open_net_of_the_issue_is_not_checked(tmp_path):
    """14 mm of copper on both nets, and one of them is open."""
    pcb = _board(tmp_path, *PADS_N, _seg(10, 14, 22, 14, "D_N"), _seg(30, 20, 32, 20, "D_N"))
    rep = _match(pcb)
    assert rep["all_matched"] is None and rep["groups"] == []
    (row,) = rep["not_checked"]
    assert row["group"] == "d" and row["net"] == "D_N"
    assert "not connected" in row["why"] and "U2.1" in row["why"] and "J2.1" in row["why"]
    assert row["why"] in rep["warnings"]
    review = rows.length_match(Review(sch=None, pcb=pcb))
    assert review["status"] == "not_assessed" and "not connected" in review["reason"]


def test_a_routed_pair_still_matches_and_misses(tmp_path):
    rep = _match(_board(tmp_path, *PADS_N, _seg(10, 14, 24, 14, "D_N")))
    assert rep["all_matched"] is True and rep["not_checked"] == []
    assert [leg["length_mm"] for leg in rep["groups"][0]["legs"]] == [14.0, 14.0]
    assert "via_count" not in rep["groups"][0]["legs"][0]
    detour = [_seg(10, 14, 10, 16, "D_N"), _seg(10, 16, 24, 16, "D_N"), _seg(24, 16, 24, 14, "D_N")]
    rep = _match(_board(tmp_path, *PADS_N, *detour))
    assert rep["all_matched"] is False and rep["groups"][0]["length_spread_mm"] == 4.0


def test_no_tolerance_is_said(tmp_path):
    rep = _match(_board(tmp_path, *PADS_N, _seg(10, 14, 24, 14, "D_N")), tolerance_mm=None)
    assert rep["all_matched"] is None and rep["groups"][0]["matched"] is None
    assert ["no tolerance" in n["why"] for n in rep["not_checked"]] == [True]
    assert any("no tolerance" in w for w in rep["warnings"])


# --- what has no single path --------------------------------------------------

RUN = _seg(10, 14, 24, 14, "D_N")


@pytest.mark.parametrize(("items", "said"), [
    ([*PADS_N, RUN, _seg(16, 14, 16, 18, "D_N")], "branches at (16, 14)"),      # T on a run
    ([*PADS_N, RUN, _seg(16, 14.08, 16, 18, "D_N")], "branches at"),   # off the centreline
    ([*PADS_N, _seg(10, 14, 16, 14, "D_N"), _seg(16, 14, 24, 14, "D_N"),
      _seg(16, 14, 16, 18, "D_N")], "branches at (16, 14)"),
    ([*PADS_N, _pad("U3", 16, 18, "D_N"), RUN, _seg(16, 14, 16, 18, "D_N")], "branches at"),
    ([*PADS_N, RUN, _via(16, 14, "D_N"), _seg(16, 14, 16, 18, "D_N", "B.Cu")], "branches at"),
    ([*PADS_N, RUN, _seg(24, 14, 28, 14, "D_N")], "dead end at (28, 14)"),
    ([*PADS_N, RUN, _seg(10, 14, 10, 17, "D_N"), _seg(10, 17, 24, 17, "D_N"),
      _seg(24, 17, 24, 14, "D_N")], "loop"),
    ([*PADS_N, RUN, _zone("D_N")], "copper pour"),
    ([PADS_N[0], RUN], "only one pad"),
    ([*PADS_N], "unrouted"),
    ([*PADS_N, _seg(10, 14, 16, 14, "D_N"), _seg(16, 14, 24, 14, "D_N", "B.Cu")],
     "not connected"),                                                        # no via
    ([_seg(10, 14, 16, 14, "D_N"), _seg(18, 14, 24, 14, "D_N")], "2 separate pieces"),
])
def test_a_leg_with_no_single_path_says_why(tmp_path, items, said):
    why = _path(tmp_path, *items)
    assert isinstance(why, str) and said in why
    rep = _match(_board(tmp_path, *items), tolerance_mm=1000.0)
    assert rep["all_matched"] is None and said in rep["not_checked"][0]["why"]


# --- what has one -------------------------------------------------------------

@pytest.mark.parametrize(("items", "mm"), [
    # tracks that stop short of the pad's centre, or run past it, inside the pad
    ([*PADS_N, _seg(10.2, 14, 23.8, 14, "D_N")], 14.0),
    ([*PADS_N, _seg(9.8, 14, 24.2, 14, "D_N")], 14.0),
    # a run that passes over both pads: 0.2 mm tails, no longer than the track is wide
    ([_pad("J2", 10, 14, "D_N", 0.2), _pad("U2", 24, 14, "D_N", 0.2),
      _seg(9.8, 14, 24.2, 14, "D_N")], 14.0),
    # copper drawn twice, wholly and in part
    ([*PADS_N, RUN, RUN], 14.0),
    ([*PADS_N, _seg(10, 14, 18, 14, "D_N"), _seg(16, 14, 24, 14, "D_N")], 14.0),
    # two ends that overlap without meeting
    ([*PADS_N, _seg(10, 14, 16, 14, "D_N"), _seg(16.05, 14, 24, 14, "D_N")], 14.0),
])
def test_drawing_artefacts_do_not_change_the_length(tmp_path, items, mm):
    path = _path(tmp_path, *items)
    assert isinstance(path, RoutePath), path
    assert path.length_mm == pytest.approx(mm, abs=1e-3)
    assert set(path.pads) == {"J2.1", "U2.1"} and path.loose_mm == 0.0


def test_an_arc_counts_its_true_length(tmp_path):
    c = 5 * math.sqrt(0.5)
    arc = (f"(arc (start 14 14) (mid {14 + c} {19 - c}) (end 19 19) (width 0.2) "
           f'(layer "F.Cu") (net 2))')
    path = _path(tmp_path, _pad("J2", 10, 14, "D_N"), _pad("U2", 19, 24, "D_N"),
                 _seg(10, 14, 14, 14, "D_N"), arc, _seg(19, 19, 19, 24, "D_N"))
    assert path.length_mm == pytest.approx(4 + 5 * math.pi / 2 + 5, abs=1e-3)


def test_a_teardrop_is_not_a_pour(tmp_path):
    path = _path(tmp_path, *PADS_N, RUN, _zone("D_N", "(attr (teardrop (type padvia)))"))
    assert path.length_mm == pytest.approx(14.0)


def test_orphan_copper_is_not_in_the_length_and_is_said(tmp_path):
    rep = _match(_board(tmp_path, *PADS_N, RUN, _seg(30, 20, 32, 20, "D_N")))
    assert rep["all_matched"] is True and rep["groups"][0]["length_spread_mm"] == 0.0
    assert any("'D_N': 2.000 mm" in w for w in rep["warnings"])


def test_a_pad_on_the_way_is_not_a_branch_and_is_named(tmp_path):
    for mid in (_pad("U3", 16, 14, "D_N"), _pad("U3", 16, 14.2, "D_N")):
        rep = _match(_board(tmp_path, *PADS_N, mid, RUN))
        assert rep["all_matched"] is True
        assert any("through U3.1" in w for w in rep["warnings"])


def test_a_net_with_no_pad_is_measured_end_to_end_and_says_so(tmp_path):
    rep = _match(_board(tmp_path, RUN))
    assert rep["all_matched"] is True
    assert any("'D_N' has no pad" in w for w in rep["warnings"])


# --- vias ---------------------------------------------------------------------

@pytest.mark.parametrize(("layer", "stack", "barrel"), [
    ("B.Cu", STACK, 1.48),          # 0.02 + 0.2 + 0.02 + 1.0 + 0.02 + 0.2 + 0.02
    ("In1.Cu", STACK, 0.23),        # only as deep as the route goes
    ("B.Cu", "", 1.6),              # no stackup given: spread over the board
])
def test_a_barrel_counts_between_the_layers_it_joins(tmp_path, layer, stack, barrel):
    items = [*PADS_N, _seg(10, 14, 14, 14, "D_N"), _via(14, 14, "D_N"),
             _seg(14, 14, 20, 14, "D_N", layer), _via(20, 14, "D_N"), _seg(20, 14, 24, 14, "D_N")]
    path = _path(tmp_path, *items, stack=stack)
    assert path.via_count == 2
    assert path.via_length_mm == pytest.approx(2 * barrel)
    assert path.length_mm == pytest.approx(14 + 2 * barrel)


def test_the_report_counts_the_barrels(tmp_path):
    """Two vias on one leg of a pair are 2.96 mm of skew; the tracks alone are equal."""
    rep = _match(_board(tmp_path, *PADS_N, _seg(10, 14, 14, 14, "D_N"), _via(14, 14, "D_N"),
                        _seg(14, 14, 20, 14, "D_N", "B.Cu"), _via(20, 14, "D_N"),
                        _seg(20, 14, 24, 14, "D_N"), stack=STACK))
    leg = rep["groups"][0]["legs"][1]
    assert (leg["via_count"], leg["via_length_mm"], leg["length_mm"]) == (2, 2.96, 16.96)
    assert rep["all_matched"] is False


def test_a_via_in_the_pad_is_one_chain(tmp_path):
    items = [*PADS_N, _via(10, 14, "D_N"), _via(24.1, 14, "D_N"),
             _seg(10, 14, 24.1, 14, "D_N", "B.Cu")]
    path = _path(tmp_path, *items, stack=STACK)
    assert path.length_mm == pytest.approx(14.1 + 0.1 + 2 * 1.48)
    # the pad between a front track and a back one is a pad on the way
    path = _path(tmp_path, _pad("J3", 6, 14, "D_N"), _seg(6, 14, 10, 14, "D_N"), *items,
                 stack=STACK)
    assert path.pads_between == ("J2.1",)


def test_a_plated_pad_joins_every_layer(tmp_path):
    path = _path(tmp_path, PADS_N[0], _pad("U2", 24, 14, "D_N", 1.0, "thru_hole", '"*.Cu"'),
                 _via(10, 14, "D_N"), _seg(10, 14, 24, 14, "D_N", "B.Cu"), stack=STACK)
    assert path.length_mm == pytest.approx(14 + 1.48)


# --- the router's retry -------------------------------------------------------

def test_a_retry_is_compared_by_net_not_by_where_it_branches():
    def report(where):
        return {"all_matched": None, "groups": [{}], "not_checked": [
            {"group": "g", "net": "C", "why": f"it branches at {where}"}]}
    assert _retry_holds(report("(1, 2)"), report("(3, 4)"))
    lost = report("(1, 2)")
    lost["not_checked"].append({"group": "g", "net": "B", "why": "unrouted"})
    assert not _retry_holds(lost, report("(1, 2)"))


# --- length_class -------------------------------------------------------------

def _spec(**board) -> dict:
    return {"parts": [{"ref": r, "value": "1k", "footprint": "0805", "symbol": "Device:R",
                       "at_mm": [x, 50]} for r, x in (("R1", 100), ("R2", 110))],
            "nets": [{"name": f"D{i}", "nodes": [["R1", str(i + 1)], ["R2", str(i + 1)]],
                      "length_class": "matched"} for i in range(2)],
            "board": {"layers": 2, "size_mm": [30, 20], **board}}


def _said(tmp_path, spec, **kw) -> list[str]:
    out = build_project(spec, tmp_path, project_name="a", schematic=False, **kw)
    return [w for w in out["warnings"] if "length_class" in w]


def test_a_matched_net_with_no_rule_is_said(tmp_path):
    (said,) = _said(tmp_path, _spec())
    assert "D0, D1" in said and "documentation only" in said
    assert "bus_groups" in said and "route_length_matched" in said


def test_length_match_without_a_group_still_says_it(tmp_path):
    assert len(_said(tmp_path, _spec(), length_match=True)) == 1


def test_a_matched_net_with_a_skew_rule_is_not_warned_about(tmp_path):
    assert _said(tmp_path, _spec(), length_match=True, bus_groups={"BUS": ["D0", "D1"]}) == []
    assert "skew" in (tmp_path / "a.kicad_dru").read_text()


def test_other_length_classes_are_not_warned_about(tmp_path):
    spec = _spec()
    for net, cls in zip(spec["nets"], ("short", "long_ok"), strict=True):
        net["length_class"] = cls
    assert _said(tmp_path, spec) == []
