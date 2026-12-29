"""Direct unit tests for the helpers the SR-1682 ``layout_rules.py`` split isolates.

Measured before writing these: 18 of the module's 44 definitions were never
named by any test — the whole net-class model (5 of 5), the DRU string helpers,
the keep-out polygon clipper, and the net classifiers the crosstalk and
switcher rules share. They were reached only through ``derive_layout_rules`` /
``derive_switcher_keepouts`` on a full netlist, where a wrong tier or an
unescaped quote shows up as "KiCad rejected the rule file", not as a failure
that names the helper.

Each case is checkable by hand: arithmetic, a KiCad file-format rule stated in
the code's own comments, or polygon geometry. Helpers are imported from the
``layout_rules_*`` module that OWNS them, which is also what makes a diff there
select this file in ``ci_affected``.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis import layout_rules
from kicad_mcp.analysis.layout_rules_classes import (
    DIFF_PAIR_CLASS,
    DIFF_PAIR_USB_CLASS,
    GROUND_CLASS,
    HIGH_CURRENT_POWER_CLASS,
    POWER_CLASS,
    NetClassDefinition,
    _current_driven_class,
    _rail_is_high_current,
    _width_tier,
    default_class_template,
)
from kicad_mcp.analysis.layout_rules_crosstalk import _crosstalk_aggressors, _crosstalk_victims
from kicad_mcp.analysis.layout_rules_derive import (
    LayoutRulesPatch,
    NetClassAssignment,
    _looks_like_usb,
)
from kicad_mcp.analysis.layout_rules_dru import _dru_quote, _uniq_rule_name, render_kicad_dru
from kicad_mcp.analysis.layout_rules_keepout import (
    SwitcherKeepoutArea,
    _board_pad_centres_by_net,
    _clip_half_plane,
    _dru_unquote,
    _named_keepout_regions,
)
from kicad_mcp.analysis.layout_rules_switcher import _board_sensitive_nets, _inductor_refs_on_net

# --- layout_rules_classes ------------------------------------------------------------------

def _cls(**kw) -> NetClassDefinition:
    return NetClassDefinition(name="X", clearance=0.15, track_width=0.25, via_diameter=0.6,
                              via_drill=0.3, **kw)


def test_a_class_without_diff_pair_geometry_emits_no_diff_pair_keys():
    assert not any(k.startswith("diff_pair") for k in _cls().to_kicad_dict())


def test_kicad_needs_all_three_diff_pair_fields_or_none():
    """Set any one and the other two are filled: gap/via-gap from clearance, width from
    the track — KiCad rejects a class carrying only some of them."""
    d = _cls(diff_pair_gap=0.2).to_kicad_dict()
    assert (d["diff_pair_gap"], d["diff_pair_width"], d["diff_pair_via_gap"]) == (0.2, 0.25, 0.15)
    d = _cls(diff_pair_width=0.18).to_kicad_dict()
    assert (d["diff_pair_gap"], d["diff_pair_width"], d["diff_pair_via_gap"]) == (0.15, 0.18, 0.15)


def test_to_kicad_dict_carries_every_field_kicad_reads():
    d = _cls().to_kicad_dict()
    assert {"name", "clearance", "track_width", "via_diameter", "via_drill", "microvia_diameter",
            "microvia_drill", "wire_width", "bus_width", "line_style", "priority", "pcb_color",
            "schematic_color"} == set(d)
    # "non-zero if the class is used"
    assert d["microvia_diameter"] > 0 and d["microvia_drill"] > 0


def test_template_priorities_put_the_most_specific_class_first():
    """KiCad: the LOWEST number wins a tie. Specific beats broad; Default is the sentinel."""
    order = [HIGH_CURRENT_POWER_CLASS, DIFF_PAIR_USB_CLASS, POWER_CLASS, DIFF_PAIR_CLASS,
             default_class_template()]
    prios = [c.priority for c in order]
    assert prios == sorted(prios) and len(set(prios)) == len(prios)
    assert GROUND_CLASS.priority == POWER_CLASS.priority
    assert default_class_template().priority == 2 ** 31 - 1
    # USB must out-rank the generic pair, or a USB pair matching both gets the wrong gap.
    assert DIFF_PAIR_USB_CLASS.priority < DIFF_PAIR_CLASS.priority


def test_default_class_template_is_a_fresh_object_each_call():
    a = default_class_template()
    a.track_width = 9.9                       # "callers can tweak defaults before building a patch"
    assert default_class_template().track_width == 0.20


@pytest.mark.parametrize("name,expected", [
    ("VBUS", True), ("vbus", True), ("+5V", True), ("+BATT", True), ("/power/VBAT", True),
    ("/a/b/+VSYS", True), ("+3V3", False), ("VBUS_SENSE", False), ("GND", False), ("", False),
])
def test_rail_is_high_current_matches_the_bare_name_case_insensitively(name, expected):
    assert _rail_is_high_current(name) is expected


@pytest.mark.parametrize("width,tier", [
    (0.30, 0.30), (0.3001, 0.35), (0.31, 0.35), (0.35, 0.35), (0.01, 0.05), (1.0, 1.0),
    (1.23, 1.25),
])
def test_width_tier_rounds_up_and_never_undershoots(width, tier):
    assert _width_tier(width) == tier
    assert _width_tier(width) >= width - 1e-9


def test_width_tier_does_not_jump_a_tier_on_float_dust():
    """Widths arrive COMPUTED (the ampacity inverse), not typed. ``0.1 + 0.2`` is
    0.30000000000000004; a bare ``ceil(w / 0.05)`` sees 6.000000000000001 and returns 0.35 —
    a whole tier of copper for 4e-17 mm. (No two-decimal LITERAL in 0.05–10 mm trips this,
    which is why a first draft of this test passed with the guard deleted.)"""
    assert 0.1 + 0.2 != 0.30
    assert _width_tier(0.1 + 0.2) == 0.30
    assert _width_tier(0.35 + 1e-12) == 0.35
    assert _width_tier(0.35 + 1e-6) == 0.40                  # a real excess still rounds up


def test_current_driven_class_scales_its_via_with_the_track():
    c = _current_driven_class(0.50)
    assert (c.name, c.track_width, c.clearance) == ("Current_0.50mm", 0.50, 0.20)
    assert (c.via_drill, c.via_diameter) == (0.30, 0.60)             # floor: 0.25 -> 0.30
    assert _current_driven_class(1.0).via_drill == 0.50
    wide = _current_driven_class(3.0)
    assert (wide.via_drill, wide.via_diameter) == (0.60, 0.90)       # capped at a 1.2 mm track
    # A measured current out-ranks a guess from the rail's name.
    assert c.priority < HIGH_CURRENT_POWER_CLASS.priority


# --- layout_rules_derive ---------------------------------------------------------------------

@pytest.mark.parametrize("a,b,usb", [
    ("USB_D+", "USB_D-", True), ("usb_dp", "usb_dm", True), ("D+", "D-", True),
    ("LVDS0_P", "LVDS0_N", False), ("ETH_TX_P", "ETH_TX_N", False), ("CAN_H", "CAN_L", False),
])
def test_looks_like_usb(a, b, usb):
    assert _looks_like_usb(a, b) is usb


def test_patch_to_dict_is_json_shaped_and_keeps_keepouts():
    patch = LayoutRulesPatch(
        classes=[POWER_CLASS],
        assignments=[NetClassAssignment("+3V3", "Power", "power rail")],
        rationale={"+3V3": "power rail"}, summary={"nets": 1})
    d = patch.to_dict()
    assert d["classes"] == [POWER_CLASS.to_kicad_dict()]
    assert d["assignments"] == [{"pattern": "+3V3", "netclass": "Power", "rationale": "power rail"}]
    assert d["summary"] == {"nets": 1} and d["switcher_keepouts"] == []
    d["summary"]["nets"] = 99
    assert patch.summary == {"nets": 1}                        # a copy, not the live dict


def test_a_patch_does_not_share_its_default_containers():
    a, b = LayoutRulesPatch([], []), LayoutRulesPatch([], [])
    a.rationale["x"] = "y"
    a.switcher_keepouts.append("k")
    assert b.rationale == {} and b.switcher_keepouts == []


# --- layout_rules_dru ----------------------------------------------------------------------------

def test_dru_quote_escapes_the_backslash_first():
    assert _dru_quote("VIN") == "VIN"
    assert _dru_quote("O'NET") == "O\\'NET"
    assert _dru_quote("A\\B") == "A\\\\B"
    # Order matters: quote-then-backslash would double the backslash it just added.
    assert _dru_quote("\\'") == "\\\\\\'"


@pytest.mark.parametrize("name", ["VIN", "O'NET", "A\\B", "\\'", "/sheet/D+", "it's a\\'mess",
                                  'P"Q', 'A\\"B\'C'])
def test_dru_quote_round_trips_through_the_reader(name):
    assert _dru_unquote(_dru_quote(name)) == name


def test_uniq_rule_name_numbers_from_two_and_remembers():
    seen: set[str] = set()
    assert [_uniq_rule_name("xtalk", seen) for _ in range(3)] == ["xtalk", "xtalk_2", "xtalk_3"]
    assert _uniq_rule_name("other", seen) == "other"
    assert seen == {"xtalk", "xtalk_2", "xtalk_3", "other"}


def test_render_kicad_dru():
    assert render_kicad_dru([]) == "(version 1)\n"                  # valid and inert
    assert render_kicad_dru(["(rule a)", "(rule b)"]) == "(version 1)\n(rule a)\n(rule b)\n"


# --- net classifiers shared by the crosstalk and switcher rules -------------------------------

def _tags(kind="signal", signal_class=None):
    return SimpleNamespace(kind=kind, signal_class=signal_class)


def _graph(net_tags, nodes=None):
    nodes = nodes or {}
    return SimpleNamespace(net_tags=net_tags, nodes_on=lambda net: nodes.get(net, []))


def test_board_sensitive_nets():
    g = _graph({"NRST": _tags(signal_class="reset"), "CLK": _tags(signal_class="clock"),
                "VOUT_FB": _tags(), "fb": _tags(), "SDA": _tags(signal_class="i2c"),
                "+3V3": _tags(kind="power"), "PWR_FB": _tags(kind="power"), "ORPHAN": None})
    assert _board_sensitive_nets(g) == ["CLK", "NRST", "VOUT_FB", "fb"]      # sorted, signals only


def test_inductor_refs_need_a_digit_after_the_l():
    g = _graph({}, {"SW": [{"ref": "L1"}, {"ref": "L12"}, {"ref": "LD1"}, {"ref": "LED3"},
                           {"ref": "U1"}, {"ref": "L1"}, {}]})
    # LD1 / LED3 are not inductors
    assert _inductor_refs_on_net(g, "SW") == ["L1", "L12"]
    assert _inductor_refs_on_net(g, "NOPE") == []


def test_crosstalk_aggressors_are_clocks_plus_the_switch_nodes():
    g = _graph({"CLK": _tags(signal_class="clock"), "SDA": _tags(signal_class="i2c"), "X": None})
    assert _crosstalk_aggressors(g, ["SW1"]) == ["CLK", "SW1"]
    assert _crosstalk_aggressors(g, None) == ["CLK"]


def test_a_clock_is_an_aggressor_never_its_own_victim():
    """``_board_sensitive_nets`` lists clocks (keep-out wants them away from a switch node);
    the crosstalk victim list must drop them again, or a clock is spaced from itself."""
    g = _graph({"CLK": _tags(signal_class="clock"), "NRST": _tags(signal_class="reset"),
                "VOUT_FB": _tags()})
    assert _crosstalk_victims(g, ["CLK"]) == ["NRST", "VOUT_FB"]
    assert _crosstalk_victims(g, []) == ["NRST", "VOUT_FB"]             # still not a victim
    assert _crosstalk_victims(g, ["NRST"]) == ["VOUT_FB"]               # nor any declared aggressor


# --- layout_rules_keepout: polygon clipping and board read-back -------------------------------

SQUARE = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)]


def _area(poly) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1],
                                                             strict=True))) / 2


def test_clip_half_plane_keeps_the_near_side():
    left = _clip_half_plane(SQUARE, 0, 0.5, -1)                        # keep x <= 0.5
    assert _area(left) == pytest.approx(1.0) and max(p[0] for p in left) == 0.5
    right = _clip_half_plane(SQUARE, 0, 0.5, +1)                       # keep x >= 0.5
    assert _area(right) == pytest.approx(3.0) and min(p[0] for p in right) == 0.5
    top = _clip_half_plane(SQUARE, 1, 1.5, +1)                         # keep y >= 1.5
    assert _area(top) == pytest.approx(1.0) and min(p[1] for p in top) == 1.5


def test_clip_half_plane_inside_outside_and_the_two_halves_tile():
    assert _clip_half_plane(SQUARE, 0, 5.0, -1) == SQUARE               # wholly inside: untouched
    # wholly outside: nothing left
    assert _clip_half_plane(SQUARE, 0, -1.0, -1) == []
    for edge in (0.3, 1.0, 1.7):
        assert _area(_clip_half_plane(SQUARE, 1, edge, -1)) + \
            _area(_clip_half_plane(SQUARE, 1, edge, +1)) == pytest.approx(4.0)


def test_clip_half_plane_cuts_a_slanted_edge_at_the_right_point():
    tri = [(0.0, 0.0), (4.0, 0.0), (0.0, 4.0)]
    got = _clip_half_plane(tri, 0, 1.0, -1)                            # hypotenuse: x + y = 4
    assert (1.0, 3.0) in got and (1.0, 0.0) in got
    # minus the 3x3 right triangle
    assert _area(got) == pytest.approx(8.0 - 4.5)


def test_keepout_area_to_dict_rounds_to_microns():
    area = SwitcherKeepoutArea(name="ko_U1", ref="U1", center=(1.23456, 2.0), radius_mm=3.14159,
                               polygon=[(0.00049, 1.0), (1.0, 1.0)], sensitive_nets=["FB"])
    d = area.to_dict()
    assert d["center"] == [1.235, 2.0] and d["radius_mm"] == 3.142
    assert d["polygon"] == [[0.0, 1.0], [1.0, 1.0]] and d["via_only"] is False
    d["sensitive_nets"].append("X")
    assert area.sensitive_nets == ["FB"]                                # a copy


_ZONE = '(zone (name "{name}") {ko} (polygon (pts {pts})))'


def _pcb(*zones: str) -> list:
    return sexpr.loads("(kicad_pcb " + " ".join(zones) + ")")


def test_named_keepout_regions_returns_the_bounding_box_of_wanted_keepouts_only():
    ko = "(keepout (tracks not_allowed))"
    tri = "(xy 1 2) (xy 5 2) (xy 3 8)"
    doc = _pcb(_ZONE.format(name="ko_sw", ko=ko, pts=tri),
               _ZONE.format(name="ko_other", ko=ko, pts=tri),              # not asked for
               _ZONE.format(name="GND_pour", ko="", pts=tri),              # a fill, not a keep-out
               _ZONE.format(name="ko_thin", ko=ko, pts="(xy 0 0) (xy 1 1)"))  # degenerate
    got = _named_keepout_regions(doc, {"ko_sw", "GND_pour", "ko_thin"})
    assert got == {"ko_sw": (1.0, 2.0, 5.0, 8.0)}


_FP = ('(footprint "R" (at {x} {y} {rot}) (property "Reference" "{ref}")'
       ' (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu") (net 1 "VIN"))'
       ' (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") {net2}))')


def test_board_pad_centres_by_net_places_pads_and_skips_netless_ones():
    doc = _pcb('(net 1 "VIN")', '(net 2 "SW")',
               _FP.format(x=10, y=20, rot=0, ref="R1", net2='(net 2 "SW")'),
               _FP.format(x=50, y=60, rot=180, ref="R2", net2=""))
    got = _board_pad_centres_by_net(doc)
    assert got["SW"] == [pytest.approx((11.0, 20.0))]
    # R2 is turned 180°: its pad 1 (local −1, 0) lands on the far side of the origin.
    assert sorted(got["VIN"]) == [pytest.approx((9.0, 20.0)), pytest.approx((51.0, 60.0))]
    assert set(got) == {"VIN", "SW"}                                    # R2 pad 2 has no net


# --- the façade contract ----------------------------------------------------------------------

def test_facade_reexports_the_same_objects():
    assert layout_rules.NetClassDefinition is NetClassDefinition
    assert layout_rules._clip_half_plane is _clip_half_plane
    assert layout_rules._dru_quote is _dru_quote
    assert layout_rules.POWER_CLASS is POWER_CLASS
    assert layout_rules.LayoutRulesPatch is LayoutRulesPatch
