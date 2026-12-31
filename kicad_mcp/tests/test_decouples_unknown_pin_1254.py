"""#1254 — a ``decouples`` that names a pin its target does not have is refused, with the pins
the part has. It was ignored: the capacitor was placed by the middle of the part.
"""
from __future__ import annotations

import shutil

import pytest
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from kicad_mcp.authoring.project_builder import build_project

SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
# A symbol of the spec's own, so that no KiCad library is needed.
FET = ('(symbol "Mine:FET" (symbol "FET_1_1" '
       + " ".join(f'(pin passive line (at {i} 0 0) (length 1) (name "{n}") (number "{p}"))'
                  for i, (p, n) in enumerate((("G", "GATE"), ("D", "~"), ("S", "~")))) + "))")


def _spec(target: str, chip: dict, units=()) -> dict:
    chip = {"ref": "U1", "value": "X", "footprint": SOIC, **chip}
    cap = {"ref": "C1", "value": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric",
           "decouples": target}
    pins = ("S", "D") if chip.get("symbol") == "Mine:FET" else ("4", "8")
    return {"parts": [*([{**chip, "unit": u} for u in units] or [chip]), cap],
            "nets": [{"name": "GND", "nodes": [["U1", pins[0]], ["C1", "2"]]},
                     {"name": "+5V", "nodes": [["U1", pins[1]], ["C1", "1"]]}],
            "_lib_symbols": {"Mine:FET": FET}}


OPAMP = {"symbol": "Amplifier_Operational:LM358"}
FORMS = pytest.mark.parametrize(("chip", "units"), [
    ({}, ()), (OPAMP, ()), (OPAMP, (1, 2, 3))], ids=["one_unit", "listed_once", "per_unit"])


@FORMS
@pytest.mark.parametrize("strict", [True, False])
def test_a_pin_the_part_does_not_have_is_refused_with_its_pins(chip, units, strict):
    with pytest.raises(ValueError, match=r"C1.*'U1\.99'") as refused:
        parse_spec(_spec("U1.99", chip, units), strict=strict)
    assert "1, 2, 3, 4, 5, 6, 7, 8" in str(refused.value)


@FORMS
def test_the_check_forecasts_it_and_the_build_writes_nothing(tmp_path, chip, units):
    spec = _spec("U1.99", chip, units)
    check = check_spec(spec)
    (said,) = [f["message"] for f in check["findings"] if f["severity"] == "error"]
    assert not check["ok"] and "U1.99" in said and "1, 2, 3" in said
    assert not check_spec(spec, schematic=False)["ok"]
    with pytest.raises(ValueError, match=r"U1\.99"):
        build_project(spec, tmp_path, project_name="p")
    assert not list(tmp_path.glob("p.*"))


@FORMS
def test_a_pin_the_part_has_is_taken(chip, units):
    assert parse_spec(_spec("U1.8", chip, units)).parts[-1].decouples == "U1.8"


SOT = {"footprint": "Package_TO_SOT_SMD:SOT-23", "symbol": "Mine:FET"}


@pytest.mark.parametrize(("target", "chip"), [
    ("U1.D", SOT),                                           # the symbol's number
    ("U1.3", SOT),                                           # the pad's
    ("U1.VCC", {"pin_map": {"VCC": "8"}}),
    ("U1", {}),                                              # no pin named
])
def test_every_number_a_pin_goes_by_is_taken(target, chip):
    assert parse_spec(_spec(target, chip)).parts[-1].decouples == target


def test_a_pin_name_is_answered_with_the_pins_number():
    with pytest.raises(ValueError, match=r"GATE is the name of pin G"):
        parse_spec(_spec("U1.GATE", SOT))


def test_a_long_list_of_pins_is_cut():
    chip = {"footprint": "Connector_PinHeader_2.54mm:PinHeader_2x20_P2.54mm_Vertical"}
    with pytest.raises(ValueError, match=r"40 pins") as refused:
        parse_spec(_spec("U1.99", chip))
    assert len(str(refused.value)) < 400


def test_a_part_whose_pins_nobody_knows_is_left_and_said():
    spec = _spec("U1.99", {"footprint": "Nowhere:Nothing", "symbol": "Nowhere:Nothing"})
    with pytest.warns(UserWarning, match=r"'U1\.99' was not checked"):
        parse_spec(spec, strict=False)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_the_good_target_still_builds(tmp_path):
    spec = _spec("U1.8", OPAMP)
    spec["nets"].append({"name": "A", "nodes": [["U1", "1"], ["U1", "2"]]})
    res = build_project(spec, tmp_path, project_name="p", schematic=False)
    assert res["placement"]["decoupler_distances"]["C1"]["to"] == "U1.8"
