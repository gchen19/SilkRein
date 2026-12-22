"""Op-amps, comparators and gates drawn as KiCad's own library draws them (#574).

A gate is the triangle with ``+`` and ``-`` on the left and the output at the tip;
the supplies are a unit of their own whose pins land above and below it. That is
more than looks. The schematic writer recognises a follower, an inverting stage or
a comparator by input pins named exactly ``+`` and ``-`` and an output pin, and a
part drawn as a box with ``IN1-`` on it was never recognised.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from silkroute.parts.symbols.layout import (
    PIN_LENGTH,
    LaidOutPin,
    PinSide,
    PinSpec,
    SymbolLayout,
    lay_out,
    name_width,
    natural_pin_key,
)
from silkroute.parts.symbols.multi_unit import UnitPlan
from silkroute.parts.symbols.role_layout import lay_out_by_role

_HALF = 5.08                    # stock gate: a 10.16 mm square's worth of triangle
_TIP_Y = 7.62
#: Role -> (side, x, y, angle, length, drawn name). The output's name is blank, as
#: in stock: the tip of the triangle has no room for one.
_GATE: dict[str, tuple[PinSide, float, float, int, float, str]] = {
    "out": ("R", _HALF + PIN_LENGTH, 0.0, 180, PIN_LENGTH, ""),
    "+": ("L", -_HALF - PIN_LENGTH, 2.54, 0, PIN_LENGTH, "+"),
    "-": ("L", -_HALF - PIN_LENGTH, -2.54, 0, PIN_LENGTH, "-"),
    "v+": ("T", -2.54, _TIP_Y, 270, 3.81, "V+"),
    "v-": ("B", -2.54, -_TIP_Y, 90, 3.81, "V-"),
}
#: Where a single op-amp's other pins go (offset null, NC, exposed pad): x, y and
#: length, the pin reaching to the triangle's sloping edge.
_EXTRA: tuple[tuple[PinSide, float, float, int, float], ...] = (
    ("B", 0.0, -_TIP_Y, 90, 5.08),
    ("B", 2.54, -_TIP_Y, 90, 6.35),
    ("T", 0.0, _TIP_Y, 270, 5.08),
)
_EXTRA_NAME_MM = 4.0


@dataclass
class DeviceLayout:
    units: list[SymbolLayout]
    #: number -> the datasheet's name, for pins drawn under another one.
    renamed: dict[str, str] = field(default_factory=dict)


def lay_out_device(
    pins: Sequence[PinSpec], plan: UnitPlan, *, by_role: bool = False,
) -> DeviceLayout:
    """Draw ``pins`` (already typed) as the units ``plan`` found. ``by_role``: the
    part is a converter, so each channel of an array is drawn like one."""
    by_number = {p.number: p for p in pins}
    units = [[by_number[n] for n in unit] for unit in plan.units]
    out = DeviceLayout([])
    for unit in units:
        gate = _gate(unit, plan.roles) if plan.kind == "opamp" else None
        if gate is None:
            by_channel = by_role and plan.kind == "array"
            out.units.append(
                lay_out_by_role(unit)[0] if by_channel else lay_out(unit, directed=True))
            continue
        out.units.append(gate)
        drawn = {p.number: p.name for p in gate.pins}
        out.renamed |= {p.number: p.name for p in unit if drawn[p.number] != p.name}
    return out


def _gate(unit: Sequence[PinSpec], roles: Mapping[str, str]) -> SymbolLayout | None:
    """The triangle, or the bare supply pair; None when the unit is neither."""
    known = [p for p in unit if p.number in roles]
    others = sorted((p for p in unit if p.number not in roles),
                    key=lambda p: (p.electrical_type == "no_connect", natural_pin_key(p.number)))
    present = sorted(roles[p.number] for p in known)
    if present == ["v+", "v-"] and not others:
        outline = "none"
    elif present in (["+", "-", "out"], ["+", "-", "out", "v+", "v-"]):
        outline = "triangle"
    else:
        return None
    if not _extras_fit(others):
        return None
    drawn = [(p, *_GATE[roles[p.number]]) for p in known]
    drawn += [(p, *at, p.name) for p, at in zip(others, _EXTRA, strict=False)]
    laid = [LaidOutPin(p.number, name, p.electrical_type or "passive", side, x, y, angle, length)
            for p, side, x, y, angle, length, name in drawn]
    return SymbolLayout(laid, _HALF, _HALF, outline)


def _extras_fit(others: Sequence[PinSpec]) -> bool:
    if len(others) > len(_EXTRA) or any(name_width(p.name) > _EXTRA_NAME_MM for p in others):
        return False
    # The third shares a column with the first, from the other edge.
    return len(others) < 3 or name_width(others[0].name) + name_width(others[2].name) <= 4.0


__all__ = ["DeviceLayout", "lay_out_device"]
