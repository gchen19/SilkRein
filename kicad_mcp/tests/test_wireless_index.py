"""Wireless module + dev-kit + firmware-ecosystem index (issue SR-333)."""
from __future__ import annotations

import pytest

from kicad_mcp.footprints.wireless_index import (
    find_wireless_module,
    load_index,
    suggest_dev_kit,
)


# --- data integrity --------------------------------------------------------


def test_index_loads_with_provenance():
    idx = load_index()
    assert idx["entries"] and idx["provenance"]


def test_every_entry_has_required_shape():
    for e in load_index()["entries"]:
        for key in ("id", "vendor", "silicon", "protocols", "dev_kits",
                    "ecosystems", "band"):
            assert key in e, (e.get("id"), key)
        assert e["protocols"], e["id"]
        assert e["dev_kits"], e["id"]


def test_entry_ids_unique():
    ids = [e["id"] for e in load_index()["entries"]]
    assert len(ids) == len(set(ids))


# --- find_wireless_module --------------------------------------------------


def test_ble_returns_ble_parts():
    res = find_wireless_module(protocol="BLE")
    ids = {m["id"] for m in res["matches"]}
    assert {"nordic-nrf52840", "silabs-efr32mg24", "espressif-esp32c6"} <= ids
    assert "ublox-sara-r5" not in ids       # cellular, not BLE


def test_ble_plus_zephyr_needs_a_board_target():
    res = find_wireless_module(protocol="BLE", ecosystem="zephyr")
    for m in res["matches"]:
        assert m["ecosystems"].get("zephyr_board")
        assert m["orderable_mpns"]           # has an orderable kit/module
    ids = {m["id"] for m in res["matches"]}
    assert "nordic-nrf52840" in ids
    # NINA-B306 lists Zephyr as an RTOS but no board target → excluded here.
    assert "ublox-nina-b306" not in ids


def test_protocol_normalization_wifi_and_ltem():
    wifi = {m["id"] for m in find_wireless_module(protocol="Wi-Fi")["matches"]}
    assert wifi == {"espressif-esp32c6", "espressif-esp32s3"}
    ltem = {m["id"] for m in find_wireless_module(protocol="lte-m")["matches"]}
    assert {"nordic-nrf9160", "ublox-sara-r5"} <= ltem


def test_lora_and_gnss():
    lora = {m["id"] for m in find_wireless_module(protocol="LoRa")["matches"]}
    assert {"st-stm32wle5-lora", "semtech-sx1262"} <= lora
    gnss = {m["id"] for m in find_wireless_module(protocol="GNSS")["matches"]}
    assert "ublox-zed-f9p" in gnss


def test_vendor_and_ecosystem_filters():
    nordic = find_wireless_module(vendor="Nordic")
    assert {m["vendor"] for m in nordic["matches"]} == {"Nordic Semiconductor"}
    idf = {m["id"] for m in find_wireless_module(ecosystem="ESP-IDF")["matches"]}
    assert idf == {"espressif-esp32c6", "espressif-esp32s3"}


def test_and_semantics_and_ranking():
    # protocol + vendor together
    res = find_wireless_module(protocol="Thread", vendor="Silicon Labs")
    assert {m["id"] for m in res["matches"]} == {"silabs-efr32mg24"}
    # zephyr-supported parts rank ahead of non-board parts for a broad query
    top = find_wireless_module(protocol="BLE")["matches"][0]
    assert top["ecosystems"].get("zephyr_board")


def test_no_criteria_returns_all_up_to_limit():
    res = find_wireless_module(limit=3)
    assert res["count"] == len(load_index()["entries"])
    assert len(res["matches"]) == 3


# --- suggest_dev_kit -------------------------------------------------------


def test_suggest_by_silicon():
    res = suggest_dev_kit("nRF52840")
    ids = {m["id"] for m in res["matches"]}
    assert "nordic-nrf52840" in ids          # SoC
    assert "ublox-nina-b306" in ids          # module built on the same silicon
    nordic = next(m for m in res["matches"] if m["id"] == "nordic-nrf52840")
    assert any(k["order"] == "PCA10056" for k in nordic["dev_kits"])


def test_suggest_by_module_mpn():
    res = suggest_dev_kit("ESP32-C6-WROOM-1")
    assert {m["id"] for m in res["matches"]} == {"espressif-esp32c6"}
    assert "ESP32-C6-DevKitC-1" in res["matches"][0]["orderable_mpns"]


def test_suggest_unknown_is_empty_ok():
    res = suggest_dev_kit("totally-not-a-radio")
    assert res["ok"] and res["count"] == 0
