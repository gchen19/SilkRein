"""#465 — what the RP2040 / ESP32 skeleton WRITES, line by line, without a
Zephyr checkout: the opt-in build tests cannot run in CI, and a build does not
notice a wrong ADC channel or a wrong I2C clock anyway.

Every line here is one that a one-line change of the writer took away or
corrupted without any test failing. Beside them: the tables recorded in full,
the unit and channel a net numbers, the far end of a CAN or SPI net, the
crystal, and the build target of a part with several CPU clusters.
"""
from __future__ import annotations

import re

import pytest
from silkrein.firmware.firmware import esp32_matrix as EM
from silkrein.firmware.firmware import pinmux as MX
from silkrein.firmware.firmware.zephyr_flash import boot_flash

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import zephyr as Z
from kicad_mcp.firmware import zephyr_vendor as ZV

from ._flat_boards_465 import BOARDS, esp32, esp32c3, esp32s3, io, netlist, part, rp2040
from .test_zephyr_rp2_esp32_465 import CHIPS, _code, _mini_tree, _skeleton, _swap, _todo, _words

ESP_BOARDS = {"esp32": esp32, "esp32s3": esp32s3, "esp32c3": esp32c3}


def _node(dts: str, label: str) -> str:
    """The text of ``&label { ... };`` at the top level."""
    m = re.search(rf"^&{label} \{{\n(.*?)^\}};", dts, re.MULTILINE | re.DOTALL)
    assert m, f"no &{label} in the devicetree"
    return m.group(1)


def _file(sk: dict, name: str) -> str:
    return sk["files"][f"boards/brd/{name}"]


def _chip(value: str, nets: dict[str, str], *others, lib: str = "RF_Module") -> dict:
    """``nets``: ``{pin name: net}``, every net on a connector too."""
    return netlist([
        part("U1", value, lib, {str(i): io(p, n) for i, (p, n) in enumerate(nets.items(), 1)}),
        *others, part("J9", "Conn", "Connector", {
            str(i): (f"Pin_{i}", "passive", n) for i, n in enumerate(nets.values(), 1)})])


def _row(nl: dict, name: str) -> tuple[dict, dict]:
    """``(skeleton, check_pinmux row)`` of the pin called ``name``."""
    sk, check = _skeleton(nl)
    (row,) = [r for r in check["pins"] if r["name"] == name]
    return sk, row


# --------------------------------------------------------------------------
# tables, recorded in full
# --------------------------------------------------------------------------

#: ``adc_channel.h`` of hal_espressif 52bbe38a (Apache-2.0): GPIO by channel.
_ADC = {"esp32": ([36, 37, 38, 39, 32, 33, 34, 35], [4, 0, 2, 15, 13, 12, 14, 27, 25, 26]),
        "esp32s3": ([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], [11, 12, 13, 14, 15, 16, 17, 18, 19, 20]),
        "esp32c3": ([0, 1, 2, 3, 4], [5])}


@pytest.mark.parametrize("chip", sorted(_ADC))
def test_every_adc_channel_is_on_the_pad_the_vendor_header_gives(chip):
    want = {(u, c): g for u, pins in enumerate(_ADC[chip], 1) for c, g in enumerate(pins)}
    got = {tuple(map(int, re.fullmatch(r"ADC(\d)_CH(\d+)", fn).groups())): g
           for g in range(64) for fn in EM.pin_functions(EM.CHIPS[chip], g) if "ADC" in fn}
    assert got == want


#: The strapping pins of ESP-IDF v5.3's GPIO pages, and a word of what each selects.
_STRAPS = {"esp32": {0: "boot", 2: "boot", 5: "SDIO", 12: "flash voltage", 15: "boot log"},
           "esp32s3": {0: "boot", 3: "JTAG", 45: "flash voltage", 46: "boot"},
           "esp32c3": {2: "boot", 8: "boot", 9: "boot"}}


