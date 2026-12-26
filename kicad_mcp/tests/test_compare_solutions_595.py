"""Whole solutions compared (#595): cost, area and height with the parts around a regulator."""
from __future__ import annotations

import itertools
import json

import pytest

from tests._solutions_595 import (
    CAPS,
    COILS,
    KNOWN,
    MODULE,
    PASSIVES,
    RESISTORS,
    buck,
    compare,
    inductor,
    line,
    mlcc,
    module,
    part,
    q,
    solution,
    spec,
)

BUCK = {"part": buck(), **KNOWN}
MOD = {"part": module(), **MODULE}
#: With their footprints, so that every courtyard is known.
SHAPED = {**PASSIVES, "inductor": [{**c, "courtyard_mm2": 20.0} for c in COILS]}


def ways(values):
    return list(itertools.permutations(values))


# --- the issue's "Done when" ------------------------------------------------

def test_a_module_and_a_discrete_buck_at_500_boards():
    r = compare([BUCK, MOD], passives=SHAPED)
    b, m = solution(r, "BUCK"), solution(r, "MODULE")
    # 0.55 + 0.12 (the cheaper inductor) + 4 x 0.03 + 2 x 0.002 + 0.002
    assert b["totals"]["cost_per_board"] == {"value": pytest.approx(0.796), "at_least": False}
    assert b["totals"]["build_cost"]["value"] == pytest.approx(398)
    assert m["totals"]["cost_per_board"] == {"value": pytest.approx(3.32), "at_least": False}
    assert b["totals"]["height_mm"] == {"value": 4.0, "at_least": False,
                                        "part": "inductor COIL-TALL"}
    assert m["totals"]["height_mm"]["value"] == 1.45
    # courtyards: SOT-23-6, the inductor's, four 0805 and three 0402
    assert b["totals"]["area_mm2"] == {
        "value": pytest.approx(13.94 + 20 + 4 * 6.84 + 3 * 2.394), "at_least": False}
    assert m["totals"]["area_mm2"] == {"value": pytest.approx(12 + 4 * 6.84), "at_least": False}
    assert (b["totals"]["part_count"]["value"], m["totals"]["part_count"]["value"]) == (9, 5)
    # four capacitors a board of 100,000 in stock
    assert b["totals"]["stock_boards"] == {"value": 25_000, "at_most": False,
                                           "part": "input capacitor CAP-10U"}
    assert (b["status"], m["status"], r["verdict"]["best"]) == ("meets", "meets", ["BUCK"])
    assert line(m, "output_capacitor")["mpn"] == "CAP-10U"
    assert not any(x["role"] == "inductor" for x in m["parts"])


def test_a_height_limit_rejects_a_solution_for_its_inductor():
    only_tall = {**PASSIVES, "inductor": COILS[1:]}
    r = compare([BUCK, MOD], spec(limits={"height_mm": 3}), only_tall)
    b = solution(r, "BUCK")
    assert b["status"] == "fails"
    assert b["fails"] == ["inductor COIL-TALL is 4 mm high, above the limit of 3 mm"]
    assert r["order"][1]["rank"] is None
    assert r["order"][1]["why"] == ["Inductor COIL-TALL is 4 mm high, above the limit of 3 mm."]
    assert r["verdict"]["best"] == ["MODULE"]
    # with a low one on offer that one is taken, though it costs more
    b = solution(compare([BUCK], spec(limits={"height_mm": 3})), "BUCK")
    assert (b["status"], line(b, "inductor")["mpn"]) == ("meets", "COIL-LOW")


def test_an_unknown_area_is_unknown_and_not_zero():
    bare = [{k: v for k, v in c.items() if k != "parameters"} | {"parameters": {
        k: v for k, v in c["parameters"].items() if k != "Size / Dimension"}} for c in COILS]
    r = compare([BUCK], passives={**PASSIVES, "inductor": bare})
    b = solution(r, "BUCK")
    assert line(b, "inductor")["area_mm2"]["value"] is None
    assert b["totals"]["area_mm2"]["at_least"] is True
    assert b["totals"]["area_mm2"]["unknown"] == ["inductor COIL-TALL"]
    text = r["rows"]["Summed courtyard area"]["BUCK"]
    assert text.startswith("at least ")
    # a solution of which nothing is known has no figure at all
    r = compare([{"part": "MODULE-X", "kind": "module", "parts_complete": True}])
    s = solution(r, "MODULE-X")
    for name in ("area_mm2", "height_mm", "cost_per_board", "stock_boards"):
        assert s["totals"][name]["value"] is None, name
        assert r["rows"][{"area_mm2": "Summed courtyard area", "height_mm": "Height",
                          "cost_per_board": "Cost per board",
                          "stock_boards": "Stock"}[name]]["MODULE-X"] == "unknown"


