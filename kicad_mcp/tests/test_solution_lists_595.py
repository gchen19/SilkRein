"""What a caller's list, a saved circuit and a limit do to a whole solution (#595)."""
from __future__ import annotations

import pytest
from silkroute.parts.footprints.solution.circuit import _role
from silkroute.parts.footprints.solution.stage import stage_of

from tests._solutions_595 import (
    CAPS,
    COILS,
    KNOWN,
    MODULE,
    PASSIVES,
    buck,
    compare,
    inductor,
    line,
    mlcc,
    module,
    part,
    q,
    spec,
)

BUCK = {"part": buck(), **KNOWN}
MOD = {"part": module(), **MODULE}


def with_parts(*entries, **more):
    return {**BUCK, "external_parts": list(entries), **more}


def with_circuit(*parts, **more):
    return {**BUCK, "application_circuit": {"part_number": "BUCK", "parts": [
        dict(zip(("ref", "type", "role", "value"), p, strict=False),
             **({"value_is_design_dependent": True} if p[4:] else {})) for p in parts]}, **more}


def one(candidate, asked=None, **more):
    return compare([candidate], asked, **more)["solutions"][0]


STAGE = [("L1", "inductor", "buck_inductor", "10uH"), ("CB", "capacitor", "bootstrap", "100nF"),
         ("C2", "capacitor", "output_bulk", "10uF")]
DIVIDER = [("R1", "resistor", "feedback_top", "52.3k", 1),
           ("R2", "resistor", "feedback_bottom", "10k", 1)]


# --- capacitors on a list ---------------------------------------------------

@pytest.mark.parametrize(("role", "key"), [("output_capacitor", "min_output_capacitance"),
                                           ("input_capacitor", "min_input_capacitance")])
def test_a_list_is_held_to_the_stated_minimum_below_the_assumed_target(role, key):
    # the tool's own ripple target asks for more, and hides nothing
    c = with_parts({"role": role, "part": mlcc("SMALL", "1µF", "25V", 0.01)}, **{
        key: q(3, "uF")})
    s = one(c)
    assert s["status"] == "fails"
    assert any("1 µF as printed, below 3 µF for the datasheet's minimum" in t for t in s["fails"])
    c["external_parts"][0]["qty"] = 4           # enough as printed, 4 x 0.5 µF in the circuit
    s = one(c)
    assert s["status"] == "marginal"
    assert any("needed are 3 µF" in t for t in s["not_shown"])


def test_a_stated_load_step_below_the_assumed_ripple_is_held_too():
    asked = spec(targets={"load_step": {"current": q(0.1, "A"), "deviation": q(100, "mV")}})
    c = with_parts({"role": "output_capacitor", "part": mlcc("TINY", "1µF", "25V", 0.01)})
    s = one(c, asked)
    assert any("for the load step" in t for t in s["fails"])
    assert any("nobody asked for" in t for t in s["notes"])


def test_a_target_that_cannot_be_worked_out_is_said():
    asked = spec(targets={"output_ripple": q(10, "mV")})
    s = one(MOD, asked)
    assert s["status"] == "marginal"
    assert any("output ripple asked for is not known" in t for t in s["not_shown"])


def test_a_value_beside_a_bare_part_number_counts():
    c = with_parts({"role": "inductor", "part": "SRN4018-100M", "value": "10uH",
                    "courtyard_mm2": 20, "height_mm": 1.8},
                   current_limit={"min": 1, "max": 2, "unit": "A"})
    s = one(c)
    assert s["sizing"]["inductance_h"] == pytest.approx(10e-6)
    assert any("current limit is 1 A, below the peak current" in t for t in s["fails"])
    assert line(s, "output_capacitor")["mpn"] == "CAP-10U"
    c = with_parts({"role": "output_capacitor", "part": "C-UNREAD", "value": "1uF"},
                   min_output_capacitance=q(5, "uF"))
    assert any("1 µF as printed" in t for t in one(c)["fails"])
    c = with_parts({"role": "feedback_top", "part": "RT", "value": "52.3k"},
                   {"role": "feedback_bottom", "part": "RB", "value": "10k"})
    assert any("sets 4.984 V" in t for t in one(c)["fails"])


