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
from silkrein.parts.authoring.pcb.pin_pad_map import footprint_pad_names, pad_of_pin

from .decap_infer import _load_pins, _pin_info


def on_pads(parts) -> list:
    """``parts`` with every ``decouples`` that names a pin written as the pad that pin lands
    on (#1269): ``"U1.VCC"`` of a ``pin_map``, ``"Q1.D"`` on a SOT-23. Everything the board
    seats or measures a capacitor by looks the name up among the pads. A pin that reaches no
    pad stays as it is (:func:`without_pad`). A list with no such name comes back equal."""
    by_ref = {p.ref: p for p in parts}
    out = []
    for p in parts:
        chip, pin, pad = _named_pin(p, by_ref)
        out.append(p if pad in (None, pin) else replace(p, decouples=f"{chip.ref}.{pad}"))
    return out


def without_pad(parts) -> dict[str, str]:
    """``{cap: "U1.9"}`` for a ``decouples`` whose pin has no pad on the chip's footprint."""
    by_ref = {p.ref: p for p in parts}
    out = {}
    for p in parts:
        chip, pin, pad = _named_pin(p, by_ref)
        if pin and pad is None and footprint_pad_names(chip):
            out[p.ref] = str(p.decouples)
    return dict(sorted(out.items()))


def instead_of_no_pad(parts, nets) -> dict[str, str]:
    """``{cap: "U1.8"}``: the supply pin of the chip for each capacitor :func:`without_pad`
    names (#1323), as if it had named the chip only. One that shares nothing but ground with
    the chip is left out."""
    lost = without_pad(parts)
    bare = [replace(p, decouples=lost[p.ref].partition(".")[0]) if p.ref in lost else p
            for p in parts]
    return {ref: pin for ref, pin in name_supply_pins(bare, nets).items() if ref in lost}


def _named_pin(part, by_ref) -> tuple:
    """``(chip, pin, pad)`` of a ``decouples`` that names a pin of a part that is there."""
    ref, _, pin = str(getattr(part, "decouples", None) or "").partition(".")
    chip = by_ref.get(ref)
    if chip is None or not pin:
        return None, "", None
    return chip, pin, pad_of_pin(chip, pin)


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
    nothing, and its rail feeds more than one, or the capacitors on it went to more than one."""
    by_ref = {p.ref: p for p in parts}
    out: dict[str, dict[str, str]] = {}
    for n in nets:
        if _is_ground(n.name):
            continue
        refs = {str(r) for r, _ in n.nodes}
        nodes = {f"{r}.{p}" for r, p in n.nodes}
        caps = {c: t for c, t in inferred.items() if c in refs and t in nodes}
        chips = {r for r, _ in _load_pins(n, by_ref) or ()}
        chips |= {t.partition(".")[0] for t in caps.values() if t.startswith("U")}
        if caps and len(chips) > 1:
            out[n.name] = dict(sorted(caps.items()))
    return out


def guess_report(inferred: Mapping[str, str], circuit) -> dict:
    """What the placement report says of the capacitors the spec says nothing of:
    ``decouples_guessed`` (:func:`guessed_pairs`) and ``decouples_drawn``, those placed at the chip
    the schematic draws them at (#1305; absent where nobody worked that out). The pin may be
    another one of the chip: under an array a capacitor can be moved to a free ball."""
    def chip(target):
        return str(target).partition(".")[0]
    drawn = circuit.decoupling
    same = sorted(c for c, t in inferred.items() if chip(drawn.get(c, "")) == chip(t))
    return {"decouples_guessed": guessed_pairs(inferred, circuit.parts, circuit.nets),
            **({"decouples_drawn": same} if drawn else {})}


def supply_warnings(report: Mapping) -> list[str]:
    """What the placement report says of capacitors nobody can place for certain."""
    said = []
    lost = report.get("decouples_unresolved") or {}
    if lost:
        said.append(f"decouples_unresolved: {_arrows(lost)}: the two share no net but ground, so "
                    "there is no supply pin to place the capacitor at. Check the ref.")
    no_pad = report.get("decouples_without_pad") or {}
    if no_pad:
        said.append(f"decouples_without_pad: {_arrows(no_pad)}: the chip's footprint has no pad "
                    "for that pin, so the capacitor was not placed at it and its distance was "
                    "not measured. Name a pin that has a pad, or give the chip a pin_map.")
    for rail, pairs in (report.get("decouples_guessed") or {}).items():
        drawn = [c for c in pairs if c in (report.get("decouples_drawn") or ())]
        which = "" if not drawn else ", where the schematic draws them" \
            if len(drawn) == len(pairs) else f", where the schematic draws {', '.join(drawn)}"
        write = ", ".join(f'"decouples": "{to}" on {cap}' for cap, to in sorted(pairs.items()))
        said.append(f"decouples_guessed: {rail} has several chips and nothing says which one "
                    f"{', '.join(pairs)} {'is' if len(pairs) == 1 else 'are'} for; placed as "
                    f"{_arrows(pairs)}{which}. To keep this, write {write}; to choose, "
                    "name another pin.")
    return said


def _arrows(pairs: Mapping[str, str]) -> str:
    return ", ".join(f"{cap}->{to}" for cap, to in sorted(pairs.items()))
