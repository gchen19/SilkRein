"""SR-1793 — a pin tip joined to a wire by a junction dot is a connection, judged as one.

The old ``wire_through_foreign_pin`` flagged every capacitor T-tapped onto a rail whose
name it could not infer. MEASURED with kicad-cli 10: a pin tip in a wire's interior is
connected iff a junction dot sits on it; with no dot the pin stays on its own net. So the
dotted tap is re-judged (LETHAL only when two KNOWN nets meet) and the dotless one keeps
the verdict it had.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import ViolationKind, score_schematic
from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_label_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.pin_tap import detect_pin_tap_merges

HAND = Path(__file__).parent / "datasets/hand_authored_references"
WTFP = ViolationKind.WIRE_THROUGH_FOREIGN_PIN


def _pool(*obs, dots=()) -> ObstaclePool:
    pool = ObstaclePool()
    for o in obs:
        pool.add(o)
    for d in dots:
        pool.add_junction(d)
    return pool


def _wire(n: int, a, b, net: str = ""):
    return make_wire_obstacle(uuid=f"w{n}", net_name=net, start=a, end=b)


def _tip(ref: str, pin: str, at):
    return make_pin_tip_obstacle(f"tip-{ref}.{pin}", ref, pin, at)


def _label(name: str, at):
    x, y = at
    box = (x, y - 1.0, x + 3.0, y)
    return make_label_obstacle(f"lbl-{name}-{x}-{y}", name, at, 0, {0: box})


def _rail():
    """A horizontal rail y=50, x 40..80; its name arrives by a stub that joins it at x=70
    with a dot — the shape the issue reports."""
    return [_wire(1, (40.0, 50.0), (80.0, 50.0)), _wire(2, (70.0, 50.0), (70.0, 40.0)),
            _label("VIN", (70.0, 40.0))]


def test_a_dotted_tap_onto_its_own_rail_is_not_a_finding():
    pool = _pool(*_rail(), _tip("C1", "1", (50.0, 50.0)), _tip("C2", "1", (60.0, 50.0)),
                 dots=[(70.0, 50.0), (50.0, 50.0), (60.0, 50.0)])
    pin_nets = {"C1.1": "VIN", "C2.1": "VIN"}
    assert list(detect_pin_tap_merges(pool, pin_nets)) == []
    assert list(detect_pin_tap_merges(pool, None)) == []      # and with no spec either


def test_a_dotted_tap_onto_a_foreign_rail_is_lethal_and_says_which_nets():
    pool = _pool(*_rail(), _tip("C1", "1", (50.0, 50.0)),
                 dots=[(70.0, 50.0), (50.0, 50.0)])
    (v,) = detect_pin_tap_merges(pool, {"C1.1": "VOUT"})
    assert v.kind is WTFP and "VOUT" in v.description and "VIN" in v.description


def test_without_a_spec_the_pins_net_comes_from_its_own_stub():
    """A stub labelled FB ends on the tip; the VIN rail runs through it with a dot."""
    pool = _pool(*_rail(), _tip("R1", "2", (50.0, 50.0)),
                 _wire(3, (50.0, 50.0), (50.0, 60.0)), _label("FB", (50.0, 60.0)),
                 dots=[(70.0, 50.0), (50.0, 50.0)])
    (v,) = detect_pin_tap_merges(pool, None)
    assert "pin on FB" in v.description and "wire on VIN" in v.description


def test_an_unknown_side_is_a_connection_nobody_contradicted():
    nameless_rail = [_wire(1, (40.0, 50.0), (80.0, 50.0))]
    pool = _pool(*nameless_rail, _tip("C1", "1", (50.0, 50.0)), dots=[(50.0, 50.0)])
    assert list(detect_pin_tap_merges(pool, {"C1.1": "VIN"})) == []   # wire unknown
    pool = _pool(*_rail(), _tip("C1", "1", (50.0, 50.0)),
                 dots=[(70.0, 50.0), (50.0, 50.0)])
    assert list(detect_pin_tap_merges(pool, None)) == []              # pin unknown


def test_a_nameless_wire_takes_the_spec_net_of_the_pins_it_ends_on():
    """No label anywhere: the wire runs R1.1 -> R2.1 (both NODE) THROUGH C9.1 (GND) with
    a dot. The spec names both sides."""
    pool = _pool(_wire(1, (40.0, 50.0), (80.0, 50.0)),
                 _tip("R1", "1", (40.0, 50.0)), _tip("R2", "1", (80.0, 50.0)),
                 _tip("C9", "1", (60.0, 50.0)), dots=[(60.0, 50.0)])
    nets = {"R1.1": "NODE", "R2.1": "NODE", "C9.1": "GND"}
    (v,) = detect_pin_tap_merges(pool, nets)
    assert "pin on GND" in v.description and "wire on NODE" in v.description


def test_a_tap_with_no_dot_is_not_this_detectors_business():
    pool = _pool(*_rail(), _tip("C1", "1", (50.0, 50.0)), dots=[(70.0, 50.0)])
    assert list(detect_pin_tap_merges(pool, {"C1.1": "VOUT"})) == []


def test_the_dotless_verdict_is_unchanged_by_the_flag():
    """mcu_quad_decoupling/initial draws VDD wires across GND pin tips with no dot. KiCad
    does not connect them; the old LETHAL ("looks connected, is not") stands either way."""
    d = HAND / "mcu_quad_decoupling"
    counts = [sum(v.kind is WTFP for v in score_schematic(
        d / "initial.kicad_sch", pin_on_wire_connects=flag).lethal) for flag in (False, True)]
    assert counts[0] == counts[1] > 0


@pytest.mark.parametrize(("ref", "sheet", "with_spec", "was"), [
    ("opamp_summing", "good_placement.kicad_sch", True, 1),
    ("same_net_doubled_wire", "hand_wired.kicad_sch", False, 2),
])
def test_hand_drawn_dotted_taps_stop_being_lethal(ref, sheet, with_spec, was):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    d = HAND / ref
    spec = parse_spec(json.loads((d / "spec.json").read_text()), strict=False) \
        if with_spec else None

    def count(flag: bool) -> int:
        return sum(v.kind is WTFP for v in score_schematic(
            d / sheet, spec=spec, pin_on_wire_connects=flag).lethal)
    assert (count(False), count(True)) == (was, 0)


# --- the fact the rule rests on, asked of KiCad -------------------------------------

def _pin_nets(sch: Path) -> dict[str, str]:
    from kicad_mcp.cli import find_kicad_cli
    xml = sch.with_suffix(".xml")
    subprocess.run([find_kicad_cli(), "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], capture_output=True, check=False, timeout=300)
    return {f"{n.get('ref')}.{n.get('pin')}": net.get("name")
            for net in ET.parse(xml).getroot().iter("net") for n in net.findall("node")}


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_kicad_connects_a_pin_in_a_wires_interior_only_through_a_dot(tmp_path):
    """C2.1 (VDD) is wired up to (115, 83.65), across C1.2's tip (GND) at (115, 83.81)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    d = HAND / "mcu_quad_decoupling"
    src = (d / "initial.kicad_sch").read_text()
    spec = parse_spec(json.loads((d / "spec.json").read_text()), strict=False)

    plain = tmp_path / "plain.kicad_sch"
    plain.write_text(src)
    nets = _pin_nets(plain)
    assert (nets["C1.2"], nets["C2.1"]) == ("GND", "VDD")       # not connected

    dot = ('\t(junction (at 115 83.81) (diameter 0) (color 0 0 0 0) '
           '(uuid "11111111-2222-4333-8444-555555555555"))\n')
    at = src.index("\t(wire")
    dotted = tmp_path / "dotted.kicad_sch"
    dotted.write_text(src[:at] + dot + src[at:])
    nets = _pin_nets(dotted)
    assert nets["C1.2"] == nets["C2.1"]                          # fused

    hits = [v for v in score_schematic(dotted, spec=spec).lethal
            if v.kind is WTFP and "'C1.2'" in v.description]
    assert len(hits) == 1 and "junction" in hits[0].description