def test_a_value_that_is_not_the_parts_is_said():
    s = one(with_parts({"role": "inductor", "part": COILS[0], "value": "4.7uH"}))
    assert any("said to be 4.7uH" in t for t in s["not_shown"])
    assert s["sizing"]["inductance_h"] == pytest.approx(10e-6)
    assert one(with_parts({"role": "inductor", "part": COILS[0], "value": "10uH"}))[
        "not_shown"] == []


# --- the frequency ----------------------------------------------------------

def test_a_frequency_the_part_does_not_run_at_is_said():
    asked = spec()
    asked["operating_point"]["frequency"] = q(2.1, "MHz")
    s = one(BUCK, asked)
    assert s["status"] == "marginal"
    assert any("430 kHz to 570 kHz" in t and "2.1 MHz" in t for t in s["not_shown"])
    asked["operating_point"]["frequency"] = q(500, "kHz")
    assert one(BUCK, asked)["status"] == "meets"


def test_a_list_whose_currents_cannot_be_checked_does_not_pass():
    c = with_parts({"role": "inductor", "part": COILS[0]}, part=buck(
        **{"Frequency - Switching": "200kHz ~ 2.2MHz"}))
    del c["switching_frequency"]
    assert any("currents of its switching stage are not known" in t for t in one(c)["not_shown"])


# --- the application circuit ------------------------------------------------

@pytest.mark.parametrize(("role", "ref"), [("input", "C1"), ("output", "C2")])
def test_a_design_dependent_bulk_capacitor_beside_a_fixed_small_one_is_sized(role, ref):
    other = {"input": ("C2", "capacitor", "output_bulk", "10uF"),
             "output": ("C1", "capacitor", "input_bulk", "10uF")}[role]
    c = with_circuit(*STAGE[:2], other, *DIVIDER,
                     (ref, "capacitor", f"{role}_bulk", "10uF", 1),
                     ("C3", "capacitor", f"{role}_hf_bypass", "0.1uF"))
    s = one(c)
    some = [x for x in s["parts"] if x["role"] == f"{role}_capacitor"]
    assert [(x["mpn"], x["from"], x["ref"]) for x in some] == [
        ("CAP-100N", "application circuit", "C3"), ("CAP-10U", "sized", ref)]
    # and without a part for it the totals say that they are lower bounds
    s = one(c, passives={**PASSIVES, "mlcc": CAPS[2:]})
    assert s["totals"]["cost_per_board"]["at_least"] is True


@pytest.mark.parametrize("name", ["enable_divider", "en_divider", "uvlo_divider",
                                  "pgood_divider", "battery_voltage_divider"])
def test_another_divider_is_not_the_feedback(name):
    s = one(with_circuit(*STAGE, ("C1", "capacitor", "input_bulk", "10uF"), *DIVIDER,
                         ("R3", "resistor", f"{name}_top", "100k"),
                         ("R4", "resistor", f"{name}_bottom", "24.9k")))
    assert s["fails"] == []
    assert line(s, "feedback_top")["mpn"] == "R-31K6"
    assert [x["ref"] for x in s["parts"] if x["role"] == "other"] == ["R3", "R4"]


@pytest.mark.parametrize(("kind", "said", "role"), [
    ("resistor", "fb_divider_top", "feedback_top"), ("resistor", "buck1_fb_bottom",
                                                     "feedback_bottom"),
    ("resistor", "vout_divider_upper", "feedback_top"),
    ("resistor", "output_voltage_divider_bottom", "feedback_bottom"),
    ("inductor", "input_filter", "other"), ("inductor", "emi_filter_inductor", "other"),
    ("inductor", "ferrite_bead", "other"), ("inductor", "input_lc_filter", "other"),
    ("inductor", "common_mode_choke", "other"), ("inductor", "output_filter_inductor", "inductor"),
    ("inductor", "buck_inductor", "inductor"), ("inductor", "boost inductor", "inductor"),
    ("inductor", "", "inductor"),
])
def test_roles(kind, said, role):
    assert _role(kind, said) == role


