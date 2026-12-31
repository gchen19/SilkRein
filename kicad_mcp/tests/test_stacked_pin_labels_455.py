"""#455 — same-net pins one part stacks on one tip share ONE net label.

KiCad's ``Connector:USB_C_Receptacle_USB2.0_16P`` draws its four VBUS pins (A4, A9, B4,
B9) on a single point, and ``MCU_RaspberryPi:RP2040`` its six IOVDD pins (the fixture
here: on a small receptacle sheet the pin-group pass hides the copies). The glyph
stage already drew one power glyph for such a stack (SR-2800) but still printed one
label per pin, so ``VBUS`` stood four times on itself: 6 HARD ``label_over_label``.
KiCad joins pins that share a point, so one label names them all.
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from types import SimpleNamespace

import pytest
from silkrein.schematic.authoring.sch_gd.trunk_destrike import _convert

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd.glue import _apply_terminal_fuse_gate
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from tests.test_rebuild_spec_pose_3278 import _move_in_file

_IOVDD = ("1", "10", "22", "33", "42", "49")      # one point in the symbol
_LABEL = re.compile(r'\((?:global_|hierarchical_)?label "([^"]+)"\s*(?:\(shape \w+\)\s*)?'
                    r'\(at ([-\d.]+) ([-\d.]+)')


def _spec(rails: dict[str, tuple] | None = None) -> dict:
    """RP2040 and two capacitors on a rail no power symbol draws, so it is labelled.
    ``rails`` splits the IOVDD stack over several nets."""
    rails = rails or {"VDDIO_SW": _IOVDD}
    nets = [{"name": n, "nodes": [["U1", p] for p in pads]} for n, pads in rails.items()]
    nets[0]["nodes"] += [["C1", "1"], ["C2", "1"]]
    return {"parts": [
        {"ref": "U1", "value": "RP2040", "symbol": "MCU_RaspberryPi:RP2040",
         "footprint": "Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm",
         "no_connect": dict.fromkeys(("43", "44", "48"), "not the subject")},
        *({"ref": r, "value": "100nF", "symbol": "Device:C", "footprint": "0603"}
          for r in ("C1", "C2")),
    ], "nets": [*nets, {"name": "DVDD", "nodes": [["U1", "23"], ["U1", "50"]]},
                {"name": "GND", "nodes": [["U1", "57"], ["C1", "2"], ["C2", "2"]]}]}


def _labels(text: str) -> Counter:
    return Counter((n, float(x), float(y)) for n, x, y in _LABEL.findall(text))


def _build(spec, out):
    """A pinned combo: the search can pick one whose pin-group pass hides the copies."""
    return build_project(copy.deepcopy(spec), out, project_name="p", place_board=False,
                         strict_footprints=False, sch_gd_levers={"port_labels": True})


def _assert_partition(res):
    part = res["netlist_partition"]
    if not part.get("checked"):
        pytest.skip("kicad-cli netlist not available")
    assert part["ok"] and not part["merged"] and not part["split"], part


def _rail(sch) -> dict:
    return {k: n for k, n in _labels(sch.read_text()).items() if k[0] == "VDDIO_SW"}


def test_six_stacked_supply_pins_print_one_label(tmp_path):
    res = _build(_spec(), tmp_path)
    rail = _rail(tmp_path / "p.kicad_sch")
    assert rail, "the rail must be labelled for this test to mean anything"
    assert set(rail.values()) == {1}, f"labels printed on each other: {rail}"
    assert sum(rail.values()) == 3, f"one per capacitor and one for the stack, got {rail}"
    _assert_partition(res)                    # all six pins are still on VDDIO_SW


def test_a_hand_moved_part_takes_its_one_label_along(tmp_path):
    """The lock rebuild drags what stands on each OLD pin tip: with one label for six
    pins, the label moves once, with the part."""
    _build(_spec(), tmp_path)
    sch = tmp_path / "p.kicad_sch"
    before = _rail(sch)
    _move_in_file(sch, "U1", 12.7, 7.62)
    res = _build(_spec(), tmp_path)
    assert res["preserved_refs"] == ["U1"]
    after = _rail(sch)
    assert after != before
    assert set(after.values()) == {1}, after
    assert len(after) == len(before)
    _assert_partition(res)


def test_stacked_pins_on_different_nets_each_keep_their_name():
    """A stack split over two nets is a short KiCad will make. Both names stay on the
    point, so the merge is still visible to every check that looks for one."""
    res = glue._run_once(_spec({"VDDIO_SW": _IOVDD[:3], "VDDIO_B": _IOVDD[3:]}))
    got = Counter(lb.net for lb in res.geometry.labels
                  if (lb.owner or ("",))[0] == "U1" and lb.net.startswith("VDDIO"))
    assert got == {"VDDIO_SW": 1, "VDDIO_B": 1}


# --- the two late conversions that also print a label per pin -----------------

def test_fuse_gate_conversion_names_a_stack_once():
    wires = [WireSeg(a=(0.0, 0.0), b=(5.0, 0.0), net="A"),
             WireSeg(a=(5.0, 0.0), b=(10.0, 0.0), net="A"),
             WireSeg(a=(5.0, 0.0), b=(5.0, 8.0), net="B")]        # a shared vertex: fused
    circuit = SimpleNamespace(nets=[
        SimpleNamespace(name="A", nodes=[("P", "1"), ("P", "2"), ("Q", "1")]),
        SimpleNamespace(name="B", nodes=[("R", "1"), ("R", "2"), ("R", "3"), ("R", "4")])])
    pins = {("P", "1"): (0.0, 0.0), ("P", "2"): (0.0, 0.0), ("Q", "1"): (10.0, 0.0),
            **{("R", str(k)): (5.0, 8.0) for k in range(1, 5)}}
    g = Geometry(wires=wires)
    assert _apply_terminal_fuse_gate(g, circuit, {"A": "wire", "B": "wire"},
                                     lambda r, p: pins.get((r, p)),
                                     lambda _r, _p: (1.0, 0.0), dict(pins), None) == 1
    assert sorted((lb.net, lb.at) for lb in g.labels) == [("A", (0.0, 0.0)), ("A", (10.0, 0.0))]


def test_destrike_conversion_names_a_stack_once():
    g = Geometry(wires=[WireSeg(a=(0.0, 0.0), b=(10.0, 0.0), net="A")],
                 labels=[LabelGlyph(at=(10.0, 0.0), net="A")])
    out = (1.0, 0.0)
    _convert(g, SimpleNamespace(name="A"),
             [((0.0, 0.0), out), ((0.0, 0.0), out), ((10.0, 0.0), out)])
    assert sorted(lb.at for lb in g.labels) == [(0.0, 0.0), (10.0, 0.0)]