# --- totals that are lower bounds -------------------------------------------

def test_a_lower_bound_can_break_a_limit_and_not_keep_one():
    # the inductor's outline only: 48.48 mm2 of courtyards and 16 mm2 of body
    keeps = solution(compare([BUCK], spec(limits={"area_mm2": 100})), "BUCK")
    assert keeps["status"] == "marginal"
    assert "at least 64.48 mm²" in keeps["not_shown"][0]
    assert "inductor COIL-TALL" in keeps["not_shown"][0]
    breaks = solution(compare([BUCK], spec(limits={"area_mm2": 50})), "BUCK")
    assert breaks["status"] == "fails"


def test_an_incomplete_solution_never_looks_cheapest():
    no_coil = {k: v for k, v in PASSIVES.items() if k != "inductor"}
    r = compare([BUCK, MOD], passives=no_coil)
    b = solution(r, "BUCK")
    assert b["totals"]["cost_per_board"]["at_least"] is True
    assert b["totals"]["cost_per_board"]["value"] < 1 < 3
    assert [o["mpn"] for o in r["order"]] == ["MODULE", "BUCK"]
    assert "not shown to meet everything" in r["order"][1]["why"][0]
    # both without a limit that the gap could break
    r = compare([BUCK, MOD], spec(limits={"stock_boards": 0}), no_coil)
    assert [o["mpn"] for o in r["order"]] == ["MODULE", "BUCK"]
    assert "complete, it may be lower or higher" in r["order"][1]["why"][0]


def test_two_incomplete_solutions_have_no_winner():
    r = compare([BUCK, {**BUCK, "name": "SAME", "part": buck("BUCK2", 0.1)}], passives={})
    assert r["verdict"]["best"] == []
    assert r["verdict"]["headline"].startswith("No solution comes first")


def test_a_height_that_is_no_maximum_does_not_keep_the_limit():
    flat = mlcc("FLAT", "10µF", "25V", 0.03, height=None)
    flat["parameters"]["Size / Dimension"] = "2.00mm x 1.25mm x 1.25mm"
    got = solution(compare([MOD], spec(limits={"height_mm": 2}), {"mlcc": [flat]}), "MODULE")
    assert got["status"] == "marginal"
    assert got["totals"]["height_mm"]["at_least"] is True


# --- buying -----------------------------------------------------------------

def test_leftovers_of_a_minimum_order_are_in_the_cost_and_said_apart():
    reel = inductor("REEL", "10µH", "6 A", "5 A", '0.071" (1.80mm)', 0.10)
    reel["minimum_order_quantity"] = 2000
    b = solution(compare([BUCK], passives={**PASSIVES, "inductor": [reel]}), "BUCK")
    coil = line(b, "inductor")["purchase"]
    assert (coil["need"], coil["buy_qty"], coil["leftover_qty"]) == (500, 2000, 1500)
    assert b["totals"]["of_which_leftover"] == pytest.approx(150)
    assert b["totals"]["of_which_leftover_per_board"] == pytest.approx(0.3)
    assert b["totals"]["cost_per_board"]["value"] == pytest.approx(0.676 + 0.4)
    assert b["totals"]["build_cost"]["value"] == pytest.approx(538)


def test_one_part_in_several_places_is_bought_once():
    cap = mlcc("CAP", "10µF", "25V", 0.05)
    cap["price_breaks"] = [{"qty": 1, "unit_price": 0.05}, {"qty": 2000, "unit_price": 0.01}]
    m = solution(compare([MOD], passives={"mlcc": [cap]}), "MODULE")
    # 1,000 in each of two places reach the price of 2,000
    assert m["totals"]["cost_per_board"]["value"] == pytest.approx(3.2 + 4 * 0.01)