def test_a_filter_inductor_does_not_hide_a_failure():
    c = with_circuit(*STAGE, *DIVIDER, ("C1", "capacitor", "input_bulk", "10uF"),
                     ("L2", "inductor", "input_filter", "1uH"),
                     current_limit={"min": 1, "max": 2, "unit": "A"})
    s = one(c)
    assert any("current limit is 1 A, below the peak current" in t for t in s["fails"])
    assert line(s, "feedback_top")["mpn"] == "R-31K6"


def test_a_circuit_without_a_divider_gets_none_as_needed():
    c = with_circuit(*STAGE, ("C1", "capacitor", "input_bulk", "10uF"),
                     ("RSET", "resistor", "vset_program", "249k"))
    del c["feedback_voltage"]
    s = one(c)
    assert line(s, "feedback_top")["state"] == line(s, "feedback_bottom")["state"] == "unsure"
    assert s["totals"]["part_count"]["at_least"] is True
    assert not any("the divider sets" in t for t in s["notes"])
    # with the reference stated, there is one
    s = one({**c, "feedback_voltage": q(0.8, "V")})
    assert line(s, "feedback_top")["mpn"] == "R-31K6"


def test_a_shown_divider_without_a_known_reference_stays_on_the_list():
    c = with_circuit(*STAGE, *DIVIDER, part=part("BUCK", 0.5))
    del c["feedback_voltage"]
    s = one(c)
    assert (line(s, "feedback_top")["state"], line(s, "feedback_bottom")["state"]) == (
        "wanted", "wanted")


# --- the rectifier diode ----------------------------------------------------

def _diode(volts, amps):
    return {"role": "diode", "height_mm": 1, "courtyard_mm2": 5, "part": part("D", 0.05, **{
        "Voltage - DC Reverse (Vr) (Max)": volts, "Current - Average Rectified (Io)": amps})}


def _open_stage(*diodes, **more):
    known = {**KNOWN, "not_needed": ["compensation", "bypass"]}
    return {"part": buck(**{"Synchronous Rectifier": "No"}), **known,
            "external_parts": list(diodes), **more}


def test_a_listed_diode_is_held_to_its_voltage_and_current():
    # 13.2 V in; 2 A for the 75 % of the time that the switch is off
    assert one(_open_stage(_diode("20 V", "2A")))["status"] == "meets"
    fails = one(_open_stage(_diode("5 V", "200mA (DC)")))["fails"]
    assert any("reverse voltage of rectifier diode D is 5 V, below the 13.2 V" in t for t in fails)
    assert any("mean current of rectifier diode D is 200 mA, below the 1.5 A" in t for t in fails)
    s = one(_open_stage({"role": "diode", "value": "B340A"}))
    assert any("reverse voltage of rectifier diode is not known" in t for t in s["not_shown"])
    s = one(_open_stage(_diode("20 V", "1A"), _diode("5 V", "1A")))
    assert any("5 V, below" in t for t in s["fails"])
    assert any("several rectifier diodes" in t for t in s["not_shown"])


def test_a_diode_beside_a_switch_that_rectifies_is_held_to_the_voltage():
    s = one(with_parts(_diode("20 V", "200mA")))
    assert (s["fails"], s["not_shown"]) == ([], [])
    assert one(with_parts(_diode("5 V", "200mA")))["status"] == "fails"


def test_a_complete_list_needs_the_diode_and_holds_it():
    assert "your complete list has no rectifier diode" in one(
        _open_stage(parts_complete=True))["not_shown"]
    s = one(_open_stage(_diode("5 V", "2A"), parts_complete=True))
    assert any("5 V, below" in t for t in s["fails"])


# --- limits and the choice of parts -----------------------------------------

SMALL_COILS = [{**c, "courtyard_mm2": 20.0} for c in COILS]
BIG = mlcc("BIG-10U", "10µF", "25V", 0.01, package="1210 (3225 Metric)")


