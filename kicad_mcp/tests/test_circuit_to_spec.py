"""Tests for kicad_mcp.authoring.circuit_to_spec (Phase 11b).

The central gap: 11a emits nets with IC pins by NAME; Phase 4a needs NUMBERS.
These tests pin down the resolver (multi-pin expansion, thermal pad, A/K,
unresolved flagging), the generic-footprint mapping, and the assembled spec
(parse_spec acceptance + draft stamping). Plus a corpus-wide guard that every
ground truth resolves cleanly against its own pinmap.
"""
from __future__ import annotations

import glob
import json
import os

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.circuit_to_spec import (
    DRAFT_NOTICE, circuit_to_spec, map_ic_footprint,
    passive_footprint, resolve_circuit_pins,
)

CORPUS = os.path.join(os.path.dirname(__file__), "datasets", "phase_11")


# --- small synthetic circuit (boost, with an IC + passives) ----------------


def _boost() -> dict:
    return {
        "part_number": "MT3608",
        "topology": "boost",
        "primary_part": "U1",
        "parts": [
            {"ref": "U1", "type": "MT3608", "role": "regulator"},
            {"ref": "L1", "type": "inductor", "value": "4.7uH", "role": "boost_inductor"},
            {"ref": "C1", "type": "capacitor", "value": "22uF", "role": "input_decoupling"},
            {"ref": "D1", "type": "diode", "value": "Schottky", "role": "rectifier"},
            {"ref": "R1", "type": "resistor", "value": "190k", "role": "feedback_top"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "IN"], ["C1", "1"], ["L1", "1"]]},
            {"name": "SW", "nodes": [["U1", "SW"], ["L1", "2"], ["D1", "A"]]},
            {"name": "VOUT", "nodes": [["D1", "K"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "GND"], ["C1", "2"]]},
        ],
        "recommended_values": {"L1": "4.7uH", "C1": "22uF", "R1": "190k"},
        "design_dependent_values": ["R1"],
        "io_ports": ["VIN", "VOUT", "GND"],
    }


_MT3608_PINMAP = {"SW": "1", "GND": "2", "FB": "3", "EN": "4", "IN": "5", "NC": "6"}


# --- resolver: core --------------------------------------------------------


def test_ic_pin_names_become_numbers():
    spec, rep = resolve_circuit_pins(_boost(), {"U1": _MT3608_PINMAP})
    vin = next(n for n in spec["nets"] if n["name"] == "VIN")
    assert ["U1", "5"] in vin["nodes"]          # IN -> 5
    sw = next(n for n in spec["nets"] if n["name"] == "SW")
    assert ["U1", "1"] in sw["nodes"]           # SW -> 1
    assert rep.ok


def test_passive_pins_pass_through_and_polarity_maps():
    spec, _ = resolve_circuit_pins(_boost(), {"U1": _MT3608_PINMAP})
    sw = next(n for n in spec["nets"] if n["name"] == "SW")
    assert ["L1", "2"] in sw["nodes"]           # passive numeric unchanged
    assert ["D1", "1"] in sw["nodes"]           # diode A -> 1
    vout = next(n for n in spec["nets"] if n["name"] == "VOUT")
    assert ["D1", "2"] in vout["nodes"]         # diode K -> 2


def test_unknown_ic_pin_name_is_flagged_not_dropped():
    circ = _boost()
    circ["nets"][0]["nodes"].append(["U1", "BOGUS"])
    spec, rep = resolve_circuit_pins(circ, {"U1": _MT3608_PINMAP})
    assert not rep.ok
    assert any(u["pin"] == "BOGUS" for u in rep.unresolved)
    # kept in the net (surfaces downstream) rather than silently dropped
    vin = next(n for n in spec["nets"] if n["name"] == "VIN")
    assert ["U1", "BOGUS"] in vin["nodes"]


def test_multi_pin_signal_expands():
    pinmap = {"VIN": "10,11", "GND": "1"}
    circ = {
        "primary_part": "U1",
        "parts": [{"ref": "U1", "type": "X"}, {"ref": "C1", "type": "capacitor"}],
        "nets": [{"name": "VIN", "nodes": [["U1", "VIN"], ["C1", "1"]]}],
    }
    spec, rep = resolve_circuit_pins(circ, {"U1": pinmap})
    vin = next(n for n in spec["nets"] if n["name"] == "VIN")
    assert ["U1", "10"] in vin["nodes"]
    assert ["U1", "11"] in vin["nodes"]
    assert rep.expanded_multi_pin and rep.expanded_multi_pin[0]["pin"] == "VIN"


def test_thermal_pad_maps_to_max_pin_plus_one():
    pinmap = {"VIN": "1", "GND": "2", "OUT": "32", "PAD": "pad"}
    circ = {
        "primary_part": "U1",
        "parts": [{"ref": "U1", "type": "X"}],
        "nets": [{"name": "GND", "nodes": [["U1", "GND"], ["U1", "PAD"]]}],
    }
    spec, rep = resolve_circuit_pins(circ, {"U1": pinmap})
    gnd = next(n for n in spec["nets"] if n["name"] == "GND")
    assert ["U1", "33"] in gnd["nodes"]          # pad = max(32)+1
    assert rep.thermal_pad_pins["U1"] == "33"


