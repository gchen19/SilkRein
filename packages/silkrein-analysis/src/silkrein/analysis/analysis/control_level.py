"""Which level on an enable / reset pin lets the part run (#697).

Two sources, in this order:

* the pin NAME, when it carries its own polarity: a negation mark (``~{EN}``,
  ``!EN``, ``/EN``, ``EN#``, ``EN_N``, ``nEN``, ``NRST``, ``RSTN``), or a plain
  ``EN`` / ``ON`` / ``CHG_EN``, which mean "high = on" wherever they are not
  marked;
* the PART, for the few families in :data:`_PART_LEVELS` whose symbols drop the
  mark.

Everything else is undecided and says so. A plain ``RESET``, ``RST``, ``SHDN`` or
``CE`` decides nothing: KiCad's own libraries carry both polarities under each of
them (8086 / 68HC11, AT89 / ESP-WROOM-02, LT1301 / LM4990, BQ24610 / BQ24230).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from .annotate import _normalize_pin_name
from .graph import NetGraph

HIGH, LOW = "high", "low"

_ENABLES = frozenset({"EN", "CE", "ON", "CHG_EN"})
_RESETS = frozenset({"RST", "RESET", "POR"})
_BASES = _ENABLES | _RESETS | {"SHDN"}
#: enables whose unmarked name means "high = on"
_HIGH_WHEN_PLAIN = _ENABLES - {"CE"}

_MARKS = (re.compile(r"^~\{(.+)\}$"), re.compile(r"^[~!/](.+)$"),
          re.compile(r"^(.+)#$"), re.compile(r"^(.+)_N$"))

_ACTIVE_LOW_RESET = re.compile(
    r"STM32|ATMEGA|ATTINY|ATSAM|^LPC\d|ESP32|ESP8266|ESP-WROOM", re.IGNORECASE)

#: (part, plain pin names, level the part runs at). Matched on the value and on
#: the symbol name. Only families whose datasheet settles it.
_PART_LEVELS: tuple[tuple[re.Pattern, frozenset[str], str], ...] = (
    (_ACTIVE_LOW_RESET, frozenset({"RST", "RESET"}), HIGH),
    # 8051 family: RST is active high.
    (re.compile(r"^AT89[CS]\d", re.IGNORECASE), frozenset({"RST"}), LOW),
    # TI chargers: CE is active low on these, active high on the BQ2461x.
    (re.compile(r"^BQ24(07[2-5]|23[02]|19[0256])", re.IGNORECASE), frozenset({"CE"}), LOW),
    (re.compile(r"^BQ25(60[01]|616|62[02]|89[0256])", re.IGNORECASE), frozenset({"CE"}), LOW),
    (re.compile(r"^BQ2461[067]", re.IGNORECASE), frozenset({"CE"}), HIGH),
)
_CHARGER = re.compile(r"^BQ2[45]\d{3}", re.IGNORECASE)


@dataclass(frozen=True)
class ControlLevel:
    """``run``: the level at which the part runs, None when undecided. ``basis``:
    ``name`` | ``part`` | None. ``why`` says what decided it, or what is missing.
    ``charging_only``: the pin stops charging, not the part's supply path."""
    run: str | None
    basis: str | None
    why: str
    charging_only: bool = False


def _split(name: str) -> tuple[str, bool]:
    """``(base, marked active low)`` of a normalised (upper-case) pin name."""
    marked = False
    while True:
        hit = next((m for rx in _MARKS if (m := rx.match(name))), None)
        if hit is None:
            break
        name, marked = hit.group(1), True
    if name in _BASES:
        return name, marked
    if name[:1] == "N" and name[1:] in _BASES - {"ON"}:
        return name[1:], True
    # RSTN, RESETN, SHDNN. Not ENN: on some parts that is "enable, negative rail".
    if name[-1:] == "N" and name[:-1] in _RESETS | {"SHDN"}:
        return name[:-1], True
    # ~{RESETB}: a second mark on a name already marked.
    if marked and name[-1:] in ("N", "B") and name[:-1] in _BASES:
        return name[:-1], True
    return name, marked


def _part_names(comp: dict) -> list[str]:
    return [str(comp.get("value") or ""), str(comp.get("lib_id") or "").rpartition(":")[2]]


def control_level(pin_name: str | None, comp: dict) -> ControlLevel:
    """The level at which ``comp`` runs, read from the pin's name and the part."""
    name = _normalize_pin_name(pin_name)
    base, marked = _split(name)
    parts = _part_names(comp)
    charging = base == "CHG_EN" or (base == "CE" and any(map(_CHARGER.match, parts)))
    if base not in _BASES:
        return ControlLevel(None, None, f"the pin name {name!r} does not say its active level")
    if marked:
        run = LOW if base in _ENABLES else HIGH
        return ControlLevel(run, "name", f"{name} is active low", charging)
    if base in _HIGH_WHEN_PLAIN:
        return ControlLevel(HIGH, "name", f"{name} is active high", charging)
    for part, pins, run in _PART_LEVELS:
        if base in pins and any(map(part.search, parts)):
            low_active = (run == LOW) == (base in _ENABLES)
            return ControlLevel(run, "part", f"{name} is active {LOW if low_active else HIGH} "
                                             "on this part family", charging)
    return ControlLevel(None, None, f"an unmarked {name} is active high on some parts and "
                                    "active low on others", charging)


#: (part, pin function) with a pull inside the part that the netlist does not show.
INTERNAL_PULLS: set[tuple[str, str]] = {
    # STM32 MCUs have an internal pull-up on NRST (see ST reference manual).
    ("STM32", "reset"),
    # NXP LPC series also internally pull NRST high.
    ("LPC", "reset"),
    # Atmel / Microchip AVR + SAM NRST.
    ("SAM", "reset"),
    ("ATMEGA", "reset"),
    ("ATTINY", "reset"),
}


def has_internal_pull(comp: dict, function: str) -> bool:
    value = str(comp.get("value") or "").upper()
    return any(fn == function and part in value for part, fn in INTERNAL_PULLS)


def marked_control_pins(graph: NetGraph) -> Iterator[tuple[str, str, str]]:
    """``(ref, pin, function)`` of input pins that ``annotate`` left without a
    function because their name spells the negation (``~{SHDN}``, ``RESET_N``). One
    tied to a supply net carries annotate's fallback ``power_in``, which is a guess
    from the net and not from the pin, so it is read here too."""
    for net, nodes in graph.nets.items():
        for node in nodes:
            ref, pin = node["ref"], str(node["pin"])
            if ((node.get("pintype") or "").lower() in ("power_in", "power_out", "no_connect")
                    or graph.pin_function(ref, pin) not in (None, "power_in")
                    or graph.net_of(ref, pin) != net):
                continue
            base, marked = _split(_normalize_pin_name(node.get("pinfunction")))
            if marked and base in _BASES:
                yield ref, pin, "reset" if base in _RESETS else "enable"
