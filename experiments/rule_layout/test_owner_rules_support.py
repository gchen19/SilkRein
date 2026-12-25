"""owner_rules_support.py against small sheets: each check has a sheet that keeps it and one that breaks only it.

    .venv/bin/python -m pytest -q experiments/rule_layout/test_owner_rules_support.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import owner_rules as O
import owner_rules_support as S
from kit import Drawing
from owner_rules import View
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


def array_on_a_bus(split=False, five=None):
    """Eight lines from a connector to a clamp array over a bus, or over two that share only their name, and its 5 V."""
    ds, y = [f"D{i}" for i in range(8)], 101.6
    pins = [(str(i + 1), f"IO{i}", "passive") for i in range(8)] + [("9", "5V", "passive")]
    lines = {x: f"J1.{i + 1} U4.{i + 1}" for i, x in enumerate(ds)}
    d = Drawing(mk({"J1": ("IO", "Connector_Generic:Conn_01x09", {}), "U4": ("TPD8E003", "x:TPD8E003", {})},
                   {**lines, "CON_5V": "J1.9 U4.9"}, [("TPD8E003", pins, [])]))
    d.place("J1", (50.8, y), mirror="y")
    d.place("U4", (139.7, y))
    for i, x in enumerate(ds):
        for ref, s, side in (("J1", 1, "left"), ("U4", -1, "right")):
            at = d.pin(ref, i + 1).at
            tip = (at[0] + s * 10.16, at[1])
            d.wire(x, at, tip)
            d.label(x, tip, side)
            d.bus_entry(tip, (s, 1))
    xa, xb = d.pin("J1", 1).at[0] + 12.7, d.pin("U4", 1).at[0] - 12.7
    a, b = [(xa, y - 25.4), (xa, y + 25.4)], [(xb, y + 25.4), (xb, y - 25.4)]
    if split:
        d.bus(ds, *a, label_at=a[1])
        d.bus(ds, *b, label_at=b[0])
    else:
        d.bus(ds, *a, *b, label_at=(xa + 5.08, y + 25.4))
    for ref in ("J1", "U4"):
        at = d.pin(ref, 9).at
        if five == "symbol":
            d.power("CON_5V", at)
        else:
            d.label("CON_5V", at, "right")
    return d


def test_protection_a_drawn_bus_joins_like_wires(tmp_path):
    good(judge(array_on_a_bus(five="symbol"), tmp_path), "protection")


def test_protection_a_bus_in_two_pieces_joins_by_name_only(tmp_path):
    r = judge(array_on_a_bus(split=True, five="symbol"), tmp_path)
    bad(r, "protection", "U4", "J1", "D0", "D7")
    assert "CON_5V" not in r["protection"]["findings"][0]["what"]


def test_protection_a_line_beside_the_bus_joined_by_name(tmp_path):
    r = judge(array_on_a_bus(), tmp_path)
    bad(r, "protection", "CON_5V")
    assert "D0" not in r["protection"]["findings"][0]["what"]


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
    (d.label if text else d.power)(net, d.pin("C1", 1).at)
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


@pytest.mark.parametrize("step", [0.01, 2.54, 5.08])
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
    ("removal", "Device:D", "", False), ("PRTR5V0U2X", "Device:D", "", True),
    ("TPD4E05U06", "Device:D", "", True), ("smbj15a", "Device:D", "", True), ("CM1213A", "Device:D", "", True), ("x", "Device:Varistor", "", True),
    ("MOV-07D", "Device:D", "", True), ("GDT 90V", "Device:D", "", True), ("PESD5V0S1BA", "Device:D", "", True), ("SP3012", "Device:D", "", True),
    ("SP3085E", "Device:D", "", False), ("MAX3491ESD", "Device:D", "", False)])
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


def fan(offsets, chip="Connector_Generic:Conn_01x03", caps=False):
    """Resistors in a column, each wired to a pin of J1 (2.54 mm apart) or U1 (5.08 mm); offsets in mm from the height of its pin."""
    ref = "J1" if "Conn" in chip else "U1"
    n = len(offsets)
    comb = ("COMB", [(str(i), f"P{i}", "input") for i in (1, 2, 3)], [])
    d = Drawing(mk({ref: ("COMB", chip, {})} | {f"R{i + 1}": RES for i in range(n)} | ({f"C{i + 1}": CAP for i in range(n)} if caps else {}),
                   {f"S{i + 1}": f"R{i + 1}.2 {ref}.{i + 1}" + f" C{i + 1}.1" * caps for i in range(n)} | ({"GND": " ".join(f"C{i + 1}.2" for i in range(n))} if caps else {}),
                   [comb]))
    d.place(ref, (177.8, 101.6))
    for i, off in enumerate(offsets):
        q = d.pin(ref, i + 1).at
        me = f"R{i + 1}"
        at = (q[0] - 63.5, q[1] + off)
        d.place(me, at, rot=90)
        if d.pin(me, 2).at[0] < d.pin(me, 1).at[0]:
            d.place(me, at, rot=270)
        a, mid = d.pin(me, 2).at, q[0] - 7.62 - 2.54 * (i % 2)
        if caps:
            up = -1 if i == 0 else 1
            c = (a[0] + 10.16 * (i + 1), a[1] + up * 8.89)
            d.place(f"C{i + 1}", c, rot=0 if up > 0 else 180)
            pin = d.pin(f"C{i + 1}", 1).at
            d.wire(f"S{i + 1}", a, (pin[0], a[1]))
            d.wire(f"S{i + 1}", (pin[0], a[1]), pin)
            d.power("GND", d.pin(f"C{i + 1}", 2).at)
            a = (pin[0], a[1])
        d.wire(f"S{i + 1}", a, *([(mid, a[1]), (mid, q[1])] if abs(off) > .01 else []), q)
    return d


@pytest.mark.parametrize("caps", [False, True])
def test_a_fan_to_pins_closer_than_parts_can_stand_is_no_kink(tmp_path, caps):
    good(judge(fan((-1.27, 1.27), caps=caps), tmp_path), "wires")


@pytest.mark.parametrize("offsets,chip", [((1.27, 1.27, 1.27), "Connector_Generic:Conn_01x03"), ((0, 1.27, 0), "x:COMB"), ((-1.27, 1.27), "x:COMB")])
def test_a_part_that_could_line_up_with_its_pin_is_a_kink(tmp_path, offsets, chip):
    only(judge(fan(offsets, chip), tmp_path), "wires", "kink of 1.27")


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


# --- limits a mutation run found untested ------------------------------------------------------------------------------
def pair(turn, drop, apart=12.7):
    """C1 and C2 side by side, the upper pin of C1 joined to a pin of C2 that stands `drop` mm lower than its own."""
    d = Drawing(mk({"C1": CAP, "C2": CAP}, {"A": "C1.1 C2.1", "GND": "C1.2 C2.2"}))
    d.place("C1", (101.6, 101.6))
    d.place("C2", (101.6 + apart, 101.6 + drop), rot=turn)
    a, b = d.pin("C1", 1).at, d.pin("C2", 1).at
    d.wire("A", a, (108, a[1]), (108, b[1]), b) if abs(a[1] - b[1]) > .01 else d.wire("A", a, b)
    for c in ("C1", "C2"):
        d.power("GND", d.pin(c, 2).at)
    return d


def test_same_ends_or_little_overlap_is_not_doubling_back(tmp_path):
    good(judge(pair(0, 0), tmp_path), "wires")
    good(judge(pair(180, -5.08), tmp_path), "wires")
    good(judge(pair(180, 0, apart=101.6), tmp_path), "wires")
    only(judge(pair(180, 0), tmp_path), "wires", "C1", "C2", "doubles back")


def test_crystal_with_everything_by_name_fails_in_both_arms(tmp_path):
    spec = series_clock("wire").spec
    for wired in ((), ("Y1.2", "R1.1")):                                     # nothing wired; crystal to R1 wired, R1 to the chip by name
        d = Drawing(spec)
        for ref, at, rot in (("U1", (177.8, 101.6), 0), ("Y1", (101.6, 101.6), 0), ("R1", (127, 101.6), 90), ("R2", (101.6, 127), 0)):
            d.place(ref, at, rot=rot)
        if d.pin("R1", 1).at[0] > d.pin("R1", 2).at[0]:
            d.place("R1", (127, 101.6), rot=270)
        for n in spec["nets"]:
            for ref, p in n["nodes"]:
                if n["name"] == "GND":
                    d.power("GND", d.pin(ref, p).at)
                else:
                    d.label(n["name"], d.pin(ref, p).at)
        if wired:
            d.wire("XR", d.pin("Y1", 2).at, d.pin("R1", 1).at)
        bad(judge(d, tmp_path), "crystal", "Y1", "XR")


def test_crystal_wired_to_a_connector_only(tmp_path):
    d = Drawing(mk({"U1": ("MCU", "x:MCU", {}), "Y1": ("16MHz", "Device:Crystal", {}), "J1": JACK}, {"XIN": "Y1.1 U1.1 J1.1", "XOUT": "Y1.2 U1.2"}, [MCU]))
    d.place("U1", (177.8, 101.6))
    d.place("Y1", (101.6, 101.6))
    d.place("J1", (63.5, 101.6), mirror="y")
    join(d, "XIN", ("J1", 1), ("Y1", 1), "wire")
    d.label("XIN", d.pin("U1", 1).at, "left")
    d.label("XIN", d.pin("J1", 1).at, "right")
    join(d, "XOUT", ("Y1", 2), ("U1", 2), "wire")
    bad(judge(d, tmp_path), "crystal", "Y1", "U1", "XIN")


def test_which_names_must_be_symbols(tmp_path):
    good(judge(rail(LDO, "VIN_12V", text=True), tmp_path), "symbols")            # KiCad has no such symbol
    d = rail(LDO)
    d.label("+3V3", d.pin("U1", 2).at, "right")                                  # a name beside the symbol of the same piece
    good(judge(d, tmp_path), "symbols")
    d = Drawing(mk({"C1": CAP, "R1": RES}, {"A": "C1.1 R1.1", "PGND": "C1.2 R1.2"}))
    d.place("C1", (101.6, 101.6))
    d.place("R1", (127, 101.6))
    d.wire("A", d.pin("C1", 1).at, (d.pin("C1", 1).at[0], 88.9), (d.pin("R1", 1).at[0], 88.9), d.pin("R1", 1).at)
    for ref in ("C1", "R1"):
        d.label("PGND", d.pin(ref, 2).at)
    bad(judge(d, tmp_path), "symbols", "PGND", "ground symbol")


def test_an_output_strapped_to_ground_did_not_make_it(tmp_path):
    chip = ("SENS", [("1", "SDO", "output"), ("2", "GND", "power_in")], [])
    d = Drawing(mk({"U1": ("SENS", "x:SENS", {}), "C1": CAP, "R1": RES}, {"A": "C1.1 R1.1", "GND": "U1.1 U1.2 C1.2 R1.2"}, [chip]))
    for ref, at in (("U1", (152.4, 101.6)), ("C1", (101.6, 101.6)), ("R1", (76.2, 101.6))):
        d.place(ref, at)
    for ref, n in (("U1", 1), ("U1", 2), ("C1", 2), ("R1", 2)):
        d.label("GND", d.pin(ref, n).at, "left")
    for ref in ("C1", "R1"):
        d.label("A", d.pin(ref, 1).at)
    bad(judge(d, tmp_path), "symbols", "GND")


CHILD = """
	(sheet (at 200 200) (size 20 10) (uuid "00000000-0000-4000-8000-000000000001")
		(property "Sheetname" "a" (at 200 199 0)) (property "Sheetfile" "a.kicad_sch" (at 200 211 0)))
)"""


@pytest.mark.parametrize("how", ["wire", "name"])
def test_child_sheets_are_no_pass_and_hide_no_fault(tmp_path, how):
    d = usb(how, "wire")
    f = tmp_path / "s.kicad_sch"
    f.write_text(d.emit().rstrip().removesuffix(")") + CHILD)
    r = S.check(f, d.spec)
    assert not any(x["checked"] and x.get("ok") for x in r.values())
    assert r["protection"].get("ok") is (False if how == "name" else None)
    assert "child sheet" in r["symbols"]["why"]


def lines(parts, nets, wires, chips=()):
    """Every pin gets its net's name, or a power symbol; `wires` adds [net, pin, pin]."""
    d = Drawing(mk(parts, nets, list(chips)))
    for i, ref in enumerate(parts):
        d.place(ref, (63.5 + 38.1 * i, 101.6), mirror="y" if ref == "J1" else None)
    for net, qs in nets.items():
        for q in qs.split():
            at = d.pin(*q.split(".")).at
            (d.power if net in ("GND", "+5V") else d.label)(net, at)
    for net, a, b in wires:
        d.wire(net, d.pin(*a).at, d.pin(*b).at)
    return d


