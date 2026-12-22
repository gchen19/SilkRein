"""Settle a symbol's pins against the pads of its footprint (#574).

KiCad joins a schematic pin and a copper pad by number alone. A pad with no pin is
on no net, and neither ERC nor DRC reports it: that is how the thermal pad of every
generated part came to float. A pin with no pad is a connection the board lacks.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from silkroute.parts.extraction.exposed_pad import (
    cut_lead,
    exposed_labels,
    exposed_numbers,
    exposed_pad_number,
    is_exposed_label,
    is_mount_label,
    land_number,
)
from silkroute.parts.extraction.families import is_tab_family
from silkroute.parts.extraction.joined_leads import joined_leads, span_members, terminal
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.extraction.pad_set import fold_exposed_pad
from silkroute.parts.symbols.layout import PinSpec, natural_pin_key
from silkroute.parts.symbols.pin_functions import (
    is_exposed_pad_name,
    is_ground_name,
    misread_rail,
    normalize_function,
    part_names,
)

_BALL_GRID = re.compile(r"BGA|(?<!LF)CSP|BGN|WLP")


def _carries_no_net(pad_number: str) -> bool:
    """Copper that only holds the part down, and a pad labelled NC."""
    return is_mount_label(pad_number) or re.fullmatch(r"NC\d*", pad_number, re.I) is not None


@dataclass
class SettledPins:
    pins: list[PinSpec]
    #: Numbers of the pins added here, which the extraction did not list.
    added: set[str] = field(default_factory=set)
    uncovered_pads: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


def settle_pins_against_pads(
    extraction: FootprintExtraction,
    pins: Sequence[PinSpec],
    footprint_pad_numbers: Sequence[str] | None = None,
) -> SettledPins:
    """``pins`` with a pin for every pad: the exposed pad's, and a placeholder for
    each pad the extraction names no pin for.

    ``footprint_pad_numbers`` are the numbers on the emitted footprint. With them,
    a pin that has no pad is an ``error``; without them the extraction's own
    ``pads[]`` stand in and it is a warning, because they may be incomplete.
    """
    drawn = footprint_pad_numbers is not None
    source = footprint_pad_numbers if drawn else [p.number for p in extraction.pads]
    every_pad = {str(n).strip() for n in source or ()}
    pads = {n for n in every_pad if not _carries_no_net(n)}

    out = SettledPins(list(pins))
    if drawn:
        _join_pins(out, extraction, every_pad)
    _settle_exposed_pad(out, extraction, pads if drawn else None)
    if drawn:
        _leave_out_mounts(out, every_pad)
    out.warnings += _misread_rails(out.pins)
    if not pads:                # a BGA may ship its ball grid only
        return out
    if drawn:
        _settle_cut_lead(out, extraction, pads)

    have = {p.number for p in out.pins}
    out.uncovered_pads = sorted(pads - have, key=natural_pin_key)
    if out.uncovered_pads:
        ball_grid = _BALL_GRID.search(extraction.package_family.upper()) is not None
        _cover(out, ball_grid=ball_grid, drawn=drawn)

    orphans = sorted(have - every_pad - (set() if drawn else out.added), key=natural_pin_key)
    if orphans and drawn:
        out.error = (
            f"{len(orphans)} pin(s) have no pad on the footprint: {_some(orphans)}. "
            f"The symbol and the footprint describe different packages, or one of the "
            f"two pin tables was misread.")
    elif orphans:
        out.warnings.append(
            f"{len(orphans)} symbol pin(s) have no matching footprint pad: "
            f"{_some(orphans)}. Their nets will not reach the board.")
    return out


def _join_pins(out: SettledPins, e: FootprintExtraction, pads: set[str]) -> None:
    """One pin for leads that share a land (5 to 8 of a PowerPAK), under its number;
    and one for each number of an entry such as ``5-8`` whose lands are separate."""
    joined, pins = joined_leads(e), []
    at: dict[str, int] = {}
    for p in out.pins:
        members = [str(n) for n in span_members(p.number)]
        numbers, moved = [p.number], p.number not in pads
        if moved and members and set(members) <= pads:
            numbers = members
        elif moved and joined.get(p.number) in pads:
            numbers = [joined[p.number]]
        else:
            moved = False
        for n in numbers:
            if moved and n in at:
                kept = pins[at[n]]
                if None is not terminal(p.name) != terminal(kept.name) is not None:
                    out.warnings.append(
                        f"pin {p.number} ({p.name}) shares its land with pin {n} "
                        f"({kept.name}): one net on the board, drawn as {kept.name!r}")
            else:
                at[n] = len(pins)
                pins.append(PinSpec(n, p.name, p.function) if moved else p)
    out.pins = pins


def _leave_out_mounts(out: SettledPins, pads: set[str]) -> None:
    """A mounting pin is drawn when its land exists, and is no reason to refuse."""
    lost = [p for p in out.pins if is_mount_label(p.number) and p.number not in pads]
    if lost:
        out.warnings.append(
            f"mounting pin(s) {[p.number for p in lost]} left out of the symbol: the "
            f"footprint has no land for them")
        out.pins = [p for p in out.pins if p not in lost]


def _settle_cut_lead(out: SettledPins, e: FootprintExtraction, pads: set[str]) -> None:
    """The middle lead of a DPAK is cut off and its net is on the tab. Some pin tables
    list both (2 Drain, 4 Drain), some only the lead; only the tab has a land.

    Nothing is settled when the two names differ, or another pin has no pad: then the
    footprint is of another package, or lacks a land.
    """
    orphans = [p for p in out.pins if p.number not in pads]
    if len(orphans) != 1 or not is_tab_family(e.package_family.strip()):
        return
    (lead,) = orphans
    tab = exposed_pad_number(e)
    if tab not in pads:
        return
    leads = {int(n) for n in pads - {tab} if n.isdigit()}
    if not lead.number.isdigit() or cut_lead(e, leads) != int(lead.number):
        # Or the lead has a land, the tab too, and the table numbers the tab once more.
        same = [p for p in out.pins if p is not lead and p.number == tab
                and terminal(p.name) == terminal(lead.name) is not None]
        if not same:
            return
    listed = next((p for p in out.pins if p.number == tab), None)
    named = listed is not None and not _is_pad(listed)
    hint = e.exposed_pad.net_hint if e.exposed_pad else None
    tab_net = terminal(listed.name if named else hint)
    unused = normalize_function(lead.function) == "nc"
    if not unused and tab_net not in (None, terminal(lead.name)):
        return
    out.pins.remove(lead)
    if unused:
        out.warnings.append(f"pin {lead.number} ({lead.name}) is a cut lead with no land; "
                            f"left out of the symbol")
        return
    if not named:
        out.pins = [*(p for p in out.pins if p.number != tab),
                    PinSpec(tab, lead.name, lead.function)]
        out.added.discard(tab)
    out.warnings.append(
        f"pin {lead.number} ({lead.name}) is a cut lead with no land: its net is on the tab, "
        f"which is pin {tab}. Wire pin {tab}")


def _misread_rails(pins: Sequence[PinSpec]) -> list[str]:
    """VCC read as an input, GND read as unconnected. One of several VCC pins may well be
    called passive: ERC checks the net by the others."""
    names = [p.name for p in pins]
    wrong = {p.number: rail for p in pins if (rail := misread_rail(p.name, p.function, names))}
    checked = {p.name for p in pins if p.number not in wrong}
    return [f"pin {p.number} ({p.name}) has the name of a {wrong[p.number]} pin and was read as "
            f"{p.function!r}: ERC does not check it as a {wrong[p.number]}. Compare both with the "
            f"datasheet's pin table"
            for p in pins if p.number in wrong
            and not (p.name in checked and normalize_function(p.function) == "passive")]


def _some(numbers: Sequence[str]) -> str:
    return f"{list(numbers[:5])}{'…' if len(numbers) > 5 else ''}"


def _renamed(pins: Sequence[PinSpec], labels: dict[str, str]) -> list[PinSpec]:
    """``pins`` with the exposed pad's label turned into its number, unless another pin
    has that number."""
    taken = {p.number for p in pins}
    numbers = [labels.get(p.number.strip().upper(), p.number) for p in pins]
    return [p if n in taken else PinSpec(n, p.name, p.function)
            for p, n in zip(pins, numbers, strict=True)]


def _is_word(number: str, pads: set[str]) -> bool:
    """A pin called GND where the pads have numbers: no lead's."""
    return not re.search(r"\d", number) and not _carries_no_net(number) and len(pads) > 2 and all(
        re.fullmatch(r"\d+", n) or _carries_no_net(n) for n in pads)


