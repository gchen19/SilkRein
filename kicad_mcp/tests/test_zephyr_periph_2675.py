"""SR-2675 — Zephyr skeleton follow-ups to SR-2639.

* nRF PWM: the instance and channel come from the net (``PWM0_OUT1``) or
  stay firmware's choice (``LED_PWM``); a channel past OUT3, an instance the
  SoC lacks and two pins on one channel are reported, never written.
* nRF SAADC: an analog net on a fixed ``AINn`` pin writes ``channel@n``
  with ``zephyr,input-positive = <NRF_SAADC_AINn>``; on any other pin it is
  a ``check_pinmux`` violation.
* STM32: a net naming only the KIND (``MOTOR_PWM``, ``VBAT_SENSE``,
  ``CAN_TX``) takes the instance from the pin's one function of that kind.
* STM32F1: the instance-less ``CAN_RX`` is read from the workspace's pinctrl
  file and the SoC's one bxCAN node.
* edtlib: every enabled node is held against its binding's required
  properties (read from the workspace's YAML); ``placeholders=True`` writes
  compiling stand-ins, the default writes ``REQUIRED`` comments.

The miniature workspaces are built in ``tmp_path``. The ``west build``
tests at the bottom run only with ``KICAD_MCP_ZEPHYR_BASE`` pointing at a
real workspace (and ``west`` + a Zephyr SDK available).
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.firmware import pin_functions as PF
from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import pinmux as MX
from kicad_mcp.firmware import pinmux_kind as PK
from kicad_mcp.firmware import zephyr as Z
from kicad_mcp.firmware import zephyr_bindings as ZBND
from kicad_mcp.firmware import zephyr_dts_read as DR
from kicad_mcp.firmware import zephyr_vendor as ZV
from tests.test_zephyr_periph_2639 import _PINS, _derived, _sk, _todo
from tests.test_zephyr_periph_2639 import _table as _l451_table
from tests.test_zephyr_skeleton_2597 import (
    _BRIDGE,
    NRF,
    REPO,
    STM,
    _mini_zephyr,
    _netlist,
    _skeleton,
    needs_cli,
)


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)
    monkeypatch.delenv("ZEPHYR_MODULES", raising=False)


# --------------------------------------------------------------------------
# a miniature workspace with real-shaped SoC nodes and bindings
# --------------------------------------------------------------------------

_NRF_DTSI = """\
#include <mem.h>
#include <nordic/nrf52832.dtsi>
"""
_NRF52832 = """\
/ {
	soc {
		uart0: uart@40002000 {
			compatible = "nordic,nrf-uarte";
			reg = <0x40002000 0x1000>;
			interrupts = <2 1>;
			status = "disabled";
		};
		adc: adc@40007000 {
			compatible = "nordic,nrf-saadc";
			reg = <0x40007000 0x1000>;
			interrupts = <7 1>;
			status = "disabled";
			#io-channel-cells = <1>;
		};
		pwm0: pwm@4001c000 { compatible = "nordic,nrf-pwm"; reg = <0x4001c000 0x1000>;
			status = "disabled"; #pwm-cells = <3>; };
		pwm1: pwm@40021000 { compatible = "nordic,nrf-pwm"; reg = <0x40021000 0x1000>;
			status = "disabled"; #pwm-cells = <3>; };
		pwm2: pwm@40022000 { compatible = "nordic,nrf-pwm"; reg = <0x40022000 0x1000>;
			status = "disabled"; #pwm-cells = <3>; };
	};
};
&uart0 { /delete-property/ interrupts; interrupts = <2 1>; };
"""
_F103 = """\
#include <st/f1/stm32f1.dtsi>
/ { soc { can1: can@40006400 { compatible = "st,stm32-bxcan"; reg = <0x40006400 0x400>;
	status = "disabled"; }; }; };
"""
_F1 = """\
/ {
	soc {
		rcc: rcc@40021000 { compatible = "st,stm32-rcc"; reg = <0x40021000 0x400>;
			#clock-cells = <2>; };
	};
	clocks { clk_hsi: clk-hsi { compatible = "fixed-clock"; #clock-cells = <0>;
		clock-frequency = <DT_FREQ_M(8)>; status = "disabled"; }; };
};
"""
_BINDINGS = {
    "base.yaml": "properties:\n  compatible:\n    required: true\n  reg:\n    type: array\n"
                 "  status:\n    type: string\n  interrupts:\n    type: array\n",
    "pinctrl-device.yaml": "properties:\n  pinctrl-0:\n    type: phandles\n"
                           "  pinctrl-names:\n    type: string-array\n",
    "uart-controller.yaml": "include: base.yaml\nproperties:\n  current-speed:\n    type: int\n"
                            "  hw-flow-control:\n    type: boolean\n",
    "serial/nordic,nrf-uarte.yaml": (
        'description: x\ncompatible: "nordic,nrf-uarte"\n'
        "include: [uart-controller.yaml, pinctrl-device.yaml]\n"
        "properties:\n  reg:\n    required: true\n  current-speed:\n    required: true\n"
        "  pinctrl-0:\n    required: true\n"),
    "adc-controller.yaml": (
        "include: base.yaml\nproperties:\n  '#io-channel-cells':\n    type: int\n"
        "    required: true\nchild-binding:\n  properties:\n    reg:\n      type: array\n"
        "      required: true\n    zephyr,gain:\n      type: string\n      required: true\n"
        "    zephyr,reference:\n      type: string\n      required: true\n"
        "    zephyr,acquisition-time:\n      type: int\n      required: true\n"
        "    zephyr,input-positive:\n      type: int\n"),
    "adc/nordic,nrf-saadc.yaml": ('description: x\ncompatible: "nordic,nrf-saadc"\n'
                                  'include: ["adc-controller.yaml"]\n'),
    "pwm/nordic,nrf-pwm.yaml": (
        'description: x\ncompatible: "nordic,nrf-pwm"\n'
        "include: [base.yaml, {name: pinctrl-device.yaml, property-allowlist: [pinctrl-0]}]\n"
        "properties:\n  pinctrl-0:\n    required: true\n  pinctrl-names:\n    required: true\n"),
    "can/st,stm32-bxcan.yaml": ('description: x\ncompatible: "st,stm32-bxcan"\n'
                                "include: [base.yaml, pinctrl-device.yaml]\n"
                                "properties:\n  bitrate:\n    type: int\n    default: 125000\n"),
    "clock/st,stm32-rcc.yaml": (
        'description: x\ncompatible: "st,stm32-rcc"\ninclude: base.yaml\nproperties:\n'
        "  clock-frequency:\n    type: int\n    required: true\n"
        "  ahb-prescaler:\n    type: int\n    required: true\n    enum: [1, 2, 4]\n"
        "  apb1-prescaler:\n    type: int\n    required: true\n    enum: [1, 2, 4]\n"
        "  st,weird:\n    type: int\n    required: true\n"),
}


def _ws(tmp_path: Path) -> Path:
    z = _mini_zephyr(tmp_path)
    files = {"dts/arm/nordic/nrf52832_qfaa.dtsi": _NRF_DTSI,
             "dts/arm/nordic/nrf52832.dtsi": _NRF52832,
             "dts/arm/st/f1/stm32f103X8.dtsi": _F103, "dts/arm/st/f1/stm32f1.dtsi": _F1,
             "include/zephyr/dt-bindings/adc/nrf-saadc.h":
                 "".join(f"#define NRF_SAADC_AIN{n} {n}\n" for n in range(8))}
    files |= {f"dts/bindings/{k}": v for k, v in _BINDINGS.items()}
    for rel, text in files.items():
        (z / rel).parent.mkdir(parents=True, exist_ok=True)
        (z / rel).write_text(text)
    f1 = z.parent / "modules/hal/stm32/dts/st/f1/stm32f103c(8-b)tx-pinctrl.dtsi"
    f1.write_text(f1.read_text().rstrip().removesuffix("};") + "".join(
        f"\t/omit-if-no-ref/ {n}: {n} {{\n\t\tpinmux = <0>;\n\t}};\n"
        for n in ("can_rx_pa11", "can_tx_pa12", "can_rx_remap1_pb8")) + "};\n")
    return z


# --------------------------------------------------------------------------
# nRF
# --------------------------------------------------------------------------

_NRF_PINS = [("4", "P0.02/AIN0"), ("7", "P0.05/AIN3"), ("16", "P0.13"), ("17", "P0.14"),
             ("18", "P0.15"), ("19", "P0.16"), ("20", "P0.17"), ("8", "P0.06"),
             ("10", "P0.08")]


def _nrf(nets, tree=None, placeholders=False, extra=None):
    nl = _netlist(nets, pins=[(n, nm, "bidirectional") for n, nm in _NRF_PINS],
                  part="nRF52832-QFxx", lib="MCU_Nordic", value="nRF52832-QFAA", extra=extra)
    pm = PM.build_pin_map(nl, ref="U1")
    mcu = pm["mcus"][0]
    table = PF.nordic_table(mcu)
    sk = Z.zephyr_skeleton(mcu, pm, board="brd", table=table, tree=tree,
                           placeholders=placeholders)
    return sk, MX.check_mcu(mcu, pm, table)


def test_nrf_pwm_takes_instance_and_channel_from_the_net_or_leaves_them_to_firmware():
    sk, check = _nrf({"PWM0_OUT1": ["U1.16", "D1.1"], "LED_PWM": ["U1.17", "D2.1"],
                      "PWM0_CH2": ["U1.18", "D3.1"]})
    got = {d["name"]: (d["peripheral"], d["signal"], d["dts"]) for d in sk["derived"]}
    assert got == {"P0.13": ("pwm0", "out1", "NRF_PSEL(PWM_OUT1, 0, 13)"),
                   "P0.15": ("pwm0", "out2", "NRF_PSEL(PWM_OUT2, 0, 15)")}
    pinctrl = sk["files"]["boards/brd/brd-pinctrl.dtsi"]
    assert ("\tpwm0_default: pwm0_default {\n\t\tgroup1 {\n"
            "\t\t\tpsels = <NRF_PSEL(PWM_OUT1, 0, 13)>,") in pinctrl
    node = sk["dts"][sk["dts"].index("&pwm0 {"):]
    assert node.startswith('&pwm0 {\n\tpinctrl-0 = <&pwm0_default>;\n\tpinctrl-names = "default";')
    assert "PWM_MSEC(<period>)" in node and "nordic,invert" in node
    assert "firmware's choice" in _todo(sk)["P0.14"]["reason"]
    rows = {r["name"]: r for r in check["pins"]}
    assert rows["P0.13"]["resolved"] == "PWM0_OUT1" and rows["P0.14"]["status"] == "ok"
    assert "CONFIG_PWM" in sk["files"]["boards/brd/brd_defconfig"]


@pytest.mark.parametrize(("net", "said"), [
    ("PWM0_OUT4", "4 channels, OUT0-OUT3; the net asks for OUT4"),
    ("PWM3_OUT0", "NRF52832 has no PWM3 (it has PWM0, PWM1, PWM2)")])
def test_nrf_pwm_channel_and_instance_limits_are_violations(net, said):
    sk, check = _nrf({net: ["U1.16", "D1.1"]})
    assert sk["derived"] == [] and "&pwm" not in sk["dts"]
    assert check["violations"][0]["kind"] == "function_unavailable"
    assert said in _todo(sk)["P0.13"]["reason"]


def test_two_pins_on_one_nrf_pwm_channel_are_a_conflict():
    sk, check = _nrf({"PWM1_OUT0": ["U1.16", "D1.1"], "BUZZER_PWM1_OUT0": ["U1.17", "D2.1"]})
    assert sk["derived"] == []
    assert {v["kind"] for v in check["violations"]} == {"signal_conflict"}
    assert "PWM1_OUT0 is claimed by 2 pins" in _todo(sk)["P0.13"]["reason"]


def test_nrf_saadc_channel_on_the_fixed_ain_pin_and_a_violation_elsewhere():
    sk, check = _nrf({"VBAT_AIN": ["U1.4", "R1.1"], "AIN3": ["U1.7", "R2.1"],
                      "BATT_SENSE": ["U1.16", "R3.1"], "VREF_AIN": ["U1.17", "R4.1"]})
    got = {d["name"]: d["dts"] for d in sk["derived"]}
    assert got == {"P0.02/AIN0": "NRF_SAADC_AIN0", "P0.05/AIN3": "NRF_SAADC_AIN3"}
    assert all("fixed on" in d["basis"] for d in sk["derived"])
    node = sk["dts"][sk["dts"].index("&adc {"):]
    assert ("\tchannel@0 {\n\t\treg = <0>;\n\t\tzephyr,input-positive = <NRF_SAADC_AIN0>;"
            in node)
    assert "zephyr,input-positive = <NRF_SAADC_AIN3>;" in node
    assert "zephyr,gain = " not in node                      # firmware's, a TODO
    todo = _todo(sk)
    assert "violation (function_unavailable): pin has no analog input" in todo["P0.14"]["reason"]
    assert "no analog input (AINn) — read as a digital line" in todo["P0.13"]["reason"]
    assert {r["name"]: r["status"] for r in check["pins"]}["P0.13"] == "not_named"
    assert "adc" not in sk["files"]["boards/brd/brd-pinctrl.dtsi"]   # SAADC has no pinctrl


# --------------------------------------------------------------------------
# STM32: kind from net, instance from pin
# --------------------------------------------------------------------------

def test_kind_only_nets_take_the_instance_from_the_pins_one_function():
    sk, check = _sk({"MOTOR_PWM": ["U1.30", "Q1.1"], "VBAT_SENSE": ["U1.10", "R5.1"],
                     "CAN_RX": ["U1.32", "U5.4"], "MCU_CAN_TX": ["U1.33", "U5.1"]})
    got = {d["name"]: (d["function"], d["dts"]) for d in sk["derived"]}
    assert got == {"PA9": ("TIM1_CH2", "&tim1_ch2_pa9"), "PA0": ("ADC1_IN5", "&adc1_in5_pa0"),
                   "PA11": ("CAN1_RX", "&can1_rx_pa11"), "PA12": ("CAN1_TX", "&can1_tx_pa12")}
    for d in sk["derived"]:
        assert "(kind from net); instance from pin:" in d["basis"], d["basis"]
    basis = _derived(sk)["PA9"]["basis"]
    assert "TIM1_CH2 is the only timer channel (TIMn_CHm) PA9 carries" in basis
    assert check["summary"] == {"checked_pins": 4, "ok": 4}
    for node in ("&timers1 {", "&adc1 {", "&can1 {"):
        assert node in sk["dts"]


def test_kind_only_with_two_or_no_candidates_is_a_todo_never_a_guess():
    sk, check = _sk({"LED_PWM": ["U1.18", "D1.1"], "FAN_PWM": ["U1.22", "Q2.1"],
                     "USB_VBUS_SENSE": ["U1.22", "R1.1"]})
    assert sk["derived"] == []
    rows = {r["name"]: r for r in check["pins"]}
    assert rows["PB0"]["candidates"] == ["TIM1_CH2N", "TIM3_CH3"] and "resolved" not in rows["PB0"]
    assert "TIM1_CH2N, TIM3_CH3" in _todo(sk)["PB0"]["reason"]
    sk2, check2 = _sk({"FAN_PWM": ["U1.22", "Q2.1"]})
    assert check2["pins"][0]["status"] == "undetermined"
    assert "PB11 has no timer channel" in _todo(sk2)["PB11"]["reason"]
    sk3, check3 = _sk({"USB_VBUS_SENSE": ["U1.22", "R1.1"]})     # a SENSE line on a digital pin
    assert check3["pins"][0]["status"] == "not_named"
    assert "read as a digital line" in _todo(sk3)["PB11"]["reason"]


def test_a_can_bus_side_net_and_a_pin_that_cannot_are_not_read_as_controller_pins():
    assert PK.read("CAN_H") is None and PK.read("CANL") is None
    assert PK.read("MCU_CAN_TXD")["signal"] == "tx"
    sk, check = _sk({"CAN_TX": ["U1.32", "U5.1"]})          # PA11 is CAN1_RX only
    assert sk["derived"] == [] and check["pins"][0]["status"] == "undetermined"
    assert "no CAN RX/TX function for TX" in _todo(sk)["PA11"]["reason"]


def test_kind_only_two_pins_on_one_timer_channel_conflict():
    sk, check = _sk({"MOTOR_PWM": ["U1.30", "Q1.1"], "LED_TIM1_CH2": ["U1.18", "D1.1"]},
                    override={"18": ["TIM1_CH2"]})
    assert sk["derived"] == []
    assert {v["kind"] for v in check["violations"]} == {"signal_conflict"}


# --------------------------------------------------------------------------
# STM32F1 CAN_RX
# --------------------------------------------------------------------------

def _f1(tree):
    slot = next(iter(PF.symbol_alternates(STM).values()))
    keep = [p for p in slot["pins"] if p["name"] in ("PA11", "PA12", "PB8")]
    table = PF.PinFunctionTable(kind="kicad_symbol_alternates", origin="t", detail="t",
                                entries=keep, by_number=True)
    nl = _netlist({"CAN_RX": ["U1.32", "U5.4"], "CAN_TX": ["U1.33", "U5.1"]},
                  pins=[(p["number"], p["name"], "bidirectional") for p in keep],
                  part="STM32F103C8Tx", lib="MCU_ST_STM32F1", value="STM32F103C8T6")
    return _skeleton(nl, table, tree=tree)


def test_f1_instance_less_can_is_read_from_the_pinctrl_file_and_the_soc(tmp_path):
    sk, check = _f1(ZV.find_tree(_ws(tmp_path)))
    assert {r["resolved"] for r in check["pins"]} == {"CAN_RX", "CAN_TX"}
    got = {d["name"]: (d["peripheral"], d["dts"], d["node_checked"]) for d in sk["derived"]}
    assert got == {"PA11": ("can1", "&can_rx_pa11", True),
                   "PA12": ("can1", "&can_tx_pa12", True)}
    assert "only st,stm32-bxcan node in <st/f1/stm32f103X8.dtsi>" in _derived(sk)["PA11"][
        "node_basis"]
    assert "&can1 {\n\tpinctrl-0 = <&can_rx_pa11 &can_tx_pa12>;" in sk["dts"]


def test_f1_can_without_a_workspace_or_with_two_controllers_stays_a_todo(tmp_path):
    sk, _ = _f1(None)
    assert sk["derived"] == []
    assert "pass zephyr_base" in _todo(sk)["PA11"]["reason"]
    z = _ws(tmp_path)
    f = z / "dts/arm/st/f1/stm32f103X8.dtsi"
    f.write_text(f.read_text() + '/ { soc { can2: can@40006800 { compatible = '
                 '"st,stm32-bxcan"; }; }; };\n')
    sk, _ = _f1(ZV.find_tree(z))
    assert sk["derived"] == []
    assert "2 st,stm32-bxcan controller(s) (can1, can2)" in _todo(sk)["PA11"]["reason"]


# --------------------------------------------------------------------------
# readers
# --------------------------------------------------------------------------

def test_the_dts_reader_follows_includes_and_merges_label_references(tmp_path):
    z = _ws(tmp_path)
    dt = DR.read_tree("nordic/nrf52832_qfaa.dtsi", [z / "dts/arm", z / "include"])
    uart = dt["labels"]["uart0"]
    assert uart.compatible == ["nordic,nrf-uarte"] and uart.status == "disabled"
    assert uart.props["interrupts"] == "<2 1>"
    assert dt["missing"] == [] and len(dt["read"]) == 2      # mem.h is a header: skipped
    over = {"b.dts": '#include <nordic/nrf52832_qfaa.dtsi>\n/* &adc { x; }; */\n'
                     '&adc { status = "okay"; ch: channel@1 { reg = <1>; }; };\n'}
    dt = DR.read_tree("b.dts", [z / "dts/arm"], over)
    adc = dt["labels"]["adc"]
    assert adc.status == "okay" and "x" not in adc.props
    assert adc.children["channel@1"].props == {"reg": "<1>"}
    assert dt["labels"]["ch"].name == "channel@1"


def test_the_binding_reader_merges_includes_filters_and_child_bindings(tmp_path):
    b = _ws(tmp_path) / "dts/bindings"
    uarte = ZBND.requirement(b, ["nordic,nrf-uarte"])
    assert uarte["required"] == ["compatible", "current-speed", "pinctrl-0", "reg"]
    assert uarte["properties"]["current-speed"]["type"] == "int"      # from the include
    pwm = ZBND.requirement(b, ["nordic,nrf-pwm"])
    assert "pinctrl-names" in pwm["required"]
    # the allowlist dropped pinctrl-names' type from the include
    assert pwm["properties"]["pinctrl-names"] == {"required": True}
    saadc = ZBND.requirement(b, ["x,unknown", "nordic,nrf-saadc"])
    assert saadc["child_required"] == ["reg", "zephyr,acquisition-time", "zephyr,gain",
                                       "zephyr,reference"]
    assert ZBND.requirement(b, ["x,unknown"]) is None


# --------------------------------------------------------------------------
# required properties: TODO comments by default, placeholders on request
# --------------------------------------------------------------------------

_NRF_NETS = {"UART0_TX": ["U1.8", "U9.20"], "UART0_RX": ["U1.10", "U9.21"],
             "VBAT_AIN": ["U1.4", "R1.1"], "PWM0_OUT1": ["U1.16", "D1.1"]}


def _rows(sk):
    return {r["node"]: r for r in sk["required"]["nodes"]}


def test_required_properties_are_listed_per_node_and_left_as_todo_by_default(tmp_path):
    sk, _ = _nrf(_NRF_NETS, tree=ZV.find_tree(_ws(tmp_path)), extra={"U9": _BRIDGE})
    rows = _rows(sk)
    assert rows["&uart0"]["missing"] == ["current-speed"]
    assert rows["&uart0"]["set"] == {"compatible": "soc", "pinctrl-0": "board", "reg": "soc"}
    assert rows["&adc/channel@0"]["set"] == {"reg": "board"}
    assert rows["&adc/channel@0"]["todo"] == ["zephyr,acquisition-time", "zephyr,gain",
                                              "zephyr,reference"]
    assert rows["&pwm0"]["missing"] == []
    assert sk["required"]["placeholder"] == 0 and sk["required"]["todo"] == 4
    uart = sk["dts"][sk["dts"].index("&uart0 {"):]
    assert "REQUIRED by nordic,nrf-uarte.yaml, not set: current-speed" in uart[:400]
    assert "\tcurrent-speed = <" not in sk["dts"]


def test_placeholders_write_compiling_stand_ins_marked_todo(tmp_path):
    sk, _ = _nrf(_NRF_NETS, tree=ZV.find_tree(_ws(tmp_path)), placeholders=True,
                 extra={"U9": _BRIDGE})
    dts = sk["dts"]
    assert ("&uart0 {\n\tcurrent-speed = <115200>; /* TODO placeholder: a common baud rate; "
            "the schematic has none */") in dts
    ch = dts[dts.index("\tchannel@0 {"):]
    assert '\t\tzephyr,gain = "ADC_GAIN_1_6"; /* TODO placeholder' in ch
    assert "\t\tzephyr,acquisition-time = <ADC_ACQ_TIME_DEFAULT>;" in ch
    assert "#include <zephyr/dt-bindings/adc/adc.h>" in dts
    assert sk["required"]["todo"] == 0 and sk["required"]["placeholder"] == 4
    assert dts.count("/*") == dts.count("*/")


def test_a_required_property_with_no_stand_in_stays_todo_even_with_placeholders(tmp_path):
    from kicad_mcp.firmware import zephyr_board as ZB
    from kicad_mcp.firmware import zephyr_derive as ZD
    z = _ws(tmp_path)
    sk, _ = _f1(ZV.find_tree(z))
    assert {r["node"] for r in sk["required"]["nodes"]} == {"&rcc", "&can1"}
    assert _rows(sk)["&rcc"]["todo"] == ["ahb-prescaler", "apb1-prescaler",
                                        "clock-frequency", "st,weird"]
    slot = next(iter(PF.symbol_alternates(STM).values()))
    keep = [p for p in slot["pins"] if p["name"] in ("PA11", "PA12")]
    table = PF.PinFunctionTable(kind="kicad_symbol_alternates", origin="t", detail="t",
                                entries=keep, by_number=True)
    nl = _netlist({"CAN_RX": ["U1.32", "U5.4"], "CAN_TX": ["U1.33", "U5.1"]},
                  pins=[(p["number"], p["name"], "bidirectional") for p in keep],
                  part="STM32F103C8Tx", lib="MCU_ST_STM32F1", value="STM32F103C8T6")
    pm = PM.build_pin_map(nl, ref="U1")
    res = ZD.derive(pm["mcus"][0], pm, table, ZV.find_tree(z))
    sk = ZB.board_skeleton(pm["mcus"][0], "brd", res, placeholders=True)
    rcc = _rows(sk)["&rcc"]
    assert rcc["placeholder"]["ahb-prescaler"]["value"] == "<1>"
    assert rcc["placeholder"]["clock-frequency"]["value"] == "<DT_FREQ_M(8)>"   # the SoC's HSI
    assert rcc["todo"] == ["st,weird"]                  # no default, enum or named stand-in
    assert "REQUIRED by st,stm32-rcc.yaml, not set: st,weird" in sk["dts"]
    assert "&clk_hsi {\n\tstatus = \"okay\"; /* TODO placeholder" in sk["dts"]
    assert "\tclocks = <&clk_hsi>;" in sk["dts"]


def test_without_a_workspace_nothing_is_read_and_placeholders_say_why():
    sk, _ = _nrf(_NRF_NETS, placeholders=True, extra={"U9": _BRIDGE})
    assert sk["required"]["checked"] is False
    assert "placeholders=True needs zephyr_base" in sk["required"]["reason"]
    assert "placeholder" not in sk["dts"]


# --------------------------------------------------------------------------
# the MCP seam
# --------------------------------------------------------------------------

@needs_cli
def test_the_registered_tool_takes_placeholders(tmp_path):
    from kicad_mcp import server
    z = _ws(tmp_path / "ws")
    res = asyncio.run(server.mcp._tool_manager.call_tool("export_pin_map", {
        "project_path": str(NRF), "format": "zephyr", "zephyr_base": str(z),
        "placeholders": True, "out_dir": str(tmp_path / "o")}))
    assert res["ok"] is True, res
    (sk,) = res["mcus"]
    assert sk["required"]["checked"] and sk["required"]["placeholder"] >= 1
    dts = (tmp_path / "o" / sk["file"]).read_text()
    assert "current-speed = <115200>; /* TODO placeholder" in dts


# --------------------------------------------------------------------------
# opt-in: west build against a real Zephyr workspace
# --------------------------------------------------------------------------

_REAL = os.environ.get("KICAD_MCP_ZEPHYR_BASE")
_WEST = shutil.which("west") or (
    str(Path(_REAL).parent / ".venv/bin/west") if _REAL else None)
needs_west = pytest.mark.skipif(
    not _REAL or not _WEST or not Path(_WEST).is_file(),
    reason="set KICAD_MCP_ZEPHYR_BASE to a Zephyr workspace with west and an SDK")


def _west_build(tmp_path: Path, sk: dict, extra_conf: tuple[str, ...] = ()) -> None:
    root = tmp_path / "board_root"
    for rel, text in sk["files"].items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    env = {**os.environ, "ZEPHYR_BASE": _REAL}
    done = subprocess.run(
        [_WEST, "build", "-p", "always", "-b", sk["board"], "-d", str(tmp_path / "build"),
         str(Path(_REAL) / "samples/hello_world"), "--", f"-DBOARD_ROOT={root}",
         *[f"-D{c}=y" for c in extra_conf]],
        cwd=_REAL, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
        check=False, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
    assert (tmp_path / "build/zephyr/zephyr.elf").is_file()


@needs_cli
@needs_west
@pytest.mark.parametrize("which", ["solar", "nrf", "f103"])
def test_placeholder_skeleton_builds_hello_world(which, tmp_path):
    """The acceptance bar of SR-2675: the solar_charger and nRF52832 skeletons,
    with placeholders, build ``samples/hello_world`` unmodified — and, since
    SR-2702 read the SoC name from Kconfig.soc, the STM32F103C8 fixture too."""
    if which == "f103":
        proj = STM
    elif which == "solar":
        proj = tmp_path / "solar_charger"
        shutil.copytree(REPO / "solar_charger", proj, ignore=shutil.ignore_patterns(
            "*.zip", "Gerber*", "*.pdf", "Components", "*.kicad_pcb"))
    else:
        proj = NRF
    res = PM.export_pin_map(proj, format="zephyr", zephyr_base=_REAL, placeholders=True)
    (sk,) = res["mcus"]
    assert sk["required"]["todo"] == 0, sk["required"]
    _west_build(tmp_path, sk)


@needs_west
@pytest.mark.parametrize("which", ["stm32_kind", "nrf_pwm_saadc"])
def test_placeholder_pwm_adc_can_boards_build_with_their_drivers(which, tmp_path):
    tree = ZV.find_tree(_REAL)
    if which == "stm32_kind":
        nl = _netlist({"MOTOR_PWM": ["U1.30", "Q1.1"], "VBAT_SENSE": ["U1.10", "R5.1"],
                       "CAN_RX": ["U1.32", "U5.4"], "MCU_CAN_TX": ["U1.33", "U5.1"]},
                      pins=_PINS)
        pm = PM.build_pin_map(nl, ref="U1")
        sk = Z.zephyr_skeleton(pm["mcus"][0], pm, board="stm_kind", table=_l451_table(),
                               tree=tree, placeholders=True)
        assert {d["kind"] for d in sk["derived"]} == {"pwm", "adc", "can"}
    else:
        sk, _ = _nrf(_NRF_NETS, tree=tree, placeholders=True, extra={"U9": _BRIDGE})
        sk["board"] = "brd"
        assert {d.get("kind") for d in sk["derived"]} == {None, "pwm", "adc"}
    assert sk["required"]["todo"] == 0, sk["required"]
    _west_build(tmp_path, sk, ("CONFIG_PWM", "CONFIG_ADC", "CONFIG_CAN"))
