"""The sizing behind ``compare_solutions`` (#595), against figures worked out by hand."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from silkroute.parts.footprints.solution.choose import e96
from silkroute.parts.footprints.solution.circuit import read_circuit, read_value
from silkroute.parts.footprints.solution.derating import class_two_share, effective
from silkroute.parts.footprints.solution.stage import cannot, stage_of

from tests._solutions_595 import (
    CAPS,
    KNOWN,
    MODULE,
    buck,
    compare,
    inductor,
    line,
    mlcc,
    module,
    q,
    solution,
    spec,
)

# --- the stage --------------------------------------------------------------

def test_a_bucks_ripple_is_worst_at_the_highest_input_and_lowest_frequency():
    s = stage_of("buck", (10.8, 13.2), (3.3, 3.3), 2.0, 430e3, 1.0)
    swing = 3.3 * (1 - 3.3 / 13.2) / (430e3 * 8e-6)
    assert s.ripple(8e-6) == pytest.approx(swing)
    assert s.peak(8e-6) == pytest.approx(2 + swing / 2)
    assert s.rms(8e-6) == pytest.approx(math.sqrt(4 + swing ** 2 / 12))
    assert s.inductance(swing) == pytest.approx(8e-6)
    assert s.output_capacitance(0.033, 8e-6) == pytest.approx(swing / (8 * 430e3 * 0.033))
    # the input ripple is worst where the duty is nearest to one half
    duty = 3.3 / 10.8
    assert s.input_capacitance(0.2, 8e-6) == pytest.approx(
        2 * duty * (1 - duty) / (430e3 * 0.2))


def test_a_boosts_ripple_is_worst_at_half_the_output_and_its_current_at_the_lowest_input():
    s = stage_of("boost", (2.0, 4.5), (5.0, 5.0), 1.0, 1e6, 0.8)
    assert s.ripple(1e-6) == pytest.approx(2.5 * 0.5 / (1e6 * 1e-6))
    assert s.mean == pytest.approx(5 / (2 * 0.8))
    assert s.output_capacitance(0.05, 1e-6) == pytest.approx(0.6 / (1e6 * 0.05))
    # (1 - D)^2 R / (2 pi L) at the lowest input
    assert s.zero(1e-6) == pytest.approx(0.4 ** 2 * 5 / (2 * math.pi * 1e-6))


def test_an_inverting_stage_carries_input_and_output_current():
    s = stage_of("inverting", (5.0, 5.0), (5.0, 5.0), 1.0, 1e6, 1.0)
    assert s.mean == pytest.approx(2.0)
    assert s.ripple(1e-6) == pytest.approx(2.5)
    assert s.diode() == (10.0, 1.0)


def test_a_buck_boost_is_sized_for_both_of_its_modes():
    s = stage_of("buck_boost", (2.5, 5.5), (3.3, 3.3), 1.0, 1e6, 0.9)
    assert {p.mode for p in s.points} == {"buck", "boost"}
    assert s.mean == pytest.approx(3.3 / (2.5 * 0.9))


def test_a_load_step_is_held_by_the_loop_or_by_the_inductor():
    s = stage_of("buck", (12.0, 12.0), (3.3, 3.3), 3.0, 500e3, 1.0)
    farads, why = s.step_capacitance((1.0, 0.1), 10e-6, 50e3)
    assert farads == pytest.approx(1 / (2 * math.pi * 50e3 * 0.1))
    assert "crossover" in why
    # a fast loop does not help against the energy in a large inductor
    farads, why = s.step_capacitance((3.0, 0.1), 47e-6, 500e3)
    assert farads == pytest.approx(47e-6 * 9 / (2 * 3.3 * 0.1))
    assert "load drops" in why


@pytest.mark.parametrize(("kind", "vin", "vout", "word"), [
    ("buck", (3.0, 5.0), (3.3, 3.3), "a buck cannot"),
    ("boost", (3.0, 5.5), (5.0, 5.0), "passes it through"),
    ("ldo", (3.3, 5.0), (3.3, 3.3), "an LDO cannot"),
    ("buck_boost", (3.0, 5.5), (5.0, 5.0), None), ("inverting", (3.0, 5.5), (5.0, 5.0), None),
])
def test_what_a_topology_cannot_do(kind, vin, vout, word):
    got = cannot(kind, vin, vout)
    assert got is None if word is None else word in got


# --- capacitors under bias --------------------------------------------------

def test_the_assumed_bias_loss():
    assert class_two_share(0, 0.2) == 1
    assert class_two_share(1, 0.2) == pytest.approx(0.2)
    shares = [class_two_share(v / 10, 0.2) for v in range(11)]
    assert shares == sorted(shares, reverse=True)
    e = effective(mlcc("C", "10µF", "10V", 0.1), 5, None, 0.2)
    assert e.farads == pytest.approx(10e-6 * 0.9 * 0.85 * class_two_share(0.5, 0.2))
    assert e.assumed == ("the DC bias loss of C",)


def test_a_makers_curve_replaces_the_assumption_and_is_not_drawn_on():
    c = {**mlcc("C", "10µF", "10V", 0.1),
         "dc_bias_curve": {"unit": "V", "points": [[5, 0.6], [0, 1.0]]}}
    e = effective(c, 2.5, None, 0.2)
    assert e.farads == pytest.approx(10e-6 * 0.9 * 0.85 * 0.8)
    assert e.assumed == ()
    assert effective(c, 6, None, 0.2).farads is None
    c["dc_bias_curve"]["points"] = [[0, 100], [5, 60]]
    with pytest.raises(ValueError, match="percentage"):
        effective(c, 2.5, None, 0.2)


def test_a_stated_effective_capacitance_holds_up_to_its_voltage():
    c = {**mlcc("C", "10µF", "10V", 0.1), "effective_capacitance": {
        "value": 6, "unit": "uF", "at": q(3.3, "V")}}
    assert effective(c, 3.3, None, 0.2).farads == pytest.approx(6e-6)
    later = effective(c, 5, None, 0.2)
    assert later.farads < 6e-6
    assert any("3.3 V" in t for t in later.assumed)


def test_class_one_keeps_its_value():
    e = effective(mlcc("C", "1nF", "50V", 0.1, code="C0G, NP0"), 50, None, 0.2)
    assert e.farads == pytest.approx(1e-9 * 0.9 * 0.99)
    assert e.assumed == ()


@pytest.mark.parametrize(("change", "ambient", "why"), [
    ({"Temperature Coefficient": "-"}, None, "dielectric"),
    ({"Temperature Coefficient": "Y5V"}, (-40, 60), "does not cover"),
    ({"Voltage - Rated": "4V"}, None, "rated 4 V"),
    ({"Voltage - Rated": "-"}, None, "rated voltage"),
])
def test_what_is_not_known_of_a_capacitor_gives_no_figure(change, ambient, why):
    e = effective(mlcc("C", "10µF", "10V", 0.1, **change), 5, ambient, 0.2)
    assert e.farads is None
    assert why in e.why


# --- values and roles from a circuit ----------------------------------------

@pytest.mark.parametrize(("text", "kind", "value"), [
    ("4.7uH", "inductor", 4.7e-6), ("4k7", "resistor", 4700), ("100k", "resistor", 1e5),
    ("0", "resistor", 0), ("10 kΩ", "resistor", 1e4), ("0.1µF", "capacitor", 1e-7),
    ("B340A", "capacitor", None), (None, "inductor", None), ("10uF", "inductor", None),
])
def test_values(text, kind, value):
    got = read_value(text, kind)
    assert got == (None if value is None else pytest.approx(value))


def test_counts_and_roles():
    parts, about = read_circuit({"spec": {"part_number": "X1", "parts": [
        {"ref": "C4", "type": "capacitor", "value": "3x22uF", "role": "output_bulk"},
        {"ref": "C1", "type": "capacitor", "value": "10uF", "role": "input_bypass"},
        {"ref": "C3", "type": "capacitor", "value": "1uF", "role": "vcc_bypass"},
        {"ref": "R9", "type": "resistor", "value": "10k", "role": "pg_pullup"}]}}, "X1DBVR", "X")
    assert [(p.role, p.qty) for p in parts] == [
        ("output_capacitor", 3), ("input_capacitor", 1), ("bypass", 1), ("other", 1)]
    assert "X1" in about


def test_a_saved_circuit_with_several_outputs_is_listed_and_not_sized():
    """A real one of the repository's: three buck stages."""
    saved = Path(__file__).parent / "datasets/phase_11/extraction_checkpoints"
    c = {"part": buck("TPS65263"), "kind": "buck", "switching_frequency": KNOWN[
        "switching_frequency"], "application_circuit": json.loads(
        next(saved.glob("*tps65263*.json")).read_text(encoding="utf-8"))}
    s = solution(compare([c]), "TPS65263")
    assert sum(x["role"] == "inductor" for x in s["parts"]) == 3
    assert sum(x["role"] == "feedback_top" for x in s["parts"]) == 3
    assert not any(x["from"] == "sized" for x in s["parts"])
    assert any("several inductors" in t for t in s["not_shown"])
    assert any("several feedback dividers" in t for t in s["not_shown"])
    assert s["totals"]["cost_per_board"]["at_least"] is True


