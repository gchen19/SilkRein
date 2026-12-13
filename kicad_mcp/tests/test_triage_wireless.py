"""Digital/wireless parametric part-classes + memory/dBm/bps parsing (SR-331).

Adds mcu / wireless_soc / wifi_module / cellular_module to
``CLASS_ATTRIBUTE_MAPS`` so a query like "BLE SoC with >=256KB flash" is
scoreable. The DigiKey ``ParameterText`` names are the well-known stable ones
but UNVERIFIED against a live payload for this slice — a wrong name lands the
constraint *marginal* (missing field), never a silent pass.
"""
from __future__ import annotations

import pytest

from kicad_mcp.footprints.triage import (
    CLASS_ATTRIBUTE_MAPS,
    Quantity,
    extract_fields,
    parse_memory_kb,
    parse_quantity,
    triage_parts,
)


# --- memory_kb parser ------------------------------------------------------


@pytest.mark.parametrize("text,kb", [
    ("256KB", 256), ("1MB", 1024), ("32KB", 32), ("512B", 0.5),
    ("2GB", 2 * 1024 * 1024),
    ("256K x 8", 256), ("16K x 16", 32), ("512K x 16", 1024),
    ("2M x 8", 2048),
    ("256KB (256K x 8)", 256), ("1MB (512K x 16)", 1024),
    (262144, 262144),           # bare number → dimensionless KB
])
def test_parse_memory_kb(text, kb):
    q = parse_memory_kb(text)
    assert q is not None and q.unit == ""
    assert q.value == pytest.approx(kb)


@pytest.mark.parametrize("bad", ["", "n/a", "ARM Cortex-M4", None, True])
def test_parse_memory_kb_unparseable(bad):
    assert parse_memory_kb(bad) is None


# --- dBm / bps units -------------------------------------------------------


def test_dbm_unit():
    assert parse_quantity("8dBm") == Quantity(8.0, "dBm")
    assert parse_quantity("-95dBm") == Quantity(-95.0, "dBm")


def test_bps_unit():
    assert parse_quantity("2Mbps").unit == "bps"
    assert parse_quantity("2Mbps").value == pytest.approx(2e6)
    assert parse_quantity("250kbps").value == pytest.approx(250e3)


def test_new_units_do_not_disturb_existing():
    # sanity: the added aliases don't hijack existing values
    assert parse_quantity("3.3V") == Quantity(pytest.approx(3.3), "V")
    assert parse_quantity("64MHz").value == pytest.approx(64e6)


# --- classes present + structural contract ---------------------------------


def test_wireless_classes_registered():
    added = {"mcu", "wireless_soc", "wifi_module", "cellular_module"}
    assert added <= set(CLASS_ATTRIBUTE_MAPS)
    for name in added:
        cmap = CLASS_ATTRIBUTE_MAPS[name]
        fields = [s.field for s in cmap["fields"]]
        assert "package" in fields, name
        assert len(fields) == len(set(fields)), f"dup fields in {name}"
        assert cmap["search_keywords"] and cmap["display"], name


# --- extract_fields on a synthetic DigiKey-shaped candidate ----------------


def _nrf52840_candidate():
    return {
        "mpn": "NRF52840-QIAA",
        "manufacturer": "Nordic Semiconductor",
        "quantity_available": 5000,
        "product_status": "Active",
        "parameters": {
            "Core Processor": "ARM® Cortex®-M4",
            "Speed": "64MHz",
            "Program Memory Size": "1MB (1024K x 8)",
            "RAM Size": "256K x 8",
            "Protocol": "Bluetooth 5, 802.15.4, Thread, Zigbee",
            "Frequency": "2.4GHz",
            "Power - Output": "8dBm",
            "Sensitivity": "-95dBm",
            "Data Rate": "2Mbps",
            "Connectivity": "I²C, SPI, UART/USART, USB",
            "Voltage - Supply (Vcc/Vdd)": "1.7V ~ 3.6V",
            "Supplier Device Package": "73-VFQFN Exposed Pad",
        },
    }


def test_extract_fields_wireless_soc():
    f = extract_fields("wireless_soc", _nrf52840_candidate())
    assert f["flash_kb"].value == pytest.approx(1024)
    assert f["ram_kb"].value == pytest.approx(256)
    assert f["speed_hz"].value == pytest.approx(64e6)
    assert f["tx_power_dbm"] == Quantity(8.0, "dBm")
    assert f["rx_sensitivity_dbm"].value == pytest.approx(-95)
    assert f["data_rate_bps"].value == pytest.approx(2e6)
    assert f["frequency_hz"].value == pytest.approx(2.4e9)
    assert "802.15.4" in f["protocol"]
    # I²C normalized to I2C by the interface parser
    assert "I2C" in f["connectivity"]


# --- triage_parts end-to-end (offline candidate list) ----------------------


def test_triage_wireless_soc_partitions_on_flash_and_protocol():
    spec = {
        "part_class": "wireless_soc",
        "constraints": [
            {"field": "flash_kb", "op": ">=", "value": 256},
            {"field": "protocol", "op": "enum", "value": ["Bluetooth", "802.15.4"]},
        ],
    }
    good = _nrf52840_candidate()
    too_small = {
        "mpn": "SMALLFLASH-1", "quantity_available": 100,
        "product_status": "Active",
        "parameters": {
            "Program Memory Size": "128KB",
            "Protocol": "Bluetooth 5",
            "Supplier Device Package": "QFN-32",
        },
    }
    res = triage_parts(spec, candidates=[good, too_small])
    assert res["ok"], res
    meets = {e["candidate"]["mpn"] for e in res["meets"]}
    fails = {e["candidate"]["mpn"] for e in res["fails"]}
    assert "NRF52840-QIAA" in meets
    assert "SMALLFLASH-1" in fails       # 128KB < 256KB
    assert res["best"]["mpn"] == "NRF52840-QIAA"


def test_triage_mcu_flash_marginal_when_field_absent():
    # A candidate with no Program Memory Size → the flash constraint is
    # marginal (missing field), never a silent pass.
    spec = {"part_class": "mcu",
            "constraints": [{"field": "flash_kb", "op": ">=", "value": 512}]}
    cand = {"mpn": "NOPARAMS", "product_status": "Active",
            "parameters": {"Supplier Device Package": "QFN-48"}}
    res = triage_parts(spec, candidates=[cand])
    assert res["ok"]
    assert res["counts"]["marginal"] == 1
    assert res["counts"]["meets"] == 0
