"""Direct tests for the stages extracted from ``_generate_switcher_keepout_zones`` (#327).

Before #327 these were closures inside one 378-line function, reachable only
by running the whole thing and reading the answer off the emitted polygon.
Each is now a module-level function with explicit inputs, tested here on
inputs small enough to check by hand. That the extraction changed no output is
a different gate: ``test_switcher_keepout_corpus_327``.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import stitching
from kicad_mcp.authoring.pcb_writer import parse_spec
from tests import switcher_keepout_corpus_327 as corpus
from tests.test_switcher_keepout_branches_327 import DRAGGED, IC_RECT, _board, _keepout

SQUARE = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
# An L: the square with its upper-right quadrant cut away.
ELL = [(0.0, 0.0), (4.0, 0.0), (4.0, 2.0), (2.0, 2.0), (2.0, 4.0), (0.0, 4.0)]


def _placed(circuit) -> tuple[dict, dict]:
    """``(positions, by_ref)`` the way ``_generate_switcher_keepout_zones`` builds them."""
    return ({p.ref: tuple(p.pcb_at_mm) for p in circuit.parts},
            {p.ref: p for p in circuit.parts})


def _rounded(values):
    return tuple(round(v, 6) for v in values)


# --- _point_in_poly / _point_poly_min_dist ----------------------------------

@pytest.mark.parametrize("pt, poly, inside", [
    ((2.0, 2.0), SQUARE, True),
    ((5.0, 2.0), SQUARE, False),
    ((-0.1, 2.0), SQUARE, False),
    ((2.0, 4.1), SQUARE, False),
    ((1.0, 3.0), ELL, True),            # the upright of the L
    ((3.0, 1.0), ELL, True),            # the foot of the L
    ((3.0, 3.0), ELL, False),           # the cut-away quadrant
])
def test_point_in_poly(pt, poly, inside):
    assert stitching._point_in_poly(pt, poly) is inside
    assert stitching._point_in_poly(pt, poly[::-1]) is inside, "winding must not matter"


@pytest.mark.parametrize("pt, poly, dist", [
    ((6.0, 2.0), SQUARE, 2.0),                  # beside an edge
    ((2.0, 3.0), SQUARE, 1.0),                  # inside: unsigned, nearest edge
    ((5.0, 5.0), SQUARE, math.sqrt(2.0)),       # off a corner
    ((4.0, 1.0), SQUARE, 0.0),                  # on an edge
    ((3.0, 3.0), ELL, 1.0),                     # in the notch, 1 mm from both arms
])
def test_point_poly_min_dist(pt, poly, dist):
    assert stitching._point_poly_min_dist(pt, poly) == pytest.approx(dist, abs=1e-9)


def test_point_poly_min_dist_survives_a_repeated_vertex():
    """A zero-length edge (a clipped polygon can repeat a vertex) is a point,
    not a division by zero."""
    poly = [(0.0, 0.0), (0.0, 0.0), (4.0, 0.0), (4.0, 4.0)]
    assert stitching._point_poly_min_dist((-3.0, 0.0), poly) == pytest.approx(3.0)


# --- _aggressor_ic_rect ------------------------------------------------------

def test_aggressor_rect_is_the_ic_courtyard_grown_by_0p3():
    circuit = _board()
    positions, by_ref = _placed(circuit)
    x0, y0, x1, y1 = geom.courtyard_rect_world(by_ref["U1"], at=(100.0, 100.0))
    rect = stitching._aggressor_ic_rect(_keepout(), circuit, positions, by_ref)
    assert _rounded(rect) == _rounded((x0 - 0.3, y0 - 0.3, x1 + 0.3, y1 + 0.3)) == IC_RECT


def test_aggressor_rect_never_picks_an_inductor_however_many_pads_it_has():
    """L1 on the 9-pad SOIC-8-EP land out-pads the 8-pad U1 and is on SW too."""
    circuit = _board("syn_buck_centre_pad")
    positions, by_ref = _placed(circuit)
    rect = stitching._aggressor_ic_rect(_keepout(), circuit, positions, by_ref)
    assert _rounded(rect) == IC_RECT
    not_an_inductor = _keepout(inductors=[])
    l1 = geom.courtyard_rect_world(by_ref["L1"], at=(106.0, 100.0))
    assert _rounded(stitching._aggressor_ic_rect(
        not_an_inductor, circuit, positions, by_ref)) == _rounded(
            (l1[0] - 0.3, l1[1] - 0.3, l1[2] + 0.3, l1[3] + 0.3))


def test_aggressor_rect_is_none_when_only_two_terminal_parts_are_on_the_net():
    """SNUB joins R9 and C9: nothing with five pads, so nothing to keep clear of."""
    circuit = _board()
    positions, by_ref = _placed(circuit)
    assert stitching._aggressor_ic_rect(
        _keepout(switch_nets=["SNUB"]), circuit, positions, by_ref) is None


def test_aggressor_rect_skips_an_unplaced_part_and_an_unknown_land():
    circuit = _board()
    positions, by_ref = _placed(circuit)
    without_u1 = {ref: at for ref, at in positions.items() if ref != "U1"}
    assert stitching._aggressor_ic_rect(_keepout(), circuit, without_u1, by_ref) is None

    spec = corpus._spec({"U1": "NO-SUCH-LAND-8", "L1": "0805"},
                        {"SW": ["U1.1", "L1.1"], "VOUT": ["L1.2"]})
    unknown = parse_spec(spec, strict=False)
    for part in unknown.parts:
        part.pcb_at_mm, part.pcb_rotation_deg = (100.0, 100.0), 0.0
    positions, by_ref = _placed(unknown)
    assert stitching._aggressor_ic_rect(_keepout(), unknown, positions, by_ref) is None


def test_aggressor_rect_is_none_when_the_courtyard_cannot_be_read(monkeypatch):
    def refuse(*_a, **_k):
        raise RuntimeError

    circuit = _board()
    positions, by_ref = _placed(circuit)
    monkeypatch.setattr(geom, "courtyard_rect_world", refuse)
    assert stitching._aggressor_ic_rect(_keepout(), circuit, positions, by_ref) is None


# --- _inductor_escape_clips --------------------------------------------------

def _inductor_clips(circuit, keepout=None, *, drop=()):
    positions, by_ref = _placed(circuit)
    for ref in drop:
        del positions[ref]
    return [_rounded(clip) for clip in stitching._inductor_escape_clips(
        keepout or _keepout(), circuit, positions, by_ref)]


def test_inductor_clip_frees_the_output_pad_and_keeps_the_switch_pad_covered():
    """L1 at (106, 100): the VOUT pad is centred on x 106.95 and 1.2 mm wide, so
    the zone keeps x <= 106.95 - 0.6 - 0.3. The SW pad (x 105.05) adds nothing."""
    assert _inductor_clips(_board()) == [(0, 106.05, -1)]


@pytest.mark.parametrize("rot, clip", [
    (180.0, (0, 105.95, 1)),      # VOUT pad now at x 105.05: keep x >= 105.05 + 0.9
    (90.0, None),                 # pad moves onto the y axis; side read off geom below
    (270.0, None),
])
def test_inductor_clip_follows_the_placed_rotation(rot, clip):
    """The clip is on the side the pad is on *as placed*, and the pad's half-size is
    read along the clip axis as placed too (#333): turned a quarter, the 1.2 x 1.4 mm
    pad is 1.2 mm along y, so 0.6 + 0.3 as at 0 degrees."""
    circuit = _board()
    by_ref = {p.ref: p for p in circuit.parts}
    by_ref["L1"].pcb_rotation_deg = rot
    if clip is None:
        _px, py = geom.pad_world_positions(by_ref["L1"], at=(106.0, 100.0), rot_deg=rot)["2"]
        assert abs(py - 100.0) == pytest.approx(0.95)
        clip = (1, round(py - 0.9, 6), -1) if py > 100.0 else (1, round(py + 0.9, 6), 1)
    assert _inductor_clips(circuit) == [clip]


def test_inductor_clip_ignores_a_pad_on_the_part_centre():
    """SOIC-8-EP as the inductor land: pad 1 is SW (kept covered), pad 9 (VOUT)
    is on the part centre and has no side to free. The seven unconnected leads
    each add a clip on x, on the side they are on."""
    clips = _inductor_clips(_board("syn_buck_centre_pad"))
    assert len(clips) == 7
    assert sorted({(idx, sign) for idx, _edge, sign in clips}) == [(0, -1), (0, 1)]


def test_inductor_clips_skip_what_is_not_there():
    board = _board()
    ghost = _keepout(inductors=["L404", "L1"])
    assert _inductor_clips(board, ghost) == [(0, 106.05, -1)]
    assert _inductor_clips(board, drop=("L1",)) == []

    spec = corpus._spec({"U1": "SOIC-8", "L1": "NO-SUCH-LAND"},
                        {"SW": ["U1.1", "L1.1"], "VOUT": ["L1.2"]})
    unknown = parse_spec(spec, strict=False)
    for part in unknown.parts:
        part.pcb_at_mm, part.pcb_rotation_deg = (100.0, 100.0), 0.0
    assert _inductor_clips(unknown) == []


def test_inductor_clips_come_one_inductor_after_another():
    """Two phases: L1 at (106, 100) on SW and L2 at (106, 110) on LX. With both
    switch nets named, each frees only its VOUT pad."""
    circuit = _board("syn_two_phase", L2=(106.0, 110.0))
    both = _keepout(inductors=["L1", "L2"], switch_nets=["SW", "LX"])
    assert _inductor_clips(circuit, both) == [(0, 106.05, -1), (0, 106.05, -1)]
    # Name only SW and L2's LX pad is "not the switch pad": it is freed too.
    only_sw = _keepout(inductors=["L1", "L2"], switch_nets=["SW"])
    assert _inductor_clips(circuit, only_sw) == [
        (0, 106.05, -1), (0, 105.95, 1), (0, 106.05, -1)]


# --- _bootcap_escape_clips ---------------------------------------------------

def _bootcap_clips(circuit, keepout=None, *, drop=(), turn=None):
    positions, by_ref = _placed(circuit)
    for ref in drop:
        del positions[ref]
    for ref, rot in (turn or {}).items():
        by_ref[ref].pcb_rotation_deg = rot
    return [_rounded(clip) for clip in stitching._bootcap_escape_clips(
        keepout or _keepout(), circuit, positions, by_ref)]


def test_bootcap_clip_reaches_past_the_ic_pin_on_the_side_away_from_the_zone():
    """C5 dragged to (103, 98): its SW pad (103.53, 98) is just outside the zone,
    U1's SW pin is at (97.3, 98.095), the zone centre at y 100 is above both.
    The zone keeps y >= 98.095 + 0.4."""
    assert _bootcap_clips(_board(C5=DRAGGED)) == [(1, 98.495, 1)]


def test_bootcap_clip_mirrors_when_the_zone_is_on_the_low_side():
    """The same board mirrored in y = 100: U1 turned half round puts its SW pin
    at (102.7, 101.905), C5 goes to (103, 102). The zone keeps y <= 101.905 - 0.4."""
    mirrored = _board(C5=(DRAGGED[0], 200.0 - DRAGGED[1]))
    assert _bootcap_clips(mirrored, turn={"U1": 180.0}) == [(1, 101.505, -1)]


def test_bootcap_corridor_that_straddles_the_zone_centre_is_left_alone():
    """C5 at (103, 102) with U1 unturned: the corridor from its SW pad (y 102) to
    U1's SW pin (y 98.095) has the zone centre (y 100) between its ends, and one
    half-plane would halve the zone."""
    assert _bootcap_clips(_board(C5=(DRAGGED[0], 200.0 - DRAGGED[1]))) == []


def test_bootcap_clip_is_on_x_when_the_corridor_runs_along_y():
    """U1 turned half round puts its SW pin at (102.7, 101.905), almost straight
    above C5's SW pad at (103.53, 98). The zone centre (x 106) is to the right of
    both, so the zone keeps x >= 103.53 + 0.4."""
    assert _bootcap_clips(_board(C5=DRAGGED), turn={"U1": 180.0}) == [(0, 103.93, 1)]


@pytest.mark.parametrize("why, keepout, board", [
    # With no inductor the zone centres on the loop centroid. At this pose C5's
    # SW pad is just outside that zone and the corridor does not straddle it:
    # drop gate 1 and the rule returns a clip here (checked by mutation).
    ("gate 1: no inductor, so not a real switcher",
     {"inductors": [], "loop_components": ["C5", "L1", "U1"]}, {"C5": (98.5, 96.5)}),
    ("gate 2: R1 has no pad on the switch node",
     {"loop_components": ["L1", "R1", "U1"]}, {"R1": DRAGGED}),
    ("gate 3: the cap is nowhere near the zone",
     {}, {"C5": (130.0, 130.0)}),
    ("gate 3: the cap is inside the zone",
     {}, {"C5": (105.5, 101.5)}),
    ("no IC in the loop: nothing has five pads",
     {"loop_components": ["C5", "L1", "R9"]}, {"C5": DRAGGED}),
    ("no victim nets: the gate polygon does not resolve",
     {"sensitive_nets": []}, {"C5": DRAGGED}),
    ("a loop ref the circuit does not have is stepped over, and then no IC is left",
     {"loop_components": ["C5", "L1", "U404"]}, {"C5": DRAGGED}),
])
def test_bootcap_clips_are_empty_when(why, keepout, board):
    assert _bootcap_clips(_board(**board), _keepout(**keepout)) == [], why


def test_bootcap_clips_are_empty_when_the_ic_or_the_cap_is_not_placed():
    assert _bootcap_clips(_board(C5=DRAGGED), drop=("U1",)) == []
    assert _bootcap_clips(_board(C5=DRAGGED), drop=("C5",)) == []


def test_bootcap_clip_skips_a_pad_whose_net_has_no_pin_on_the_ic():
    """R9 (SW to SNUB) at the dragged pose bridges the switch node, so it passes
    gate 2. The pad just outside the zone is the one at x 103.53. Unturned that
    is R9's SNUB pad, and U1 has no SNUB pin to open a corridor to. Turned half
    round it is R9's SW pad, which gets the boot cap's clip."""
    assert _bootcap_clips(_board(R9=DRAGGED)) == []
    assert _bootcap_clips(_board(R9=DRAGGED), turn={"R9": 180.0}) == [(1, 98.495, 1)]


def test_bootcap_gate_polygon_is_the_inductor_clipped_zone(monkeypatch):
    """The rule asks for its gate polygon with the IC rectangle and the inductor
    clips, and with nothing of its own."""
    from kicad_mcp.analysis import layout_rules

    asked: list[dict] = []
    real = layout_rules.switcher_keepout_geometry

    def spy(ko, positions, **kwargs):
        asked.append(kwargs)
        return real(ko, positions, **kwargs)

    monkeypatch.setattr(layout_rules, "switcher_keepout_geometry", spy)
    _bootcap_clips(_board(C5=DRAGGED))
    assert len(asked) == 1
    assert _rounded(asked[0]["exclude_rect"]) == IC_RECT
    assert [_rounded(c) for c in asked[0]["escape_clips"]] == [(0, 106.05, -1)]


# --- _free_trapped_pads ------------------------------------------------------

# Covers both pads of L1 at (106, 100): SW at x 105.05, VOUT at x 106.95.
OVER_L1 = [(104.0, 98.0), (108.0, 98.0), (108.0, 102.0), (104.0, 102.0)]


def _freed(circuit, poly, *, escape=(), keepout=None, drop=(), turn=None):
    positions, by_ref = _placed(circuit)
    for ref in drop:
        del positions[ref]
    for ref, rot in (turn or {}).items():
        by_ref[ref].pcb_rotation_deg = rot
    return stitching._free_trapped_pads(
        keepout or _keepout(), poly, circuit, positions, by_ref, set(escape))


def _extent(poly):
    xs, ys = [x for x, _y in poly], [y for _x, y in poly]
    return _rounded((min(xs), min(ys), max(xs), max(ys)))


def test_free_trapped_pads_clips_the_zone_off_both_pads_of_a_walled_inductor():
    """Each pad is 1.2 mm wide and gets 0.3 mm of room on its inner edge: the SW
    pad keeps x >= 105.05 + 0.9, the VOUT pad keeps x <= 106.95 - 0.9. What is
    left is the strip over the inductor body."""
    assert _extent(_freed(_board(), OVER_L1)) == (105.95, 98.0, 106.05, 102.0)


def test_free_trapped_pads_leaves_a_pad_that_drops_to_an_inner_plane():
    """A net the recipe vias down to a plane under the zone is not walled in."""
    board = _board()
    assert _extent(_freed(board, OVER_L1, escape={"SW"})) == (104.0, 98.0, 106.05, 102.0)
    assert _extent(_freed(board, OVER_L1, escape={"VOUT"})) == (105.95, 98.0, 108.0, 102.0)
    assert _freed(board, OVER_L1, escape={"SW", "VOUT"}) == OVER_L1


def test_free_trapped_pads_clips_on_y_for_an_inductor_placed_on_its_side():
    """Turned a quarter, the pads are 0.95 mm above and below the centre, and the
    clip is on y. The pad is 1.2 mm along y as placed, so both pads are freed and
    the strip over the body is what is left, as for the unturned part. Until #333
    the 1.4 mm height of the unturned land was used: the first pad's clip took
    0.1 mm too much, the second would have left nothing, and that pad stayed
    covered."""
    pads = geom.pad_world_positions(
        {p.ref: p for p in _board().parts}["L1"], at=(106.0, 100.0), rot_deg=90.0)
    assert sorted(round(y, 6) for _x, y in pads.values()) == [99.05, 100.95]
    for rot in (90.0, 270.0):
        freed = _freed(_board(), OVER_L1, turn={"L1": rot})
        assert _extent(freed) == (104.0, 99.95, 108.0, 100.05)


def test_pad_half_along_is_the_turned_pads_bounding_box():
    """#333: width and height swap on a quarter turn, a half turn changes nothing,
    an angle between reads the bounding box, and a pad's own angle in the
    footprint adds to the part's."""
    sizes = {"1": (1.2, 3.4)}

    def half(rot, entry=None):
        return tuple(stitching._pad_half_along(entry or {}, sizes, 1, idx, rot)
                     for idx in (0, 1))

    assert half(0.0) == half(180.0) == (0.6, 1.7)
    assert half(90.0) == half(270.0) == (1.7, 0.6)
    diagonal = round((0.6 + 1.7) / math.sqrt(2.0), 9)
    assert half(45.0) == pytest.approx((diagonal, diagonal))
    assert half(0.0, {"pad_angles": {"1": 90.0}}) == (1.7, 0.6)
    assert stitching._pad_half_along({}, sizes, "9", 0, 90.0) == 0.0


def test_free_trapped_pads_is_a_no_op_when_no_pad_is_inside():
    far = [(120.0, 120.0), (124.0, 120.0), (124.0, 124.0), (120.0, 124.0)]
    assert _freed(_board(), far) == far


def test_free_trapped_pads_ignores_a_pad_on_the_part_centre():
    """Pad 9 of the SOIC-8-EP inductor land is on the part centre: no side to
    clip toward. This square covers that pad alone."""
    centre = [(105.5, 99.5), (106.5, 99.5), (106.5, 100.5), (105.5, 100.5)]
    assert _freed(_board("syn_buck_centre_pad"), centre) == centre


def test_free_trapped_pads_refuses_a_clip_that_would_delete_the_zone():
    """A sliver over the SW pad only: clipping to x >= 105.95 leaves nothing,
    so the sliver stays."""
    sliver = [(104.8, 99.8), (105.3, 99.8), (105.05, 100.3)]
    assert stitching._point_in_poly((105.05, 100.0), sliver)
    assert _freed(_board(), sliver) == sliver


def test_free_trapped_pads_skips_what_is_not_there():
    board = _board()
    ghost = _keepout(inductors=["L404", "L1"])
    assert _extent(_freed(board, OVER_L1, keepout=ghost)) == (105.95, 98.0, 106.05, 102.0)
    assert _freed(board, OVER_L1, drop=("L1",)) == OVER_L1

    spec = corpus._spec({"U1": "SOIC-8", "L1": "NO-SUCH-LAND"},
                        {"SW": ["U1.1", "L1.1"], "VOUT": ["L1.2"]})
    unknown = parse_spec(spec, strict=False)
    for part in unknown.parts:
        part.pcb_at_mm, part.pcb_rotation_deg = (106.0, 100.0), 0.0
    assert _freed(unknown, OVER_L1) == OVER_L1


# --- _detect_switcher_keepouts -----------------------------------------------

def _detected(spec_name: str, recipe=None):
    """Detection on the bare parsed spec: no part is placed."""
    circuit = parse_spec(corpus.SYNTHETIC_SPECS[spec_name])
    return stitching._detect_switcher_keepouts(circuit, recipe)


def _summary(keepouts):
    return [(ko.ref, ko.switch_nets, ko.inductors, ko.loop_components, ko.sensitive_nets)
            for ko in keepouts]


def test_detect_finds_a_switch_node_by_its_name_and_its_inductor():
    assert _summary(_detected("syn_buck")) == [
        ("L1", ["SW"], ["L1"], ["L1", "U1"], ["RESET"])]


def test_detect_finds_each_phase_once_in_net_name_order():
    found = _detected("syn_two_phase")
    assert [(ko.ref, ko.switch_nets) for ko in found] == [("L2", ["LX"]), ("L1", ["SW"])]


def test_detect_finds_nothing_without_a_switch_named_net():
    assert _detected("syn_no_switch_name") == []
    assert _detected("syn_no_switch_name", []) == []


def test_recipe_victims_are_added_to_a_detected_switcher_in_order_and_once():
    found = _detected("syn_buck", [("SW", ["GND", "RESET", "", "VOUT"]), ("SW", ["GND", "X"])])
    assert _summary(found) == [
        ("L1", ["SW"], ["L1"], ["L1", "U1"], ["RESET", "GND", "VOUT", "X"])]


def test_recipe_aggressor_that_was_not_detected_makes_its_own_keepout():
    """VA is no switch name, so only the recipe knows it is an aggressor. The
    keep-out is built from the parts on the net: named for the first ref, its
    ``L*`` refs as inductors, the 'unknown' radius, the recipe's victims."""
    from kicad_mcp.analysis.layout_rules import _KEEPOUT_RADIUS_MM

    (ko,) = _detected("syn_no_switch_name", [("VA", ["SDA"])])
    assert _summary([ko]) == [("L1", ["VA"], ["L1"], ["L1", "U1"], ["SDA"])]
    assert (ko.kind, ko.keepout_radius_mm) == ("unknown", _KEEPOUT_RADIUS_MM["unknown"])
    assert ko.bootstrap_nets == [] and "VA" in ko.rationale

    (no_inductor,) = _detected("syn_no_switch_name", [("SDA", ["VA"])])
    assert _summary([no_inductor]) == [("U1", ["SDA"], [], ["U1"], ["VA"])]


@pytest.mark.parametrize("why, recipe", [
    ("no part is on the aggressor net", [("NO_SUCH_NET", ["SDA"])]),
    ("the entry names no victim", [("VA", [])]),
    ("its victims are all empty", [("VA", ["", None])]),
])
def test_recipe_entry_is_dropped_when(why, recipe):
    assert _detected("syn_no_switch_name", recipe) == [], why


def test_detect_keeps_the_pin_function_keepout_when_the_name_finds_the_same_net(
        monkeypatch):
    from kicad_mcp.analysis import layout_rules

    by_pin = _keepout(keepout_radius_mm=5.0, sensitive_nets=["BST"])
    monkeypatch.setattr(layout_rules, "derive_switcher_keepouts", lambda _graph: [by_pin])
    assert _detected("syn_buck_bootcap") == [by_pin]
    # A different switch-net set is a different switcher: both are kept, the
    # pin-function one first.
    other = _keepout(switch_nets=["SW", "BST"])
    monkeypatch.setattr(layout_rules, "derive_switcher_keepouts", lambda _graph: [other])
    found = _detected("syn_buck_bootcap")
    assert found[0] is other and [ko.switch_nets for ko in found] == [["SW", "BST"], ["SW"]]


def test_a_recipe_victim_merge_does_not_edit_the_detected_keepout_in_place(monkeypatch):
    from kicad_mcp.analysis import layout_rules

    by_pin = _keepout(sensitive_nets=["RESET"])
    monkeypatch.setattr(layout_rules, "derive_switcher_keepouts", lambda _graph: [by_pin])
    (merged,) = _detected("syn_buck", [("SW", ["GND"])])
    assert merged.sensitive_nets == ["RESET", "GND"]
    assert by_pin.sensitive_nets == ["RESET"]


# --- _bootcap_escape_clips: the parts it must step over ----------------------

def test_bootcap_rule_steps_over_an_unknown_land_and_a_part_that_is_not_two_pad():
    """Q1 (SOT-23-5) and X1 (a land nobody registered) are on SW and named in the
    loop. Neither is a boot cap: the only clip is still C5's."""
    spec = corpus._spec(
        {"U1": "SOIC-8", "L1": "0805", "C5": "0402", "Q1": "SOT-23-5",
         "X1": "NO-SUCH-LAND"},
        {"SW": ["U1.1", "L1.1", "C5.2", "Q1.1", "X1.1"], "BST": ["U1.2", "C5.1"],
         "VOUT": ["L1.2"], "RESET": ["U1.4"]})
    circuit = parse_spec(spec, strict=False)
    # Q1's SW pad (pad 1, at (-1.1375, -0.95) on the land) lands exactly where
    # C5's SW pad is: were Q1 taken for a boot cap it would add the same clip.
    at = {"U1": (100.0, 100.0), "L1": (106.0, 100.0), "C5": DRAGGED,
          "Q1": (DRAGGED[0] + 0.53 + 1.1375, DRAGGED[1] + 0.95), "X1": (103.0, 104.0)}
    for part in circuit.parts:
        part.pcb_at_mm, part.pcb_rotation_deg = at[part.ref], 0.0
    keepout = _keepout(loop_components=["C5", "L1", "Q1", "U1", "X1"])
    assert _bootcap_clips(circuit, keepout) == [(1, 98.495, 1)]


@pytest.mark.parametrize("ref", ["U1", "C5"])
def test_bootcap_rule_gives_up_on_pads_it_cannot_place(monkeypatch, ref):
    real = geom.pad_world_positions

    def pads(part, *args, **kwargs):
        if part.ref == ref:
            raise RuntimeError(ref)
        return real(part, *args, **kwargs)

    monkeypatch.setattr(geom, "pad_world_positions", pads)
    assert _bootcap_clips(_board(C5=DRAGGED)) == []


def test_bootcap_gate_3_is_a_band_just_outside_the_zone():
    """The zone's flat left edge is the IC rectangle's right side, x 104.025, and
    at y 98 that edge is the nearest one. C5's SW pad is 0.53 mm right of its
    centre. The rule fires only for a pad outside the zone by less than 0.6 mm:
    not from inside, however shallow, and not from 0.65 mm away."""
    def clips(pad_x):
        return _bootcap_clips(_board(C5=(pad_x - 0.53, 98.0)))

    edge = IC_RECT[2]
    assert clips(edge - 0.55) == [(1, 98.495, 1)]
    assert clips(edge - 0.65) == []
    assert clips(edge + 0.30) == []
