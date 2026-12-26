"""owner_rules.py against small sheets drawn with kit.py: each rule has a sheet that keeps it and sheets that break only it.

    .venv/bin/python -m pytest -q experiments/rule_layout/test_owner_rules.py
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import owner_rules as O
from kit import Drawing, load_spec

FX = "(effects (font (size 1.27 1.27)))"
Y = 101.6


# --- building blocks -------------------------------------------------------------------------------------------
def box(name, left, right):
    """A box symbol; left / right: [(number, name, type)], 5.08 mm apart from the top."""
    h, w = 5.08 * max(len(left), len(right)) / 2 + 2.54, 10.16
    pins = [f'(pin {t} line (at {x} {h - 5.08 - 5.08 * i} {rot}) (length 2.54) (name "{n}" {FX}) (number "{k}" {FX}))'
            for side, x, rot in ((left, -w - 2.54, 0), (right, w + 2.54, 180)) for i, (k, n, t) in enumerate(side)]
    props = "".join(f'(property "{k}" "{v}" (at 0 0 0) {FX})' for k, v in
                    (("Reference", "U"), ("Value", name), ("Footprint", ""), ("Datasheet", "")))
    return (f'(symbol "x:{name}" (pin_names (offset 1.016)) (exclude_from_sim no) (in_bom yes) (on_board yes) {props}'
            f'(symbol "{name}_0_1" (rectangle (start {-w} {h}) (end {w} {-h}) (stroke (width 0.254) (type default)) '
            f'(fill (type background)))) (symbol "{name}_1_1" {" ".join(pins)}))')


def mk(parts, nets, boxes=()):
    """parts: {ref: (value, symbol, {extra keys})}; nets: {name: "U1.1 C1.2"}."""
    return {"parts": [{"ref": r, "value": v, "footprint": "0402", "symbol": s, **x} for r, (v, s, x) in parts.items()],
            "nets": [{"name": n, "nodes": [q.split(".") for q in qs.split()]} for n, qs in nets.items()],
            "_lib_symbols": {f"x:{b[0]}": box(*b) for b in boxes}}


def run(d, tmp_path, spec=None, edit=None):
    f = tmp_path / "s.kicad_sch"
    t = d.emit()
    f.write_text(edit(t) if edit else t)
    return O.check(f, spec or d.spec)


def bad(r, rule, *words):
    """The rule was judged, it fails, and its message names the culprit."""
    assert r[rule]["checked"], r[rule]
    assert r[rule]["ok"] is False, r[rule]
    text = " ".join(f["what"] for f in r[rule]["findings"])
    assert all(w in text for w in words), text
    assert all(len(f["where"]) == 2 for f in r[rule]["findings"])


def good(r, rule):
    assert r[rule]["checked"], r[rule]
    assert r[rule]["applicable"], r[rule]
    assert r[rule]["ok"] is True, r[rule]


# --- a regulator with drawn rails: O1, O2, O4 -------------------------------------------------------------------
LDO = ("LDO", [("1", "VIN", "power_in"), ("2", "GND", "power_in")], [("3", "VOUT", "power_out")])


def ldo_spec(sym="x:LDO"):
    return mk({"U1": ("LDO", sym, {}), "C1": ("1uF", "Device:C", {}), "C2": ("1uF", "Device:C", {})},
              {"VIN": "U1.1 C1.1", "VOUT": "U1.3 C2.1", "GND": "U1.2 C1.2 C2.2"}, [LDO])


def ldo(gnd="rail", c1="wire", spec=None, reach=20.32):
    d = Drawing(spec or ldo_spec())
    d.place("U1", (127, Y))
    a, o = d.pin("U1", 1).at, d.pin("U1", 3).at
    d.place("C1", (a[0] - reach, a[1] + 3.81))
    d.place("C2", (o[0] + 12.7, o[1] + 3.81))
    c, e = d.pin("C1", 1).at, d.pin("C2", 1).at
    if c1 == "wire":
        d.wire("VIN", a, c)
    else:
        d.label("VIN", a, "left")
        d.label("VIN", c, "left")
    d.wire("VOUT", o, e)
    bus = Y + 20.32
    for ref, n in (("U1", 2), ("C1", 2), ("C2", 2)):
        x, y = d.pin(ref, n).at
        if ref == "U1":                                   # leave the box sideways first
            d.wire("GND", (x, y), (x - 2.54, y))
            x -= 2.54
        if gnd == "rail":
            d.wire("GND", (x, y), (x, bus))
        else:
            d.power("GND", (x, y))
    if gnd == "rail":
        d.wire("GND", (d.pin("C1", 2).at[0], bus), (d.pin("C2", 2).at[0], bus))
        d.power("GND", (d.pin("C2", 2).at[0], bus))
    return d


def test_o1_o2_o4_drawn_rails_pass(tmp_path):
    r = run(ldo(), tmp_path)
    for k in ("O1", "O2", "O4"):
        good(r, k)
    assert r["O2"]["rails"] and all(x["pieces"] == 1 for x in r["O2"]["rails"])
    assert not any(r[k]["applicable"] for k in ("O3", "O5", "O6", "O7", "O8"))


def test_o1_strip(tmp_path):
    r = run(ldo(spec=ldo_spec("Connector_Generic:Conn_01x03")), tmp_path)
    bad(r, "O1", "U1", "connector strip")


def test_o1_leaves_real_connectors_alone(tmp_path):
    r = run(bus_sheet(), tmp_path)
    assert r["O1"]["checked"]
    assert not r["O1"]["findings"]


def test_o2_ground_symbols_break_only_o2(tmp_path):
    r = run(ldo(gnd="glyphs"), tmp_path)
    bad(r, "O2", "GND", "3 symbols where one straight rail fits")
    good(r, "O4")


def test_o2_a_symbol_at_each_group_is_met(tmp_path):
    """"1 symbol at each group is fine" (owner, 2026-12-24): the capacitor stands far from the regulator here."""
    d = ldo(gnd="glyphs", reach=63.5)
    d.wires = [w for w in d.wires if w[0] != "GND"]
    d.powers = [p for p in d.powers if p[0] != "GND"]
    u, c1, c2 = (d.pin(r, 2).at for r in ("U1", "C1", "C2"))
    d.wire("GND", u, (u[0], Y + 20.32), (c2[0], Y + 20.32), c2)
    d.power("GND", u)
    d.power("GND", c1)
    r = run(d, tmp_path)
    good(r, "O2")
    assert max(x["pieces"] for x in r["O2"]["rails"]) == 2
    d.powers.pop()
    d.label("GND", c1, "right")                                           # the same piece, joined by a text
    bad(run(d, tmp_path), "O2", "at most a text", "C1.2")


def test_o2_a_row_of_leds_is_one_group(tmp_path):
    """The arrows of an LED reach past its pins; the layout's own check says the same of this row."""
    d = Drawing(mk({f"D{i}": ("LED", "Device:LED", {}) for i in (1, 2, 3)},
                   {"GND": "D1.1 D2.1 D3.1", "A": "D1.2", "B": "D2.2", "C": "D3.2"}))
    for i in (1, 2, 3):
        d.place(f"D{i}", (101.6 + 10.16 * i, Y), 90)
        d.power("GND", d.pin(f"D{i}", 1).at)
    bad(run(d, tmp_path), "O2", "3 symbols where one straight rail fits")


