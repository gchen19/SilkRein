"""#686 — a resistor to a rail must not hide a voltage-domain crossing.

``check_voltage_mismatch`` skipped every net with a pull-up to a named rail, on
the assumption that the pull-up sets the level. That holds only while nothing
on the net drives high: a push-pull 5 V output into a 1.8 V input went from one
violation to none when a resistor to +1V8 or to +5V was added.
"""
from __future__ import annotations

import pytest
from silkrein.core import pin_limits as PL
from silkrein.server.verify_summary import _undecided_reason

from kicad_mcp.analysis import NetGraph, annotate, check_voltage_mismatch


def _check(nets: dict[str, list[str]], values: dict[str, str] | None = None, **kw) -> dict:
    """``nets``: name -> ["U1.3 EN input", ...] (ref.pin, pin name, pin type)."""
    rows, refs = [], set()
    for i, (name, nodes) in enumerate(nets.items()):
        split = [n.replace(".", " ", 1).split() for n in nodes]
        refs.update(r for r, *_ in split)
        rows.append({"code": str(i), "name": name, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f, "pintype": t} for r, p, f, t in split]})
    g = NetGraph.from_describe({"nets": rows, "components": [
        {"ref": r, "value": (values or {}).get(r, "10k" if r[0] == "R" else "X"),
         "lib_id": "Lib:X", "description": ""} for r in sorted(refs)]})
    annotate(g)
    return check_voltage_mismatch(g, **kw)


def _counts(got: dict) -> tuple[int, int, int]:
    return got["violation_count"], got["warning_count"], got["undecided_count"]


def _link(driver: str, pull: str | None, *, driver_rail="+5V", receiver_rail="+1V8",
          receiver="A input", net="LINK", extra=()) -> dict:
    """U1 (``driver_rail``) to U2 (``receiver_rail``), R1 from the net to ``pull``."""
    nets: dict[str, list[str]] = {}
    nets.setdefault(driver_rail, []).append("U1.14 VCC power_in")
    nets.setdefault(receiver_rail, []).append("U2.8 VCC power_in")
    nets["GND"] = ["U1.7 GND power_in", "U2.4 GND power_in"]
    nets[net] = [f"U1.2 {driver}", f"U2.1 {receiver}", *extra]
    if pull:
        nets.setdefault(pull, []).append("R1.1 ~ passive")
        nets[net].append("R1.2 ~ passive")
    return nets


@pytest.mark.parametrize("pull", [None, "+1V8", "+5V", "+3V3"])
@pytest.mark.parametrize("kind", ["output", "tri_state"])
def test_a_push_pull_crossing_is_flagged_with_or_without_a_pull_up(kind, pull):
    got = _check(_link(f"Y {kind}", pull))
    assert _counts(got) == (1, 0, 0)
    v = got["violations"][0]
    assert (v["net"], v["gap_v"]) == ("LINK", 3.2)
    assert [d["voltage_v"] for d in v["voltage_domains"]] == [1.8, 5.0]


def test_the_no_connect_suffix_does_not_hide_a_push_pull_pin():
    assert _counts(_check(_link("Y output+no_connect", "+1V8"))) == (1, 0, 0)


def test_open_drain_pulled_to_the_low_rail_is_clean():
    assert _counts(_check(_link("Y open_collector", "+1V8"))) == (0, 0, 0)


def test_open_drain_pulled_to_the_high_rail_into_a_low_voltage_input_is_flagged():
    got = _check(_link("Y open_collector", "+5V"))
    assert _counts(got) == (1, 0, 0)
    v = got["violations"][0]
    assert (v["severity"], v["gap_v"], v["pull_up_rails"]) == ("error", 3.2, ["+5V"])
    low, high = v["voltage_domains"]
    assert (low["voltage_v"], [e["ref"] for e in low["endpoints"]]) == (1.8, ["U2"])
    assert (high["voltage_v"], [(e["ref"], e["rail"]) for e in high["endpoints"]]) == (
        5.0, [("R1", "+5V")])


def test_a_push_pull_driver_behind_a_series_resistor_is_still_the_driver():
    nets = _link("Y output", "+1V8")
    nets["LINK"].remove("U1.2 Y output")
    nets["LINK"].append("R2.1 ~ passive")
    nets["DRV"] = ["U1.2 Y output", "R2.2 ~ passive"]
    assert _counts(_check(nets, {"R2": "33"})) == (1, 0, 0)


