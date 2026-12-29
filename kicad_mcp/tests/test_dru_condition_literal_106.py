"""#106 — a name with a double quote inside a ``.kicad_dru`` condition.

The condition is a double-quoted string that holds single-quoted names. Only the
backslash and the single quote were escaped, so ``P"Q`` ended the condition early and
KiCad dropped the whole rules file. ``sexpr.dru_literal`` is the one writer now, and
``sexpr.read_dru_literal`` the one reader.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from silkrein.analysis.analysis import layout_rules as lr
from silkrein.core import sexpr
from silkrein.core.authoring import diff_pair_coupling, diff_pair_impedance, own_npth_rule
from silkrein.core.board_route_rules import (
    board_keepout_allow_nets_from_dru,
    impedance_rules_from_dru,
)
from silkrein.core.dru_load import unmatched_names
from silkrein.layout.authoring import declared_net_rules, isolation_rules
from silkrein.layout.authoring.pcb.auto_net_follow import follow_in_sidecars, followed_rules
from silkrein.route.autorouter.fanout_prepass import keepout_disallowed_nets

NAMES = ['P"Q', "O'NET", "A\\B", "A\\\"B'C", '"', "/sheet/D+"]


def _pair_record(name):
    return {"netclass": name, "zdiff_ohm": 90.0, "width_mm": 0.2, "gap_mm": 0.15,
            "pairs": [[name, "OTHER"]]}


#: Every writer of a rule whose condition holds a caller's name: name -> rule blocks.
EMITTERS = {
    "impedance": lambda n: lr.impedance_width_dru_rules(
        [lr.ImpedanceWidthRule(net=n, z0_ohm=50, width_mm=0.3)]),
    "crosstalk": lambda n: lr.crosstalk_dru_rules([lr.CrosstalkRule(n, n, 0.5)]),
    "length": lambda n: lr.length_match_dru_rules([lr.LengthMatchRule("m", [n, "OTHER"], 0.1)]),
    "switcher keepout": lambda n: lr.keepout_dru_rules(
        [{"name": n, "ref": "U1", "sensitive_nets": [n]}]),
    "board keepout": lambda n: lr.board_keepout_dru_rules(
        [{"name": n, "tracks": "not_allowed", "allow_nets": [n]}]),
    "pair band": lambda n: diff_pair_coupling.pair_band_rules([_pair_record(n)]),
    "pair skew": lambda n: diff_pair_coupling.pair_skew_rules([_pair_record(n)]),
    "zdiff": lambda n: diff_pair_impedance.diff_pair_dru_rules([_pair_record(n)]),
    "own npth": lambda n: own_npth_rule.own_npth_dru_rules([n]),
    "max length": lambda n: declared_net_rules.declared_dru_rules(
        SimpleNamespace(nets=[SimpleNamespace(name=n, max_length_mm=10.0)]), []),
}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("emitter", EMITTERS)
def test_each_rule_reads_back_as_one_condition_that_holds_the_name(emitter, name):
    blocks = EMITTERS[emitter](name)
    assert blocks
    for block in blocks:
        cond = sexpr.first(sexpr.loads(block), "condition")
        assert len(cond) == 2 and isinstance(cond[1], str), cond
        assert "'" + name.replace("'", "\\'") + "'" in cond[1]


def test_the_isolation_condition_holds_the_name():
    cond = isolation_rules._pair_condition(SimpleNamespace(netclass_a='P"Q', netclass_b="B"))
    assert sexpr.loads(f'(condition "{cond}")')[1].count("'P\"Q'") == 2


@pytest.mark.parametrize("name", ["VIN", "O'NET", "A\\B", "\\'", "/sheet/D+"])
def test_a_name_without_a_double_quote_is_written_as_before(name):
    assert sexpr.dru_literal(name) == name.replace("\\", "\\\\").replace("'", "\\'")


@pytest.mark.parametrize("name", NAMES)
def test_every_reader_of_our_rules_returns_the_name(tmp_path, name):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(f"(kicad_pcb (net 1 {sexpr.quote(name)}))")
    dru = pcb.with_suffix(".kicad_dru")

    def write(*emitters):
        dru.write_text(lr.render_kicad_dru([b for e in emitters for b in EMITTERS[e](name)]))

    write("impedance")
    assert [r.net for r in impedance_rules_from_dru(dru)] == [name]
    assert unmatched_names(pcb, dru) == []
    write("board keepout")
    assert board_keepout_allow_nets_from_dru(dru) == {name: [name]}
    write("switcher keepout")
    assert keepout_disallowed_nets(pcb) == {name}
    write("zdiff", "pair band")
    assert diff_pair_impedance.diff_layers_from_dru(dru) == {name: "F.Cu"}
    recorded = diff_pair_coupling.recorded_diff_classes(pcb)
    assert recorded[name]["target_ohm"] == 90.0 and recorded[name]["gap_mm"] == 0.15
    write("own npth")
    text = dru.read_text()
    assert own_npth_rule.own_npth_blocks(text) == EMITTERS["own npth"](name)
    assert own_npth_rule.own_npth_blocks(text, but=[name]) == []


def test_a_followed_net_with_a_quote_is_renamed_in_the_rule():
    rules = followed_rules(EMITTERS["impedance"]('A/P"Q'),
                           [{"spec_net": 'A/P"Q', "board_net": 'A{slash}P"Q'}])
    assert sexpr.first(sexpr.loads(rules[0]), "condition")[1] == "A.NetName == 'A{slash}P\"Q'"


@pytest.mark.parametrize("new", ['Net-(J1-1"A)', "Net-(J1-A')", 'Net-(J1-\\"é)'])
def test_a_plain_net_followed_to_a_name_with_a_quote_is_escaped_in_both_sidecars(tmp_path, new):
    """KiCad's own name for a net holds the pin's name, so the new name can hold a
    quote the old one did not."""
    old = "Net-(J1-Pad1)"
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({"assignments": {old: ["PWR"]}}))
    pcb.with_suffix(".kicad_dru").write_text(EMITTERS["impedance"](old)[0])
    follow_in_sidecars(pcb, [{"spec_net": old, "board_net": new}])
    assert json.loads(pcb.with_suffix(".kicad_pro").read_text(encoding="utf-8")) == {
        "assignments": {new: ["PWR"]}}
    # the rule keeps its title; its condition is the one a build writes for ``new``
    assert impedance_rules_from_dru(pcb.with_suffix(".kicad_dru"))[0].net == new
    rule = sexpr.loads(pcb.with_suffix(".kicad_dru").read_text(encoding="utf-8"))
    assert sexpr.first(rule, "condition") == sexpr.first(
        sexpr.loads(EMITTERS["impedance"](new)[0]), "condition")


# --- KiCad's own reading ------------------------------------------------------

_NEEDS_KICAD = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                  reason="kicad-cli not installed")


def _drc(tmp_path, body: str, rules: list[str]) -> list[dict]:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (25 "Edge.Cuts" user))\n'
        f'(net 0 "")\n{body}\n(gr_rect (start 0 0) (end 60 60) (stroke (width 0.1)'
        ' (type solid)) (fill no) (layer "Edge.Cuts")))\n')
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(
        {"board": {"design_settings": {"rules": {"min_hole_clearance": 0.25}}}}))
    pcb.with_suffix(".kicad_dru").write_text(lr.render_kicad_dru(rules))
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], check=True, capture_output=True)
    return json.loads(out.read_text())["violations"]


def _track(net: int, y: float) -> str:
    return (f'(segment (start 10 {y}) (end 30 {y}) (width 0.2) (layer "F.Cu") (net {net}))')


@_NEEDS_KICAD
@pytest.mark.parametrize("name", ['P"Q', "O'NET", "A\\B", "A\\\"B'C"])
def test_kicad_applies_a_net_rule_to_the_named_net_only(tmp_path, name):
    body = "\n".join([f"(net 1 {sexpr.quote(name)})", '(net 2 "OTHER")',
                      _track(1, 10), _track(2, 20)])
    found = [v for v in _drc(tmp_path, body, EMITTERS["impedance"](name))
             if v["type"] == "track_width"]
    assert [f"[{name}]" in i["description"] for v in found for i in v["items"]] == [True]


@_NEEDS_KICAD
def test_kicad_applies_an_area_rule_with_a_quoted_area_and_net(tmp_path):
    """The allowed net may cross the area, the other one may not: both the
    ``insideArea`` argument and the excused net are read as written."""
    net, area = 'P"Q', 'K"O'
    body = "\n".join([
        f"(net 1 {sexpr.quote(net)})", '(net 2 "OTHER")', _track(1, 10), _track(2, 20),
        (f'(zone (net 0) (net_name "") (layer "F.Cu") (name {sexpr.quote(area)}) (hatch edge 0.5)'
        ' (keepout (tracks allowed) (vias allowed) (pads allowed) (copperpour allowed)'
        ' (footprints allowed)) (polygon (pts (xy 15 5) (xy 25 5) (xy 25 25) (xy 15 25))))')])
    rules = lr.board_keepout_dru_rules(
        [{"name": area, "tracks": "not_allowed", "allow_nets": [net]}])
    found = [v for v in _drc(tmp_path, body, rules) if v["type"] == "items_not_allowed"]
    nets = {n for v in found for i in v["items"] for n in (net, "OTHER")
            if f"[{n}]" in i["description"]}
    assert nets == {"OTHER"}


@_NEEDS_KICAD
def test_kicad_applies_the_peg_rule_of_a_quoted_reference(tmp_path):
    ref = 'J"1'
    body = (f'(footprint "x:y" (layer "F.Cu") (at 20 20)'
            f' (property "Reference" {sexpr.quote(ref)} (at 0 0) (layer "F.SilkS"))'
            ' (pad "" np_thru_hole circle (at 0 0) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask"))'
            ' (pad "1" smd rect (at 1.2 0) (size 1 1) (layers "F.Cu")))')

    def pegs(rules):
        return [v for v in _drc(tmp_path, body, rules) if v["type"] == "hole_clearance"]

    assert own_npth_rule.own_npth_refs(body) == [ref]
    if not pegs([]):
        pytest.skip("this KiCad release does not check a pad against its own peg")
    assert pegs(own_npth_rule.own_npth_dru_rules([ref])) == []