def test_stock_is_counted_in_boards():
    few = {**CAPS[1], "quantity_available": 1900}
    m = solution(compare([MOD], passives={"mlcc": [few]}), "MODULE")
    assert m["totals"]["stock_boards"]["value"] == 475
    assert m["status"] == "fails"
    assert "output capacitor" in m["fails"][0] or "input capacitor" in m["fails"][0]
    assert "475 boards" in m["fails"][0]
    m = solution(compare([MOD], spec(limits={"stock_boards": 0}), {"mlcc": [few]}), "MODULE")
    assert m["status"] == "meets"


def test_an_unknown_stock_does_not_pass():
    none = {**CAPS[1], "quantity_available": None}
    m = solution(compare([MOD], passives={"mlcc": [none]}), "MODULE")
    assert m["status"] == "marginal"
    assert m["totals"]["stock_boards"]["at_most"] is True


def test_two_currencies_need_rates():
    euro = [{**c, "currency": "EUR"} for c in CAPS]
    r = compare([MOD], passives={"mlcc": euro})
    assert (r["ok"], r["reason"]) == (False, "currencies_not_comparable")
    r = compare([MOD], spec(currency={"base": "USD", "rates": {"EUR": 2}}), {"mlcc": euro})
    assert solution(r, "MODULE")["totals"]["cost_per_board"]["value"] == pytest.approx(3.44)
    r = compare([MOD], spec(limits={"cost_per_board": {"value": 5, "currency": "EUR"}}))
    assert "EUR" in r["error"]


def test_a_part_that_two_distributors_have_is_no_single_source():
    twice = [CAPS[1], {**CAPS[1], "source": "lcsc", "unit_price": 0.04}]
    for order in ways(twice):
        m = solution(compare([MOD], passives={"mlcc": list(order)}), "MODULE")
        assert m["totals"]["single_source"]["parts"] == ["regulator MODULE"]


def test_a_part_that_is_going_away_is_said():
    m = solution(compare([{**MOD, "part": {**module(), "product_status": "Obsolete"}}]),
                 "MODULE")
    assert "regulator MODULE is listed as Obsolete" in m["not_shown"]


# --- where a part is from ---------------------------------------------------

def test_the_callers_list_comes_before_the_circuit_and_that_before_the_sizing():
    circuit = {"ok": True, "extraction": {
        "part_number": "BUCK", "primary_part": "U1", "design_dependent_values": ["R1", "R2"],
        "parts": [
            {"ref": "U1", "type": "BUCK", "role": "regulator"},
            {"ref": "L1", "type": "inductor", "value": "22uH", "role": "buck_inductor"},
            {"ref": "C1", "type": "capacitor", "value": "10uF", "role": "input_bulk"},
            {"ref": "C5", "type": "capacitor", "value": "10nF", "role": "slow_start"},
            {"ref": "R1", "type": "resistor", "value": "10k", "role": "feedback_top"},
            {"ref": "R2", "type": "resistor", "value": "1k", "role": "feedback_bottom"}]}}
    known = {k: v for k, v in KNOWN.items() if k not in ("not_needed", "bootstrap_capacitance")}
    c = {"part": buck(), **known, "external_parts": [{"role": "inductor", "part": COILS[0]}]}
    b = solution(compare([c], application_circuits={"BUCK": circuit}), "BUCK")
    assert (line(b, "inductor")["mpn"], line(b, "inductor")["from"]) == ("COIL-LOW", "your list")
    assert line(b, "input_capacitor")["from"] == "application circuit"
    assert line(b, "output_capacitor")["from"] == "sized"
    assert line(b, "feedback_top")["from"] == "sized"       # the example's own output voltage
    assert line(b, "other")["ref"] == "C5"
    # the datasheet's circuit has no bootstrap or compensation part: none is asked after
    assert not {x["role"] for x in b["parts"]} & {"bootstrap", "compensation", "diode"}
    assert any("language model" in n for n in b["notes"])


@pytest.mark.parametrize(("circuit", "why"), [
    ({"ok": False, "error": "no figure"}, "failed extraction"),
    ({"part_number": "OTHER", "parts": [{"ref": "L1", "type": "inductor"}]}, "not of BUCK"),
    ({"part_number": "BUCK", "parts": []}, "no parts"),
    ("missing.json", "cannot be read"),
])
def test_a_circuit_that_does_not_fit_is_refused(circuit, why):
    r = compare([BUCK], application_circuits={"BUCK": circuit})
    assert r["ok"] is False
    assert why in r["error"]