OUTC = ("OUTC", [], [("1", "OUT", "output")])


@pytest.mark.parametrize("nets,applies", [
    ({"AIN": "J1.1 R1.1", "F": "R1.2 C1.1 U1.1", "GND": "C1.2 U1.3"}, True),
    ({"AIN": "J1.1 R1.2", "F": "R1.1 C1.1 U1.1", "GND": "C1.2 U1.3"}, True),      # either way round
    ({"AIN": "J1.1 R1.1", "F": "R1.2 U1.1", "GND": "C1.2 U1.3 C1.1"}, False),     # no capacitor
    ({"AIN": "J1.1 R1.1", "F": "R1.2 C1.1", "GND": "C1.2 U1.3"}, False),          # nothing reads it
    ({"AIN": "J1.1 R1.1 U1.2", "F": "R1.2 C1.1 U1.1", "GND": "C1.2 U1.3"}, False),  # the line belongs to the chip
    ({"X": "R1.1", "F": "R1.2 C1.1 U1.1", "GND": "C1.2 U1.3"}, False),            # no connector
    ({"+5V": "J1.1 R1.1", "F": "R1.2 C1.1 U1.1", "GND": "C1.2 U1.3"}, False)])    # a supply
def test_what_is_an_input_filter(tmp_path, nets, applies):
    d = lines({"J1": JACK, "R1": RES, "C1": CAP, "U1": ("MCU", "x:MCU", {})}, nets, (), [MCU])
    r = judge(d, tmp_path)["filter"]
    assert r["applicable"] is applies
    assert bool(r["findings"]) is applies


