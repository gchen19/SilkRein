"""SR-2703 — STM32F1: one AFIO remap per peripheral, so its pins must agree.

A pad's pinctrl nodes on an F1 come in remap variants
(``tim2_ch1_pwm_out_pa0`` / ``tim2_ch1_remap2_pwm_out_pa0``). The skeleton
intersects the variants over every pin of the peripheral: one common variant
derives every pin with it, none is the named violation ``f1_remap_conflict``,
several stay a TODO naming them. The miniature workspace carries hal_stm32's
real TIM2 / I2C1 / CAN remap table for the F103:

=========  ==========  ==========  ==========  ==========
TIM2       plain       remap1      remap2      remap3
=========  ==========  ==========  ==========  ==========
CH1        PA0         PA15        PA0         PA15
CH2        PA1         PB3         PA1         PB3
CH3        PA2         PA2         PB10        PB10
=========  ==========  ==========  ==========  ==========
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.firmware import pin_functions as PF
from kicad_mcp.firmware import zephyr_f1_remap as R
from kicad_mcp.firmware import zephyr_vendor as ZV
from tests.test_zephyr_skeleton_2597 import STM, _mini_zephyr, _netlist, _skeleton


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)
    monkeypatch.delenv("ZEPHYR_MODULES", raising=False)


_NODES = (
    "tim2_ch1_pwm_out_pa0", "tim2_ch1_remap2_pwm_out_pa0",
    "tim2_ch1_remap1_pwm_out_pa15", "tim2_ch1_remap3_pwm_out_pa15",
    "tim2_ch2_pwm_out_pa1", "tim2_ch2_remap2_pwm_out_pa1",
    "tim2_ch2_remap1_pwm_out_pb3", "tim2_ch2_remap3_pwm_out_pb3",
    "tim2_ch3_pwm_out_pa2", "tim2_ch3_remap1_pwm_out_pa2",
    "tim2_ch3_remap2_pwm_out_pb10", "tim2_ch3_remap3_pwm_out_pb10",
    "i2c1_sda_pb7", "i2c1_sda_remap1_pb9",
    "can_rx_pa11", "can_tx_pa12", "can_rx_remap1_pb8", "can_tx_remap1_pb9",
)
_F103_SOC = """\
/ { soc { can1: can@40006400 { compatible = "st,stm32-bxcan"; reg = <0x40006400 0x400>;
	status = "disabled"; }; }; };
