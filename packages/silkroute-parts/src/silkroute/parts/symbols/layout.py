"""Pin layout for auto-generated schematic symbols.

Decides which side of the symbol body each pin goes on, based on the
extractor's ``Pin.function`` classification, and assigns (x, y, angle)
coordinates so the renderer can emit them directly.

Layout convention (matches KiCad library style):
  - Power pins (``power_in``, ``power_out``) → top of body
  - Ground pins → bottom of body
  - I/O pins (``digital_io``, ``analog_io``, ``clock``, ``reset``, ``enable``)
    → split between left and right, alphanumerically by pin number
  - NC / unspecified → right side (visually de-emphasized)

This is a "functional but ugly" auto-layout — usable in KiCad without
manual cleanup, but not as legible as a hand-drawn symbol. The schematic
ERCs and routes correctly regardless.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Optional

PinSide = Literal["L", "R", "T", "B"]
PinElectricalType = Literal[
    "input", "output", "bidirectional", "tri_state",
    "passive", "free", "unspecified",
    "power_in", "power_out", "open_collector", "open_emitter",
    "no_connect",
]


# Map extractor's Pin.function strings to KiCad pin electrical types.
# Conservative: prefer broader types (``bidirectional`` over ``input``) when
# the datasheet is ambiguous — narrower wrongness causes ERC failures.
FUNCTION_TO_ELECTRICAL: dict[str, PinElectricalType] = {
    "power_in": "power_in",
    "power_out": "power_out",
    "ground": "power_in",        # KiCad convention: GND nets ARE power_in.
    "digital_io": "bidirectional",
    "digital_in": "input",
    "digital_out": "output",
    "analog_io": "passive",      # Analog signals: passive avoids ERC fluster.
    "analog_in": "input",
    "analog_out": "output",
    "clock": "input",
    "reset": "input",
    "enable": "input",
    "nc": "no_connect",
    "unclassified": "unspecified",
}


# Map function → side. Layout is "power top, ground bottom, signals split L/R."
FUNCTION_TO_SIDE: dict[str, PinSide] = {
    "power_in": "T",
    "power_out": "T",
    "ground": "B",
    # Signal pins are split L/R per a counter — see assign_sides() below.
    "digital_io": "L",   # Default; counter overrides.
    "digital_in": "L",
    "digital_out": "R",
    "analog_io": "L",
    "analog_in": "L",
    "analog_out": "R",
    "clock": "L",
    "reset": "L",
    "enable": "L",
    "nc": "R",
    "unclassified": "R",
}


@dataclass
class PinSpec:
    """Input to the layout: one pin from the extraction, plus its function."""
    number: str
    name: str
    function: str       # raw extractor function string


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


@dataclass
class SymbolLayout:
    """Complete laid-out symbol: pins + body extents."""
    pins: list[LaidOutPin]
    body_half_width: float
    body_half_height: float


PIN_SPACING = 2.54        # mm — standard schematic grid
PIN_LENGTH = 2.54         # mm — visible pin length
MIN_BODY_HALF = 2.54      # mm — smallest body dimension we'll emit


def natural_pin_key(number: str) -> tuple:
    """Sort key that orders ``"1", "2", ..., "10"`` correctly AND handles
    BGA designators like ``"A1", "A2", ..., "B1"`` in row-then-col order."""
    parts = re.split(r"(\d+)", number)
    return tuple(int(p) if p.isdigit() else p for p in parts if p)


def classify_pin(p: PinSpec) -> tuple[PinElectricalType, PinSide]:
    """Map an extractor's Pin.function to (KiCad electrical type, side)."""
    func = (p.function or "unclassified").lower()
    elec = FUNCTION_TO_ELECTRICAL.get(func, "unspecified")
    side = FUNCTION_TO_SIDE.get(func, "R")
    return elec, side


def assign_sides_balanced(pins: list[PinSpec]) -> dict[str, PinSide]:
    """Split I/O pins evenly between L and R sides so neither column gets
    overfull. Power pins force-go top, ground force-bottom; only the
    signal pins (default-L per FUNCTION_TO_SIDE) get rebalanced.

    Returns ``{pin_number: side}``.
    """
    sides: dict[str, PinSide] = {}
    signal_pins: list[PinSpec] = []
    for p in pins:
        elec, side = classify_pin(p)
        if elec in {"power_in", "power_out"} and side == "T":
            sides[p.number] = "T"
        elif elec == "power_in" and side == "B":  # ground
            sides[p.number] = "B"
        else:
            signal_pins.append(p)

    # Sort signal pins by natural order so the assignment is stable, then
    # alternate L / R. This roughly preserves the datasheet's pin-order
    # grouping (consecutive pins land on opposite sides), which usually
    # tracks the chip's physical layout better than block-by-block.
    signal_pins.sort(key=lambda p: natural_pin_key(p.number))
    for i, p in enumerate(signal_pins):
        sides[p.number] = "L" if i % 2 == 0 else "R"
    return sides


