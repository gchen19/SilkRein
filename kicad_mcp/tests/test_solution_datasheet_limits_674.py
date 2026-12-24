"""What a converter's datasheet says goes before the tool's own formulas (#674, #676), and
first place by default is called that (#679). The converter has the figures of the TPS562201."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.solution.stage import stage_of

from tests._solutions_595 import (
    CAPS,
    KNOWN,
    MODULE,
    RESISTORS,
    buck,
    compare,
    inductor,
    line,
    module,
    part,
    q,
    solution,
    spec,
)

WIDE = {"operating_point": {
    "input_voltage": {"min": 9, "max": 14, "unit": "V"}, "output_voltage": q(3.3, "V"),
    "load_current": q(2, "A")}}
COILS = [inductor(f"L{v}", f"{v}µH", "8 A", "6 A", "2.00mm", 0.2) for v in ("3.3", "4.7", "10")]
ALL = {"inductor": COILS, "mlcc": CAPS, "resistor": RESISTORS}
C = {**KNOWN, "part": buck("CONV", **{"Current - Output": "2A"}),
     "switching_frequency": q(580, "kHz"), "current_limit": {"min": 2.4, "max": 4, "unit": "A"}}
RANGE = {"inductance_range": {"min": 3.3, "max": 4.7, "unit": "uH"}}
FIXED = {"external_parts": [{"role": "inductor", "part": COILS[0]}]}


def one(changed, asked=None, passives=ALL):
    return solution(compare([{**C, **changed}], asked or spec(**WIDE), passives), "CONV")


def limit(least, senses=None, most=4):
    return {"current_limit": {"min": least, "max": most, "unit": "A",
                              **({"senses": senses} if senses else {})}}


# --- #674: peak or valley ---------------------------------------------------

def test_a_valley_limit_lets_a_part_carry_the_load_below_the_peak():
    assert one({**FIXED, **limit(2.4, "valley")})["status"] == "meets"
    s = one({**FIXED, **limit(2.4, "peak")})
    assert s["status"] == "fails"
    assert any("2.4 A, below the peak current of 2.8" in t for t in s["fails"]), s["fails"]


def test_a_limit_of_a_kind_not_said_is_open_only_between_the_two_currents():
    s = one({**FIXED, **limit(2.4)})
    assert (s["status"], s["fails"]) == ("marginal", [])
    said = next(t for t in s["not_shown"] if "current limit" in t)
    assert "current_limit.senses" in said and "valley current of" in said
    assert one({**FIXED, **limit(3)})["status"] == "meets"
    assert any("and the valley current" in t for t in one({**FIXED, **limit(1.2)})["fails"])


def test_a_valley_limit_below_the_valley_fails():
    s = one({**FIXED, **limit(1.2, "valley")})
    assert any("1.2 A, below the valley current of" in t for t in s["fails"])


def test_a_listings_limit_does_not_say_its_kind():
    c = {**C, **FIXED, "part": buck("CONV", **{"Current - Output": "2.4A (Switch)"})}
    del c["current_limit"]
    s = solution(compare([c], spec(**WIDE), ALL), "CONV")
    assert not any("switch current limit" in t for t in s["fails"])


def test_the_valley_is_highest_where_the_ripple_is_least():
    s = stage_of("buck", (12, 12), (3.3, 3.3), 2.0, 400e3, 1.0, 600e3)
    swing = 3.3 * (1 - 3.3 / 12) / (600e3 * 4e-6)
    assert s.valley(4e-6) == pytest.approx(2 - swing / 2)
    assert s.peak(4e-6) > 2 + swing / 2


def test_an_overload_reaches_the_ripple_above_a_valley_limit():
    """4 A at the valley and 1.6 A of ripple: a coil that saturates at 5 A does for a peak
    limit of 4 A, and not for this one."""
    short = {"external_parts": [{"role": "inductor", "part": inductor(
        "L5A", "3.3µH", "5 A", "6 A", "2.00mm", 0.2)}]}
    assert one({**short, **limit(3, "peak")})["status"] == "meets"
    s = one({**short, **limit(3, "valley")})
    assert any("the ripple above it, together" in t for t in s["not_shown"]), s["not_shown"]


@pytest.mark.parametrize("bad", ["middle", 3, ["peak"]])
def test_another_kind_of_limit_is_refused(bad):
    got = compare([{**C, "current_limit": {"min": 2, "unit": "A", "senses": bad}}])
    assert got["ok"] is False and "peak, valley" in got["error"]


# --- #676: the datasheet's range --------------------------------------------

def test_without_a_range_the_figure_is_called_a_calculation():
    s = one(limit(5, "peak", 6), passives={})
    x = line(s, "inductor")
    assert x["value"] == "7.248 µH or more"
    assert any("inductance_range" in n for n in x["notes"])


def test_the_sizing_and_its_search_stay_inside_the_range():
    s = one({**RANGE, **limit(2.4, "valley")}, passives={})
    x = line(s, "inductor")
    assert x["value"] == "3.3 µH to 4.7 µH"
    size = next(c for c in x["search"]["constraints"] if c["field"] == "inductance")
    assert (size["op"], size["value"]) == ("range", pytest.approx([3.3e-6, 4.7e-6]))
    assert any("which it does not allow" in n for n in x["notes"])
    assert not any("ripple current of 30%" in t for t in s["assumed"])
    assert s["sizing"]["ripple_current_a"] == pytest.approx(
        3.3 * (1 - 3.3 / 14) / (580e3 * 3.3e-6 * 0.8), rel=1e-3)


def test_only_an_inductor_of_the_range_is_taken():
    s = one({**RANGE, **limit(2.4, "valley")})
    assert line(s, "inductor")["mpn"] in ("L3.3", "L4.7")
    assert s["status"] == "meets"
    s = one({**RANGE, **limit(2.4, "valley")}, passives={**ALL, "inductor": COILS[2:]})
    assert line(s, "inductor")["state"] == "wanted"


def test_a_ripple_that_is_asked_for_and_not_allowed_is_open():
    asked = spec(**WIDE, targets={"inductor_ripple_pct": 30})
    s = one({**RANGE, **limit(2.4, "valley")}, asked)
    assert any("above the 30% asked for" in t for t in s["not_shown"])


def test_a_range_above_and_around_the_calculated_value():
    up = {"inductance_range": {"min": 10, "max": 15, "unit": "uH"}, **limit(5, "peak", 6)}
    assert line(one(up, passives={}), "inductor")["value"] == "10 µH to 15 µH"
    around = {"inductance_range": {"min": 4.7, "max": 15, "unit": "uH"}, **limit(5, "peak", 6)}
    s = one(around, passives={})
    assert line(s, "inductor")["value"] == "7.248 µH to 15 µH"
    assert any("ripple current of 30%" in t for t in s["assumed"])
    most = {"inductance_range": {"max": 4.7, "unit": "uH"}, **limit(2.4, "valley")}
    assert line(one(most, passives={}), "inductor")["value"] == "4.7 µH"


def test_a_given_inductor_outside_the_range_is_open():
    c = {**RANGE, "external_parts": [{"role": "inductor", "part": COILS[2]}],
         **limit(5, "peak", 6)}
    s = one(c)
    assert any("outside of the 3.3 µH to 4.7 µH that the datasheet allows" in t
               for t in s["not_shown"]), s["not_shown"]
    assert one({**c, "external_parts": FIXED["external_parts"]})["status"] == "meets"


def test_the_output_capacitors_as_printed_stay_inside_their_range():
    base = {**FIXED, **limit(2.4, "valley")}
    caps = {**ALL, "mlcc": [CAPS[1], CAPS[2]]}              # 10 µF each
    few = {**base, "output_capacitance_range": {"min": 20, "max": 68, "unit": "uF"}}
    more = {**base, "output_capacitance_range": {"min": 40, "max": 68, "unit": "uF"}}
    # three keep enough for the ripple, and the datasheet asks for four
    assert [line(one(c, passives=caps), "output_capacitor")["qty"] for c in (few, more)] == [3, 4]
    tight = spec(**WIDE, targets={"output_ripple": q(2, "mV")})
    s = one(few, tight, caps)
    assert line(s, "output_capacitor")["state"] == "wanted"
    assert any("outside of what the datasheet allows" in n
               for n in line(s, "output_capacitor")["notes"])
    own = {**few, "external_parts": [*FIXED["external_parts"], {
        "role": "output_capacitor", "part": CAPS[1], "qty": 9}]}
    assert any("90 µF as printed, outside of the 20 µF to 68 µF" in t
               for t in one(own)["not_shown"])


def test_a_ripple_nobody_asked_for_gives_way_to_the_range_and_is_named():
    c = {**FIXED, **limit(2.4, "valley"),
         "output_capacitance_range": {"max": 10, "unit": "uF"}}
    s = one(c, passives={**ALL, "mlcc": [CAPS[1], CAPS[2]]})
    assert line(s, "output_capacitor")["qty"] == 1
    assert s["fails"] == s["not_shown"] == []
    assert any("an output ripple of 33 mV, which nobody asked for" in n for n in s["notes"])


# --- #679: first by default -------------------------------------------------

COIL = {"role": "inductor", "part": COILS[0], "courtyard_mm2": 20.0}
BIG = {**C, "external_parts": [COIL], **limit(3, "peak"), "courtyard_mm2": 200.0}
SMALL = {**MODULE, "part": module()}
AREA = {**WIDE, "priorities": ["area_mm2"]}


def test_the_headline_says_when_a_smaller_one_only_lacks_a_figure():
    small = {k: v for k, v in SMALL.items() if k != "courtyard_mm2"}
    got = compare([BIG, small], spec(**AREA), ALL)
    big, little = (solution(got, n)["totals"]["area_mm2"] for n in ("CONV", "MODULE"))
    assert not big["at_least"], big
    assert little["at_least"] and little["value"] < big["value"]
    v = got["verdict"]
    assert v["best"] == ["CONV"]
    assert "may be only because" in v["headline"] and "MODULE (at least" in v["headline"]
    assert v["notes"][0].startswith("To settle the summed courtyard area, find it for MODULE:")


def test_a_known_total_that_wins_needs_no_such_remark():
    got = compare([BIG, SMALL], spec(**AREA), ALL)
    assert got["verdict"]["best"] == ["MODULE"]
    assert "may be only" not in got["verdict"]["headline"]


def test_a_linear_regulator_with_much_heat_is_not_shown_to_do():
    ldo = {"kind": "ldo", "min_output_capacitance": q(1, "uF"), "not_needed": ["input_capacitor"],
           "part": part("LIN", 0.2, **{
               "Voltage - Input (Max)": "20V", "Voltage - Output (Min/Fixed)": "3.3V",
               "Output Type": "Fixed", "Current - Output": "3A",
               "Voltage Dropout (Max)": "1.5V @ 3A", "Supplier Device Package": "TO-263"})}
    s = solution(compare([ldo], spec(**WIDE)), "LIN")
    assert any("21.4 W into heat" in t for t in s["not_shown"])
    cool = {"operating_point": {**WIDE["operating_point"], "load_current": q(100, "mA")}}
    s = solution(compare([ldo], spec(**cool)), "LIN")
    assert any("into heat" in t for t in s["notes"])
    assert not any("into heat" in t for t in s["not_shown"])
