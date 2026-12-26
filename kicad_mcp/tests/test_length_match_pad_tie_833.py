"""#833 — pads of one part tied at the end of a route are one end of it.

A USB-C receptacle has D+ on A6 and B6 and D- on A7 and B7, and the board joins each
two. Read as a branch, that join left every correct USB 2.0 pair ``not_checked``. The
opposite mistake is worse (a real branch folded away calls an unmatched pair matched),
so most of this file is what must NOT be folded.
"""
from __future__ import annotations

import json
import sys
from itertools import pairwise
from pathlib import Path

import pytest
from silkrein.core.analysis.length_match import analyze_length_match
from silkrein.core.analysis.net_route_path import RoutePath, net_route_path
from silkrein.core.analysis.pad_ties import PAD_TIE_LIMIT_MM, PAD_TIE_LIMIT_PS
from silkrein.core.analysis.pdn_parse import _parse_pcb

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "evals"))      # as in test_evals_grade.py
NETS = {"USB_DP": 1, "USB_DM": 2}
DP, DM = NETS


def _fp(ref, x, y, pads, rot=0) -> str:
    """``pads``: ``(number, dx, dy, net)`` in the footprint's frame, 0.3 x 1.15 mm."""
    body = " ".join(
        f'(pad "{n}" smd rect (at {dx} {dy} {rot}) (size 0.3 1.15) (layers "F.Cu") '
        f'(net {NETS[net]} "{net}"))' for n, dx, dy, net in pads)
    return (f'(footprint "t:P" (layer "F.Cu") (at {x} {y} {rot}) (property "Reference" "{ref}" '
            f'(at 0 0) (layer "F.Fab")) {body})')


def _run(net, *points, layer="F.Cu") -> list[str]:
    return [f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.2) (layer "{layer}") '
            f"(net {NETS[net]}))" for a, b in pairwise(points)]


def _via(net, x, y) -> str:
    return (f'(via (at {x} {y}) (size 0.45) (drill 0.2) (layers "F.Cu" "B.Cu") '
            f"(net {NETS[net]}))")


def _board(tmp_path: Path, *items) -> Path:
    path = tmp_path / "b.kicad_pcb"
    layers = " ".join(f'({i} "{ly}" signal)' for i, ly in enumerate(
        ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")))
    path.write_text("\n".join([
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))',
        f"(layers {layers})", '(net 0 "")',
        *(f'(net {i} "{n}")' for n, i in NETS.items()), *items, ")"]))
    return path


def _path(tmp_path, *items, net=DP) -> RoutePath | str:
    return net_route_path(_parse_pcb(_board(tmp_path, *items)), NETS[net])


#: The data pads of a 16-pin receptacle (GCT USB4105: 0.5 mm pitch in one row).
USB_C = _fp("J1", 10, 10, [("B7", -0.75, 0, DM), ("A6", -0.25, 0, DP),
                           ("A7", 0.25, 0, DM), ("B6", 0.75, 0, DP)])
#: D+ round A7 on the board side, D- round A6 on the other: 2.75 mm of copper each.
TIE_P = _run(DP, (9.75, 10), (9.75, 10.875), (10.75, 10.875), (10.75, 10))
TIE_M = _run(DM, (9.25, 10), (9.25, 9.125), (10.25, 9.125), (10.25, 10))
#: D+ leaves the middle of its tie (a T); D- leaves pad B7.
TRUNK_P = _run(DP, (10.25, 10.875), (10.25, 30.8))
TRUNK_M = _run(DM, (9.25, 10), (9.25, 30))


def _hub(dp_y=30.8) -> str:
    return _fp("U1", 0, 0, [("1", 10.25, dp_y, DP), ("2", 9.25, 30, DM)])


GOOD = [USB_C, _hub(), *TIE_P, *TIE_M, *TRUNK_P, *TRUNK_M]


# --- the USB-C pair -----------------------------------------------------------