def _hint(e: FootprintExtraction) -> str:
    """What the reading says the exposed pad is connected to, or its label when that is
    a net and no other word."""
    if e.exposed_pad is not None and (e.exposed_pad.net_hint or "").strip():
        return e.exposed_pad.net_hint.strip()
    labels = [*([e.exposed_pad.number] if e.exposed_pad else []), *exposed_numbers(e)]
    return next((n.strip() for n in labels if n and land_number(n) is None
                 and not is_exposed_label(n)), "")


def _settle_exposed_pad(
    out: SettledPins, extraction: FootprintExtraction, pads: set[str] | None,
) -> None:
    """Give each exposed pad its pin, under the number the footprint uses."""
    number = exposed_pad_number(extraction)
    out.pins = _renamed(out.pins, exposed_labels(fold_exposed_pad(extraction)[0]))
    known = pads if pads is not None else {p.number.strip() for p in extraction.pads}
    if number is not None and pads is not None and number not in pads:
        number = None                               # the footprint was built without it
    stray = [i for i, p in enumerate(out.pins)
             if p.number not in known and p.number != number
             and (is_exposed_label(p.number) or _is_pad(p) or _is_word(p.number, known))]
    if number is None:
        if pads is None or not stray:
            return
        # A pin called EP, TAB or PAD: the land may have been drawn under a number.
        free = pads - {p.number for p in out.pins}
        if len(free) != 1 or len(stray) != 1:
            names = [f"{out.pins[i].number}:{out.pins[i].name}" for i in stray]
            out.warnings.append(
                f"exposed pad / tab pin(s) {names} left out of the symbol: the footprint "
                f"has no land for them")
            out.pins = [p for i, p in enumerate(out.pins) if i not in stray]
            return
        (number,) = free

    at = next((i for i, p in enumerate(out.pins) if p.number == number), None)
    if at is None and stray:
        own = extraction.exposed_pad.number if extraction.exposed_pad else None
        at = next((i for i in stray if out.pins[i].number == own), stray[0])
        stray.remove(at)
    at = _settle_other_pads(out, at, stray, number, pads)
    hint = _hint(extraction)
    listed = out.pins[at] if at is not None else None
    if listed is not None and not _is_pad(listed):
        # The pin table names the pad (GND, VIN): that settles the net.
        out.pins[at] = PinSpec(number, listed.name, listed.function)
        return

    grounded = _says_ground(hint) or (
        listed is not None and normalize_function(listed.function) == "ground")
    pin = PinSpec(number, listed.name if listed and listed.name != listed.number else "EP",
                  "ground" if grounded else "exposed_pad")
    if at is None:
        out.pins.append(pin)
        out.added.add(number)
    else:
        out.pins[at] = pin
    # The slug of a transistor or a diode is its drain, collector or cathode.
    power = part_names([*(p.name for p in out.pins if p.number != number)]).discrete
    out.warnings.append(_net_note(number, pin.name, hint, grounded=grounded, ground=not power))