@pytest.mark.parametrize(("ref", "away", "one"), [("C1", 10.16, True), ("C1", 25.4, False), ("R1", 10.16, False)])
def test_o2_a_capacitor_right_beside_its_chip_is_in_its_group(tmp_path, ref, away, one):
    """Each has its own symbols, no wire joins them, and the pins are at two heights."""
    chip = ("CHIP", [("1", "VCC", "power_in"), ("2", "GND", "power_in")], [("3", "A", "input"), ("4", "B", "input")])
    d = Drawing(mk({"U1": ("CHIP", "x:CHIP", {}), ref: ("100n", f"Device:{ref[0]}", {})},
                   {"VCC": f"U1.1 {ref}.1", "GND": f"U1.2 {ref}.2", "A": "U1.3", "B": "U1.4"}, [chip]))
    d.place("U1", (127, Y))
    x, y = d.pin("U1", 1).at
    d.place(ref, (x - away, y + 7.62))
    for part, pin, net in (("U1", 1, "VCC"), ("U1", 2, "GND"), (ref, 1, "VCC"), (ref, 2, "GND")):
        d.power(net, d.pin(part, pin).at)
    r = run(d, tmp_path)
    if one:
        bad(r, "O2", "VCC: 2 symbols where one straight rail fits", "C1.1", "U1.1")
    else:
        good(r, "O2")


def test_o2_a_tee_without_its_dot_is_not_on_the_rail(tmp_path):
    cut = lambda t: re.sub(r"\(junction.*?\n\t\)", "", t, flags=re.DOTALL)
    good(run(ldo(), tmp_path), "O2")
    bad(run(ldo(), tmp_path, edit=cut), "O2", "GND")


def test_o2_does_not_apply_above_the_size_limit(tmp_path):
    spec = ldo_spec()
    for i in range(O.SMALL_SHEET_PARTS):
        spec["parts"].append({"ref": f"R{i + 1}", "value": "1k", "footprint": "0402", "symbol": "Device:R"})
    r = run(ldo("glyphs"), tmp_path, spec=spec)
    assert r["O2"]["applicable"] is False
    assert r["O2"]["ok"] is None


# --- O4: wire, note, distance -----------------------------------------------------------------------------------
def test_o4_label_breaks_it_and_a_note_mends_it(tmp_path):
    bad(run(ldo(c1="label"), tmp_path), "O4", "C1", "U1")
    d = ldo(c1="label")
    x, y = d.pin("C1", 1).at
    d.note("C1 bypasses U1 at VIN", (x - 25.4, y - 7.62))
    good(run(d, tmp_path), "O4")


def test_o4_hidden_text_is_not_a_note(tmp_path):
    d = ldo(c1="label")
    x, y = d.pin("C1", 1).at
    d.note("C1 bypasses U1 at VIN", (x - 25.4, y - 7.62))
    hide = lambda t: re.sub(r'(\(text "C1 bypasses.*?\(justify left\))', r"\1 (hide yes)", t, count=1, flags=re.DOTALL)
    bad(run(d, tmp_path, edit=hide), "O4", "C1")


@pytest.mark.parametrize("text,at", [("Driver: VIN: U1/3", (-25.4, -7.62)), ("C1 bypasses U2 at VIN", (-25.4, -7.62)), ("C1 bypasses U12", (-25.4, -7.62)),
                                     ("bypass capacitors", (-25.4, -7.62)), ("C1 bypasses U1 at VIN", (-25.4, -63.5))])
def test_o4_a_note_must_name_the_part_and_be_near(tmp_path, text, at):
    d = ldo(c1="label")
    x, y = d.pin("C1", 1).at
    d.note(text, (x + at[0], y + at[1]))
    bad(run(d, tmp_path), "O4", "C1")


def test_o4_a_frame_groups_the_note_with_the_capacitor(tmp_path):
    d = ldo(c1="label", reach=76.2)
    x, y = d.pin("C1", 1).at
    d.region("Decoupling of U1", (x - 15.24, y - 40.64, x + 15.24, y + 12.7))
    good(run(d, tmp_path), "O4")
    d.regions[0] = ("Decoupling", d.regions[0][1])
    bad(run(d, tmp_path), "O4", "C1")


def test_o4_a_net_record_in_the_frame_is_not_a_note(tmp_path):
    d = ldo(c1="label")
    x, y = d.pin("C1", 1).at
    d.region("Power", (x - 45.72, y - 30.48, x + 15.24, y + 12.7))
    d.note("Driver: VIN: U1/1", (x - 40.64, y - 7.62))
    bad(run(d, tmp_path), "O4", "C1")


def test_o4_distance(tmp_path):
    good(run(ldo(reach=76.2), tmp_path), "O4")                       # long, but this wire reaches one chip only
    bad(run(ldo(reach=127), tmp_path), "O4", "after 127 mm")


