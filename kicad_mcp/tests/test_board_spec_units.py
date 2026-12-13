"""Direct unit tests for the helpers the SR-1684 ``board_spec.py`` split isolates.

Measured before writing these: 34 of the module's 63 definitions were never
named by any test — 7 of 11 in the stackup builders, 13 of 15 in the validator
(the whole fiducial grader), and all five dict parsers. They were reached only
through ``parse_board_spec`` / ``validate_against_fab`` on a whole board, where a
wrong plane assignment or an accepted degenerate keep-out surfaces as "the fab
check changed", not as a failure that names the rule.

Invariants over recorded values wherever one exists: a symmetric stack is
symmetric, every signal layer sits next to a GND plane, the thickness solver
leaves copper alone. Helpers are imported from the ``board_spec_*`` module that
OWNS them, which is also what makes a diff there select this file in
``ci_affected``.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring import board_spec
from kicad_mcp.authoring.board_spec_fabs import (
    _JLC_ADVANCED_FLOORS,
    _JLC_FLOORS,
    _JLC_PANEL,
    _PCBWAY_HDI_FLOORS,
    FAB_PROFILES,
    get_fab_profile,
)
from kicad_mcp.authoring.board_spec_impedance import _dielectric_span, _target_field
from kicad_mcp.authoring.board_spec_model import (
    _MATERIALS,
    BoardSpec,
    DesignRules,
    StackupLayer,
    resolve_material,
)
from kicad_mcp.authoring.board_spec_parse import (
    _parse_design_rules,
    _parse_fiducial,
    _parse_keepout,
    _parse_mounting_hole,
)
from kicad_mcp.authoring.board_spec_rules import hdi_design_rules
from kicad_mcp.authoring.board_spec_stackup import (
    _OZ_COPPER_MM,
    _cu,
    _fr4,
    _resolve_copper_weights,
    _stackup_2layer,
    _stackup_4layer,
    _stackup_6layer,
    _stackup_nlayer,
    assign_planes,
    copper_layer_names,
    solve_target_thickness,
)
from kicad_mcp.authoring.board_spec_validate import (
    _finding,
    _grade_fiducial_pad,
    _grade_fiducial_pattern,
    _node_at,
    _rot_y_down,
    _sexpr_num,
    _violation,
)


def _total(stack) -> float:
    return sum(layer.thickness_mm for layer in stack)


def _kinds(stack) -> list[str]:
    return [layer.kind for layer in stack]


# --- board_spec_stackup: the default stacks ---------------------------------------------

def test_layer_primitives():
    cu, fr4 = _cu("F.Cu"), _fr4("dielectric 1", 0.2, "prepreg")
    assert (cu.kind, cu.thickness_mm) == ("copper", _OZ_COPPER_MM)
    assert (fr4.kind, fr4.material, fr4.epsilon_r, fr4.dielectric_type) == \
        ("dielectric", "FR4", 4.5, "prepreg")


@pytest.mark.parametrize("build,coppers,total", [
    (_stackup_2layer, 2, 1.60), (_stackup_4layer, 4, 1.58), (_stackup_6layer, 6, 1.51),
])
def test_hand_tuned_stacks_alternate_copper_and_dielectric_and_are_symmetric(build, coppers, total):
    stack = build()
    assert _kinds(stack) == ["copper", "dielectric"] * (coppers - 1) + ["copper"]
    assert [lyr.name for lyr in stack if lyr.kind == "copper"] == copper_layer_names(coppers)
    assert _total(stack) == pytest.approx(total)
    thick = [lyr.thickness_mm for lyr in stack]
    assert thick == pytest.approx(thick[::-1])                  # a balanced stack does not warp


@pytest.mark.parametrize("n", [2, 8, 10, 12, 16])
def test_nlayer_stack_hits_its_target_while_cores_stay_above_the_floor(n):
    stack = _stackup_nlayer(n, 1.6)
    assert _total(stack) == pytest.approx(1.6, abs=1e-3)
    assert [lyr.name for lyr in stack if lyr.kind == "copper"] == copper_layer_names(n)
    thick = [lyr.thickness_mm for lyr in stack]
    assert thick == pytest.approx(thick[::-1])


def test_nlayer_stack_comes_out_thicker_rather_than_physically_impossible():
    """32 coppers cannot fit in 1.6 mm: cores floor at 0.05 mm and the stack grows."""
    stack = _stackup_nlayer(32, 1.6)
    cores = [lyr.thickness_mm for lyr in stack if lyr.kind == "dielectric"][1:-1]
    assert set(cores) == {0.05} and _total(stack) > 1.6


def test_nlayer_outer_dielectrics_are_prepreg_and_the_rest_core():
    diel = [lyr for lyr in _stackup_nlayer(8) if lyr.kind == "dielectric"]
    assert [d.dielectric_type for d in diel] == ["prepreg"] + ["core"] * 5 + ["prepreg"]
    assert diel[0].thickness_mm == diel[-1].thickness_mm == 0.1


@pytest.mark.parametrize("n", [0, 1, 3, 7, -2])
def test_odd_or_tiny_copper_counts_are_refused(n):
    """KiCad's layer table takes even counts only — an odd stack could never be emitted."""
    with pytest.raises(ValueError, match="even copper count"):
        _stackup_nlayer(n)
    with pytest.raises(ValueError, match="even layer count"):
        assign_planes(n)


