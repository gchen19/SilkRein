"""#491 — Trouting keeps the board's hole rule beside a plated pad with a thin ring.

Trouting 0.5.1 always keeps ``min_hole_clearance`` from an unplated hole and from a via,
but from a plated pad only when the board carries a custom ``hole_clearance`` rule. A
mounting hole drawn as a plated pad with no ring then gets a track 0.2 mm from its
copper, which is 0.2 mm from the hole under a 0.25 mm rule (four of the 50 pr50 boards).

The thin pad is told on the copy Trouting reads, by a clearance of its own that comes off
again. Stating a custom rule instead changed how Trouting reads every other item: a drawing
on a 1 mm net was kept 0.2 mm away, and a slot became a round hole.
"""
from __future__ import annotations

import json
import re

import pytest
from silkrein.route.autorouter import external
from silkrein.route.autorouter.trouting_holes import RULE_NAME, stage_holes, unstage_holes

BOARD = """(kicad_pcb
\t(version 20241229)
\t(generator "pcbnew")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(5 "F.SilkS" user)
\t\t(25 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "SIG")
\t(footprint "t:H"
\t\t(layer "F.Cu")
\t\t(at 10 10)
\t\t(property "Reference" "H1" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" {kind} circle (at 0 0) (size {size} {size}) (drill {drill})
\t\t\t(layers "*.Cu" "*.Mask"){more})
\t)
\t(footprint "t:A"
\t\t(layer "F.Cu")
\t\t(at 4 {y})
\t\t(property "Reference" "J1" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "SIG"))
\t)
\t(footprint "t:B"
\t\t(layer "F.Cu")
\t\t(at 16 {y})
\t\t(property "Reference" "J2" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "SIG"))
\t)
\t(gr_rect (start 0 0) (end 20 20) (stroke (width 0.05) (type default)) (fill no)
\t\t(layer "Edge.Cuts"))
)
"""

INNER = '(4 "In1.Cu" signal)\n\t\t(6 "In2.Cu" signal)\n\t\t'


def _board(tmp_path, *, size=3.0, drill=3.0, kind="thru_hole", clearance=0.2, hole=0.25,
           dru=None, more="", inner=False):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD.format(size=size, drill=drill, kind=kind, more=more, y=10.0)
                   .replace('(2 "B.Cu"', INNER + '(2 "B.Cu"' if inner else '(2 "B.Cu"'))
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {
            "min_hole_clearance": hole, "min_clearance": 0.0, "min_track_width": 0.2,
            "min_copper_edge_clearance": 0.3, "min_via_diameter": 0.5,
            "min_through_hole_diameter": 0.3, "min_via_annular_width": 0.1}}},
        "net_settings": {"classes": [{"name": "Default", "clearance": clearance,
                                      "track_width": 0.25, "via_diameter": 0.6,
                                      "via_drill": 0.3}]}}))
    if hole is None:
        pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
        del pro["board"]["design_settings"]["rules"]["min_hole_clearance"]
        pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
    if dru is not None:
        pcb.with_suffix(".kicad_dru").write_text(dru)
    return pcb


def _dru(pcb):
    p = pcb.with_suffix(".kicad_dru")
    return p.read_text() if p.exists() else None


def _h1(pcb):
    return pcb.read_text().split('(footprint "t:A"')[0]


UNUSED = " (remove_unused_layers yes) (keep_end_layers yes)"
MINE = '(version 1)\n(rule "mine" (constraint clearance (min {}mm)))\n'


@pytest.mark.parametrize("why", [
    {}, {"dru": ""}, {"dru": "# none\n"},           # no rules of its own
    {"hole": None},                                 # KiCad's own 0.25 mm then
    {"dru": '(version 1)\n(rule "s" (constraint silk_clearance (min 0.1mm)))\n'},
])
def test_a_plated_hole_without_a_ring_gets_the_clearance_that_covers_it(tmp_path, why):
    pcb = _board(tmp_path, **why)
    before = pcb.read_text()
    told = stage_holes(pcb)
    assert (told["mm"], told["pads"], told["how"]) == (0.25, ["H1.1"], "pad clearance")
    assert "(clearance 0.25)" in _h1(pcb) and _dru(pcb) == why.get("dru")
    text, n = unstage_holes(pcb.read_text(), told["undo"])
    assert n == 1 and re.sub(r'\(uuid "[^"]*"\)', "", text) == before