# --- op-amp: O3, O5 ---------------------------------------------------------------------------------------------
def amp(kind="below"):
    """Non-inverting stage: feedback on the - side, or above so that the input wire crosses it, or joined by name."""
    d = Drawing(load_spec("opamp_noninverting"))
    x, y = 119.38, 100.33
    d.place("U1", (x, y))
    a, b, o = (d.pin("U1", k).at for k in "321")
    nx, ox, fy = b[0] - 5.08, o[0] + 5.08, y - 15.24 if kind == "above" else y + 15.24
    d.place("Rf", (x + 3.81, fy), 90)
    if kind == "above":
        d.wire("VIN", a, (a[0] - 12.7, a[1]))
        d.place("Rg", (nx, b[1] + 7.62))
    else:
        d.place("Rg", (nx, fy + 6.35))
    d.label("VIN", a if kind != "above" else (a[0] - 12.7, a[1]), "left")
    f1, f2 = d.pin("Rf", 1).at, d.pin("Rf", 2).at
    d.wire("NINV", b, (nx, b[1]), (nx, fy), f1)
    d.wire("NINV", (nx, b[1] if kind == "above" else fy), d.pin("Rg", 1).at)
    d.power("GND", d.pin("Rg", 2).at)
    if kind == "label":
        d.label("VOUT", f2, "right")
        d.label("VOUT", o, "right")
    else:
        d.wire("VOUT", f2, (ox, fy), (ox, o[1]), o)
    for c, n, pad in (("Cvp", "V+", "8"), ("Cvn", "V-", "4")):
        d.place(c, (160 if n == "V+" else 175, y))
        d.power(n, d.pin(c, 1).at)
        d.power("GND", d.pin(c, 2).at)
        d.power(n, d.pin("U1", pad).at, 0 if n == "V+" else 180)
    return d


def test_o3_o5_feedback_on_the_minus_side(tmp_path):
    r = run(amp(), tmp_path)
    good(r, "O3")
    good(r, "O5")


def test_o3_crossing_breaks_o3_not_o5(tmp_path):
    r = run(amp("above"), tmp_path)
    bad(r, "O3", "NINV", "crosses the wire of VIN")
    good(r, "O5")
    assert r["O5"]["feedback"][0]["crossings"] == 1


def test_o3_crossing_a_pin_line_counts(tmp_path):
    d = amp()
    x, fy = d.pin("Rf", 1).at
    d.powers = [p for p in d.powers if p[1] not in (d.pin("Cvn", 1).at, d.pin("Cvn", 2).at)]
    d.place("Cvn", (x - 5.08, fy + 2.54))                                # its upper pin line stands across the feedback row
    d.power("V-", d.pin("Cvn", 1).at)
    d.power("GND", d.pin("Cvn", 2).at)
    bad(run(d, tmp_path), "O3", "the pin line of Cvn.1")


def test_o5_feedback_by_name(tmp_path):
    r = run(amp("label"), tmp_path)
    bad(r, "O5", "U1", "joined by name only (VOUT)")
    assert r["O3"]["checked"] is False                                   # nothing drawn to judge is not a pass


# --- regulator feedback: O5 --------------------------------------------------------------------------------------
BUCK = ("BUCK", [("1", "VIN", "power_in"), ("2", "GND", "power_in")], [("3", "SW", "output"), ("4", "FB", "input")])


def buck(fb="wire", cross=False):
    spec = mk({"U1": ("BUCK", "x:BUCK", {}), "L1": ("8uH", "Device:L", {}), "R1": ("100k", "Device:R", {}),
               "R2": ("25k", "Device:R", {}), "R3": ("1k", "Device:R", {})},
              {"VIN": "U1.1", "GND": "U1.2 R2.2", "SW": "U1.3 L1.1", "FB": "U1.4 R1.2 R2.1", "VOUT": "L1.2 R1.1",
               "NOTE": "R3.1", "OTHER": "R3.2"}, [BUCK])
    d = Drawing(spec)
    d.place("U1", (101.6, Y))
    sw, f = d.pin("U1", 3).at, d.pin("U1", 4).at
    d.place("L1", (sw[0] + 15.24, sw[1]), 90)
    x = sw[0] + 38.1
    d.place("R1", (x, sw[1] + 3.81))
    d.place("R2", (x, sw[1] + 16.51))
    m = d.pin("R1", 2).at
    d.wire("SW", sw, d.pin("L1", 1).at)
    d.wire("VOUT", d.pin("L1", 2).at, d.pin("R1", 1).at)
    d.wire("FB", m, d.pin("R2", 1).at)
    tap = (m[0], m[1] + 2.54)
    if fb == "wire":
        d.wire("FB", f, (f[0] + 5.08, f[1]), (f[0] + 5.08, tap[1]), tap)
    elif fb == "label":
        d.label("FB", f, "right")
        d.label("FB", m, "right")
    else:                                                                # the same connection, drawn through the chip
        left = d.pin("U1", 1).at[0] - 5.08
        d.wire("FB", f, (f[0] + 2.54, f[1]), (f[0] + 2.54, f[1] + 1.27), (left, f[1] + 1.27), (left, Y + 25.4),
               (tap[0] - 7.62, Y + 25.4), (tap[0] - 7.62, tap[1]), tap)
    d.place("R3", (f[0] + 12.7 if cross else f[0] + 63.5, tap[1] - 7.62))
    a = d.pin("R3", 2).at
    d.wire("OTHER", a, (a[0], a[1] + 10.16))                             # with cross=True this runs over the FB wire
    d.label("OTHER", (a[0], a[1] + 10.16), "right")
    d.label("NOTE", d.pin("R3", 1).at, "right")
    d.label("VIN", d.pin("U1", 1).at, "left")
    d.power("GND", d.pin("U1", 2).at, 270)
    d.power("GND", d.pin("R2", 2).at)
    return d


def test_o5_wired_tap_passes_and_reports_the_top(tmp_path):
    r = run(buck(), tmp_path)
    good(r, "O5")
    assert r["O5"]["feedback"] == [{"net": "FB", "sense": "U1.4", "kind": "divider tap", "top_wired_to_output": True, "crossings": 0}]


def test_o5_crossing_is_counted_not_failed(tmp_path):
    r = run(buck(cross=True), tmp_path)
    good(r, "O5")
    assert r["O5"]["feedback"][0]["crossings"] == 1


def test_o5_label_and_body(tmp_path):
    bad(run(buck("label"), tmp_path), "O5", "FB", "U1.4", "R2.1")
    bad(run(buck("through"), tmp_path), "O5", "runs over U1")


def test_o5_output_sensed_directly(tmp_path):
    spec = mk({"U1": ("BUCK", "x:BUCK", {}), "L1": ("8uH", "Device:L", {})},
              {"VIN": "U1.1", "GND": "U1.2", "SW": "U1.3 L1.1", "VOUT": "L1.2 U1.4"}, [BUCK])
    for wired in (True, False):
        d = Drawing(spec)
        d.place("U1", (101.6, Y))
        sw, f = d.pin("U1", 3).at, d.pin("U1", 4).at
        d.place("L1", (sw[0] + 15.24, sw[1]), 90)
        d.wire("SW", sw, d.pin("L1", 1).at)
        e = d.pin("L1", 2).at
        if wired:
            d.wire("VOUT", f, (e[0], f[1]), e)
        else:
            d.label("VOUT", f)
            d.label("VOUT", e)
        r = run(d, tmp_path)
        good(r, "O5") if wired else bad(r, "O5", "U1.4 senses VOUT", "L1.2")


