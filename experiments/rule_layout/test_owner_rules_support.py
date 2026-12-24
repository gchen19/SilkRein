"""owner_rules_support.py against small sheets: each check has a sheet that keeps it and one that breaks only it.

    .venv/bin/python -m pytest -q experiments/rule_layout/test_owner_rules_support.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import owner_rules_support as S
from kit import Drawing
from test_owner_rules import bad, good, mk

ESD = ("USBLC6", [("1", "IO1", "passive"), ("2", "GND", "passive")], [("6", "IO1", "passive")])
MCU = ("MCU", [("1", "A", "input"), ("2", "B", "input"), ("3", "GND", "power_in")], [])
SPLIT = ("SPLIT", [("1", "IN", "input")], [("2", "OUT", "output")])
LDO = ("LDO", [("1", "IN", "power_in")], [("2", "OUT", "power_out")])
RES, CAP = ("1k", "Device:R", {}), ("100nF", "Device:C", {})
JACK = ("IO", "Connector_Generic:Conn_01x02", {})


def judge(d, tmp_path):
    f = tmp_path / "s.kicad_sch"
    f.write_text(d.emit())
    r = S.check(f, d.spec)
    assert all(x["checked"] for x in r.values()), r
    return r


def only(r, rule, *words):
    bad(r, rule, *words)
    assert [k for k in S.RULES if r[k]["findings"]] == [rule]


def join(d, net, a, b, how):
    """Between two pins: a wire with one corner, or a name at each."""
    (x, y), (u, w) = d.pin(*a).at, d.pin(*b).at
    if how == "wire":
        d.wire(net, (x, y), *([] if x == u or y == w else [(u, y)]), (u, w))
    else:
        d.label(net, (x, y), "right")
        d.label(net, (u, w), "left")


# --- protection --------------------------------------------------------------------------------------------------
def usb(connector, chip):
    d = Drawing(mk({"J1": JACK, "U4": ("USBLC6", "x:USBLC6", {}), "U1": ("MCU", "x:MCU", {})},
                   {"DP": "J1.1 U4.1 U4.6 U1.1", "GND": "J1.2 U4.2 U1.3"}, [ESD, MCU]))
    d.place("J1", (50.8, 101.6), mirror="y")
    d.place("U4", (101.6, 101.6))
    d.place("U1", (152.4, 101.6))
    join(d, "DP", ("J1", 1), ("U4", 1), connector)
    join(d, "DP", ("U4", 6), ("U1", 1), chip)
    for ref, n in (("J1", 2), ("U4", 2), ("U1", 3)):
        d.power("GND", d.pin(ref, n).at)
    return d


@pytest.mark.parametrize("chip", ["wire", "name"])
def test_protection_wired_to_its_connector_passes_and_the_chip_side_may_go_by_name(tmp_path, chip):
    good(judge(usb("wire", chip), tmp_path), "protection")


def test_protection_joined_to_its_connector_by_name(tmp_path):
    only(judge(usb("name", "wire"), tmp_path), "protection", "U4", "J1", "DP")


# --- crystal -----------------------------------------------------------------------------------------------------
def clock(how):
    d = Drawing(mk({"U1": ("MCU", "x:MCU", {}), "Y1": ("16MHz", "Device:Crystal", {}), "C1": CAP, "C2": CAP},
                   {"XIN": "U1.1 Y1.1 C1.1", "XOUT": "U1.2 Y1.2 C2.1", "GND": "U1.3 C1.2 C2.2"}, [MCU]))
    d.place("U1", (152.4, 101.6))
    d.place("Y1", (101.6, 91.44))
    a, b = d.pin("Y1", 1).at, d.pin("Y1", 2).at
    for ref, p, net in (("C1", a, "XIN"), ("C2", b, "XOUT")):
        x = p[0] + (-10.16 if ref == "C1" else 5.08)
        d.place(ref, (x, p[1] + 3.81))
        d.wire(net, p, d.pin(ref, 1).at)
        d.power("GND", d.pin(ref, 2).at)
    for net, n, p in (("XIN", 1, a), ("XOUT", 2, b)):
        q = d.pin("U1", n).at
        if how == "wire":
            y = 78.74 if n == 1 else p[1]
            d.wire(net, p, (p[0], y), (q[0] - 2.54 * n, y), (q[0] - 2.54 * n, q[1]), q)
        else:
            d.label(net, q, "left")
            d.label(net, p, "right")
    d.power("GND", d.pin("U1", 3).at)
    return d


def test_crystal_wired_passes_and_its_distance_is_told(tmp_path):
    r = judge(clock("wire"), tmp_path)
    good(r, "crystal")
    assert 30 < r["crystal"]["wire_to_chip_mm"]["Y1"] < 120


def test_crystal_joined_by_name(tmp_path):
    only(judge(clock("name"), tmp_path), "crystal", "Y1", "U1", "XIN", "XOUT")


# --- ground and supplies as symbols --------------------------------------------------------------------------------
def rail(box, net="+3V3", text=False):
    d = Drawing(mk({"U1": (box[0], f"x:{box[0]}", {}), "C1": CAP}, {"IN": "U1.1", net: "U1.2 C1.1", "GND": "C1.2"}, [box]))
    d.place("U1", (101.6, 101.6))
    x, y = d.pin("U1", 2).at
    d.place("C1", (x + 12.7, y + 3.81))
    d.wire(net, (x, y), d.pin("C1", 1).at)
    (d.label if text else d.power)(net, (x + 7.62, y))
    (d.label if text and net == "+3V3" and box is LDO else d.power)("GND", d.pin("C1", 2).at)
    return d


def test_supply_and_ground_symbols_pass(tmp_path):
    good(judge(rail(LDO), tmp_path), "symbols")


def test_supply_and_ground_as_text(tmp_path):
    r = judge(rail(LDO, text=True), tmp_path)
    only(r, "symbols", "+3V3", "GND", "C1")
    assert len(r["symbols"]["findings"]) == 2


def test_a_supply_made_by_a_plain_output_keeps_its_name(tmp_path):
    r = judge(rail(SPLIT, text=True), tmp_path)
    assert "+3V3" in r["symbols"]["made_by_an_output"]
    assert not r["symbols"]["findings"]


# --- input filter and the shape of its wires ------------------------------------------------------------------------
def rc(connector="wire", step=0.0, cap="wire", clamp=False):
    more = {"U4": ("USBLC6", "x:USBLC6", {})} if clamp else {}
    d = Drawing(mk({"J1": JACK, "R1": RES, "C1": CAP, "U1": ("MCU", "x:MCU", {}), **more},
                   {"AIN": "J1.1 R1.1" + " U4.1" * clamp, "AIN_F": "R1.2 C1.1 U1.1", "GND": "J1.2 C1.2 U1.3" + " U4.2" * clamp}, [MCU, ESD]))
    if clamp:
        d.place("U4", (101.6, 152.4))
        d.label("AIN", d.pin("U4", 1).at, "left")
        d.power("GND", d.pin("U4", 2).at)
    d.place("J1", (50.8, 101.6), mirror="y")
    x, y = d.pin("J1", 1).at
    d.place("R1", (x + 15.24, y), rot=90)
    if d.pin("R1", 1).at[0] > d.pin("R1", 2).at[0]:
        d.place("R1", (x + 15.24, y), rot=270)
    join(d, "AIN", ("J1", 1), ("R1", 1), connector)
    a = d.pin("R1", 2).at
    d.place("C1", (a[0] + 12.7, a[1] + 12.7))
    c = d.pin("C1", 1).at
    if cap == "name":
        d.label("AIN_F", c, "left")
    elif step:
        mid = a[0] + 6.35
        d.wire("AIN_F", a, (mid, a[1]), (mid, a[1] + step), (c[0], a[1] + step), c)
    else:
        d.wire("AIN_F", a, (c[0], a[1]), c)
    d.label("AIN_F", a, "right")
    d.place("U1", (152.4, 101.6))
    d.label("AIN_F", d.pin("U1", 1).at, "left")
    for ref, n in (("J1", 2), ("C1", 2), ("U1", 3)):
        d.power("GND", d.pin(ref, n).at)
    return d


def test_filter_wired_to_its_connector_passes(tmp_path):
    r = judge(rc(), tmp_path)
    good(r, "filter")
    good(r, "wires")


def test_filter_joined_by_name(tmp_path):
    only(judge(rc(connector="name"), tmp_path), "filter", "R1", "AIN", "J1")


def test_small_kink(tmp_path):
    only(judge(rc(step=1.27), tmp_path), "wires", "kink of 1.27", "AIN_F")


@pytest.mark.parametrize("step", [0.01, 5.08])
def test_rounding_and_a_real_bend_are_no_kink(tmp_path, step):
    good(judge(rc(step=step), tmp_path), "wires")


def button(shift):
    """The owner's case: a pull-up and a capacitor at the same height, joined from the lower to the upper pin."""
    d = Drawing(mk({"R1": RES, "C1": CAP}, {"+3V3": "R1.1", "RESET": "R1.2 C1.1", "GND": "C1.2"}))
    d.place("R1", (101.6, 101.6))
    d.place("C1", (114.3, 101.6 + shift))
    a, c = d.pin("R1", 2).at, d.pin("C1", 1).at
    if shift:
        d.wire("RESET", a, (c[0], a[1]), c)
    else:
        d.wire("RESET", a, (a[0], a[1] + 2.54), (a[0] + 5.08, a[1] + 2.54), (a[0] + 5.08, c[1] - 2.54), (c[0], c[1] - 2.54), c)
    d.power("+3V3", d.pin("R1", 1).at)
    d.power("GND", d.pin("C1", 2).at)
    return d


