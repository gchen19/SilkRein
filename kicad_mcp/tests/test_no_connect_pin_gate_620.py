"""#620 — a net on a pin the symbol types ``no_connect``.

KiCad's STM32G031K8Tx types pins 19 (``NC/PA9``) and 21 (``NC/PA10``) ``no_connect``,
and KiCad never joins such a pin to the net drawn on it. The build used to search for a
drawing and then refuse it as ``net_split``; it now names the pins before the search.
"""
from __future__ import annotations

import json
import shutil

import pytest
from silkrein.authoring.authoring import project_builder
from silkrein.authoring.authoring.no_connect_gate import no_connect_pin_rows
from silkrein.authoring.authoring.sch_refusals import refusal_result
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.core.sch_build_error import SchematicBuildError

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.cli import KiCadCli

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _spec(rx: str, tx: str) -> dict:
    return {
        "board": {"size_mm": [40, 30], "layers": 2},
        "parts": [
            {"ref": "U1", "value": "STM32G031K8T6", "symbol": "MCU_ST_STM32G0:STM32G031K8Tx",
             "footprint": "Package_QFP:LQFP-32_7x7mm_P0.8mm", "pcb_at_mm": [15, 15]},
            {"ref": "J1", "value": "UART", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
             "pcb_at_mm": [34, 8], "role": "connector"}],
        "nets": [{"name": "+3V3", "nodes": [["U1", "4"], ["J1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "5"], ["J1", "2"]]},
                 {"name": "USART1_TX", "nodes": [["U1", tx], ["J1", "3"]]},
                 {"name": "USART1_RX", "nodes": [["U1", rx], ["J1", "4"]]}]}


def test_the_build_refuses_before_the_search_and_names_the_pins(tmp_path, monkeypatch):
    monkeypatch.setattr(project_builder, "_emit_all", lambda *_a, **_k: pytest.fail("searched"))
    with pytest.raises(SchematicBuildError) as info:
        build_project(_spec("21", "19"), tmp_path, project_name="t")
    exc = info.value
    assert exc.code == "no_connect_pin"
    assert exc.nets == ("USART1_TX", "USART1_RX") and exc.parts == ("U1",)
    assert "U1.21 (NC/PA10)" in str(exc)
    assert "Same port on: U1.23 (PA10/PA12, free)" in str(exc)
    assert [(p["pin"], [a["pin"] for a in p["alternatives"]]) for p in exc.detail["pins"]] == [
        ("19", ["22"]), ("21", ["23"])]
    assert list(tmp_path.iterdir()) == []                  # no file written
    json.dumps(refusal_result(exc))


def test_an_alternative_already_in_use_says_so():
    spec = _spec("21", "22")
    spec["nets"][3]["nodes"][0] = ["U1", "19"]             # RX on NC/PA9, TX holds PA9/PA11
    (row,) = no_connect_pin_rows(parse_spec(spec))
    assert row["alternatives"] == [
        {"pin": "22", "name": "PA9/PA11", "ports": ["PA9"], "net": "USART1_TX"}]


def test_a_net_of_that_pin_alone_is_left_alone():
    spec = _spec("23", "22")
    spec["nets"].append({"name": "SPARE", "nodes": [["U1", "21"]]})
    assert no_connect_pin_rows(parse_spec(spec)) == []


def test_a_board_only_build_warns_and_builds(tmp_path):
    res = build_project(_spec("21", "19"), tmp_path, project_name="t", schematic=False)
    assert (tmp_path / "t.kicad_pcb").is_file()
    (warning,) = [w for w in res["warnings"] if "types no_connect" in w]
    assert "U1.19" in warning and "U1.21" in warning


def test_check_spec_reports_each_pin():
    got = check_spec(_spec("21", "19"), forecast=False)
    hits = [f for f in got["findings"] if f["rule"] == "structure.no_connect_pin"]
    assert got["ok"] is False and [f["nets"] for f in hits] == [["USART1_TX"], ["USART1_RX"]]


@needs_kicad
def test_strict_off_still_ships_the_open_as_a_report(tmp_path):
    """The premise of the refusal, asked of KiCad: only the ``no_connect`` pins are cut off."""
    res = build_project(_spec("21", "19"), tmp_path, project_name="t", strict_net_merge=False)
    assert res["sheet_layout"]["drawn_by"] == "search"          # #366: a box would hide the open
    assert "U1.19, U1.21" in res["sheet_layout"]["reason"]
    split = {s["spec_net"]: s["groups"] for s in res["netlist_partition"]["split"]}
    assert split == {"USART1_RX": [["J1.4"], ["U1.21"]], "USART1_TX": [["J1.3"], ["U1.19"]]}


@needs_kicad
def test_the_named_alternatives_build_whole_and_erc_clean(tmp_path):
    res = build_project(_spec("23", "22"), tmp_path, project_name="t")
    assert res["netlist_partition"]["checked"] and res["netlist_partition"]["ok"]
    erc = KiCadCli().erc(tmp_path / "t.kicad_sch").report
    assert [v["type"] for sheet in erc["sheets"] for v in sheet["violations"]] == []