def _settle_other_pads(
    out: SettledPins, at: int | None, stray: list[int], number: str, pads: set[str] | None,
) -> int | None:
    """What becomes of the pad-like pins beside the first exposed pad's: EP2 of a dual
    MOSFET is another net. The new place of the first one's pin is returned.

    One such pin and one land without a pin belong together. A second name for the same
    pad, or one that says nothing (TAB beside EP), is dropped, and so is a ground beside
    an EP nobody names: that is what the EP is on. Any other stays without a pad, and
    that is reported or refuses the symbol like every pin.
    """
    kept = out.pins[at] if at is not None else None
    if kept and _says_nothing(kept):
        ground = [out.pins[i] for i in stray if is_ground_name(out.pins[i].name)]
        if ground:
            kept = out.pins[at] = PinSpec(kept.number, ground[0].name, ground[0].function)
    free = (pads or set()) - {p.number for p in out.pins} - {number}
    pins: list[PinSpec] = []
    left_out = []
    for i, p in enumerate(out.pins):
        if i not in stray:
            pins.append(p)
        elif len(free) == len(stray) == 1:
            pins.append(PinSpec(*free, p.name, p.function))
        elif (kept and p.name == kept.name) or _says_nothing(p):
            left_out.append(f"{p.number}:{p.name}")
        else:
            pins.append(p)
    if left_out:
        out.warnings.append(f"pin(s) {left_out} left out of the symbol: taken for another name "
                            f"of the exposed pad, pin {number}")
    out.pins = pins
    return next((i for i, p in enumerate(pins) if p is kept), None)


