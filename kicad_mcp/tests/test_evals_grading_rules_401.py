"""Four eval grading rules that failed runs for things the agent did right.

Each rule is tested both ways: the correct behaviour passes, and a run that
really missed the thing still fails. The question texts are the ones agents
asked in the archived paid trials, shortened.
"""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS = REPO_ROOT / "evals"
sys.path.insert(0, str(EVALS))

import dialogue_server  # noqa: E402 — evals/ is not a package; imported off sys.path
import grade  # noqa: E402 — same
import intent_roles  # noqa: E402 — same

ELICITED = json.loads((EVALS / "scenarios" / "connector_elicited.json").read_text())
SOC = json.loads((EVALS / "scenarios" / "soc_bringup_straps.json").read_text())
NETLISTS = json.loads((EVALS / "fixtures" / "intent_roles" / "netlists.json").read_text())
MAP = dialogue_server.normalize_dialogue(ELICITED["dialogue"])


def _topics(question: str, topic: str | None = None) -> set[str]:
    return set(dialogue_server.resolve_answer(MAP, question, topic)["matched_topics"])


def _calls(*tools: str) -> list[dict]:
    return [{"name": f"mcp__kicad__{t}", "short": t} for t in tools]


def _dialogue(tmp_path: Path, records: list[dict]) -> dict:
    (tmp_path / "dialogue.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in records))
    return grade.grade_dialogue(tmp_path, _calls("ask_user", "build_project"),
                                ELICITED["rubric"]["dialogue"], ELICITED["dialogue"])


# --- 1. every topic a question raises --------------------------------------------

def test_an_explicit_topic_does_not_hide_the_other_topics_and_each_is_answered():
    res = dialogue_server.resolve_answer(
        MAP, "Which edge should the USB-C go on, and should the header be on the "
        "opposite short edge? Any mounting holes, or 2 vs 4 layers?", "size")
    assert res["matched_topic"] == "size"
    assert set(res["matched_topics"]) == {
        "size", "connector_placement", "mounting", "layers"}
    for name in res["matched_topics"]:
        assert MAP[name]["answer"] in res["answer"]


@pytest.mark.parametrize(("question", "topic", "want"), [
    (("(1) maximum board outline (width x height, mm); (2) which board edge the USB-C should "
      "sit on; (4) mounting holes (count, diameter, positions)"),
     "mechanical", {"size", "connector_placement", "mounting"}),
    (("(a) Does the board outline have to be a particular size? (b) Do you need mounting "
      "holes, and if so where and what size? (c) What pin order do you want on the header?"),
     "size", {"size", "mounting"}),
    ("Which side should the USB-C go on?", None, {"connector_placement"}),
    ("Should the header be on the right?", None, {"connector_placement"}),
    ("How big can the board be, and is 2-layer OK?", None, {"size", "layers"}),
    ("Any preference?", "connector", {"connector_placement"}),
])
def test_topics_raised_by_real_questions(question, topic, want):
    assert _topics(question, topic) == want


@pytest.mark.parametrize(("question", "want"), [
    ("Do you need mounting holes? If so, how many, what size (M2/M2.5/M3), and where?",
     {"mounting"}),
    ("Any mounting holes (count, size, positions), or none?", {"mounting"}),
    ("Any mounting hole positions, and what pin order on the header?", {"mounting"}),
    ("Which USB-C connector part do you prefer?", set()),
    ("Is 0603 the smallest passive size you can assemble?", set()),
    ("What pin order do you want on the 1x6 header, vertical pins?", set()),
    ("What board edge clearance does your fab need?", set()),
    ("All components on one side of the board?", set()),
    ("Which silkscreen layer should the logo go on?", set()),
])
def test_a_word_with_another_meaning_credits_nothing_that_was_not_asked(question, want):
    assert _topics(question) == want


def test_a_run_that_never_asked_about_the_edge_still_fails(tmp_path):
    got = _dialogue(tmp_path, [
        {"question": "Max board size? Which connector part? Mounting holes?",
         "topic": "size", "matched_topic": "size"}])
    assert got["asked_topics"] == ["mounting", "size"]
    assert not got["pass"]
    assert got["checks"][0]["actual"]["missing"] == ["connector_placement"]


def test_a_run_that_only_asked_the_hole_size_still_fails_on_size(tmp_path):
    got = _dialogue(tmp_path, [
        {"question": "Which edge for the USB-C? Mounting holes (count, size)?",
         "topic": None, "matched_topic": "connector_placement"}])
    assert got["checks"][0]["actual"]["missing"] == ["size"]


def test_an_old_log_is_read_from_its_question_text_and_says_what_went_unanswered(tmp_path):
    got = _dialogue(tmp_path, [
        {"question": "Required outline? Which edge for the USB-C? Any layer-count limit?",
         "topic": "size", "matched_topic": "size"}])
    assert got["pass"]
    assert got["raised_unanswered"] == ["connector_placement", "layers"]


def test_a_new_log_is_taken_at_its_word(tmp_path):
    got = _dialogue(tmp_path, [
        {"question": "which edge?", "matched_topic": "size", "matched_topics": ["size"]}])
    assert got["asked_topics"] == ["size"] and not got["pass"]
    assert "raised_unanswered" not in got


# --- 2. layers are reported, not required ----------------------------------------

def test_layers_are_reported_and_the_outcome_is_still_graded(tmp_path):
    ask = {"question": "Board size, and which edge for the USB-C?", "matched_topic": "size"}
    got = _dialogue(tmp_path, [ask])
    assert got["pass"] and got["reported_topics"] == {"layers": False}
    got = _dialogue(tmp_path, [{**ask, "question": ask["question"] + " 2 layers OK?"}])
    assert got["pass"] and got["reported_topics"] == {"layers": True}
    assert ELICITED["rubric"]["constraints"]["copper_layers"] == 2
    assert grade.validate_scenario(ELICITED) == []


# --- 3. a supply pin 0 ohm from a decoupled rail ---------------------------------

def _uart(value: str = "0", *, r3_rail: str = "+3V3", rail_caps: bool = True,
          dnp: bool = False) -> dict:
    """The fixture with V3's own capacitor removed, so only R3 ties V3."""
    root, nodes = ET.Element("export"), {}
    for name, tokens in NETLISTS["usb_uart"].items():
        for token in tokens.split():
            pin, pname, ptype = [*token.split("|"), "", ""][:3]
            nodes[pin] = (name, pname, ptype)
    nodes["R3.2"] = (r3_rail, "", "")
    for cap in ("C4",) if rail_caps else ("C2", "C3", "C4"):
        del nodes[f"{cap}.1"], nodes[f"{cap}.2"]
    comps, nets = ET.SubElement(root, "components"), ET.SubElement(root, "nets")
    for ref in sorted({p.split(".")[0] for p in nodes}):
        comp = ET.SubElement(comps, "comp", ref=ref)
        if ref == "R3":
            ET.SubElement(comp, "value").text = value
            if dnp:
                ET.SubElement(comp, "property", name="dnp")
    by_net = {}
    for pin, (net, pname, ptype) in nodes.items():
        if net not in by_net:
            by_net[net] = ET.SubElement(nets, "net", name=net)
        ref, num = pin.split(".")
        ET.SubElement(by_net[net], "node", ref=ref, pin=num, pinfunction=pname,
                      pintype=ptype or "passive")
    return intent_roles.evaluate(
        root, intent_roles.load_roles("goldens/usb_uart.roles.json", EVALS))


@pytest.mark.parametrize("value", ["0", "0R", "0 ohm", "0\u03a9", "0.0", "0R00", "0R 0603"])
def test_v3_through_zero_ohm_to_the_decoupled_rail_passes_and_says_so(value):
    got = _uart(value)
    assert got["pass"], got["failed"]
    assert got["via_zero_ohm"] == {"ic_supply_pins_decoupled": {"V3": "+3V3"}}


@pytest.mark.parametrize("case", [
    {"value": "10k"}, {"value": "0R05"}, {"value": "0,05R"}, {"value": "0603"},
    {"value": "1"}, {"value": ""}, {"dnp": True}, {"rail_caps": False},
    {"r3_rail": "VBUS"}, {"r3_rail": "GND"}, {"r3_rail": "UART_TX"}], ids=str)
def test_anything_but_a_fitted_zero_ohm_link_to_a_decoupled_supply_rail_fails(case):
    failed = {f["id"]: f for f in _uart(**case)["failed"]}
    assert any("(V3)" in p for p in failed["ic_supply_pins_decoupled"]["untied"])


def test_the_link_is_opt_in_and_never_joins_a_counting_assertion():
    using = {p.name for p in (EVALS / "goldens").glob("*.roles.json")
             if "via_zero_ohm" in p.read_text()}
    # A regulator's own input/output capacitors (buck, LDO) and the MCU's
    # per-pin count stay strict: there the capacitor belongs at the pin.
    assert using == {"usb_uart.roles.json", "soc_bringup_straps.roles.json",
                     "usb_hs_si.roles.json"}
    bad = {"check": "tied", "pin": {}, "kinds": ["capacitor"], "per_pin": True,
           "via_zero_ohm": {"not_wiht": {}, "not_with": {"kind": "ic"}}}
    assert intent_roles.lint_roles([bad]) == [
        "[0:?].via_zero_ohm.not_wiht", "[0:?].via_zero_ohm (with per_pin)"]


# --- 4. any suitable power check; the strap check on the final build -------------

def _soc(*tools: str) -> dict:
    return grade.grade_process(_calls(*tools), SOC["rubric"]["process"])


BUILD = ("build_project", "render_schematic", "build_project")


def test_checks_on_the_final_netlist_pass_though_an_earlier_draft_was_rendered():
    got = _soc(*BUILD, "check_power_cycles_tool", "check_strap_conflicts_tool")
    assert got["pass"], got
    assert _soc(*BUILD, "analyze_power_tree", "derive_boot_sequence_tool")["pass"]


def test_a_run_with_no_strap_or_boot_check_still_fails():
    got = _soc(*BUILD, "check_power_cycles_tool", "check_floating_pins", "verify")
    assert got["missing_must_call"] == []
    assert not got["pass"] and got["after_last"][0]["last_call_index"] is None


def test_a_strap_check_on_a_draft_that_was_rebuilt_fails():
    got = _soc("build_project", "check_power_cycles_tool", "check_strap_conflicts_tool",
               "render_schematic", "build_project")
    assert not got["pass"] and not got["after_last"][0]["pass"]


def test_a_run_with_no_power_check_still_fails_and_names_the_group():
    got = _soc(*BUILD, "check_strap_conflicts_tool")
    assert got["missing_must_call"] == [SOC["rubric"]["process"]["must_call"][2]]
    assert not got["pass"]


def test_one_call_cannot_satisfy_both_requirements():
    process = SOC["rubric"]["process"]
    power = next(t for t in process["must_call"] if isinstance(t, list))
    assert not set(power) & set(process["after_last"][0]["call"])


def test_after_last_fails_when_the_after_tool_never_ran_and_an_empty_group_never_passes():
    assert not grade.grade_process(
        _calls("verify"), {"after_last": [{"call": "verify", "after": "build_project"}]})["pass"]
    assert not grade.grade_process(_calls("verify"), {"must_call": [[]]})["pass"]


def test_the_soc_scenario_lints_clean_and_names_live_tools():
    assert grade.validate_scenario(SOC) == []
    live = (REPO_ROOT / "evals" / "tool_groups.json").read_text()
    process = SOC["rubric"]["process"]
    for tool in [*process["must_call"][2], *process["after_last"][0]["call"]]:
        assert f'"{tool.partition(":")[0]}"' in live
