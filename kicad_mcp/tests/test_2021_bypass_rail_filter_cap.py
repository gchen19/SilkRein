"""SR-2021: ``bypass_rail`` must not lay an RC low-pass's shunt cap in its cap row.

``detect_bypass_banks`` is pure structure — one IC pin plus a cap to GND — and
an ADC anti-alias filter (``AIN0 -> R12 -> U1.23``, ``C13`` to GND at the pin)
has exactly that shape. ``bypass_rail`` placed the cap in its row, drew the
row's rail and the IC-pin lead, and claimed the net; ``rc_lowpass`` runs later
and re-placed the cap beside its series R. The first motif's wires stayed where
the cap no longer was: a spur from the ADC pin ending on nothing.

Measured on rs485_node (45 parts, the default call): both ADC inputs carried
one, and AIN0_F's ended on the crystal's wire — KiCad ERC
``unconnected_wire_endpoint`` (reported as "length 0.0254 mm": kicad-cli's JSON
report prints positions and lengths divided by 100, the wire is 2.54 mm).

The scene below is that sheet delta-minimised to the four parts that still
reproduce it. ``C14`` is the second right-edge cap the motif needs to fire at
all (one isolated cap is left alone).
"""
from __future__ import annotations

import warnings

from kicad_mcp.authoring.sch_gd._util import _lib_id
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.wire_stage import _on_segment, all_pin_tips

_SPEC = {
    "parts": [
        {"ref": "U1", "value": "ATmega328P-A",
         "symbol": "MCU_Microchip_ATmega:ATmega328P-A",
         "footprint": "Package_QFP:TQFP-32_7x7mm_P0.8mm"},
        {"ref": "R12", "value": "1k", "symbol": "Device:R",
         "footprint": "Resistor_SMD:R_0603_1608Metric"},
        {"ref": "C13", "value": "100nF", "symbol": "Device:C",
         "footprint": "Capacitor_SMD:C_0603_1608Metric"},
        {"ref": "C14", "value": "100nF", "symbol": "Device:C",
         "footprint": "Capacitor_SMD:C_0603_1608Metric"},
    ],
    "nets": [
        {"name": "+5V", "nodes": [["U1", "4"], ["U1", "6"]]},
        {"name": "GND", "nodes": [["U1", "3"], ["U1", "5"], ["U1", "21"],
                                  ["C13", "2"], ["C14", "2"]]},
        {"name": "AIN0", "nodes": [["R12", "1"]]},
        {"name": "AIN0_F", "nodes": [["R12", "2"], ["C13", "1"], ["U1", "23"]]},
        {"name": "AIN1_F", "nodes": [["C14", "1"], ["U1", "24"]]},
    ],
}


def _near(p, q) -> bool:
    return abs(p[0] - q[0]) <= 0.4 and abs(p[1] - q[1]) <= 0.4


def _dangling_wire_ends(res) -> list:
    """Wire endpoints that touch nothing: no pin tip, no other wire of the
    net, no label, no power glyph or its stub."""
    g = res.geometry
    anchors = list(all_pin_tips(res.parts, res.catalog, _lib_id).values())
    anchors += [lab.at for lab in g.labels]
    for ps in g.power_symbols:
        anchors += [ps.at, *([ps.sym_at] if ps.sym_at else []), *ps.stub]
    out = []
    for i, w in enumerate(g.wires):
        if _near(w.a, w.b):
            continue
        for p in (w.a, w.b):
            if any(_near(p, q) for q in anchors):
                continue
            if any(j != i and o.net == w.net and not _near(o.a, o.b)
                   and _on_segment(p, o.a, o.b) for j, o in enumerate(g.wires)):
                continue
            out.append((w.net, p))
    return out


def _run():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _run_once(_SPEC)


def test_filter_cap_is_drawn_by_rc_lowpass_not_the_bypass_row():
    """``rc_lowpass`` owns R12 + C13 and ``bypass_rail`` owns neither. The
    first half also keeps the test below honest: it cannot pass on a sheet
    with no filter drawn on it."""
    res = _run()
    owners = {e["template"]: set(e["owns_refs"]) for e in res.layer2["engaged"]
              if {"C13", "R12"} & set(e["owns_refs"])}
    assert owners.get("rc_lowpass") == {"C13", "R12"}, owners
    assert "bypass_rail" not in owners, owners


def test_no_wire_end_is_left_where_the_filter_cap_was():
    res = _run()
    assert _dangling_wire_ends(res) == []
