"""Pin layout for auto-generated schematic symbols.

The geometry every layout shares (:func:`place_slots`), and the plain layout for
small parts: supplies on top, grounds at the bottom, signals left and right.
:mod:`.banking` groups a bigger part's pins into banks, :mod:`.role_layout`
draws a converter the way its datasheet does and :mod:`.device_layout` draws
op-amps and gates. All of them take their pin types from
:func:`silkroute.parts.symbols.pin_functions.electrical_type`.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NamedTuple

from silkroute.parts.symbols.pin_functions import (
    FUNCTION_TO_ELECTRICAL,
    PinElectricalType,
    electrical_type,
    is_exposed_pad_name,
    is_ground_name,
    is_logic_output_name,
    normalize_function,
    settle_vocabulary,
)

PinSide = Literal["L", "R", "T", "B"]
#: What is drawn around a unit's pins: a box, KiCad's op-amp triangle, or nothing
#: (a supply unit that sits on top of its gate).
Outline = Literal["rectangle", "triangle", "none"]


# Canonical function word -> side. "Power top, ground bottom, signals split L/R."
FUNCTION_TO_SIDE: dict[str, PinSide] = {
    "power_in": "T",
    "power_out": "T",
    "ground": "B",
    "exposed_pad": "B",
    # Signal pins are split L/R per a counter; see assign_sides_balanced().
    "digital_in": "L",
    "digital_out": "R",
    "digital_io": "L",
    "bidirectional": "L",
    "open_drain": "R",
    "open_emitter": "R",
    "tri_state": "R",
    "analog_in": "L",
    "analog_out": "R",
    "analog_io": "L",
    "passive": "L",
    "clock": "L",
    "clock_in": "L",
    "clock_out": "R",
    "reset": "L",
    "reset_in": "L",
    "reset_out": "R",
    "enable": "L",
    "reserved": "R",
    "test": "R",
    "nc": "R",
    "unclassified": "R",
}


@dataclass
class PinSpec:
    """Input to the layout: one pin from the extraction, plus its function."""
    number: str
    name: str
    function: str       # raw extractor function string
    #: Set by :func:`with_types`, which sees the whole part. Left None, a layout
    #: works it out from the pins it was given.
    electrical_type: PinElectricalType | None = None


@dataclass
class LaidOutPin:
    """Output of the layout: pin with side + (x, y, angle) coords assigned."""
    number: str
    name: str
    electrical_type: PinElectricalType
    side: PinSide
    x: float
    y: float
    angle: int
    length: float = 2.54


@dataclass
class SymbolLayout:
    """Complete laid-out symbol: pins + body extents."""
    pins: list[LaidOutPin]
    body_half_width: float
    body_half_height: float
    outline: Outline = "rectangle"


PIN_SPACING = 2.54        # mm — standard schematic grid
PIN_LENGTH = 2.54         # mm — visible pin length
MIN_BODY_HALF = 2.54      # mm — smallest body dimension we'll emit
# ~1.0 mm per character at the 1.27 mm pin font.
CHAR_WIDTH = 1.0


def natural_pin_key(number: str) -> tuple:
    """Total order over pin numbers and names: ``"1", "2", ..., "10"``, BGA
    designators row then column, and any mix of the two (``"3"`` beside ``"EP"``)."""
    parts = re.split(r"(\d+)", str(number))
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p)


# --- types ----------------------------------------------------------------------


def _same_pin(name: str) -> str:
    return re.sub(r"\s+", "", name or "").upper()


def with_types(
    pins: Sequence[PinSpec], *, separate: Iterable[str] = (),
) -> list[PinSpec]:
    """``pins`` with every :attr:`PinSpec.electrical_type` filled in.

    Must see the whole part, before it is cut into units: a name is judged by its
    neighbours, and pins of one name are one node inside the package. Of those
    only the lowest-numbered keeps ``power_out`` or ``output``; the rest become
    ``passive``, because wiring them together is the correct hookup and KiCad
    reports two drivers on a net as a short. VOUT1 and VOUT2 are two rails and
    both keep their type. ``separate`` names pins that are different signals
    whatever they are called (the outputs of a dual op-amp); two Q or Y pins are
    always that, two flip-flops or gates in one package.
    """
    if all(p.electrical_type is not None for p in pins):
        return list(pins)
    names = [p.name for p in pins]
    types = {
        p.number: p.electrical_type or electrical_type(p.name, word, names)
        for p, word in zip(pins, settle_vocabulary([p.function for p in pins], names), strict=True)
    }
    own = {*separate, *(p.number for p in pins if is_logic_output_name(p.name))}
    driven: set[str] = set()
    for p in sorted(pins, key=lambda p: natural_pin_key(p.number)):
        if types[p.number] not in ("power_out", "output") or p.number in own:
            continue
        key = _same_pin(p.name)
        if key in driven:
            types[p.number] = "passive"
        driven.add(key)
    return [replace(p, electrical_type=types[p.number]) for p in pins]


def classify_pin(p: PinSpec) -> tuple[PinElectricalType, PinSide]:
    """One pin's (KiCad electrical type, preferred side), judged on its own."""
    elec = p.electrical_type or electrical_type(p.name, p.function, [p.name])
    if elec in ("power_in", "power_out"):
        ground = normalize_function(p.function) == "ground" or is_ground_name(p.name)
        return elec, "B" if ground else "T"
    word = normalize_function(p.function)
    if word == "unclassified" and is_exposed_pad_name(p.name):
        return elec, "B"
    return elec, FUNCTION_TO_SIDE[word]