@pytest.mark.parametrize("chip", sorted(_STRAPS))
def test_every_strapping_pin_is_named_in_the_devicetree(chip):
    c = EM.CHIPS[chip]
    assert set(c.straps) == set(_STRAPS[chip])
    sk, check = _skeleton(_chip(c.title, {f"IO{g}": f"SW{g}" for g in _STRAPS[chip]}))
    assert {a["name"] for a in check["advisories"] if a["kind"] == "strapping_pin"} == {
        f"IO{g}" for g in _STRAPS[chip]}
    for g, says in _STRAPS[chip].items():
        assert f"GPIO{g} is sampled at reset: " in _words(sk["dts"]) and says in c.straps[g]


@pytest.mark.parametrize(("gpio", "channel"), [
    (0, 0), (1, 1), (7, 7), (15, 15), (16, 0), (25, 9), (29, 13)])
def test_rp2040_pwm_channel_counts_both_halves_of_every_slice(gpio, channel):
    """GPIO7 is slice 3 B, channel 7 of Zephyr's one ``&pwm``."""
    sk, _ = _skeleton(_chip("RP2040", {f"GPIO{gpio}": "FAN_PWM"}, lib="MCU_RaspberryPi"))
    (d,) = sk["derived"]
    assert d["channel"] == channel
    assert f"/* channel {channel} (PWM" in _node(sk["dts"], "pwm")
    assert f"for channel {channel} " in _words(sk["dts"])


# --------------------------------------------------------------------------
# the devicetree
# --------------------------------------------------------------------------

@pytest.mark.parametrize("which", sorted(BOARDS))
def test_chosen_memory_and_gpio_ports(which):
    dts = _code(_skeleton(BOARDS[which]())[0]["dts"])
    ram = "sram0" if which == "rp2040" else "sram1"
    assert re.findall(r"zephyr,sram = &(\w+);", dts) == [ram]
    assert "zephyr,flash = &flash0;" in dts
    assert ("zephyr,flash-controller = &ssi;" in dts) == (which == "rp2040")
    # GPIO32 and up are on the second port; the RP2040 and the C3 have one
    ports = re.findall(r"^&(gpio\d) \{", dts, re.MULTILINE)
    assert ports == (["gpio0", "gpio1"] if which in ("esp32", "esp32s3") else ["gpio0"])
    assert all('status = "okay";' in _node(dts, p) for p in ports)


@pytest.mark.parametrize("which", sorted(BOARDS))
def test_an_esp32_spi_node_has_its_cell_counts_and_an_rp2040_one_does_not(which):
    dts = _skeleton(BOARDS[which]())[0]["dts"]
    (spi,) = re.findall(r"^&(spi\d) \{", dts, re.MULTILINE)
    node = _code(_node(dts, spi))
    assert ("#address-cells = <1>;" in node and "#size-cells = <0>;" in node) == (
        which != "rp2040")


def test_rp2040_i2c_pads_are_schmitt_trigger_inputs():
    pinctrl = _file(_skeleton(rp2040())[0], "brd-pinctrl.dtsi")
    pads = pinctrl.split("I2C0_SDA_P4")[1].split("};")[0]
    assert "input-enable;" in pads and "input-schmitt-enable;" in pads


@pytest.mark.parametrize(("board", "said"), [
    (rp2040, "USB_DM (net USB_DM), pin 47 USB_DP (net USB_DP). &usbd (device mode) is not"),
    (esp32s3, "&usb_serial (the USB serial port and debugger) or &usb_otg is not enabled")])
def test_wired_usb_pins_leave_a_todo(board, said):
    nl = board()
    nl["components"]["J2"] = {"value": "USB_C", "lib": "Connector", "part": "USB_C",
                              "description": "", "keywords": ""}
    nl["libparts"][("Connector", "USB_C")] = [
        {"num": n, "name": f"D{n}", "type": "bidirectional"} for n in "12"]
    for n, net in (("1", "USB_DM"), ("2", "USB_DP")):
        nl["nets"][net].append({"ref": "J2", "pin": n, "pinfunction": "", "pintype": ""})
    text = _words(_skeleton(nl)[0]["dts"])
    assert "TODO: the USB data pins are wired: " in text and said in text


def test_unwired_usb_pins_leave_no_todo():
    assert "USB data pins" not in _skeleton(rp2040())[0]["dts"]


