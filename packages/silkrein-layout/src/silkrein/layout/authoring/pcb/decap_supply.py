"""#1011 — the supply pin a ``decouples`` that names only its chip (``"U3"``) means.

A bypass capacitor closes a loop from a supply pin to ground. The supply side is
the one a placement can get wrong: a ground pad is near everywhere on a board with
a ground pour. So a target is never a ground pad, and among the chip's pads on the
capacitor's other net(s) it is the supply pin, not a control pin tied to the same
rail (a 555's reset, an enable). The pin's electrical type is read from the symbol.

The rule is :mod:`silkrein.core.supply_pins`, which the sheet reads too. On the board it has
three readers: the placer's seat (:func:`name_supply_pins`), the distance
in the placement report and the distance on a saved board (:func:`supply_pads`). The
seat is one pin; both distances are to the nearest supply pin of the chip, because the
spec named the chip and any of them serves.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from silkrein.core import supply_pins
from silkrein.core.supply_pins import is_ground as _is_ground

from .decap_infer import _load_pins, _pin_info


def supply_pads(symbol: str, pad_nets: Mapping[str, str | None],
                cap_nets: Iterable[str | None]) -> list[str]:
    """:func:`silkrein.core.supply_pins.supply_pads`, the pins read from KiCad's symbols."""
    return supply_pins.supply_pads(symbol, pad_nets, cap_nets, _pin_info)


def name_supply_pins(parts, nets) -> dict[str, str]:
    """:func:`silkrein.core.supply_pins.name_supply_pins`, the pins read from KiCad's symbols.
    A capacitor that shares only ground with its chip is left out (:func:`unresolved`)."""
    return supply_pins.name_supply_pins(parts, nets, _pin_info)


def with_supply_pins(parts, nets) -> tuple[list, dict[str, str]]:
    """``parts`` with every bare ``decouples`` written as the pin it means, and those pins:
    ``"U3"`` is U3's supply pin, not the middle of its pads."""
    named = name_supply_pins(parts, nets)
    return [replace(p, decouples=named.get(p.ref, p.decouples)) for p in parts], named


def unresolved(parts, named: Mapping[str, str]) -> dict[str, str]:
    """``{cap: "U3"}`` for a ``decouples`` that names a chip on the board which shares no
    net but ground with the capacitor: there is no pin to seat it at or measure it to."""
    refs = {p.ref for p in parts}
    return {p.ref: str(p.decouples) for p in parts
            if str(p.decouples or "") in refs and p.ref not in named}


def guessed_pairs(inferred: Mapping[str, str], parts, nets) -> dict[str, dict[str, str]]:
    """``{rail: {cap: "U1.3"}}`` where which chip a capacitor is for is a guess: it says
    nothing, and its rail feeds more than one."""
    by_ref = {p.ref: p for p in parts}
    out: dict[str, dict[str, str]] = {}
    for n in nets:
        if _is_ground(n.name) or len({r for r, _ in _load_pins(n, by_ref) or ()}) < 2:
            continue
        refs = {str(r) for r, _ in n.nodes}
        nodes = {f"{r}.{p}" for r, p in n.nodes}
        caps = {c: t for c, t in inferred.items() if c in refs and t in nodes}
        if caps:
            out[n.name] = dict(sorted(caps.items()))
    return out


def supply_warnings(report: Mapping) -> list[str]:
    """What the placement report says of capacitors nobody can place for certain."""
    said = []
    lost = report.get("decouples_unresolved") or {}
    if lost:
        said.append(f"decouples_unresolved: {_arrows(lost)}: the two share no net but ground, so "
                    "there is no supply pin to place the capacitor at. Check the ref.")
    for rail, pairs in (report.get("decouples_guessed") or {}).items():
        said.append(f"decouples_guessed: {rail} feeds several chips and nothing says which one "
                    f"{', '.join(pairs)} {'is' if len(pairs) == 1 else 'are'} for; placed as "
                    f"{_arrows(pairs)}. Declare `decouples` (\"U3.5\") to choose.")
    return said


def _arrows(pairs: Mapping[str, str]) -> str:
    return ", ".join(f"{cap}->{to}" for cap, to in sorted(pairs.items()))
