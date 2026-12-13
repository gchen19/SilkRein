"""SR-693 — the spec-level ``draw`` field: a user/agent-facing anchor-relative
pose resolved through the SR-688 ``PoseFrame`` and treated as a Layer-2 emission.

Three contracts, each its own test:

* absent ``draw`` ⇒ the emit is BYTE-IDENTICAL (the seam is default-absent);
* a valid pose is HONOURED: the posed parts land where the chain says, the
  covered net is drawn by the pose (``net_render == "template"``), and the
  in-process partition equals the spec's (a pose can never short or open);
* a pose that cannot resolve DECLINES loudly (diag record) and the emit is
  byte-identical to the no-``draw`` emit — never a partial drawing.

The toy: an MCU-ish 4-pin consumer with a horizontal pin, a series R and a
shunt C to GND off that pin — the rc_lowpass shape, but with the recognizer
starved (the R's far end goes to a connector, not a second consumer role the
motif library keys on), so the user pose is the only thing drawing it.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

_SYM = (
    '\t(symbol "TOY:CONS4" (pin_names (offset 1.016)) (exclude_from_sim no) '
    '(in_bom yes) (on_board yes)\n'
    '\t\t(property "Reference" "U" (at 0 7.62 0) (effects (font (size 1.27 1.27))))\n'
    '\t\t(property "Value" "CONS4" (at 0 -7.62 0) (effects (font (size 1.27 1.27))))\n'
    '\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
    '\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
    '\t\t(symbol "CONS4_0_1" (rectangle (start -5.08 5.08) (end 5.08 -5.08) '
    '(stroke (width 0.254) (type default)) (fill (type background))))\n'
    '\t\t(symbol "CONS4_1_1"\n'
    '\t\t\t(pin input line (at -7.62 2.54 0) (length 2.54) '
    '(name "IN" (effects (font (size 1.27 1.27))))'
    '(number "1" (effects (font (size 1.27 1.27)))))\n'
    '\t\t\t(pin power_in line (at -7.62 -2.54 0) (length 2.54) '
    '(name "VDD" (effects (font (size 1.27 1.27))))'
    '(number "2" (effects (font (size 1.27 1.27)))))\n'
    '\t\t\t(pin output line (at 7.62 2.54 180) (length 2.54) '
    '(name "OUT" (effects (font (size 1.27 1.27))))'
    '(number "3" (effects (font (size 1.27 1.27)))))\n'
    '\t\t\t(pin power_in line (at 7.62 -2.54 180) (length 2.54) '
    '(name "GND" (effects (font (size 1.27 1.27))))'
    '(number "4" (effects (font (size 1.27 1.27)))))\n'
    '\t\t)\n\t)\n'
)

_SPEC = {
    "board": {"name": "toy693"},
    "_lib_symbols": {"TOY:CONS4": _SYM},
    "parts": [
        {"ref": "U1", "symbol": "TOY:CONS4", "value": "CONS4",
         "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"},
        {"ref": "R1", "symbol": "Device:R", "value": "100",
         "footprint": "Resistor_SMD:R_0402_1005Metric"},
        {"ref": "C1", "symbol": "Device:C", "value": "100pF",
         "footprint": "Capacitor_SMD:C_0402_1005Metric"},
        {"ref": "J1", "symbol": "Connector_Generic:Conn_01x02", "value": "IN",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"},
    ],
    "nets": [
        {"name": "VDD", "nodes": [["U1", "2"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["J1", "2"]]},
        {"name": "MID", "nodes": [["U1", "3"], ["R1", "1"], ["C1", "1"]]},
        {"name": "SIG", "nodes": [["R1", "2"], ["J1", "1"]]},
    ],
}

# schemdraw-sequential: walk 7.62 mm out, hang C1 off that node, then R1 in series.
_DRAW = [{"anchor": "U1.3", "override": True,   # rc_lowpass fires here (SR-1205)
          "captions": True,                            # opt-in pose captions (SR-1211)
          "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"series": "R1"}]}]


def _emit(spec: dict):
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "t.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="auto",
                          horizontal_fields=True, hide_placeholder_pin_numbers=True,
                          pierce_clear=True)
        text = out.read_text()
    return res, text, diag


def _records(diag, component="user_pose"):
    return [r for r in getattr(diag, "records", []) if getattr(r, "component", None) == component]


def test_absent_draw_is_byte_identical():
    a = _emit(copy.deepcopy(_SPEC))[1]
    b = _emit(copy.deepcopy(_SPEC))[1]
    assert a == b


def test_pose_is_honoured_and_netlist_exact():
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    spec = copy.deepcopy(_SPEC)
    spec["draw"] = copy.deepcopy(_DRAW)
    res, _text, diag = _emit(spec)
    recs = _records(diag)
    assert recs and recs[-1].decision == "posed", recs
    # The pose claimed MID (every member wired) and left SIG/GND alone.
    assert res.net_render["MID"] == "template", res.net_render
    assert res.net_render["SIG"] != "template"
    # Geometry: R1 on U1.3's row, outward (+X) of the pin; C1 hangs below the
    # node BEFORE R1 (between the pin and R1).
    ux, uy = res.positions["U1"][0]
    (rx, ry), _ = res.positions["R1"]
    (cx, cy), _ = res.positions["C1"]
    assert rx > ux and abs(ry - (uy - 2.54)) < 1e-6, (res.positions["U1"], res.positions["R1"])
    assert ux < cx < rx and cy > ry, (res.positions["R1"], res.positions["C1"])
    # Partition: in-process netlist equals the spec's — a pose can never short/open.
    emitted = NL.emitted_netlist_inprocess(res, spec)
    ok, diff = NL.compare(emitted, NL.spec_netlist(spec))
    assert ok, diff


def test_unresolvable_pose_declines_loudly_and_changes_nothing():
    base = _emit(copy.deepcopy(_SPEC))[1]
    spec = copy.deepcopy(_SPEC)
    spec["draw"] = [{"anchor": "U1.9", "chain": [{"series": "R1"}]}]   # no such pin
    _res, text, diag = _emit(spec)
    recs = _records(diag)
    assert recs and recs[-1].decision == "declined", recs
    assert text == base


@pytest.mark.parametrize("bad", [
    {"anchor": "U1.3"},                                   # no chain
    {"anchor": "U1.3", "chain": [{"series": "J1"}]},      # not a 2-pin part
    {"anchor": "U1.3", "chain": [{"series": "C1"}]},      # legal: C1 in series, ends on GND
    {"anchor": "U1.3", "chain": [{"teleport": "R1"}]},    # unknown verb
])
def test_malformed_entries_never_partially_draw(bad):
    base = _emit(copy.deepcopy(_SPEC))[1]
    spec = copy.deepcopy(_SPEC)
    spec["draw"] = [bad]
    _res, text, diag = _emit(spec)
    recs = _records(diag)
    if recs and recs[-1].decision == "posed":
        # the one legal-shaped case above (a shunt C posed as series) resolves;
        # the partition must still be exact
        from kicad_mcp.authoring.sch_gd.verification import netlist as NL
        ok, diff = NL.compare(NL.emitted_netlist_inprocess(_res, spec),
                              NL.spec_netlist(spec))
        assert ok, diff
    else:
        assert text == base