def test_the_adc_unit_that_wifi_uses_is_named():
    sk, _ = _skeleton(_swap(esp32(), "26", "ADC2_CH0"))        # IO4
    assert "shared with the Wi-Fi driver" in _words(_node(sk["dts"], "adc1"))
    assert "Wi-Fi" not in _node(sk["dts"], "adc0")


def test_two_pwm_channels_of_one_slice_share_a_period():
    both = {"GPIO6": "FAN_PWM", "GPIO7": "LED_PWM"}            # slice 3, A and B
    shared = "two channels of one slice share its period"
    sk, _ = _skeleton(_chip("RP2040", both, lib="MCU_RaspberryPi"))
    assert shared in _node(sk["dts"], "pwm")
    sk, _ = _skeleton(_chip("RP2040", {"GPIO5": "FAN_PWM", "GPIO7": "LED_PWM"},
                            lib="MCU_RaspberryPi"))
    assert shared not in _node(sk["dts"], "pwm")


def test_a_can_controller_with_one_pin_says_which_is_missing():
    sk, _ = _skeleton(_chip("ESP32-C3-MINI-1", {"IO3": "CAN_TX"}))
    assert "TODO: RX was not derived" in _words(_node(sk["dts"], "twai"))
    assert "was not derived" not in _words(_node(_skeleton(esp32c3())[0]["dts"], "twai"))


def test_every_guess_is_marked():
    assert "GUESSED: one code partition over all the rest" in _node(
        _skeleton(rp2040())[0]["dts"], "flash0")
    for board in ESP_BOARDS.values():
        assert "GUESSED: the partition table included above" in _words(
            _skeleton(board())[0]["dts"])


@pytest.mark.parametrize(("value", "mbyte"), [
    ("ESP32-D2WD", 2), ("ESP32-U4WDH", 4), ("ESP32-PICO-D4", 4), ("ESP32-PICO-V3-02", 8)])
def test_parts_whose_datasheet_fixes_the_flash(value, mbyte):
    assert boot_flash({"family": "esp32", "value": value, "lib_id": "x:y", "pins": []},
                      {})["mbyte"] == mbyte


# --------------------------------------------------------------------------
# Kconfig
# --------------------------------------------------------------------------

def test_the_rp2040_i2c_driver_counts_in_the_clock_it_runs_from():
    """Its default, 32, gives 288 cycles of a 125 MHz clock: about 434 kHz where
    the devicetree says 100. Zephyr's rpi_pico board sets the same 125."""
    sk, _ = _skeleton(rp2040())
    text = _file(sk, "Kconfig.defconfig")
    assert " ".join(re.sub(r"^#.*\n", "", text, flags=re.MULTILINE).split()) == (
        "if BOARD_BRD if I2C_DW config I2C_DW_CLOCK_SPEED default 125 "
        "endif # I2C_DW endif # BOARD_BRD")
    assert "Kconfig.defconfig" in sk["dts"]                    # listed among the files
    for board in ESP_BOARDS.values():
        assert "boards/brd/Kconfig.defconfig" not in _skeleton(board())[0]["files"]


def test_the_defconfigs():
    text = "\n" + _file(_skeleton(rp2040())[0], "brd_defconfig")
    for line in ("CONFIG_GPIO=y", "CONFIG_SERIAL=y", "CONFIG_CLOCK_CONTROL=y", "CONFIG_RESET=y",
                 "CONFIG_USE_DT_CODE_PARTITION=y", "CONFIG_BUILD_OUTPUT_UF2=y"):
        assert f"\n{line}\n" in text, line
    for board, name in ((esp32, "brd_procpu"), (esp32s3, "brd_procpu"), (esp32c3, "brd")):
        sk, _ = _skeleton(board())
        conf = "\n" + _file(sk, f"{name}_defconfig")
        assert "\nCONFIG_GPIO=y\n" in conf and "UF2" not in conf and "CODE_PART" not in conf
        assert re.search(r"^config HEAP_MEM_POOL_ADD_SIZE_BOARD\n\tint\n(\t#.*\n)+\tdefault 4096$",
                         _file(sk, "Kconfig"), re.MULTILINE)


# --------------------------------------------------------------------------
# with a tree
# --------------------------------------------------------------------------