def test_the_filter_of_an_output_is_no_input_filter(tmp_path):
    d = lines({"J1": JACK, "R1": RES, "C1": CAP, "U1": ("OUTC", "x:OUTC", {})}, {"O": "J1.1 R1.1", "F": "R1.2 C1.1 U1.1", "GND": "C1.2"}, (), [OUTC])
    assert judge(d, tmp_path)["filter"]["applicable"] is False


@pytest.mark.parametrize("ref,symbol", [("D1", "Device:D_TVS"), ("RV1", "Device:Varistor")])
@pytest.mark.parametrize("wired", [True, False])
def test_a_single_clamp_may_sit_at_the_chip(tmp_path, ref, symbol, wired):
    d = lines({"J1": JACK, ref: ("x", symbol, {}), "U1": ("MCU", "x:MCU", {})}, {"A": f"J1.1 {ref}.1 U1.1", "GND": f"{ref}.2 U1.3"}, (), [MCU])
    if wired:
        (x, y), (u, w) = d.pin(ref, 1).at, d.pin("U1", 1).at
        d.wire("A", (x, y), (x, 76.2), (u - 5.08, 76.2), (u - 5.08, w), (u, w))
    (good if wired else bad)(judge(d, tmp_path), "protection")


def test_a_ground_net_named_with_a_slash_is_ground(tmp_path):
    d = usb("wire", "wire")
    spec = {**d.spec, "nets": [{**n, "name": "/GND" if n["name"] == "GND" else n["name"]} for n in d.spec["nets"]]}
    f = tmp_path / "s.kicad_sch"
    f.write_text(d.emit())
    good(S.check(f, spec), "protection")