def check_pin_numbers(pins: Sequence[PinSpec]) -> None:
    """Raise ``ValueError`` for an empty pin list or a repeated number."""
    if not pins:
        raise ValueError("symbol layout requires ≥1 pin")
    nums = [p.number for p in pins]
    if len(set(nums)) != len(nums):
        msg = f"duplicate pin numbers not allowed: {sorted({n for n in nums if nums.count(n) > 1})}"
        raise ValueError(msg)


# --- geometry -------------------------------------------------------------------


class SlotPin(NamedTuple):
    """A typed pin on its way to a grid slot."""
    number: str
    name: str
    electrical_type: PinElectricalType


#: One side of a body, outside to inside order top-down or left-right; ``None``
#: is an empty grid slot.
Slots = Sequence[SlotPin | None]


def name_width(name: str) -> float:
    """Drawn length of a pin name in mm; an overbar's ``~{}`` takes no room."""
    return len(re.sub(r"[~_^]\{([^}]*)\}", r"\1", name)) * CHAR_WIDTH


def spread(pins: Sequence[SlotPin], stride: int) -> list[SlotPin | None]:
    """``pins`` with ``stride - 1`` empty slots between neighbours."""
    slots: list[SlotPin | None] = []
    for p in pins:
        slots.extend([None] * (stride - 1) if slots else [])
        slots.append(p)
    return slots


