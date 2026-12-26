"""#814 to #819 — parts that their own figures say do not work where the project runs them.

Two agents chose an LDO and a MOSFET with the tools; what they were wrongly told is here. The
parts are invented, with the listing texts a distributor uses. Offline."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.compare.surface import compare_parts
from silkrein.parts.footprints.triage_packages import package_fits, package_size

from kicad_mcp.footprints.triage import triage_parts
from tests.test_junction_temperature_594 import (
    BOARD,
    entry,
    flat,
    pad,
    part,
    q,
    row,
    span,
    table,
)

BATTERY = {"input_voltage": span(3.5, 5.25, "V"), "output_voltage": q(3.3, "V"),
           "load_current": q(250, "mA")}
OUT_3V3 = {"field": "output_voltage", "op": "==", "value": 3.3, "unit": "V"}


def _ldo(mpn: str, dropout: str | None, volts: str = "3.3V", **more: str) -> dict:
    return part(mpn, "SOT-223-4", **{
        "Voltage - Output (Min/Fixed)": volts, "Output Type": "Fixed", "Current - Output": "800mA",
        "Voltage - Input (Max)": "15V", **({"Voltage Dropout (Max)": dropout} if dropout else {}),
        **more})


def _ask(cls: str, point: dict, parts: list[dict], *cons: dict, **more) -> dict:
    res = triage_parts({"part_class": cls, "constraints": list(cons), "operating_point": point,
                        "priorities": ["price"]}, parts, **more)
    assert res["ok"], res
    return res


def _open(res: dict, mpn: str) -> dict[str, dict]:
    return {c["field"]: c for c in entry(res, mpn)["evaluation"]["marginal_reasons"]}


def _said(res: dict, text: str) -> list[str]:
    return [w for w in res.get("warnings", ()) if text in w]


# --- #814: a dropout larger than the headroom ------------------------------------------

def test_a_regulator_that_drops_more_than_there_is_does_not_pass():
    cheap, good = _ldo("OLD", "1.3V @ 800mA"), _ldo("NEW", "0.15V @ 300mA")
    good["unit_price"] = 2.0
    res = _ask("ldo", BATTERY, [cheap, good], OUT_3V3)
    assert res["best"]["mpn"] == "NEW" and res["selection_ok"] is True
    chk = _open(res, "OLD")["dropout_voltage"]
    assert (chk["required"], chk["actual"]) == ("<= 0.2 V", "1.3 V")
    assert "the lowest input is 0.2 V above the output" in chk["note"]
    assert _said(res, "OLD does not cover the operating point: dropout_voltage is 1.3 V")
    alone = _ask("ldo", BATTERY, [cheap], OUT_3V3)
    assert alone["selection_ok"] is False


def test_enough_headroom_changes_nothing():
    res = _ask("ldo", {**BATTERY, "input_voltage": q(5, "V")}, [_ldo("OLD", "1.3V @ 800mA")],
               OUT_3V3)
    assert res["selection_ok"] is True and not _said(res, "dropout")


def test_a_limit_on_the_dropout_that_passes_does_not_hide_it():
    res = _ask("ldo", BATTERY, [_ldo("OLD", "1.3V @ 800mA")], OUT_3V3,
               {"field": "dropout_voltage", "op": "<=", "value": 1.5, "unit": "V"})
    assert res["selection_ok"] is False


def test_an_input_that_falls_below_the_output_is_said():
    res = _ask("ldo", {**BATTERY, "input_voltage": span(3.0, 4.2, "V")},
               [_ldo("NEW", "0.15V @ 300mA")], OUT_3V3)
    assert "the lowest input is not above the output" in _open(res, "NEW")[
        "dropout_voltage"]["note"]


@pytest.mark.parametrize(("volts", "output"), [
    ("-3.3V", -3.3), ("1.2V", 1.2)])    # a fixed part's own output counts, by its size
def test_the_headroom_is_the_parts_own(volts, output):
    vin = output + (-0.2 if output < 0 else 0.2)
    res = _ask("ldo", {"input_voltage": q(vin, "V")}, [_ldo("X", "0.5V @ 100mA", volts)],
               {"field": "output_current", "op": ">=", "value": 100, "unit": "mA"})
    assert _open(res, "X")["dropout_voltage"]["required"] == "<= 0.2 V"


def test_an_adjustable_part_has_to_hold_the_projects_output():
    adjustable = _ldo("ADJ", "0.5V @ 300mA", "1.25V",
                      **{"Voltage - Output (Max)": "12V", "Output Type": "Adjustable"})
    res = _ask("ldo", BATTERY, [adjustable], OUT_3V3)
    assert _open(res, "ADJ")["dropout_voltage"]["required"] == "<= 0.2 V"


@pytest.mark.parametrize(("dropout", "says"), [
    (None, "X (none is listed, with 0.2 V from the lowest input to the output)"),
    ("0.05V @ 10mA", "load: given at 10 mA, project is 250 mA"),
])
def test_a_dropout_that_does_not_settle_it_is_named_and_not_marked_down(dropout, says):
    res = _ask("ldo", BATTERY, [_ldo("X", dropout)], OUT_3V3)
    assert res["selection_ok"] is True
    [text] = _said(res, "whether the dropout voltage leaves enough room is not known")
    assert says.replace("10 mA", "0.01 A").replace("250 mA", "0.25 A") in text


def test_a_shunt_reference_has_no_dropout():
    ref = part("REF", **{"Voltage - Output (Min/Fixed)": "2.5V", "Reference Type": "Shunt"})
    res = _ask("voltage_reference", {"supply": q(3, "V")}, [ref])
    assert not _said(res, "dropout")


# --- #815: no on-resistance at the project's gate voltage -------------------------------

GATE_3V = {"input_voltage": span(12, 16, "V"), "gate_voltage": span(3.0, 3.3, "V"),
           "load_current": q(5, "A")}
LOW_THRESHOLD = {"field": "gate_threshold_voltage", "op": "<=", "value": 3, "unit": "V"}


def _fet(mpn: str, rds: str | None = "9mOhm @ 8A, 10V", drive: str | None = "4.5V, 10V",
         volts: str = "30 V", **more: str) -> dict:
    return part(mpn, "8-VSON-CLIP (3.3x3.3)", **{
        "FET Type": "N-Channel", "Drain to Source Voltage (Vdss)": volts, "Vgs (Max)": "±20V",
        "Current - Continuous Drain (Id) @ 25°C": "14A (Ta)", "Vgs(th) (Max) @ Id": "1.6V @ 250µA",
        **({"Rds On (Max) @ Id, Vgs": rds} if rds else {}),
        **({"Drive Voltage (Max Rds On, Min Rds On)": drive} if drive else {}), **more})


def test_a_threshold_is_no_on_resistance():
    res = _ask("mosfet", GATE_3V, [_fet("HIGH"), _fet("LOW", drive="2.5V, 8V")], LOW_THRESHOLD)
    assert res["best"]["mpn"] == "LOW" and res["selection_ok"] is True
    chk = _open(res, "HIGH")["rds_on"]
    assert chk["required"] == "given at a gate voltage of 3 V or less"
    assert "given at 10 V, project is 3 V to 3.3 V" in chk["note"]
    assert "from 4.5 V on" in chk["note"]
    # 9 mOhm is LOW's at 10 V all the same
    [text] = _said(res, "the on-resistance at the project's gate voltage is not known")
    assert "LOW (" in text and "HIGH" not in text


def test_a_saved_row_at_the_projects_gate_voltage_settles_it():
    rows = [row("rds_on", "mohm", "VGS = 3 V, ID = 8 A", max=16)]
    res = _ask("mosfet", GATE_3V, [_fet("A", drive=None)], LOW_THRESHOLD,
               electrical_characteristics=[table("A", *rows)])
    assert "rds_on" not in _open(res, "A") and not _said(res, "gate voltage is not known")


@pytest.mark.parametrize("drive", [None, "4.5V, 10V"])
@pytest.mark.parametrize(("rds", "shown"), [(None, "not listed"), ("9mOhm", "0.009 ohm")])
def test_an_on_resistance_for_no_gate_voltage_shows_nothing(rds, shown, drive):     # #835
    res = _ask("mosfet", GATE_3V, [_fet("A", rds, drive)], LOW_THRESHOLD)
    chk = _open(res, "A")["rds_on"]
    assert res["selection_ok"] is False and chk["actual"] == shown
    assert "project is 3 V to 3.3 V" in chk["note"]
    assert ("from 4.5 V on" in chk["note"]) == (drive is not None)
    assert _said(res, f"A does not cover the operating point: rds_on is {shown}")


@pytest.mark.parametrize("rds", [None, "9mOhm"])
def test_the_listings_drive_voltage_is_enough_to_pass(rds):
    res = _ask("mosfet", GATE_3V, [_fet("A", rds, "2.5V, 8V")], LOW_THRESHOLD)
    assert res["selection_ok"] is True
    assert _said(res, "though the listing has one at 2.5 V")


@pytest.mark.parametrize("drive", ["4.5V, 10V", "-4.5V, -10V"])
@pytest.mark.parametrize(("gate", "ok"), [(-10, True), (-4.5, True), (-3, False)])
def test_a_p_channel_fet_is_judged_by_the_size_of_its_gate_voltage(drive, gate, ok):
    fet = _fet("P", None if ok else "9mOhm", drive, "-30 V", **{"FET Type": "P-Channel"})
    res = _ask("mosfet", {"gate_voltage": q(gate, "V")}, [fet],
               {"field": "drain_source_voltage", "op": ">=", "value": 20, "unit": "V"})
    assert res["selection_ok"] is ok


def test_a_limit_on_the_on_resistance_says_it_itself():
    res = _ask("mosfet", GATE_3V, [_fet("A")],
               {"field": "rds_on", "op": "<=", "value": 20, "unit": "mohm"})
    checks = [c for c in entry(res, "A")["evaluation"]["checks"] if c["field"] == "rds_on"]
    assert len(checks) == 1 and checks[0]["status"] == "marginal"


# --- #816: ratings below the operating point --------------------------------------------

def test_a_fet_for_less_than_the_supply_is_not_the_best():
    weak, good = _fet("V12", volts="12 V"), _fet("V30")
    good["unit_price"] = 2.0
    point = {"input_voltage": q(16, "V"), "load_current": q(5, "A"), "gate_voltage": q(10, "V")}
    res = _ask("mosfet", point, [weak, good], LOW_THRESHOLD)
    assert res["best"]["mpn"] == "V30"
    assert _open(res, "V12")["drain_source_voltage"]["required"] == ">= 16 V"
    assert not _said(res, "is not compared")
    assert _ask("mosfet", point, [weak], LOW_THRESHOLD)["selection_ok"] is False
    # without any constraint nothing was checked, but this much is known
    assert _ask("mosfet", point, [weak])["selection_ok"] is False
    assert _ask("mosfet", point, [good])["selection_ok"] is None


def test_a_p_channel_fet_is_held_by_the_size_of_its_rating():
    point = {"input_voltage": q(16, "V")}
    res = _ask("mosfet", point, [_fet("P30", volts="-30 V"), _fet("P12", volts="-12 V")],
               LOW_THRESHOLD)
    assert "drain_source_voltage" not in _open(res, "P30")
    assert "drain_source_voltage" in _open(res, "P12")


def test_a_constraint_that_fails_is_not_said_twice():
    res = _ask("mosfet", {"input_voltage": q(16, "V")}, [_fet("V12", volts="12 V")],
               {"field": "drain_source_voltage", "op": ">=", "value": 20, "unit": "V"})
    checks = entry(res, "V12")["evaluation"]["checks"]
    assert [c["field"] for c in checks] == ["drain_source_voltage"]


def test_an_amplifier_that_does_not_take_the_common_mode_is_marked_down():
    amp = part("AMP", **{"Voltage - Supply Span (Min)": "1.8 V",
                         "Voltage - Supply Span (Max)": "5.5 V"})
    rows = [row("input_headroom_low", "V", max=1.0), row("input_headroom_high", "V", max=0.5)]
    res = _ask("opamp", {"supply": q(5, "V"), "input_common_mode": span(0, 4.8, "V")}, [amp],
               electrical_characteristics=[table("AMP", *rows)])
    found = _open(res, "AMP")
    assert found["input_headroom_low"]["required"] == "<= 0 V"
    assert found["input_headroom_high"]["required"] == "<= 0.2 V"


def test_the_comparison_page_takes_parts_with_and_without_such_a_check(tmp_path):
    weak, good = _ldo("OLD", "1.3V @ 800mA"), _ldo("NEW", "0.15V @ 300mA")
    good["unit_price"] = 2.0
    out = compare_parts({"part_class": "ldo", "constraints": [OUT_3V3], "priorities": ["price"],
                         "operating_point": BATTERY}, [weak, good], out_dir=tmp_path)
    assert out["ok"], out
    [page] = tmp_path.rglob("*.html")
    text = page.read_text(encoding="utf-8")
    assert "Dropout voltage, ≤ 0.2 V, is not shown" in text or "ropout voltage ≤ 0.2 V" in text


# --- #817: a rejection nobody guarantees ------------------------------------------------

@pytest.mark.parametrize(("cls", "status"), [("ldo", "meets"), ("voltage_reference", "meets"),
                                             ("opamp", "marginal")])
def test_only_an_amplifiers_rejection_has_a_minimum(cls, status):
    listed = {"Voltage - Output (Min/Fixed)": "3.3V", "Output Type": "Fixed"} \
        if cls != "opamp" else {}
    res = triage_parts({"part_class": cls, "constraints": [
        {"field": "psrr_db", "op": ">=", "value": 40, "unit": "dB"}]}, [part("A", **listed)],
        electrical_characteristics=[table("A", row("psrr_db", "dB", typ=90))])
    chk = entry(res, "A")["evaluation"]["checks"][0]
    assert chk["status"] == status and "only a typ value" in chk["note"]


# --- #818: a MOSFET that switches -------------------------------------------------------

def _hot(thermal: dict, point: dict | None = None, parts=("A",), **ask) -> dict:
    rows = [row("rds_on", "mohm", "VGS = 10 V, TJ = 150 C", max=5)]
    return triage_parts(
        {"part_class": "mosfet", "board": BOARD, "constraints": [
            {"field": "junction_temperature", "op": "<=", "value": 125, "unit": "C"}], **ask,
         "operating_point": {"input_voltage": q(16, "V"), "gate_voltage": q(10, "V"),
                             "load_current": q(5, "A"), "ambient": q(50, "C"),
                             "frequency": q(100, "kHz"), **(point or {})}},
        [_fet(m) for m in parts], part_thermal=dict.fromkeys(parts, thermal),
        board_solver=flat(), electrical_characteristics=[table(m, *rows) for m in parts])


def test_a_stated_transition_time_gives_the_switching_loss():
    res = _hot(pad(transition_time=q(20, "ns")))
    loss = entry(res, "A")["thermal"]["loss"]
    assert loss["terms"]["switching loss"] == pytest.approx(16 * 5 * 20e-9 * 100e3)
    assert loss["terms"]["on-resistance"] == pytest.approx(25 * .005)
    assert res["selection_ok"] is True and not _said(res, "conduction alone")
    [chk] = [c for c in entry(res, "A")["evaluation"]["checks"]
             if c["field"] == "junction_temperature"]
    assert "a diode's recovery are not counted" in chk["note"]          # #835


def test_without_it_the_ranking_says_what_is_missing():
    res = _hot(pad())
    assert res["selection_ok"] is False
    chk = _open(res, "A")["junction_temperature"]
    assert "give part_thermal.transition_time" in chk["note"]
    [text] = _said(res, "of conduction alone for A")
    assert "part_thermal.transition_time" in text
    two = _hot(pad(), parts=("A", "B"), priorities=["junction_temperature"])
    assert entry(two, "A")["field_sources"]["junction_temperature"]["operating_point"][
        "optimistic"] == ["it is an estimate that leaves out part of the loss"]


def test_the_highest_supply_and_frequency_count():
    res = _hot(pad(transition_time=q(20, "ns")), {"input_voltage": span(12, 16, "V"),
                                                  "frequency": span(50, 100, "kHz")})
    assert entry(res, "A")["thermal"]["loss"]["terms"]["switching loss"] == pytest.approx(0.16)


def test_a_switching_loss_that_may_not_be_there_rules_nothing_out():
    """A synchronous rectifier switches at almost no voltage."""
    res = _hot(pad(transition_time=q(20, "us")))        # 160 W by the formula
    chk = _open(res, "A")["junction_temperature"]
    assert res["selection_ok"] is False
    assert "a part of that loss may not be this part's" in chk["note"]


def test_a_frequency_that_nothing_uses_is_said():
    point = {"gate_voltage": q(10, "V"), "frequency": q(100, "kHz")}
    assert _said(_ask("mosfet", point, [_fet("A")], LOW_THRESHOLD),
                 "operating_point.frequency counts only in what a MOSFET loses by switching")
    assert not _said(_hot(pad()), "operating_point.frequency")


# --- #819: outlines named with their leads ----------------------------------------------

@pytest.mark.parametrize(("name", "same"), [
    ("SOT-223-4", "SOT-223"), ("SOT-223-3", "SOT-223"), ("TO-261-4, TO-261AA", "SOT-223"),
    ("SOT-89-3", "SOT-89"), ("TO-243AA", "SOT-89"), ("TO-252-3", "TO-252"),
    ("TO-263-4, D²Pak (3 Leads + Tab), TO-263AB", "TO-263")])
def test_an_outline_with_its_leads_counted_has_a_size(name, same):
    assert package_size(name) == package_size(same)
    assert package_size(name).source == "table"


@pytest.mark.parametrize("name", ["SOT-223-8", "SOT-89-5", "TO-220-3", "TO-2523"])
def test_another_outline_is_not_taken_for_one(name):
    assert package_size(name).area is None


def test_a_ceiling_is_held_against_it():
    assert package_fits("SOT-23-5", "SOT-223-4") is True
    assert package_fits("TO-252-3", "SOT-223-4") is False