def test_copper_layer_names():
    assert copper_layer_names(2) == ["F.Cu", "B.Cu"]
    assert copper_layer_names(6) == ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]


# --- board_spec_stackup: plane assignment -------------------------------------------------

def test_legacy_plane_assignment_is_the_pre_92_hand_assignment():
    two = assign_planes(2)
    assert (two.gnd_layers, two.power_layers, two.signal_layers, two.policy) == \
        (("B.Cu",), (), ("F.Cu",), "legacy")
    four = assign_planes(4, want_power=True)
    assert (four.gnd_layers, four.power_layers, four.signal_layers) == \
        (("In1.Cu",), ("In2.Cu",), ("F.Cu", "B.Cu"))
    assert assign_planes(6).power_layers == () and assign_planes(6).policy == "legacy"


def test_eight_layer_with_power_is_the_documented_stack():
    a = assign_planes(8, want_power=True)
    roles = {**dict.fromkeys(a.gnd_layers, "GND"), **dict.fromkeys(a.power_layers, "PWR"),
             **dict.fromkeys(a.signal_layers, "SIG")}
    assert [roles[n] for n in copper_layer_names(8)] == \
        ["SIG", "GND", "PWR", "SIG", "GND", "SIG", "GND", "SIG"]


@pytest.mark.parametrize("want_power", [False, True])
@pytest.mark.parametrize("n", range(8, 34, 2))
def test_every_signal_layer_has_an_adjacent_gnd_plane(n, want_power):
    """The policy's whole point: no signal layer without a neighbouring return plane."""
    a = assign_planes(n, want_power=want_power)
    names = copper_layer_names(n)
    assert sorted(a.gnd_layers + a.power_layers + a.signal_layers, key=names.index) == names
    assert a.power_layers == (("In2.Cu",) if want_power else ())
    assert {"In1.Cu", f"In{n - 2}.Cu"} <= set(a.gnd_layers)        # both outer layers referenced
    for layer in a.signal_layers:
        i = names.index(layer)
        neighbours = {names[j] for j in (i - 1, i + 1) if 0 <= j < n}
        assert neighbours & set(a.gnd_layers), f"{layer} has no adjacent GND on a {n}-layer board"
    assert a.to_dict()["policy"] == "gnd_adjacency"


# --- board_spec_stackup: copper weights and the thickness solver ---------------------------------

