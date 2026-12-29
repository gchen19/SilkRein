"""#446: rules derived from the board for the router — per-pad clearance out to
the solder-mask opening, net-class vias at the board's minimum ring."""
from __future__ import annotations

import inspect
import json
import shutil
from pathlib import Path

import pytest
from silkrein.route.autorouter import derived_rules as dr
from silkrein.route.autorouter.derived_rules_stage import (
    not_held_by,
    route_with_derived_rules,
)


def _pad(num, uuid, *, net="A", layers='"F.Cu" "F.Mask" "F.Paste"', extra=""):
    uid = f'(uuid "{uuid}")' if uuid else ""
    return (f'\t\t(pad "{num}" smd rect (at 0 0) (size 1 1) (layers {layers})'
            f' (net "{net}") {extra}{uid})\n')


def _board(footprints: str, *, margin=0.2, web=None) -> str:
    webs = f"\t\t(solder_mask_min_width {web})\n" if web is not None else ""
    return ('(kicad_pcb (version 20241229)\n\t(setup\n'
            f'\t\t(pad_to_mask_clearance {margin})\n{webs}\t)\n'
            '\t(net 0 "")\n\t(net 1 "A")\n\t(net 2 "B (x)")\n' + footprints + ')\n')


def _fp(ref: str, pads: str, extra: str = "") -> str:
    return (f'\t(footprint "lib:{ref}" (layer "F.Cu")\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0))\n{extra}{pads}\t)\n')


PRO = {"board": {"design_settings": {"rules": {"min_via_annular_width": 0.1,
                                               "min_through_hole_diameter": 0.3}}},
       "net_settings": {
           "classes": [
               {"name": "Default", "clearance": 0.15, "via_diameter": 0.46, "via_drill": 0.3},
               {"name": "Wide", "clearance": 0.3, "via_diameter": 0.8, "via_drill": 0.4},
               {"name": "Tiny", "clearance": 0.15, "via_diameter": 0.03, "via_drill": 0.01}],
           "netclass_patterns": [{"netclass": "Wide", "pattern": "B*"}]}}


def _rules(text, pro=PRO, **kw):
    staged, rules = dr.derive(text, pro, **kw)
    return staged, {r.uuid: r for r in rules.pad_rules}, rules


def test_margin_wider_than_class_clearance_becomes_a_pad_override():
    text = _board(_fp("U1", _pad(1, "u-1")))
    staged, by, rules = _rules(text)
    assert by["u-1"].clearance_mm == 0.21 and by["u-1"].margin_mm == 0.2
    assert by["u-1"].was_mm is None and by["u-1"].ref == "U1" and by["u-1"].pad == "1"
    assert staged.count("(clearance 0.21)") == 1
    assert rules.summary()["pad_clearance_mm"] == {"0.21": 1}


def test_margin_precedence_is_pad_then_footprint_then_board():
    text = _board(
        _fp("U1", _pad(1, "pad-own", extra="(solder_mask_margin 0.5) ") + _pad(2, "fp-level"),
            extra="\t\t(solder_mask_margin 1)\n")
        + _fp("U2", _pad(1, "board-level")))
    _, by, _ = _rules(text)
    assert by["pad-own"].clearance_mm == 0.51
    assert by["fp-level"].clearance_mm == 1.01
    assert by["board-level"].clearance_mm == 0.21


def test_mask_web_is_added_and_can_be_left_out():
    text = _board(_fp("U1", _pad(1, "u-1")), margin=0.1, web=0.1)
    _, by, rules = _rules(text)
    assert by["u-1"].clearance_mm == 0.21 and rules.mask_web_mm == 0.1
    # 0.1 + 0.01 is under the 0.15 class clearance: nothing to add without the web
    assert _rules(text, web=False)[1] == {}


def test_a_pad_whose_clearance_already_covers_the_opening_is_left_alone():
    text = _board(
        _fp("U1", _pad(1, "wide-class", net="B (x)")                  # class Wide: 0.3
            + _pad(2, "own-override", extra="(clearance 0.4) ")
            + _pad(3, "small-override", extra="(clearance 0.05) "))
        + _fp("U2", _pad(1, "fp-override"), extra="\t\t(clearance 0.25)\n"))
    staged, by, _ = _rules(text)
    assert set(by) == {"small-override"}
    assert by["small-override"].was_mm == 0.05
    assert "(clearance 0.05)" not in staged and "(clearance 0.4)" in staged


def test_pads_with_no_opening_or_no_copper_or_no_uuid():
    text = _board(_fp("U1",
                      _pad(1, "no-mask", layers='"F.Cu"')
                      + _pad(2, "aperture-only", layers='"F.Mask"')
                      + _pad(3, "")
                      + _pad(4, "thru", layers='"*.Cu" "*.Mask"')))
    _, by, rules = _rules(text)
    assert set(by) == {"thru"}
    assert rules.pads_without_uuid == 1