def test_wire_that_doubles_back(tmp_path):
    only(judge(button(0), tmp_path), "wires", "R1", "C1", "RESET", "doubles back")


def test_capacitor_below_the_pull_up_is_straight(tmp_path):
    good(judge(button(12.7), tmp_path), "wires")


def test_an_unreadable_sheet_is_not_a_pass(tmp_path):
    f = tmp_path / "s.kicad_sch"
    f.write_text("(kicad_sch")
    r = S.check(f, {"parts": [], "nets": []})
    assert set(r) == set(S.RULES)
    assert not any(x["checked"] for x in r.values())


# --- cases an independent review found (2026-12-23) ------------------------------------------------------------------
def test_filter_whose_capacitor_is_joined_by_name(tmp_path):
    only(judge(rc(cap="name"), tmp_path), "filter", "R1", "C1", "AIN_F")


def test_a_clamp_on_the_line_does_not_hide_the_filter(tmp_path):
    bad(judge(rc(connector="name", clamp=True), tmp_path), "filter", "R1", "J1")


@pytest.mark.parametrize("value,symbol,purpose,yes", [
    ("x", "Device:D_TVS", "", True), ("SM712", "Device:D", "", True), ("P6SMB15CA", "Device:D", "", True), ("NUP2105L", "Device:D", "", True),
    ("x", "Device:D", "ESD clamp", True), ("10", "Device:R", "limits ESD current", False), ("1N4148", "Device:D", "flyback", False),
    ("removal", "Device:D", "", False)])
