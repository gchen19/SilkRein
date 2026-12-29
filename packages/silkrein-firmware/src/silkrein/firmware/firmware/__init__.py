"""Firmware handoff (SR-2585) — what the finished schematic tells the firmware.

``pin_map`` reads the MCU pin assignment out of KiCad's own netlist of the
schematic. ``pin_functions`` holds the per-MCU pin-function tables and their
provenance (SR-2586), and ``pinmux`` checks an assignment against one.

The Zephyr board skeleton (SR-2585, SR-2597) is five modules: ``zephyr`` reads
net and pin names, ``series_walk`` finds what is past a series resistor,
``zephyr_derive`` decides which pins are settled (it asks ``pinmux``, so the
skeleton and ``check_pinmux`` cannot disagree), ``zephyr_vendor`` reads the
vendor's spellings out of a Zephyr checkout, and ``zephyr_board`` writes the
files.

``sheet_facts`` (active level, pull resistor, LED, switch) and ``bus_devices``
(the parts on an I2C or SPI bus) are read once for the Zephyr skeleton
(``zephyr_lines``) and the Linux overlay (``pin_map_dts``) (#710).
"""
from silkrein.firmware.firmware.pin_map import (
    PinMapError,
    build_pin_map,
    classify_mcu,
    export_pin_map,
    load_netlist,
    parse_netlist_xml,
    pin_map_csv,
)
from silkrein.firmware.firmware.pinmux import check_pinmux
from silkrein.firmware.firmware.zephyr import ZEPHYR_FAMILIES, zephyr_skeleton
from silkrein.parts.firmware.pin_functions import (
    PinFunctionTable,
    load_pin_data,
    symbol_alternates,
)

__all__ = [
    "ZEPHYR_FAMILIES", "PinFunctionTable", "PinMapError", "build_pin_map",
    "check_pinmux", "classify_mcu", "export_pin_map", "load_netlist",
    "load_pin_data", "parse_netlist_xml", "pin_map_csv", "symbol_alternates",
    "zephyr_skeleton",
]