def test_a_tied_usb_c_pair_is_measured_from_the_joins(tmp_path):
    rep = analyze_length_match(_board(tmp_path, *GOOD), {"usb": [DP, DM]}, tolerance_mm=0.5)
    assert rep["all_matched"] is True and rep["not_checked"] == []
    dp, dm = rep["groups"][0]["legs"]
    assert (dp["length_mm"], dm["length_mm"]) == (19.925, 20.0)
    (tie,) = dp["merged_pads"]
    assert tie["pads"] == ["J1.A6", "J1.B6"]
    assert tie["measured_from_mm"] == [10.25, 10.875]
    assert (tie["joining_copper_mm"], tie["farthest_pad_mm"]) == (2.75, 1.375)
    assert 0 < tie["farthest_pad_ps"] < PAD_TIE_LIMIT_PS
    (tie,) = dm["merged_pads"]                       # the trunk leaves the pad itself
    assert tie["pads"] == ["J1.B7", "J1.A7"] and tie["measured_from_mm"] == [9.25, 10]
    assert (tie["joining_copper_mm"], tie["farthest_pad_mm"]) == (2.75, 2.75)
    rule = rep["pad_tie_rule"]
    assert (rule["limit_mm"], rule["limit_ps"]) == (PAD_TIE_LIMIT_MM, PAD_TIE_LIMIT_PS)
    assert "4 mm" in rule["why"] and "USB-C" in rule["why"]
    said = " ".join(rep["warnings"])
    assert "J1.A6, J1.B6 are taken as one end" in said and "J1.B7, J1.A7" in said


def _eval_length_check(pcb: Path) -> dict:
    """The ``USB_HS`` length check of the ``usb_hs_si`` eval, by its own grader."""
    from grade import grade_si
    si = json.loads((REPO / "evals/scenarios/usb_hs_si.json").read_text())["rubric"]["si"]
    usb = [s for s in si["length_match"] if s["group"] == "USB_HS"]
    return grade_si(pcb, {"geometry": si["geometry"], "length_match": usb})


def test_the_eval_measures_a_correct_board_and_still_fails_a_skewed_one(tmp_path):
    good = _eval_length_check(_board(tmp_path, *GOOD))
    assert good["pass"] is True
    assert good["checks"][0]["actual"]["length_spread_mm"] == 0.075
    skewed = [USB_C, _hub(33), *TIE_P, *TIE_M, *TRUNK_M, *_run(DP, (10.25, 10.875), (10.25, 33))]
    bad = _eval_length_check(_board(tmp_path, *skewed))
    assert bad["pass"] is False
    assert bad["checks"][0]["actual"]["length_spread_mm"] == 2.125


def test_the_same_tie_on_a_turned_part_reads_the_same(tmp_path):
    part = _fp("J1", 10, 10, [("A6", -0.25, 0, DP), ("B6", 0.75, 0, DP)], rot=90)
    # turned 90 degrees the pads lie along y: A6 at (10, 10.25), B6 at (10, 9.25)
    path = _path(tmp_path, part, _fp("U1", 30, 10, [("1", 0, 0, DP)]),
                 *_run(DP, (10, 10.25), (10.875, 10.25), (10.875, 9.25), (10, 9.25)),
                 *_run(DP, (10.875, 10), (30, 10)))
    assert path.length_mm == pytest.approx(19.125)
    assert path.pads[0] == "J1.A6+J1.B6" or path.pads[1] == "J1.A6+J1.B6"


def test_the_tie_does_not_set_the_width_or_the_layer(tmp_path):
    path = _path(tmp_path, *GOOD)
    assert [(t.start, t.end) for t in path.tracks] == [((10.25, 10.875), (10.25, 30.8))]


# --- where the line is --------------------------------------------------------

def _two_pads(gap, ref2=None):
    """J1.1 and a second pad ``gap`` mm apart, tied straight, a 20 mm trunk to U1."""
    pads = ([_fp("J1", 10, 10, [("1", 0, 0, DP), ("2", gap, 0, DP)])] if ref2 is None else
            [_fp("J1", 10, 10, [("1", 0, 0, DP)]), _fp(ref2, 10 + gap, 10, [("2", 0, 0, DP)])])
    x = 10 + gap / 2
    return [*pads, _fp("U1", x, 30, [("1", 0, 0, DP)]),
            *_run(DP, (10, 10), (10 + gap, 10)), *_run(DP, (x, 10), (x, 30))]


def test_the_limit_is_on_all_the_joining_copper(tmp_path):
    assert _path(tmp_path, *_two_pads(PAD_TIE_LIMIT_MM)).length_mm == pytest.approx(20)
    why = _path(tmp_path, *_two_pads(PAD_TIE_LIMIT_MM + 0.05))
    assert "branches at" in why
    assert "J1.1, J1.2 are joined by 4.05 mm" in why and "up to 4 mm" in why


