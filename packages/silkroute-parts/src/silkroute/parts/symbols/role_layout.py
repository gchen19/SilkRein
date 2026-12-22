"""Regulators and converters drawn by pin role (#574).

A buck's symbol is read from its layout: power enters top left, the switch node
and the output leave on the right with the feedback pin below them, ground is at
the bottom. That is where KiCad's own regulator symbols put these pins, and where
the schematic writer looks for them: a feedback pin on the top or bottom edge
cannot take the divider motif. The generic layouts put VIN and VOUT side by side
on top and split everything else by pin number.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from silkroute.parts.symbols.banking import BankingReport
from silkroute.parts.symbols.layout import (
    PinSpec,
    SlotPin,
    SymbolLayout,
    check_pin_numbers,
    natural_pin_key,
    place_slots,
    spread,
    with_types,
)
from silkroute.parts.symbols.pin_functions import (
    is_exposed_pad_name,
    is_ground_name,
    normalize_function,
)

#: Role, and the names it goes by. First match wins, so ``RT/CLK`` is a timing pin
#: and ``ADJ`` a feedback pin.
_ROLE_NAMES: tuple[tuple[str, str], ...] = (
    ("BST", r"C?BS?T[A-D]?\d*|C?BOOT\d*|V(BST|BOOT)\d*|BOOST\d*|CB\d?|BTST\d*|BS"),
    ("FB", (r"V?FB[A-D]?\d*|FBX|VSENSE\d*|V?ADJ(UST)?\d*|SENSE/ADJ|"
           r"SET|FEEDBACK|VOS|VO(UT)?_?(SNS|SENSE|S)\d*")),
    ("SW", r"SW[A-DNP]?\d*|SW\d_\w+|LX[A-D]?\d*|PH\d*|PHASE\d*|L\d"),
    ("COMP", r"COMP\d*|V?C|ITH\d*|VCOMP\d*|CC"),
    ("SS", r"SS\d*|SS_?TRK?|TR_?SS|TRACK|TRK\d*|SOFT_?START|NR"),
    ("RT", (r"RT\d*|RT_?CLK|FREQ|FS|FSW|R?OSC|SYNC\w*|"
           r"I?LIM\d*|RLIM|[IR]SET\d*|TON|MODE\d*|PWM|PFM|VSEL\d*|VID\d*")),
    ("PG", (r"PG\d*|PGOOD\d*|POK\d*|PWRGD\d*|POWER_?GOOD|PWROK|"
           r"STAT\d?|ERR(OR)?|N?FAULT|FLAG|N?INT|ALERT|N?RE?SE?T|CHR?G")),
    ("EN", (r"EN[A-D]?\d*|ENABLE\d*|EN_\w+|N?SHDN\w*|RUN\d*|"
           r"ON_?OFF|ON|CE|SD|SHUTDOWN|INH(IBIT)?|CTRL|U?VLO")),
    ("CAP", r"C\d?[+\-PN]|CAP[+\-PN]|CF(LY)?\d?[+\-PNHLB]?|CP[+\-HL]?"),
    ("VCCINT", (r"(INT|DR|EXT|P)?VCC\d*|V?REG\d*|[AD]?VDD\d*|INTVDD|BIAS|REGN|"
               r"BP\d*|VL|VCAP\d*|LDO|V\dP?\d?|VREF")),
    ("VOUT", r"V?OUT[A-D]?\d*|VO\d*|OUTPUT\d*|\+OUT|BAT|SYS|VOUT_\w+"),
    ("VIN", r"[APSD]?VIN[A-D]?\d*|VIN_\w+|IN\d*|VI|INPUT|\+VIN|DCIN|SUP|V\+|VS|VBAT|VM"),
)
_ROLES = tuple((role, re.compile(rx)) for role, rx in _ROLE_NAMES)

#: Types a pin must have to play the role its name suggests.
_ROLE_TYPES = {"VIN": ("power_in",), "VOUT": ("power_out", "output", "input", "passive")}

#: Top to bottom; one empty slot between groups. Any role named here must be on
#: one side only.
_LEFT: tuple[tuple[str, ...], ...] = (("VIN",), ("EN",), ("SS", "RT", "COMP"), ("CAP",))
_RIGHT: tuple[tuple[str, ...], ...] = (("BST", "SW"), ("VOUT",), ("VCCINT", "PG"), ("FB",))
_BOTTOM = ("GND", "EP")
_EDGE_STRIDE = 2                # each ground grows its own power symbol


@dataclass(frozen=True)
class _Pin:
    spec: PinSpec
    role: str | None            # None: nothing here names it
    channel: int                # 2 for SW2; 0 when unnumbered

    @property
    def label(self) -> str:
        return f"{self.spec.number}:{self.spec.name}"

    @property
    def slot(self) -> SlotPin:
        return SlotPin(self.spec.number, self.spec.name, self.spec.electrical_type or "passive")


def pin_role(pin: PinSpec) -> str | None:
    """The part a typed pin plays in a power converter, or None.

    Follows the NAME; the type only settles names two kinds of part share (an LDO's
    IN is a supply, a buffer's is a signal).
    """
    name = re.sub(r"[_^~]\{([^}]*)\}", r"\1", pin.name).strip().upper()
    etype, word = pin.electrical_type, normalize_function(pin.function)
    if word == "exposed_pad" or is_exposed_pad_name(name):
        return "EP"
    if etype == "no_connect":
        return "NC"
    if is_ground_name(name) or word == "ground":
        return "GND"
    role = next((role for part in (name, *re.split(r"[/,(\s]", name))
                 for role, rx in _ROLES if rx.fullmatch(part)), None)
    allowed = _ROLE_TYPES.get(role or "")
    return None if allowed and etype not in allowed else role


def _roles(typed: Sequence[PinSpec]) -> list[str | None]:
    """:func:`pin_role` of every pin; a part with no VIN is fed through its VCC."""
    roles = [pin_role(p) for p in typed]
    if any(re.fullmatch(r"P[A-G]\d+", p.name) for p in typed):    # an MCU's PH1 is a port pin
        roles = [None if r == "SW" else r for r in roles]
    if "VIN" in roles:
        return roles
    return ["VIN" if r == "VCCINT" and p.electrical_type == "power_in" else r
            for p, r in zip(typed, roles, strict=True)]


def is_converter(pins: Sequence[PinSpec]) -> bool:
    """A supply input and a ground, with a switch node, output rail or feedback pin.

    An adjustable regulator without a ground pin (LM317) counts too: input, output
    rail and ADJ. A part fed through VCC needs more proof, because everything has a
    VCC; and a part most of whose pins play no such role is something bigger that
    happens to hold a regulator.
    """
    typed = with_types(pins)
    roles = _roles(typed)
    rail = any(r == "VOUT" and p.electrical_type == "power_out"
               for p, r in zip(typed, roles, strict=True))
    if "VIN" not in roles or roles.count(None) * 2 > len(roles):
        return False
    if "GND" not in roles:
        return rail and "FB" in roles
    if "VIN" not in map(pin_role, typed):
        return rail or {"SW", "FB"} <= set(roles)
    return rail or "SW" in roles or "FB" in roles


def _channel(name: str) -> int:
    m = re.fullmatch(
        r"[A-Z+\-]+?_?(?:(\d)(?:_\w+)?)"
        r"|(?:SW|LX|V?FB|V?OUT|BST|BOOT|EN|P?VIN)([A-D])", name.upper())
    if not m:
        return 0
    return int(m[1]) if m[1] else ord(m[2]) - 64


def lay_out_by_role(pins: Sequence[PinSpec]) -> tuple[SymbolLayout, BankingReport]:
    """Lay out a converter; the report's banks are its roles.

    A part with several outputs keeps each channel together on the right (BST1,
    SW1, VOUT1, FB1, then the next). Pins with no role go to the shorter side and
    are listed in ``other_pins``.
    """
    check_pin_numbers(pins)
    typed = with_types(pins)
    read = [_Pin(p, role, _channel(p.name) if role else 0)
            for p, role in zip(typed, _roles(typed), strict=True)]
    read.sort(key=lambda p: natural_pin_key(p.spec.number))

    left = _groups(read, _LEFT)
    channels = sorted({p.channel for p in read if p.role in ("SW", "VOUT", "FB") and p.channel})
    if len(channels) > 1 and max(channels) <= 8:
        right = [_in_order([p for p in read if p.channel == ch], ("BST", "SW", "VOUT", "FB"))
                 for ch in channels]
        taken = {p.spec.number for group in right for p in group}
        right += _groups([p for p in read if p.spec.number not in taken], _RIGHT)
    else:
        right = _groups(read, _RIGHT)

    other = [p for p in read if p.role is None]
    if other:
        rows = [sum(len(g) + 1 for g in side if g) for side in (left, right)]
        (left if rows[0] <= rows[1] else right).append(other)
    right.append([p for p in read if p.role == "NC"])

    bottom = _in_order(read, _BOTTOM)
    rows_left, rows_right = _slots(left), _slots(right)
    rows = max(len(rows_left), len(rows_right))         # so both sides start level
    layout = place_slots(
        rows_left + [None] * (rows - len(rows_left)),
        rows_right + [None] * (rows - len(rows_right)),
        [],
        spread([p.slot for p in bottom], _EDGE_STRIDE),
        recentre=True)
    return layout, _report(read, left, right, bottom)


def _in_order(pins: Iterable[_Pin], roles: tuple[str, ...]) -> list[_Pin]:
    pool = list(pins)
    return [p for role in roles for p in pool if p.role == role]


def _groups(pins: Sequence[_Pin], groups: Iterable[tuple[str, ...]]) -> list[list[_Pin]]:
    return [_in_order(pins, roles) for roles in groups]


def _slots(groups: Iterable[list[_Pin]]) -> list[SlotPin | None]:
    slots: list[SlotPin | None] = []
    for group in groups:
        if group:
            slots.extend([None] if slots else [])
            slots.extend(p.slot for p in group)
    return slots


def _report(
    read: Sequence[_Pin], left: list[list[_Pin]], right: list[list[_Pin]], bottom: list[_Pin],
) -> BankingReport:
    """One bank per run of a role on a side, in drawing order; every pin counted."""
    def bank(p: _Pin) -> str:
        return (p.role or "other").lower()

    report = BankingReport()
    for side, groups in (("L", left), ("R", right), ("B", [bottom])):
        for p in (p for group in groups for p in group):
            if not (report.banks and report.banks[-1]["bank"] == bank(p)
                    and report.banks[-1]["side"] == side):
                report.banks.append({"bank": bank(p), "side": side, "count": 0, "pins": []})
            report.banks[-1]["count"] += 1
            report.banks[-1]["pins"].append(p.label)
    names = [bank(p) for p in read]
    report.counts = {b: names.count(b) for b in sorted(set(names))}
    report.other_pins = [p.label for p in read if p.role is None]
    return report


__all__ = ["is_converter", "lay_out_by_role", "pin_role"]
