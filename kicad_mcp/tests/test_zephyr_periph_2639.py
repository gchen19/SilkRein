"""SR-2639 — timer (PWM), ADC and CAN nodes in the Zephyr skeleton, and
``hal_stm32`` found through the west manifest.

The SR-2597 rule holds for the new kinds: a pin is written only when its
function table leaves exactly one function; otherwise a TODO names the
candidates or quotes ``check_pinmux``. The workspace tests build miniature
west workspaces in ``tmp_path`` (no network, no west install needed); the
``west list`` step is exercised with a stand-in executable.
``test_periph_dts_compiles_against_a_real_zephyr`` runs only when
``KICAD_MCP_ZEPHYR_BASE`` points at a workspace.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.firmware import pin_functions as PF
from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import zephyr_periph as ZP
from kicad_mcp.firmware import zephyr_vendor as ZV
from kicad_mcp.firmware import zephyr_west as ZW
from tests.test_zephyr_skeleton_2597 import _comp, _mini_zephyr, _netlist, _skeleton


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)
    monkeypatch.delenv("ZEPHYR_MODULES", raising=False)


# pads of an STM32L451 LQFP48 with the functions ST lists on them (a subset)
_PADS = {"10": ("PA0", ["ADC1_IN5", "TIM2_CH1", "USART2_CTS"]),
         "11": ("PA1", ["ADC1_IN6", "TIM2_CH2", "I2C1_SMBA"]),
         "30": ("PA9", ["I2C1_SCL", "USART1_TX", "TIM1_CH2"]),
         "31": ("PA10", ["I2C1_SDA", "USART1_RX", "TIM1_CH3"]),
         "18": ("PB0", ["ADC1_IN15", "TIM1_CH2N", "TIM3_CH3"]),
         "32": ("PA11", ["CAN1_RX", "USART1_CTS", "TIM1_CH4"]),
         "33": ("PA12", ["CAN1_TX", "USART1_RTS", "TIM1_ETR"]),
         "22": ("PB11", ["LPUART1_TX", "USART3_RX", "I2C2_SDA"])}
_PINS = [(n, name, "bidirectional") for n, (name, _f) in _PADS.items()]


def _table(override=None):
    fns = {n: list(f) for n, (_name, f) in _PADS.items()} | (override or {})
    return PF.PinFunctionTable(
        kind="kicad_symbol_alternates", origin="test", detail="hand-written",
        entries=[{"number": n, "name": _PADS[n][0], "functions": f} for n, f in fns.items()],
        by_number=True)


def _sk(nets, override=None, tree=None):
    return _skeleton(_netlist(nets, pins=_PINS), _table(override), tree=tree)


def _derived(sk):
    return {d["name"]: d for d in sk["derived"]}


def _todo(sk):
    return {t["name"]: t for t in sk["todo"]}


# --------------------------------------------------------------------------
# reading a function name
# --------------------------------------------------------------------------

def test_classify_reads_the_function_name_and_names_what_it_leaves_open():
    assert ZP.classify("TIM1_CH2") | {} == {
        "kind": "pwm", "peripheral": "timers1", "label": "pwm1", "signal": "ch2",
        "channel": 2, "complementary": False, "function": "TIM1_CH2"}
    assert ZP.classify("TIM1_CH2N")["complementary"] is True
    assert ZP.classify("ADC1_IN5")["peripheral"] == "adc1"
    assert ZP.classify("ADC1_INP16")["channel"] == 16              # H7 spelling
    assert "shared by ADC1, ADC2" in ZP.classify("ADC12_IN5")["problem"]
    assert "negative leg" in ZP.classify("ADC1_INN5")["problem"]
    assert ZP.classify("FDCAN1_RX")["peripheral"] == "fdcan1"
    assert ZP.classify("CAN1_TX")["signal"] == "tx"
    assert "names no CAN instance" in ZP.classify("CAN_RX")["problem"]   # STM32F1
    assert "not a PWM output" in ZP.classify("TIM1_ETR")["problem"]
    assert "not a PWM output" in ZP.classify("LPTIM1_OUT")["problem"]
    assert ZP.classify("USART1_TX") is None and ZP.classify("GPIO") is None
    assert ZP.classify("I2S2_CK/TIM15_CH1")["peripheral"] == "timers15"


# --------------------------------------------------------------------------
# PWM
# --------------------------------------------------------------------------

def test_a_timer_channel_net_writes_the_pwm_node_with_its_pinctrl():
    sk, check = _sk({"TIM1_CH2": ["U1.30", "Q1.1"]})
    d = _derived(sk)["PA9"]
    assert (d["peripheral"], d["signal"], d["dts"], d["kind"]) == (
        "timers1", "ch2", "&tim1_ch2_pa9", "pwm")
    assert "symbol alternate TIM1_CH2 on PA9" in d["basis"]
    assert check["pins"][0]["status"] == "ok"
    dts = sk["dts"]
    node = dts[dts.index("&timers1 {"):]
    assert "\tpwm1: pwm {\n\t\tpinctrl-0 = <&tim1_ch2_pa9>;" in node
    assert "TODO: st,prescaler" in node and "PWM_MSEC(<period>)" in node
    assert "st,prescaler = <" not in node.replace("TODO: st,prescaler = <N>", "")
    assert "CONFIG_PWM" in sk["files"]["boards/brd/brd_defconfig"]


def test_a_pin_that_does_not_carry_the_timer_stays_a_todo_quoting_check_pinmux():
    sk, check = _sk({"TIM1_CH3": ["U1.22", "Q1.1"]})                   # PB11
    assert sk["derived"] == [] and "&timers" not in sk["dts"]
    assert check["pins"][0]["status"] == "violation"
    assert _todo(sk)["PB11"]["reason"].startswith(
        "check_pinmux violation (function_unavailable): pin does not carry TIM1_CH3")


def test_channels_of_one_timer_share_one_node_and_a_complementary_one_is_flagged():
    sk, _ = _sk({"MOTOR_TIM1_CH2": ["U1.30", "Q1.1"], "TIM1_CH2N": ["U1.18", "Q2.1"],
                 "TIM1_CH4": ["U1.32", "Q3.1"]})
    assert sk["dts"].count("&timers1 {") == 1
    assert "pinctrl-0 = <&tim1_ch2_pa9 &tim1_ch2n_pb0 &tim1_ch4_pa11>;" in sk["dts"]
    assert "STM32_PWM_COMPLEMENTARY" in sk["dts"]


def test_two_pins_on_one_timer_channel_are_a_conflict_not_a_node():
    sk, _ = _sk({"TIM1_CH2": ["U1.30", "Q1.1"], "LED_TIM1_CH2": ["U1.18", "Q2.1"]},
                override={"18": ["TIM1_CH2"]})
    assert sk["derived"] == []
    assert "signal_conflict" in _todo(sk)["PA9"]["reason"]


# --------------------------------------------------------------------------
# ADC
# --------------------------------------------------------------------------

def test_an_analog_input_with_one_candidate_writes_its_channel():
    sk, check = _sk({"VBAT_AIN": ["U1.10", "R5.1"], "ADC1_IN6": ["U1.11", "R6.1"]})
    assert {n: d["dts"] for n, d in _derived(sk).items()} == {
        "PA0": "&adc1_in5_pa0", "PA1": "&adc1_in6_pa1"}
    assert check["summary"]["ok"] == 2
    node = sk["dts"][sk["dts"].index("&adc1 {"):]
    assert "\tchannel@5 {\n\t\treg = <5>;" in node and "\tchannel@6 {" in node
    assert "#address-cells = <1>;" in node and "zephyr,acquisition-time" in node
    assert "st,adc-clock-source" in node and "zephyr,gain = " not in node


def test_two_analog_candidates_or_a_shared_input_stay_a_todo_naming_them():
    sk, _ = _sk({"VBAT_AIN": ["U1.10", "R5.1"], "VSENSE_AIN": ["U1.11", "R6.1"]},
                override={"10": ["ADC1_IN5", "ADC2_IN5"], "11": ["ADC12_IN6"]})
    assert sk["derived"] == [] and "&adc" not in sk["dts"]
    todo = _todo(sk)
    assert "ADC1_IN5, ADC2_IN5" in todo["PA0"]["reason"]
    assert todo["PA0"]["candidates"] == ["ADC1_IN5", "ADC2_IN5"]
    assert "shared by ADC1, ADC2" in todo["PA1"]["reason"]


# --------------------------------------------------------------------------
# CAN
# --------------------------------------------------------------------------

_XCVR = ("TCAN1042", "Interface_CAN_LIN", "TCAN1042",
         [("1", "TXD", "input"), ("4", "RXD", "output")])


def test_a_can_pair_writes_one_controller_node_and_a_half_pair_says_so():
    nl = _netlist({"CAN1_RX": ["U1.32", "U5.4"], "CAN1_TX": ["U1.33", "U5.1"]},
                  pins=_PINS, extra={"U5": _XCVR})
    sk, _ = _skeleton(nl, _table())
    node = sk["dts"][sk["dts"].index("&can1 {"):]
    assert node.startswith("&can1 {\n\tpinctrl-0 = <&can1_rx_pa11 &can1_tx_pa12>;")
    assert "U5 (TCAN1042)" in node and "TODO: bitrate" in node
    assert "was not derived" not in node
    half, _ = _sk({"CAN1_RX": ["U1.32", "U5.4"]})
    assert "TODO: can1 TX was not derived" in half["dts"]


def test_fdcan_takes_its_own_label():
    sk, _ = _sk({"FDCAN1_RX": ["U1.32", "U5.4"]}, override={"32": ["FDCAN1_RX"]})
    assert _derived(sk)["PA11"]["dts"] == "&fdcan1_rx_pa11"
    assert "&fdcan1 {" in sk["dts"]


# --------------------------------------------------------------------------
# names read from the workspace
# --------------------------------------------------------------------------

def _with_nodes(z: Path, *names: str) -> None:
    f = z.parent / "modules/hal/stm32/dts/st/l4/stm32l451cetx-pinctrl.dtsi"
    f.write_text(f.read_text().rstrip().removesuffix("};") + "".join(
        f"\t/omit-if-no-ref/ {n}: {n} {{\n\t\tpinmux = <0>;\n\t}};\n" for n in names) + "};\n")


def test_periph_node_names_are_read_from_the_pinctrl_file(tmp_path):
    z = _mini_zephyr(tmp_path)
    _with_nodes(z, "tim1_ch2_pa9", "adc1_in5_pa0", "can1_rx_pa11")
    tree = ZV.find_tree(z)
    sk, _ = _sk({"TIM1_CH2": ["U1.30", "Q1.1"], "VBAT_AIN": ["U1.10", "R5.1"],
                 "CAN1_RX": ["U1.32", "U5.4"], "CAN1_TX": ["U1.33", "U5.1"]}, tree=tree)
    got = {n: (d["dts"], d["node_checked"]) for n, d in _derived(sk).items()}
    assert got == {"PA9": ("&tim1_ch2_pa9", True), "PA0": ("&adc1_in5_pa0", True),
                   "PA11": ("&can1_rx_pa11", True)}
    assert ("has no node for CAN1_TX on PA12" in _todo(sk)["PA12"]["reason"])
    assert "NOTE: the pinctrl node names below" not in sk["dts"]
    bare, _ = _sk({"TIM1_CH2": ["U1.30", "Q1.1"]})
    assert not bare["derived"][0]["node_checked"]
    assert "NOTE: the pinctrl node names below" in bare["dts"]


# --------------------------------------------------------------------------
# hal_stm32 through the west manifest
# --------------------------------------------------------------------------

def _workspace(root: Path, manifest: str, *, hal_at: str | None, mfile="west.yml",
               mpath="zephyr") -> Path:
    """A west workspace: ``.west/config`` naming ``<mpath>/<mfile>``, a zephyr
    checkout (borrowed from :func:`_mini_zephyr`) and hal_stm32 at ``hal_at``."""
    z = _mini_zephyr(root / "scratch")
    shutil.move(str(z), str(root / "zephyr"))
    hal = root / "scratch" / "modules" / "hal" / "stm32"
    if hal_at:
        (root / hal_at).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(hal), str(root / hal_at))
    shutil.rmtree(root / "scratch")
    (root / ".west").mkdir()
    (root / ".west" / "config").write_text(
        f"[manifest]\npath = {mpath}\nfile = {mfile}\n\n[zephyr]\nbase = zephyr\n")
    (root / mpath).mkdir(exist_ok=True)
    (root / mpath / mfile).write_text(manifest)
    return root / "zephyr"


_ZEPHYR_MANIFEST = """\
manifest:
  defaults:
    remote: upstream
  remotes:
    - name: upstream
      url-base: https://github.com/zephyrproject-rtos
  projects:
    - name: cmsis_6
      revision: abc
      path: modules/hal/cmsis_6
      groups:
        - hal
    - name: hal_stm32
      revision: 39130f29ae37c1db34095478ca02b6419b70dcdc
      path: {path}
      groups:
        - hal
  self:
    path: zephyr
    import: submanifests
