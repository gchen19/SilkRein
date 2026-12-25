"""#753 — a part among switching ones that may be a linear regulator is asked about. #754 — a
linear controller is not charged with its transistor's loss in class ``ldo`` either. #755 — a
package that stands on its leads needs a heat sink, however its name is written."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.triage_linear import external_pass
from silkrein.parts.footprints.triage_packages import stands_upright

from tests.test_junction_temperature_594 import check, entry, pad, part, q, row, table
from tests.test_linear_among_switchers_725 import HOT, WATTS, go, lm1085

DROP = {"Voltage Dropout (Max)": "1.5V @ 3A"}


def listed(mpn="LM1085ISX-3.3/NOPB", package="TO-263-3", **more) -> dict:
    """The listing in which #753 was found: nothing in it says what the part is."""
    return part(mpn, package, **{
        "Voltage - Input (Max)": "27V", "Voltage - Output (Min/Fixed)": "3.3V",
        "Output Type": "Fixed", "Current - Output": "3A", **DROP, **more})


def asked(res: dict) -> list[str]:
    return [w for w in res.get("warnings", []) if "may be a linear regulator" in w]


# --- #753 -------------------------------------------------------------------------------

@pytest.mark.parametrize("cls", ["buck", "buck_boost", "power_module"])
def test_a_part_that_lists_a_dropout_and_nothing_of_a_switcher_is_asked_about(cls):
    res = go(cls, listed(), watts=3)
    [text] = asked(res)
    assert text.startswith("LM1085ISX-3.3/NOPB may be a linear regulator")
    assert "Voltage Dropout (Max): 1.5V @ 3A" in text and "21.4 W into heat" in text
    # it is a question: no check fails on it
    assert {check(res, "LM1085ISX-3.3/NOPB", f)["status"] for f in (HOT, WATTS)} == {"marginal"}


@pytest.mark.parametrize("more", [
    {"Frequency - Switching": "500kHz"}, {"Synchronous Rectifier": "Yes"},
    {"Topology": "Buck"}, {"Function": "Step-Down"}, {"Rds On (Max)": "100mOhm"}])
def test_a_buck_converter_with_a_dropout_is_not(more):
    assert asked(go("buck", listed("B", **more))) == []


def test_nor_is_one_whose_saved_table_has_its_switches():
    rows = {"electrical_characteristics": [table("B", row("high_side_rds_on", "mohm", max=90))]}
    assert asked(go("buck", listed("B"))) and asked(go("buck", listed("B"), **rows)) == []


def test_a_part_that_says_it_is_linear_is_named_once_and_ldos_are_not_asked_about():
    linear = {**listed(), "description": "IC REG LINEAR 3.3V 3A DDPAK"}
    res = go("buck", linear)
    assert asked(res) == [] and any("no switching regulator" in w for w in res["warnings"])
    assert asked(go("ldo", listed())) == []


# --- #754 -------------------------------------------------------------------------------

CONTROLLERS = [{"category": "Voltage Regulators - Linear Regulator Controllers"},
               {"description": "IC REG CTRLR 1OUT 8SOIC"},
               {"description": "Linear regulator with external PNP pass transistor"}]


@pytest.mark.parametrize("said", CONTROLLERS)
def test_a_controller_is_not_failed_for_the_loss_of_its_transistor(said):
    res = go("ldo", lm1085(**said), watts=3)
    for name in (HOT, WATTS):
        chk = check(res, "LM1085", name)
        assert chk["status"] == "marginal", chk
        assert "judge that transistor on its 21.4 W" in chk["note"]
    assert entry(res, "LM1085")["thermal"]["loss"]["watts"] is None


@pytest.mark.parametrize("said", [
    {}, {"description": "3.3 V LDO for microcontrollers"},
    {"description": "LDO regulator, no external pass transistor needed"},
    {"description": "LDO regulator, eliminates the need for an external FET"},
    {"description": "IC REG LINEAR 3.3V 3A TO263"}])
def test_a_regulator_with_its_own_transistor_is_judged_as_before(said):
    assert not external_pass(lm1085(**said))
    res = go("ldo", lm1085(**said), watts=3)
    assert {check(res, "LM1085", f)["status"] for f in (HOT, WATTS)} == {"fails"}


# --- #755 -------------------------------------------------------------------------------

@pytest.mark.parametrize("package", ["TO-220", "TO-220-3", "TO-220AB", "TO-220-3 Full Pack",
                                     "TO-247-3", "TO-251-3 Short Leads, IPak, TO-251AA"])
def test_one_that_stands_on_its_leads_needs_a_heat_sink_and_does_not_fail(package):
    chk = check(go("ldo", lm1085(package)), "LM1085", HOT)
    assert chk["status"] == "marginal"
    assert "it loses 21.4 W" in chk["note"] and "nothing is said of a heat sink" in chk["note"]
    # (125 - 60) K / 21.4 W
    assert "at most 3.04 K/W from junction to air, heat sink included" in chk["note"]


def test_above_the_limit_no_heat_sink_helps():
    chk = check(go("ldo", lm1085("TO-220-3"), point={"ambient": q(130, "C")}), "LM1085", HOT)
    assert chk["status"] == "fails" and "K/W" not in chk["note"]
    assert "way through this board" not in chk["note"]


def test_a_tab_that_is_said_to_lie_on_the_board_is_solved_on_it():
    res = go("ldo", lm1085("TO-220-3"), thermal={"LM1085": pad()})
    chk = check(res, "LM1085", HOT)
    assert chk["status"] == "fails" and "heat sink" not in chk["note"]


@pytest.mark.parametrize(("text", "name"), [
    ("TO-220-3", "TO-220"), ("TO220AB", "TO220"), ("TO-262-3, I2PAK", "TO-262"),
    ("TO-263-3", None), ("TO-263-4, D2PAK (3 Leads + Tab), TO-263AB", None), ("TO-92-3", None),
    ("TO-252-3", None), ("SOT-223", None), (None, None)])
def test_which_packages_stand_on_their_leads(text, name):
    assert stands_upright(text) == name
