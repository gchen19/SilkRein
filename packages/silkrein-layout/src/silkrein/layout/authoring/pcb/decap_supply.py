"""#1011 — the supply pin a ``decouples`` that names only its chip (``"U3"``) means.

A bypass capacitor closes a loop from a supply pin to ground. The supply side is
the one a placement can get wrong: a ground pad is near everywhere on a board with
a ground pour. So a target is never a ground pad, and among the chip's pads on the
capacitor's other net(s) it is the supply pin, not a control pin tied to the same
rail (a 555's reset, an enable). The pin's electrical type is read from the symbol.

One rule, three readers: the placer's seat (:func:`name_supply_pins`), the distance
in the placement report and the distance on a saved board (:func:`supply_pads`). The
seat is one pin; both distances are to the nearest supply pin of the chip, because the
spec named the chip and any of them serves.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from silkrein.core.control_nets import is_control_name
from silkrein.core.pin_limits import is_ground_name
from silkrein.parts.authoring.pcb.pin_pad_map import footprint_pad_names, pad_of_pin

from .decap_infer import _cap_farads, _load_pins, _natural, _pin_info, _typed
from .placer_anchor_geom import _is_ground_net


def _is_ground(name: str | None) -> bool:
    """``GND1``, ``GNDA``, ``GND_ISO`` and ``0V`` too, which ``_is_ground_net`` misses."""
    last = str(name or "").rpartition("/")[2]
    return _is_ground_net(name) or is_ground_name(last) or last.upper() == "EARTH"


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


def _named_pin(part, by_ref) -> tuple:
    """``(chip, pin, pad)`` of a ``decouples`` that names a pin of a part that is there."""
    ref, _, pin = str(getattr(part, "decouples", None) or "").partition(".")
    chip = by_ref.get(ref)
    if chip is None or not pin:
        return None, "", None
    return chip, pin, pad_of_pin(chip, pin)


def supply_pads(symbol: str, pad_nets: Mapping[str, str | None],
                cap_nets: Iterable[str | None]) -> list[str]:
    """The pads of a chip a capacitor on ``cap_nets`` may decouple, in pad order given.

    ``pad_nets`` is ``{pad: net}`` of the chip. ``power_in`` pins come first, then
    ``power_out`` (a regulator's output), then any pin that is not a control input;
    pads of the best kind present are returned. Empty when the two share only ground.
    """
    nets = {n for n in cap_nets if n and not _is_ground(n)}
    shared = [("", str(pad)) for pad, net in pad_nets.items() if net in nets]
    info = {rp: _pin_info(symbol, rp[1]) for rp in shared}
    # a ground pin on a net whose name does not say ground
    shared = [rp for rp in shared if not _is_ground(info[rp][1])] or shared
    plain = [rp for rp in shared if not is_control_name(info[rp][1])]
    best = _typed(plain, info, "power_in") or _typed(plain, info, "power_out") or plain or shared
    return [pad for _, pad in best]


def _nets_by_part(nets) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for n in nets:
        for ref, pad in n.nodes:
            out.setdefault(str(ref), {})[str(pad)] = n.name
    return out


def name_supply_pins(parts, nets) -> dict[str, str]:
    """``{cap: "U3.5"}`` for every ``decouples`` that names a chip and no pin.

    Several such capacitors on one chip and rail are spread over its supply pins,
    smallest value first; a pin another part names is used last. A capacitor that
    shares only ground with its chip is left out (:func:`unresolved`).
    """
    by_ref = {p.ref: p for p in parts}
    on = _nets_by_part(nets)
    taken = {str(p.decouples) for p in parts if p.decouples and "." in str(p.decouples)}
    waiting: dict[tuple[str, tuple[str, ...]], list] = {}
    for p in parts:
        chip = str(p.decouples or "")
        if not chip or "." in chip or chip not in by_ref:
            continue
        pads = supply_pads(str(getattr(by_ref[chip], "symbol", "") or ""),
                           on.get(chip, {}), on.get(p.ref, {}).values())
        if pads:
            waiting.setdefault((chip, tuple(pads)), []).append(p)
    out: dict[str, str] = {}
    for (chip, pads), caps in waiting.items():
        pins = sorted((f"{chip}.{pad}" for pad in pads), key=lambda t: t in taken)
        free = [t for t in pins if t not in taken] or pins
        ordered = sorted(caps, key=lambda c: (_cap_farads(c), _natural(c.ref)))
        out.update({c.ref: free[i % len(free)] for i, c in enumerate(ordered)})
    return out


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
