"""#366 — the rule layout draws each gate of a package as a body of its own.

A package with several gates in use (op-amp, logic, dual transistor, resistor network, two-pole
switch, relay) is one body per unit, named as KiCad prints it: ``U1A``, ``U1B``. The nets decide
where each stands, as for any part; a unit of supply pins is drawn once; a gate that nothing is
wired to stays off the sheet, and KiCad's rule check names it without an error.
"""
from __future__ import annotations

import collections
import dataclasses
import functools
import json
import subprocess
from pathlib import Path

import pytest
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.lockfile import extract_unit_poses
from silkrein.schematic.authoring.rule_layout import draw, layout, sheet_text
from silkrein.schematic.authoring.rule_layout.bodies import unit_letters
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.rails import rails
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.sch import rule_bridge
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import nobody_named

pytestmark = pytest.mark.skipif("Amplifier_Operational:LM358" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
HARD = ("body_overlap", "wire_through_body", "wire_on_foreign_pin", "text_on_text", "unplaced")
SOIC14 = "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"
SOIC8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"


def _part(ref, value, symbol, footprint="", **more):
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": footprint, **more}


def _r(ref, value="10k"):
    return _part(ref, value, "Device:R", "Resistor_SMD:R_0402_1005Metric")


def _c(ref, value="100nF", **more):
    return _part(ref, value, "Device:C", "Capacitor_SMD:C_0402_1005Metric", **more)


def _header(ref, n):
    return _part(ref, ref, f"Connector_Generic:Conn_01x{n:02d}",
                 f"Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical")


def _nets(**nets):
    """``{"OUT": "U1.1 R2.2"}`` as the nets of a spec."""
    return [{"name": n, "nodes": [q.split(".") for q in ends.split()]} for n, ends in nets.items()]


def _op_amp():
    """Two inverting stages of an LM358 that share nothing but the supply."""
    return {"parts": [_part("U1", "LM358", "Amplifier_Operational:LM358", SOIC8),
                      *(_r(f"R{i}") for i in range(1, 5)), _c("C1", decouples="U1.8")],
            "nets": _nets(**{"+5V": "U1.8 C1.1"}, GND="U1.4 C1.2 U1.3 U1.5",
                          IN1="R1.1", SUM1="R1.2 U1.2 R2.1", OUT1="U1.1 R2.2",
                          IN2="R3.1", SUM2="R3.2 U1.6 R4.1", OUT2="U1.7 R4.2")}


def _quad_gate():
    """A 74HC00 with two of its four gates in use, one behind the other."""
    return {"parts": [_part("U1", "74HC00", "74xx:74HC00", SOIC14), _c("C1"),
                      _header("J1", 3), _r("R1")],
            "nets": _nets(**{"+5V": "U1.14 C1.1 J1.3"}, GND="U1.7 C1.2", A="J1.1 U1.1",
                          B="J1.2 U1.2", NAB="U1.3 U1.4 U1.5", Y="U1.6 R1.1", OUT="R1.2")}


def _dual_fet():
    """A bidirectional level shifter of one line per transistor of a dual MOSFET."""
    return {"parts": [_part("Q1", "2N7002DW", "Transistor_FET:Q_Dual_NMOS_S1G1D2S2G2D1",
                            "Package_TO_SOT_SMD:SOT-363_SC-70-6"),
                      *(_r(f"R{i}") for i in range(1, 5))],
            "nets": _nets(**{"+3V3": "Q1.2 Q1.5 R1.1 R3.1", "+5V": "R2.1 R4.1"},
                          SDA_LV="Q1.1 R1.2", SDA_HV="Q1.6 R2.2",
                          SCL_LV="Q1.4 R3.2", SCL_HV="Q1.3 R4.2")}


def _resistors():
    """A network of four, of which three are in use, before three LEDs."""
    led = "LED_SMD:LED_0603_1608Metric"
    return {"parts": [_part("RN1", "330", "Device:R_Pack04_Split"), _header("J1", 4),
                      *(_part(f"D{i}", "red", "Device:LED", led) for i in (1, 2, 3))],
            "nets": _nets(A="J1.1 RN1.1", B="J1.2 RN1.2", C="J1.3 RN1.3", KA="RN1.8 D1.2",
                          KB="RN1.7 D2.2", KC="RN1.6 D3.2", GND="J1.4 D1.1 D2.1 D3.1")}


def _common_pin():
    """A network whose common pin belongs to every unit of the symbol."""
    return {"parts": [_part("RN1", "10k", "Device:R_Network04_Split"), _header("J1", 4)],
            "nets": _nets(**{"+5V": "RN1.1"}, A="J1.1 RN1.2", B="J1.2 RN1.3", C="J1.3 RN1.4",
                          D="J1.4 RN1.5")}


def _switch():
    """A switch of two poles that picks one of two stereo inputs."""
    return {"parts": [_part("SW1", "DPDT", "Switch:SW_DPDT_x2"), _header("J1", 4),
                      _header("J2", 2)],
            "nets": _nets(L1="J1.1 SW1.1", L2="J1.2 SW1.3", R1="J1.3 SW1.4", R2="J1.4 SW1.6",
                          LEFT="SW1.2 J2.1", RIGHT="SW1.5 J2.2")}


SPECS = {f.__name__[1:]: f for f in (_op_amp, _quad_gate, _dual_fet, _resistors, _common_pin,
                                     _switch)}
UNITS = {"op_amp": "U1A U1B U1C", "quad_gate": "U1A U1B U1E", "dual_fet": "Q1A Q1B",
         "resistors": "RN1A RN1B RN1C", "common_pin": "RN1A RN1B RN1C RN1D",
         "switch": "SW1A SW1B"}


@functools.cache
def _drawn(name):
    spec = SPECS[name]()
    result = draw(spec, max_evals=3000, max_seconds=600)
    assert result.drawing is not None, result.report.declined
    return result.drawing, result.report


def _at(d, name):
    return d.parts[name].at_mm


@pytest.mark.parametrize("name", SPECS)
def test_each_gate_in_use_is_a_body(name):
    """The bodies on the sheet are the units in use, in the orientation of their symbol, and the
    drawing has the circuit of the spec without a fault."""
    d, report = _drawn(name)
    first = next(p["ref"] for p in SPECS[name]()["parts"])
    assert " ".join(r for r, p in d.parts.items() if p.ref == first) == UNITS[name]
    assert netcheck(d) == set()
    found = metrics(d)
    assert {k: found[k] for k in HARD if found.get(k)} == {}
    assert set(report.kinds) == {p["ref"] for p in SPECS[name]()["parts"]}  # told by package


@pytest.mark.skipif(not Path(KICAD_CLI).exists(), reason="kicad-cli is not installed")
@pytest.mark.parametrize("name", SPECS)
def test_kicad_reads_the_circuit_and_finds_no_error(name, tmp_path):
    """The netlist is the spec's, also at a pin that every unit shows, and the rule check has no
    error; of an unused gate it says that the unit is missing."""
    sheet, said = tmp_path / "s.kicad_sch", tmp_path / "erc.json"
    sheet.write_text(sheet_text(_drawn(name)[0]))
    nets = [(n["name"], [tuple(q) for q in n["nodes"]]) for n in SPECS[name]()["nets"]]
    partition = check_netlist_partition(sheet, nets)
    assert partition["checked"]
    assert partition["ok"], partition
    subprocess.run([KICAD_CLI, "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(said), str(sheet)], check=True, capture_output=True)
    found = collections.defaultdict(set)
    for page in json.loads(said.read_text())["sheets"]:
        for v in page["violations"]:
            found[v["severity"]].add(v["type"])
    assert found["error"] == set()
    assert ("missing_unit" in found["warning"]) == (name in ("quad_gate", "resistors"))


def test_alike_channels_come_out_alike():
    """Two stages around the gates of one op-amp stand one below the other, part for part."""
    d, _report = _drawn("op_amp")
    ax, ay = _at(d, "U1A")
    bx, by = _at(d, "U1B")
    assert (ax == bx) and abs(ay - by) > 10
    for a, b in (("R1", "R3"), ("R2", "R4")):
        assert (_at(d, b)[0], round(_at(d, b)[1] - _at(d, a)[1], 2)) == (_at(d, a)[0],
                                                                       round(by - ay, 2))
        assert d.parts[a].rotation_deg == d.parts[b].rotation_deg


def test_a_supply_unit_stands_at_its_capacitor():
    """The supply unit is drawn once; the capacitor that ``decouples`` it is the part nearest."""
    d, _report = _drawn("op_amp")
    supply = _at(d, "U1C")
    near = min((r for r in d.parts if r != "U1C"),
               key=lambda r: abs(_at(d, r)[0] - supply[0]) + abs(_at(d, r)[1] - supply[1]))
    assert near == "C1"
    assert all(d.parts[r].rotation_deg == 0 for r in ("U1A", "U1B", "U1C"))


def test_gates_follow_the_signal():
    """The gate that feeds another stands left of it."""
    d, _report = _drawn("quad_gate")
    assert _at(d, "U1A")[0] < _at(d, "U1B")[0]
    d, _report = _drawn("switch")
    assert _at(d, "SW1A")[0] == _at(d, "SW1B")[0]


def test_an_unused_gate_that_the_spec_lists_is_drawn():
    """A spec with one entry per unit asks for that unit, wired or not."""
    spec = _quad_gate()
    whole = spec["parts"].pop(0)
    spec["parts"] += [{**whole, "unit": u} for u in (1, 2, 3, 5)]
    d = draw(spec, max_evals=1000, max_seconds=600).drawing
    assert [r for r, p in d.parts.items() if p.ref == "U1"] == ["U1A", "U1B", "U1C", "U1E"]
    assert netcheck(d) == set()


def test_one_gate_in_use_is_drawn_as_before():
    """The supply unit of a package with one gate in use stays on that gate's body."""
    spec = _op_amp()
    spec["parts"] = [p for p in spec["parts"] if p["ref"] not in ("R3", "R4")]
    spec["nets"] = [n for n in spec["nets"] if n["name"] not in ("IN2", "SUM2", "OUT2")]
    spec["nets"][1]["nodes"].remove(["U1", "5"])
    d = draw(spec, max_evals=1000, max_seconds=600).drawing
    assert "U1" in d.parts
    assert d.units == {}


def test_a_body_does_not_take_the_name_of_a_part():
    """``U1A`` may be the reference of another part."""
    spec = _op_amp()
    next(p for p in spec["parts"] if p["ref"] == "R1")["ref"] = "U1A"
    for net in spec["nets"]:
        net["nodes"] = [["U1A" if r == "R1" else r, p] for r, p in net["nodes"]]
    d = draw(spec, max_evals=1000, max_seconds=600).drawing
    assert netcheck(d) == set()
    assert (d.parts["U1A"].ref, len({p.ref for p in d.parts.values()})) == ("U1A", 6)


def test_the_file_says_reference_and_unit(tmp_path):
    """Every body carries the reference of its package and the number of its unit."""
    sheet = tmp_path / "s.kicad_sch"
    sheet.write_text(sheet_text(_drawn("op_amp")[0]))
    poses = extract_unit_poses(sheet)
    assert {"U1#u1", "U1#u2", "U1#u3", "R1#u1"} <= set(poses)
    assert "U1A" not in sheet.read_text()
    assert [unit_letters(u) for u in (1, 26, 27, 53)] == ["A", "Z", "AA", "BA"]


# --- what else the circuits with gates needed -----------------------------------


def test_two_pins_that_point_at_each_other_make_a_box():
    """A project symbol of a dual slide potentiometer has the ends of its tracks face to face:
    a wire from one runs into the other."""
    lib = "local:Slide_Dual"
    pins = {1: (-11.43, 0, 0), 2: (-7.62, 5.08, 270), 3: (-2.54, 0, 180),
            4: (2.54, 0, 0), 5: (7.62, 5.08, 270), 6: (11.43, 0, 180)}
    block = f'(symbol "{lib}" (symbol "Slide_Dual_1_1" ' + "".join(
        f"(rectangle (start {x - 2.54} -1.27) (end {x + 2.54} 1.27) (stroke (width 0)) "
        "(fill (type none)))" for x in (-7.62, 7.62)) + "".join(
        f'(pin passive line (at {x} {y} {turn}) (length 2.54) (name "~") (number "{n}"))'
        for n, (x, y, turn) in pins.items()) + "))"
    ends = " ".join(f"J1.{i} VR1.{i}|" for i in range(1, 7)).split("|")
    spec = {"parts": [_part("VR1", "Slide_Dual", lib), _header("J1", 6)],
            "nets": _nets(**{f"N{i}": e for i, e in enumerate(ends[:6], 1)}),
            "_lib_symbols": {lib: block}}
    result = draw(spec, max_evals=1000, max_seconds=600)
    assert result.drawing is not None, result.report.declined
    assert [s.why for s in result.report.substitutions] == [
        "its pins 3 and 4 point at each other"]


def test_a_try_never_repeats_the_one_that_failed(monkeypatch):
    """After a wider try fails as well, the next one joins the nets of a bus by name, or gives a
    ground that came out open a symbol at every pin."""
    spec = {"parts": [_header("J1", 9), _header("J2", 9)],
            "nets": _nets(**{f"D{i}": f"J1.{i + 1} J2.{i + 1}" for i in range(8)},
                          GND="J1.9 J2.9")}
    spec = nobody_named(spec, [f"D{i}" for i in range(8)], "J3")
    seen, real = [], layout._draw

    def tries(*args):
        cut, wide, plain = args[4:7]
        seen.append((len(cut), wide, set(plain)))
        if not cut:
            raise ValueError
        return real(*args)

    monkeypatch.setattr(layout, "_draw", tries)
    monkeypatch.setattr(layout, "netcheck", lambda d: set() if len(d.powers) > 1 else {"GND"})
    monkeypatch.setattr(layout, "rails", lambda d, _spec, plain, _rows=None: (
        None if plain else d.powers.__delitem__(slice(1, None))))
    layout.lay_out(Reading(spec), spec, 200)
    assert seen == [(0, 0, set()), (0, 2, set()), (8, 2, set()), (8, 2, {"GND"})]


def test_a_plain_net_keeps_its_symbols():
    spec = {"parts": [_c("C1"), _c("C2")], "nets": _nets(GND="C1.2 C2.2", A="C1.1", B="C2.1")}
    left = {}
    for plain in ((), ("GND",)):
        d = Drawing(spec, kinds={"C1": "capacitor", "C2": "capacitor"})
        d.parts["C2"] = dataclasses.replace(d.parts["C2"], at_mm=(12.7, 0.0))
        d.powers = [("GND", q.at, 0) for r in d.parts for q in d.pins(r) if q.num == "2"]
        rails(d, spec, plain)
        left[plain] = len(d.powers)
    assert left == {(): 1, ("GND",): 2}


# --- with the rest of the layout ----------------------------------------------


def _clock():
    """A crystal at one gate of a 74HC04, and a second gate that passes the clock on."""
    return {"parts": [_part("U1", "74HC04", "74xx:74HC04", SOIC14), _c("C3", decouples="U1.14"),
                      _part("Y1", "8MHz", "Device:Crystal", "Crystal:Crystal_HC49-4H_Vertical"),
                      _c("C1", "22pF"), _c("C2", "22pF"), _r("R1", "1M"), _header("J1", 3)],
            "nets": _nets(**{"+5V": "U1.14 C3.1 J1.1"}, GND="U1.7 C3.2 C1.2 C2.2 J1.3",
                          XI="U1.1 Y1.1 C1.1 R1.1", XO="U1.2 U1.3 Y1.2 C2.1 R1.2",
                          CLK="U1.4 J1.2")}


def test_a_crystal_is_one_figure_at_the_gate_it_belongs_to():
    reading = Reading(_clock())
    model = Model(reading.source, reading)
    assert {r: (o.chip, o.across) for r, o in model.osc.items()} == {"Y1": ("U1A", "R1")}
    d = draw(_clock(), max_evals=3000, max_seconds=600).drawing
    assert {"U1A", "U1B"} <= set(d.parts)
    assert netcheck(d) == set()
    assert {k: n for k, n in metrics(d).items() if k in HARD and n} == {}


def _named(d):
    return {n for n, *_ in d.labels}


def test_a_net_the_board_names_shows_its_name_on_a_sheet_with_gates():
    """The ``board`` block has to survive the listing by bodies."""
    spec = _op_amp()
    plain = draw(spec, max_evals=1000, max_seconds=600).drawing
    assert "SUM1" in plain.named | ({n["name"] for n in spec["nets"]} - _named(plain))
    named = draw({**spec, "board": {"net_rules": [{"nets": ["SUM1"]}]}}, max_evals=1000,
                 max_seconds=600).drawing
    assert "SUM1" in _named(named) - named.named  # the board's own label, no word on a wire


def test_a_moved_gate_is_told_as_the_sheet_shows_it():
    assert rule_bridge.shown(["U1#u2", "C1", "K1#u27"]) == "C1, K1AA, U1B"