def test_a_circuit_is_read_from_a_file(tmp_path):
    path = tmp_path / "circuit.json"
    path.write_text(json.dumps({"part_number": "BUCK", "parts": [
        {"ref": "C1", "type": "capacitor", "value": "10uF", "role": "input_bulk"}]}))
    b = solution(compare([BUCK], application_circuits={"BUCK": str(path)}), "BUCK")
    assert line(b, "input_capacitor")["from"] == "application circuit"
    path.write_text("{")
    r = compare([BUCK], application_circuits={"BUCK": str(path)})
    assert r["ok"] is False
    assert str(tmp_path) not in r["error"]


def test_what_may_be_needed_is_listed_as_unknown():
    b = solution(compare([{"part": buck(), "kind": "buck"}]), "BUCK")
    unsure = {x["role"] for x in b["parts"] if x["state"] == "unsure"}
    assert unsure == {"bootstrap", "compensation", "bypass"}
    assert b["totals"]["part_count"]["at_least"] is True
    assert b["totals"]["cost_per_board"]["at_least"] is True


def test_a_place_without_a_part_says_what_to_look_for():
    from silkrein.parts.footprints.triage import triage_parts
    b = solution(compare([BUCK], spec(limits={"height_mm": 3}), {}), "BUCK")
    coil = line(b, "inductor")
    assert coil["state"] == "wanted"
    found = triage_parts(coil["search"], COILS)
    # the other is too high
    assert [c["candidate"]["mpn"] for c in found["ranked"]] == ["COIL-LOW"]


def test_a_complete_list_is_not_added_to():
    c = {**BUCK, "parts_complete": True,
         "external_parts": [{"role": "inductor", "part": COILS[0]}]}
    b = solution(compare([c]), "BUCK")
    assert [x["role"] for x in b["parts"]] == ["regulator", "inductor"]
    assert "your complete list has no output capacitor" in b["not_shown"]


# --- certain failures -------------------------------------------------------

@pytest.mark.parametrize(("changed", "why"), [
    ({"part": buck(**{"Voltage - Input (Max)": "12V"})}, "highest input voltage is 12 V"),
    ({"part": buck(**{"Voltage - Input (Min)": "11V"})}, "needs 11 V of input"),
    ({"part": buck(**{"Current - Output": "1A"})}, "output current is 1 A"),
    ({"part": buck(**{"Voltage - Output (Max)": "3V"})}, "set up to 3 V"),
    ({"feedback_voltage": q(5, "V")}, "below its reference of 5 V"),
    ({"current_limit": {"min": 2.1, "max": 5, "unit": "A", "senses": "peak"}},
     "switch current limit is 2.1 A"),
    ({"kind": "boost"}, "a boost passes it through"),
    ({"kind": "inverting"}, "makes a negative output"),
    ({"external_parts": [{"role": "inductor", "part": inductor(
        "WEAK", "10µH", "2 A", "5 A", "1mm", 0.1)}]}, "saturation current of inductor WEAK"),
    ({"external_parts": [{"role": "inductor", "part": inductor(
        "HOT", "10µH", "5 A", "1 A", "1mm", 0.1)}]}, "rms current of inductor HOT"),
    ({"external_parts": [{"role": "input_capacitor", "part": mlcc(
        "LOWV", "10µF", "10V", 0.1)}]}, "input capacitor LOWV: it is rated 10 V"),
])
def test_what_cannot_work_fails(changed, why):
    b = compare([{**BUCK, **changed}])["solutions"][0]
    assert b["status"] == "fails"
    assert any(why in t for t in b["fails"]), b["fails"]


def test_a_negative_output_takes_an_inverting_stage():
    inv = part("INV", 0.8, **{
        "Voltage - Input (Min)": "3V", "Voltage - Input (Max)": "20V",
        "Voltage - Output (Min/Fixed)": "-1.2V", "Voltage - Output (Max)": "-15V",
        "Output Type": "Adjustable", "Frequency - Switching": "1MHz"})
    asked = spec()
    asked["operating_point"] |= {"output_voltage": q(-5, "V"), "load_current": q(0.5, "A")}
    s = solution(compare([{"part": inv, "kind": "inverting"}], asked), "INV")
    assert s["fails"] == []
    # input and output stand across the switch: 13.2 V + 5 V
    weak = {**inv, "parameters": {**inv["parameters"], "Voltage - Input (Max)": "17V"}}
    s = solution(compare([{"part": weak, "kind": "inverting"}], asked), "INV")
    assert "17 V, below the 18.2 V" in s["fails"][0]


