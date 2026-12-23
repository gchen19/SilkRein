"""#465 — the devicetree text of the RP2040 / ESP32 skeleton that differs from
the STM32 one (:mod:`zephyr_board` writes the shared parts).

* ``<board>-pinctrl.dtsi``: one ``<periph>_default`` node per derived
  peripheral, its macros grouped by pad setting. The settings follow Zephyr's
  own boards (``boards/raspberrypi/rpi_pico``, ``boards/espressif/``). Known
  differences: an ESP32 input-only pin has no pull resistor, so none is asked
  for; an RP2040 ADC pad keeps its digital input off, as the RP2040 datasheet
  asks (section 4.9); SPI MOSI has no ``output-low`` (``esp32_devkitc`` and
  other boards set it) and LEDC no ``output-enable`` (``esp_wrover_kit`` sets
  it), since the peripheral drives both pins. Not compared on hardware.
* ``chosen``, ``&flash0`` and its partitions, ``&gpio0`` / ``&gpio1``.
* PWM, ADC and CAN nodes.
* the limits of the pins in use: strapping, USB, flash.
"""
from __future__ import annotations

from silkrein.firmware.firmware import esp32_matrix
from silkrein.firmware.firmware import zephyr as Z
from silkrein.firmware.firmware.zephyr_flash import crystal, partitions_file
from silkrein.firmware.firmware.zephyr_flat import gpio_number

__all__ = ["after_root", "chosen", "defconfig", "includes", "kconfig_board", "kconfig_defaults",
           "nodes", "pinctrl", "serial_extra"]


def _block(text: str, indent: str = "") -> list[str]:
    from silkrein.firmware.firmware.zephyr_board import _block as block
    return block(text, indent)


def _on_nets(ds: list, parts: dict, indent: str) -> list[str]:
    from silkrein.firmware.firmware.zephyr_periph import _on_nets as on_nets
    return on_nets(ds, parts, indent)


def _note(d: dict) -> str:
    return f"pin {d['pin']} {Z._c(d['name'])}, net {Z._c(d['net'])}"


# --------------------------------------------------------------------------
# <board>-pinctrl.dtsi
# --------------------------------------------------------------------------

def _pad(family: str, d: dict) -> tuple[str, ...]:
    """The pad properties for one derived pin."""
    kind, signal = d.get("kind"), d["signal"]
    if kind is not None:          # PWM, ADC and CAN pads need no property
        return ()
    if family == "rp2":
        if signal in ("sda", "scl"):
            return ("input-enable", "input-schmitt-enable")
        return ("input-enable",) if signal in ("rx", "cts", "miso") else ()
    if signal in ("sda", "scl"):
        return ("bias-pull-up", "drive-open-drain", "output-high")
    if signal == "tx":
        return ("output-high",)
    gpio = 32 * int(d["gpio"][0]) + d["gpio"][1]
    pulls = signal == "rx" and gpio not in esp32_matrix.CHIPS[d["chip"]].input_only
    return ("bias-pull-up",) if pulls else ()


def _muxed(groups: dict[str, list]) -> dict[str, list]:
    """The peripherals with pinctrl macros: all but an ESP32 ADC."""
    return {p: ds for p, ds in groups.items() if not ds[0]["dts"].startswith("&")}


def pinctrl(board: str, mcu: dict, res: dict, groups: dict[str, list]) -> str:
    header = res["facts"]["pinctrl_header"]
    L = ["/*", f" * {Z._c(board)} — pin groups for {mcu['ref']} {Z._c(mcu['value'])}",
         " * Written by SilkRein export_pin_map; the pinmux macros are the header's."]
    if not header["checked"]:
        L.append(" * NOT checked against that header: no Zephyr workspace was given.")
    L.append(" */")
    L += ([f"#include <{header['value']}>"] if header["value"] else
          _block(f"TODO: {header['todo']}"))
    L += ["", "&pinctrl {"]
    muxed = _muxed(groups)
    for periph, ds in muxed.items():
        L.append(f"\t{periph}_default: {periph}_default {{")
        by_pad: dict[tuple, list] = {}
        for d in ds:
            by_pad.setdefault(_pad(mcu["family"], d), []).append(d)
        for i, (props, members) in enumerate(by_pad.items(), 1):
            L.append(f"\t\tgroup{i} {{")
            for j, d in enumerate(members):
                lead = "\t\t\tpinmux = " if j == 0 else "\t\t\t\t "
                end = ";" if j == len(members) - 1 else ","
                L.append(f"{lead}<{d['dts']}>{end}\t/* {_note(d)} */")
            L += [f"\t\t\t{p};" for p in props]
            L.append("\t\t};")
        L.append("\t};")
    if not muxed:
        L.append(f"\t/* No pin group could be derived; see the TODO list in "
                 f"{Z._c(board)}'s .dts. */")
    return "\n".join([*L, "};", ""])