def test_a_limit_that_the_cheapest_parts_break_is_kept_with_others():
    given = {**PASSIVES, "inductor": SMALL_COILS}
    more = {**given, "mlcc": [BIG, *CAPS]}
    asked = spec(limits={"area_mm2": 80}, priorities=["area_mm2"])
    alone, both = one(BUCK, asked, passives=given), one(BUCK, asked, passives=more)
    assert alone["status"] == both["status"] == "meets"
    # the large one still goes where there is room for it
    cost = [s["totals"]["cost_per_board"]["value"] for s in (both, alone)]
    assert cost[0] <= cost[1]
    assert any("the limit on the summed courtyard area would be broken" in n
               for n in both["notes"])
    # without the limit the cheaper one stays
    assert line(one(BUCK, passives=more), "input_capacitor")["mpn"] == "BIG-10U"


@pytest.mark.parametrize("metric", ["part_count", "cost_per_board", "stock_boards"])
def test_the_other_limits_choose_again_too(metric):
    few = mlcc("CHEAP-SMALL", "4.7µF", "25V", 0.001)
    more = mlcc("DEAR-BIG", "47µF", "25V", 0.05)
    cheap_later = {**mlcc("OLD", "47µF", "25V", 0.0001), "product_status": "Not For New Designs"}
    scarce = {**mlcc("SCARCE", "10µF", "25V", 0.001), "quantity_available": 5000}
    some, limit = {"part_count": ([few, more], 5),
                   "cost_per_board": ([more, cheap_later], {"value": 3.25, "currency": "USD"}),
                   "stock_boards": ([scarce, CAPS[1]], 5000)}[metric]
    s = one(MOD, spec(limits={metric: limit}), passives={"mlcc": some})
    assert s["fails"] == []
    assert {x["mpn"] for x in s["parts"]} == {"MODULE", *{
        "part_count": ["DEAR-BIG"], "cost_per_board": ["OLD"], "stock_boards": ["CAP-10U"]}[metric]}
    if metric == "part_count":
        assert any("the limit on the part count would be broken" in n for n in s["notes"])


def test_a_limit_no_choice_keeps_fails():
    asked = spec(limits={"area_mm2": 40})
    given = {**PASSIVES, "inductor": SMALL_COILS, "mlcc": [BIG, *CAPS]}
    assert one(BUCK, asked, passives=given)["status"] == "fails"
    # a part of unknown area could be the one that does
    unknown = mlcc("ODD-10U", "10µF", "25V", 0.5, package="Module")
    s = one(MOD, spec(limits={"area_mm2": 20}), passives={"mlcc": [CAPS[1], unknown]})
    assert s["status"] == "marginal"
    assert any("input capacitor ODD-10U" in t for t in s["not_shown"])


def test_two_limits_that_no_mix_keeps_are_certain_to_fail():
    large = {**mlcc("LARGE", "10µF", "25V", 0.001), "courtyard_mm2": 50.0}
    dear = {**mlcc("DEAR", "10µF", "25V", 0.5), "courtyard_mm2": 2.0}
    asked = spec(limits={"area_mm2": 100, "cost_per_board": {"value": 4, "currency": "USD"}})
    s = one(MOD, asked, passives={"mlcc": [large, dear]})
    # one LARGE in a place takes two pieces, 100 mm² beside the module's 12
    assert s["status"] == "fails"
    assert "no choice of the parts given keeps every limit" in s["notes"]


def test_one_stock_serves_all_the_places_of_a_part():
    # enough for the input or for the output, and not for both
    short = {**mlcc("SHORT", "10µF", "25V", 0.001), "quantity_available": 1500}
    s = one(MOD, passives={"mlcc": [short, CAPS[1]]})
    assert s["status"] == "meets"
    assert {x["mpn"] for x in s["parts"]} == {"MODULE", "SHORT", "CAP-10U"}