# --- footprint / symbol mapping --------------------------------------------


def test_passive_footprint_map():
    assert passive_footprint("capacitor") == ("0805", "Device:C")
    assert passive_footprint("resistor") == ("0402", "Device:R")
    assert passive_footprint("inductor") == ("1206", "Device:L")
    assert passive_footprint("led") == ("0805", "Device:LED")
    assert passive_footprint("MT3608") is None   # an IC, not a passive


def test_map_ic_footprint_catalog_hit():
    fp, sym, matched = map_ic_footprint("SOIC-8 (D)", 8)
    assert fp == "SOIC-8"
    assert matched is True
    assert sym == "Connector_Generic:Conn_01x08"


def test_map_ic_footprint_qfn_by_pincount():
    fp, sym, matched = map_ic_footprint("VQFN-20 (RHL)", 20)
    assert fp == "QFN-20"
    assert matched is True


def test_map_ic_footprint_unmapped_package_generic():
    # DIP-8 isn't in the catalog -> raw package carried through + a
    # pin-count-matched generic connector, matched=False.
    fp, sym, matched = map_ic_footprint("DIP-8", 8)
    assert matched is False
    assert fp == "DIP-8"
    assert sym == "Connector_Generic:Conn_01x08"


def test_map_ic_footprint_small_packages_now_mapped():
    # The Phase 11 footprint-coverage pass added these to the catalog.
    assert map_ic_footprint("SOT-23-5 (DDC)", 5)[:2] == ("SOT-23-5", "Connector_Generic:Conn_01x05")
    assert map_ic_footprint("SOT-223", 3)[2] is True
    assert map_ic_footprint("TO-220 (KCS/KCT, 3-pin)", 3)[0] == "TO-220"
    assert map_ic_footprint("VSON-14 (DSJ)", 14)[0] == "DFN-14"
    assert map_ic_footprint("SON-8 (DLC)", 8)[0] == "SON-8"
    # HSOIC-8 must hit the EP variant (pad 9), NOT plain SOIC-8.
    assert map_ic_footprint("HSOIC-8 (DDA)", 8)[0] == "SOIC-8-EP"


# --- assembly --------------------------------------------------------------


def test_circuit_to_spec_builds_parseable_spec():
    spec, rep = circuit_to_spec(
        _boost(), {"U1": _MT3608_PINMAP},
        packages={"U1": "SOT-23-6"}, pin_counts={"U1": 6},
    )
    # Every part has a footprint; passives got Device symbols.
    by_ref = {p["ref"]: p for p in spec["parts"]}
    assert by_ref["C1"]["footprint"] == "0805"
    assert by_ref["C1"]["symbol"] == "Device:C"
    assert by_ref["U1"]["value"]  # non-empty (falls back to type)
    # Draft stamping.
    assert DRAFT_NOTICE in by_ref["U1"]["purpose"]
    assert spec["_phase11"]["draft"] is True
    assert spec["_phase11"]["design_dependent_values"] == ["R1"]
    # parse_spec accepts it (sch path, strict=False for non-catalog footprints).
    pcb_writer.parse_spec(spec, strict=False)


def test_value_falls_back_to_type_when_missing():
    circ = _boost()
    circ["parts"][0]["value"] = None  # U1 has no value
    spec, _ = circuit_to_spec(circ, {"U1": _MT3608_PINMAP},
                              packages={"U1": "SOT-23-6"}, pin_counts={"U1": 6})
    u1 = next(p for p in spec["parts"] if p["ref"] == "U1")
    assert u1["value"] == "MT3608"


# --- corpus-wide guard: every GT resolves against its own pinmap -----------


def test_all_ground_truths_resolve_cleanly():
    files = sorted(glob.glob(os.path.join(CORPUS, "*", "*", "ground_truth.json")))
    assert files
    for f in files:
        gt = json.load(open(f))
        meta = json.load(open(os.path.join(os.path.dirname(f), "meta.json")))
        primary = gt["primary_part"]
        spec, rep = circuit_to_spec(
            gt, {primary: gt["primary_part_pinmap"]},
            packages={primary: gt.get("package")},
            pin_counts={primary: meta.get("pin_count")},
        )
        assert rep.ok, f"{f}: unresolved {rep.unresolved}"
        # After resolution, every primary-IC net pin is numeric.
        for net in spec["nets"]:
            for ref, pin in net["nodes"]:
                if ref == primary:
                    assert str(pin).isdigit(), f"{f}: {ref}.{pin} not numeric"
        # Assembled spec is parseable.
        pcb_writer.parse_spec(spec, strict=False)