def place_slots(
    left: Slots, right: Slots, top: Slots, bottom: Slots, *, recentre: bool = False,
) -> SymbolLayout:
    """Turn ordered slots into pin coordinates and a body that fits them.

    Every tip lands on the 2.54 mm grid. Top and bottom names are drawn
    vertically INTO the body, so the body reserves their length above the first
    and below the last side pin; without that ``VOUT`` prints over ``ADJ``.
    ``recentre`` shifts the side pins so that room is not mirrored to the other
    end of the body.

    KiCad's pin angle is the direction the pin points from its tip: a left pin's
    tip is at ``-half_width - PIN_LENGTH`` with angle 0, right 180, bottom 90,
    top 270.
    """
    def vertical_span(slots: Slots) -> tuple[float, float]:
        n = len(slots)
        if n == 0:
            return (0.0, 0.0)
        y_top = math.ceil((n - 1) / 2) * PIN_SPACING
        return (y_top, y_top - (n - 1) * PIN_SPACING)

    def longest(slots: Slots) -> float:
        return max((name_width(p.name) for p in slots if p is not None), default=0.0)

    def name_clear(slots: Slots) -> float:
        reach = longest(slots)
        return reach + PIN_SPACING if reach else PIN_SPACING

    ly_top, ly_bot = vertical_span(left)
    ry_top, ry_bot = vertical_span(right)
    above = max(ly_top, ry_top, 0.0) + name_clear(top)
    below = -min(ly_bot, ry_bot, 0.0) + name_clear(bottom)
    shift = 0.0
    if recentre:
        shift = round((below - above) / 2 / PIN_SPACING) * PIN_SPACING
        above, below = above + shift, below - shift
    half_h = _ceil_to(max(above, below, MIN_BODY_HALF), PIN_SPACING)

    n_tb = max(len(top), len(bottom))
    horizontal = math.ceil((n_tb - 1) / 2) * PIN_SPACING if n_tb else 0.0
    half_w = _ceil_to(max(
        horizontal + PIN_SPACING,
        (longest(left) + longest(right) + 2 * PIN_SPACING) / 2,
        MIN_BODY_HALF,
    ), PIN_SPACING)

    laid: list[LaidOutPin] = []

    def put(slots: Slots, side: PinSide, angle: int,
            at: Callable[[int], tuple[float, float]]) -> None:
        for i, p in enumerate(slots):
            if p is not None:
                x, y = at(i)
                laid.append(LaidOutPin(p.number, p.name, p.electrical_type, side, x, y, angle))

    def column(slots: Slots, i: int) -> float:
        return -math.ceil((len(slots) - 1) / 2) * PIN_SPACING + i * PIN_SPACING

    put(left, "L", 0, lambda i: (-half_w - PIN_LENGTH, ly_top + shift - i * PIN_SPACING))
    put(right, "R", 180, lambda i: (half_w + PIN_LENGTH, ry_top + shift - i * PIN_SPACING))
    put(top, "T", 270, lambda i: (column(top, i), half_h + PIN_LENGTH))
    put(bottom, "B", 90, lambda i: (column(bottom, i), -half_h - PIN_LENGTH))
    return SymbolLayout(pins=laid, body_half_width=half_w, body_half_height=half_h)


# --- the plain layout -------------------------------------------------------------

# Two supplies on one edge sit 5.08 mm apart: each grows a power symbol.
_SMALL_EDGE_STRIDE = 2


def _slot(p: PinSpec) -> SlotPin:
    assert p.electrical_type is not None
    return SlotPin(p.number, p.name, p.electrical_type)


def assign_sides_balanced(pins: list[PinSpec]) -> dict[str, PinSide]:
    """Supplies top, grounds bottom, every other pin alternating L / R by number.

    Returns ``{pin_number: side}``.
    """
    sides: dict[str, PinSide] = {}
    signal_pins: list[PinSpec] = []
    for p in pins:
        _, side = classify_pin(p)
        if side in ("T", "B"):
            sides[p.number] = side
        else:
            signal_pins.append(p)
    signal_pins.sort(key=lambda p: natural_pin_key(p.number))
    for i, p in enumerate(signal_pins):
        sides[p.number] = "L" if i % 2 == 0 else "R"
    return sides