def test_minimum_orders_above_every_stock_cover_nothing():
    a = {**CAPS[1], "quantity_available": 3000, "minimum_order_quantity": 4000}
    s = one(MOD, passives={"mlcc": [a]})
    assert any("no order for" in t and "minimum orders" in t for t in s["fails"])


def test_a_vendor_without_a_stock_figure_leaves_the_total_open():
    c = {**CAPS[1], "vendor_offers": [
        {**CAPS[1], "quantity_available": 100}, {**CAPS[1], "source": "lcsc",
                                                 "quantity_available": None}]}
    s = one(MOD, passives={"mlcc": [c]})
    assert s["status"] == "marginal"
    assert s["totals"]["stock_boards"]["unknown"] == ["input capacitor CAP-10U"]


def test_an_active_part_goes_before_a_cheaper_one_that_is_going_away():
    old = {**mlcc("OLD", "10µF", "25V", 0.001), "product_status": "Obsolete"}
    assert line(one(MOD, passives={"mlcc": [old, CAPS[1]]}), "output_capacitor")[
        "mpn"] == "CAP-10U"


def test_a_height_limit_goes_before_an_inductor_that_takes_an_overload():
    low = inductor("LOW", "10µH", "3 A", "5 A", "1.80mm", 0.3)
    s = one(BUCK, spec(limits={"height_mm": 3}), passives={**PASSIVES, "inductor": [
        low, COILS[1]]})
    assert line(s, "inductor")["mpn"] == "LOW"


def test_an_inductor_that_gets_too_hot_is_not_chosen():
    hot = inductor("HOT", "10µH", "6 A", "1 A", "1.80mm", 0.01)
    s = one(BUCK, passives={**PASSIVES, "inductor": [hot]})
    assert any("too little rms current" in n for n in line(s, "inductor")["notes"])


def test_a_boosts_step_goes_through_the_switch_and_its_loop_stops_at_the_zero():
    s = stage_of("boost", (2.5, 2.5), (5.0, 5.0), 1.0, 1e6, 1.0)
    # half of the inductor's current reaches the output: four times the energy
    farads, why = s.step_capacitance((1.0, 0.1), 10e-6, 1e9)
    assert farads == pytest.approx(10e-6 * 2 ** 2 / (2 * 2.5 * 0.1))
    assert "inductor" in why
    boost = part("UP", 0.5, **{
        "Voltage - Input (Min)": "2V", "Voltage - Input (Max)": "5V",
        "Voltage - Output (Min/Fixed)": "0.8V", "Voltage - Output (Max)": "15V",
        "Output Type": "Adjustable", "Frequency - Switching": "1MHz",
        "Synchronous Rectifier": "Yes"})
    asked = spec(targets={"load_step": {"current": q(0.5, "A"), "deviation": q(100, "mV")}})
    asked["operating_point"] |= {"input_voltage": q(2.5, "V"), "output_voltage": q(5, "V"),
                                 "load_current": q(1, "A")}
    c = {"part": boost, "kind": "boost", "external_parts": [
        {"role": "inductor", "part": inductor("L", "10µH", "9 A", "9 A", "2mm", 0.1)}]}
    # (1 - D)^2 R / (2 pi L) / 4 at 12 uH: 4.14 kHz, far below a tenth of 1 MHz
    assert any("crossover of 4.14" in t and "right-half-plane zero" in t
               for t in one(c, asked)["assumed"])


# --- areas ------------------------------------------------------------------

@pytest.mark.parametrize(("package", "outline"), [
    ('16-SOIC (0.295", 7.50mm Width)', 106.09), ('8-SOIC (0.209", 5.30mm Width)', 41.08)])
def test_a_wide_body_is_not_put_on_the_narrow_footprint(package, outline):
    wide = buck(**{"Supplier Device Package": package, "Package / Case": package})
    area = line(one({**BUCK, "part": wide}), "regulator")["area_mm2"]
    assert (area["value"], area["at_least"]) == (pytest.approx(outline), True)
    usual = '8-SOIC (0.154", 3.90mm Width)'
    narrow = buck(**{"Supplier Device Package": usual, "Package / Case": usual})
    area = line(one({**BUCK, "part": narrow}), "regulator")["area_mm2"]
    assert area["at_least"] is False
    assert "SOIC-8" in area["from"]