def test_what_counts_as_a_protection_part(tmp_path, value, symbol, purpose, yes):
    spec = mk({"D1": (value, symbol, {"purpose": purpose}), "R1": RES}, {"A": "D1.1 R1.1", "GND": "D1.2 R1.2"})
    d = Drawing(spec)
    d.place("D1", (101.6, 101.6))
    d.place("R1", (152.4, 101.6))
    f = tmp_path / "s.kicad_sch"
    f.write_text(d.emit())
    assert S._is_clamp(S.View(f, spec), "D1") is yes


def series_clock(how, across=True):
    """Crystal, 1 k in series to the chip, and a feedback resistor from pin to pin of the crystal."""
    nets = {"XIN": "U1.1 Y1.1" + " R2.1" * across, "XR": "Y1.2 R1.1" + " R2.2" * across, "XOUT": "R1.2 U1.2", "GND": "U1.3"}
    d = Drawing(mk({"U1": ("MCU", "x:MCU", {}), "Y1": ("16MHz", "Device:Crystal", {}), "R1": RES} | ({"R2": ("1M", "Device:R", {})} if across else {}),
                   nets, [MCU]))
    d.place("U1", (177.8, 101.6))
    d.place("Y1", (101.6, 101.6))
    d.place("R1", (127, 101.6), rot=90)
    if d.pin("R1", 1).at[0] > d.pin("R1", 2).at[0]:
        d.place("R1", (127, 101.6), rot=270)
    q = d.pin("U1", 1).at
    y1 = d.pin("Y1", 1).at
    d.wire("XIN", y1, (y1[0], 76.2), (q[0] - 5.08, 76.2), (q[0] - 5.08, q[1]), q)
    join(d, "XR", ("Y1", 2), ("R1", 1), how)
    a, b = d.pin("R1", 2).at, d.pin("U1", 2).at
    d.wire("XOUT", a, (a[0] + 5.08, a[1]), (a[0] + 5.08, b[1]), b)
    if across:
        d.place("R2", (101.6, 127))
        d.label("XIN", d.pin("R2", 1).at, "right")
        d.label("XIN", y1, "left")
        d.label("XR", d.pin("R2", 2).at, "right")
        d.label("XR", d.pin("Y1", 2).at, "right")
    d.power("GND", d.pin("U1", 3).at)
    return d


@pytest.mark.parametrize("across", [False, True])
def test_crystal_through_its_series_resistor(tmp_path, across):
    good(judge(series_clock("wire", across), tmp_path), "crystal")
    bad(judge(series_clock("name", across), tmp_path), "crystal", "Y1", "R1", "XR")


