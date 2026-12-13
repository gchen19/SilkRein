"""SR-2023 — a re-stubbed power glyph must not be drawn along a body outline.

The issue reads "the power pass's GND bus rides U3's body". The wire is neither
a bus nor ground: it is the **+5V glyph stub on U3.VO**, and the actor is
``_relocate_pierced_glyphs`` (the ``label_outward_justify`` / ``pierce_clear``
serializer pass), not the rail pass.

The pass re-stubs a glyph whose body a wire runs through, trying the placer's
stub fan on four exits — the pin's own outward axis, then REVERSE, then the two
perpendiculars. The reverse exit starts at the pin tip and runs back toward the
part: its first leg retraces the glyph's own pin to the body outline, and its
lateral leg then runs along that outline. Nothing in the pass's bar could see
it. ``Occupancy.segment_collides`` and the scorer's ``wire_through_body`` test
the body INTERIOR (a 0.3 mm inset), which a wire drawn exactly on the outline is
not in; the edge ride is measured only by ``detect_wire_hygiene`` on the emitted
file, where the build reports it as ``lethal_wire_on_body``.

The fixture is the ``rs485_node`` arm-E iteration-4 sheet reduced to its 5 V
regulator: 7 of 45 parts, 3 of 39 ``draw`` entries.
"""
from __future__ import annotations

import copy
from itertools import pairwise

import pytest

from kicad_mcp.authoring.sch_gd import serialize_glyphs as sg
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_restub as pr
from kicad_mcp.tools import authoring

_SUB = "Power 12V > 5V > 3V3"
_SPEC = {
    "parts": [
        {"ref": "U3", "value": "NCP1117-5.0", "subsystem": _SUB,
         "symbol": "Regulator_Linear:NCP1117-5.0_SOT223",
         "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2"},
        {"ref": "U4", "value": "MCP1700-3302E", "subsystem": _SUB,
         "symbol": "Regulator_Linear:MCP1700x-330xxTT",
         "footprint": "Package_TO_SOT_SMD:SOT-23"},
        {"ref": "D1", "value": "SS14", "subsystem": _SUB,
         "symbol": "Device:D_Schottky", "footprint": "Diode_SMD:D_SMA"},
        {"ref": "R8", "value": "1k", "subsystem": _SUB,
         "symbol": "Device:R", "footprint": "Resistor_SMD:R_0603_1608Metric"},
        {"ref": "C8", "value": "10uF", "subsystem": _SUB,
         "symbol": "Device:C", "footprint": "Capacitor_SMD:C_1206_3216Metric"},
        {"ref": "C9", "value": "10uF", "subsystem": _SUB,
         "symbol": "Device:C", "footprint": "Capacitor_SMD:C_0805_2012Metric"},
        {"ref": "C10", "value": "1uF", "subsystem": _SUB,
         "symbol": "Device:C", "footprint": "Capacitor_SMD:C_0603_1608Metric"},
    ],
    "nets": [
        {"name": "+12V", "nodes": [["D1", "2"]]},
        {"name": "VIN", "nodes": [["D1", "1"], ["C8", "1"], ["U3", "3"]]},
        {"name": "+5V", "nodes": [["U3", "2"], ["C9", "1"], ["U4", "3"],
                                  ["C10", "1"], ["R8", "1"]]},
        {"name": "+3V3", "nodes": [["U4", "2"]]},
        {"name": "GND", "nodes": [["C8", "2"], ["U3", "1"], ["C9", "2"],
                                  ["U4", "1"], ["C10", "2"]]},
        {"name": "PWR_LED", "nodes": [["R8", "2"]]},
    ],
    "draw": [
        {"place": "U4", "relative_to": "U3", "side": "right", "rotation": 0,
         "override": True, "gap_mm": 35.56, "align": "pin:U3.2=U4.3"},
        {"anchor": "U3.3", "override": True, "captions": True,
         "chain": [{"gap_mm": 5.08}, {"shunt_down": "C8"},
                   {"series": "D1", "gap_mm": 10.16}]},
        {"anchor": "U3.2", "override": True, "captions": True,
         "chain": [{"gap_mm": 5.08}, {"shunt_down": "C9"}, {"gap_mm": 7.62},
                   {"shunt_down": "C10"}, {"to": "U4.3"}]},
    ],
}


