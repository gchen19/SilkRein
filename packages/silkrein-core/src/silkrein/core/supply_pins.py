"""The supply pin a ``decouples`` that names only its chip (``"U3"``) means (#1011).

One rule for the board and the sheet: the board seats and measures a capacitor by it
(``decap_supply`` of the layout package), and the sheet takes from it the unit of a part
placed per unit (``multi_unit_instances`` of the schematic package, #1255, #1303). Each
reads the pins from the symbols its own way, so ``pin_info`` is passed in:
``pin_info(symbol, pad)`` is ``(electrical type, pin name)``, ``("", "")`` when unknown.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping

from silkrein.core.component_values import parse_field
from silkrein.core.control_nets import is_control_name
from silkrein.core.pin_limits import is_ground_name

PinInfo = Callable[[str, str], tuple[str, str]]

GROUND_NET_RE = re.compile(r"(?i)(?:^|[/_])(?:a|p|d)?gnd\b|ground|^vss")


def is_ground(name: str | None) -> bool:
    """A ground net or pin: ``GND``, ``AGND``, ``VSS``, and ``GND1``, ``GNDA``, ``GND_ISO``
    and ``0V`` too, which ``GROUND_NET_RE`` misses."""
    last = str(name or "").rpartition("/")[2]
    return bool(GROUND_NET_RE.search(str(name or ""))) or is_ground_name(last) \
        or last.upper() == "EARTH"


def farads(part) -> float:
    """The value of a capacitor, also with its rating behind it (``100uF 35V``); infinite when
    it cannot be read."""
    try:
        v = parse_field(getattr(part, "value", None))
    except Exception:
        v = None
    return v if v is not None and v > 0 else float("inf")


def natural(ref: str) -> tuple[str, int, str]:
    """``C2`` before ``C10``."""
    head = ref.rstrip("0123456789")
    tail = ref[len(head):]
    return (head, int(tail) if tail else -1, ref)


def typed(pins, info, etype: str) -> list[tuple[str, str]]:
    """The pins typed ``etype``, plus the pins of the same IC that carry the
    same NAME (KiCad's stacked pins: one ``VDD`` is ``power_in``, the hidden
    copies stacked on it are ``passive``)."""
    names = {(rp[0], info[rp][1]) for rp in pins if info[rp][0] == etype}
    return [rp for rp in pins
            if info[rp][0] == etype or (info[rp][1] and (rp[0], info[rp][1]) in names)]


def supply_pads(symbol: str, pad_nets: Mapping[str, str | None],
                cap_nets: Iterable[str | None], pin_info: PinInfo) -> list[str]:
    """The pads of a chip a capacitor on ``cap_nets`` may decouple, in pad order given.

    ``pad_nets`` is ``{pad: net}`` of the chip. ``power_in`` pins come first, then
    ``power_out`` (a regulator's output), then any pin that is not a control input;
    pads of the best kind present are returned. Empty when the two share only ground.
    """
    nets = {n for n in cap_nets if n and not is_ground(n)}
    shared = [("", str(pad)) for pad, net in pad_nets.items() if net in nets]
    info = {rp: pin_info(symbol, rp[1]) for rp in shared}
    # a ground pin on a net whose name does not say ground
    shared = [rp for rp in shared if not is_ground(info[rp][1])] or shared
    plain = [rp for rp in shared if not is_control_name(info[rp][1])]
    best = typed(plain, info, "power_in") or typed(plain, info, "power_out") or plain or shared
    return [pad for _, pad in best]


def nets_by_part(nets) -> dict[str, dict[str, str]]:
    """``{ref: {pad: net name}}``."""
    out: dict[str, dict[str, str]] = {}
    for n in nets:
        for ref, pad in n.nodes:
            out.setdefault(str(ref), {})[str(pad)] = n.name
    return out


def name_supply_pins(parts, nets, pin_info: PinInfo) -> dict[str, str]:
    """``{cap: "U3.5"}`` for every ``decouples`` that names a chip and no pin.

    Several such capacitors on one chip and rail are spread over its supply pins,
    smallest value first; a pin another part names is used last. A capacitor that
    shares only ground with its chip is left out.
    """
    by_ref = {p.ref: p for p in parts}
    on = nets_by_part(nets)
    taken = {str(p.decouples) for p in parts if p.decouples and "." in str(p.decouples)}
    waiting: dict[tuple[str, tuple[str, ...]], list] = {}
    for p in parts:
        chip = str(p.decouples or "")
        if not chip or "." in chip or chip not in by_ref:
            continue
        pads = supply_pads(str(getattr(by_ref[chip], "symbol", "") or ""),
                           on.get(chip, {}), on.get(p.ref, {}).values(), pin_info)
        if pads:
            waiting.setdefault((chip, tuple(pads)), []).append(p)
    out: dict[str, str] = {}
    for (chip, pads), caps in waiting.items():
        pins = sorted((f"{chip}.{pad}" for pad in pads), key=lambda t: t in taken)
        free = [t for t in pins if t not in taken] or pins
        ordered = sorted(caps, key=lambda c: (farads(c), natural(c.ref)))
        out.update({c.ref: free[i % len(free)] for i, c in enumerate(ordered)})
    return out