def _uart_tree(tmp_path, compatible: str):
    """The committed facts, plus a UART binding that calls ``current-speed`` optional
    and a node of that kind, as the real ones are."""
    z = _mini_tree(tmp_path)
    for c in CHIPS.values():
        f = z / c["dtsi"]
        f.write_text(f.read_text().replace(
            "\tuart0: uart0 {\n", f'\tuart0: uart0 {{\n\t\tcompatible = "{compatible}";\n'))
    (z / "dts/bindings/uart.yaml").write_text(
        f'description: x\ncompatible: "{compatible}"\nproperties:\n'
        "  current-speed:\n    type: int\n")
    return ZV.find_tree(z)


@pytest.mark.parametrize(("which", "compatible"), [
    ("rp2040", "raspberrypi,pico-uart"), ("esp32s3", "espressif,esp32-uart"),
    ("esp32c3", "espressif,esp32-uart")])
def test_what_only_the_driver_needs_is_still_reported(which, compatible, tmp_path):
    """The SoC file has to be FOUND first, under the arch of this chip."""
    tree = _uart_tree(tmp_path, compatible)
    sk, _ = _skeleton(BOARDS[which](), tree=tree)
    dtsi = sk["soc"]["soc_dtsi"]["value"]
    assert dtsi and not [m for m in sk["required"]["includes_not_found"] if dtsi in str(m)]
    (row,) = [n for n in sk["required"]["nodes"] if n["node"] == "&uart0"]
    assert row["driver_needs"] == row["todo"] == ["current-speed"]
    assert "REQUIRED by uart.yaml or its driver, not set: current-speed" in _words(sk["dts"])
    sk, _ = _skeleton(BOARDS[which](), tree=tree, placeholders=True)
    assert "current-speed = <115200>; /* TODO placeholder" in _node(sk["dts"], "uart0")


def test_the_matrix_is_read_before_the_symbol_s_few_alternates(monkeypatch, tmp_path):
    """Espressif's stock symbols list ``USB_D-`` on IO19 and nothing else."""
    monkeypatch.setattr(MX.PF, "symbol_alternates_table",
                        lambda *_a: pytest.fail("the symbol was asked first"))
    pm = PM.build_pin_map(esp32s3())
    table, why = MX._source_for(pm["mcus"][0], tmp_path / "x.kicad_sch", {}, {}, None, None)
    assert (table.kind, why) == ("builtin_esp32_gpio_matrix", None)


# --------------------------------------------------------------------------
# the crystal of a bare ESP32
# --------------------------------------------------------------------------

def _bare(value: str, crystal: str | None, net: str = "XP") -> dict:
    others = [] if crystal is None else [part("Y1", crystal, "Device:Crystal", {
        "1": ("1", "passive", net), "2": ("2", "passive", "XN")})]
    return netlist([part("U1", value, "MCU_Espressif", {
        "1": ("XTAL_P", "input", net), "2": ("XTAL_N", "output", "XN"),
        "3": io("IO4", "LED")}), part("R1", "1k", "Device", {
            "1": ("", "passive", "LED"), "2": ("", "passive", "GND")}), *others])


@pytest.mark.parametrize(("value", "crystal", "says"), [
    ("ESP32-D0WD-V3", "26MHz", "TODO: Y1 is 26MHz, but xtal-freq is 40 MHz in the SoC .dtsi"),
    ("ESP32-D0WD-V3", "40MHz", "xtal-freq: Y1 (40MHz) is the 40 MHz the SoC .dtsi has"),
    ("ESP32-C3", "ABM8", "the frequency of Y1 (ABM8) is not read from its value"),
    ("ESP32-S3", None, "TODO: no crystal was found on XTAL_P / XTAL_N")])
def test_a_bare_esp32_s_crystal_is_held_against_the_soc_dtsi(value, crystal, says):
    assert says in _words(_skeleton(_bare(value, crystal))[0]["dts"])


def test_a_module_has_its_crystal_inside():
    assert "xtal" not in _skeleton(esp32())[0]["dts"].lower()