@pytest.mark.parametrize("gone", ["U1", "C1"])
def test_a_part_that_is_not_on_the_sheet_is_never_a_pass(tmp_path, gone):
    whole = clock("wire")
    spec = whole.spec
    less = {**spec, "parts": [p for p in spec["parts"] if p["ref"] != gone],
            "nets": [{**n, "nodes": [q for q in n["nodes"] if q[0] != gone]} for n in spec["nets"]]}
    d = Drawing(less)
    for ref, at in (("U1", (152.4, 101.6)), ("Y1", (101.6, 91.44)), ("C1", (88.9, 101.6)), ("C2", (114.3, 101.6))):
        if ref != gone:
            d.place(ref, at)
    f = tmp_path / "s.kicad_sch"
    f.write_text(d.emit())
    r = S.check(f, spec)
    assert not any(x["checked"] and x.get("ok") is not False for x in r.values()), r


def test_a_net_name_with_a_slash(tmp_path):
    d = rail(LDO, "/+3V3", text=True)
    assert "/+3V3" not in judge(d, tmp_path)["symbols"]["made_by_an_output"]
    bad(judge(d, tmp_path), "symbols", "+3V3")
    assert not judge(rail(LDO, "SEL/VCC", text=True), tmp_path)["symbols"]["findings"]


def fan(pitch, shift=0.0):
    """Three resistors in a column, each wired to a chip pin."""
    chip = ("COMB", [(str(i), f"P{i}", "input") for i in (1, 2, 3)], [])
    d = Drawing(mk({"U1": ("COMB", "x:COMB", {})} | {f"R{i}": RES for i in (1, 2, 3)},
                   {f"S{i}": f"R{i}.2 U1.{i}" for i in (1, 2, 3)}, [chip]))
    d.place("U1", (152.4, 101.6))
    for i in (1, 2, 3):
        q = d.pin("U1", i).at
        at = (q[0] - 38.1, d.pin("U1", 2).at[1] + (i - 2) * pitch + shift)
        d.place(f"R{i}", at, rot=90)
        if d.pin(f"R{i}", 2).at[0] < d.pin(f"R{i}", 1).at[0]:
            d.place(f"R{i}", at, rot=270)
        a, mid = d.pin(f"R{i}", 2).at, q[0] - 7.62 - 2.54 * (i % 2)
        d.wire(f"S{i}", a, *([(mid, a[1]), (mid, q[1])] if abs(a[1] - q[1]) > .01 else []), q)
    return d


def test_a_fan_to_closer_pins_is_no_kink_but_a_whole_column_off_by_one_step_is(tmp_path):
    pin_pitch = abs(fan(5.08).pin("U1", 2).at[1] - fan(5.08).pin("U1", 1).at[1])
    good(judge(fan(pin_pitch + 1.27), tmp_path), "wires")
    only(judge(fan(pin_pitch, 1.27), tmp_path), "wires", "kink of 1.27")


def test_branches_set_off_from_each_other_are_no_kink(tmp_path):
    d = Drawing(mk({f"R{i}": RES for i in range(1, 5)}, {"A": "R1.2 R2.1 R3.2 R4.1"}))
    at = {"R1": (76.2, 101.6), "R2": (127, 102.87), "R3": (101.6, 76.2), "R4": (101.6, 127)}
    for ref, xy in at.items():
        d.place(ref, xy, rot=90 if ref in ("R1", "R2") else 0)
    for ref, n, more in (("R1", 2, -1), ("R2", 1, 1)):
        if (d.pin(ref, n).at[0] - at[ref][0]) * more > 0:
            d.place(ref, at[ref], rot=270)
    a, b, c, e = (d.pin(r, n).at for r, n in (("R1", 2), ("R2", 1), ("R3", 2), ("R4", 1)))
    d.wire("A", c, e)
    d.wire("A", a, (c[0], a[1]))
    d.wire("A", (c[0], b[1]), b)
    good(judge(d, tmp_path), "wires")


def test_doubling_back_beside_a_switch(tmp_path):
    d = Drawing(mk({"R1": RES, "SW1": ("KEY", "Switch:SW_Push", {})}, {"+3V3": "R1.1", "RESET": "R1.2 SW1.2", "GND": "SW1.1"}))
    d.place("R1", (101.6, 101.6))
    d.place("SW1", (114.3, 101.6), rot=90)
    if d.pin("SW1", 2).at[1] > d.pin("SW1", 1).at[1]:
        d.place("SW1", (114.3, 101.6), rot=270)
    a, c = d.pin("R1", 2).at, d.pin("SW1", 2).at
    d.wire("RESET", a, (a[0], a[1] + 5.08), (a[0] + 5.08, a[1] + 5.08), (a[0] + 5.08, c[1] - 5.08), (c[0], c[1] - 5.08), c)
    d.power("+3V3", d.pin("R1", 1).at)
    d.power("GND", d.pin("SW1", 1).at)
    only(judge(d, tmp_path), "wires", "R1", "SW1", "doubles back")