# --- what may not be stored -------------------------------------------------

def _files(folder):
    return "".join(p.read_text(encoding="utf-8") for p in sorted(folder.iterdir()))


def test_a_withheld_part_of_the_callers_list_leaves_nothing_in_the_files(tmp_path):
    coil = {**inductor("MOUSCOIL-77", "10µH", "6 A", "5 A", "1.80mm", 0.0123),
            "source": "mouser"}
    c = with_parts({"role": "inductor", "part": coil, "value": "MOUSCOIL-77", "ref": "L1"})
    r = compare([c], out_dir=tmp_path)
    assert r["ok"] is r["withheld_from_files"] is True
    assert line(r["live_view"]["solutions"][0], "inductor")["mpn"] == "MOUSCOIL-77"
    kept = _files(tmp_path) + str({k: v for k, v in r.items() if k != "live_view"})
    for secret in ("MOUSCOIL", "0.0123", "mouser"):
        assert secret not in kept
    assert "L1" in kept


def test_a_withheld_number_in_another_text_of_the_list_is_refused(tmp_path):
    coil = {**COILS[0], "mpn": "MOUSCOIL-77", "source": "mouser"}
    c = with_parts({"role": "other", "value": "beside mouscoil 77"})
    r = compare([c], passives={**PASSIVES, "inductor": [coil]}, out_dir=tmp_path)
    assert r["ok"] is False
    assert "a value has MOUSCOIL-77" in r["error"]
    assert list(tmp_path.iterdir()) == []


def test_a_cost_limit_in_another_currency_needs_no_price_in_it():
    euro = {"value": 2.5, "currency": "EUR"}
    bare = {k: [{**x, "unit_price": None, "price_breaks": []} for x in v]
            for k, v in PASSIVES.items()}
    c = {**BUCK, "part": buck(price=None)}
    s = one(c, spec(limits={"cost_per_board": euro}), passives=bare)
    assert s["totals"]["currency"] == "EUR"
    assert any("2.50 EUR is not shown to be kept" in t for t in s["not_shown"])
    theirs = {k: [{**x, "currency": "EUR", "source": "mouser"} for x in v]
              for k, v in PASSIVES.items()}
    r = compare([c], spec(limits={"cost_per_board": euro}), passives=theirs)
    assert r["ok"] is True
    live = r["live_view"]["solutions"][0]["totals"]
    assert (live["currency"], live["cost_per_board"]["value"]) == ("EUR", pytest.approx(0.246))


def test_an_error_in_what_is_saved_keeps_what_is_shown(monkeypatch):
    from silkroute.parts.footprints.solution import surface
    plain = surface._Call.compare

    def broken(self, candidates, passives, *, withheld):
        if withheld:
            msg = "no way to save it"
            raise ValueError(msg)
        return plain(self, candidates, passives, withheld=withheld)

    monkeypatch.setattr(surface._Call, "compare", broken)
    theirs = {**PASSIVES, "inductor": [{**c, "source": "mouser"} for c in COILS]}
    r = compare([BUCK], passives=theirs)
    assert (r["ok"], r["error"]) == (False, "no way to save it")
    assert r["live_view"]["solutions"][0]["name"] == "BUCK"


def test_a_list_short_of_a_target_nobody_stated_says_so_under_the_headline():
    small = with_parts({"role": "output_capacitor", "part": mlcc("SMALL", "1µF", "25V", 0.01)},
                       name="Listed")
    r = compare([{**BUCK, "name": "Sized"}, small])
    assert r["verdict"]["best"] == ["Listed"]           # nobody stated a ripple: cheaper wins
    [said] = r["warnings"]
    assert said.startswith("Listed: the output capacitors keep 521.3 nF")
    assert "nobody asked for, would take 6.338 µF" in said
    assert "521.3 nF" in r["verdict"]["notes"][0]
    assert compare([{**BUCK, "name": "Sized"}])["warnings"] == []