# --------------------------------------------------------------------------
# the unit or channel a net numbers
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("value", "pin", "net", "status", "both"), [
    ("ESP32-WROOM-32E", "IO32", "ADC1_CH1", "violation", ("ADC1 channel 1", "ADC1_CH4")),
    ("ESP32-WROOM-32E", "IO33", "ADC1_CH9", "violation", ("ADC1 channel 9", "ADC1_CH5")),
    ("ESP32-WROOM-32E", "IO25", "ADC3_CH0", "violation", ("ADC3 channel 0", "ADC2_CH8")),
    ("ESP32-WROOM-32E", "IO18", "ADC1_CH1", "violation", ("no analog input", "ADC")),
    ("ESP32-WROOM-32E", "IO18", "CAN2_TX", "violation", ("CAN2", "TWAI_TX")),
    # a bare number may be the board's own count: refused, but not called wrong
    ("ESP32-WROOM-32E", "IO25", "ADC3", "undetermined", ("ADC3", "ADC2_CH8")),
    ("RP2040", "GPIO26/ADC0", "ADC0_CH1", "violation", ("ADC0 channel 1", "ADC0")),
    ("RP2040", "GPIO25", "PWM9_A", "violation", ("PWM9_A", "PWM4_B"))])
def test_a_number_the_pin_does_not_have_is_refused_with_both_named(
        value, pin, net, status, both):
    nets = {pin: net, **({"IO34": "SPARE"} if value[0] == "E" else {})}   # an analog pad
    sk, row = _row(_chip(value, nets), pin)
    assert row["status"] == status, row
    said = row.get("detail") or row["reason"]
    assert all(b in said for b in both), said
    assert sk["derived"] == [] and all(b in _todo(sk, pin) for b in both)


@pytest.mark.parametrize(("value", "pin", "net", "function"), [
    ("ESP32-WROOM-32E", "IO32", "ADC1_CH4", "ADC1_CH4"),
    ("ESP32-WROOM-32E", "IO32", "ADC_CH4", "ADC1_CH4"),
    ("ESP32-WROOM-32E", "IO32", "ADC1_VBAT", "ADC1_CH4"),
    ("ESP32-WROOM-32E", "IO32", "VBAT_ADC", "ADC1_CH4"),
    ("ESP32-WROOM-32E", "IO18", "CAN0_TX", "TWAI_TX"),
    ("ESP32-WROOM-32E", "IO18", "CAN1_TX", "TWAI_TX"),
    ("RP2040", "GPIO27/ADC1", "ADC_CH1", "ADC1"),
    ("RP2040", "GPIO27/ADC1", "ADC0_CH1", "ADC1"),
    ("RP2040", "GPIO25", "FAN_PWM9", "PWM4_B")])           # the board's ninth fan
def test_a_number_the_pin_does_have_is_still_derived(value, pin, net, function):
    (d,) = _row(_chip(value, {pin: net}), pin)[0]["derived"]
    assert d["function"] == function


@pytest.mark.parametrize("net", ["ADC_CS", "ADC_DRDY", "EXT_ADC_INT", "VBAT_ADC_EN", "ADC1_nCS",
                                 "CAN_STBY", "CAN_S", "CAN_INT"])
def test_a_control_line_of_an_external_part_is_no_analog_input_or_can_signal(net):
    sk, row = _row(_chip("ESP32-WROOM-32E", {"IO34": net}), "IO34")   # ADC1_CH6; TWAI_RX only
    assert row["status"] == "undetermined" and "digital line of an external" in row["reason"]
    assert sk["derived"] == []


def test_the_same_holds_on_an_stm32():
    """Main read ``ADC_DRDY`` on PA0 as ``adc1_in5_pa0``."""
    from silkrein.parts.firmware.pin_functions import PinFunctionTable

    from .test_zephyr_skeleton_2597 import _netlist
    from .test_zephyr_skeleton_2597 import _skeleton as stm32
    pins = [("10", "PA0", "bidirectional"), ("11", "PA1", "bidirectional")]
    table = PinFunctionTable(kind="kicad_symbol_alternates", origin="test", detail="", entries=[
        {"number": "10", "name": "PA0", "functions": ["ADC1_IN5"]},
        {"number": "11", "name": "PA1", "functions": ["ADC1_IN6"]}], by_number=True)
    for net, reason in (("ADC_DRDY", "digital line"), ("ADC1_IN9", "ADC1 channel 9")):
        sk, _ = stm32(_netlist({net: ["U1.10", "R1.1"]}, pins=pins), table)
        assert sk["derived"] == [] and reason in sk["todo"][0]["reason"]
    sk, _ = stm32(_netlist({"ADC1_CH5": ["U1.10", "R1.1"]}, pins=pins), table)
    assert [d["function"] for d in sk["derived"]] == ["ADC1_IN5"]


