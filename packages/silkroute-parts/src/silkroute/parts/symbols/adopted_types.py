"""Give a downloaded symbol the pin types its names settle (#574).

Symbols adopted from LCSC / EasyEDA carry ``unspecified`` on almost every pin, so
ERC can report neither a missing supply nor two shorted outputs. This rewrites
only pins that say ``unspecified``, and only by names that mean one thing on every
part, or on every part with the neighbours the rule asks for. Any other pin keeps
``unspecified``, which ERC warns about: a wrong type is silent, or worse, an error
on a correct circuit.

The rules were measured against KiCad's own types over its whole library.
``test_adopted_symbol_types_574.py`` repeats that. Names left out on purpose:

* SDO, MISO, TDO: tri-state on a shared bus, so "output" reports a correct one.
* SW, LX, OUT: push-pull, open-drain or a rail, depending on the part.
* VBAT, VBUS, VS, VREF, VL: an input on some parts and an output on others.
* EP, SS, BST, COMP: KiCad itself does not agree with itself.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path

from silkroute.parts.symbols.library_text import (
    SymbolLibraryMergeError,
    _scan,
    read_library,
    write_library,
)
from silkroute.parts.symbols.pin_functions import (
    PartNames,
    PinElectricalType,
    is_terminal_name,
    name_segments,
    part_names,
)
from silkroute.parts.symbols.symbol_pins import iter_pin_texts


def _has(pattern: str) -> Callable[[PartNames], bool]:
    rx = re.compile(pattern)
    return lambda part: part.any(rx)


_regulates = _has(r"SW\d*|LX\d*|PH|V_?OUT\w*|OUT|FB\d?|BOOT|BST")
_makes_a_rail = _has(r"[+\-]VOUT\d?")
_PORT_PIN = re.compile(r"P[A-K]\d+|PT[A-E]\d+")
_REGULATOR_PIN = re.compile(
    r"V?IN|V?OUT|[AP]?GND|VSS|EN|CE|N?SHDN|ON/?OFF|N?\.?C\.?|NR|BP|BYP(ASS)?|FB|ADJ|SENSE|SNS"
    r"|SS|PG|PGOOD|POK|EP|EPAD|PAD|TAB")
_REGULATOR_ONLY = re.compile(r"VOUT|FB|ADJ|NR|BP|BYP(ASS)?|SENSE|SNS")
_powered = _has(r"[ADP]?V(DD|CC)[A-Z0-9]*|V\+|VIN|VBUS|VS|VM")
# What a chip that makes its own VCC, VDD or V- has: a higher input, a charge pump.
_higher_input = _has(
    r"P?VIN\w*|PVDD\w*|V?REG_?IN|IN|VBUS\w*|V?BAT[TP+]?\w*|VM\w*|VS\d?|VBB\w*|VPP|VSYS|V?HV\w*|DCIN"
    r"|\+?VSUP\w*|BIAS|EXTVCC|DRAIN|SW\d*|LX\d*|PH(ASE)?\d*|V_?OUT\w*|VISO\w*|VREG\w*|V?LDO\w*")
_charge_pump = _has(r"C\d?[+\-]|C(AP|P)?\d?[+\-PN]|CP?\d[AB+\-PN]|V?OUT|VISO\w*")
_spi = _has(r"SDI|SDO|MOSI|MISO|DIN|DOUT|SI|SO|SDATA|DI|DO|SDIO")
_chip_select = _has(r"N?CS|CSN|CSB|SYNC|SS|NSS|LE|LATCH|CE")
_isolated = _has(r"VISO\w*|V_?ISO\w*|VDDISO|VCC2|VOUT\w*|[+\-]VOUT\w*")

_Guard = Callable[[PartNames], bool]


def _many_ports(part: PartNames) -> bool:
    """A microcontroller. Two regulators' power-goods are PG1 and PG2 as well."""
    return sum(_PORT_PIN.fullmatch(n) is not None for n in part.names) >= 6


def _many_gpios(part: PartNames) -> bool:
    return sum(n.startswith("GPIO") for n in part.names) >= 4


def _takes_its_supply(part: PartNames) -> bool:
    """VCC comes from outside. With a VIN beside it the chip may make it; a
    microcontroller's VBAT is no such input."""
    return _many_ports(part) or not _higher_input(part)


def _linear_regulator(part: PartNames) -> bool:
    """IN, GND and OUT with nothing but regulator pins: no FLG, no TEMP, no ILIM. One
    pin must say regulator: IN, OUT, GND and EN are also a load switch or an RF filter."""
    return part.linear_regulator and part.all(_REGULATOR_PIN) and part.any(_REGULATOR_ONLY)


def _not(*guards: _Guard) -> _Guard:
    return lambda part: not any(g(part) for g in guards)


