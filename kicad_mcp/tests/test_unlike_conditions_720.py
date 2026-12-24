"""#720: a figure that flatters its part does not come first only because it is smaller, and
#722: a range in a page's header is not where that page's curves were measured.

The offsets are TI's, for the OPA335, OPA388, TLV387 and OPA320, the captions the TPS62933's."""
from __future__ import annotations

import pytest
from silkrein.parts.extraction.curve_reader.surroundings import conditions_of
from silkrein.parts.footprints.compare.surface import compare_parts
from silkrein.parts.footprints.triage_conditions import Asked, gaps, read_conditions

from tests.test_curves_to_loss_594 import POINT, held
from tests.test_junction_temperature_594 import entry, pad, part, q, run, spec
from tests.test_junction_temperature_594 import span as asked
from tests.test_triage_silent_passes_675 import VOS, row, span, triage

OFFSETS = {
    "OPA335": [row(VOS, "µV", "VS = 5 V, VCM = VS / 2, TA = 25°C", max=5)],
    "OPA388": [row(VOS, "µV", "VS = 2.5 V to 5.5 V, VCM = VS / 2, TA = -40°C to 125°C", max=7.5)],
    "TLV387": [row(VOS, "µV", "VS = 1.7 V, VCM = VS / 2, TA = 25°C", max=6)],
    "OPA320": [row(VOS, "µV", "VS = 1.8 V to 5.5 V, VCM = VS / 2, TA = 25°C", max=150)]}
LOW_SIDE = {"supply": span(3.0, 3.6, "V"), "input_common_mode": span(0, 0.05, "V"),
            "ambient": span(-40, 85, "C")}


def order(res: dict) -> list[str]:
    return [r["candidate"]["mpn"] for r in res["ranked"]]


# --- #720: values of the listing or a table ---------------------------------

def test_an_offset_at_25_c_does_not_come_before_one_over_the_whole_range():
    res = triage(OFFSETS, point=LOW_SIDE)
    # the TLV387's other supply does not put it behind an offset 25 times as large
    assert order(res) == ["OPA388", "OPA335", "TLV387", "OPA320"]
    first, second, third, _ = (r["why_over_next"] for r in res["ranked"])
    assert "input_offset_voltage is less certain for OPA335, which ranks after" in first
    assert "the ambient it is given for may flatter it (7.5e-06 V vs 5e-06 V)" in first
    assert "neither is given at the operating point, and their conditions differ" in second
    assert "their conditions differ" in third
    source = res["ranked"][1]["field_sources"][VOS]["operating_point"]
    assert source["shown"] is False and source["optimistic"] == ["ambient"]


def test_offsets_given_alike_are_compared_without_a_remark():
    parts = {"A": OFFSETS["OPA335"], "B": [{**OFFSETS["OPA335"][0], "max": 9}]}
    res = triage(parts, point=LOW_SIDE)
    assert order(res) == ["A", "B"]
    assert "differ" not in res["ranked"][0]["why_over_next"]


def test_an_offset_that_says_no_temperature_is_no_better_than_one_at_25_c():
    parts = {"SILENT": [row(VOS, "µV", "VS = 2.5 V to 5.5 V, VCM = VS / 2", max=1)], **OFFSETS}
    assert order(triage(parts, point=LOW_SIDE))[:2] == ["OPA388", "SILENT"]


@pytest.mark.parametrize("ranking", ["weighted", "pareto"])
def test_the_scores_count_a_flattered_value_as_missing(ranking):
    from silkrein.parts.footprints.triage import triage_parts
    tables = [{"format": "kicad_mcp.electrical_characteristics/1", "mpn": m, "reviewed": True,
               "parameters": rows} for m, rows in OFFSETS.items()]
    res = triage_parts({"part_class": "opamp", "operating_point": LOW_SIDE, "priorities": [VOS],
                        "constraints": [{"field": VOS, "op": "<=", "value": 200, "unit": "uV"}]},
                       [{"mpn": m} for m in OFFSETS], electrical_characteristics=tables,
                       ranking=ranking, weights={VOS: 1.0})
    assert res["ok"], res
    assert order(res)[0] == "OPA388"
    cell = next(r for r in res["ranked"] if r["candidate"]["mpn"] == "OPA335")["attributes"][VOS]
    assert cell["missing"] and "the ambient it is given for may flatter it" in cell["note"]


@pytest.mark.parametrize(("quantity", "words", "point", "easy"), [
    ("dropout_voltage", "IOUT = 10 mA", {"load": Asked((0.3, 0.3))}, True),
    ("dropout_voltage", None, {"load": Asked((0.3, 0.3))}, True),
    ("rds_on", "VGS = 10 V", {"gate drive": Asked((4.5, 4.5))}, True),
    (VOS, "VS = 5 V", {"supply": Asked((1.8, 1.8))}, False),
    (VOS, None, {"supply": Asked((1.8, 1.8))}, False),
    (VOS, "VS = 5 V", {"supply": Asked((3.0, 5.5))}, True),     # a part of the project's range
    (VOS, "TA = 25°C", {"ambient": Asked((60, 60))}, True)])
def test_what_flatters_a_value(quantity, words, point, easy):
    [gap] = gaps(quantity, read_conditions(words), point).values()
    assert gap.level and gap.optimistic is easy


# --- #720: a computed loss --------------------------------------------------