def test_zero_board_margin_derives_nothing():
    text = _board(_fp("U1", _pad(1, "u-1")), margin=0)
    staged, by, rules = _rules(text)
    assert staged == text and not by and not rules.via_classes


def test_restore_gives_the_original_text_back():
    text = _board(_fp("U1", _pad(1, "a") + _pad(2, "b", extra="(clearance 0.05) "))
                  + _fp("U2", _pad(1, "c", net="B (x)")))
    staged, _, rules = _rules(text)
    assert staged != text
    # a router appends copper and may add its own text after the footprints
    routed = staged.replace("\n)\n", '\n\t(segment (start 0 0) (end 1 1) (net "A"))\n)\n')
    back, n = dr.restore_pad_clearances(routed, rules)
    assert n == 2
    assert back == text.replace("\n)\n", '\n\t(segment (start 0 0) (end 1 1) (net "A"))\n)\n')


def test_class_via_is_raised_to_the_minimum_ring():
    pro = json.loads(json.dumps(PRO))
    changed = dr.clamp_class_vias(pro)
    assert changed == [{"class": "Default", "via_diameter_mm": 0.5, "was_mm": 0.46,
                        "via_drill_mm": 0.3}]
    classes = {c["name"]: c for c in pro["net_settings"]["classes"]}
    assert classes["Default"]["via_diameter"] == 0.5
    assert classes["Wide"]["via_diameter"] == 0.8          # ring 0.2: untouched
    assert classes["Tiny"]["via_diameter"] == 0.03         # drill under the minimum hole


def test_class_clearance_lookup_assignments_beat_patterns():
    pro = json.loads(json.dumps(PRO))
    pro["net_settings"]["netclass_assignments"] = {"B (x)": ["Default"]}
    look = dr.class_clearance_of(pro)
    assert look("B (x)") == 0.15 and look("Bus") == 0.3 and look("A") == 0.15
    assert dr.class_clearance_of(None)("A") == 0.0


@pytest.mark.parametrize(("net", "clearance"), [
    ("HV1", 0.8),           # in both classes: the lower priority number wins
    ("V1", 0.2), ("hv1", 0.2),
    ("D[0]", 0.4),          # a bus net: the wildcard has no character sets
    ("D0", 0.4),            # and as a regular expression the pattern means this one
    ("D2", 0.15),
    ("PWR", 0.15),          # its class states no clearance
    ("A", 0.15),
    ("X1", 0.2),            # in Default by name, which its priority puts last
    ("", 0.15),             # a pad without a net: Default, though "/*" matches nothing too
    ("E2", 0.4), ("E9", 0.15), ("DM", 0.4),         # members of a bus, by number and by name
    ("VBUS_SENSE", 0.4), ("HV_FB", 0.8), ("MAIN_VIN", 0.15),        # KiCad anchors the two ends
])
def test_class_clearance_lookup_reads_patterns_and_priorities_as_kicad_does(net, clearance):
    """Each figure is what ``pad.GetOwnClearance`` of KiCad 10.0.9 says for this project."""
    look = dr.class_clearance_of({"net_settings": {
        "classes": [{"name": "Default", "clearance": 0.15, "priority": 2 ** 31 - 1},
                    {"name": "LV", "clearance": 0.2, "priority": 1},
                    {"name": "HV", "clearance": 0.8, "priority": 0},
                    {"name": "bus", "clearance": 0.4, "priority": 2},
                    {"name": "bare", "priority": 0}],
        "netclass_assignments": {"PWR": ["bare"], "X1": ["Default"]},
        "netclass_patterns": [{"netclass": "LV", "pattern": "*1"},
                              {"netclass": "HV", "pattern": "HV.+"},
                              {"netclass": "bus", "pattern": "D[0]"},
                              {"netclass": "bus", "pattern": "("},
                              {"netclass": "HV", "pattern": "/*"},
                              {"netclass": "bus", "pattern": "E[7..0]"},
                              {"netclass": "bus", "pattern": "USB{DP DM}"},
                              {"netclass": "bus", "pattern": "VBUS|VIN"}]}})
    assert look(net) == clearance


@pytest.mark.parametrize(("pattern", "inside", "outside"), [
    ("(?i)vbus.*", "VBUS_5V", "HV"),
    ("(?x)H V", "HV", "H V"),
    (r"{(A)\1 (B)\1}", "BB", "AB"),              # each member counts its own groups
    ("{(?P<x>A)(?P=x) (?P<x>B)(?P=x)}", "BB", "AB")])
def test_a_pattern_with_flags_or_groups_reads_as_in_kicad(pattern, inside, outside):
    look = dr.class_clearance_of({"net_settings": {
        "classes": [{"name": "Default", "clearance": 0.15}, {"name": "W", "clearance": 0.8}],
        "netclass_patterns": [{"netclass": "W", "pattern": pattern}]}})
    assert (look(inside), look(outside)) == (0.8, 0.15)


