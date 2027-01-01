"""#1305 — which chip an undeclared bypass capacitor is for is worked out once, by the rule the
schematic draws it by, and the sheet, the blocks and the board read that one answer."""
from __future__ import annotations

import copy
import json
import re

import pytest
from silkrein.authoring.authoring.decoupling import decoupling, paired, pairs_used
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.authoring.sheets import compose
from silkrein.layout.authoring.pcb.board_emit import far_warnings
from silkrein.layout.authoring.pcb.board_placer import _infer_decouples, place_board
from silkrein.layout.authoring.pcb.default_placer import place_default
from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
from silkrein.layout.authoring.pcb.floorplan.intents import Netlist, capacitor_links
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.block_sheets import project
from silkrein.schematic.authoring.rule_layout.pairing import drawn_pairs
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.serves import KEY, share
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.sch.rule_bridge import layout_spec
from silkrein.server.tools import placement_plan

from tests.test_decouples_supply_pin_1011 import SPEC, WANT


def _bare(spec=SPEC, keep=()):
    spec = copy.deepcopy(spec)
    for part in spec["parts"]:
        if part["ref"] not in keep:
            part.pop("decouples", None)
    return spec


def _shared(spec):
    """What a drawing of ``spec`` takes for the part each capacitor serves."""
    reading = Reading(spec)
    return share(Drawing(copy.deepcopy(reading.spec), kinds=reading.kinds), reading.source, reading)


def test_the_pairing_is_the_one_the_schematic_draws():
    """The 1 uF is for the regulator and the 100 nF for the op-amp, as on the sheet; the board's
    own rule had them the other way round."""
    circuit = parse_spec(_bare())
    assert _infer_decouples(circuit.parts, circuit.nets, None)["C7"] == "U1.3"
    assert decoupling(_bare()) == WANT
    assert drawn_pairs(_bare()) == {c: t.partition(".")[0] for c, t in WANT.items()}


def test_what_the_spec_declares_comes_first():
    """And the rest is dealt to the chips that are left."""
    spec = _bare()
    next(p for p in spec["parts"] if p["ref"] == "C2")["decouples"] = "U3.5"
    got = decoupling(spec)
    assert got["C2"] == "U3.5" and got["C7"] == "U1.3"


@pytest.mark.parametrize("place", [place_board, lambda c: place_default(c)[1]],
                         ids=["cascade", "default"])
def test_the_placers_follow_it_and_say_so(place):
    spec, said = paired(_bare())
    assert said == []
    report = place(parse_spec(spec)).report
    assert report["decouples_inferred"] == WANT
    assert report["decouples_drawn"] == sorted(WANT)
    assert {c: r["to"] for c, r in report["decoupler_distances"].items()} == WANT
    warned = [w for w in far_warnings(report) if w.startswith("decouples_guessed: +5V")]
    assert len(warned) == 1 and "the schematic draws them" in warned[0]
    assert '"decouples": "U3.5" on C7' in warned[0] and '"decouples": "U1.3" on C2' in warned[0]


def test_the_floorplan_goes_by_the_sheet_and_not_by_its_own_choice():
    """Its own rule gives C7 to the op-amp; where the sheet says otherwise the sheet counts."""
    spec = _bare()
    spec[KEY] = {"C2": "U3.5", "C7": "U1.3", "C4": "U2.4"}
    circuit = parse_spec(spec)
    netlist = Netlist(problem_from_circuit(circuit))
    found = {ln.a[0]: f"{ln.b[0]}.{netlist.pad(ln.b).num}"
             for ln in capacitor_links(netlist, {}) if ln.kind == "decoupling"}
    assert (found["C2"], found["C7"], found["C3"]) == ("U3.5", "U1.3", "U1.2")
    assert found["C4"].startswith("U2.")


def test_the_sheet_reads_the_same_answer():
    """Not one of its own: a pair that the rule would not choose shows that it is read."""
    spec = _bare()
    assert _shared(spec) == {"C2": "U1", "C3": "U1", "C4": "U2", "C7": "U3"}
    spec[KEY] = {"C2": "U3.5", "C7": "U1.3", "C3": "U99.1"}
    assert _shared(spec) == {"C2": "U3", "C7": "U1"}


def test_a_block_deals_its_capacitors_to_its_own_chips():
    """As it does when ``compose_sheets`` draws it alone."""
    spec = _bare()
    spec["clusters"] = [
        {"name": "amp", "parts": ["U3", "C2", "R3", "R4"]},
        {"name": "supply", "parts": ["U1", "U2", "C3", "C4", "C7"]}]
    got = decoupling(spec)
    assert got["C2"] == "U3.5" and got["C7"] == "U1.3"


