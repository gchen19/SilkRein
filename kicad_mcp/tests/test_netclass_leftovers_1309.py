"""#1309: a net of two classes gets each figure from the class KiCad takes it from, every reader
asks the one matcher, and a net name written as a pattern holds that net alone.

The ``kicad`` tests ask kicad-cli; what they measure is the docstring of ``netclass_patterns``.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.analysis.analysis.layout_rules import apply_layout_rules_to_pro
from silkrein.analysis.analysis.layout_rules_derive import LayoutRulesPatch, NetClassAssignment
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.core.netclass_patterns import (
    NetClasses,
    exact_patterns,
    holds_net,
    named_net,
    pattern_for,
    spelled_exactly,
)
from silkrein.fab.authoring.impedance_coupon import declared_impedance_classes
from silkrein.layout.authoring.isolation_rules import (
    isolation_netclass_patch,
    verify_isolation_emitted,
)
from silkrein.layout.authoring.pcb import net_rename_rules as nrr
from silkrein.layout.authoring.pcb.auto_net_follow import follow_in_sidecars
from silkrein.route.autorouter.derived_rules import class_clearance_of
from silkrein.route.autorouter.guide_rules import guide_rules
from silkrein.route.autorouter.isolation_dsn import isolation_rules_from_project
from silkrein.route.autorouter.route_verdict import narrow_class_tracks
from silkrein.route.explain_errors import board_rules, class_values, classes_of
from silkrein.route.intent import intent_from_dict
from silkrein.route.intent_kicad_pro import compile_intent_kicad_pro

from tests.test_net_constraints_702 import _spec
from tests.test_netclass_readers_1266 import READERS, _class

kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
DEFAULT = _class("Default", 0.15)


def _pro(pcb: Path, settings: dict) -> Path:
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(json.dumps({"meta": {"filename": pro.name, "version": 3},
                               "net_settings": {"meta": {"version": 4}, **settings}}))
    return pro


def _rows(*rows: tuple[str, str]) -> list[dict]:
    return [{"pattern": p, "netclass": c} for p, c in rows]


def _board(folder: Path, nets: list[str], settings: dict) -> Path:
    """A 0.2 mm track per net, 0.1 mm of air between them, and a pad on each."""
    table = "".join(f'\n  (net {k} "{n}")' for k, n in enumerate(nets, 1))
    tracks = "".join(
        f'\n  (segment (start 10 {10 + 0.3 * k:.1f}) (end 30 {10 + 0.3 * k:.1f}) (width 0.2) '
        f'(layer "B.Cu") (net {k}))' for k in range(1, len(nets) + 1))
    pads = "".join(f'(pad "{k}" smd rect (at 0 {3 * k}) (size 1 1) (layers "F.Cu") (net {k} "{n}"))'
                   for k, n in enumerate(nets, 1))
    pcb = folder / "b.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4") '
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) (setup) (net 0 "")'
        f'{table}(footprint "t:t" (layer "F.Cu") (at 50 10) (property "Reference" "J1" (at 0 0)'
        f' (layer "F.Fab")){pads}){tracks}\n)')
    _pro(pcb, settings)
    return pcb


def _violations(pcb: Path) -> list[dict]:
    out = pcb.parent / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(out), str(pcb)],
                   capture_output=True, check=False)
    return json.loads(out.read_text())["violations"]


def _kicad_holds(pcb: Path, netclass: str) -> set[str]:
    """The nets KiCad has in ``netclass``, by a rule no track of it meets."""
    pcb.with_suffix(".kicad_dru").write_text(
        f"(version 1)\n(rule m (condition \"A.hasNetclass('{netclass}')\")"
        " (constraint track_width (min 50mm)))\n")
    names = dict(re.findall(r'\(net (\d+) "([^"]*)"\)', pcb.read_text().split("(footprint")[0]))
    at = {round(float(y), 1): names[k] for y, k in
          re.findall(r"\(segment \(start 10 ([\d.]+)\).*?\(net (\d+)\)", pcb.read_text())}
    return {at[round(i["pos"]["y"], 1)] for v in _violations(pcb) if v["type"] == "track_width"
            for i in v["items"]}


# --- which class wins ------------------------------------------------------------------

def _two(pa: int | None, pb: int | None, *, first: str = "B", assigned=None, a: float | None = 0.3
         ) -> dict:
    """``N`` in the classes ``A`` (``a``) and ``B`` (0.4), ``first`` named first."""
    classes = [DEFAULT]
    for name, clearance, priority in (("B", 0.4, pb), ("A", a, pa)):
        row = _class(name, clearance)
        row = {k: v for k, v in row.items() if v is not None}
        row.pop("priority")
        classes.append(row if priority is None else {**row, "priority": priority})
    names = [c for c in (first, "A", "B") if c not in (assigned or ())]
    return {"classes": classes, "netclass_patterns": _rows(*((("N", c)) for c in
                                                            dict.fromkeys(names))),
            "netclass_assignments": {"N": assigned} if assigned else None}


TWO = {
    "the lower number, named last": (_two(0, 1, first="B"), 0.3),
    "the lower number, named first": (_two(1, 0, first="B"), 0.4),
    "the name on a tie": (_two(5, 5, first="B"), 0.3),
    "no number is the lowest": (_two(0, None, first="A"), 0.4),
    "an assignment wins nothing by itself": (_two(1, 0, assigned=["A"]), 0.4),
    "the order in an assignment does not count": (_two(0, 1, assigned=["B", "A"]), 0.3),
    "a figure the first class leaves out": (_two(0, 1, a=None), 0.4),
}
two = pytest.mark.parametrize(("settings", "clearance"), TWO.values(), ids=TWO)


@two
def test_a_net_of_two_classes_has_the_clearance_of_the_first_to_state_one(settings, clearance):
    assert NetClasses(settings).value("N", "clearance") == clearance
    assert class_clearance_of({"net_settings": settings})("N") == clearance


@kicad
@two
def test_kicad_takes_the_same_clearance(settings, clearance, tmp_path):
    (said,) = [v["description"] for v in _violations(_board(tmp_path, ["N", "X"], settings))
               if v["type"] == "clearance"]
    assert f"clearance {clearance:.4f} mm" in said


@pytest.mark.parametrize("reader", READERS, ids=lambda f: f.__name__.strip("_"))
@pytest.mark.parametrize("how", ["priority", "assigned"])
def test_every_reader_takes_the_class_kicad_takes(reader, how, tmp_path):
    """``Early`` is the first in the file, ``RF_Mine`` the one that wins; and an assignment
    counts like a pattern. (A class of pairs, as one reader looks for.)"""
    mine = _class("RF_Mine", 0.7, diff_pair_width=0.2, diff_pair_gap=0.2)
    early = {**mine, "name": "Early", "clearance": 0.9, "priority": 3}
    settings = {"classes": [DEFAULT, early, mine],
                "netclass_patterns": _rows(("N", "Early"), ("X", "Early"))}
    if how == "priority":
        settings["netclass_patterns"] += _rows(("N", "RF_Mine"))
    else:
        settings["netclass_assignments"] = {"N": ["RF_Mine"]}
    pcb = _board(tmp_path, ["N", "X"], settings)
    if reader.__name__ == "_coupon":                     # lists one entry per class
        got = {c.name: c.nets_on_board for c in declared_impedance_classes(pcb)["classes"]}
        assert got == {"Early": ["X"], "RF_Mine": ["N"]}
        return
    assert reader(pcb, ["N", "X"]) == {"N"}


def test_a_coupon_class_that_only_assignments_fill_is_declared(tmp_path):
    settings = {"classes": [DEFAULT, _class("Z50_RF", 0.2), _class("Pair", 0.2, diff_pair_gap=0.2)],
                "netclass_assignments": {"RF": ["Z50_RF"], "DP": "Pair", "DM": ["Pair"]}}
    got = declared_impedance_classes(_board(tmp_path, ["RF", "DP", "DM", "X"], settings))
    assert [(c.name, c.kind, c.nets_on_board, c.layer, c.target_ohm) for c in got["classes"]] == [
        ("Z50_RF", "single", ["RF"], "B.Cu", 50.0),
        ("Pair", "differential", ["DP", "DM"], "B.Cu", None)]


# --- the readers that had a matcher of their own ------------------------------------------

@pytest.mark.parametrize(("pattern", "held"), [
    ("(DP|DM)", {"DP", "DM"}), ("USB{DP DM}", {"DP", "DM"}), ("D[0..1]", {"D0", "D1"}),
    ("[!D]0", {"D0"}), ("D[PM]", {"DP", "DM"}), ("d*", set())])
def test_the_routing_readers_ask_the_shared_matcher(pattern, held, tmp_path):
    nets = ["DP", "DM", "D0", "D1", "X0"]
    wide = {**_class("Wide", 0.5), "track_width": 0.6}
    pcb = _board(tmp_path, nets, {"classes": [DEFAULT, wide],
                                  "netclass_patterns": _rows((pattern, "Wide"))})
    assert {r["net"] for r in narrow_class_tracks(pcb, pcb)} == held
    assert {n for n in nets if guide_rules(pcb, [n]).track_mm == 0.6} == held
    rules = board_rules(pcb)
    assert {n for n in nets if classes_of(n, rules) == ["Wide", "Default"]} == held


def test_a_guide_and_a_verdict_take_each_figure_from_its_own_class(tmp_path):
    settings = {"classes": [DEFAULT, {"name": "Gap", "clearance": 0.4, "priority": 0},
                            {**_class("Wide", 0.5), "track_width": 0.6}],
                "netclass_patterns": _rows(("N", "Wide"), ("N", "Gap"))}
    pcb = _board(tmp_path, ["N", "X"], settings)
    got = guide_rules(pcb, ["N"])
    assert (got.track_mm, got.clearance_mm) == (0.6, 0.4)
    (cls,) = guide_rules(pcb, ["N"], track_mm=0.7).net_classes
    assert (cls.name, cls.track_width_mm, cls.clearance_mm) == ("routeGuide_Gap_Wide", 0.7, 0.4)
    (rec,) = narrow_class_tracks(pcb, pcb)
    assert (rec["net"], rec["netclass"], rec["floor"]) == ("N", "Wide", 0.6)
    rules = board_rules(pcb)
    assert class_values(classes_of("N", rules), rules)["clearance"] == 0.4


# --- a net name as a pattern -------------------------------------------------------------

# a name, and another net it holds when it is the pattern
GREEDY = [("VBAT+", "VBAT"), ("USB_D+", "USB_DD"), ("A{slash}B", "C{slash}D"), ("N|X", "NET"),
          ("V1.8", "V1_8"), ("D[0]", "D0"), ("R?", "RX"), ("IN$", "IN")]
greedy = pytest.mark.parametrize(("net", "other"), GREEDY, ids=[n for n, _ in GREEDY])


@greedy
def test_a_name_that_holds_another_net_is_spelled_so_that_it_does_not(net, other):
    assert holds_net(net, net) and holds_net(net, other)
    exact = pattern_for(net, {net, other, "Z"})
    assert exact != net and named_net(exact) == net
    assert holds_net(exact, net) and not holds_net(exact, other)
    assert pattern_for(net, {net, "Z"}) == net           # nothing to keep out: as it is


@kicad
@greedy
def test_kicad_holds_the_one_net(net, other, tmp_path):
    mine = {"classes": [DEFAULT, _class("Mine", 0.2)], "netclass_patterns": _rows((net, "Mine"))}
    pcb = _board(tmp_path, [net, other, "Z"], mine)
    assert _kicad_holds(pcb, "Mine") == {net, other}
    _pro(pcb, exact_patterns(mine, [net, other, "Z"]))
    assert _kicad_holds(pcb, "Mine") == {net}


@pytest.mark.parametrize("net", [
    "+3V3", "N$1$X", "a\\b", "~{RST}", "x^y", "A{backslash}B", "-", "é"])
def test_the_exact_spelling_can_be_read_back(net):
    assert named_net(spelled_exactly(net)) == net and holds_net(spelled_exactly(net), net)


def test_a_pattern_somebody_wrote_is_no_net_name():
    for pattern in (r"V\d+", "VBAT+", "D[0..7]", r"(A|B)\.C", r"\x24\{"):
        assert named_net(pattern) == pattern
    settings = {"netclass_patterns": _rows(("V.*", "A"), ("VBAT", "B"))}
    assert exact_patterns(settings, ["VBAT", "VBUS"]) is settings
    assert exact_patterns(None, ["A"]) is None


def test_a_net_with_a_slash_is_in_the_class_of_its_own_pattern():
    """``{slash}`` is a group for KiCad: a net nothing else holds joins the class of any."""
    settings = {"classes": [_class("A", 0.3), _class("B", 0.4)],
                "netclass_patterns": _rows(("X{slash}Y", "A"), ("Q.*", "B"))}
    of = NetClasses(settings)
    assert [of.names(n)[0] for n in ("X{slash}Y", "P{slash}R", "Q{slash}R", "X")] == [
        "A", "A", "B", "Default"]


def _patterns(pcb: Path) -> dict[str, str]:
    settings = json.loads(pcb.with_suffix(".kicad_pro").read_text())["net_settings"]
    return {p["pattern"]: p["netclass"] for p in settings["netclass_patterns"]}


@kicad
@pytest.mark.parametrize("board", [True, False], ids=["with_board", "no_board"])
def test_a_build_gives_the_class_to_the_net_that_names_it(board, tmp_path):
    spec = _spec({"SENSE+": {"net_class": "Kelvin"}, "SENSE": {}, "OTHER": {}},
                 **({} if board else {"board": None}))
    spec["nets"][0]["current_a"] = 0.1                       # net classes without a board too
    build_project(spec, tmp_path, project_name="p", schematic=False, place_board=False)
    pcb = tmp_path / "p.kicad_pcb"
    assert _patterns(pcb) == {r"SENSE\+": "Kelvin"}


def test_isolation_finds_its_nets_under_the_exact_spelling(tmp_path):
    nets = {"HV+": "ISO_hv", "LV": "ISO_lv"}
    ruleset = SimpleNamespace(rules=[], netclasses={"hv": "ISO_hv", "lv": "ISO_lv"},
                              net_netclass=nets, rule_names=[], domains=[], pairs=[])
    settings, _ = isolation_netclass_patch(None, ruleset)
    pro = _pro(tmp_path / "b.kicad_pcb", exact_patterns(settings, ["HV+", "HV", "LV"]))
    assert r"HV\+" in _patterns(pro)
    assert verify_isolation_emitted(ruleset, dru_path=None, pro_path=pro)["verified"]
    pro.with_suffix(".kicad_dru").write_text(
        "(version 1)\n(rule \"iso_clearance_hv_lv\"\n\t(condition \"A.NetClass == 'ISO_hv' && "
        "B.NetClass == 'ISO_lv'\")\n\t(constraint clearance (min 3mm)))\n")
    got = isolation_rules_from_project(tmp_path / "b.kicad_pcb")
    assert [(r.nets_a, r.nets_b) for r in got] == [(("HV+",), ("LV",))]


def test_a_renamed_net_takes_its_class_along_either_way(tmp_path):
    settings = {"classes": [DEFAULT, _class("Mine", 0.2)],
                "netclass_patterns": _rows((r"V\+", "Mine"))}
    text = _pro(tmp_path / "b.kicad_pcb", settings).read_text()
    plain, done = nrr.carried(".kicad_pro", text, {"V+": "VIN"})
    assert done == {"V+"} and '"VIN"' in plain
    pcb = _board(tmp_path, ["V+", "VBAT"], settings)
    nrr.carry_beside(pcb, {"V+": "VBAT+"})
    assert _patterns(pcb) == {r"VBAT\+": "Mine"}


def test_a_followed_name_with_a_slash_holds_no_other(tmp_path):
    pcb = _board(tmp_path, ["Net-(U1-A{slash}B)", "Net-(U1-C{slash}D)"],
                 {"netclass_patterns": _rows(("Net-(U1-Pad3)", "Mine"))})
    followed = [{"spec_net": "Net-(U1-Pad3)", "board_net": "Net-(U1-A{slash}B)"}]
    assert follow_in_sidecars(pcb, followed) == ["b.kicad_pro"]
    (pattern,) = _patterns(pcb)
    assert named_net(pattern) == "Net-(U1-A{slash}B)"
    assert not holds_net(pattern, "Net-(U1-C{slash}D)")
    back = [{"spec_net": "Net-(U1-A{slash}B)", "board_net": "Net-(J1-Pin_3)"}]
    follow_in_sidecars(pcb, back)
    assert _patterns(pcb) == {"Net-(J1-Pin_3)": "Mine"}


def test_layout_rules_and_an_intent_are_written_the_same_way(tmp_path):
    pcb = _board(tmp_path, ["VBAT+", "VBAT"], {"classes": [DEFAULT]})
    patch = LayoutRulesPatch([], [NetClassAssignment("VBAT+", "Power", "")])
    apply_layout_rules_to_pro(pcb.with_suffix(".kicad_pro"), patch)
    assert _patterns(pcb) == {r"VBAT\+": "Power"}
    pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    intent = intent_from_dict({"net_classes": [
        {"name": "mine", "nets": ["VBAT+"], "track_width_mm": 1.0}]})
    got, _ = compile_intent_kicad_pro(intent, pro, board_nets=["VBAT+", "VBAT"])
    assert got.pro["net_settings"]["netclass_patterns"] == _rows((r"VBAT\+", "mine"))
    assert got.applied["replaced_patterns"] == _rows((r"VBAT\+", "Power"))