def test_an_unknown_figure_of_the_regulator_is_open_and_not_a_pass():
    bare = buck()
    del bare["parameters"]["Current - Output"]
    b = solution(compare([{**BUCK, "part": bare}]), "BUCK")
    assert b["status"] == "marginal"
    assert "its output current is not known; the project needs 2 A" in b["not_shown"]


def test_an_adjustable_frequency_is_not_guessed():
    c = {k: v for k, v in BUCK.items() if k != "switching_frequency"}
    c["part"] = buck(**{"Frequency - Switching": "200kHz ~ 2.2MHz"})
    b = solution(compare([c]), "BUCK")
    assert "no frequency is given" in b["sizing"]["why_none"]
    assert line(b, "inductor")["state"] == "wanted"
    asked = spec()
    asked["operating_point"]["frequency"] = q(500, "kHz")
    assert solution(compare([c], asked), "BUCK")["sizing"]["lowest_frequency_hz"] == 500e3


# --- an LDO -----------------------------------------------------------------

def _ldo_asked():
    asked = spec()
    asked["operating_point"] |= {"input_voltage": {"min": 4.75, "max": 5.25, "unit": "V"},
                                 "load_current": q(0.2, "A")}
    return asked


LDO = part("LDO", 0.2, **{
    "Voltage - Input (Max)": "6V", "Voltage - Output (Min/Fixed)": "3.3V", "Output Type": "Fixed",
    "Current - Output": "300mA", "Voltage Dropout (Max)": "0.4V @ 300mA",
    "Supplier Device Package": "SOT-23-5"})


def test_an_ldo_needs_its_least_output_capacitor():
    s = solution(compare([{"part": LDO, "kind": "ldo"}], _ldo_asked()), "LDO")
    out = line(s, "output_capacitor")
    assert out["state"] == "wanted"
    assert "min_output_capacitance" in out["notes"][0]
    assert not {x["role"] for x in s["parts"]} & {"inductor", "feedback_top"}
    c = {"part": LDO, "kind": "ldo", "min_output_capacitance": q(1, "uF"),
         "min_input_capacitance": q(1, "uF")}
    s = solution(compare([c], _ldo_asked()), "LDO")
    assert s["status"] == "meets"
    # effective: a capacitor of 1 uF as printed is not enough
    small = {**c, "external_parts": [{"role": "output_capacitor", "part": mlcc(
        "ONE", "1µF", "10V", 0.01)}]}
    s = solution(compare([small], _ldo_asked()), "LDO")
    assert s["status"] == "marginal"
    assert any("the output capacitors keep" in t for t in s["not_shown"])


def test_an_ldos_headroom_is_held_to_its_dropout():
    asked = _ldo_asked()
    asked["operating_point"]["input_voltage"] = {"min": 3.5, "max": 5.25, "unit": "V"}
    s = solution(compare([{"part": LDO, "kind": "ldo"}], asked), "LDO")
    assert any("dropout voltage is up to 400 mV" in t and "200 mV" in t for t in s["not_shown"])


# --- order, input, files ----------------------------------------------------

def test_the_result_does_not_depend_on_any_order():
    first = None
    for cands in ways([BUCK, MOD, {**BUCK, "name": "TWIN"}])[::2]:
        turned = {k: list(reversed(v)) for k, v in PASSIVES.items()} if first else PASSIVES
        r = compare(list(cands), passives=turned)
        got = json.dumps({k: r[k] for k in ("verdict", "order", "solutions")})
        first = first or got
        assert got == first