_RULES: tuple[tuple[re.Pattern[str], PinElectricalType, _Guard | None], ...] = tuple(
    (re.compile(rx), etype, guard) for rx, etype, guard in (
        # rails
        (r"[ADPS]?GND[AD1]?|[AD]?VSS[AD\d]?|GND(A|D|IO|PAD)", "power_in", None),
        (r"GND2", "power_in", _not(_isolated)),
        (r"V-|VEE", "power_in", _not(_charge_pump)),
        (r"[AD]?V(DD|CC)[AD]?|[AD]VDD\d?|V(DD|CC)IO\d?|IOVDD|V(DD|CC)Q|VCCINT|VCCAUX|VCCO\w*",
         "power_in", _takes_its_supply),
        (r"V\+", "power_in", _not(_higher_input, _charge_pump)),
        (r"V(DD|SS)(USB|SMPS|LDO)|VBAT", "power_in", _many_ports),
        (r"PVIN\d?|PVDD\w?|PVCC|V?REG_?IN", "power_in", None),
        (r"VIN", "power_in", _regulates),
        (r"[+\-]VIN", "power_in", _makes_a_rail),
        (r"[+\-]VOUT\d?", "power_out", None),
        (r"V?IN", "power_in", _linear_regulator),
        (r"V?OUT", "power_out", _linear_regulator),
        # inputs
        (r"NRST|BOOT0|WE|LE|WDI|N?MR|LDAC|VFB_?SMPS|N?SHDN|N?OE\d?|N?CE\d?", "input", None),
        (r"EN\d?|ENABLE", "input", None),
        (r"N?CS|CSN|CSB", "input", _spi),
        (r"SCLK|SCK|SDI|DIN", "input", _chip_select),
        (r"XTAL1", "input", None),
        # both ways
        (r"SDA|SWDIO|CAN[HL]|USB_?D[PM+\-]", "bidirectional", None),
        (r"D[+\-]", "bidirectional", _powered),
        (r"P[A-K]\d+|PT[A-E]\d+", "bidirectional", _many_ports),
        (r"GPIO_?\d+", "bidirectional", _many_gpios),
        (r"NC|N\.C\.|DNU", "no_connect", None),
    ))


@lru_cache(maxsize=4096)
def _by_segment(segment: str, part: PartNames) -> PinElectricalType | None:
    return next((etype for rx, etype, guard in _RULES
                 if rx.fullmatch(segment) and (guard is None or guard(part))), None)


def confident_type_by_name(
    name: str, all_names: Iterable[str],
) -> PinElectricalType | None:
    """The type the names of a part settle for one pin, or None."""
    part = part_names(all_names)
    if not name.strip():
        return None
    if part.discrete and is_terminal_name(name):
        return part.terminal_type(name)
    types = {_by_segment(s, part) for s in name_segments(name)}
    return types.pop() if len(types) == 1 else None


_DRIVERS = ("power_out", "output")


def settle_adopted_symbol_types(sym_path: Path | str) -> dict:
    """Rewrite the settled ``unspecified`` pins of ``sym_path`` in place.

    The file must be our own copy; nothing but the type words changes, and a file
    with nothing to settle is not written. Returns ``{"typed", "inferred",
    "unspecified", "changes"}``: pins that already had a type, pins given one,
    pins left as they were, and ``{number, name, from, to}`` for each change.

    ``ValueError`` when the file is not a whole symbol library.
    """
    path = Path(sym_path)
    text = read_library(path)
    scan = _scan(text)
    if scan.error:
        msg = f"{path}: {scan.error}"
        raise SymbolLibraryMergeError(msg)

    typed = left = 0
    changes: list[dict[str, str]] = []
    edits: list[tuple[int, int, str]] = []
    for _, start, end in scan.symbols:
        pins = list(iter_pin_texts(text, start, end))
        names = [p.name for p in pins]
        # Pins of one name are one node: a second driver on it is a false short.
        driven = {p.name: p.number for p in pins if p.electrical_type in _DRIVERS}
        for pin in pins:
            if pin.electrical_type != "unspecified":
                typed += 1
                continue
            new = confident_type_by_name(pin.name, names)
            if new is None:
                left += 1
                continue
            if new in _DRIVERS:
                new = "passive" if driven.setdefault(pin.name, pin.number) != pin.number else new
            edits.append((pin.type_start, pin.type_end, new))
            changes.append({"number": pin.number, "name": pin.name,
                            "from": "unspecified", "to": new})

    for start, end, new in reversed(edits):
        text = text[:start] + new + text[end:]
    if edits:
        write_library(path, text)
    return {"typed": typed, "inferred": len(changes), "unspecified": left, "changes": changes}


__all__ = ["confident_type_by_name", "settle_adopted_symbol_types"]