@pytest.mark.parametrize("ref", ["R1", "J1"])      # "J1": a second part, same reference
def test_pads_of_two_parts_are_never_one_end(tmp_path, ref):
    why = _path(tmp_path, *_two_pads(1.0, ref2=ref))
    assert isinstance(why, str) and "branches at" in why


def test_a_barrel_counts_as_joining_copper(tmp_path):
    """Down, across and back up a 1.6 mm board is over the limit; so is its stub."""
    tie = [*_run(DP, (9.75, 10), (9.75, 11)), _via(DP, 9.75, 11),
           *_run(DP, (9.75, 11), (10.75, 11), layer="B.Cu"), _via(DP, 10.75, 11),
           *_run(DP, (10.75, 11), (10.75, 10))]
    why = _path(tmp_path, USB_C, _hub(), *tie, *_run(DP, (9.75, 11), (10.25, 30.8)))
    assert isinstance(why, str) and "joined by 6.20 mm" in why


# --- what is a branch still ---------------------------------------------------

@pytest.mark.parametrize("extra", [
    # a stub on the trunk, on the tie, and on the far pad of the tie
    _run(DP, (10.25, 20), (13, 20)),
    _run(DP, (10.75, 10.875), (13, 10.875)),
    _run(DP, (10.75, 10), (13, 10)),
    # a T to a second part, off the trunk and off the tie
    [_fp("D1", 13, 20, [("1", 0, 0, DP)]), *_run(DP, (10.25, 20), (13, 20))],
    [_fp("D1", 13, 10.875, [("1", 0, 0, DP)]), *_run(DP, (10.75, 10.875), (13, 10.875))],
    # another part's pad sitting on the tie
    [_fp("D1", 9.75, 11.3, [("1", 0, 0, DP)])],
])
def test_any_other_branch_is_not_checked(tmp_path, extra):
    pcb = _board(tmp_path, *GOOD, *extra)
    rep = analyze_length_match(pcb, {"usb": [DP, DM]}, tolerance_mm=1000)
    assert rep["all_matched"] is None and rep["groups"] == []
    (row,) = rep["not_checked"]
    assert row["net"] == DP and "branches at" in row["why"]


def test_an_open_leg_with_a_tie_is_still_open(tmp_path):
    for gone, pad in ((TRUNK_P, "U1.1"), (TIE_P[2:], "J1.B6")):
        why = _path(tmp_path, *[i for i in GOOD if i not in gone])
        assert why.startswith("not connected") and pad in why


def test_a_tie_joined_twice_is_a_loop(tmp_path):
    again = _run(DP, (9.75, 10), (9.75, 8.5), (10.75, 8.5), (10.75, 10))
    assert isinstance(_path(tmp_path, *GOOD, *again), str)


def test_a_part_the_net_runs_through_keeps_its_copper(tmp_path):
    """In on U2.1, out on U2.6: the signal travels that 2 mm, so it counts."""
    path = _path(tmp_path, _fp("J1", 10, 10, [("1", 0, 0, DP)]),
                 _fp("U2", 10, 20, [("1", 0, 0, DP), ("6", 0, 2, DP)]),
                 _fp("U1", 10, 32, [("1", 0, 0, DP)]), *_run(DP, (10, 10), (10, 32)))
    assert path.length_mm == pytest.approx(22) and path.ties == ()
    assert set(path.pads_between) == {"U2.1", "U2.6"}


def test_a_net_on_one_part_alone_is_measured_between_its_pads(tmp_path):
    path = _path(tmp_path, USB_C, *TIE_P)
    assert path.length_mm == pytest.approx(2.75) and path.ties == ()


def test_a_report_with_nothing_merged_does_not_mention_it(tmp_path):
    single = [_fp("J1", 10, 10, [("1", 0, 0, DP), ("2", 5, 0, DM)]),
              _fp("U1", 10, 30, [("1", 0, 0, DP), ("2", 5, 0, DM)]),
              *_run(DP, (10, 10), (10, 30)), *_run(DM, (15, 10), (15, 30))]
    rep = analyze_length_match(_board(tmp_path, *single), {"g": [DP, DM]}, tolerance_mm=0.1)
    assert rep["all_matched"] is True and "pad_tie_rule" not in rep
    assert all("merged_pads" not in leg for leg in rep["groups"][0]["legs"])