# --- O6 ---------------------------------------------------------------------------------------------------------
MCU = ("MCU", [("1", "VDD", "power_in"), ("2", "GND", "power_in")], [("3", "SDA", "bidirectional"), ("4", "NRST", "input")])


def pull(sda="wire", value="Device:R", purpose=""):
    spec = mk({"U1": ("MCU", "x:MCU", {}), "R1": ("4k7", value, {"purpose": purpose} if purpose else {})},
              {"+3V3": "U1.1 R1.1", "GND": "U1.2", "SDA": "U1.3 R1.2"}, [MCU])
    d = Drawing(spec)
    d.place("U1", (101.6, Y))
    s = d.pin("U1", 3).at
    d.place("R1", (s[0] + 12.7, s[1] - 3.81))
    if sda == "wire":
        d.wire("SDA", s, d.pin("R1", 2).at)
        d.label("SDA", (s[0] + 2.54, s[1]))                              # a name on a wired net is fine
    else:
        d.label("SDA", s)
        d.label("SDA", d.pin("R1", 2).at)
    d.power("+3V3", d.pin("R1", 1).at)
    d.power("+3V3", d.pin("U1", 1).at, 90)
    d.power("GND", d.pin("U1", 2).at, 270)
    return d


def test_o6(tmp_path):
    good(run(pull(), tmp_path), "O6")
    bad(run(pull("label"), tmp_path), "O6", "R1", "SDA", "U1.3")


def test_o6_purpose_decides_what_is_a_pull(tmp_path):
    assert run(pull("label", purpose="LED bias resistor"), tmp_path)["O6"]["applicable"] is False
    bad(run(pull("label", purpose="SDA pull-up"), tmp_path), "O6", "R1")


def test_a_resistor_drawn_end_for_end_is_the_same_circuit(tmp_path):
    spec = copy.deepcopy(pull().spec)
    swap = {"1": "2", "2": "1"}
    for n in spec["nets"]:
        n["nodes"] = [[r, swap[p]] if r == "R1" else [r, p] for r, p in n["nodes"]]
    r = run(pull(), tmp_path, spec=spec)
    good(r, "O6")
    assert r["sheet"]["drawn_end_for_end"] == ["R1"]


def test_o2_a_capacitor_at_an_amplifiers_pin_keeps_its_own_ground_symbol(tmp_path):
    d = amp()                                                             # here the capacitors stand apart, joined by symbols
    bad(run(d, tmp_path), "O2", "GND", "Cvp.2")
    d = amp()
    v = d.pin("U1", 4).at
    d.powers = [x for x in d.powers if x[0] not in ("V+", "V-") and x[1] != d.pin("Cvn", 2).at]
    d.place("Cvn", (160.02, v[1] + 35.56))
    d.power("GND", d.pin("Cvn", 2).at)
    for c, n, pad in (("Cvp", "V+", "8"), ("Cvn", "V-", "4")):
        a, p = d.pin("U1", pad).at, d.pin(c, 1).at
        y = a[1] + (-12.7 if n == "V+" else 27.94)
        d.wire(n, a, (a[0], y), (p[0], y), p)
        d.power(n, (p[0], y), 0 if n == "V+" else 180)
    r = run(d, tmp_path)
    good(r, "O4")
    assert not any("Cvp" in f["what"] or "Cvn" in f["what"] for f in r["O2"]["findings"])


# --- O7 ---------------------------------------------------------------------------------------------------------
def bus_sheet(n=8, bus=True, name=True, drop=(), names="D{}"):
    ds = [names.format(i) for i in range(n)]
    spec = mk({"J1": ("A", "Connector_Generic:Conn_01x08", {}), "J2": ("B", "Connector_Generic:Conn_01x08", {})},
              {x: f"J1.{i + 1} J2.{i + 1}" for i, x in enumerate(ds)})
    d = Drawing(spec)
    d.place("J1", (76.2, Y), 0, "y")
    d.place("J2", (152.4, Y))
    for i, x in enumerate(ds):
        a, b = d.pin("J1", i + 1).at, d.pin("J2", i + 1).at
        if not bus:
            d.wire(x, a, b)
            continue
        for p, s, side in ((a, 1, "right"), (b, -1, "left")):
            w = (p[0] + s * 10.16, p[1])
            d.wire(x, p, w)
            d.label(x, w, "left" if s > 0 else "right")
            if i not in drop:
                d.bus_entry(w, (s, 1))
    if bus:
        xa, xb = d.pin("J1", 1).at[0] + 12.7, d.pin("J2", 1).at[0] - 12.7
        d.bus(ds, (xa, Y - 10.16), (xa, Y + 15.24), (xb, Y + 15.24), (xb, Y - 10.16), label_at=(xa + 5.08, Y + 15.24))
    return d if name else (d, lambda t: re.sub(r'\(label "D\[0\.\.7\]"', '(label "OTHER"', t))


def shared_bus(drop=()):
    """Eight signals that nobody named on one bus between three connectors."""
    one = Drawing(bus_sheet(names="Net-(J1-D{})").spec)
    spec = json.loads(json.dumps(one.spec))
    spec["parts"].append({**spec["parts"][1], "ref": "J3"})
    names = [n["name"] for n in spec["nets"]]
    for i, net in enumerate(spec["nets"], 1):
        net["nodes"].append(["J3", str(i)])
    d, feet = Drawing(spec), []
    for r, x, s in (("J1", 76.2, 1), ("J2", 152.4, -1), ("J3", 228.6, -1)):
        d.place(r, (x, Y), 0, "y" if s > 0 else "")
        feet.append(d.pin(r, 1).at[0] + s * 12.7)
        for i, x1 in enumerate(names):
            p = d.pin(r, i + 1).at
            w = (p[0] + s * 10.16, p[1])
            d.wire(x1, p, w)
            d.label(x1, w, "left" if s > 0 else "right")
            if i not in drop:
                d.bus_entry(w, (s, 1))
    a, b, c = feet
    d.bus(names, (a, Y - 10.16), (a, Y + 15.24), (b, Y + 15.24), (b, Y - 10.16), label_at=(a + 5.08, Y + 15.24))
    d.bus(names, (b, Y + 15.24), (c, Y + 15.24), (c, Y - 10.16), label_at=(b + 5.08, Y + 15.24))
    return d