# --------------------------------------------------------------------------
# <board>.dts
# --------------------------------------------------------------------------

def includes(mcu: dict, res: dict, board: str) -> list[str]:
    L = [f'#include "{board}-pinctrl.dtsi"']
    flash = res["flash"]
    if mcu["family"] == "esp32" and flash["mbyte"] is not None:
        L.insert(0, f"#include <{partitions_file(mcu, flash['mbyte'])}>")
    return L


def chosen(mcu: dict, res: dict) -> list[str]:
    esp = mcu["family"] == "esp32"
    L = [f"\t\tzephyr,sram = &{'sram1' if esp else 'sram0'};", "\t\tzephyr,flash = &flash0;"]
    if not esp:
        L.append("\t\tzephyr,flash-controller = &ssi;")
    label = "slot0_partition" if esp else "code_partition"
    if res["flash"]["mbyte"] is None:
        return L + _block(f"TODO: zephyr,code-partition = &{label}; — the partitions need the "
                          f"flash size, see &flash0", "\t\t")
    return [*L, f"\t\tzephyr,code-partition = &{label};"]


def _flash(mcu: dict, res: dict) -> list[str]:
    flash, esp = res["flash"], mcu["family"] == "esp32"
    base = "0x0" if esp else "0x10000000"
    n = flash["mbyte"]
    if n is None:
        what = ("reg, ranges and #include <espressif/partitions_…_default_<N>M.dtsi>" if esp
                else "reg, ranges and a code partition after the 0x100 bytes of boot code")
        return [*_block(f"REQUIRED, not set: &flash0 {what} — the flash size: {flash['todo']}. "
                        f"west build stops here until it is set (export_pin_map "
                        f"placeholders=True with a Zephyr workspace writes a stand-in)"), ""]
    L = [*_block(f"{n} MB: {flash['basis']}"), "&flash0 {",
         f"\treg = <{base} DT_SIZE_M({n})>;", f"\tranges = <0x0 {base} DT_SIZE_M({n})>;"]
    if esp:
        return [*_block("GUESSED: the partition table included above is Espressif's default "
                        "layout for this size (two images, storage)"), *L, "};", ""]
    return [*L, "", "\tpartitions {", "\t\tranges;", "\t\t#address-cells = <1>;",
            "\t\t#size-cells = <1>;", "",
            "\t\t/* the boot ROM loads the second-stage boot code from the first 256 bytes */",
            "\t\tsecond_stage_bootloader: partition@0 {",
            '\t\t\tcompatible = "zephyr,mapped-partition";', "\t\t\treg = <0x0 0x100>;",
            '\t\t\tlabel = "second_stage_bootloader";', "\t\t\tread-only;", "\t\t};", "",
            "\t\t/* GUESSED: one code partition over all the rest; no storage, no second image */",
            "\t\tcode_partition: partition@100 {",
            '\t\t\tcompatible = "zephyr,mapped-partition";',
            f"\t\t\treg = <0x100 (DT_SIZE_M({n}) - 0x100)>;",
            '\t\t\tlabel = "code-partition";', "\t\t\tread-only;", "\t\t};", "\t};", "};", ""]


def _limits(mcu: dict) -> list[str]:
    """The strapping / USB / flash notes of the pins in use, one block."""
    if mcu["family"] != "esp32":
        return []
    notes = esp32_matrix.advisories(mcu)
    if not notes:
        return []
    L = ["/*", " * Pins in use that the chip also uses itself (check_pinmux lists the same):"]
    for a in notes:
        L += [f" *   {ln.strip()}" for ln in
              _wrapped(f"pin {a['pin']} {a['name']}, net {a['net']}: {a['detail']}")]
    return [*L, " */", ""]