@pytest.mark.parametrize(("bad", "why"), [
    ({"candidates": []}, "must be a list"),
    ({"candidates": [BUCK, BUCK]}, "one name"),
    ({"candidates": [{**BUCK, "kind": "charge pump"}]}, "kind must be one of"),
    ({"candidates": [{**BUCK, "feedback_voltage": 0.8}]}, "feedback_voltage"),
    ({"candidates": [{**BUCK, "current_limit": {"min": 3}}]}, "current_limit"),
    ({"candidates": [{**BUCK, "colour": "red"}]}, "colour"),
    ({"candidates": [{**BUCK, "internal": ["inductor"], "external_parts": [
        {"role": "inductor", "value": "10uH"}]}]}, "said not to be outside"),
    ({"asked": {**spec(), "build": None}}, "needs a build"),
    ({"asked": spec(build={"boards": 500, "qty_per_board": 2})}, "qty_per_board"),
    ({"asked": spec(limits={"height": 3})}, "height"),
    ({"asked": spec(limits={"cost_per_board": 3})}, "cost_per_board"),
    ({"asked": spec(limits={"cost_per_board": {"value": 3}})}, "currency"),
    ({"asked": spec(targets={"output_ripple": 20})}, "output_ripple"),
    ({"asked": spec(priorities=["price"])}, "price"),
    ({"passives": {"capacitors": CAPS}}, "passives"),
    ({"passives": {"inductor": [{"parameters": {}}]}}, "mpn"),
    ({"passives": {"mlcc": [{"mpn": "C", "parameters": "10uF"}]}}, "parameters is no dict"),
    ({"passives": {"mlcc": [{"mpn": "C", "unit_price": float("nan")}]}}, "nan is no number"),
    ({"candidates": [{**BUCK, "part": {**buck(), "vendor_offers": ["digikey"]}}]}, "no dict"),
    ({"application_circuits": {"NOBODY": {}}}, "NOBODY"),
    ({"name": "../up"}, "letters"),
])
def test_bad_input_is_refused_with_its_place(bad, why):
    r = compare(**{"candidates": [BUCK], **bad})
    assert r["ok"] is False
    assert why in r["error"]


def test_the_files_have_the_solutions_and_escape_texts(tmp_path):
    evil = {**BUCK, "name": "<script>alert(1)</script>"}
    r = compare([evil, MOD], out_dir=tmp_path)
    page = (tmp_path / "solution_comparison.html").read_text(encoding="utf-8")
    assert "<script>alert" not in page
    assert "Summed courtyard area" in page
    assert "It is not the area the solution takes on a board" in page
    assert "Curves" not in page
    saved = json.loads((tmp_path / "solution_comparison.json").read_text(encoding="utf-8"))
    assert saved["schema"] == "kicad_mcp.solution_comparison/1"
    assert saved["solutions"] == r["solutions"]
    assert set(r["files"]) == {"html", "csv", "json"}


def test_a_saved_solution_comparison_is_no_part_selection(tmp_path):
    from silkrein.parts.footprints.compare.selection import record_selection
    r = compare([BUCK, MOD], out_dir=tmp_path)
    got = record_selection(r["files"]["json"], "BUCK", project_path=tmp_path / "x.kicad_pro",
                           refs=["U1"], decided_by="a test")
    assert got["ok"] is False


# --- Mouser's data ----------------------------------------------------------

def _files(folder):
    return "".join(p.read_text(encoding="utf-8") for p in sorted(folder.iterdir()))


def test_mouser_data_reaches_the_result_and_no_file(tmp_path):
    secret = {**inductor("SECRET-COIL", "10µH", "6 A", "5 A", '0.071" (1.80mm)', 0.0123),
              "source": "mouser"}
    r = compare([BUCK, MOD], passives={**PASSIVES, "inductor": [secret]}, out_dir=tmp_path)
    assert r["withheld_from_files"] is True
    live = next(s for s in r["live_view"]["solutions"] if s["name"] == "BUCK")
    assert line(live, "inductor")["mpn"] == "SECRET-COIL"
    # what is saved was worked out without it: no inductor, so a lower bound
    assert line(solution(r, "BUCK"), "inductor")["state"] == "wanted"
    assert solution(r, "BUCK")["totals"]["cost_per_board"]["at_least"] is True
    text = _files(tmp_path)
    assert "SECRET" not in text
    assert "0.0123" not in text
    assert "mouser" not in text.lower()


def test_a_regulator_that_only_mouser_lists_is_left_out_of_the_files(tmp_path):
    hidden = {**BUCK, "part": {**buck("HIDDEN"), "source": "mouser"}}
    r = compare([hidden, MOD], out_dir=tmp_path)
    assert [s["name"] for s in r["solutions"]] == ["MODULE"]
    assert "HIDDEN" not in _files(tmp_path)
    for more in ({"title": "HIDDEN or not"}, {"name": "hidden"}):
        r = compare([hidden, MOD], out_dir=tmp_path / "b", **more)
        assert r["ok"] is False
        assert not (tmp_path / "b").exists()
    r = compare([hidden], out_dir=tmp_path / "c")
    assert r["ok"] is True
    assert "nothing was written" in r["warnings"][0]
    assert not (tmp_path / "c").exists()


