"""#710 — a refused board says which MCU families are supported, and names an
application processor as recognised but not covered. Also: the two pin-name
spellings (``GPIO26_ADC0``, ``RB15``) reach the C header."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from silkrein.firmware.firmware import pin_map as PM
from silkrein.firmware.firmware.pin_groups import gpio_coords, group_pins
from silkrein.firmware.firmware.pin_map_c import c_header
from silkrein.firmware.firmware.processors import processor_name
from silkrein.firmware.firmware.rp2040_functions import builtin_table
from silkrein.firmware.firmware.zephyr_flat import gpio_number

from ._stock_extraction import STOCK_SYMBOLS

SYMBOLS = STOCK_SYMBOLS


def _netlist(value, lib="custom", names=(), part=None):
    names = list(names) or [f"B{i}" for i in range(60)]
    part = part or value
    return {
        "components": {"U1": {"value": value, "lib": lib, "part": part,
                              "description": "", "keywords": ""}},
        "libparts": {(lib, part): [{"num": str(i), "name": n, "type": "bidirectional"}
                                   for i, n in enumerate(names, 1)]},
        "nets": {f"NET_{i}": [{"ref": "U1", "pin": str(i), "pinfunction": "",
                               "pintype": "bidirectional"}]
                 for i in range(1, len(names) + 1)},
    }


@pytest.mark.parametrize("ref", ["U1", None], ids=["named", "sheet"])
@pytest.mark.parametrize(("value", "line"), [
    ("AM3358BZCZ100", "TI AM335x"),
    ("OSD3358-512M-BSM", "TI AM335x"),
    ("MCIMX6Y2CVM08AB", "NXP i.MX 6/7/8/9"),
    ("MIMX8MM6DVTLZAA", "NXP i.MX 6/7/8/9"),
    ("i.MX 8M Plus", "NXP i.MX 6/7/8/9"),
    ("RK3566", "Rockchip RK3xxx"),
    ("Allwinner H3", "Allwinner"),
    ("V3s", "Allwinner"),
    ("CM4", "Raspberry Pi board or Compute Module"),
    ("CM4104032", "Raspberry Pi board or Compute Module"),
    ("RPi_CM4", "Raspberry Pi board or Compute Module"),
    ("RPi 4B", "Raspberry Pi board or Compute Module"),
    ("Raspberry_Pi_4", "Raspberry Pi board or Compute Module"),
])
def test_a_processor_is_named_as_recognised_but_not_covered(value, line, ref):
    with pytest.raises(PM.PinMapError) as e:
        PM.build_pin_map(_netlist(value), ref=ref)
    msg = str(e.value)
    assert (f"U1 ({value}) is recognised as an application processor ({line}), "
            "which is not covered") in msg
    assert "Supported:" in msg


@pytest.mark.parametrize("ref", ["U1", None], ids=["named", "sheet"])
def test_a_refusal_lists_every_supported_family(ref, monkeypatch):
    # an added family shows up without anybody editing the message
    monkeypatch.setattr(PM, "_FAMILY_PATTERNS", (
        *PM._FAMILY_PATTERNS, ("newfam", PM.re.compile("NEWFAM"))))
    with pytest.raises(PM.PinMapError) as e:
        PM.build_pin_map(_netlist("LM358"), ref=ref)
    msg = str(e.value)
    listed = msg.split("of the families ")[1].split(";")[0].split(", ")
    assert listed == [family for family, _rx in PM._FAMILY_PATTERNS]
    assert "stm32" in listed and "newfam" in listed
    assert "MCU_ library" in msg and "application processor" not in msg


@pytest.mark.parametrize(("value", "pins"), [
    ("IMX708", 60), ("IMX219", 60),          # Sony image sensors
    ("CM1213A-01SO", 60), ("CM1624", 60),    # ESD arrays
    ("H3", 1), ("CM4", 2),                   # a mounting hole, a 2-pin part
    ("A4950E", 60), ("RK808", 60), ("AM26LS31CN", 60),
    ("Raspberry Pi Pico", 60), ("RPi_Pico", 60), ("RPIX", 60), ("LM358", 60),
])
def test_other_parts_are_not_taken_for_a_processor(value, pins):
    comp = {"value": value, "part": value, "description": "Raspberry Pi CM4 carrier"}
    assert processor_name(comp, [{}] * pins) is None


def test_a_supported_mcu_is_still_exported():
    pm = PM.build_pin_map(_netlist("RP2040", names=["GPIO5"]))
    assert [m["family"] for m in pm["mcus"]] == ["rp2"]


@pytest.mark.parametrize("n", range(26, 30))
def test_rp2040_adc_pins_agree_between_the_two_readers(n):
    name = f"GPIO{n}_ADC{n - 26}"
    assert gpio_coords("rp2", name)["number"] == n
    assert gpio_number({"family": "rp2"}, name) == n


@pytest.mark.parametrize(("value", "lib", "names", "pins"), [
    ("RP2040", "custom", ["GPIO26_ADC0", "GPIO29_ADC3"], [26, 29]),
    ("RP2350A", "custom", ["GPIO26_ADC0", "GPIO29_ADC3"], [26, 29]),
    ("RaspberryPi_Pico", "MCU_Module", ["GPIO5", "GPIO28_ADC2"], [5, 28]),
    ("PIC32MX250F128B", "MCU_Microchip_PIC32", ["RA0", "RB10/PGED2", "RB15"], [0, 10, 15]),
])
def test_the_c_header_defines_the_pin(value, lib, names, pins):
    pm = PM.build_pin_map(_netlist(value, lib, names))
    (mcu,) = pm["mcus"]
    text, _rows = c_header("board", [{**mcu, **group_pins(mcu, pm, builtin_table(mcu))}])
    got = [int(m) for m in re.findall(r"^#define \w+_NET_\d+_PIN +(\d+)", text, re.MULTILINE)]
    assert got == pins


@pytest.mark.skipif(shutil.which("kicad-cli") is None
                    or not (SYMBOLS / "MCU_Module.kicad_sym").exists(),
                    reason="KiCad's stock symbols are not installed")
def test_every_stock_pico_and_pic_port_pin_has_coordinates():
    pico = (SYMBOLS / "MCU_Module.kicad_sym").read_text(encoding="utf-8")
    adc = set(re.findall(r'\(name "(GPIO\d+_ADC\d)"', pico))
    assert adc and all(gpio_coords("other", n) for n in adc)
    for lib in ("MCU_Microchip_PIC24", "MCU_Microchip_PIC32"):
        text = (SYMBOLS / f"{lib}.kicad_sym").read_text(encoding="utf-8")
        names = set(re.findall(r'\(name "(R[A-K]\d{2}(?:/[^"]*)?)"', text))
        assert names and all(gpio_coords("pic", n) for n in names)