@pytest.mark.parametrize("said", [None, "3", [], {}])
def test_a_version_or_priority_that_is_no_number_counts_as_not_said(said):
    look = dr.class_clearance_of({"net_settings": {
        "meta": {"version": said},
        "classes": [{"name": "Default", "clearance": 0.15}, {"name": "A", "clearance": 0.6},
                    {"name": "W", "clearance": 0.8, "priority": said, "nets": ["X"]},
                    {"name": "B", "clearance": 0.4, "priority": 0}],
        "netclass_patterns": [{"netclass": n, "pattern": "HV"} for n in ("W", "A", "B")]}})
    assert (look("HV"), look("X")) == (0.6, 0.15)


def test_class_clearance_lookup_takes_the_first_class_of_the_file_up_to_kicad_8():
    """Settings version 3 has no priorities; from version 4 on, a missing one is no order."""
    for version, clearance in ((3, 0.8), (4, 0.6)):
        look = dr.class_clearance_of({"net_settings": {
            "meta": {"version": version},
            "classes": [{"name": "Default", "clearance": 0.15}, {"name": "W", "clearance": 0.8},
                        {"name": "A", "clearance": 0.6}],
            "netclass_patterns": [{"netclass": n, "pattern": "HV"}
                                  for n in ("A", "Default", "W")]}})
        assert look("HV") == clearance


def test_class_clearance_lookup_reads_the_net_lists_of_a_kicad_6_project():
    classes = [{"name": "Default", "clearance": 0.15, "nets": []},
               {"name": "W", "clearance": 0.8, "nets": ["HV", "VBUS"]}]
    for version, clearance in ((0, 0.8), (2, 0.8), (3, 0.15)):       # 3 on ignores them
        look = dr.class_clearance_of({"net_settings": {"meta": {"version": version},
                                                       "classes": classes}})
        assert look("HV") == clearance and look("A") == 0.15


def _project(tmp_path: Path, text: str) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(text)
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(PRO))
    return pcb


def test_stage_routes_a_copy_and_restores_board_and_project(tmp_path):
    text = _board(_fp("U1", _pad(1, "u-1")))
    pcb = _project(tmp_path, text)
    out = tmp_path / "out" / "b.routed.kicad_pcb"
    out.parent.mkdir()
    seen = {}

    def route(src: str, dst: str) -> dict:
        seen["text"] = Path(src).read_text()
        seen["pro"] = json.loads(Path(src).with_suffix(".kicad_pro").read_text())
        shutil.copy2(src, dst)
        shutil.copy2(Path(src).with_suffix(".kicad_pro"), Path(dst).with_suffix(".kicad_pro"))
        return {"ok": True, "pcb_out": dst, "pcb_in": src}

    res = route_with_derived_rules(route, str(pcb), str(out), verify=False, engine="krt")
    assert "(clearance 0.21)" in seen["text"]
    assert seen["pro"]["net_settings"]["classes"][0]["via_diameter"] == 0.5
    assert out.read_text() == text                               # override taken back out
    assert json.loads(out.with_suffix(".kicad_pro").read_text()) == PRO
    assert pcb.read_text() == text and json.loads(pcb.with_suffix(".kicad_pro").read_text()) == PRO
    d = res["derived_rules"]
    assert d["pad_clearance_overrides"] == 1 and d["pads_restored"] == 1
    assert d["via_classes"][0]["class"] == "Default" and d["not_held"] == []
    assert res["pcb_in"] == str(pcb)


def test_stage_is_a_no_op_when_the_board_derives_nothing(tmp_path):
    pro = json.loads(json.dumps(PRO))
    pro["net_settings"]["classes"][0]["via_diameter"] = 0.6
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_board(_fp("U1", _pad(1, "u-1")), margin=0))
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
    called = []
    res = route_with_derived_rules(lambda s, d: called.append(s) or {}, str(pcb),
                                   str(tmp_path / "o.kicad_pcb"), verify=False)
    assert res is None and not called
    assert not (tmp_path / "o.derived_rules_input").exists()


def test_arms_that_cannot_hold_the_pad_rule_are_named():
    assert not_held_by("krt", None) == [] and not_held_by("trouting", None) == []
    assert not_held_by("trouting_then_krt", None) == []
    # #489: Freerouting is held to it through a pin clearance class in its DSN
    assert not_held_by("freerouting", None) == [] and not_held_by("trouting_then_fr", None) == []
    assert not_held_by("best", None) == []
    assert [e["arm"] for e in not_held_by("gridless_then_fr", None)] == ["gridless_then_fr"]
    assert [e["arm"] for e in not_held_by("best", ["krt", "topola"])] == ["topola"]


def test_autoroute_tool_derives_by_default():
    from silkrein.server.tools.routing import autoroute
    fn = getattr(autoroute, "fn", autoroute)
    assert inspect.signature(fn).parameters["derived_rules"].default is True