def test_copper_weights_outer_vs_inner_and_the_byte_identity_fast_path():
    stack = _stackup_4layer()
    assert _resolve_copper_weights(BoardSpec(), stack) is stack         # nothing to resolve
    out = _resolve_copper_weights(BoardSpec(copper_weight_oz=2.0, inner_copper_weight_oz=0.5),
                                  stack)
    cu = {lyr.name: lyr.thickness_mm for lyr in out if lyr.kind == "copper"}
    assert cu == {"F.Cu": 0.07, "In1.Cu": 0.0175, "In2.Cu": 0.0175, "B.Cu": 0.07}
    assert out is not stack and stack[0].thickness_mm == _OZ_COPPER_MM   # defaults never mutated
    # no inner weight given: the board weight covers the inner layers too
    every = _resolve_copper_weights(BoardSpec(copper_weight_oz=2.0), stack)
    assert {lyr.thickness_mm for lyr in every if lyr.kind == "copper"} == {0.07}


def test_a_layers_own_copper_weight_wins_over_the_boards():
    stack = [StackupLayer("F.Cu", "copper", 0.035, copper_weight_oz=3.0),
             _fr4("dielectric 1", 1.5, "core"), _cu("B.Cu")]
    out = _resolve_copper_weights(BoardSpec(copper_weight_oz=1.0), stack)
    assert [lyr.thickness_mm for lyr in out if lyr.kind == "copper"] == [0.105, 0.035]


def test_target_thickness_solver_scales_dielectrics_and_leaves_copper_alone():
    before = _stackup_4layer()
    after = solve_target_thickness(before, 1.0)
    assert _total(after) == pytest.approx(1.0, abs=1e-3)
    assert [lyr.thickness_mm for lyr in after if lyr.kind == "copper"] == [_OZ_COPPER_MM] * 4
    d0 = [lyr.thickness_mm for lyr in before if lyr.kind == "dielectric"]
    d1 = [lyr.thickness_mm for lyr in after if lyr.kind == "dielectric"]
    ratios = [b / a for a, b in zip(d0, d1, strict=True)]
    assert ratios == pytest.approx([ratios[0]] * 3, rel=2e-3)     # proportional: shape preserved
    # input untouched
    assert [lyr.thickness_mm for lyr in before if lyr.kind == "dielectric"] == d0


# --- board_spec_fabs: tables built by import-time side effects ----------------------------------

def test_panel_minimums_reach_every_floor_table():
    """``_JLC_FLOORS.update(_JLC_PANEL)`` runs at import. After a split it must still run in
    the module that defines the tables, before ``FAB_PROFILES`` reads them."""
    for key, value in _JLC_PANEL.items():
        assert _JLC_FLOORS[key] == value and _JLC_ADVANCED_FLOORS[key] == value
    assert _PCBWAY_HDI_FLOORS["min_panel_rail_mm"] == 5.0
    assert _PCBWAY_HDI_FLOORS["max_panel_size_mm"] == (500.0, 500.0)
    assert get_fab_profile("jlcpcb_4layer") is FAB_PROFILES["jlcpcb_4layer"]


def test_hdi_rules_exist_only_for_an_hdi_profile():
    assert hdi_design_rules(BoardSpec()) is None
    rules = hdi_design_rules(BoardSpec(fab_profile="jlcpcb_hdi_6layer"))
    assert rules["min_microvia_drill"] < rules["min_microvia_diameter"]
    assert set(rules) >= {"min_microvia_diameter", "min_microvia_drill", "min_via_annular_width"}


# --- board_spec_model / board_spec_impedance --------------------------------------------------

def test_material_presets():
    assert resolve_material(None) is None and resolve_material("Unobtainium") is None
    assert resolve_material("FR4") == {"epsilon_r": 4.5, "loss_tangent": 0.02, "f0_hz": 1.0e9}
    for name, preset in _MATERIALS.items():
        assert 1.0 < preset["epsilon_r"] < 10 and 0 < preset["loss_tangent"] < 0.1, name
    assert resolve_material("RT5880")["loss_tangent"] < resolve_material("FR4")["loss_tangent"]


def test_target_field_takes_the_first_alias_that_is_present_and_not_none():
    t = {"z0": None, "impedance_ohm": 50, "width": 0}
    assert _target_field(t, "z0", "impedance_ohm") == 50
    assert _target_field(t, "width", "w") == 0                  # 0 is a value, not an absence
    assert _target_field(t, "nope", default=7) == 7 and _target_field(t, "nope") is None


