"""The types a downloaded symbol's names settle, held against KiCad's own (#574).

A wrong type is worse than ``unspecified``: a supply input called an output hides a
rail nobody drives, and reports the circuit that drives it.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest
from silkrein.parts.symbols import settle_adopted_symbol_types
from silkrein.parts.symbols.adopted_types import confident_type_by_name
from silkrein.parts.symbols.library_text import _scan, extract_symbol_blocks, read_library
from silkrein.parts.symbols.symbol_pins import expand_pin_number, iter_pin_texts

from ._stock_extraction import STOCK_SYMBOLS as STOCK

needs_stock = pytest.mark.skipif(not STOCK.is_dir(), reason="needs KiCad's symbol libraries")


@pytest.mark.parametrize(
    "names, expected",
    [
        (
            "VCC GND OUT1 FAULT EN SDA D3 NC SDO",
            {"VCC": "power_in", "GND": "power_in", "EN": "input", "SDA": "bidirectional",
             "NC": "no_connect"},
        ),
        # TPA3116: PVCC is the supply of the output stage
        ("PVCC AVCC GND GVDD SDZ OUTPL", {"PVCC": "power_in", "AVCC": "power_in",
                                          "GND": "power_in"}),
        # CP2102N: 5 V goes in at VREGIN, and VDD is what comes out
        ("VREGIN VDD VBUS GND RTS TXD", {"VREGIN": "power_in", "GND": "power_in"}),
        ("VL V+ V- GND IN1 S1 D1", {"V+": "power_in", "V-": "power_in", "GND": "power_in"}),
        ("GND IN1 IN2 ILIM VM OUT1 OUT2", {"GND": "power_in"}),
        ("STAT VSS V_{BAT} V_{DD} PROG", {"VSS": "power_in"}),
        # RS-232: V+ and V- come from the charge pump
        ("C1+ C1- V+ V- VCC GND", {"VCC": "power_in", "GND": "power_in"}),
        ("VIN GND EN SW FB BST", {"VIN": "power_in", "GND": "power_in", "EN": "input"}),
        ("VIN GND VOUT EN ADJ", {"VIN": "power_in", "GND": "power_in", "VOUT": "power_out",
                                 "EN": "input"}),
        # the pins of a small regulator, a load switch and an RF filter alike
        ("IN GND OUT EN", {"GND": "power_in", "EN": "input"}),
        ("PG1 PG2 VDD GND", {"VDD": "power_in", "GND": "power_in"}),
        ("CS SCK MISO MOSI VDD VSS", {"CS": "input", "SCK": "input", "VDD": "power_in",
                                      "VSS": "power_in"}),
        ("G D S", {"G": "input", "D": "passive", "S": "passive"}),
        # a trailing "#" is the bar over an active-low name (#809)
        ("OE# CE# WE# A0 VDD GND", {"OE#": "input", "CE#": "input", "WE#": "input",
                                    "VDD": "power_in", "GND": "power_in"}),
        ("A K NC", {"A": "passive", "K": "passive", "NC": "no_connect"}),
        ("SDI/SDA NC/GND ~{WP}/SIO2", {}),
    ],
)  # fmt: skip
def test_only_names_that_mean_one_thing_are_settled(names: str, expected: dict[str, str]):
    every = names.split()
    got = {n: t for n in every if (t := confident_type_by_name(n, every))}
    assert got == expected


def test_an_unnamed_pin_of_a_transistor_stays_open():
    assert confident_type_by_name("", ["", "A", "K"]) is None


def _stock_pins(library: Path) -> dict[str, list[tuple[str, str]]]:
    """Symbol -> (name, type) of each pin; derived symbols repeat their parent's."""
    text = read_library(library)
    out = {}
    for symbol, start, end in _scan(text).symbols:
        pins = {
            n: (p.name, p.electrical_type)
            for p in iter_pin_texts(text, start, end)
            for n in expand_pin_number(p.number)
        }
        if pins:
            out[symbol] = list(pins.values())
    return out


_DRIVES = {"output", "power_out", "open_collector", "open_emitter", "tri_state"}


@needs_stock
@pytest.mark.skipif(not (STOCK / "74xx.kicad_sym").is_file(), reason="libraries are not files")
def test_kicads_own_library_agrees():
    """Every library but the connectors and the processors (whose thousands of port pins
    would drown the rest): 6,111 symbols. Before the rules were a list of settled names
    4,259 pins were typed otherwise than KiCad types them, now 477."""
    tally: Counter[str] = Counter()
    for path in sorted(STOCK.glob("*.kicad_sym")):
        if path.stem.startswith((
                "Connector", "power", "Graphic", "Mechanical", "Simulation",
                "MCU", "DSP", "FPGA", "CPU")):  # fmt: skip
            continue
        for pins in _stock_pins(path).values():
            names = [n for n, _ in pins]
            settled = {n: confident_type_by_name(n, names) for n in names}
            stated = set(pins)
            for name, kicad in pins:
                ours = settled[name]
                if ours is None or kicad == "unspecified":
                    tally["open"] += 1
                elif ours == kicad:
                    tally["right"] += 1
                # KiCad draws the second and later pins of a stack as passive.
                elif not (kicad == "passive" and (name, ours) in stated):
                    tally["wrong"] += 1
                    tally["false driver"] += ours in _DRIVES and kicad not in _DRIVES
                    tally["false demand"] += (
                        ours in ("input", "power_in") and kicad in _DRIVES)  # fmt: skip
    # Room for another KiCad release; the installed one gives 477 / 1 / 30 / 17,122.
    assert tally["wrong"] <= 520, tally
    assert tally["false driver"] <= 3, tally
    assert tally["false demand"] <= 40, tally
    assert tally["right"] >= 16_000, tally


def adopted(library: str, name: str, tmp_path: Path) -> Path:
    """KiCad's symbol as LCSC would send it, every type ``unspecified``, then settled."""
    text = (STOCK / f"{library}.kicad_sym").read_text(encoding="utf-8")
    block = re.sub(r"\(pin [a-z_]+ ", "(pin unspecified ", extract_symbol_blocks(text)[name])
    path = tmp_path / f"{name}.kicad_sym"
    path.write_text(
        f'(kicad_symbol_lib (version 20251024) (generator "t") (generator_version "10.0")\n'
        f"{block}\n)",
        encoding="utf-8",
    )
    settle_adopted_symbol_types(path)
    return path