# --------------------------------------------------------------------------
# which way a CAN or SPI data line runs
# --------------------------------------------------------------------------

def _tja(txd: str, rxd: str) -> tuple:
    return part("U2", "TJA1051T", "Interface_CAN_LIN", {
        "1": ("TXD", "input", txd), "4": ("RXD", "output", rxd)})


def test_a_can_net_named_from_the_transceiver_s_side_is_not_crossed():
    sk, check = _skeleton(_chip("ESP32-C3-MINI-1", {"IO3": "CAN_RX", "IO8": "CAN_TX"},
                                _tja("CAN_RX", "CAN_TX")))
    assert {d["name"]: d["dts"] for d in sk["derived"]} == {
        "IO3": "TWAI_TX_GPIO3", "IO8": "TWAI_RX_GPIO8"}
    basis = {r["name"]: r["basis"] for r in check["pins"]}
    assert "direction from the far end (U2.1 is named TXD)" in basis["IO3"]


def test_a_can_direction_that_rests_on_the_name_says_so():
    sk, row = _row(_chip("ESP32-C3-MINI-1", {"IO8": "CAN_TX"}), "IO8")
    assert [d["function"] for d in sk["derived"]] == ["TWAI_TX"]
    assert "this pin can carry CAN RX and TX; no far-end pin name confirms it" in row["basis"]
    assert "only CAN RX/TX function" not in row["basis"]


def test_a_can_far_end_that_contradicts_or_disagrees_is_a_todo():
    # the net spells the chip's own function, and ends on the other pin
    sk, _ = _skeleton(_chip("ESP32-C3-MINI-1", {"IO8": "TWAI_TX"}, _tja("x", "TWAI_TX")))
    assert sk["derived"] == []
    assert "says TX and the far end says RX (U2.4 is named RXD)" in _todo(sk, "IO8")
    # one net on both pins of the transceiver
    sk, _ = _skeleton(_chip("ESP32-C3-MINI-1", {"IO8": "CAN_TX"}, _tja("CAN_TX", "CAN_TX")))
    assert sk["derived"] == [] and "disagree on the direction" in _todo(sk, "IO8")


def test_the_d_and_r_pins_count_only_on_a_can_part():
    """SN65HVD230: ``D`` is the driver's input. On a MOSFET it is the drain."""
    d = {"1": ("D", "input", "CAN_RX")}
    nets = {"IO3": "CAN_RX"}
    sk, _ = _skeleton(_chip("ESP32-C3-MINI-1", nets, part(
        "U2", "SN65HVD230", "Interface_CAN_LIN", d)))
    assert [x["function"] for x in sk["derived"]] == ["TWAI_TX"]
    sk, _ = _skeleton(_chip("ESP32-C3-MINI-1", nets, part("Q1", "2N7002", "Transistor_FET", d)))
    assert [x["function"] for x in sk["derived"]] == ["TWAI_RX"]


@pytest.mark.parametrize(("chip", "pin"), [("ESP32-C3-MINI-1", "IO2"), ("RP2040", "GPIO0"),
                                           ("nRF52832-QFAA", "P0.06")])