def named_sheet(wired=()):
    """The eight signals with their names at the pins, but the ``wired`` ones."""
    d = bus_sheet(bus=False)
    d.wires = [w for w in d.wires if w[0] in wired]
    for i in range(8):
        for r, s, side in (("J1", 1, "left"), ("J2", -1, "right")):
            p = d.pin(r, i + 1).at
            d.wire(f"D{i}", p, (p[0] + s * 5.08, p[1]))
            d.label(f"D{i}", (p[0] + s * 5.08, p[1]), side)
    return d


def test_o7(tmp_path):
    """"Names at the pins" (owner, 2026-12-25): not on a bus and not wired."""
    good(run(named_sheet(), tmp_path), "O7")
    bad(run(named_sheet(wired=("D2",)), tmp_path), "O7", "named, but wired: D2")
    bad(run(bus_sheet(bus=False), tmp_path), "O7", "8 like signals", "named, but wired: D0, D1, D2, D3")
    bad(run(bus_sheet(), tmp_path), "O7", "named, but on a bus: D0, D1")
    bad(run(bus_sheet(drop=(2,)), tmp_path), "O7", "on a bus: D0, D1, D3")


@pytest.mark.parametrize("n", [2, 4, 7])
def test_o7_a_qspi_or_fewer_stays_wires(tmp_path, n):
    assert run(bus_sheet(n=n, bus=False), tmp_path)["O7"]["applicable"] is False


def test_o7_signals_nobody_named_need_no_bus(tmp_path):
    """"probably separate wires" (owner, 2026-12-24)."""
    assert run(bus_sheet(bus=False, names="Net-(J1-D{})"), tmp_path)["O7"]["applicable"] is False


def test_o7_signals_nobody_named_on_three_connectors_want_a_bus(tmp_path):
    """"Sure go for bus" (owner, 2026-12-24)."""
    d = bus_sheet(bus=False, names="Net-(J1-D{})")
    spec = json.loads(json.dumps(d.spec))
    spec["parts"].append({**spec["parts"][1], "ref": "J3"})
    for i, net in enumerate(spec["nets"], 1):
        net["nodes"].append(["J3", str(i)])
    three = Drawing(spec)
    for r, x in (("J1", 76.2), ("J2", 152.4), ("J3", 203.2)):
        three.place(r, (x, Y), 0, "y" if r == "J1" else "")
    for i in range(8):
        a, b, c = (three.pin(r, i + 1).at for r in ("J1", "J2", "J3"))
        three.wire(f"Net-(J1-D{i})", a, b)
        three.wire(f"Net-(J1-D{i})", b, c)
    bad(run(three, tmp_path), "O7", "8 like signals J1 to J2", "not on a bus")
    for k, n in ((5, "bad"), (4, "none")):                                # five are enough there, whatever they are called
        few = json.loads(json.dumps(spec))
        few["nets"] = [{**net, "name": f"Net-(J1-{w})"} for net, w in zip(few["nets"], ("SCL", "INT", "CE", "PROG", "SDA")[:k])]
        d = Drawing(few)
        for r, x in (("J1", 76.2), ("J2", 152.4), ("J3", 203.2)):
            d.place(r, (x, Y), 0, "y" if r == "J1" else "")
        for i, net in enumerate(few["nets"], 1):
            a, b, c = (d.pin(r, i).at for r in ("J1", "J2", "J3"))
            d.wire(net["name"], a, b)
            d.wire(net["name"], b, c)
        r = run(d, tmp_path)
        if n == "bad":
            bad(r, "O7", "5 like signals J1 to J2", "not on a bus")
        else:
            assert r["O7"]["applicable"] is False


def test_o7_families():
    assert O.families(["D0", "D1", "D2", "D10", "CLK"], 3) == [["D0", "D1", "D2", "D10"]]
    assert O.families(["SPI_SCK", "SPI_MOSI", "SPI_MISO"], 3) == [["SPI_MISO", "SPI_MOSI", "SPI_SCK"]]
    assert O.families(["USB_DP", "USB_DM", "USB_ID"]) == []
    assert O.families(["SDA", "SCL", "INT"]) == []
    assert O.bus_members("D[0..3]") == {"D0", "D1", "D2", "D3"}
    assert O.bus_members("{SCK MOSI CS[0..1]}") == {"SCK", "MOSI", "CS0", "CS1"}
    assert O.bus_members("NRST") == set()


# --- O8 ---------------------------------------------------------------------------------------------------------
def blocks(regions=(("Analog", "a"), ("Digital", "b")), notes=(), purpose="", key="subsystem"):
    who = {"R1": "a", "R2": "a", "R3": "b", "R4": "b"}
    parts = {r: ("1k", "Device:R", {key: s, **({"purpose": purpose} if purpose and r == "R1" else {})}) for r, s in who.items()}
    d = Drawing(mk(parts, {"A": "R1.2 R2.2", "B": "R3.2 R4.2", "C": "R1.1", "D": "R2.1", "E": "R3.1", "F": "R4.1"}))
    x = dict(zip(who, (63.5, 76.2, 127, 139.7), strict=True))
    for r in who:
        d.place(r, (x[r], Y))
        d.label("CDEF"[list(who).index(r)], d.pin(r, 1).at)
    d.wire("A", d.pin("R1", 2).at, d.pin("R2", 2).at)
    d.wire("B", d.pin("R3", 2).at, d.pin("R4", 2).at)
    span = {"a": (50.8, 83.82, 95.25, 119.38), "b": (114.3, 83.82, 158.75, 119.38), "all": (50.8, 83.82, 158.75, 119.38)}
    for t, s in regions:
        d.region(t, span[s])
    for t, at in notes:
        d.note(t, at)
    return d


@pytest.mark.parametrize("key", ["subsystem", "isolation_domain"])
def test_o8_regions(tmp_path, key):
    good(run(blocks(key=key), tmp_path), "O8")
    bad(run(blocks(regions=[("Analog", "a")], key=key), tmp_path), "O8", "R3, R4", "no outline")
    bad(run(blocks(regions=[("All", "all")], key=key), tmp_path), "O8", "nothing else")
    bad(run(blocks(regions=[("Analog", "a"), ("", "b")], key=key), tmp_path), "O8", "without a title")