def test_a_drawn_part_that_the_spec_lacks_hides_no_fault(tmp_path):
    d = button(0)
    f = tmp_path / "s.kicad_sch"
    f.write_text(d.emit())
    spec = {**d.spec, "parts": [p for p in d.spec["parts"] if p["ref"] != "C1"], "nets": [{**n, "nodes": [q for q in n["nodes"] if q[0] != "C1"]} for n in d.spec["nets"]]}
    assert S.check(f, spec)["wires"]["checked"]


def test_an_undrawn_unit_is_no_pass(tmp_path):
    d = lines({"C1": CAP, "R1": RES}, {"A": "C1.1 R1.1", "GND": "C1.2 R1.2"}, ())
    f = tmp_path / "s.kicad_sch"
    f.write_text(d.emit())
    spec = {**d.spec, "nets": [{**n, "nodes": [*n["nodes"], *([["R1", "3"]] if n["name"] == "A" else [])]} for n in d.spec["nets"]]}
    r = S.check(f, spec)
    assert not any(x["checked"] for x in r.values())
    assert "R1.3" in r["symbols"]["why"]


def test_a_four_pin_crystal_by_name_on_the_side_of_its_series_resistor(tmp_path):
    parts = {"Y1": ("12MHz", "Device:Crystal_GND24", {}), "R1": RES, "U1": ("MCU", "x:MCU", {})}
    d = lines(parts, {"XIN": "Y1.1 U1.1", "XR": "Y1.3 R1.1", "XOUT": "R1.2 U1.2", "GND": "Y1.2 Y1.4 U1.3"}, (), [MCU])
    bad(judge(d, tmp_path), "crystal", "Y1", "R1", "XIN", "XR")