def _says_nothing(p: PinSpec) -> bool:
    """EP, TAB, Thermal Pad: neither a net nor which pad, as EP2 would."""
    return p.name == "0" or (is_exposed_pad_name(p.name) and not p.name[-1].isdigit())


def _is_pad(p: PinSpec) -> bool:
    return is_exposed_pad_name(p.name) or normalize_function(p.function) == "exposed_pad"


def _says_ground(hint: str) -> bool:
    words = re.split(r"[^A-Za-z0-9+\-]+", hint.upper())
    return any(w and (is_ground_name(w) or w == "GROUNDED") for w in words) and not re.search(
        r"\b(NOT|NEVER|DO NOT|ISOLATED)\b", hint.upper())


def _net_note(number: str, name: str, hint: str, *, grounded: bool, ground: bool) -> str:
    if grounded:
        return (f"exposed pad {number} is drawn as pin {name!r} and taken for a ground pin, "
                f"as the datasheet says")
    says = f"the datasheet says {hint!r}" if hint else "the extraction does not say its net"
    # A FET's tab is its drain: "usually ground" would short it.
    usually = "" if hint or not ground else " (usually ground)"
    return (f"exposed pad {number} is drawn as pin {name!r}, type passive: {says}. "
            f"ERC will not check it. Connect it as the datasheet's layout section shows"
            f"{usually}")


def _cover(out: SettledPins, *, ball_grid: bool, drawn: bool) -> None:
    missing = out.uncovered_pads
    if ball_grid:
        # Pad lists of ball grids count depopulated balls; a pin for each would
        # be fiction.
        if drawn:
            out.warnings.append(
                f"{len(missing)} ball(s) have no pin in the symbol: {_some(missing)}. "
                f"Check that they are depopulated or no-connect")
        else:
            out.uncovered_pads = []
        return
    out.pins.extend(PinSpec(n, n, "unclassified") for n in missing)
    out.added.update(missing)
    out.warnings.append(
        f"{len(missing)} footprint pad(s) have no pin in the extraction: {_some(missing)}. "
        f"Each got a placeholder pin named by its number. Name them from the datasheet "
        f"before wiring")


__all__ = ["SettledPins", "settle_pins_against_pads"]
