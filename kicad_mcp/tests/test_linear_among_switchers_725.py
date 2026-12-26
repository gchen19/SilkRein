"""#725 — a linear regulator among buck converters is named and judged by its own loss, and
a junction temperature that cannot be given at least comes with the watts.

The case is an LM1085: 12 V (9 V to 14 V) to 3.3 V at 2 A, so 21.4 W at the most."""
from __future__ import annotations

import pytest
from silkrein.authoring.authoring.part_thermal import BOARD_SOLVER
from silkrein.parts.footprints.triage_linear import linear_sign
from silkrein.parts.footprints.triage_packages import package_size, tab_package_area

from kicad_mcp.footprints.triage import triage_parts
from tests.test_junction_temperature_594 import (
    BOARD,
    check,
    entry,
    flat,
    part,
    q,
    row,
    run,
    span,
    table,
)

LINEAR = "Voltage Regulators - Linear, Low Drop Out (LDO) Regulators"
POINT = {"input_voltage": span(9, 14, "V"), "output_voltage": q(3.3, "V"),
         "load_current": q(2, "A"), "ambient": q(60, "C")}
HOT, WATTS = "junction_temperature", "power_loss"
SWITCHING = ("buck", "boost", "buck_boost", "power_module")


def lm1085(package="TO-263-3", **listing) -> dict:
    return {**part("LM1085", package, **{
        "Voltage - Output (Min/Fixed)": "3.3V", "Output Type": "Fixed",
        "Current - Output": "3A", "Voltage - Input (Max)": "18V"}), **listing}


def go(cls, *parts, point=None, board=BOARD, solver=BOARD_SOLVER, watts=None, **kw) -> dict:
    cons = [{"field": HOT, "op": "<=", "value": 125, "unit": "C"},
            *([{"field": WATTS, "op": "<=", "value": watts, "unit": "W"}] if watts else [])]
    return run({"part_class": cls, "constraints": cons,
                "operating_point": {**POINT, **(point or {})},
                **({"board": board} if board else {})}, list(parts), solver=solver, **kw)


def named(res: dict) -> list[str]:
    return [w for w in res.get("warnings", []) if "no switching regulator" in w]


# =============================================================================
# It is named, and judged by its own loss
# =============================================================================

@pytest.mark.parametrize("cls", ["buck", "buck_boost", "power_module"])
def test_in_a_switching_class_it_is_named_and_its_own_loss_counts(cls):
    # a package without a known size, so that no temperature can be given
    res = go(cls, lm1085("Module", category=LINEAR), part("K"), watts=30)
    [text] = named(res)
    assert text.startswith("LM1085 is no switching regulator but a linear regulator")
    assert LINEAR in text
    chk = check(res, "LM1085", HOT)
    assert chk["status"] == "marginal"
    assert "it loses 21.4 W (computed at 14 V to 3.3 V and 2 A, as a linear regulator" \
        in chk["note"]
    assert "FET" not in chk["note"] and "switching loss" not in chk["note"]
    assert "size of its exposed pad is not given" in chk["note"]        # still says what is missing
    assert check(res, "LM1085", WATTS)["actual"] == "21.4 W"
    assert any("a linear regulator" in n for n in entry(res, "LM1085")["thermal"]["notes"])
    assert "high_side_rds_on is not given" in check(res, "K", HOT)["note"]      # a real one's is


def test_as_a_boost_it_cannot_do_the_job():
    res = go("boost", lm1085(category=LINEAR), point={"output_voltage": q(24, "V")})
    chk = check(res, "LM1085", HOT)
    assert chk["status"] == "fails"
    assert "a linear regulator cannot make 24 V from 9 V" in chk["note"]
    assert named(res)


def test_it_is_named_without_a_board_or_a_heat_limit_and_the_heat_warning_has_its_watts():
    res = triage_parts({"part_class": "buck", "operating_point": POINT, "constraints": [
        {"field": "output_current", "op": ">=", "value": 2, "unit": "A"}]},
        [lm1085(category=LINEAR), part("K", **{"Current - Output": "3A"})])
    assert named(res)
    assert any("LM1085 loses about 21 W at 14 V to 3.3 V and 2 A" in w for w in res["warnings"])


def test_a_linear_controller_is_named_and_has_no_loss_of_its_own():
    res = go("buck", lm1085(category="Voltage Regulators - Linear Regulator Controllers"))
    [text] = named(res)
    assert "external pass transistor" in text
    chk = check(res, "LM1085", HOT)
    assert chk["status"] == "marginal" and "it loses" not in chk["note"]
    assert "a linear controller" in chk["note"]


# =============================================================================
# What counts as saying so
# =============================================================================

@pytest.mark.parametrize("listing", [
    {"category": LINEAR},
    {"category": "PMIC - Voltage Regulators - Linear"},
    {"category": "LDO Voltage Regulators"},
    {"category": "Linear Voltage Regulators"},
    {"description": "IC REG LINEAR 3.3V 3A DDPAK-3"},
    {"detailed_description": "Linear Voltage Regulator IC Positive Fixed 1 Output 3A TO-263-3"},
    {"description": "3-A, 18-V low-dropout linear regulator"},
    {"parameters": {"Topology": "Linear"}},
    {"parameters": {"Regulator Type": "LDO"}}])
def test_a_listing_that_says_so(listing):
    for cls in SWITCHING:
        sign = linear_sign(cls, {"mpn": "A", **listing})
        assert sign and not sign.external
        [said] = [v if isinstance(v, str) else next(iter(v.values())) for v in listing.values()]
        assert said in sign.text
    assert linear_sign("ldo", {"mpn": "A", **listing}) is None


