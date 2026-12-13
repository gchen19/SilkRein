"""SR-1637 — four-side IC symbol synthesis for strip-placeholder ICs.

48 of 120 corpus ``U`` refs are ``Connector_Generic:Conn_01xNN`` strips. These
tests pin the synthesiser's contract: pads are sided from their net names
(ground bottom, rails top for big parts / left for small, inputs left, outputs
right), unconnected pads become hidden ``no_connect`` pins the catalog drops,
the block round-trips through the repo's own symbol parsers, connectors and
parts with explicit real symbols are left alone, and the default lever is AUTO
(an unposed spec is untouched).
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.ic_symbol_synth import (
    SYNTH_LIB,
    build_symbol_block,
    classify_pin_net,
    plan_sides,
    synthesize_ic_symbols,
)
from kicad_mcp.authoring.symbol_lib import parse_body_bbox, parse_pins_from_symbol_block


def _buck_spec():
    return {
        "parts": [
            {"ref": "U1", "value": "LMR33630", "footprint": "SOIC-8-EP"},
            {"ref": "C1", "value": "10uF", "footprint": "0603"},
            {"ref": "J1", "value": "Conn_01x04", "footprint": "PinHeader_1x04",
             "symbol": "Connector_Generic:Conn_01x04"},
            {"ref": "U2", "value": "LM358", "footprint": "SOIC-8",
             "symbol": "Amplifier_Operational:LM358"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "2"], ["U1", "3"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "1"], ["U1", "9"], ["C1", "2"]]},
            {"name": "SW", "nodes": [["U1", "8"]]},
            {"name": "FB", "nodes": [["U1", "5"]]},
            {"name": "BOOT", "nodes": [["U1", "7"]]},
            {"name": "VCC", "nodes": [["U1", "6"]]},
        ],
    }


def test_classify_pin_net():
    assert classify_pin_net("GND") == "ground"
    assert classify_pin_net("AGND") == "ground"
    assert classify_pin_net("VIN") == "supply"
    assert classify_pin_net("+3V3") == "supply"
    assert classify_pin_net("PVIN2") == "supply"
    assert classify_pin_net("SW") == "out"
    assert classify_pin_net("VOUT1") == "out"
    assert classify_pin_net("BST3") == "out"
    assert classify_pin_net("FB") == "in"
    assert classify_pin_net("EN") == "in"
    assert classify_pin_net("ADDR0") == "in"
    assert classify_pin_net("SDA") == "in"
    assert classify_pin_net("MYSTERY_7") == "other"
    assert classify_pin_net(None) == "nc"


def test_plan_sides_small_regulator_keeps_vin_left():
    pads = [str(i) for i in range(1, 10)]
    net_of = {"1": "GND", "9": "GND", "2": "VIN", "3": "VIN", "8": "SW", "5": "FB",
              "7": "BOOT", "6": "VCC"}
    sides = plan_sides(pads, net_of)
    assert [n for _, n in sides["bottom"]] == ["GND", "GND"]
    # three rail pins (VIN, VIN, VCC) earn the TOP row even on a 9-pad part
    assert [n for _, n in sides["top"]] == ["VCC", "VIN", "VIN"]
    assert {n for _, n in sides["left"]} == {"FB"}
    assert {n for _, n in sides["right"]} == {"BOOT", "SW"}
    assert [n for _, n in sides["nc"]] == ["NC"]                 # pad 4 unconnected
    # two rail pins keep the rails on the LEFT (the stock LMR33630 layout)
    net_of2 = dict(net_of)
    del net_of2["6"]
    sides2 = plan_sides(pads, net_of2)
    assert sides2["top"] == [] and {n for _, n in sides2["left"]} == {"VIN", "FB"}


def test_plan_sides_big_part_puts_rails_on_top():
    pads = [str(i) for i in range(1, 21)]
    net_of = {"1": "GND", "2": "GND", "3": "PVIN1", "4": "PVIN2", "5": "VDD",
              "6": "SW1", "7": "SW2", "8": "FB1", "9": "FB2", "10": "EN"}
    sides = plan_sides(pads, net_of)
    assert {n for _, n in sides["top"]} == {"PVIN1", "PVIN2", "VDD"}
    assert {n for _, n in sides["left"]} == {"FB1", "FB2", "EN"}
    assert {n for _, n in sides["right"]} == {"SW1", "SW2"}
    assert len(sides["nc"]) == 10


def test_block_round_trips_through_the_parsers():
    pads = [str(i) for i in range(1, 10)]
    net_of = {"1": "GND", "9": "GND", "2": "VIN", "3": "VIN", "8": "SW", "5": "FB",
              "7": "BOOT", "6": "VCC"}
    lib_id = f"{SYNTH_LIB}:LMR33630"
    blk = build_symbol_block(lib_id, "LMR33630", pads, net_of, footprint="SOIC-8-EP")
    assert blk.startswith(f'\t(symbol "{lib_id}"')
    pins = parse_pins_from_symbol_block(blk)
    by_num = {p["number"]: p for p in pins}
    assert set(by_num) == set(pads)
    assert by_num["1"]["name"] == "GND" and by_num["1"]["type"] == "power_in"
    assert by_num["8"]["name"] == "SW" and by_num["8"]["type"] == "passive"
    assert by_num["4"]["type"] == "no_connect" and by_num["4"]["hide"] is True
    x0, y0, x1, y1 = parse_body_bbox(blk)
    assert x1 > x0 and y1 > y0
    # every visible pin tip sits OUTSIDE the body, on the 1.27 grid, on its side
    for p in pins:
        if p["hide"]:
            continue
        x, y, rot = p["at"]
        assert abs(x / 1.27 - round(x / 1.27)) < 1e-6 and abs(y / 1.27 - round(y / 1.27)) < 1e-6
        assert not (x0 < x < x1 and y0 < y < y1)
        if rot == 0:
            assert x < x0
        elif rot == 180:
            assert x > x1
        elif rot == 90:
            assert y < y0
        elif rot == 270:
            assert y > y1
    # no two visible pins share a tip
    tips = [p["at"][:2] for p in pins if not p["hide"]]
    assert len(tips) == len(set(tips))


def test_catalog_drops_hidden_no_connect_pins_only():
    pads = [str(i) for i in range(1, 10)]
    net_of = {"1": "GND", "2": "VIN", "8": "SW"}
    lib_id = f"{SYNTH_LIB}:X"
    blk = build_symbol_block(lib_id, "X", pads, net_of)
    cat = SymbolCatalog(preloaded={lib_id: blk})
    assert set(cat.pin_numbers(lib_id)) == {"1", "2", "8"}
    # a stock symbol with hidden POWER pins keeps them (the op-amp's V+/V-)
    cat2 = SymbolCatalog()
    nums = cat2.pin_numbers("Amplifier_Operational:LM358")
    assert "8" in nums and "4" in nums


def test_synthesize_rewrites_only_strip_ics():
    spec = _buck_spec()
    out = synthesize_ic_symbols(spec)
    assert spec["parts"][0].get("symbol") is None            # input untouched
    by_ref = {p["ref"]: p for p in out["parts"]}
    assert by_ref["U1"]["symbol"] == f"{SYNTH_LIB}:LMR33630"
    assert by_ref["J1"]["symbol"] == "Connector_Generic:Conn_01x04"   # a connector stays
    assert by_ref["U2"]["symbol"] == "Amplifier_Operational:LM358"    # a real symbol stays
    assert "symbol" not in by_ref["C1"]
    assert set(out["_lib_symbols"]) == {f"{SYNTH_LIB}:LMR33630"}
    assert out["_synth_ic_refs"] == ["U1"]


def test_explicit_strip_placeholder_is_rewritten_too():
    spec = _buck_spec()
    spec["parts"][0]["symbol"] = "Connector_Generic:Conn_01x09"
    out = synthesize_ic_symbols(spec)
    assert out["parts"][0]["symbol"] == f"{SYNTH_LIB}:LMR33630"


def test_same_value_different_wiring_gets_distinct_blocks():
    spec = _buck_spec()
    spec["parts"].append({"ref": "U3", "value": "LMR33630", "footprint": "SOIC-8-EP"})
    spec["nets"].append({"name": "VIN_B", "nodes": [["U3", "2"]]})
    spec["nets"].append({"name": "GND", "nodes": [["U3", "1"]]})
    out = synthesize_ic_symbols(spec)
    syms = {p["ref"]: p["symbol"] for p in out["parts"] if p["ref"] in ("U1", "U3")}
    assert syms["U1"] != syms["U3"]
    assert len(out["_lib_symbols"]) == 2


def test_run_once_default_is_auto():
    """Since the SR-1637 follow-up the default is AUTO (``None``): off for an
    unposed spec, so the corpus emit is unchanged — see
    test_ic_symbol_synth_auto_1637.py for the resolution contract."""
    import inspect

    from kicad_mcp.authoring.sch_gd.glue import _run_once
    assert inspect.signature(_run_once).parameters["synth_ic_symbols"].default is None