def test_compose_sheets_hands_every_block_the_pairs_of_the_board(tmp_path, monkeypatch):
    """Those of ``spec_as_drawn``, the spec the board is built from. Each block reads its own."""
    spec = _bare()
    spec["clusters"] = [
        {"name": "amp", "parts": ["U3", "C2", "R3", "R4"]},
        {"name": "supply", "parts": ["U1", "U2", "C3", "C4", "C7"]}]
    (tmp_path / "s.json").write_text(json.dumps(spec))
    given = {}

    def stop(sheets, division, *_a, **_kw):
        given.update(spec=sheets, division=division)
        raise InterruptedError

    monkeypatch.setattr(compose, "compose_pages", stop)
    with pytest.raises(InterruptedError):
        compose.compose_sheets(tmp_path / "s.json", tmp_path / "out", "s")
    want = decoupling(compose.divided_spec(spec, given["division"]))
    assert given["spec"][KEY] == want == decoupling(spec)
    divided = project._divided(given["spec"], given["division"])
    work = project._Work(divided, given["division"], project.Options())
    read = {c: r for job in work.jobs for c, r in _shared(layout_spec(job.spec)).items()}
    assert read == {c: t.partition(".")[0] for c, t in want.items()}
    sign = work.jobs[0].sign
    other = {**divided, KEY: {}}
    assert project._Work(other, given["division"], project.Options()).jobs[0].sign != sign


def test_a_capacitor_whose_block_has_no_chip_on_its_rail_is_dealt_with_the_rest():
    spec = _bare()
    spec["clusters"] = [
        {"name": "chips", "parts": ["U1", "U2", "U3", "C3", "C4", "R3", "R4"]},
        {"name": "capacitors", "parts": ["C2", "C7"]}]
    assert decoupling(spec) == WANT


def test_the_rest_go_to_the_chips_that_have_none():
    """Too few capacitors for the chips of a rail: the sheet names no chip for the one that is
    left, and the placer does not give it to one that has its own."""
    spec = _bare()
    spec["parts"].append({**next(p for p in spec["parts"] if p["ref"] == "U3"), "ref": "U4"})
    spec["nets"][0]["nodes"].append(["U4", "5"])
    spec["nets"][2]["nodes"].append(["U4", "2"])
    next(p for p in spec["parts"] if p["ref"] == "C2")["purpose"] = "input of U1"
    spec = paired(spec)[0]
    assert spec[KEY]["C2"] == "U1.3" and "C7" not in spec[KEY]
    circuit = parse_spec(spec)
    got = _infer_decouples(circuit.parts, circuit.nets, None, circuit.decoupling)
    assert got["C2"] == "U1.3" and got["C7"] == "U3.5"


def test_a_spec_that_declares_every_capacitor_is_left_as_it_is():
    assert paired(SPEC)[0] is SPEC
    assert paired("a path") == ("a path", [])


def test_a_spec_the_rule_cannot_read_is_said():
    spec = _bare()
    spec["clusters"] = [{"name": "no parts"}]
    got, said = paired({**spec, KEY: {"C7": "U1.3"}})
    assert KEY not in got
    assert len(said) == 1 and said[0].startswith("decoupling_not_read") and "KeyError" in said[0]


@pytest.mark.parametrize("options", [None, {"schematic": False}], ids=["board", "project"])
def test_a_plan_says_it_too(tmp_path, options):
    """In what the tool returns and in the file it writes (#1345)."""
    spec = _bare()
    spec["parts"][-1]["symbol"] = "Nowhere:Nothing"
    plan = placement_plan.plan_placement(spec, str(tmp_path / "b.kicad_pcb"),
                                         build_project_options=options)
    wrote = json.loads((tmp_path / "b.placement.json").read_text())
    for said in (plan["build_warnings"], wrote["build_warnings"]):
        assert sum(w.startswith("decoupling_not_read") for w in said) == 1
    good = placement_plan.plan_placement(_bare(), str(tmp_path / "b.kicad_pcb"),
                                         build_project_options=options)
    assert not any("decoupling_not_read" in w for w in good["build_warnings"])


def test_a_pair_the_board_did_not_follow_is_said():
    """A layout recipe seats its own companions, so the placer infers nothing beside one."""
    circuit = parse_spec(paired(_bare())[0])
    assert pairs_used(circuit, None)["C7"] == {"decouples": "U3.5", "from": "schematic"}
    assert pairs_used(circuit, {"decouples_inferred": {"C7": "U3.5"}})["C7"] == {
        "decouples": "U3.5", "from": "schematic"}
    assert pairs_used(circuit, {"decouples_inferred": {}})["C7"] == {
        "decouples": "U3.5", "from": "schematic", "board_used": None}


def _poses(board):
    """Where each part stands. The file itself also has the ``decouples`` as a property."""
    return re.findall(
        r'^\t\(footprint "([^"]+)".*?^\t\t\(at ([^)]*)\)', board.read_text(),
        re.MULTILINE | re.DOTALL)


def test_the_build_reports_lines_to_copy(tmp_path):
    """Written into the spec as they are, they give the same board without the guess."""
    how = {"project_name": "a", "schematic": False, "place_board": True}
    got = build_project(_bare(), tmp_path / "a", **how)
    assert got["decoupling"] == {c: {"decouples": t, "from": "schematic"} for c, t in WANT.items()}
    assert any("decouples_guessed" in w for w in got["warnings"])
    spec = _bare()
    for part in spec["parts"]:
        if part["ref"] in got["decoupling"]:
            part["decouples"] = got["decoupling"][part["ref"]]["decouples"]
    again = build_project(spec, tmp_path / "b", **how)
    assert "decoupling" not in again
    assert not any("decouples_guessed" in w for w in again["warnings"])
    first, second = (_poses(tmp_path / d / "a.kicad_pcb") for d in "ab")
    assert len(first) == len(spec["parts"]) and first == second