@pytest.mark.parametrize("state", ['(uuid "a1")', "(uuid a1)", "(tstamp a1)"])
def test_the_pad_keeps_its_id_in_any_dialect(tmp_path, state):
    pcb = _board(tmp_path, more=" " + state)
    told = stage_holes(pcb)
    saved = pcb.read_text().replace(state, '(uuid "a1")')       # as KiCad writes each of them
    text, n = unstage_holes(saved, told["undo"])
    assert n == 1 and '(uuid "a1")' in text and "(clearance" not in text


def test_a_copied_pad_with_the_same_id_keeps_its_own_clearance(tmp_path):
    pcb = _board(tmp_path, more=' (uuid "a1")')
    text = pcb.read_text()
    i, j = text.index('\t(footprint "t:H"'), text.index('\t(footprint "t:A"')
    copy = text[i:j].replace('"H1"', '"H2"').replace('(uuid "a1")', '(clearance 0.8) (uuid "a1")')
    pcb.write_text(text[:j] + copy + text[j:])
    before = pcb.read_text()
    told = stage_holes(pcb)
    assert told["pads"] == ["H1.1"] and pcb.read_text().count("(clearance 0.8)") == 1
    assert unstage_holes(pcb.read_text(), told["undo"]) == (before, 1)


_HV = {"name": "HV", "clearance": 0.8, "priority": 0}
_LV = {"name": "LV", "clearance": 0.2, "priority": 1}


@pytest.mark.parametrize("settings", [
    {"classes": [_HV], "netclass_patterns": [{"netclass": "HV", "pattern": "HV.+"}]},
    {"classes": [_LV, _HV], "netclass_patterns": [{"netclass": "LV", "pattern": "*1"},
                                                  {"netclass": "HV", "pattern": "HV*"}]},
    {"classes": [_LV, _HV], "netclass_assignments": {"HV1": ["LV", "HV"]}},
    {"classes": [{"name": "HV", "priority": 0}], "default": 0.5,        # states none: Default's
     "netclass_assignments": {"HV1": ["HV"]}},
])
@pytest.mark.parametrize("net", ['(net 2 "HV1")', "(net 2 HV1)", '(net "HV1")'])
def test_a_net_that_asks_for_more_is_never_told_less(tmp_path, settings, net):
    """A pad's own clearance beats its class. Read as 0.2 mm the pad got 0.25 mm, and the
    track ran 0.275 mm from a net whose class asks 0.8 mm."""
    pcb = _board(tmp_path, more=" " + net)
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    ns, given = pro["net_settings"], dict(settings)
    ns["classes"][0]["clearance"] = given.pop("default", 0.2)
    ns["classes"].append({"name": "FINE", "clearance": 0.1, "priority": 5})
    ns["classes"] += given.pop("classes")
    ns.update(given)
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
    assert stage_holes(pcb) is None


@pytest.mark.parametrize("own", [" (clearance -0.000001)", " (clearance 0)"])
@pytest.mark.parametrize("footprint", ["", "(clearance 0.1)", "(clearance -0.000001)"])
@pytest.mark.parametrize(("net", "told"), [('(net 2 "HV1")', None), ('(net 1 "SIG")', ["H1.1"])])
def test_a_clearance_of_none_leaves_the_class_in_force(tmp_path, own, footprint, net, told):
    """Older files write -0.000001 for none (#1069). Read as a clearance it hid the class, and
    the pad of a net that asks 0.8 mm was told 0.25 mm."""
    pcb = _board(tmp_path, more=f"{own} {net}")
    pcb.write_text(pcb.read_text().replace('(footprint "t:H"', f'(footprint "t:H" {footprint}'))
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    pro["net_settings"]["classes"].append(_HV)
    pro["net_settings"]["netclass_patterns"] = [{"netclass": "HV", "pattern": "HV*"}]
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
    got = stage_holes(pcb)
    assert (got and got["pads"]) == told
    if told:
        assert own in unstage_holes(pcb.read_text(), got["undo"])[0]


def test_beside_routing_rules_a_clearance_of_none_is_no_low_one(tmp_path):
    dru = '(version 1)\n(rule "w" (constraint track_width (min 0.2mm)))\n'
    assert stage_holes(_board(tmp_path, dru=dru, size=3.2, more=" (clearance -0.000001)")) is None


@pytest.mark.parametrize("stated", [-1, 100.5, "0.4", None, True])
def test_a_hole_rule_kicad_does_not_accept_is_its_default(tmp_path, stated):
    pcb = _board(tmp_path)
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    pro["board"]["design_settings"]["rules"]["min_hole_clearance"] = stated
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
    assert stage_holes(pcb)["mm"] == 0.25