def _wrapped(text: str) -> list[str]:
    import textwrap
    return textwrap.wrap(Z._c(text), 72, subsequent_indent="  ")


_USB = {"rp2": (("USB_DP", "USB_DM", "USB_D+", "USB_D-"), "&usbd (device mode)"),
        "esp32": ((), "&usb_serial (the USB serial port and debugger)")}


def _usb(mcu: dict) -> list[str]:
    """USB data pins on a net: a TODO, since enabling the port is a choice."""
    names, node = _USB[mcu["family"]]
    chip = esp32_matrix.chip_of(mcu)[0] if mcu["family"] == "esp32" else None
    wired = [r for r in mcu["pins"] if r["peers"] and (
        gpio_number(mcu, r["name"]) in chip.usb if chip else (r["name"] or "").upper() in names)]
    if not wired:
        return []
    said = ", ".join(f"pin {r['pin']} {r['name']} (net {r['net']})" for r in wired)
    more = " or &usb_otg" if chip and chip.name == "esp32s3" else ""
    return [*_block(f"TODO: the USB data pins are wired: {said}. {node}{more} is not enabled "
                    f"here; that is the application's choice"), ""]


def after_root(mcu: dict, res: dict) -> list[str]:
    """Between the root node and the peripherals: flash, clock, GPIO ports."""
    L = _flash(mcu, res)
    xtal = crystal(mcu, res.get("parts") or {})
    if xtal:
        L += [*_block(xtal), ""]
    ports = {"0"}
    if mcu["family"] == "esp32" and max(esp32_matrix.chip_of(mcu)[0].pads) > 31:
        ports.add("1")
    for port in sorted(ports):
        L += [f"&gpio{port} {{", '\tstatus = "okay";', "};", ""]
    return L + _limits(mcu) + _usb(mcu)


def serial_extra(periph: str, ds: list) -> list[str]:
    """What a serial node of this chip needs beyond its pins' group."""
    if ds[0]["chip"].startswith("esp32") and periph.startswith("spi"):   # not in the SoC .dtsi
        return ["\t#address-cells = <1>;", "\t#size-cells = <0>;"]
    if ds[0]["chip"] != "esp32" or not periph.startswith("i2c"):
        return []
    L = [f"\t{d['signal']}-gpios = <&gpio{d['gpio'][0]} {d['gpio'][1]} GPIO_OPEN_DRAIN>;"
         for d in ds]
    L += _block("the ESP32 has no hardware bus clear, so its driver needs both lines as GPIOs",
                "\t")
    if len(ds) != 2:
        L += _block("REQUIRED by its driver, not set: the other of sda-gpios / scl-gpios (see "
                    "the TODO list)", "\t")
    return L


def _head(periph: str) -> list[str]:
    return [f"&{periph} {{", f"\tpinctrl-0 = <&{periph}_default>;",
            '\tpinctrl-names = "default";', '\tstatus = "okay";']