# --- the form of a crystal ------------------------------------------------------------------------------------------------
def figure(c1=(-12.7, 0), c2=(12.7, 0), turn=(0, 0), way="above"):
    """Y1 lying down, its capacitors at offsets from the height of its pins, and the chip's wires leaving `above` or `below` between
    the crystal and the capacitors, or outside `past` them."""
    d = Drawing(mk({"U1": ("MCU", "x:MCU", {}), "Y1": ("16MHz", "Device:Crystal", {}), "C1": CAP, "C2": CAP},
                   {"XIN": "U1.1 Y1.1 C1.1", "XOUT": "U1.2 Y1.2 C2.1", "GND": "U1.3 C1.2 C2.2"}, [MCU]))
    d.place("U1", (190.5, 101.6))
    d.place("Y1", (101.6, 101.6))
    d.power("GND", d.pin("U1", 3).at)
    for i, (net, ref, off, rot) in enumerate((("XIN", "C1", c1, turn[0]), ("XOUT", "C2", c2, turn[1]))):
        y, side = d.pin("Y1", i + 1).at, (-1, 1)[i]
        d.place(ref, (101.6, 101.6), rot=rot)
        a = d.pin(ref, 1).at
        d.place(ref, (101.6 + off[0] + 101.6 - a[0], y[1] + off[1] + 101.6 - a[1]), rot=rot)
        a, q = d.pin(ref, 1).at, d.pin("U1", i + 1).at
        node = (y[0] + side * 2.54, y[1])
        d.wire(net, y, node)
        d.wire(net, node, (a[0], y[1]), *([a] if abs(a[1] - y[1]) > .01 else []))
        lane = {"above": 76.2 - 5.08 * i, "below": 127 + 5.08 * i, "past": 76.2 - 5.08 * i}[way]
        start = (a[0], y[1]) if way == "past" else node
        d.wire(net, start, (start[0], lane), (q[0] - 5.08 - 2.54 * i, lane), (q[0] - 5.08 - 2.54 * i, q[1]), q)
        d.power("GND", d.pin(ref, 2).at)
    return d


