"""``ble_soc_antenna``: the emitted circuit, its provenance and its refusals."""
from __future__ import annotations

import pytest
from silkroute.authoring.authoring.templates import (
    TEMPLATE_SUMMARIES,
    TEMPLATES,
    TemplateError,
    synthesize_from_template,
)


def _synth(**params) -> dict:
    return synthesize_from_template("ble_soc_antenna", params)


def _pins(spec: dict) -> dict[str, set[str]]:
    return {n["name"]: {f"{r}.{p}" for r, p in n["nodes"]} for n in spec["nets"]}


def test_registered_with_a_summary():
    assert "ble_soc_antenna" in TEMPLATES
    assert "plan_rf_frontend" in TEMPLATE_SUMMARIES["ble_soc_antenna"]


def test_ceramic_chain_reads_radio_match_pi_tee_antenna():
    nets = _pins(_synth()["spec"])
    assert nets["RF_ANT_PIN"] == {"U1.30", "C3.1", "L1.1"}
    assert nets["RF_50"] == {"L1.2", "C13.1", "R1.1"}
    assert nets["RF_OUT"] == {"R1.2", "C14.1", "C15.1"}
    assert nets["RF_TEE"] == {"C15.2", "L5.1", "L6.1"}
    assert nets["ANT_FEED"] == {"L6.2", "AE1.1"}
    assert {"C3.2", "C13.2", "C14.2", "L5.2", "U1.31", "U1.45", "U1.49"} <= nets["GND"]


def test_the_pi_ships_as_a_straight_through():
    for antenna in ("ceramic", "ufl", "both"):
        parts = {p["ref"]: p for p in _synth(antenna=antenna)["spec"]["parts"]}
        assert parts["R1"]["value"] == "0R" and not parts["R1"].get("dnp")
        assert parts["C13"]["dnp"] is True and parts["C14"]["dnp"] is True


def test_both_fits_exactly_one_selector():
    out = _synth(antenna="both")
    parts = {p["ref"]: p for p in out["spec"]["parts"]}
    assert [r for r in ("R2", "R3") if not parts[r].get("dnp")] == ["R2"]
    nets = _pins(out["spec"])
    assert nets["RF_CHIP"] == {"R2.2", "C15.1"}
    assert nets["RF_UFL"] == {"R3.2", "J2.1"}
    assert any("R2 and R3 are alternatives" in n for n in out["notes"])


def test_ufl_has_no_ceramic_parts():
    out = _synth(antenna="ufl")
    refs = {p["ref"] for p in out["spec"]["parts"]}
    assert "J2" in refs
    assert not refs & {"AE1", "C15", "L5", "L6"}
    assert "antenna_mpn" not in out["achieved"]["plan_args"]


@pytest.mark.parametrize("antenna", ["ceramic", "ufl", "both"])
def test_every_pin_is_on_one_net_and_every_part_is_wired(antenna):
    spec = _synth(antenna=antenna)["spec"]
    nodes = [f"{r}.{p}" for n in spec["nets"] for r, p in n["nodes"]]
    assert len(nodes) == len(set(nodes))
    assert {n.split(".")[0] for n in nodes} == {p["ref"] for p in spec["parts"]}
    assert all(len(n["nodes"]) >= 2 for n in spec["nets"])


def test_every_value_says_where_it_came_from():
    out = _synth(antenna="both")
    for part in out["spec"]["parts"]:
        assert part["properties"]["Provenance"].strip(), part["ref"]
    values = out["achieved"]["values"]
    unsure = {r for r, v in values.items() if v["verify"]}
    assert {"C3", "L1", "L2", "L3", "C8"} <= unsure
    note = next(n for n in out["notes"] if n.startswith("not confirmed offline"))
    assert all(ref in note for ref in unsure)
    assert any("pin 32 (DEC2) is left open" in n for n in out["notes"])
    # the tee is the catalog's, and says the values will move on another board
    assert "will differ" in values["C15"]["source"]


def test_dcdc_and_lfxo_drop_their_parts_and_say_what_firmware_must_do():
    full = {p["ref"] for p in _synth()["spec"]["parts"]}
    bare = _synth(dcdc=False, lfxo=False)
    refs = {p["ref"] for p in bare["spec"]["parts"]}
    assert full - refs == {"L2", "L3", "Y2", "C11", "C12"}
    assert set(bare["achieved"]["plan_args"]["satellites"]) <= refs
    assert "DCC" not in _pins(bare["spec"])
    assert "XL1" not in _pins(bare["spec"])
    assert any("DC/DC" in n and "disabled" in n for n in bare["notes"])
    assert any("low-frequency clock" in n for n in bare["notes"])


@pytest.mark.parametrize(("params", "word"), [
    ({"colour": "red"}, "colour"),
    ({"soc": "nrf9999"}, "soc"),
    ({"antenna": "yagi"}, "antenna"),
    ({"dcdc": "yes"}, "dcdc"),
    ({"lfxo": 1}, "lfxo"),
    ({"antenna_mpn": "NOPE123"}, "NOPE123"),
    ({"antenna_mpn": 5}, "antenna_mpn"),
    ({"antenna": "ufl", "antenna_mpn": "2450AT18A0100001E"}, "antenna_mpn"),
    ({"board_size_mm": [46]}, "board_size_mm"),
    ({"board_size_mm": [4, 20]}, "board_size_mm"),
])
def test_bad_parameters_are_refused_by_name(params, word):
    with pytest.raises(TemplateError, match=word):
        _synth(**params)