def test_a_pull_up_above_both_ends_of_a_push_pull_net_is_undecided():
    got = _check(_link("Y output", "+5V", driver_rail="+3V3", receiver_rail="+3V3"))
    assert _counts(got) == (0, 0, 1)
    assert "push-pull" in got["undecided"][0]["reason"]


def test_a_bus_pulled_above_a_part_is_a_warning_and_to_the_low_rail_clean():
    """Two bidirectional ends, I2C: the level is the pull-up's."""
    kw = {"driver_rail": "+3V3", "receiver": "SDA bidirectional", "net": "SDA"}
    assert _counts(_check(_link("SDA bidirectional", "+1V8", **{**kw, "driver_rail": "+1V8"}))) \
        == (0, 0, 0)
    assert _counts(_check(_link("SDA bidirectional", "+3V3", **kw))) == (0, 1, 0)


def test_a_bidirectional_pin_above_the_pull_up_is_undecided_not_silent():
    got = _check(_link("IO5 bidirectional", "+1V8"))
    assert _counts(got) == (0, 0, 1)
    u = got["undecided"][0]
    assert (u["severity"], u["worst_gap_v"], u["unresolved_parts"]) == ("undecided", 3.2, ["U1"])
    assert "VIH" in u["suggested_fix"]


def test_an_open_drain_output_above_its_own_supply_is_undecided():
    got = _check(_link("Y open_collector", "+5V", driver_rail="+1V8", receiver_rail="+5V"))
    assert _counts(got) == (0, 0, 1)
    assert got["undecided"][0]["unresolved_parts"] == ["U1"]


def test_a_status_flag_typed_as_a_plain_output_is_read_as_open_drain():
    """A converter on 5 V whose PG is typed ``output``, pulled to the MCU's rail."""
    nets = _link("PG output", "+1V8", net="GOOD")
    assert _counts(_check(nets, {"U1": "TPS62130"})) == (0, 0, 0)
    assert _counts(_check(nets, {"U1": "SOMETHING"})) == (0, 0, 1)


@pytest.mark.parametrize("value,receiver", [("BQ25622", "SCL input"), ("X", "EN input")])
def test_a_fixed_threshold_input_above_the_pull_up_is_not_asked_about(value, receiver):
    nets = _link("Y open_collector", "+3V3", driver_rail="+3V3", receiver_rail="+5V",
                 receiver=receiver, net="CTL")
    assert _counts(_check(nets, {"U2": value})) == (0, 0, 0)


def _divider(top: str, bottom: str) -> dict:
    nets = _link("ADC input", "+12V", driver_rail="+3V3", receiver_rail="+3V3")
    nets["LINK"].append("R2.1 ~ passive")
    nets["GND"].append("R2.2 ~ passive")
    return _check(nets, {"R1": top, "R2": bottom})


def test_a_divider_is_compared_by_the_level_it_makes():
    assert _counts(_divider("100k", "20k")) == (0, 0, 0)      # 2.0 V
    got = _divider("10k", "10k")                                # 6.0 V
    assert _counts(got) == (1, 0, 0)
    assert got["violations"][0]["gap_v"] == 2.7
    assert _counts(_divider("100k", "see note")) == (0, 0, 1)


def test_a_filtered_supply_pin_is_not_a_logic_net():
    nets = _link("VDDA power_in", "+5V", driver_rail="+3V3", receiver="VDDA power_in")
    assert _counts(_check(nets)) == (0, 0, 0)


def test_a_datasheet_rating_settles_a_pulled_pin():
    def table(top: float) -> list[PL.PinLimitTable]:
        return [PL.PinLimitTable(mpn="PARTX", pins=[
            {"name": "A", "io_supply": "none", "abs_max": {"min": -0.3, "max": top}}])]
    nets, values = _link("Y open_collector", "+5V"), {"U2": "PARTX"}
    ok = _check(nets, values, pin_limits=table(5.5))
    assert ok["datasheet_pins"] and _counts(ok) == (0, 0, 0)
    bad = _check(nets, values, pin_limits=table(3.6))
    assert _counts(bad) == (1, 0, 0)


def test_verify_says_which_kind_of_question_is_open():
    got = _check(_link("IO5 bidirectional", "+1V8"))
    assert "pull-up" in _undecided_reason(got["undecided"])
    assert "several supplies" not in _undecided_reason(got["undecided"])
    assert "several supplies" in _undecided_reason([{"net": "X"}])