def _pwm(periph: str, ds: list, parts: dict, family: str) -> list[str]:
    L = _head(periph)
    L += [f"\t/* channel {d['channel']} ({d['function']}): {_note(d)} */" for d in ds]
    chans = ", ".join(str(d["channel"]) for d in ds)
    slices: dict[int, list] = {}
    for d in ds:
        slices.setdefault(d["channel"] // 2, []).append(d)
    if family == "esp32":
        L += ["\t#address-cells = <1>;", "\t#size-cells = <0>;"]
        for d in sorted(ds, key=lambda d: d["channel"]):
            L += ["", f"\tchannel@{d['channel']} {{", f"\t\treg = <{d['channel']}>;",
                  *_block("TODO: timer = <0..3>; — channels on one timer share a period",
                          "\t\t"), "\t};"]
        L.append("")
    elif any(len(v) > 1 for v in slices.values()):
        L += _block("two channels of one slice share its period", "\t")
    L += _block(f"TODO: period and polarity are the consumer's, not the board's: "
                f"pwms = <&{periph} <channel> PWM_MSEC(<period>) PWM_POLARITY_NORMAL> "
                f"for channel {chans} — neither is in the schematic", "\t")
    return [*L, *_on_nets(ds, parts, "\t"), "};", ""]


def _adc(periph: str, ds: list, parts: dict, family: str) -> list[str]:
    L = _head(periph) if family == "rp2" else [f"&{periph} {{", '\tstatus = "okay";']
    L += ["\t#address-cells = <1>;", "\t#size-cells = <0>;"]
    if family == "esp32" and periph == "adc1":
        L += _block("ADC unit 2 is shared with the Wi-Fi driver; prefer unit 1 when the "
                    "application uses Wi-Fi", "\t")
    for d in sorted(ds, key=lambda d: d["channel"]):
        L += ["", f"\tchannel@{d['channel']} {{", f"\t\treg = <{d['channel']}>;",
              *_block(f"TODO: zephyr,gain, zephyr,reference, zephyr,acquisition-time "
                      f"(required) and zephyr,resolution — {d['function']}, {_note(d)}; what "
                      f"is connected says nothing about them", "\t\t"), "\t};"]
    return [*L, *_on_nets(ds, parts, "\t"), "};", ""]


def _can(periph: str, ds: list, parts: dict, _family: str) -> list[str]:
    L = _head(periph)
    L += [f"\t/* {d['function']}: {_note(d)} */" for d in ds]
    have = {d["signal"] for d in ds}
    if have != {"rx", "tx"}:
        L += _block(f"TODO: {', '.join(sorted({'rx', 'tx'} - have)).upper()} was not derived "
                    f"(see the TODO list); a CAN controller needs both pins", "\t")
    L += _block("TODO: bitrate = <N>; is not in the schematic; and phys = <&transceiver> if "
                "the transceiver has a standby or enable pin", "\t")
    return [*L, *_on_nets(ds, parts, "\t"), "};", ""]


_WRITERS = {"pwm": _pwm, "adc": _adc, "can": _can}


def nodes(groups: dict[str, list], parts: dict, family: str) -> list[str]:
    L: list[str] = []
    for periph in sorted(groups):
        L += _WRITERS[groups[periph][0]["kind"]](periph, groups[periph], parts, family)
    return L


# --------------------------------------------------------------------------
# Kconfig
# --------------------------------------------------------------------------

def kconfig_board(board: str, res: dict) -> str:
    """The body of the board's ``Kconfig``: the RP2040's second-stage boot
    code, which has to match the flash chip; the kernel heap Espressif's HAL
    allocates from, without which no image links."""
    stage = res["flash"]["second_stage"]
    if stage is None:
        return "\n".join(["config HEAP_MEM_POOL_ADD_SIZE_BOARD", "\tint",
                          "\t# Espressif's HAL uses the kernel heap; 4096 is what Zephyr's own",
                          "\t# Espressif boards add, not a figure for this board",
                          "\tdefault 4096", ""])
    symbol, why = stage
    return "\n".join([f"config BOARD_{board.upper()}",
                      *[f"\t# {ln}" for ln in _wrapped(why)], f"\tselect {symbol}", ""])


def kconfig_defaults(board: str) -> str:
    """The body of an RP2040 board's ``Kconfig.defconfig``. The I2C driver
    counts SCL in cycles of this figure and its own default is 32, which on a
    125 MHz clock makes a 100 kHz bus run at about 434 kHz."""
    return "\n".join([
        f"if BOARD_{board.upper()}", "", "if I2C_DW", "",
        "# MHz of the clock the I2C units run from: clk_sys, 125 MHz in Zephyr's",
        "# rp2040.dtsi. Change it with that clock. The driver's own default is 32.",
        "config I2C_DW_CLOCK_SPEED", "\tdefault 125", "", "endif # I2C_DW", "",
        f"endif # BOARD_{board.upper()}", ""])


def defconfig(res: dict) -> list[str]:
    """What an RP2040 image needs besides GPIO and serial: to be linked after
    the boot code. An ESP32's code partition is Zephyr's default there."""
    if res["family"] != "rp2":
        return []
    clocks = ["# the RP2040's drivers take their clock and reset line from these",
              "CONFIG_CLOCK_CONTROL=y", "CONFIG_RESET=y"]
    if res["flash"]["mbyte"] is None:
        return [*clocks,
                "# TODO: CONFIG_USE_DT_CODE_PARTITION=y once &flash0 has its partitions"]
    return [*clocks, "# link the image after the 0x100 bytes of boot code",
            "CONFIG_USE_DT_CODE_PARTITION=y",
            "# the RP2040 boot ROM takes UF2 files over USB", "CONFIG_BUILD_OUTPUT_UF2=y"]