def test_o8_placement_note(tmp_path):
    rule = "Kelvin sense; must be close to the load."
    bad(run(blocks(purpose=rule), tmp_path), "O8", "R1", "no note")
    good(run(blocks(purpose=rule, notes=[("R1: place close to the load", (54, 127))]), tmp_path), "O8")
    bad(run(blocks(purpose=rule, notes=[("R3: place close to the load", (127, 160))]), tmp_path), "O8", "R1")


def test_o8_drawing_talk_is_not_a_board_rule(tmp_path):
    talk = "Hangs vertically below the node, nearest the consumer. Keeps the FET off."
    assert run(blocks(regions=(("A", "a"), ("B", "b")), purpose=talk), tmp_path)["O8"]["needs"] == \
        run(blocks(), tmp_path)["O8"]["needs"]


def test_names_ref():
    assert O.names_ref("C1 decouples U1.", "U1")
    assert O.names_ref("next to U1 pin 3", "U1")
    assert O.names_ref("C1-C4: bulk", "C3")
    assert not O.names_ref("U12 and AU1", "U1")
    assert not O.names_ref("C1-C4: bulk", "C5")


def test_the_checks_of_the_small_parts_are_rules_here_too():
    import owner_rules_support as S
    assert set(O.SUPPORT.values()) == set(S.RULES)
    sch, spec = golden("crystal_load_caps")
    r, small = O.check(sch, spec), S.check(sch, spec)
    assert {k: r[k] for k in O.SUPPORT} == {k: small[key] for k, key in O.SUPPORT.items()}
    bad(r, "O17", "Y1")