def test_a_project_with_a_byte_order_mark_is_read(tmp_path):
    pcb = _board(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_bytes(b"\xef\xbb\xbf" + pro.read_bytes())
    assert stage_holes(pcb)["pads"] == ["H1.1"]


@pytest.mark.parametrize(("inner_mm", "drill", "back", "told"), [
    (1.0, "(offset 0.3 0)", "(size 1.5 1.5)", None),              # each layer by its own offset
    (1.5, "", "(size 1.5 1.5) (offset 0.25 0)", ["H1.1"]),
    (1.0, "", "(size 1.5 1.5)", None),                            # no inner layer to hold it
])
@pytest.mark.parametrize("name", ["Inner", "In1.Cu"])
def test_a_padstack_is_read_layer_by_layer(tmp_path, name, inner_mm, drill, back, told):
    pcb = _board(tmp_path, size=1.8 if drill else 1.5, drill=f"1 {drill}", more=(
        f' (padstack (mode front_inner_back) (layer "{name}" (shape circle) (size {inner_mm}'
        f' {inner_mm})) (layer "B.Cu" (shape rect) {back}))'))
    pcb.write_text(pcb.read_text().replace("thru_hole circle", "thru_hole rect"))
    got = stage_holes(pcb)
    assert (got and got["pads"]) == told


FULL = "2ee88304-1111-4111-8111-11111111abcd"


@pytest.mark.parametrize(("state", "saved"), [
    (f'(uuid "{FULL.upper()}")', FULL), (f'(uuid "{FULL}")', FULL),
    ("(tstamp 2EE88304)", "00000000-0000-0000-0000-00002ee88304")])
def test_an_id_is_found_as_kicad_saves_it_and_its_group_keeps_it(tmp_path, state, saved):
    pcb = _board(tmp_path, more=" " + state)
    pcb.write_text(pcb.read_text().replace(
        "\t(gr_rect", f'\t(group "" (uuid "b1") (members "{saved}"))\n\t(gr_rect'))
    told = stage_holes(pcb)
    assert state in pcb.read_text()                     # not renamed: the group knows it so
    text, n = unstage_holes(pcb.read_text().replace(state, f'(uuid "{saved}")'), told["undo"])
    assert n == 1 and "(clearance" not in text


def test_a_smaller_ring_on_an_inner_layer_counts(tmp_path):
    stack = (' (padstack (mode front_inner_back) (layer "Inner" (shape circle) (size {0} {0}))'
             ' (layer "B.Cu" (shape circle) (size 5 5)))')
    for inner, told in ((3, ["H1.1"]), (4, None)):
        got = stage_holes(_board(tmp_path, size=5, more=stack.format(inner), inner=True))
        assert (got and got["pads"]) == told


def test_a_pads_own_clearance_is_only_raised_and_comes_back(tmp_path):
    pcb = _board(tmp_path, more=' (clearance 0.21) (uuid "a1")')
    told = stage_holes(pcb)
    assert "(clearance 0.25)" in _h1(pcb) and "0.21" not in _h1(pcb)
    assert "(clearance 0.21)" in unstage_holes(pcb.read_text(), told["undo"])[0]
    assert stage_holes(_board(tmp_path, more=" (clearance 0.5)")) is None


def test_a_pad_without_inner_copper_gets_it_back_for_the_route(tmp_path):
    """Trouting looks at a pad's copper layer by layer: where it has none, a track went
    straight through the drill."""
    wide = {"size": 1.8, "drill": 1.0, "more": UNUSED + ' (uuid "a1")'}
    pcb = _board(tmp_path, inner=True, **wide)
    told = stage_holes(pcb)
    assert "(remove_unused_layers no)" in _h1(pcb) and "keep_end_layers" not in _h1(pcb)
    assert UNUSED in unstage_holes(pcb.read_text(), told["undo"])[0]
    # KiCad drops the layers a zone joins the pad on when it saves the staged pad
    joined = ' (zone_layer_connections "In1.Cu")'
    pcb = _board(tmp_path, inner=True, **{**wide, "more": wide["more"] + joined})
    undo = stage_holes(pcb)["undo"]
    assert joined.strip() in unstage_holes(pcb.read_text().replace(joined, ""), undo)[0]
    assert stage_holes(_board(tmp_path, **wide)) is None        # two layers, both kept


@pytest.mark.parametrize("why", [
    {"size": 3.2},                  # a 0.1 mm ring: ring plus clearance covers the rule
    {"kind": "np_thru_hole"},       # Trouting keeps the rule there by itself
    {"clearance": 0.25},            # the class clearance is the rule already
    {"hole": 0.0},                  # the board asks nothing
    {"dru": '(version 1)\n(rule "h" (constraint hole_clearance (min 0.4mm)))\n'},
])
def test_a_board_that_does_not_need_it_is_left_as_it_was(tmp_path, why):
    pcb = _board(tmp_path, **why)
    before, own = pcb.read_text(), _dru(pcb)
    assert stage_holes(pcb) is None and pcb.read_text() == before and _dru(pcb) == own


@pytest.mark.parametrize("own", ["# mine\n" + MINE.format(0.3),
                                 "# (version 1) of my rules\n" + MINE.format(0.3)])
def test_a_board_with_routing_rules_is_given_the_rule_before_its_own(tmp_path, own):
    """A pad's own clearance would beat them. KiCad takes the last rule that matches."""
    pcb = _board(tmp_path, dru=own)
    before = pcb.read_text()
    assert stage_holes(pcb) == {"mm": 0.25, "pads": ["H1.1"], "how": "rule"}
    text = _dru(pcb)
    assert "(constraint hole_clearance (min 0.25mm))" in text and pcb.read_text() == before
    assert text.index("\n(version 1)") < text.index(RULE_NAME) < text.index('"mine"')


def test_beside_routing_rules_a_pads_own_low_clearance_counts(tmp_path):
    dru, low = '(version 1)\n(rule "w" (constraint track_width (min 0.2mm)))\n', " (clearance 0.05)"
    assert stage_holes(_board(tmp_path, dru=dru, size=3.2)) is None
    assert stage_holes(_board(tmp_path, dru=dru, size=3.2, more=low))["how"] == "rule"


def test_a_rule_that_lowers_the_clearance_makes_more_rings_thin(tmp_path):
    ring = {"size": 1.2, "drill": 1.0}
    assert stage_holes(_board(tmp_path, dru=MINE.format(0.2), **ring)) is None
    assert stage_holes(_board(tmp_path, dru=MINE.format(0.1), **ring))["how"] == "rule"


def test_the_cut_corners_of_a_pad_are_where_its_ring_is_thinnest(tmp_path):
    pcb = _board(tmp_path, size=1.5, drill=1.36)
    square = pcb.read_text().replace("circle", "rect")
    cut = square.replace("rect (at", "roundrect (at").replace(
        "(drill 1.36)", "(drill 1.36) (roundrect_rratio 0) (chamfer_ratio 0.4) "
        "(chamfer top_left top_right bottom_left bottom_right)")
    pcb.write_text(square)
    assert stage_holes(pcb) is None
    pcb.write_text(cut)
    assert stage_holes(pcb)["pads"] == ["H1.1"]


def test_the_adapter_tells_it_on_its_copy_and_takes_it_back(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    staged = _board(work, more=' (uuid "a1")')
    before = staged.read_text()
    staged.chmod(0o444)                         # copied from a read-only board
    stats = {"prepared": external._trouting_prepare(staged, work, {})}
    assert staged.read_text() != before
    external._trouting_finish(staged, stats)
    assert staged.read_text() == before
    assert stats["prepared"]["hole_rule_told"] == {
        "mm": 0.25, "pads": ["H1.1"], "how": "pad clearance", "pads_restored": 1}
    # no board came out: the report still loses the table of what to put back
    stats = {"prepared": external._trouting_prepare(staged, work, {})}
    external._trouting_finish(work / "none.kicad_pcb", stats)
    assert set(stats["prepared"]["hole_rule_told"]) == {"mm", "pads", "how"}
    # never beside a board that is not the router's own copy
    theirs = _board(tmp_path)
    assert "hole_rule_told" not in external._trouting_prepare(theirs, work, {})
    assert theirs.read_text() == _board(tmp_path).read_text()


def _trouting():
    backend = external.make_backend(next(s for s in external.BUILTIN_SPECS if s.name == "trouting"))
    ok, reason = backend.available()
    if not ok:
        pytest.skip(reason)
    return backend


@pytest.mark.parametrize("more", ["", UNUSED])
def test_trouting_routes_past_a_bare_plated_hole_inside_the_rule(tmp_path, more):
    backend = _trouting()
    from silkrein.core.drc import run_drc
    pcb, out = _board(tmp_path, more=more, inner=bool(more)), tmp_path / "out.kicad_pcb"
    res = backend.route_pcb(pcb, out, options={"tries": 1, "jobs": 1}, timeout_s=300)
    assert res.ok, res.reason
    kinds = [v["type"] for v in run_drc(out, schematic_parity=False).report["violations"]
             if v["severity"] == "error"]
    assert "hole_clearance" not in kinds, kinds
    # the user's board keeps its own pad and gains no rule
    assert _dru(out) is None and "(clearance" not in out.read_text()
    assert ("(remove_unused_layers yes)" in out.read_text()) == bool(more)