def test_standard_values():
    assert [e96(x) for x in (31250, 10000, 9.99e4, 1.0, 52300)] == [
        31600, 10000, 100000, 1.0, 52300]


# --- the sizing in a comparison ---------------------------------------------

def test_the_inductor_is_sized_at_its_lowest_inductance():
    b = solution(compare([{"part": buck(), **KNOWN}]), "BUCK")
    got = b["sizing"]
    assert got["lowest_frequency_hz"] == 430e3
    assert got["lowest_inductance_h"] == pytest.approx(8e-6)        # 10 uH - 20 %
    assert got["ripple_current_a"] == pytest.approx(0.7195, abs=1e-3)
    assert got["peak_current_a"] == pytest.approx(2.3597, abs=1e-3)


def test_an_inductor_that_reaches_the_current_limit_goes_first():
    low = inductor("SHORT", "10µH", "3 A", "5 A", "1.80mm", 0.01)
    full = inductor("FULL", "10µH", "5 A", "5 A", "1.80mm", 0.50)
    c = {"part": buck(), **KNOWN}
    b = solution(compare([c], passives={"inductor": [low, full]}), "BUCK")
    assert line(b, "inductor")["mpn"] == "FULL"
    b = solution(compare([c], passives={"inductor": [low]}), "BUCK")
    assert any("an overload saturates it" in t for t in b["not_shown"])