def losses(curves, *, priorities=("power_loss",), other=100) -> dict:
    fets = [row("high_side_rds_on", "mΩ", typ=100), row("low_side_rds_on", "mΩ", typ=60)]
    tables = [{"format": "kicad_mcp.electrical_characteristics/1", "mpn": m, "reviewed": True,
               "parameters": [{**fets[0], "typ": high}, fets[1]]}
              for m, high in (("A", 100), ("B", other))]
    # what neither part states, so that the status leaves the order to the priorities
    unknown = ("switching_frequency", ">=", 1, "Hz")
    return run(spec("buck", unknown, point=POINT, priorities=list(priorities)),
               [part("A"), part("B")],
               {"A": pad(), "B": pad()}, curves=curves, electrical_characteristics=tables)


def test_a_loss_with_a_part_left_out_does_not_come_before_a_measured_one():
    res = losses(held(60, mpn="B"))
    watts = {m: entry(res, m)["thermal"]["loss"] for m in "AB"}
    assert (watts["A"]["method"], watts["B"]["method"]) == ("estimate", "curve")
    assert watts["A"]["watts"] < watts["B"]["watts"]
    assert order(res) == ["B", "A"]
    why = res["ranked"][0]["why_over_next"]
    assert "power_loss is less certain for A, which ranks after" in why
    assert "it is an estimate that leaves out part of the loss" in why


def test_two_estimates_say_that_they_are():
    res = losses(None, other=90)
    assert "for both it is an estimate that leaves out part of the loss" in \
        res["ranked"][0]["why_over_next"]


def test_a_junction_temperature_from_an_estimate_comes_after_one_from_a_curve():
    res = losses(held(60, mpn="B"), priorities=("junction_temperature",))
    a, b = (entry(res, m)["thermal"]["junction_c"]["nominal"] for m in "AB")
    assert a < b and order(res) == ["B", "A"]


# --- #720: the comparison page ----------------------------------------------

def test_the_comparison_says_what_would_put_the_other_ahead():
    tables = [{"format": "kicad_mcp.electrical_characteristics/1", "mpn": m, "reviewed": True,
               "parameters": OFFSETS[m]} for m in ("OPA335", "OPA388")]
    res = compare_parts(
        {"part_class": "opamp", "operating_point": LOW_SIDE, "priorities": [VOS],
         "constraints": [{"field": VOS, "op": "<=", "value": 200, "unit": "uV"}]},
        [{"mpn": "OPA335"}, {"mpn": "OPA388"}], electrical_characteristics=tables)
    [other] = [c for c in res["candidates"] if c["mpn"] == "OPA335"]
    assert other["why"][0].startswith("OPA388 is ahead because input offset voltage is less")
    assert "5 µV, cannot be held against 7.5 µV" in other["change"][0]


# --- #722: a page's header --------------------------------------------------

HEADER = "TJ = \u201340°C to 150°C, VIN = 12 V, unless otherwise noted."
CAPTION = "Figure 8-19. TPS62933 Efficiency, VOUT = 3.3 V, fSW = 1200 kHz, L = 2.2 µH"
AT_60 = {"input_voltage": q(12, "V"), "output_voltage": q(3.3, "V"),
         "load_current": q(.5, "A"), "ambient": q(60, "C")}


def read(label, caption=CAPTION, header=HEADER, differs=frozenset()):
    return conditions_of(label, [caption], header, set(), differs)


def test_a_range_in_the_header_is_not_the_curves():
    got = read("Vin=12V")
    assert set(got.measured_at) == {"freq", "vin", "vout"}
    assert "TJ = \u201340°C to 150°C" in got.text                    # the words are kept
    assert "vin" not in read("PFM", header="VIN = 4.5 V to 17 V, TA = 25°C").measured_at


@pytest.mark.parametrize("read_at", ["label", "caption", "header"])
def test_a_temperature_of_the_plot_or_one_in_the_header_still_counts(read_at):
    text = {"label": "Vin=12V", "caption": CAPTION, "header": HEADER}
    text[read_at] = f"TA = 60°C; {text[read_at]}" if read_at != "header" else "TA = 60°C"
    at = read(**text).measured_at["temperature"]
    assert (at["min"], at["max"]) == (60, 60)


@pytest.mark.parametrize("saved_before", [False, True])
def test_the_headers_range_shows_no_loss_at_the_projects_ambient(saved_before):
    got = read("Vin=12V")
    at = dict(got.measured_at)
    if saved_before:                # a file of before the fix has the range as the curve's
        at["temperature"] = {"min": -40, "max": 150, "unit": "degC"}
    file = held(92, vin=12, vout=3.3, label="Vin=12V", conditions=got.text, measured_at=at)
    limit = ("power_loss", "<=", .7, "W")
    res = run(spec("buck", limit, point=AT_60), [part("A", vin="17V")], {"A": pad()}, curves=file)
    e = entry(res, "A")
    assert e["thermal"]["loss"]["method"] == "curve"
    [c] = [c for c in e["evaluation"]["checks"] if c["field"] == "power_loss"]
    assert c["status"] == "marginal" and res["selection_ok"] is False
    assert "only the page's header gives a range" in c["note"]
    # one that a person gives for the curve itself is taken at its word
    own = held(92, vin=12, vout=3.3, measured_at={
        **got.measured_at, "temperature": asked(-40, 150, "C")})
    res = run(spec("buck", limit, point=AT_60), [part("A", vin="17V")], {"A": pad()}, curves=own)
    [c] = [c for c in entry(res, "A")["evaluation"]["checks"] if c["field"] == "power_loss"]
    assert c["status"] == "meets"
