"""MCP tool surface for the wireless index (issue SR-334)."""
from __future__ import annotations

import kicad_mcp.server as srv


def test_find_wireless_module_tool_delegates():
    r = srv.find_wireless_module(protocol="BLE", ecosystem="zephyr")
    assert r["ok"] and r["count"] > 0
    assert all(m["ecosystems"].get("zephyr_board") for m in r["matches"])
    assert r["provenance"]


def test_find_wireless_module_tool_cellular():
    ids = {m["id"] for m in srv.find_wireless_module(protocol="LTE-M")["matches"]}
    assert {"nordic-nrf9160", "ublox-sara-r5"} <= ids


def test_suggest_dev_kit_tool_delegates():
    r = srv.suggest_dev_kit("nRF52840")
    assert r["ok"]
    assert any(m["id"] == "nordic-nrf52840" for m in r["matches"])


def test_suggest_dev_kit_tool_unknown():
    r = srv.suggest_dev_kit("not-a-radio-part")
    assert r["ok"] and r["count"] == 0