def test_a_tighter_ripple_takes_more_and_is_then_no_assumption():
    asked = spec(targets={"output_ripple": q(10, "mV"), "input_ripple": q(50, "mV"),
                          "inductor_ripple_pct": 30})
    b = solution(compare([{"part": buck(), **KNOWN}], asked), "BUCK")
    assert line(b, "output_capacitor")["qty"] > 2
    assert not any("target" in t or "ripple" in t for t in b["assumed"])


def test_a_stated_target_that_the_own_capacitors_miss_is_named():
    c = {"part": buck(), **KNOWN, "external_parts": [
        {"role": "output_capacitor", "part": CAPS[1], "qty": 1}]}
    asked = spec(targets={"output_ripple": q(10, "mV")})
    b = solution(compare([c], asked), "BUCK")
    assert any("the output capacitors are 10 µF as printed" in t for t in b["fails"])
    # nobody asked for the tool's own 1 %: it is a note
    c["external_parts"][0]["part"] = mlcc("FEW", "4.7µF", "25V", 0.02)
    b = solution(compare([c]), "BUCK")
    assert b["fails"] == b["not_shown"] == []
    assert any("nobody asked for" in t for t in b["notes"])


def test_every_assumption_is_named():
    b = solution(compare([{"part": buck(), **KNOWN}]), "BUCK")
    text = " | ".join(b["assumed"])
    for word in ("ripple current of 30%", "input ripple of 2%", "output ripple of 1%",
                 "DC bias loss of CAP-10U", "10 kΩ for the lower feedback resistor"):
        assert word in text
    c = {k: v for k, v in KNOWN.items() if k not in ("switching_frequency", "feedback_voltage")}
    b = solution(compare([{"part": buck(), **c}]), "BUCK")
    text = " | ".join(b["assumed"])
    assert "500 kHz as the lowest switching frequency" in text
    assert "a feedback voltage of 0.8 V" in text


def test_a_module_without_its_output_capacitor_says_so():
    c = {k: v for k, v in MODULE.items() if k != "min_output_capacitance"}
    m = solution(compare([{"part": module(), **c}]), "MODULE")
    out = line(m, "output_capacitor")
    assert out["state"] == "wanted"
    assert "min_output_capacitance" in out["notes"][0]
    assert m["totals"]["part_count"]["at_least"] is True


def test_the_divider_that_is_given_is_checked():
    def with_divider(top):
        return {"part": buck(), **KNOWN, "external_parts": [
            {"role": "feedback_top", "value": top}, {"role": "feedback_bottom", "value": "10k"}]}
    assert solution(compare([with_divider("31.6k")]), "BUCK")["fails"] == []
    b = solution(compare([with_divider("52.3k")]), "BUCK")
    assert any("sets 4.984 V, not 3.3 V" in t for t in b["fails"])


def test_courtyards_of_kicads_library_are_read():
    from silkroute.parts.authoring.library_footprint import (
        FootprintResolutionError,
        register_library_footprint,
    )

    from tests._solutions_595 import courtyard_of
    name = "Inductor_SMD:L_Bourns-SRN4018"
    try:
        register_library_footprint(name)
    except FootprintResolutionError:
        pytest.skip("KiCad's footprint libraries are not here")
    assert courtyard_of(name).size == pytest.approx((5.06, 4.5))


def test_a_footprint_that_is_not_there_is_unknown_and_named():
    c = {"part": buck(), **KNOWN, "footprint": "NoSuchLib:Nothing"}
    b = solution(compare([c]), "BUCK")
    area = line(b, "regulator")["area_mm2"]
    assert area["at_least"] is True
    assert "NoSuchLib:Nothing" in area["from"]
    assert "regulator BUCK" in b["totals"]["area_mm2"]["unknown"]