def lay_out(pins: list[PinSpec]) -> SymbolLayout:
    """Lay out a list of pins into a single-unit symbol with rectangular body.

    Algorithm:
      1. Classify each pin: electrical type + side (T/B/L/R).
      2. Sort each side's pins by natural pin number.
      3. Body height = max(L, R count) × PIN_SPACING + margin.
         Body width = max(T, B count) × PIN_SPACING + max-pin-name-width.
      4. Place each pin at its side's grid coord, with the correct angle.

    KiCad pin angle convention: ``angle`` is the direction the pin EXTENDS
    AWAY FROM ITS TIP. A pin on the LEFT side of the body has its tip on
    the left (x = -half_w - PIN_LENGTH); the pin extends RIGHTWARD into
    the body, so its angle is 0°. Right-side pins → angle 180°,
    bottom-side → 90°, top-side → 270°.
    """
    if not pins:
        raise ValueError("symbol layout requires ≥1 pin")
    if len(set(p.number for p in pins)) != len(pins):
        nums = [p.number for p in pins]
        dupes = sorted({n for n in nums if nums.count(n) > 1})
        raise ValueError(f"duplicate pin numbers not allowed: {dupes}")

    side_map = assign_sides_balanced(pins)

    by_side: dict[PinSide, list[PinSpec]] = {"L": [], "R": [], "T": [], "B": []}
    elec_map: dict[str, PinElectricalType] = {}
    for p in pins:
        elec, _ = classify_pin(p)
        elec_map[p.number] = elec
        by_side[side_map[p.number]].append(p)
    for side in by_side:
        by_side[side].sort(key=lambda p: natural_pin_key(p.number))

    n_lr = max(len(by_side["L"]), len(by_side["R"]))
    n_tb = max(len(by_side["T"]), len(by_side["B"]))

    # Body height accommodates all left/right pins + one PIN_SPACING margin.
    body_half_h = max((n_lr + 1) * PIN_SPACING / 2, MIN_BODY_HALF)

    # Body width accommodates the wider of:
    #   - all top/bottom pins + one PIN_SPACING margin
    #   - longest pin name on L + longest on R + breathing room
    max_name_l = max((len(p.name) for p in by_side["L"]), default=0)
    max_name_r = max((len(p.name) for p in by_side["R"]), default=0)
    # ~1.0 mm per character for the 1.27 mm font + 1.27 mm padding either side.
    name_width = (max_name_l + max_name_r) * 1.0 + 2 * PIN_SPACING
    body_half_w = max(
        (n_tb + 1) * PIN_SPACING / 2,
        name_width / 2,
        MIN_BODY_HALF,
    )
    # Snap to PIN_SPACING grid so pin coords stay on the 2.54 mm grid.
    body_half_w = _ceil_to(body_half_w, PIN_SPACING)
    body_half_h = _ceil_to(body_half_h, PIN_SPACING)

    laid: list[LaidOutPin] = []
    # Left side: top-to-bottom, descending Y.
    n = len(by_side["L"])
    for i, p in enumerate(by_side["L"]):
        y = (n - 1) / 2 * PIN_SPACING - i * PIN_SPACING
        laid.append(LaidOutPin(
            number=p.number, name=p.name, electrical_type=elec_map[p.number],
            side="L", x=-body_half_w - PIN_LENGTH, y=y, angle=0,
        ))
    n = len(by_side["R"])
    for i, p in enumerate(by_side["R"]):
        y = (n - 1) / 2 * PIN_SPACING - i * PIN_SPACING
        laid.append(LaidOutPin(
            number=p.number, name=p.name, electrical_type=elec_map[p.number],
            side="R", x=body_half_w + PIN_LENGTH, y=y, angle=180,
        ))
    n = len(by_side["T"])
    for i, p in enumerate(by_side["T"]):
        x = -(n - 1) / 2 * PIN_SPACING + i * PIN_SPACING
        laid.append(LaidOutPin(
            number=p.number, name=p.name, electrical_type=elec_map[p.number],
            side="T", x=x, y=body_half_h + PIN_LENGTH, angle=270,
        ))
    n = len(by_side["B"])
    for i, p in enumerate(by_side["B"]):
        x = -(n - 1) / 2 * PIN_SPACING + i * PIN_SPACING
        laid.append(LaidOutPin(
            number=p.number, name=p.name, electrical_type=elec_map[p.number],
            side="B", x=x, y=-body_half_h - PIN_LENGTH, angle=90,
        ))

    return SymbolLayout(
        pins=laid,
        body_half_width=body_half_w,
        body_half_height=body_half_h,
    )


def lay_out_units(unit_pin_specs: list[list[PinSpec]]) -> list[SymbolLayout]:
    """Lay out N units of a multi-unit symbol — one ``SymbolLayout`` per unit.

    Each unit is laid out independently via :func:`lay_out`, so the per-unit
    body extents reflect the pins assigned to THAT unit (smaller for an
    op-amp's 3 signal pins than for the shared 8-pin power unit).

    Caller is responsible for partitioning pins into units. The canonical
    op-amp partition for a dual op-amp (LM358) is::

        unit 1 = op-amp A signal pins (OUT, IN-, IN+)
        unit 2 = op-amp B signal pins (IN+, IN-, OUT)
        unit 3 = power pins (V+, V-)

    KiCad treats each unit as a separately-placeable instance in the
    schematic; pin numbers across units share the same footprint pads.
    """
    if not unit_pin_specs:
        raise ValueError("multi-unit layout requires ≥1 unit")
    if any(not unit for unit in unit_pin_specs):
        raise ValueError("each unit must have ≥1 pin")

    # Cross-unit dedup check: each pin number must appear in exactly one unit.
    seen: set[str] = set()
    for u_idx, unit in enumerate(unit_pin_specs):
        for p in unit:
            if p.number in seen:
                raise ValueError(
                    f"pin number {p.number!r} appears in multiple units "
                    f"(re-seen in unit {u_idx + 1})"
                )
            seen.add(p.number)

    return [lay_out(unit) for unit in unit_pin_specs]


def _ceil_to(value: float, step: float) -> float:
    """Round ``value`` up to the next multiple of ``step``."""
    import math
    return math.ceil(value / step) * step
