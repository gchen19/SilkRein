"""#1011 — the supply pin a ``decouples`` that names only its chip (``"U3"``) means.

A bypass capacitor closes a loop from a supply pin to ground. The supply side is
the one a placement can get wrong: a ground pad is near everywhere on a board with
a ground pour. So a target is never a ground pad, and among the chip's pads on the
capacitor's other net(s) it is the supply pin, not a control pin tied to the same
rail (a 555's reset, an enable). The pin's electrical type is read from the symbol.

One rule, three readers: the placer's seat (:func:`name_supply_pins`), the distance
in the placement report and the distance on a saved board (:func:`supply_pads`).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

from silkrein.core.control_nets import is_control_name

from .decap_infer import _cap_farads, _natural, _pin_info, _typed
from .placer_anchor_geom import _is_ground_net


def supply_pads(symbol: str, pad_nets: Mapping[str, str | None],
                cap_nets: Iterable[str | None]) -> list[str]:
    """The pads of a chip a capacitor on ``cap_nets`` may decouple, in pad order given.

    ``pad_nets`` is ``{pad: net}`` of the chip. ``power_in`` pins come first, then
    ``power_out`` (a regulator's output), then any pin that is not a control input;
    pads of the best kind present are returned. Empty when the two share only ground.
    """
    nets = {n for n in cap_nets if n and not _is_ground_net(n)}
    shared = [("", str(pad)) for pad, net in pad_nets.items() if net in nets]
    info = {rp: _pin_info(symbol, rp[1]) for rp in shared}
    # a ground pin on a net whose name does not say ground ("0V")
    shared = [rp for rp in shared if not _is_ground_net(info[rp][1])] or shared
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
    shares only ground with its chip is left out: there is no pin to seat it at.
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


def guessed_pairs(inferred: Mapping[str, str], nets) -> dict[str, dict[str, str]]:
    """``{rail: {cap: "U1.3"}}`` where which capacitor belongs to which chip is a guess:
    several undeclared capacitors shared out over several chips on one rail."""
    out: dict[str, dict[str, str]] = {}
    for n in nets:
        if _is_ground_net(n.name):
            continue
        refs = {str(r) for r, _ in n.nodes}
        nodes = {f"{r}.{p}" for r, p in n.nodes}
        caps = {c: t for c, t in inferred.items() if c in refs and t in nodes}
        if len(caps) > 1 and len({t.partition(".")[0] for t in caps.values()}) > 1:
            out[n.name] = dict(sorted(caps.items()))
    return out


def guess_warnings(guessed: Mapping[str, Mapping[str, str]]) -> list[str]:
    return [f"decouples_guessed: {rail} feeds several chips and no capacitor on it says which "
            f"one it is for; placed as {', '.join(f'{c}->{t}' for c, t in pairs.items())}. "
            "Declare `decouples` (\"U3.5\") to choose."
            for rail, pairs in guessed.items()]