def assign_sides_directed(pins: list[PinSpec]) -> dict[str, PinSide]:
    """Like :func:`assign_sides_balanced`, but a pin that only listens goes left
    and one that only drives goes right; the rest fill the shorter side."""
    sides: dict[str, PinSide] = {}
    count = {"L": 0, "R": 0}
    free: list[PinSpec] = []
    for p in pins:
        elec, side = classify_pin(p)
        if side not in ("T", "B"):
            if elec in ("output", "open_collector", "open_emitter", "tri_state", "no_connect"):
                side = "R"
            elif elec == "input":
                side = "L"
            else:
                free.append(p)
                continue
            count[side] += elec != "no_connect"
        sides[p.number] = side
    for p in sorted(free, key=lambda p: natural_pin_key(p.number)):
        shorter: PinSide = "L" if count["L"] <= count["R"] else "R"
        sides[p.number] = shorter
        count[shorter] += 1
    return sides


def lay_out(pins: list[PinSpec], *, directed: bool = False) -> SymbolLayout:
    """Lay out a small part: supplies top, grounds bottom, signals left and right.

    ``directed`` puts inputs left and outputs right; without it the signal pins
    alternate by number, which is the layout ``banking="off"`` asks for.
    """
    check_pin_numbers(pins)
    typed = with_types(pins)
    side_map = (assign_sides_directed if directed else assign_sides_balanced)(typed)
    # A demoted twin (the second VOUT) stays beside the pin that kept the type.
    edge = {_same_pin(p.name): side_map[p.number] for p in typed
            if p.electrical_type in ("power_in", "power_out")}
    side_map |= {p.number: edge[_same_pin(p.name)] for p in typed if _same_pin(p.name) in edge}
    by_side: dict[PinSide, list[PinSpec]] = {"L": [], "R": [], "T": [], "B": []}
    for p in sorted(typed, key=lambda p: (
            directed and p.electrical_type == "no_connect", natural_pin_key(p.number))):
        by_side[side_map[p.number]].append(p)
    rows = {side: [_slot(p) for p in members] for side, members in by_side.items()}
    return place_slots(
        rows["L"], rows["R"],
        spread(rows["T"], _SMALL_EDGE_STRIDE), spread(rows["B"], _SMALL_EDGE_STRIDE),
        recentre=True)


def lay_out_units(
    unit_pin_specs: list[list[PinSpec]], *, directed: bool = False,
) -> list[SymbolLayout]:
    """Lay out N units of a multi-unit symbol — one ``SymbolLayout`` per unit.

    Each unit is laid out by :func:`lay_out`, so a body is as big as its own pins
    need. The caller partitions the pins; every number belongs to one unit, and
    the units share the footprint's pads. Types are settled over the whole part
    first, so a rail that leaves on two units still has one driver.
    """
    if not unit_pin_specs:
        raise ValueError("multi-unit layout requires ≥1 unit")
    if any(not unit for unit in unit_pin_specs):
        raise ValueError("each unit must have ≥1 pin")

    seen: set[str] = set()
    for u_idx, unit in enumerate(unit_pin_specs):
        for p in unit:
            if p.number in seen:
                msg = (f"pin number {p.number!r} appears in multiple units "
                       f"(re-seen in unit {u_idx + 1})")
                raise ValueError(msg)
            seen.add(p.number)

    typed = {p.number: p for p in with_types([p for unit in unit_pin_specs for p in unit])}
    return [lay_out([typed[p.number] for p in unit], directed=directed)
            for unit in unit_pin_specs]


def _ceil_to(value: float, step: float) -> float:
    """Round ``value`` up to the next multiple of ``step``."""
    return math.ceil(round(value / step, 9)) * step


__all__ = [
    "FUNCTION_TO_ELECTRICAL",
    "FUNCTION_TO_SIDE",
    "MIN_BODY_HALF",
    "PIN_LENGTH",
    "PIN_SPACING",
    "LaidOutPin",
    "PinElectricalType",
    "PinSide",
    "PinSpec",
    "SlotPin",
    "SymbolLayout",
    "assign_sides_balanced",
    "assign_sides_directed",
    "check_pin_numbers",
    "classify_pin",
    "lay_out",
    "lay_out_units",
    "name_width",
    "natural_pin_key",
    "place_slots",
    "spread",
    "with_types",
]
