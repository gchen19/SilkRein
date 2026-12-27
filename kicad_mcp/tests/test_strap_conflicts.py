"""SR-384 strap-conflict lint (algorithm F) — the cross-motif check a symbol
library cannot make: LED / heavy-cap / floating-button / IC loads on MCU
boot-strap nets, resolved through the SR-385 pin-name role table plus the
value-gated vendor table (ESP32 GPIO straps).

Measured baselines pinned here: kit (the strap-rich held-out board) must
stay at ZERO warnings — its JP101 triple jumper and MCU_PORT201 test port
are deliberate mode-select strapping, reported only as suppressed.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.analysis.checks import check_strap_conflicts
from kicad_mcp.analysis.graph import NetGraph

_DATA = Path(__file__).parent / "datasets"


# ---------------------------------------------------------------------------
# toy-graph builder (describe-shaped, pinfunction explicit)
# ---------------------------------------------------------------------------

def _graph(components: list[dict], nets: dict[str, list[tuple]]) -> NetGraph:
    """``nets`` maps name -> [(ref, pin, pinfunction), ...]."""
    describe = {
        "components": components,
        "nets": [
            {"code": str(i), "name": name,
             "nodes": [{"ref": r, "pin": p, "pinfunction": pf,
                        "pintype": None}
                       for r, p, pf in nodes]}
            for i, (name, nodes) in enumerate(nets.items())
        ],
    }
    return NetGraph.from_describe(describe)


def _mcu(ref="U1", value="STM32F103", lib_id="MCU_ST:STM32F103"):
    return {"ref": ref, "value": value, "lib_id": lib_id}


def _dev(ref, part, value=""):
    return {"ref": ref, "value": value, "lib_id": f"Device:{part}"}


#: An MCU with BOOT0 on pin 2 plus enough pins to classify as an IC.
def _base_nets(strap_nodes):
    return {
        "+3V3": [("U1", "1", "VDD")],
        "GND": [("U1", "3", "GND")],
        "BOOT0": [("U1", "2", "BOOT0")] + strap_nodes,
    }


# ---------------------------------------------------------------------------
# the four warnings
# ---------------------------------------------------------------------------

def test_led_chain_on_strap_warns():
    """The ESP32-GPIO2 class, in role-table clothing: pulldown keeps the
    strap defined, but the LED chain through its series R still loads it."""
    g = _graph(
        [_mcu(), _dev("R1", "R", "10k"), _dev("R2", "R", "1k"),
         _dev("D1", "LED", "LED")],
        {**_base_nets([("R1", "1", None), ("R2", "1", None)]),
         "GND2": [("R1", "2", None)],
         "MID": [("R2", "2", None), ("D1", "1", None)],
         "GND3": [("D1", "2", None)]},
    )
    # GND2/GND3 spellings keep the pull/LED rails distinct nets; the pull
    # (R1 -> GND2) must NOT mask the chain (R2 -> MID -> D1).
    r = check_strap_conflicts(g)
    kinds = [v["kind"] for v in r["violations"]]
    assert kinds == ["strap_led_load"]
    assert r["violations"][0]["member"] == "D1"


def test_led_direct_on_strap_warns():
    g = _graph(
        [_mcu(), _dev("D1", "LED", "LED")],
        {**_base_nets([("D1", "1", None)]),
         "GND2": [("D1", "2", None)]},
    )
    r = check_strap_conflicts(g)
    assert [v["kind"] for v in r["violations"]] == ["strap_led_load"]


def test_heavy_cap_flags_1uF_allows_100nF():
    def with_cap(value):
        g = _graph(
            [_mcu(), _dev("R1", "R", "10k"), _dev("C1", "C", value)],
            {**_base_nets([("R1", "1", None), ("C1", "1", None)]),
             "GND2": [("R1", "2", None), ("C1", "2", None)]},
        )
        return check_strap_conflicts(g)

    assert [v["kind"] for v in with_cap("1uF")["violations"]] \
        == ["strap_heavy_cap"]
    assert with_cap("100nF")["violations"] == []
    # SR-2615: a value drawn without its unit letter is the same capacitor. It
    # was read by a unit-requiring parser and silently passed.
    assert [v["kind"] for v in with_cap("1u")["violations"]] \
        == ["strap_heavy_cap"]
    assert [v["kind"] for v in with_cap("4u7")["violations"]] \
        == ["strap_heavy_cap"]
    assert with_cap("100n")["violations"] == []
    # Unparseable value: no guess, no warning (precision over recall).
    assert with_cap("DNP")["violations"] == []


def test_floating_button_warns_only_without_pull():
    def with_parts(parts, strap_nodes, extra):
        g = _graph([_mcu()] + parts,
                   {**_base_nets(strap_nodes), **extra})
        return check_strap_conflicts(g)

    floating = with_parts(
        [{"ref": "SW1", "value": "", "lib_id": "Switch:SW_Push"}],
        [("SW1", "1", None)], {"GND2": [("SW1", "2", None)]})
    assert [v["kind"] for v in floating["violations"]] \
        == ["strap_floating_button"]

    pulled = with_parts(
        [{"ref": "SW1", "value": "", "lib_id": "Switch:SW_Push"},
         _dev("R1", "R", "10k")],
        [("SW1", "1", None), ("R1", "1", None)],
        {"+3V3B": [("SW1", "2", None)], "GND2": [("R1", "2", None)]})
    assert pulled["violations"] == []      # boots from flash until the button is held


def test_ic_load_warns_and_qspi_dual_role_suppresses():
    peripheral = {"ref": "U2", "value": "SENSOR", "lib_id": "Sensor:XYZ"}
    nets = {
        "+3V3": [("U1", "1", "VDD"), ("U2", "5", "VCC")],
        "GND": [("U1", "3", "GND"), ("U2", "6", "GND")],
        "BOOT0": [("U1", "2", "BOOT0"), ("U2", "4", "DATA")],
    }
    r = check_strap_conflicts(_graph([_mcu(), peripheral], nets))
    assert [v["kind"] for v in r["violations"]] == ["strap_ic_load"]
    assert r["violations"][0]["member"] == "U2"

    # Same shape, but the strap pin is the RP2040 dual-role chip select:
    # the shared node belongs to qspi_flash (SR-394) — suppressed, not a warning.
    nets["BOOT0"] = [("U1", "2", "QSPI_SS/BOOTSEL"), ("U2", "4", "~{CS}")]
    r = check_strap_conflicts(_graph([_mcu(), peripheral], nets))
    assert r["violations"] == []
    assert [s["kind"] for s in r["suppressed"]] == ["strap_ic_load"]
    assert "qspi_flash" in r["suppressed"][0]["suppressed_by"]


# ---------------------------------------------------------------------------
# strap-pin resolution
# ---------------------------------------------------------------------------

def test_esp32_gpio_straps_are_value_gated():
    """GPIO2 is a strap ONLY on an ESP32 — the SR-385 table deliberately omits
    generic GPIO names, so the vendor arm gates on the component value."""
    def board(value):
        g = _graph(
            [_mcu(value=value, lib_id="RF_Module:ESP32-WROOM-32"),
             _dev("D1", "LED", "LED")],
            {"+3V3": [("U1", "1", "VDD")], "GND": [("U1", "3", "GND")],
             "STAT": [("U1", "2", "IO2"), ("D1", "1", None)],
             "GND2": [("D1", "2", None)]},
        )
        return check_strap_conflicts(g)

    assert [v["kind"] for v in board("ESP32-WROOM-32")["violations"]] \
        == ["strap_led_load"]
    assert board("STM32F103")["straps"] == []      # not a strap pin at all


# --- SR-3221: stock ESP32-S3-WROOM-1 (pad-suffixed names, S3 strap table) ---

_S3_VALUE = "ESP32-S3-WROOM-1"
_S3_LIB = "RF_Module:ESP32-S3-WROOM-1"


def _s3_board(extra_nets: dict, value: str = _S3_VALUE) -> NetGraph:
    """The stock WROOM-1 netlist shape: every pinfunction arrives as
    ``<name>_<pad>`` (``IO0_27``), as the soc_bringup_straps panel saw."""
    return _graph(
        [_mcu(value=value, lib_id=_S3_LIB),
         _dev("R1", "R", "10k"), _dev("SW1", "SW_Push", "BOOT"),
         _dev("D1", "LED", "LED"), _dev("R9", "R", "1k")],
        {"+3V3": [("U1", "2", "3V3_2"), ("R1", "1", None)],
         "GND": [("U1", "1", "GND_1"), ("SW1", "2", None)],
         "BOOT": [("U1", "27", "IO0_27"), ("R1", "2", None),
                  ("SW1", "1", None)],
         **extra_nets},
    )


def test_stock_esp32s3_wroom1_pad_suffixed_straps_are_found():
    g = _s3_board({"IO3N": [("U1", "15", "IO3_15")],
                   "IO45N": [("U1", "26", "IO45_26")],
                   "IO46N": [("U1", "16", "IO46_16")]})
    r = check_strap_conflicts(g)
    assert sorted(s["pin"] for s in r["straps"]) == ["15", "16", "26", "27"]
    boot = next(s for s in r["straps"] if s["pin"] == "27")
    assert boot["pinfunction"] == "IO0_27"        # reported as the netlist has it
    assert r["violations"] == []                  # pulled-up button: clean


def test_esp32s3_led_on_io46_warns_led_on_io2_does_not():
    """GPIO46 is an S3 strap; GPIO2/GPIO12 are straps only on the classic
    ESP32, so the generic ESP32 row must NOT apply to an S3."""
    led = {"MID": [("R9", "2", None), ("D1", "1", None)],
           "GND2": [("D1", "2", None)]}
    on46 = check_strap_conflicts(_s3_board(
        {"STAT": [("U1", "16", "IO46_16"), ("R9", "1", None)], **led}))
    assert [v["kind"] for v in on46["violations"]] == ["strap_led_load"]
    for pin, name in (("38", "IO2_38"), ("20", "IO12_20")):
        r = check_strap_conflicts(_s3_board(
            {"STAT": [("U1", pin, name), ("R9", "1", None)], **led}))
        assert r["violations"] == [], name
        assert pin not in {s["pin"] for s in r["straps"]}, name


def test_pad_suffix_stripped_only_when_it_is_this_pads_number():
    """A pin genuinely NAMED ``IO0_27`` on another pad, and ``IO02``, stay
    non-straps — the stripping must not manufacture matches."""
    def strap_pins(name, pad, value="ESP32-WROOM-32"):
        g = _graph([_mcu(value=value, lib_id="RF_Module:ESP32-WROOM-32")],
                   {"+3V3": [("U1", "1", "VDD")], "GND": [("U1", "3", "GND")],
                    "N": [("U1", pad, name)]})
        return [s["pin"] for s in check_strap_conflicts(g)["straps"]]

    assert strap_pins("IO0_27", "27") == ["27"]
    assert strap_pins("IO12_14", "14") == ["14"]   # classic ESP32 + suffix
    assert strap_pins("IO0_27", "5") == []         # suffix is not its pad
    assert strap_pins("IO02", "2") == []
    assert strap_pins("IO0_27", "27", value="STM32F103") == []   # not gated


def test_role_table_strap_also_survives_pad_suffix():
    g = _graph([_mcu()],
               {"+3V3": [("U1", "1", "VDD_1")],
                "GND": [("U1", "60", "BOOT0_60"), ("U1", "3", "GND_3")]})
    assert [s["pin"] for s in check_strap_conflicts(g)["straps"]] == ["60"]


def test_strap_table_most_specific_gate_wins():
    from kicad_mcp.analysis.checks import _PART_STRAP_PINFUNCS, _strap_tables_for
    gates = lambda blob: sorted(p for p, _ in _strap_tables_for(  # noqa: E731
        blob, _PART_STRAP_PINFUNCS))
    assert gates("ESP32-WROOM-32 RF MODULE") == ["ESP32"]
    assert gates("ESP32-S3-WROOM-1 RF MODULE, ESP32-S3 SOC") == ["ESP32-S3"]
    assert gates("ESP32S3 MODULE") == ["ESP32S3"]
    assert gates("STM32F103") == []


def test_dont_fire_without_pin_names():
    g = _graph(
        [_mcu(), _dev("D1", "LED", "LED")],
        {"+3V3": [("U1", "1", None)], "GND": [("U1", "3", None)],
         "N1": [("U1", "2", None), ("D1", "1", None)],
         "GND2": [("D1", "2", None)]},
    )
    r = check_strap_conflicts(g)
    assert r == {"violation_count": 0, "suppressed_count": 0,
                 "violations": [], "suppressed": [], "undecided_count": 0, "straps": []}


def test_hard_strap_to_rail_is_inventory_only():
    g = _graph([_mcu()],
               {"+3V3": [("U1", "1", "VDD")],
                "GND": [("U1", "2", "BOOT0"), ("U1", "3", "GND")]})
    r = check_strap_conflicts(g)
    assert r["violations"] == [] and r["suppressed"] == []
    (s,) = r["straps"]
    assert "hard-strapped" in s["note"]


def test_select_hardware_is_suppressed_not_warned():
    g = _graph(
        [_mcu(), _dev("R1", "R", "10k"),
         {"ref": "JP1", "value": "", "lib_id": "Jumper:Jumper_3_Bridged12"}],
        {**_base_nets([("R1", "1", None), ("JP1", "2", None)]),
         "GND2": [("R1", "2", None)],
         "+3V3B": [("JP1", "1", None)], "SEL": [("JP1", "3", None)]},
    )
    r = check_strap_conflicts(g)
    assert r["violations"] == []
    assert [s["suppressed_by"][:11] for s in r["suppressed"]] \
        == ["mode-select"]


# ---------------------------------------------------------------------------
# measured baselines on real specs (spec -> NetGraph.from_circuit)
# ---------------------------------------------------------------------------

def _graph_for_spec(spec: dict) -> NetGraph:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd._util import _catalog_for

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    return NetGraph.from_circuit(circuit, catalog)


def test_kit_zero_warnings_four_select_suppressions():
    """kit is the strap-rich known-good board: TEST/RCON/JTAG_EN/CLKMOD0/1.
    Its jumper + test-port loads are deliberate — the lint must stay quiet."""
    sp = _DATA / "held_out" / "kit" / "spec.json"
    r = check_strap_conflicts(_graph_for_spec(json.loads(sp.read_text())))
    assert r["violation_count"] == 0
    assert r["suppressed_count"] == 4
    assert len(r["straps"]) == 5


@pytest.mark.parametrize("fx", ["boot_strap_pullup", "boot_strap_pulldown",
                                "boot_strap_button"])
def test_boot_strap_fixtures_stay_clean(fx):
    sp = _DATA / "hand_authored_references" / fx / "spec.json"
    r = check_strap_conflicts(_graph_for_spec(json.loads(sp.read_text())))
    assert r["violation_count"] == 0 and r["suppressed_count"] == 0
    assert len(r["straps"]) == 1


def test_qspi_bootsel_fixture_dual_role_form():
    """The RP2040 form end-to-end on the real SR-394 fixture: rename the CS pin
    to its dual-role spelling and the flash's load is suppressed as the
    qspi_flash-owned shared node — zero warnings."""
    sp = (_DATA / "hand_authored_references" / "qspi_flash_bootsel"
          / "spec.json")
    spec = copy.deepcopy(json.loads(sp.read_text()))
    spec["_lib_symbols"]["MCUQ_SYM:MCUQ"] = \
        spec["_lib_symbols"]["MCUQ_SYM:MCUQ"].replace(
            '"QSPI_SS"', '"QSPI_SS/BOOTSEL"')
    r = check_strap_conflicts(_graph_for_spec(spec))
    assert r["violation_count"] == 0
    assert any("qspi_flash" in s["suppressed_by"] for s in r["suppressed"])
