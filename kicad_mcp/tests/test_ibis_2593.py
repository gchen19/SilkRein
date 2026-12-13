"""SR-2593 — IBIS reader, the numbers derived from a model, and the reflection
tool driven by them.

The committed fixtures under ``tests/data/ibis`` are **hand-written**: vendor
IBIS files are the vendors' copyright and are not redistributed here. Their
tables are invented with round numbers so that every expected value below is
an arithmetic line in the test, not a recorded output.

The same code is exercised on real vendor files when a directory of them is
supplied in ``KICAD_MCP_IBIS_SAMPLES`` (see ``_REAL`` for the file names and
where they are published); those tests skip cleanly without it, so CI runs
the hand-written half only.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
from pathlib import Path

import pytest

from kicad_mcp import simulation
from kicad_mcp.analysis import ibis_derive as derive
from kicad_mcp.analysis.ibis import (
    IbisError,
    dump_ibis,
    parse_ibis,
    parse_ibis_text,
    parse_number,
    supported_view,
)
from kicad_mcp.analysis.ibis_reflection import (
    analyze_reflection_ibis,
    describe_ibis,
)
from kicad_mcp.simulation import SpiceBackend

DATA = Path(__file__).parent / "data" / "ibis"
CMOS = DATA / "hw_cmos33.ibs"
MIXED = DATA / "hw_unsupported.ibs"
REPO = Path(__file__).resolve().parents[2]

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")


@pytest.fixture(scope="module")
def cmos():
    return parse_ibis(CMOS)


@pytest.fixture(scope="module")
def mixed():
    return parse_ibis(MIXED)


# --- numbers ----------------------------------------------------------------

def test_parse_number_scales_and_units():
    assert parse_number("2.8774pF") == pytest.approx(2.8774e-12)
    assert parse_number("100.000000M") == pytest.approx(1e8)   # M is mega
    assert parse_number("120.0m") == pytest.approx(0.12)       # m is milli
    assert parse_number("0.125000k") == pytest.approx(125.0)
    assert parse_number("-3.30") == -3.3
    assert parse_number("1.8800E+00") == 1.88
    assert parse_number("3.3V") == 3.3                         # unit, no scale
    assert parse_number("0.3nH") == pytest.approx(0.3e-9)
    assert parse_number("NA") is None and parse_number("na") is None
    with pytest.raises(IbisError):
        parse_number("Subparameter")


# --- the parser on the hand-written CMOS file -------------------------------

def test_header_and_component(cmos):
    assert cmos.header["ibis_ver"] == "3.2"
    assert cmos.header["file_name"] == "hw_cmos33.ibs"
    assert cmos.header["file_rev"] == "1.0"
    assert cmos.header["date"] == "2026-11-10"
    assert cmos.header["notes"].splitlines()[1].startswith("piecewise linear")
    assert "Test data only" in cmos.header["disclaimer"]
    assert cmos.ended and cmos.warnings == []
    (comp,) = cmos.components
    assert comp.name == "HW_CMOS33" and comp.manufacturer == "kicad_mcp tests"
    assert comp.package["r_pkg"].to_dict() == pytest.approx(
        {"typ": 0.12, "min": 0.08, "max": 0.16})
    assert comp.package["l_pkg"].max == pytest.approx(3.5e-9)
    assert comp.package["c_pkg"].min == pytest.approx(0.3e-12)


def test_pins_selector_and_diff_pin(cmos):
    comp = cmos.component()
    assert list(comp.pins) == ["1", "2", "3", "4", "5", "6", "7"]
    p3 = comp.pins["3"]
    assert (p3.signal, p3.model) == ("DOUT", "io_sel")
    assert (p3.r_pin, p3.l_pin, p3.c_pin) == pytest.approx(
        (0.11, 2.2e-9, 0.38e-12))
    p4 = comp.pins["4"]           # NA R and L, a real C
    assert p4.r_pin is None and p4.l_pin is None
    assert p4.c_pin == pytest.approx(0.30e-12)
    assert comp.pins["5"].model == "NC" and comp.pins["5"].c_pin is None
    assert cmos.model_selectors == {"io_sel": [
        ("IO33_8MA", "8 mA drive (default)"), ("IO33_4MA", "4 mA drive")]}
    (dp,) = comp.diff_pins
    assert dp["pin"] == "6" and dp["inv_pin"] == "7"
    assert dp["vdiff"] == pytest.approx(0.2) and dp["tdelay_min"] is None


def test_model_keywords_and_corners(cmos):
    assert list(cmos.models) == ["IO33_8MA", "IO33_4MA", "IN33"]
    m = cmos.models["IO33_8MA"]
    assert m.model_type == "I/O"
    assert m.params == {"polarity": "Non-Inverting", "enable": "Active-High"}
    assert m.values == pytest.approx({
        "vinl": 0.8, "vinh": 2.0, "vmeas": 1.65, "cref": 15e-12, "rref": 1e6,
        "vref": 0.0})
    assert m.c_comp.to_dict() == pytest.approx(
        {"typ": 2.5e-12, "min": 2.0e-12, "max": 3.2e-12})
    assert m.ranges["voltage_range"].to_dict() == {
        "typ": 3.3, "min": 3.0, "max": 3.6}
    assert m.ranges["temperature_range"].to_dict() == {
        "typ": 25.0, "min": 85.0, "max": -40.0}
    assert set(m.ranges) == {
        "voltage_range", "temperature_range", "pullup_reference",
        "pulldown_reference", "power_clamp_reference", "gnd_clamp_reference"}
    assert m.model_spec["S_overshoot_high"].to_dict() == {
        "typ": 3.9, "min": 3.6, "max": 4.2}
    assert m.unsupported == [] and m.ignored == []


def test_iv_tables_with_corners_and_na(cmos):
    m = cmos.models["IO33_8MA"]
    assert set(m.iv) == {"pulldown", "pullup", "gnd_clamp", "power_clamp"}
    pd = m.iv["pulldown"].rows
    assert len(pd) == 9
    assert pd[3] == pytest.approx((1.0, 0.040, 0.030, 0.052))
    pu = m.iv["pullup"].rows
    assert pu[0] == pytest.approx((-3.3, 0.120, 0.090, 0.156))
    assert pu[3] == pytest.approx((1.0, -0.036, -0.027, -0.0468))
    # an interior pull-up row states NA in its max column (SR-2636: ibischk
    # refuses an NA first or last row, E1109 — the reader warns on one)
    assert pu[7][0] == 2.9 and pu[7][3] is None
    assert len(m.iv["pullup"].column("typ")) == 10
    assert len(m.iv["pullup"].column("max")) == 9
    assert m.iv["gnd_clamp"].rows[1] == pytest.approx(
        (-0.7, -0.010, -0.010, -0.010))
    # the half-strength model really is a separate table
    assert cmos.models["IO33_4MA"].iv["pullup"].rows[3][1] == \
        pytest.approx(-0.018)


def test_ramp_and_waveforms(cmos):
    m = cmos.models["IO33_8MA"]
    r = m.ramp
    assert r.r_load == 50.0
    assert r.dv_r.to_dict() == {"typ": 1.2436, "min": 0.9947, "max": 1.4991}
    assert r.dt_r.to_dict() == pytest.approx(
        {"typ": 0.225e-9, "min": 0.300e-9, "max": 0.170e-9})
    assert r.dt_f.typ == pytest.approx(0.240e-9)
    assert len(m.rising_waveforms) == 2 and len(m.falling_waveforms) == 1
    w0, w1 = m.rising_waveforms
    assert w0.fixture == {"r_fixture": 50.0, "v_fixture": 0.0,
                          "c_fixture": 0.0}
    assert w1.fixture == {"r_fixture": 50.0, "v_fixture": 3.3,
                          "v_fixture_min": 3.0, "v_fixture_max": 3.6}
    assert len(w0.rows) == 9
    assert w0.rows[0] == (0.0, 0.0, 0.0, 0.0)
    assert w0.rows[4][0] == pytest.approx(0.4e-9)
    assert w0.rows[-1][1:] == pytest.approx((2.0727, 1.6579, 2.4984))


def test_input_model_has_only_what_it_states(cmos):
    m = cmos.models["IN33"]
    assert m.model_type == "Input"
    assert set(m.iv) == {"gnd_clamp", "power_clamp"}
    assert m.ramp is None and not m.rising_waveforms
    assert m.c_comp.max == pytest.approx(3.9e-12)


# --- the parser on the file of things it does not model ---------------------

def test_comment_char_and_keyword_spellings(mixed):
    assert mixed.comment_char == "!"
    # [IBIS_Ver], [Voltage_Range], [PULLDOWN], [GND_Clamp] are the same
    # keywords as their spaced / mixed-case spellings.
    assert mixed.header["ibis_ver"] == "5.1"
    assert mixed.header["notes"] == \
        "The | character is ordinary text in this file."
    od = mixed.models["OD_OUT"]
    assert od.ranges["voltage_range"].min == 3.0
    assert len(od.iv["pulldown"].rows) == 4
    assert od.iv["gnd_clamp"].column("min") == []       # all NA
    assert od.ramp.dv_r.to_dict() == {"typ": None, "min": None, "max": None}
    assert od.ramp.dt_f.max == pytest.approx(0.6e-9)
    assert od.ramp.r_load == 1000.0


def test_pin_columns_follow_the_header_order(mixed):
    comp = mixed.component("HW_MIXED")
    a1 = comp.pins["A1"]          # header says L_pin R_pin C_pin
    assert (a1.r_pin, a1.l_pin, a1.c_pin) == pytest.approx(
        (0.09, 1.5e-9, 0.25e-12))
    assert comp.pins["A5"].r_pin is None
    assert comp.package["r_pkg"].to_dict() == {
        "typ": 0.1, "min": None, "max": None}
    with pytest.raises(IbisError, match="no \\[Component\\] 'NOPE'"):
        mixed.component("NOPE")


def test_unsupported_keywords_are_named_per_model(mixed):
    assert mixed.unsupported() == {
        "EXT_DRV": ["[External Model]"],
        "AMI_TX": ["[Algorithmic Model]"],
        "IN_DCLAMP": ["[Add Submodel]"],
        "SER_R": ["[R Series]"],
        "SCHED_OUT": ["[Driver Schedule]"],
    }
    # the body of an [External Model] / [Algorithmic Model] block is skipped,
    # not read as sub-parameters of the model
    assert mixed.models["EXT_DRV"].ignored == []
    assert mixed.models["AMI_TX"].ramp.dt_r.typ == pytest.approx(20e-12)


def test_ignored_keywords_are_named_not_dropped(mixed):
    comp = mixed.component()
    assert [i.split(" (line")[0] for i in comp.ignored] == [
        "[Package Model]", "[Pin Mapping]", "[Series Pin Mapping]"]
    assert [i.split(" (line")[0] for i in mixed.models["SCHED_OUT"].ignored] \
        == ["[ISSO PU]"]
    top = [i.split(" (line")[0] for i in mixed.ignored]
    assert top == ["[Submodel] DYN_CLAMP",
                   "[Define Package Model] hw_mixed_pkg"]
    # every pin of the [Pin Mapping] / package blocks stayed out of [Pin]
    assert len(comp.pins) == 10


def test_a_submodels_tables_do_not_leak_into_the_previous_model(mixed):
    sched = mixed.models["SCHED_OUT"]
    assert set(sched.iv) == {"pulldown", "pullup"}     # no [GND Clamp]
    assert "DYN_CLAMP" not in mixed.models
    # … and the package model's [Manufacturer] did not rename the component
    assert mixed.component().manufacturer == "kicad_mcp tests"


def test_terminator_values(mixed):
    t = mixed.models["TERM50"]
    assert t.model_type == "Terminator"
    assert t.terminator["rgnd"].to_dict() == {
        "typ": 100.0, "min": 95.0, "max": 105.0}
    assert t.terminator["rpower"].min == 95.0


@pytest.mark.parametrize("path", [CMOS, MIXED], ids=lambda p: p.name)
def test_round_trip_through_the_writer(path):
    f = parse_ibis(path)
    again = parse_ibis_text(dump_ibis(f))
    assert supported_view(again) == supported_view(f)
    assert again.warnings == []
    # the view is not trivially empty: corners survive, table by table
    view = supported_view(again)
    some = next(iter(view["models"].values()))
    assert some["c_comp"]["min"] is not None
    assert any(len(t["rows"]) >= 3 for t in some["iv"].values())


def test_not_ibis_and_truncated():
    with pytest.raises(IbisError, match="not an IBIS file"):
        parse_ibis_text("(kicad_sch (version 20250114))\n")
    with pytest.raises(IbisError, match="cannot read"):
        parse_ibis(DATA / "does_not_exist.ibs")
    f = parse_ibis_text("[IBIS Ver] 3.2\n[Component] X\n[Pin] signal_name "
                        "model_name\n1 A GHOST\n")
    assert any("no [End]" in w for w in f.warnings)
    assert any("'GHOST', which the file does not define" in w
               for w in f.warnings)


def test_a_bad_row_is_a_located_warning_not_a_crash():
    f = parse_ibis_text(
        "[IBIS Ver] 3.2\n[Model] M\nModel_type Output\n[Pulldown]\n"
        "0.0 0.0 0.0 0.0\n1.0 oops 0.0 0.0\n2.0 20m 15m 25m\n[End]\n")
    assert len(f.models["M"].iv["pulldown"].rows) == 2
    assert f.warnings == [("line 6: under [pulldown]: not an IBIS number: "
                          "'oops'")]


# --- derivation: the hand calculation ---------------------------------------
#
# IO33_8MA pull-up (typ), V_table = Vcc − V_pad, between its 1.0 V and 1.5 V
# rows:  −I = 0.036 + (V_table − 1.0)·(0.048 − 0.036)/0.5
# The line (Z0 = 50 Ω, resting at 0 V) takes V_pad/50. With Vcc = 3.3:
#   0.036 + (2.3 − V)·0.024 = V/50   ⇒   V = 0.0912/0.044
# The min column is 0.75× the current at Vcc = 3.0, the max column 1.30× at
# Vcc = 3.6; the same line of algebra gives the other two.

_HAND = {
    #        Vcc   V_launch            (launch stays inside the 1.0–1.5 V rows)
    "typ": (3.3, 0.0912 / 0.044),
    "min": (3.0, 0.75 * (0.036 + 2.0 * 0.024) / (0.02 + 0.75 * 0.024)),
    "max": (3.6, 1.30 * (0.036 + 2.6 * 0.024) / (0.02 + 1.30 * 0.024)),
}


@pytest.mark.parametrize("corner", ["typ", "min", "max"])
def test_output_impedance_matches_the_hand_calculation(cmos, corner):
    vcc, v_launch = _HAND[corner]
    assert 1.0 <= vcc - v_launch <= 1.5          # the rows the algebra used
    r_hand = (vcc - v_launch) / (v_launch / 50.0)
    got = derive.output_impedance(cmos.models["IO33_8MA"], z0_ohm=50.0,
                                  column=corner)
    assert got["ok"] and got["rail_to_rail"] and not got["extrapolated"]
    assert got["v_launch"] == pytest.approx(v_launch, rel=1e-6)
    assert got["r_ohm"] == pytest.approx(r_hand, rel=1e-6)
    assert got["v_high"] == pytest.approx(vcc, abs=1e-9)
    assert got["v_low"] == pytest.approx(0.0, abs=1e-9)


def test_hand_numbers_are_what_the_docstring_says():
    # typ: 2.0727 V launched, 29.605 Ω — quoted in the PR and the fixture.
    vcc, v = _HAND["typ"]
    assert v == pytest.approx(2.072727, abs=1e-6)
    assert (vcc - v) / (v / 50.0) == pytest.approx(29.6053, abs=1e-4)


def test_falling_edge_and_other_line_impedance(cmos):
    m = cmos.models["IO33_8MA"]
    # falling, typ: pull-down between its 1.0 V and 1.5 V rows against a line
    # resting at 3.3 V:  0.040 + (V − 1)·0.024 = (3.3 − V)/50
    v = (0.066 - 0.040 + 0.024) / (0.024 + 0.02)
    fall = derive.output_impedance(m, z0_ohm=50.0, column="typ",
                                   edge="falling")
    assert fall["v_launch"] == pytest.approx(v, rel=1e-6)
    assert fall["r_ohm"] == pytest.approx(v / ((3.3 - v) / 50.0), rel=1e-6)
    # a 75 Ω line loads the buffer less, so it is read higher up its curve:
    # 0.048 + (V_table − 1.5)·0.016 = V/75 between the 1.5 V and 2.0 V rows…
    # the launch moves, and so does the resistance.
    r75 = derive.output_impedance(m, z0_ohm=75.0, column="typ")
    assert r75["v_launch"] > _HAND["typ"][1]
    assert r75["r_ohm"] != pytest.approx(29.6053, abs=0.5)
    # half the drive strength → about twice the resistance, not exactly
    weak = derive.output_impedance(cmos.models["IO33_4MA"], z0_ohm=50.0,
                                   column="typ")
    assert 50.0 < weak["r_ohm"] < 75.0


def test_the_files_ramp_agrees_with_the_iv_tables(cmos):
    # [Ramp] dV is 60 % of the swing into R_load: an independent statement,
    # in the same file, of the level the I-V tables launch into 50 Ω.
    m = cmos.models["IO33_8MA"]
    for corner in ("typ", "min", "max"):
        got = derive.output_impedance(m, z0_ohm=m.ramp.r_load, column=corner)
        assert 0.6 * got["v_launch"] == pytest.approx(
            m.ramp.dv_r.get(corner), abs=5e-5)


def test_pad_current_adds_the_clamps(cmos):
    m = cmos.models["IO33_8MA"]
    # 0.7 V below ground, driving low: pull-down row interpolation
    # (−110 mA at −3.3 V → 0 at 0 V) plus the ground clamp's −10 mA.
    i = derive.pad_current(m, -0.7, state="low", column="typ")
    assert i == pytest.approx(-0.110 * 0.7 / 3.3 - 0.010, rel=1e-6)
    # 0.7 V above the rail, driving high: pull-up at V_table = −0.7 plus the
    # power clamp's +10 mA.
    i = derive.pad_current(m, 4.0, state="high", column="typ")
    assert i == pytest.approx(0.120 * 0.7 / 3.3 + 0.010, rel=1e-6)
    # inside the rails the clamps carry nothing
    assert derive.pad_current(m, 1.0, state="low", column="typ") == \
        pytest.approx(0.040)


def test_edge_time_from_ramp_and_from_waveform(cmos):
    m = cmos.models["IO33_8MA"]
    e = derive.edge_time(m, column="typ", z0_ohm=50.0)
    assert e["ok"] and e["source"] == "[Ramp] dV/dt_r"
    assert e["t_20_80_s"] == pytest.approx(0.225e-9)
    assert e["linear_ramp_0_100_s"] == pytest.approx(0.375e-9)
    assert e["ramp"]["r_load_ohm"] == 50.0
    # V-t table: 20 % is crossed between the 0.2 ns (5 %) and 0.3 ns (25 %)
    # rows, 80 % exactly at the 0.5 ns row.
    t20 = 0.2e-9 + 0.1e-9 * (0.20 - 0.05) / (0.25 - 0.05)
    assert e["waveform"]["t_20_80_s"] == pytest.approx(0.5e-9 - t20, rel=1e-3)
    assert e["waveform"]["fixture"]["v_fixture"] == 0.0    # not the 3.3 V one
    assert e["waveform_over_ramp"] == pytest.approx(1.0, abs=2e-3)
    w = derive.edge_time(m, column="min", source="waveform", z0_ohm=50.0)
    assert w["source"] == "[Rising Waveform]"
    assert w["t_20_80_s"] == pytest.approx(0.225e-9, rel=1e-3)
    assert w["waveform_over_ramp"] == pytest.approx(0.75, abs=2e-3)
    f = derive.edge_time(m, column="max", edge="falling", z0_ohm=50.0)
    assert f["t_20_80_s"] == pytest.approx(0.180e-9)
    assert derive.edge_time(m, column="typ", source="guess")["ok"] is False


def test_driver_numbers_per_corner(cmos):
    m = cmos.models["IO33_8MA"]
    typ = derive.driver_numbers(m, z0_ohm=50.0, corner="typ")
    assert typ["ok"] and typ["warnings"] == []
    assert typ["source_impedance_ohm"] == pytest.approx(29.6053, abs=1e-4)
    assert typ["v_high"] == pytest.approx(3.3)
    assert typ["v_high_source"] == "[Pullup Reference]"
    assert typ["t_20_80_ps"] == pytest.approx(225.0)
    assert typ["rise_time_ps"] == pytest.approx(375.0)
    assert typ["c_comp_pf"] == pytest.approx(2.5)
    fast = derive.driver_numbers(m, z0_ohm=50.0, corner="fast")
    slow = derive.driver_numbers(m, z0_ohm=50.0, corner="slow")
    assert fast["columns"] == {"iv": "max", "voltage": "max", "ramp": "max",
                               "c_comp": "min"}
    assert fast["v_high"] == pytest.approx(3.6)
    assert fast["t_20_80_ps"] == pytest.approx(170.0)
    assert fast["c_comp_pf"] == pytest.approx(2.0)      # smallest die cap
    assert slow["c_comp_pf"] == pytest.approx(3.2)
    assert slow["t_20_80_ps"] == pytest.approx(300.0)
    assert fast["source_impedance_ohm"] < typ["source_impedance_ohm"] \
        < slow["source_impedance_ohm"]
    with pytest.raises(IbisError, match="corner must be one of"):
        derive.driver_numbers(m, z0_ohm=50.0, corner="nominal")


def test_na_column_falls_back_to_typ_out_loud():
    f = parse_ibis_text(
        "[IBIS Ver] 3.2\n[Model] M\nModel_type Input\n"
        "C_comp 2p NA NA\n[Voltage Range] 3.3 NA NA\n[End]\n")
    r = derive.receiver_numbers(f.models["M"], corner="max")
    assert r["load_cap_pf"] == pytest.approx(2.0)
    assert r["warnings"] == ["C_comp: max column is NA, typ used"]


def test_receiver_numbers(cmos):
    r = derive.receiver_numbers(cmos.models["IN33"], corner="typ")
    assert r == {
        "ok": True, "model": "IN33", "model_type": "Input", "corner": "typ",
        "columns": {"iv": "typ", "voltage": "typ", "ramp": "typ",
                    "c_comp": "typ"},
        "load_cap_pf": pytest.approx(3.0), "vinl": 0.8, "vinh": 2.0,
        "warnings": []}
    assert derive.receiver_numbers(
        cmos.models["IN33"], corner="fast")["load_cap_pf"] == \
        pytest.approx(2.4)


# --- refusals, by name ------------------------------------------------------

def test_external_model_is_refused_by_name(mixed):
    for fn in (lambda m: derive.driver_numbers(m, z0_ohm=50.0),
               derive.receiver_numbers):
        r = fn(mixed.models["EXT_DRV"])
        assert r["ok"] is False
        assert "model EXT_DRV is not supported" in r["error"]
        assert "[External Model]" in r["error"]


@pytest.mark.parametrize("name, needle", [
    ("OD_OUT", "Model_type Open_drain) cannot be the driver: an open-drain"),
    ("IN_DCLAMP", "Model_type Input) cannot be the driver: it is an input"),
    ("TERM50", "cannot be the driver: it is a terminator"),
    ("SER_R", "model SER_R is not supported — [R Series]"),
])
def test_models_that_cannot_drive_say_why(mixed, name, needle):
    r = derive.driver_numbers(mixed.models[name], z0_ohm=50.0)
    assert r["ok"] is False and needle in r["error"]


def test_ami_and_schedule_and_submodel_are_flagged_not_refused(mixed):
    ami = derive.driver_numbers(mixed.models["AMI_TX"], z0_ohm=50.0)
    assert ami["ok"]
    assert ami["source_impedance_ohm"] == pytest.approx(50.0, rel=1e-6)
    assert any(w.startswith("[Algorithmic Model]: AMI equalisation is not "
                            "modelled") for w in ami["warnings"])
    sched = derive.driver_numbers(mixed.models["SCHED_OUT"], z0_ohm=50.0)
    assert sched["ok"]
    assert sched["source_impedance_ohm"] == pytest.approx(20.0, rel=1e-6)
    assert any(w.startswith("[Driver Schedule]") for w in sched["warnings"])
    rcv = derive.receiver_numbers(mixed.models["IN_DCLAMP"])
    assert rcv["ok"] and rcv["load_cap_pf"] == pytest.approx(2.2)
    assert any(w.startswith("[Add Submodel]") for w in rcv["warnings"])
    assert derive.receiver_numbers(mixed.models["SER_R"])["ok"] is False


def test_a_stage_that_does_not_reach_its_rails_is_reported():
    # a pull-up that gives out 0.5 V below the rail (a source follower)
    f = parse_ibis_text(
        "[IBIS Ver] 3.2\n[Model] NFOLLOW\nModel_type Output\n"
        "C_comp 1p 1p 1p\n[Voltage Range] 3.3 3.0 3.6\n"
        "[Pulldown]\n-3.3 -66m -66m -66m\n0 0 0 0\n3.3 66m 66m 66m\n"
        "6.6 132m 132m 132m\n"
        "[Pullup]\n-3.3 0 0 0\n0.5 0 0 0\n3.3 -56m -56m -56m\n"
        "6.6 -122m -122m -122m\n"
        "[Ramp]\ndV/dt_r 1.0/1n 1.0/1n 1.0/1n\ndV/dt_f 1.0/1n 1.0/1n 1.0/1n\n"
        "[End]\n")
    d = derive.driver_numbers(f.models["NFOLLOW"], z0_ohm=50.0)
    assert d["ok"] and d["rail_to_rail"] is False
    assert d["v_high"] == pytest.approx(2.8, abs=1e-6)       # 3.3 − 0.5
    assert d["v_high_source"] == "zero crossing of [Pullup] + clamps"
    # the stage is 50 Ω behind that 2.8 V level
    assert d["source_impedance_ohm"] == pytest.approx(50.0, rel=1e-6)
    assert any("not a rail-to-rail stage" in w for w in d["warnings"])


def test_a_stage_with_no_resting_level_is_refused():
    # a "pull-down" that never stops sinking: no zero crossing in its table
    f = parse_ibis_text(
        "[IBIS Ver] 3.2\n[Model] PUMP\nModel_type Output\nC_comp 1p 1p 1p\n"
        "[Voltage Range] 5 5 5\n"
        "[Pulldown]\n-5 10m 10m 10m\n10 40m 40m 40m\n"
        "[Pullup]\n-5 50m 50m 50m\n0 0 0 0\n10 -100m -100m -100m\n"
        "[Ramp]\ndV/dt_r 1/1n 1/1n 1/1n\ndV/dt_f 1/1n 1/1n 1/1n\n[End]\n")
    d = derive.driver_numbers(f.models["PUMP"], z0_ohm=50.0)
    assert d["ok"] is False
    assert "[Pulldown] current (typ) does not cross zero" in d["error"]


# --- which model a request means --------------------------------------------

def test_resolve_by_pin_selector_and_model(cmos):
    r = derive.resolve_model(cmos, pin="3")
    assert r["model"].name == "IO33_8MA"
    assert r["info"]["selector"] == {
        "name": "io_sel", "chosen": "IO33_8MA", "by_default": True,
        "options": ["IO33_8MA", "IO33_4MA"]}
    assert r["info"]["pin_rlc"]["c_pin"] == pytest.approx(0.38e-12)
    r = derive.resolve_model(cmos, pin="3", model="IO33_4MA")
    assert r["model"].name == "IO33_4MA"
    assert r["info"]["selector"]["by_default"] is False
    assert derive.resolve_model(cmos, pin="DIN")["model"].name == "IN33"
    assert derive.resolve_model(cmos, model="io_sel")["model"].name == \
        "IO33_8MA"
    assert derive.resolve_model(cmos, model="IN33")["info"]["model"] == "IN33"


@pytest.mark.parametrize("kwargs, needle", [
    ({"pin": "1"}, "pin 1 (VDD) is POWER, not a buffer"),
    ({"pin": "5"}, "is NC, not a buffer"),
    ({"pin": "99"}, "has no pin '99'"),
    ({"pin": "3", "model": "IN33"}, "is not in [Model Selector] io_sel"),
    ({"pin": "4", "model": "IO33_8MA"}, "uses model 'IN33', not 'IO33_8MA'"),
    ({"model": "NOPE"}, "no [Model] 'NOPE'"),
    ({}, "give a model name or a pin"),
    ({"pin": "3", "component": "OTHER"}, "no [Component] 'OTHER'"),
])
def test_resolve_errors_name_what_was_not_found(cmos, kwargs, needle):
    with pytest.raises(IbisError) as exc:
        derive.resolve_model(cmos, **kwargs)
    assert needle in str(exc.value)


# --- the reflection tool ----------------------------------------------------

_PLAIN = {"z0_ohm": 50.0, "source_impedance_ohm": 20.0, "delay_ps": 800.0,
              "load_cap_pf": 2.0, "v_high": 3.3, "rise_time_ps": 150.0}


def test_tool_signature_keeps_every_old_parameter():
    from kicad_mcp.server import analyze_reflection_tool
    params = inspect.signature(analyze_reflection_tool).parameters
    old = ["z0_ohm", "source_impedance_ohm", "length_mm", "eps_eff",
           "delay_ps", "load_impedance_ohm", "load_cap_pf", "v_high",
           "rise_time_ps", "settle_pct", "timeout_s"]
    assert list(params)[:len(old)] == old
    assert params["load_impedance_ohm"].default == 1e6
    assert params["load_cap_pf"].default == 0.0
    assert params["v_high"].default == 3.3
    assert params["rise_time_ps"].default == 100.0
    assert params["settle_pct"].default == 5.0
    assert list(params)[len(old):] == [
        "driver_ibis", "receiver_ibis", "ibis_corner", "ibis_edge_source"]
    for name in ("driver_ibis", "receiver_ibis"):
        assert params[name].default is None


@requires_ngspice
def test_without_a_model_the_tool_is_the_old_tool():
    from kicad_mcp.server import analyze_reflection_tool
    via_tool = analyze_reflection_tool(**_PLAIN)
    direct = simulation.analyze_reflection(**_PLAIN)
    assert via_tool == direct
    assert "ibis" not in via_tool
    assert via_tool["ok"] and via_tool["samples"] > 100
    # positional (z0, source impedance) still works
    assert analyze_reflection_tool(50.0, 20.0, delay_ps=800.0,
                                   load_cap_pf=2.0, rise_time_ps=150.0) \
        == direct


def test_no_source_impedance_and_no_model_is_an_error():
    from kicad_mcp.server import analyze_reflection_tool
    r = analyze_reflection_tool(z0_ohm=50.0, delay_ps=500.0)
    assert r == {"ok": False,
                 "error": "give source_impedance_ohm, or driver_ibis"}


@requires_ngspice
def test_ibis_driver_reproduces_the_hand_calculation():
    vcc, v_launch = _HAND["typ"]
    r_hand = (vcc - v_launch) / (v_launch / 50.0)
    res = analyze_reflection_ibis(
        z0_ohm=50.0, delay_ps=2000.0,
        driver_ibis={"path": str(CMOS), "pin": "3"})
    assert res["ok"], res
    vals = res["ibis"]["values_from_model"]
    assert vals["source_impedance_ohm"]["value"] == pytest.approx(
        r_hand, rel=1e-6)
    assert vals["source_impedance_ohm"]["column"] == "typ"
    assert "[Pullup]" in vals["source_impedance_ohm"]["from"]
    assert vals["v_high"] == {"value": pytest.approx(3.3),
                              "from": "[Pullup Reference]", "column": "typ"}
    assert vals["rise_time_ps"]["value"] == pytest.approx(375.0)
    assert vals["rise_time_ps"]["t_20_80_ps"] == pytest.approx(225.0)
    assert vals["rise_time_ps"]["from"].startswith("[Ramp] dV/dt_r")
    # The transient itself: an under-damped driver (29.6 Ω) into an open
    # 50 Ω line. The first step arriving at the open end doubles, so the
    # receiver peaks at 2·V_launch — the hand-calculated launch level —
    # within 1 %.
    assert res["source_impedance_ohm"] == pytest.approx(r_hand, rel=1e-6)
    assert res["gamma_source"] == pytest.approx(
        (r_hand - 50.0) / (r_hand + 50.0), abs=1e-4)
    assert res["v_max"] == pytest.approx(2.0 * v_launch, rel=0.01)
    assert res["overshoot_pct"] == pytest.approx(
        (2.0 * v_launch / 3.3 - 1.0) * 100.0, abs=1.5)
    # … and it is exactly the plain tool run on those numbers
    plain = simulation.analyze_reflection(
        z0_ohm=50.0, delay_ps=2000.0, source_impedance_ohm=r_hand,
        v_high=3.3, rise_time_ps=vals["rise_time_ps"]["value"])
    extra = {"ibis", "v_high", "rise_time_ps", "load_cap_pf"}
    for key in ("v_max", "v_min", "overshoot_pct", "undershoot_pct",
                "settling_time_ps", "gamma_source", "v_final", "samples"):
        assert res[key] == pytest.approx(plain[key], rel=1e-6, abs=1e-6), key
    assert set(res) - set(plain) == extra
    # the selector default was used, and said so
    assert res["ibis"]["driver"]["selector"]["chosen"] == "IO33_8MA"
    assert any("[Model Selector] io_sel offers 2 models" in w
               for w in res["ibis"]["warnings"])
    assert set(res["ibis"]["driver"]["per_corner"]) == {"typ", "min", "max"}
    assert res["ibis"]["not_modelled"]


@requires_ngspice
def test_ibis_receiver_and_corner():
    res = analyze_reflection_ibis(
        z0_ohm=50.0, delay_ps=1000.0, ibis_corner="fast",
        driver_ibis={"path": str(CMOS), "model": "IO33_4MA"},
        receiver_ibis={"path": str(CMOS), "pin": "4"})
    assert res["ok"], res
    vals = res["ibis"]["values_from_model"]
    assert vals["load_cap_pf"] == {"value": pytest.approx(2.4),
                                   "from": "C_comp", "column": "min"}
    assert vals["source_impedance_ohm"]["column"] == "max"
    assert vals["v_high"]["value"] == pytest.approx(3.6)
    assert vals["rise_time_ps"]["value"] == pytest.approx(340.0 / 0.6)
    assert res["load_cap_pf"] == pytest.approx(2.4)
    assert res["ibis"]["receiver"]["per_corner"] == pytest.approx(
        {"typ": 3.0, "min": 2.4, "max": 3.9})
    assert res["ibis"]["receiver"]["vinh"] == 2.0
    # a receiver model alone, with a hand-entered driver
    only_rx = analyze_reflection_ibis(
        z0_ohm=50.0, source_impedance_ohm=33.0, delay_ps=1000.0,
        receiver_ibis={"path": str(CMOS), "model": "IN33"})
    assert only_rx["ok"]
    assert list(only_rx["ibis"]["values_from_model"]) == ["load_cap_pf"]
    assert only_rx["source_impedance_ohm"] == 33.0


@pytest.mark.parametrize("kwargs, needle", [
    ({"source_impedance_ohm": 25.0,
          "driver_ibis": {"path": str(CMOS), "pin": "3"}},
     "driver_ibis supplies source_impedance_ohm"),
    ({"rise_time_ps": 50.0, "v_high": 1.8,
          "driver_ibis": {"path": str(CMOS), "pin": "3"}},
     "driver_ibis supplies v_high, rise_time_ps"),
    ({"source_impedance_ohm": 25.0, "load_cap_pf": 3.0,
          "receiver_ibis": {"path": str(CMOS), "pin": "4"}},
     "receiver_ibis supplies load_cap_pf"),
    ({"driver_ibis": {"path": str(MIXED), "pin": "A1"}},
     "[External Model]"),
    ({"driver_ibis": {"path": str(MIXED), "pin": "SDA"}},
     "open-drain"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "4"}},
     "cannot be the driver: it is an input"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "3"}, "ibis_corner": "hot"},
     "corner must be one of"),
    ({"driver_ibis": {"path": str(CMOS)}}, "needs 'pin' or 'model'"),
    ({"driver_ibis": {"pin": "3"}}, "needs 'path'"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "3", "corner": "typ"}},
     "unknown key(s) ['corner']"),
    ({"driver_ibis": {"path": str(DATA / "nope.ibs"), "pin": "3"}},
     "cannot read"),
    ({"driver_ibis": {"path": str(CMOS), "pin": "3"},
          "ibis_edge_source": "scope"}, "edge source must be"),
])
def test_ibis_errors_are_structured_and_named(kwargs, needle):
    res = analyze_reflection_ibis(z0_ohm=50.0, delay_ps=500.0, **kwargs)
    assert res["ok"] is False and needle in res["error"], res


# --- describe ---------------------------------------------------------------

def test_describe_ibis_summary_and_derived():
    d = describe_ibis(str(MIXED))
    assert d["ok"] and "derived" not in d
    assert d["unsupported"]["EXT_DRV"] == ["[External Model]"]
    assert {m["name"]: m["model_type"] for m in d["models"]}["OD_OUT"] == \
        "Open_drain"
    assert d["components"][0]["pin_count"] == 10
    d = describe_ibis(str(CMOS), pin="3", z0_ohm=50.0)
    assert d["selected"]["model"] == "IO33_8MA"
    assert set(d["derived"]) == {"typ", "min", "max", "fast", "slow"}
    assert d["derived"]["typ"]["driver"]["source_impedance_ohm"] == \
        pytest.approx(29.6053, abs=1e-4)
    assert d["derived"]["typ"]["receiver"]["load_cap_pf"] == pytest.approx(2.5)
    assert d["model"]["iv_rows"] == {"pulldown": 9, "pullup": 10,
                                     "gnd_clamp": 5, "power_clamp": 5}
    json.dumps(d)                                   # the tool result is JSON
    bad = describe_ibis(str(CMOS), pin="99")
    assert bad["ok"] is False and "has no pin '99'" in bad["error"]
    assert describe_ibis(str(DATA / "nope.ibs"))["ok"] is False


# --- the MCP seam -----------------------------------------------------------

def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


def test_mcp_seam_describe_ibis_model():
    d = _call("describe_ibis_model", {"ibs_path": str(CMOS), "model": "IN33"})
    assert d["ok"] and d["derived"]["max"]["receiver"]["load_cap_pf"] == \
        pytest.approx(3.9)
    assert "it is an input" in d["derived"]["typ"]["driver"]["error"]


def test_mcp_seam_reflection_refuses_external_model_by_name():
    r = _call("analyze_reflection_tool", {
        "z0_ohm": 50.0, "delay_ps": 500.0,
        "driver_ibis": {"path": str(MIXED), "model": "EXT_DRV"}})
    assert r["ok"] is False
    assert "EXT_DRV" in r["error"] and "[External Model]" in r["error"]


@requires_ngspice
def test_mcp_seam_reflection_with_and_without_a_model():
    plain = _call("analyze_reflection_tool", dict(_PLAIN))
    assert plain == simulation.analyze_reflection(**_PLAIN)
    r = _call("analyze_reflection_tool", {
        "z0_ohm": 50.0, "delay_ps": 2000.0,
        "driver_ibis": {"path": str(CMOS), "pin": "DOUT"},
        "receiver_ibis": {"path": str(CMOS), "pin": "DIN"}})
    assert r["ok"], r
    assert r["source_impedance_ohm"] == pytest.approx(29.6053, abs=1e-4)
    assert r["load_cap_pf"] == pytest.approx(3.0)


def test_tools_are_registered_and_grouped():
    import kicad_mcp.server as server
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    assert "describe_ibis_model" in tools
    props = tools["analyze_reflection_tool"].parameters["properties"]
    assert {"driver_ibis", "receiver_ibis", "ibis_corner"} <= set(props)
    assert tools["analyze_reflection_tool"].parameters["required"] == \
        ["z0_ohm"]
    groups = json.loads(
        (REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "describe_ibis_model" in groups["si_pi_rf"]["tools"]


# --- real vendor files (not redistributed; supplied by the environment) -----
#
# file name → (publisher, [IBIS Ver], components, pins, models, selectors).
# All are public downloads; the copies used while developing SR-2593 came from
# the test corpus of github.com/kamratia1/pybis2spice (test/ibis/) and, for
# the XC9500XL file, github.com/ProbablyNotArtyom/Blitz (PLD/CPLD/mux.ibs).
_REAL = {
    "hct1g08.ibs": ("NXP 74HCT1G08", "3.2", 2, 10, 2, 0),
    "sn74lvc2t45.ibs": ("TI SN74LVC2T45", "3.2", 4, 32, 12, 3),
    "stm32g031_041_ufqfpn32.ibs": ("ST STM32G031/041", "4.2", 1, 32, 60, 4),
    "mux.ibs": ("Xilinx XC9500XL", "3.2", 1, 47, 2, 0),
    "ideal_driver.ibs": ("IBIS sample, [External Model]", "4.1", 1, 1, 1, 0),
}
_SAMPLES = os.environ.get("KICAD_MCP_IBIS_SAMPLES")


def _real(name: str) -> Path:
    if not _SAMPLES:
        pytest.skip("KICAD_MCP_IBIS_SAMPLES not set (vendor IBIS files are "
                    "not redistributed with the repo)")
    path = Path(_SAMPLES) / name
    if not path.is_file():
        pytest.skip(f"{name} not in KICAD_MCP_IBIS_SAMPLES")
    return path


@pytest.mark.parametrize("name", sorted(_REAL))
def test_real_file_parses_and_round_trips(name):
    _, ver, n_comp, n_pins, n_models, n_sel = _REAL[name]
    f = parse_ibis(_real(name))
    assert f.header["ibis_ver"] == ver and f.ended and f.warnings == []
    assert len(f.components) == n_comp
    assert sum(len(c.pins) for c in f.components) == n_pins
    assert len(f.models) == n_models
    assert len(f.model_selectors) == n_sel
    again = parse_ibis_text(dump_ibis(f))
    assert supported_view(again) == supported_view(f)
    # corners: every model states C_comp in all three columns or says NA
    for m in f.models.values():
        assert m.c_comp is not None and m.c_comp.typ is not None


def _launch_into(m, corner, refs, r_fix) -> float:
    """Pad level with the buffer driving high into ``r_fix`` to the low rail."""
    gnd = refs["pulldown"]
    return derive._bisect(
        lambda v: -derive.pad_current(m, v, state="high", column=corner,
                                      refs=refs) - (v - gnd) / r_fix,
        gnd - 1.0, refs["pullup"] + 1.0)


@pytest.mark.parametrize("name", [
    "hct1g08.ibs", "sn74lvc2t45.ibs", "stm32g031_041_ufqfpn32.ibs", "mux.ibs"])
def test_real_iv_launch_level_matches_the_files_own_waveforms(name):
    """The level the I-V tables launch into ``R_fixture`` (a DC statement)
    against the settled level of the ``[Rising Waveform]`` into that same
    fixture (a transient one). 1.5 % of the rail, every model, every corner.
    """
    f = parse_ibis(_real(name))
    checked = 0
    for m in f.models.values():
        for corner in ("typ", "min", "max"):
            lv = derive.static_levels(m, column=corner)
            for w in m.rising_waveforms:
                pts = w.column(corner)
                r_fix = w.fixture.get("r_fixture")
                if (len(pts) < 2 or not r_fix or not lv["ok"]
                        or w.fixture.get("v_fixture", 0.0)
                        != lv["refs"]["pulldown"]):
                    continue
                v_iv = _launch_into(m, corner, lv["refs"], r_fix)
                span = lv["refs"]["pullup"] - lv["refs"]["pulldown"]
                assert abs(v_iv - pts[-1][1]) <= 0.015 * span, (
                    m.name, corner, v_iv, pts[-1][1])
                checked += 1
    assert checked >= 3


def test_real_hct1g08_numbers():
    f = parse_ibis(_real("hct1g08.ibs"))
    m = derive.resolve_model(f, pin="4", component="74HCT1G08_GW")["model"]
    assert m.name == "HCT1G08_OUTN_50" and m.model_type == "Output"
    rows = {c: derive.driver_numbers(m, z0_ohm=50.0, corner=c)
            for c in ("typ", "min", "max")}
    # The file's [Ramp] (R_load = 50) states 60 % of the swing into 50 Ω:
    # 1.8800 / 1.0207 / 2.7029 V. The I-V load line must launch that swing.
    for corner, dv in (("typ", 1.8800), ("min", 1.0207), ("max", 2.7029)):
        assert 0.6 * rows[corner]["rising"]["v_launch"] == pytest.approx(
            dv, rel=2e-3)
    assert rows["typ"]["source_impedance_ohm"] == pytest.approx(29.8, abs=0.1)
    assert rows["min"]["source_impedance_ohm"] == pytest.approx(82.2, abs=0.2)
    assert rows["max"]["source_impedance_ohm"] == pytest.approx(11.05,
                                                                abs=0.1)
    assert rows["typ"]["t_20_80_ps"] == pytest.approx(526.12)
    assert rows["typ"]["edge"]["waveform_over_ramp"] == pytest.approx(
        1.0, abs=0.03)
    rx = derive.receiver_numbers(f.models["HCT1G08_IN_50"], corner="max")
    assert rx["load_cap_pf"] == pytest.approx(5.2328)


def test_real_external_model_is_refused_by_name():
    f = parse_ibis(_real("ideal_driver.ibs"))
    assert f.unsupported() == {"VHDLAMS-DRV": ["[External Model]"]}
    r = analyze_reflection_ibis(
        z0_ohm=50.0, delay_ps=500.0,
        driver_ibis={"path": str(_real("ideal_driver.ibs")),
                     "model": "VHDLAMS-DRV"})
    assert r["ok"] is False and "[External Model]" in r["error"]