def test_a_name_does_not_carry_a_withheld_part_number_into_a_file(tmp_path):
    secret = {**COILS[0], "mpn": "SECRET-COIL", "source": "mouser"}
    c = {**BUCK, "name": "buck with SECRET-COIL",
         "external_parts": [{"role": "inductor", "part": secret, "value": "10uH"}]}
    r = compare([c, MOD], out_dir=tmp_path)
    assert r["ok"] is False
    assert list(tmp_path.iterdir()) == []


def test_resistors_are_chosen_by_value():
    b = solution(compare([BUCK], passives={**PASSIVES, "resistor": RESISTORS[:1]}), "BUCK")
    assert line(b, "feedback_bottom")["mpn"] == "R-10K"
    top = line(b, "feedback_top")
    assert (top["state"], top["value"]) == ("wanted", "31.6kΩ")


# --- the MCP tool -----------------------------------------------------------

def test_the_tool_passes_everything_on(tmp_path):
    from silkrein.server.tools.part_selection import compare_solutions
    r = compare_solutions(spec(), [BUCK, MOD], passives=PASSIVES, out_dir=str(tmp_path),
                          name="two", title="Two ways to 3.3 V")
    assert r["verdict"]["best"] == ["BUCK"]
    assert "courtyard of SOT-23-6" in line(solution(r, "BUCK"), "regulator")["area_mm2"]["from"]
    assert "Two ways to 3.3 V" in (tmp_path / "two.html").read_text(encoding="utf-8")


def test_a_circuits_file_stays_in_the_workspace(tmp_path, monkeypatch):
    from silkrein.core.path_policy import guard_kwargs
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()
    (tmp_path / "secret.json").write_text("{}")
    asked = {"application_circuits": {"BUCK": str(tmp_path / "secret.json")}}
    with pytest.raises(ValueError, match=r"outside|escapes"):
        guard_kwargs(asked, "compare_solutions")
    saved = {"application_circuits": {"BUCK": {"part_number": "BUCK", "parts": []}}}
    guard_kwargs(saved, "compare_solutions")
    assert saved["application_circuits"]["BUCK"]["part_number"] == "BUCK"


# --- the caller's own figures on a part that two vendors list ----------------

OWN = {"effective_capacitance": {"value": 9.5, "unit": "uF", "at": q(25, "V")},
       "height_mm": 1.0, "courtyard_mm2": 4.0}


def _offers(*own, sources=("digikey", "lcsc")):
    return {"mlcc": [{**mlcc("SAME", "10µF", "25V", 0.05, code="Y5V", height="", source=source),
                      **more} for source, more in zip(sources, own, strict=True)]}


def _small(passives, **more):
    asked = spec(limits={"height_mm": 2, "area_mm2": 25, "part_count": 4})
    return compare([{**MODULE, "part": module()}], asked, passives, **more)


@pytest.mark.parametrize("own", [(OWN, OWN), (OWN, {}), ({}, OWN),
                                 ({"height_mm": 1.0}, {**OWN, "height_mm": 1})])
def test_a_second_vendor_does_not_lose_the_callers_figures(own):
    alone = solution(_small(_offers(OWN, sources=("digikey",))), "MODULE")
    assert alone["status"] == "meets"
    both = solution(_small(_offers(*own)), "MODULE")
    assert both["status"] == "meets", both
    for metric in ("cost_per_board", "area_mm2", "height_mm", "part_count"):
        assert both["totals"][metric]["value"] == alone["totals"][metric]["value"]


def test_two_records_that_say_different_things_of_a_part_are_refused():
    res = _small(_offers(OWN, {**OWN, "height_mm": 1.2}))
    assert res["ok"] is False
    assert "SAME" in res["error"]
    assert "height_mm" in res["error"]


def test_the_callers_figures_outlive_a_record_that_is_not_kept(tmp_path):
    res = _small(_offers({}, OWN, sources=("digikey", "mouser")), out_dir=tmp_path)
    assert res["withheld_from_files"] is True
    assert [s["status"] for s in res["live_view"]["solutions"]] == ["meets"]
    assert solution(res, "MODULE")["status"] == "meets"