def test_dielectric_span_between_two_coppers():
    stack = _stackup_4layer()                     # cu 0.1 cu 1.24 cu 0.1 cu -> indices 0..6
    total, idxs, eps = _dielectric_span(stack, 0, 2)
    assert (total, idxs, eps) == (pytest.approx(0.1), [1], pytest.approx(4.5))
    total, idxs, _ = _dielectric_span(stack, 6, 0)               # order-free; inner copper ignored
    assert total == pytest.approx(1.44) and idxs == [1, 3, 5]
    assert _dielectric_span(stack, 2, 2) == (0.0, [], None)


# --- board_spec_validate: findings and the fiducial grader ------------------------------------

def test_violation_and_finding_share_one_item_shape():
    v = _violation("track width", 0.08, 0.127, "error")
    assert v["message"] == "0.08mm track width < 0.127mm fab minimum"
    assert "requested 0.2" in _violation("clearance", 0.2, 0.3, "warning")["message"]
    f = _finding("fiducials", "error", "too few", requested=1, minimum=3, where="top")
    assert set(v) <= set(f) and (f["requested"], f["minimum"], f["where"]) == (1, 3, "top")
    assert _finding("x", "warning", "m")["requested"] is None


def test_rot_y_down_is_clockwise_because_the_board_frame_is_y_down():
    assert _rot_y_down(1.0, 0.0, 90.0) == pytest.approx((0.0, -1.0))
    assert _rot_y_down(1.0, 0.0, 180.0) == pytest.approx((-1.0, 0.0))
    assert _rot_y_down(1.0, 0.0, 270.0) == pytest.approx((0.0, 1.0))
    assert _rot_y_down(3.0, 4.0, 0.0) == pytest.approx((3.0, 4.0))
    assert math.hypot(*_rot_y_down(3.0, 4.0, 37.0)) == pytest.approx(5.0)


def test_sexpr_readers():
    assert _sexpr_num("1.5") == 1.5 and _sexpr_num(None, 9.0) == 9.0 and _sexpr_num("x") == 0.0
    assert _node_at(sexpr, sexpr.loads("(pad (at 1 2 90))")) == (1.0, 2.0, 90.0)
    assert _node_at(sexpr, sexpr.loads("(pad (at 1 2))")) == (1.0, 2.0, 0.0)
    assert _node_at(sexpr, sexpr.loads("(pad (size 1 1))")) == (0.0, 0.0, 0.0)


def _fid(copper: float, margin: str) -> list:
    return sexpr.loads(f"(pad 1 smd circle (size {copper} {copper}) {margin})")


def test_fiducial_mask_opening_must_clear_the_dot():
    profile = get_fab_profile("generic_2layer")                 # expects a 2.0 mm opening
    ok = _grade_fiducial_pad(sexpr, _fid(1.0, "(solder_mask_margin 0.5)"), profile, (5, 5))
    assert ok == []
    small = _grade_fiducial_pad(sexpr, _fid(1.0, "(solder_mask_margin 0.25)"), profile, (5, 5))
    assert [f["severity"] for f in small] == ["warning"] and small[0]["requested"] == 1.5
    none = _grade_fiducial_pad(sexpr, _fid(1.0, ""), profile, (5, 5))
    assert [f["severity"] for f in none] == ["error"] and "no contrast ring" in none[0]["message"]


def test_fiducial_pattern_grading():
    profile = get_fab_profile("generic_2layer")                 # needs 3 global fiducials
    sides = {"sides_mm": [30.0, 40.0, 50.0], "shape": "scalene", "ambiguous": False,
             "mirror_ambiguous": False}
    assert _grade_fiducial_pattern(sides, 3, profile) == []
    few = _grade_fiducial_pattern(sides, 2, profile)
    assert few[0]["severity"] == "error" and (few[0]["requested"], few[0]["minimum"]) == (2, 3)
    for shape, phrase in (("collinear", "collinear"), ("equilateral", "120° rotation")):
        bad = _grade_fiducial_pattern({**sides, "shape": shape, "ambiguous": True}, 3, profile)
        assert bad[0]["severity"] == "error" and phrase in bad[0]["message"]
    soft = _grade_fiducial_pattern({**sides, "shape": "isosceles", "mirror_ambiguous": True,
                                    "weak_triangle": True, "height_ratio": 0.05}, 3, profile)
    assert [f["severity"] for f in soft] == ["warning", "warning"]