@pytest.mark.parametrize("way", ["above", "past"])
def test_crystal_in_its_usual_form(tmp_path, way):
    good(judge(figure(way=way), tmp_path), "crystal")


@pytest.mark.parametrize("change,words", [
    ({"way": "below"}, ("XIN", "XOUT", "side of the grounds")),                     # the sheet the owner called weird
    ({"turn": (0, 180)}, ("C1 and C2", "point the same way")),
    ({"turn": (90, 90)}, ("C1 and C2", "across the line of Y1")),
    ({"c1": (-12.7, 10.16)}, ("C1 and C2", "same height")),
    ({"c1": (20.32, 5.08), "c2": (12.7, 5.08)}, ("C1 and C2", "each side of Y1"))])
def test_crystal_in_an_unusual_form(tmp_path, change, words):
    bad(judge(figure(**change), tmp_path), "crystal", *words)


# --- symbols that a part is easily missed by ------------------------------------------------------------------------
@pytest.mark.parametrize("mirror", [None, "y"])
@pytest.mark.parametrize("how", ["wire", "name"])
def test_a_symbol_without_a_drawn_body_is_on_the_sheet(tmp_path, how, mirror):
    """Nothing but pins: the connector counts, and each of its pins is where it is drawn."""
    plug = ("PLUG", [("1", "A", "passive"), ("2", "B", "passive")], [])
    d = Drawing(mk({"J1": ("PLUG", "x:PLUG", {}), "U4": ("USBLC6", "x:USBLC6", {})}, {"DP": "J1.1 U4.1", "GND": "J1.2 U4.2"}, [plug, ESD]))
    d.place("J1", (50.8, 101.6), mirror=mirror)
    d.place("U4", (127, 101.6))
    join(d, "DP", ("J1", 1), ("U4", 1), how)
    for ref in ("J1", "U4"):
        d.power("GND", d.pin(ref, 2).at)
    text = d.emit()
    f = tmp_path / "s.kicad_sch"
    f.write_text(re.sub(r'(\(symbol "PLUG_0_1")\s*\(rectangle.*?\(type background\)\s*\)\s*\)', r"\1", text, count=1, flags=re.DOTALL))
    assert f.read_text() != text
    v = View(f, d.spec)
    assert v.missing == []
    assert {n: q.xy for (r, n), q in v.pin.items() if r == "J1"} == {str(n): pytest.approx(d.pin("J1", n).at) for n in (1, 2)}
    r = S.check(f, d.spec)
    if how == "wire":
        good(r, "protection")
    else:
        only(r, "protection", "U4", "J1", "DP")


@pytest.mark.parametrize("how", ["wire", "name"])
def test_a_pad_number_may_have_a_dot(tmp_path, how):
    """A module with two rows numbers its pads 2.1, 3.1: both are pins of U4."""
    esd = ("MODULE_USBLC6", [("2.1", "IO1", "passive"), ("3.1", "GND", "passive")], [])
    spec = mk({"J1": JACK, "U4": ("USBLC6", "x:MODULE_USBLC6", {})}, {}, [esd])
    spec["nets"] = [{"name": "DP", "nodes": [["J1", "1"], ["U4", "2.1"]]}, {"name": "GND", "nodes": [["J1", "2"], ["U4", "3.1"]]}]
    d = Drawing(spec)
    d.place("J1", (50.8, 101.6), mirror="y")
    d.place("U4", (127, 101.6))
    join(d, "DP", ("J1", 1), ("U4", "2.1"), how)
    d.power("GND", d.pin("J1", 2).at)
    d.power("GND", d.pin("U4", "3.1").at)
    r = judge(d, tmp_path)
    if how == "wire":
        good(r, "protection")
    else:
        only(r, "protection", "U4", "J1", "DP")
    f = tmp_path / "s.kicad_sch"
    assert {n for ref, n in View(f, spec).pin if ref == "U4"} == {"2.1", "3.1"}
    assert O.check(f, spec)["O1"]["checked"]