def test_a_miso_net_on_a_flash_s_data_input_is_a_todo(chip, pin):
    net = "SPI0_MISO" if chip != "ESP32-C3-MINI-1" else "SPI2_MISO"
    lib = {"R": "MCU_RaspberryPi", "n": "MCU_Nordic"}.get(chip[0], "RF_Module")

    def build(name: str) -> dict:
        nl = _chip(chip, {pin: net}, part("U3", "W25Q16", "Memory_Flash", {
            "5": (name, "bidirectional", net)}), lib=lib)
        pm = PM.build_pin_map(nl)
        table = (MX.PF.nordic_table(pm["mcus"][0]) if chip[0] == "n" else None)
        return Z.zephyr_skeleton(pm["mcus"][0], pm, board="brd", table=table)

    sk = build("DI/IO_{0}")
    assert sk["derived"] == []
    assert "says MISO and the far end says MOSI (U3.5 is named DI/IO_{0})" in _todo(sk, pin)
    assert [d["signal"] for d in build("DO/IO_{1}")["derived"]] == ["miso"]
    assert [d["signal"] for d in build("SDI/SDO")["derived"]] == ["miso"]   # says nothing


def test_an_spi_direction_on_a_matrix_names_its_evidence():
    _, row = _row(esp32(), "IO19")
    assert "direction from the net name" in row["basis"] and "U4.3 is named SDO" in row["basis"]
    _, row = _row(_chip("ESP32-C3-MINI-1", {"IO2": "SPI2_MISO"}), "IO2")
    assert "no far-end pin name confirms it" in row["basis"]
    _, row = _row(rp2040(), "GPIO16")                       # the pin fixes it there
    assert "direction" not in row["basis"]


def test_the_far_end_is_read_through_a_series_resistor():
    nl = _chip("ESP32-C3-MINI-1", {"IO8": "CAN_TX"}, _tja("x", "XCVR_R"), part(
        "R7", "22", "Device", {"1": ("", "passive", "CAN_TX"), "2": ("", "passive", "XCVR_R")}))
    sk, row = _row(nl, "IO8")
    assert [d["function"] for d in sk["derived"]] == ["TWAI_RX"]
    assert "U2.4 is named RXD, through R7" in row["basis"]


# --------------------------------------------------------------------------
# the build target
# --------------------------------------------------------------------------

_YML = """\
family:
  - name: nordic_nrf
    series:
      - name: nrf52
        socs:
          - name: nrf52840
      - name: nrf53
        socs:
          - name: nrf5340
            cpuclusters:
              - name: cpuapp
              - name: cpunet
"""


def _nrf(value: str, tree=None) -> dict:
    pm = PM.build_pin_map(_chip(value, {"P0.06": "LED"}, lib="MCU_Nordic"))
    return Z.zephyr_skeleton(pm["mcus"][0], pm, board="brd", tree=tree)


@pytest.mark.parametrize("with_tree", [False, True])
def test_a_part_with_two_cpu_clusters_has_no_build_target(with_tree, tmp_path):
    tree = None
    if with_tree:
        z = _mini_tree(tmp_path)
        (z / "soc/nordic").mkdir(parents=True)
        (z / "soc/nordic/soc.yml").write_text(_YML)
        tree = ZV.find_tree(z)
    sk = _nrf("nRF5340-QKAA", tree)
    assert sk["build_target"] is None
    assert "brd/nrf5340/cpuapp or brd/nrf5340/cpunet" in sk["build_target_todo"]
    yml = " ".join(_file(sk, "board.yml").replace("#", " ").split())
    assert "TODO: nrf5340 has 2 CPU clusters" in yml
    sk = _nrf("nRF52840-QIAA", tree)
    assert sk["build_target"] == "brd" and "build_target_todo" not in sk


def test_the_workspace_s_own_soc_yml_wins(tmp_path):
    z = _mini_tree(tmp_path)
    (z / "soc/nordic").mkdir(parents=True)
    (z / "soc/nordic/soc.yml").write_text(_YML.replace("              - name: cpunet\n", ""))
    assert _nrf("nRF5340-QKAA", ZV.find_tree(z))["build_target"] == "brd/nrf5340/cpuapp"


def test_a_dual_core_stm32_has_no_build_target():
    pm = PM.build_pin_map(_chip("STM32H747XIHx", {"PA5": "LED"}, lib="MCU_ST_STM32H7"))
    sk = Z.zephyr_skeleton(pm["mcus"][0], pm, board="brd")
    assert sk["build_target"] is None
    assert "brd/stm32h747xx/m7 or brd/stm32h747xx/m4" in sk["build_target_todo"]