"""


def test_hal_stm32_at_a_manifest_path_of_its_own_is_found(tmp_path):
    z = _workspace(tmp_path, _ZEPHYR_MANIFEST.format(path="deps/st/hal"),
                   hal_at="deps/st/hal")
    tree = ZV.find_tree(z)
    assert tree.hal_stm32 == tmp_path / "deps/st/hal"
    assert tree.hal_basis.startswith(f"west manifest {z / 'west.yml'}")
    assert tree.describe()["hal_stm32_basis"] == tree.hal_basis
    facts = ZV.stm32_facts({"ref": "U1", "value": "STM32L451CET6",
                            "lib_id": "MCU_ST_STM32L4:STM32L451CETx"}, tree)
    assert facts["pinctrl_dtsi"]["value"] == "st/l4/stm32l451cetx-pinctrl.dtsi"


def test_a_submanifest_and_an_sdk_manifest_that_imports_zephyrs_are_followed(tmp_path):
    a = tmp_path / "a"
    z = _workspace(a, _ZEPHYR_MANIFEST.replace("    - name: hal_stm32", "    - name: other"
                                               ).format(path="x"), hal_at="opt/stm32")
    (z / "submanifests").mkdir()
    (z / "submanifests" / "st.yaml").write_text(
        "manifest:\n  projects:\n    - name: hal_stm32\n      path: opt/stm32\n")
    assert ZV.find_tree(z).hal_stm32 == a / "opt/stm32"

    b = tmp_path / "b"                      # NCS shape: sdk/west.yml imports zephyr's
    sdk = ("manifest:\n  projects:\n    - name: zephyr\n      path: zephyr\n"
           "      import:\n        file: west.yml\n  self:\n    path: sdk\n")
    z = _workspace(b, sdk, hal_at="mods/hal_stm32", mpath="sdk")
    (z / "west.yml").write_text(_ZEPHYR_MANIFEST.format(path="mods/hal_stm32"))
    tree = ZV.find_tree(z)
    assert tree.hal_stm32 == b / "mods/hal_stm32"
    assert tree.hal_basis == (f"west manifest {b / 'sdk/west.yml'} (project hal_stm32, "
                              f"path mods/hal_stm32, defined in {z / 'west.yml'})")


def test_a_listed_but_uncloned_hal_is_reported_and_the_default_still_tried(tmp_path):
    z = _workspace(tmp_path, _ZEPHYR_MANIFEST.format(path="nowhere/stm32"),
                   hal_at="modules/hal/stm32")
    tree = ZV.find_tree(z)
    assert tree.hal_stm32 == tmp_path / "modules/hal/stm32"
    assert any("nowhere/stm32, which has no dts/st" in t for t in tree.hal_tried)
    assert tree.hal_basis.startswith("default west layout")


def test_zephyr_modules_wins_and_a_miss_lists_every_place_tried(tmp_path, monkeypatch):
    z = _workspace(tmp_path, _ZEPHYR_MANIFEST.format(path="deps/hal"), hal_at="elsewhere/s")
    (tmp_path / "elsewhere/s/zephyr").mkdir(parents=True)
    (tmp_path / "elsewhere/s/zephyr/module.yml").write_text("name: hal_stm32\nbuild:\n")
    monkeypatch.setenv("ZEPHYR_MODULES", f"{tmp_path / 'm1'};{tmp_path / 'elsewhere/s'}")
    tree = ZV.find_tree(z)
    assert tree.hal_stm32 == tmp_path / "elsewhere/s"
    assert tree.hal_basis.startswith("$ZEPHYR_MODULES entry")

    monkeypatch.delenv("ZEPHYR_MODULES")
    monkeypatch.setattr(ZW.shutil, "which", lambda _name: None)
    tree = ZV.find_tree(z)                  # manifest says deps/hal: not there
    assert tree.hal_stm32 is None
    joined = " | ".join(tree.hal_tried)
    for said in ("$ZEPHYR_MODULES: not set", "deps/hal, which has no dts/st",
                 "west list: west is not on PATH", "modules/hal/stm32: no dts/st"):
        assert said in joined, said
    facts = ZV.stm32_facts({"ref": "U1", "value": "STM32L451CET6",
                            "lib_id": "MCU_ST_STM32L4:STM32L451CETx"}, tree)
    assert "west list: west is not on PATH" in facts["pinctrl_dtsi"]["basis"]


def test_west_list_answers_when_the_manifest_reader_cannot(tmp_path, monkeypatch):
    # a manifest shape the line reader does not read (flow style)
    z = _workspace(tmp_path, "manifest: {projects: [{name: hal_stm32, path: v/s}]}\n",
                   hal_at="v/s")
    calls = []

    def fake_run(cmd, cwd, **_kw):
        calls.append((cmd[1:], cwd))
        return subprocess.CompletedProcess(cmd, 0, f"hal_stm32 {tmp_path / 'v/s'}\n", "")

    monkeypatch.setattr(ZW.shutil, "which", lambda _name: "/usr/bin/west")
    monkeypatch.setattr(ZW.subprocess, "run", fake_run)
    tree = ZV.find_tree(z)
    assert tree.hal_stm32 == tmp_path / "v/s" and tree.hal_basis == f"west list in {tmp_path}"
    assert calls == [(["list", "-f", "{name} {abspath}", "hal_stm32"], tmp_path)]


def test_no_west_workspace_falls_back_to_beside_the_checkout(tmp_path):
    tree = ZV.find_tree(_mini_zephyr(tmp_path))
    assert tree.hal_stm32 == tmp_path / "modules/hal/stm32"
    assert any("no .west/config" in t for t in tree.hal_tried)


# --------------------------------------------------------------------------
# the MCP seam
# --------------------------------------------------------------------------

def test_the_registered_tool_writes_pwm_adc_and_can(tmp_path, monkeypatch):
    from kicad_mcp import server
    nl = _netlist({"TIM1_CH2": ["U1.30", "Q1.1"], "VBAT_AIN": ["U1.10", "R5.1"],
                   "CAN1_RX": ["U1.32", "U5.4"], "CAN1_TX": ["U1.33", "U5.1"]},
                  pins=_PINS)
    nl["components"]["Q1"] = _comp("2N7002", "Transistor_FET", "2N7002")
    sch = tmp_path / "plank.kicad_sch"
    sch.write_text("(kicad_sch)")
    table = tmp_path / "l451.json"
    table.write_text(json.dumps({"format": PF.TABLE_FORMAT, "part": "STM32L451CET6",
                                 "pins": [{"number": n, "name": nm, "functions": f}
                                          for n, (nm, f) in _PADS.items()]}))
    monkeypatch.setattr(PM, "load_netlist", lambda _sch, cli=None: nl)
    res = asyncio.run(server.mcp._tool_manager.call_tool("export_pin_map", {
        "project_path": str(sch), "format": "zephyr", "out_dir": str(tmp_path / "o"),
        "pin_data": {"U1": str(table)}}))
    assert res["ok"] is True, res
    (sk,) = res["mcus"]
    assert {d["kind"] for d in sk["derived"]} == {"pwm", "adc", "can"}
    dts = (tmp_path / "o" / sk["file"]).read_text()
    for node in ("&timers1 {", "&adc1 {", "&can1 {"):
        assert node in dts


# --------------------------------------------------------------------------
# opt-in: compile against a real Zephyr workspace
# --------------------------------------------------------------------------

_REAL = os.environ.get("KICAD_MCP_ZEPHYR_BASE")


@pytest.mark.skipif(not _REAL or not shutil.which("dtc") or not shutil.which("gcc"),
                    reason="set KICAD_MCP_ZEPHYR_BASE to a Zephyr checkout (needs dtc, gcc)")
def test_periph_dts_compiles_against_a_real_zephyr(tmp_path):
    """Every ``&timers1`` / ``&adc1`` / ``&can1`` and every pinctrl node the
    skeleton names exists in the real tree (dtc resolves each label)."""
    tree = ZV.find_tree(_REAL)
    assert tree.hal_stm32 is not None, tree.hal_tried
    sk, _ = _sk({"TIM1_CH2": ["U1.30", "Q1.1"], "TIM1_CH2N": ["U1.18", "Q2.1"],
                 "VBAT_AIN": ["U1.10", "R5.1"], "ADC1_IN6": ["U1.11", "R6.1"],
                 "CAN1_RX": ["U1.32", "U5.4"], "CAN1_TX": ["U1.33", "U5.1"]}, tree=tree)
    assert {d["kind"] for d in sk["derived"]} == {"pwm", "adc", "can"}
    assert all(d["node_checked"] for d in sk["derived"]), sk["todo"]
    out = tmp_path / "out"
    for rel, text in sk["files"].items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(text)
    base = Path(_REAL)
    includes = [base / "include", base / "dts", base / "dts/arm", base / "dts/common",
                base / "dts/vendor", tree.hal_stm32 / "dts", out / sk["dir"]]
    pre = tmp_path / "pre.dts"
    subprocess.run(["gcc", "-E", "-x", "assembler-with-cpp", "-nostdinc", "-undef",
                    "-D__DTS__", "-P", *[f"-I{i}" for i in includes],
                    str(out / sk["file"]), "-o", str(pre)], check=True)
    done = subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(tmp_path / "o.dtb"),
                           str(pre)], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "ERROR" not in done.stderr