"""


def _tree(tmp_path: Path):
    z = _mini_zephyr(tmp_path)        # already has i2c1_scl_pb6 + i2c1_scl_remap1_pb8
    (z / "dts/arm/st/f1/stm32f103X8.dtsi").write_text(_F103_SOC)
    f1 = z.parent / "modules/hal/stm32/dts/st/f1/stm32f103c(8-b)tx-pinctrl.dtsi"
    f1.write_text(f1.read_text().rstrip().removesuffix("};") + "".join(
        f"\t/omit-if-no-ref/ {n}: {n} {{\n\t\tpinmux = <0>;\n\t}};\n" for n in _NODES)
        + "};\n")
    return ZV.find_tree(z)


def _f1(nets, tree):
    slot = next(iter(PF.symbol_alternates(STM).values()))
    used = {n.split(".")[1] for nodes in nets.values() for n in nodes if n.startswith("U1.")}
    keep = [p for p in slot["pins"] if p["number"] in used]
    table = PF.PinFunctionTable(kind="kicad_symbol_alternates", origin="t", detail="t",
                                entries=keep, by_number=True)
    nl = _netlist(nets, pins=[(p["number"], p["name"], "bidirectional") for p in keep],
                  part="STM32F103C8Tx", lib="MCU_ST_STM32F1", value="STM32F103C8T6")
    return _skeleton(nl, table, tree=tree)


def _dts(sk):
    return {d["name"]: d["dts"] for d in sk["derived"]}


def _todo(sk):
    return {t["name"]: t for t in sk["todo"]}


def test_one_common_remap_derives_every_pin_of_the_timer_with_it(tmp_path):
    # PA15 has remap1/remap3, PA2 plain/remap1: only remap1 fits both
    sk, check = _f1({"TIM2_CH1": ["U1.38", "Q1.1"], "TIM2_CH3": ["U1.12", "Q2.1"]},
                    _tree(tmp_path))
    assert {r["status"] for r in check["pins"]} == {"ok"}
    assert _dts(sk) == {"PA15": "&tim2_ch1_remap1_pwm_out_pa15",
                        "PA2": "&tim2_ch3_remap1_pwm_out_pa2"}
    basis = {d["name"]: d["node_basis"] for d in sk["derived"]}["PA2"]
    assert "TIM2's AFIO remap is per peripheral: remap1 is the only variant" in basis
    assert sk["todo"] == []


def test_pins_needing_different_remaps_are_a_named_violation(tmp_path):
    # PA0: plain/remap2; PB3: remap1/remap3 — nothing in common
    sk, _ = _f1({"TIM2_CH1": ["U1.10", "Q1.1"], "TIM2_CH2": ["U1.39", "Q2.1"]},
                _tree(tmp_path))
    assert sk["derived"] == []
    todo = _todo(sk)
    for pad in ("PA0", "PB3"):
        assert todo[pad]["violation"] == R.VIOLATION == "f1_remap_conflict"
        reason = todo[pad]["reason"]
        assert "AFIO remap violation (f1_remap_conflict): TIM2" in reason
        assert "PA0 (TIM2_CH1): plain, remap2" in reason
        assert "PB3 (TIM2_CH2): remap1, remap3" in reason


def test_several_common_remaps_stay_a_todo_naming_them(tmp_path):
    # PA0 and PA1 both have plain and remap2: firmware's choice
    sk, _ = _f1({"TIM2_CH1": ["U1.10", "Q1.1"], "TIM2_CH2": ["U1.11", "Q2.1"]},
                _tree(tmp_path))
    assert sk["derived"] == []
    todo = _todo(sk)
    assert "violation" not in todo["PA0"]
    reason = todo["PA0"]["reason"]
    assert "tim2_ch1_pwm_out_pa0, tim2_ch1_remap2_pwm_out_pa0" in reason
    assert "plain, remap2 each fit all of them" in reason


def test_i2c_pins_on_different_remaps_are_a_violation_not_two_nodes(tmp_path):
    # before SR-2703 each pad's single node was written: SCL remapped, SDA not
    sk, _ = _f1({"I2C1_SCL": ["U1.45", "R1.1"], "I2C1_SDA": ["U1.43", "R2.1"]},
                _tree(tmp_path))
    assert sk["derived"] == []
    assert _todo(sk)["PB8"]["violation"] == "f1_remap_conflict"
    sk, _ = _f1({"I2C1_SCL": ["U1.45", "R1.1"], "I2C1_SDA": ["U1.46", "R2.1"]},
                _tree(tmp_path / "b"))
    assert _dts(sk) == {"PB8": "&i2c1_scl_remap1_pb8", "PB9": "&i2c1_sda_remap1_pb9"}


def test_can_rx_and_tx_on_different_remaps_are_a_violation(tmp_path):
    sk, _ = _f1({"CAN_RX": ["U1.45", "U5.4"], "CAN_TX": ["U1.33", "U5.1"]},
                _tree(tmp_path))
    assert sk["derived"] == []
    assert "AFIO remap violation (f1_remap_conflict): CAN" in _todo(sk)["PB8"]["reason"]
    sk, _ = _f1({"CAN_RX": ["U1.45", "U5.4"], "CAN_TX": ["U1.46", "U5.1"]},
                _tree(tmp_path / "b"))
    assert _dts(sk) == {"PB8": "&can_rx_remap1_pb8", "PB9": "&can_tx_remap1_pb9"}


def test_a_pin_with_no_node_does_not_vote():
    got = R.agree([
        {"pin": "1", "name": "PA0", "function": "TIM2_CH1",
         "names": ["tim2_ch1_pwm_out_pa0", "tim2_ch1_remap2_pwm_out_pa0"]},
        {"pin": "2", "name": "PA2", "function": "TIM2_CH3",
         "names": ["tim2_ch3_pwm_out_pa2"]},
        {"pin": "3", "name": "PB5", "function": "TIM2_CH4", "names": []}])
    assert got["1"]["names"] == ["tim2_ch1_pwm_out_pa0"] and "3" not in got
