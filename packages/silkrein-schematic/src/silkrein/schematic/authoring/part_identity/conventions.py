"""How a part of each kind is drawn (#366): the data the rule layout follows (owner rule O14).

Sides are of the part as drawn on the sheet, after any rotation: ``left``, ``right``, ``up``
or ``down``. Only :data:`CONVENTIONS` and :data:`CONNECTOR` say anything; the functions read
them. A pin whose role is ``unknown`` has no side, and a part whose kind is unknown has no
convention: the layout must then fall back to something that claims nothing.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from .identify import PartIdentity


@dataclass(frozen=True)
class Convention:
    """``sides``: the side each pin role leaves on. ``current``: the ``(from, to)`` roles the
    current runs between. ``down``: the pair is drawn upright, first role up. ``shape``: the
    body a reader expects. ``why``: the rule in words."""

    sides: Mapping[str, str]
    why: str
    current: tuple[str, str] | None = None
    down: bool = False
    shape: str = "box"

    def side_of(self, role: str) -> str | None:
        return self.sides.get(role)


@dataclass(frozen=True)
class ConnectorConvention:
    """A header: its pins in physical number order down one side, never reordered or renamed.
    ``edge`` is the sheet edge it stands at by its ``flow``, ``faces`` the side its pins leave
    on, ``glyphs`` the pin roles that end in a supply or ground symbol at the pin; every other
    pin leaves on a straight wire."""

    why: str
    edge: Mapping[str, str] = field(default_factory=lambda: MappingProxyType(
        {"input": "left", "output": "right"}))
    faces: Mapping[str, str] = field(default_factory=lambda: MappingProxyType(
        {"input": "right", "output": "left", "unknown": "right"}))
    glyphs: Mapping[str, str] = field(default_factory=lambda: MappingProxyType(
        {"supply": "up", "ground": "down", "negative_supply": "down"}))
    pin_order: str = "physical"


_REGULATOR = {"input": "left", "supply": "left", "enable": "left", "control": "left",
              "output": "right", "ground": "down"}
_FET_WHY = "gate at the left; current runs down the page"
_CHIP = {"supply": "up", "ground": "down", "negative_supply": "down", "input": "left",
         "enable": "left", "control": "left", "reset": "left", "clock": "left",
         "output": "right", "status": "right"}
_AMP = {"noninverting": "left", "inverting": "left", "output": "right", "supply": "up",
        "negative_supply": "down", "ground": "down"}

CONVENTIONS: Mapping[str, Convention] = MappingProxyType({
    "linear_regulator": Convention(
        {**_REGULATOR, "feedback": "right", "bias": "down", "status": "right"},
        "power flows from left to right; ground at the bottom", ("input", "output")),
    "switching_regulator": Convention(
        {**_REGULATOR, "bootstrap": "right", "switch": "right", "feedback": "right",
         "bias": "left", "status": "right"},
        "power flows from left to right through the switch node; ground at the bottom",
        ("input", "switch")),
    "charge_pump": Convention(
        {**_REGULATOR, "bias": "left"}, "power flows from left to right", ("input", "output")),
    "voltage_reference": Convention(
        {**_REGULATOR, "bias": "right"}, "drawn as a linear regulator", ("input", "output")),
    "shunt_reference": Convention(
        {"cathode": "up", "anode": "down", "reference": "left"},
        "the cathode is the higher node", ("cathode", "anode"), True, "diode"),
    "nmos": Convention({"gate": "left", "drain": "up", "source": "down"}, _FET_WHY
                       + ", so the drain is up and the source down",
                       ("drain", "source"), True, "transistor"),
    "pmos": Convention({"gate": "left", "source": "up", "drain": "down"}, _FET_WHY
                       + ", so the source is up, at the supply, and the drain down",
                       ("source", "drain"), True, "transistor"),
    "transistor": Convention({"gate": "left", "base": "left"},
                             "gate or base at the left; which way its current runs, a part of "
                             "unknown polarity does not say", None, False, "transistor"),
    "npn": Convention({"base": "left", "collector": "up", "emitter": "down"},
                      "base at the left; the collector is the higher node",
                      ("collector", "emitter"), True, "transistor"),
    "pnp": Convention({"base": "left", "emitter": "up", "collector": "down"},
                      "base at the left; the emitter is the higher node",
                      ("emitter", "collector"), True, "transistor"),
    "diode": Convention({"anode": "left", "cathode": "right"},
                        "drawn along its branch, anode first", ("anode", "cathode"), False,
                        "diode"),
    "led": Convention({"anode": "up", "cathode": "down"},
                      "drawn in the direction of its current: anode at the higher node",
                      ("anode", "cathode"), True, "diode"),
    "polarized_capacitor": Convention({"positive": "up", "negative": "down"},
                                      "the + side is the higher node", None, True, "capacitor"),
    "opamp": Convention(_AMP, "a triangle: inputs left, output right", None, False, "triangle"),
    "comparator": Convention(_AMP, "a triangle: inputs left, output right", None, False,
                             "triangle"),
    "mcu": Convention(_CHIP, "supply at the top, ground at the bottom, inputs left"),
    "ic": Convention(_CHIP, "supply at the top, ground at the bottom, inputs left"),
})

CONNECTOR = ConnectorConvention(
    "a header keeps its pins in physical order on one side and faces its circuit: an input "
    "connector at the left edge, an output connector at the right edge")


def convention_for(part: PartIdentity) -> Convention | None:
    """The drawing convention of ``part``'s kind; ``None`` for a connector (which has
    :data:`CONNECTOR`), a plain passive, and a part nobody can name."""
    return CONVENTIONS.get(part.kind)


def pin_sides(part: PartIdentity) -> dict[str, str]:
    """``{pad: side}`` for every pad of ``part`` whose role the convention places. A
    connector's pins all leave on the side it faces."""
    if part.kind == "connector":
        return dict.fromkeys(part.pins, CONNECTOR.faces[part.flow])
    rule = convention_for(part)
    if rule is None:
        return {}
    return {pad: side for pad, pin in part.pins.items() if (side := rule.side_of(pin.role))}