# --- never a silent pass ----------------------------------------------------------------------------------------
def test_unreadable_or_incomplete_sheets_are_unchecked(tmp_path):
    r = run(ldo(), tmp_path, edit=lambda t: t[:len(t) // 2])
    assert all(r[k]["checked"] is False for k in O.RULES)
    r = O.check(tmp_path / "absent.kicad_sch", ldo_spec())
    assert all(r[k]["checked"] is False for k in O.RULES)
    spec = pull().spec
    spec["parts"].append({"ref": "R9", "value": "4k7", "footprint": "0402", "symbol": "Device:R"})
    spec["nets"].append({"name": "NRST", "nodes": [["U1", "4"], ["R9", "2"]]})
    next(n for n in spec["nets"] if n["name"] == "+3V3")["nodes"].append(["R9", "1"])
    r = run(pull(), tmp_path, spec=spec)
    assert r["O6"]["checked"] is False
    assert "R9" in r["O6"]["why"]


# --- shipped sheets, whose uuids are all "<UUID>" ---------------------------------------------------------------
def golden(name):
    return O.GOLDENS / f"{name}.canon.sch", json.loads((O.CORPUS / name / "spec.json").read_text())


def by_name_only(sch, pin):
    """Delete the wired piece at `pin` ("U1.4") and put the net's name on every pin and label it joined."""
    v = O.View(*sch)
    piece = v.pin[tuple(pin.split("."))].comp
    ends = [{O.CS._key(a), O.CS._key(b)} for a, b, c in v.sh.wires if c == piece]
    net = v.net_name(piece)
    pts = {q.xy for q in v.pin.values() if q.comp == piece}

    def wire(m):
        p = [tuple(map(float, x)) for x in re.findall(r"\(xy ([-\d.]+) ([-\d.]+)\)", m[0])]
        return "" if {O.CS._key(x) for x in p} in ends else m[0]
    text = re.sub(r"\n\t\(wire\b.*?\n\t\)(?=\n)", wire, sch[0].read_text(), flags=re.DOTALL)
    labels = "".join(f'\n\t(label "{net}" (at {x} {y} 0) (effects (font (size 1.27 1.27))) (uuid "<UUID>"))' for x, y in pts)
    i = text.rindex(")")
    return text[:i].rstrip() + labels + "\n)\n"


@pytest.mark.parametrize("name,rule,pin", [
    ("lmr33630", "O5", "U1.5"), ("opamp_sallen_key", "O5", "U1.2"), ("opamp_inverting", "O5", "U1.2"), ("tl431_shunt_ref", "O5", "R1.2"),
    ("mcu_reset_pullup", "O6", "U1.1"), ("level_shifter", "O6", "Rpu_L.2"), ("tlv70033", "O4", "C1.1"), ("opamp_buffer", "O4", "Cvp.1"),
    ("crystal_load_caps", "O4", "Cvcc.1")])
def test_shipped_sheet_passes_and_its_relabelled_copy_fails(tmp_path, name, rule, pin):
    sch = golden(name)
    good(O.check(*sch), rule)
    f = tmp_path / "m.kicad_sch"
    f.write_text(by_name_only(sch, pin))
    bad(O.check(f, sch[1]), rule)


def test_shipped_defects_seen_by_eye():
    r = O.check(*golden("adp5052"))
    bad(r, "O1", "U1")
    bad(r, "O5", "FB1", "runs over U1")
    assert O.check(*golden("qspi_flash_bootsel"))["O7"]["applicable"] is False      # six signals: the owner wants no bus
    r = O.check(*golden("window_comparator"))["O2"]                       # V+ sits on the amplifier's bodiless supply unit
    assert {"net": "VCC", "pins": 3, "pieces": 2}.items() <= next(x for x in r["rails"] if x["net"] == "VCC").items()
    assert r["ok"]                                                        # and has its own symbol: fine since 2026-12-24


# --- found by attacking the checker: sheets it judged wrongly -----------------------------------------------------
UID = "00000000-0000-0000-0000-000000000001"


def add(*items):
    """An edit that appends raw items to the sheet."""
    return lambda t: t[:t.rindex(")")].rstrip() + "".join(f"\n\t{x}" for x in items) + "\n)\n"


def wire(a, b):
    return f'(wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})) (stroke (width 0) (type default)) (uuid "{UID}"))'


def closed_line(*pts):
    return f'(polyline (pts {" ".join(f"(xy {x} {y})" for x, y in (*pts, pts[0]))}) (stroke (width 0) (type dash)) (fill (type none)) (uuid "{UID}"))'


def undot(t):
    return re.sub(r"\n\t\(junction.*?\n\t\)", "", t, flags=re.DOTALL)


def unchecked(r, rule, *words):
    assert r[rule]["checked"] is False, r[rule]
    assert all(w in r[rule]["why"] for w in words), r[rule]


def header_pull():
    """R1 and the header J1 on the SDA pin of U1; nothing on SDA is drawn yet."""
    spec = mk({"U1": ("MCU", "x:MCU", {}), "R1": ("4k7", "Device:R", {}), "J1": ("X", "Connector_Generic:Conn_01x04", {})},
              {"+3V3": "U1.1 R1.1", "GND": "U1.2", "SDA": "U1.3 R1.2 J1.1"}, [MCU])
    d = Drawing(spec)
    d.place("U1", (101.6, Y))
    x, y = d.pin("U1", 3).at
    d.place("R1", (x + 12.7, y - 3.81))
    d.place("J1", (x + 33.02, y + 2.54))
    d.power("+3V3", d.pin("R1", 1).at)
    d.power("+3V3", d.pin("U1", 1).at, 90)
    d.power("GND", d.pin("U1", 2).at, 270)
    return d


def test_a_pin_under_a_passing_wire_needs_its_dot(tmp_path):
    """kicad-cli 10 leaves such a pin unconnected."""
    d = header_pull()
    d.wire("SDA", d.pin("U1", 3).at, d.pin("J1", 1).at)
    good(run(d, tmp_path), "O6")
    unchecked(run(d, tmp_path, edit=undot), "O6", "R1", "another net")


def test_o6_wired_to_the_header_but_not_to_the_chip(tmp_path):
    d = header_pull()
    r1 = d.pin("R1", 2).at
    d.wire("SDA", r1, d.pin("J1", 1).at)
    d.label("SDA", (r1[0] + 5.08, r1[1]))
    d.label("SDA", d.pin("U1", 3).at)
    bad(run(d, tmp_path), "O6", "R1", "U1.3")


def test_o6_a_shorted_pull_is_not_a_pass(tmp_path):
    d = pull()
    a, b = d.pin("U1", 3).at, d.pin("U1", 4).at
    d.spec["nets"].append({"name": "NRST", "nodes": [["U1", "4"]]})
    unchecked(run(d, tmp_path, edit=add(wire(a, b))), "O6", "NRST")


def test_o1_strip_from_a_project_library(tmp_path):
    d = ldo(spec=ldo_spec("Connector_Generic:Conn_01x03"))
    bad(run(d, tmp_path, edit=lambda t: t.replace("Connector_Generic:Conn_01x03", "proj:Conn_01x03")), "O1", "U1")


@pytest.mark.parametrize("text,ok", [
    ("C2 bypasses U1", False), ("U1 supply current 20 mA max", False), ("C1: U2 VIN\nC2: U1 VOUT", False), ("C1: U2, C2: U1", False),
    ("C1: U1 VIN\nC2: U2 VOUT", True), ("C1 and C2\nbypass U1", True), ("C1, C2: bypass U1", True), ("Bypass caps of U1", True)])
def test_o4_the_note_must_be_about_this_capacitor(tmp_path, text, ok):
    d = ldo(c1="label")
    x, y = d.pin("C1", 1).at
    d.note(text, (x - 17.78, y - 7.62))
    r = run(d, tmp_path)
    good(r, "O4") if ok else bad(r, "O4", "C1")


def test_o4_a_note_does_not_travel_along_the_ground_rail(tmp_path):
    d = ldo(c1="label", reach=127)
    x, y = d.pin("C2", 1).at
    d.note("Bypass for U1", (x + 2.54, y - 10.16))
    bad(run(d, tmp_path), "O4", "C1")


def test_o4_decouples_a_part_the_spec_does_not_have(tmp_path):
    spec = ldo_spec()
    spec["parts"][1]["decouples"] = "U9.1"
    unchecked(run(ldo(c1="label"), tmp_path, spec=spec), "O4", "C1")


def test_o4_the_purpose_picks_the_chip():
    for name in ("qspi_flash_bootsel", "qspi_flash_quad"):                # "flash VCC decap." is drawn on the MCU, or by symbol
        bad(O.check(*golden(name)), "O4", "C1", "U2")


def test_o2_a_signal_called_vout_is_not_a_rail():
    assert "VOUT" not in {x["net"] for x in O.check(*golden("source_follower"))["O2"]["rails"]}
    assert "VOUT" in {x["net"] for x in O.check(*golden("regulator_with_fb_and_indicator"))["O2"]["rails"]}


def test_o3_o5_a_dot_at_the_crossing_is_a_short_not_a_pass(tmp_path):
    d = amp("above")
    x, y = d.pin("U1", 2).at[0] - 5.08, d.pin("U1", 3).at[1]
    r = run(d, tmp_path, edit=add(f'(junction (at {x} {y}) (diameter 0) (color 0 0 0 0) (uuid "{UID}"))'))
    for k in ("O3", "O5"):
        bad(r, k, "NINV", "joined to VIN")


def test_o3_a_crossing_on_the_branch_to_rg_counts(tmp_path):
    d = amp()
    x, y = d.pin("Rg", 1).at
    bad(run(d, tmp_path, edit=add(wire((x - 5.08, y - 1.27), (x + 5.08, y - 1.27)))), "O3", "NINV")


@pytest.mark.parametrize("at", [(147.32, 100.33), (119.38, 139.7), (91.44, 109.22)])
def test_o3_a_supply_unit_drawn_apart_has_short_pin_lines(tmp_path, at):
    d = amp()
    own = [d.pin("U1", k).at for k in "84"]
    dx, dy = at[0] - 119.38, at[1] - 100.33
    d.powers = [(n, (p[0] + dx, p[1] + dy) if p in own else p, r) for n, p, r in d.powers]

    def move(t):
        i = [m.start() for m in re.finditer(r'\(symbol\s*\(lib_id "Amp', t)][1]
        return t[:i] + t[i:].replace("(at 119.3800 100.3300 0)", f"(at {at[0]} {at[1]} 0)", 1)
    good(run(d, tmp_path, edit=move), "O3")


def test_o5_between_the_plates_of_a_capacitor_is_over_it(tmp_path):
    d = buck()
    spec = copy.deepcopy(d.spec)
    spec["parts"].append({"ref": "C9", "value": "1u", "footprint": "0402", "symbol": "Device:C"})
    spec["nets"] += [{"name": "P", "nodes": [["C9", "1"]]}, {"name": "Q", "nodes": [["C9", "2"]]}]
    e = Drawing(spec)
    for r in d.placed:
        e.parts[r] = d.parts[r]
    e.wires, e.labels, e.powers = d.wires, d.labels, d.powers
    f = e.pin("U1", 4).at
    e.place("C9", (f[0] + 15.24, e.pin("R1", 2).at[1] + 2.54))
    e.label("P", e.pin("C9", 1).at)
    e.label("Q", e.pin("C9", 2).at)
    bad(run(e, tmp_path), "O5", "runs over C9")


def test_o5_a_missing_divider_part_is_not_a_pass(tmp_path):
    spec = copy.deepcopy(buck().spec)
    spec["parts"].append({"ref": "C9", "value": "10p", "footprint": "0402", "symbol": "Device:C"})
    for n in spec["nets"]:
        if n["name"] in ("FB", "VOUT"):
            n["nodes"].append(["C9", "2" if n["name"] == "FB" else "1"])
    unchecked(run(buck(), tmp_path, spec=spec), "O5", "C9")


def test_o5_the_inductor_of_a_later_filter_does_not_make_the_output(tmp_path):
    spec = mk({"U1": ("BUCK", "x:BUCK", {}), "L1": ("8uH", "Device:L", {}), "L2": ("1uH", "Device:L", {})},
              {"VIN": "U1.1", "GND": "U1.2", "SW": "U1.3 L1.1", "VOUT": "L1.2 U1.4 L2.1", "VFILT": "L2.2"}, [BUCK])
    d = Drawing(spec)
    d.place("U1", (101.6, Y))
    sw, f = d.pin("U1", 3).at, d.pin("U1", 4).at
    d.place("L1", (sw[0] + 15.24, sw[1]), 90)
    d.place("L2", (f[0] + 40.64, f[1]), 90)
    d.wire("SW", sw, d.pin("L1", 1).at)
    d.wire("VOUT", f, d.pin("L2", 1).at)
    d.label("VOUT", d.pin("L1", 2).at)
    d.label("VOUT", (f[0] + 5.08, f[1]))
    bad(run(d, tmp_path), "O5", "U1.4 senses VOUT", "L1.2")


def test_o7_bus_wires_need_their_labels_and_an_alias_counts(tmp_path):
    d = shared_bus()
    good(run(d, tmp_path), "O7")
    bad(run(d, tmp_path, edit=lambda t: re.sub(r'\(label "Net-\(J1-D\d\)".*?\n\t\)', "", t, flags=re.DOTALL)), "O7", "not on a bus: Net-(J1-D0), Net-(J1-D1)")
    bad(run(d, tmp_path, edit=lambda t: t.replace('(label "Net-(J1-D2)"', '(label "X2"', 1)), "O7", "not on a bus: Net-(J1-D2)")
    bad(run(shared_bus(drop=(2,)), tmp_path), "O7", "not on a bus: Net-(J1-D2)")
    group = re.compile(r'\(label "\{Net.*?\}"')
    alias = '\t(bus_alias "DATA" (members {}))\n\t(lib_symbols'.format(" ".join(f'"Net-(J1-D{i})"' for i in range(8)))
    good(run(d, tmp_path, edit=lambda t: group.sub('(label "{DATA}"', t).replace("\t(lib_symbols", alias, 1)), "O7")
    bad(run(d, tmp_path, edit=lambda t: group.sub('(label "OTHER"', t)), "O7", "not on a bus: Net-(J1-D0)")


def test_o7_active_low_names_are_not_half_a_pair():
    assert O.families(["MEM_CS_N", "MEM_WE_N", "MEM_OE_N"], 3) == [["MEM_CS_N", "MEM_OE_N", "MEM_WE_N"]]
    assert O.families(["CAN1_P", "CAN1_N", "CAN2_P", "CAN2_N"], 2) == []


@pytest.mark.parametrize("text,ok", [("R3: place close to the load", False), ("R1 is 10k 1%", False), ("Place close to U1", True),
                                     ("R1: Kelvin sense at the load", True)])
def test_o8_the_note_must_state_a_rule_for_this_part(tmp_path, text, ok):
    r = run(blocks(purpose="Kelvin sense; must be close to the load.", notes=[(text, (54, 109.22))]), tmp_path)
    good(r, "O8") if ok else bad(r, "O8", "R1", "no note")


def test_o8_outlines(tmp_path):
    a, b = (50.8, 83.82, 95.25, 119.38), (114.3, 83.82, 158.75, 119.38)

    def two(one, title="Analog", note=()):
        d = blocks(regions=())
        d.region(title, one)
        d.region("Digital", b)
        d.notes += list(note)
        return run(d, tmp_path)
    good(two(a), "O8")
    bad(two((*a[:2], 127, a[3])), "O8", "R1, R2", "nothing else")          # its edge runs through R3
    bad(two(a, "", [("Driver: A: R1/2", (54, 86.36))]), "O8", "without a title")
    ell = [(50.8, 83.82), (95.25, 83.82), (95.25, 119.38), (60.96, 119.38), (60.96, 139.7), (50.8, 139.7)]
    d = blocks(regions=[("Digital", "b")], notes=[("Analog", (54, 86.36))])
    good(run(d, tmp_path, edit=add(closed_line(*ell))), "O8")
    cut = [(63.5 if x < 61 and y != 119.38 else x, y) for x, y in ell]
    bad(run(d, tmp_path, edit=add(closed_line(*cut))), "O8", "R1, R2", "no outline")


def test_o8_the_next_frames_title_is_not_this_ones(tmp_path):
    d = Drawing(blocks().spec)
    for (r, net), at in zip({"R1": "C", "R2": "D", "R3": "E", "R4": "F"}.items(),
                            ((63.5, 101.6), (76.2, 101.6), (63.5, 137.16), (76.2, 137.16)), strict=True):
        d.place(r, at)
        d.label(net, d.pin(r, 1).at)
    d.wire("A", d.pin("R1", 2).at, d.pin("R2", 2).at)
    d.wire("B", d.pin("R3", 2).at, d.pin("R4", 2).at)
    d.region("", (50.8, 83.82, 95.25, 119.38))
    d.region("Digital", (50.8, 120.65, 95.25, 153.67))
    bad(run(d, tmp_path), "O8", "R1, R2", "without a title")


def test_names_ref_reads_a_pin_not_a_range():
    assert not O.names_ref("C9 bypasses U1-14", "U7")
    assert O.names_ref("C1-4: bulk", "C3")