@pytest.fixture(autouse=True)
def _upstream_pierce(monkeypatch):
    """SR-2052 stopped the wire-hygiene re-stub from moving U3.VO's glyph under its
    own stub (the pose that sends it into ``_relocate_pierced_glyphs``) on this
    sheet. Put it back, so these tests keep exercising the refusal they were
    written for."""
    monkeypatch.setattr(pr, "_same_net_graze", lambda *a: False)


def _build(out) -> dict:
    return authoring.build_project(
        copy.deepcopy(_SPEC), str(out), "reg5v", preserve_edits=False,
        auto_split=False, sch_gd_levers={"label_outward_justify": True})


def _rides(result: dict) -> list:
    return [i["description"] for i in result["lethal_wire_on_body"]["items"]
            if i["kind"] == "wire_on_body"]


def test_no_wire_rides_a_body_on_the_emitted_sheet(tmp_path):
    r = _build(tmp_path)
    assert r["ok"] is True
    assert r["lethal_wire_on_body"]["wire_on_body"] == 0, _rides(r)
    # ``netlist_partition.ok`` is not asserted: the reduction leaves +12V on one
    # pin (D1.2), which KiCad names ``unconnected-…`` — a ``renamed`` entry that is
    # the fixture's, not the sheet's. Connectivity is what the re-stub could break.
    assert r["netlist_partition"]["merged"] == r["netlist_partition"]["split"] == []


def test_without_the_refusal_the_stub_rides_the_regulator_edge(tmp_path, monkeypatch):
    """The fixture still reaches the path: with the refusal off, the reverse exit
    is taken and the ride ships. If this stops failing-without, the layout has
    drifted off the reproduction and the test above has gone vacuous.

    SR-2820's sort key also ranks this shape (retrace the pin, then turn) last, so
    it is neutralised too: the counterfactual needs BOTH guards off."""
    monkeypatch.setattr(sg, "_cand_rides_body", lambda segs, bodies: False)
    monkeypatch.setattr(sg, "_stub_retraces", lambda path, live_ow: 0)
    r = _build(tmp_path)
    assert r["lethal_wire_on_body"]["wire_on_body"] == 1
    assert "NCP1117-5.0_SOT223" in _rides(r)[0]


_BODY = {"U3": (0.0, 0.0, 10.16, 7.62)}       # a pin on its right side tips at x=12.7


@pytest.mark.parametrize("path, rides", [
    # reverse exit: back along the own pin to the outline, then up the outline
    ([(12.7, 3.81), (10.16, 3.81), (10.16, 1.27)], True),
    # outward exit with the same lateral: clear of the body
    ([(12.7, 3.81), (15.24, 3.81), (15.24, 1.27)], False),
    # perpendicular exit whose lateral runs back to END on the outline: a touch
    ([(12.7, 3.81), (12.7, 1.27), (10.16, 1.27)], False),
    # along the top outline for a full pitch
    ([(12.7, 0.0), (10.16, 0.0), (7.62, 0.0)], True),
    # the de-stub: a single point, no wire at all
    ([(12.7, 3.81)], False),
])
def test_ride_predicate(path, rides):
    assert sg._cand_rides_body(list(pairwise(path)), _BODY) is rides


def test_ride_predicate_uses_the_scan_threshold():
    """Same ``> 1 mm`` bar as ``detect_wire_hygiene`` — a 1 mm run is a touch."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import _ON_BODY_MIN_MM
    def at(run):
        return [((10.16, 0.0), (10.16, run))]

    assert sg._cand_rides_body(at(_ON_BODY_MIN_MM), _BODY) is False
    assert sg._cand_rides_body(at(_ON_BODY_MIN_MM + 0.27), _BODY) is True