@pytest.mark.parametrize("listing", [
    {},
    {"manufacturer": "Linear Technology", "description": "LINEAR TECHNOLOGY LT8640 5A 42V"},
    {"description": "IC REG BUCK ADJ 3A SOT583"},
    {"category": "Voltage Regulators - Linear + Switching"},
    {"category": "Voltage Regulators - DC DC Switching Regulators",
     "description": "Linear regulator"},
    {"category": "Linear - Amplifiers - Instrumentation, OP Amps, Buffer Amps"},
    {"description": "Synchronous step-down converter with integrated LDO regulator"},
    {"description": "Linear regulator replacement module, 78xx footprint, 1.5A"},
    {"description": "2A regulator, more efficient than a linear regulator"},
    {"description": "3A regulator with linear soft start"},
    {"category": LINEAR, "parameters": {"Topology": "Buck"}},
    {"category": LINEAR, "parameters": {"Frequency - Switching": "500kHz"}},
    {"category": LINEAR, "parameters": {"Synchronous Rectifier": "Yes"}},
    {"parameters": {"Topology": "Step-Down (Buck) (2), Linear (LDO) (1)"}},
    {"parameters": {"Voltage Dropout (Max)": "1.5V @ 3A"}}])
def test_a_listing_that_does_not_say_so_for_certain(listing):
    for cls in SWITCHING:
        assert linear_sign(cls, {"mpn": "A", **listing}) is None


# =============================================================================
# The watts beside a temperature that cannot be given
# =============================================================================

def test_an_ldos_unknown_temperature_comes_with_its_loss():
    chk = check(go("ldo", lm1085("Module")), "LM1085", HOT)
    assert chk["status"] == "marginal" and chk["actual"] is None
    assert chk["note"].startswith("it loses 21.4 W (computed at 14 V to 3.3 V and 2 A); ")


def test_the_loss_is_given_without_a_board_too():
    chk = check(go("ldo", lm1085(), board=None), "LM1085", HOT)
    assert chk["status"] == "marginal"
    assert "21.4 W" in chk["note"] and "needs the spec's board" in chk["note"]


def test_a_thermal_runaway_names_the_loss_it_starts_from():
    chk = check(go("ldo", lm1085("SOT-223"), solver=flat(200)), "LM1085", HOT)
    assert chk["status"] == "fails" and "runaway" in chk["note"]
    assert "at the ambient it loses 21.4 W" in chk["note"]


def test_a_loss_that_is_not_known_is_not_made_up():
    assert "it loses" not in check(go("buck", part("K")), "K", HOT)["note"]


def test_an_estimate_is_named_as_one_with_what_is_certain_of_it():
    # 4 A2 x (0.1 x 3.3 / 14 + 0.05 x 10.7 / 14) ohm; the figure is one for a hotter part
    at = "VIN = 12 V, TJ = 150 C"
    rows = [row("high_side_rds_on", "ohm", at, max=0.1),
            row("low_side_rds_on", "ohm", at, max=0.05)]
    res = go("buck", part("K", "Module"), electrical_characteristics=[table("K", *rows)])
    note = check(res, "K", HOT)["note"]
    assert "(estimate at " in note and "W of it is certain)" in note


# =============================================================================
# The least it can heat up
# =============================================================================

@pytest.mark.parametrize(("cls", "listing"), [("ldo", {}), ("buck", {"category": LINEAR})])
@pytest.mark.parametrize("package", ["TO-263-3", "DDPAK/TO-263-3", "TO-252-3"])
def test_a_loss_that_no_tab_package_carries_off_fails_without_pad_data(cls, listing, package):
    chk = check(go(cls, lm1085(package, **listing)), "LM1085", HOT)
    assert chk["status"] == "fails"
    assert "by the best way through this board, without a heat sink" in chk["note"]
    assert "it loses 21.4 W" in chk["note"]


def test_what_the_best_way_could_carry_off_is_left_open():
    chk = check(go("ldo", lm1085(), point={"load_current": q(0.2, "A")}), "LM1085", HOT)
    assert chk["status"] == "marginal" and "it loses 2.14 W" in chk["note"]


@pytest.mark.parametrize("package", ["TO-220-3", "TO-247-3", "Module"])
def test_a_package_made_for_a_heat_sink_or_unknown_has_no_bound(package):
    chk = check(go("ldo", lm1085(package)), "LM1085", HOT)
    assert chk["status"] == "marginal" and "it loses 21.4 W" in chk["note"]


@pytest.mark.parametrize(("text", "like"), [
    ("TO-263-3", "TO-263"), ("TO-263-8, D²Pak (7 Leads + Tab), TO-263CA", "TO-263"),
    ("TO-252-3, DPAK (2 Leads + Tab), SC-63", "TO-252"), ("PG-TO252-3", "TO-252"),
    ("TO-220-3", None), ("LFPAK56", None), ("DDPAK", None), ("D3PAK", None), (None, None)])
def test_the_outline_of_a_tab_package_does_not_need_its_lead_count(text, like):
    assert tab_package_area(text) == (package_size(like).area if like else None)


def test_the_size_that_is_ranked_on_is_the_outlines():        # since #819
    res = go("ldo", lm1085())
    assert entry(res, "LM1085")["field_sources"]["package"]["area_mm2"] == \
        package_size("TO-263").area