# --- board_spec_parse -------------------------------------------------------------------------

def test_parse_keepout_normalizes_the_rect_and_keeps_only_given_flags():
    k = _parse_keepout(0, {"name": "ant", "rect_mm": [10, 8, 2, 1], "tracks": "not_allowed",
                           "allow_nets": ["GND", 5]})
    assert k.rect_mm == (2.0, 1.0, 10.0, 8.0) and k.tracks == "not_allowed"
    assert (k.layers, k.allow_nets) == ("all_copper", ["GND", "5"])


@pytest.mark.parametrize("raw,fragment", [
    ("x", "must be a dict"), ({"name": "a"}, "needs 'name' and 'rect_mm'"),
    ({"name": "a", "rect_mm": [0, 0, 1]}, r"must be \[x0, y0, x1, y1\]"),
    ({"name": "a", "rect_mm": [0, 0, 0, 5]}, "degenerate"),
    ({"name": "a", "rect_mm": [0, 0, 1, 1], "vias": "maybe"}, "'allowed' or 'not_allowed'"),
    ({"name": "a", "rect_mm": [0, 0, 1, 1], "allow_nets": "GND"}, "must be a list"),
])
def test_parse_keepout_refusals(raw, fragment):
    with pytest.raises(ValueError, match=fragment):
        _parse_keepout(3, raw)


def test_parse_mounting_hole():
    h = _parse_mounting_hole(0, {"at_mm": [3, 4], "diameter_mm": "3.2", "plated": 1,
                                 "pad_diameter_mm": 6})
    assert (h.at_mm, h.diameter_mm, h.plated, h.pad_diameter_mm, h.ref) == \
        ((3.0, 4.0), 3.2, True, 6.0, None)
    for raw, fragment in (({"at_mm": [0, 0]}, "needs 'at_mm' and 'diameter_mm'"),
                          ({"at_mm": [0, 0], "diameter_mm": 0}, "must be > 0")):
        with pytest.raises(ValueError, match=fragment):
            _parse_mounting_hole(0, raw)


def test_parse_fiducial_defaults_and_refusals():
    f = _parse_fiducial(0, {"at_mm": [1, 2]})
    assert (f.at_mm, f.copper_dia_mm, f.mask_dia_mm, f.kind, f.owner) == \
        ((1.0, 2.0), 1.0, 2.0, "global", None)
    with pytest.raises(TypeError, match="must be a dict"):
        _parse_fiducial(0, [1, 2])
    for raw, fragment in (({}, "needs 'at_mm'"),
                          ({"at_mm": [0, 0], "copper_dia_mm": 0}, "must be > 0"),
                          ({"at_mm": [0, 0], "mask_dia_mm": 1.0}, "must exceed"),
                          ({"at_mm": [0, 0], "kind": "panel"}, "'global' or 'local'")):
        with pytest.raises(ValueError, match=fragment):
            _parse_fiducial(0, raw)


def test_parse_design_rules_coerces_given_fields_and_leaves_the_rest_none():
    r = _parse_design_rules({"min_track_width_mm": "0.15", "min_via_drill_mm": 0.3})
    assert (r.min_track_width_mm, r.min_via_drill_mm, r.min_clearance_mm) == (0.15, 0.3, None)
    assert _parse_design_rules({}) == DesignRules()
    with pytest.raises(ValueError, match="must be a dict"):
        _parse_design_rules([])


# --- the façade contract ----------------------------------------------------------------------

def test_facade_reexports_the_same_objects():
    assert board_spec.BoardSpec is BoardSpec and board_spec.FAB_PROFILES is FAB_PROFILES
    assert board_spec._stackup_nlayer is _stackup_nlayer
    assert board_spec._grade_fiducial_pattern is _grade_fiducial_pattern
    assert board_spec._JLC_FLOORS is _JLC_FLOORS                 # the SAME mutated dict, not a copy
