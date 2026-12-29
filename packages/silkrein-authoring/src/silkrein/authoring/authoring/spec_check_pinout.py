"""``parts.pinout_mismatch`` — a strip whose pads disagree with the part's stock symbol (#366).

An IC drawn as ``Connector_Generic:Conn_*`` has no pin names, so nothing on the sheet or in
ERC can say that pad 1 is wired as the wrong pin. KiCad's stock libraries know the pinout of
many such parts. The rule compares, and speaks only when the answer needs no guess:

* the part's value (or MPN) IS a stock symbol's name, or the name up to an order-code
  suffix: ``MCP1700-3.3`` → ``MCP1700`` → ``MCP1700x-330xxTT``;
* the symbol's own footprint is the package the spec uses, by name;
* every stock symbol that passes both agrees on which pads are ground and which are supply;
* and the spec has them crossed: a stock ground pad on a positive supply net AND a stock
  supply pad on a ground net.

Anything less (another package, a family whose variants differ, one odd pin) is silent: a
pinout this rule does not mention has not been checked. A library that cannot be read is
one with nothing to compare; it never stops the rest of the spec check.
"""
from __future__ import annotations

from collections.abc import Mapping

from silkrein.core.authoring.sch.net_roles import is_ground_net
from silkrein.parts.authoring.stock_symbols import (
    StockIndex,
    described,
    pads_by_ref,
    part_numbers,
    stock_index,
    voltage_variants,
)
from silkrein.schematic.authoring.part_identity.kinds import is_strip
from silkrein.schematic.authoring.part_identity.rails import is_ground_name, is_positive_supply


def _rails(lib_id: str, index: StockIndex) -> tuple[frozenset, frozenset] | None:
    """``(ground pads, supply pads)`` of a stock symbol; ``None`` for one without both."""
    pins = {pad: pin.name for pad, pin in index.pins(lib_id).items()
            if pin.type in ("power_in", "power_out")}
    ground = frozenset(pad for pad, name in pins.items() if is_ground_net(name))
    supply = frozenset(pad for pad, name in pins.items() if not is_ground_net(name)
                       and not name.upper().startswith(("V-", "VEE", "-")))
    return (ground, supply) if ground and supply else None


def _stock_rails(part, index: StockIndex) -> tuple | None:
    """``(lib_id, (ground, supply))`` when the stock symbols for ``part`` agree."""
    for base in part_numbers(part.value, (part.properties or {}).get("MPN")):
        found = index.candidates(base, part.footprint)
        if not found:
            continue
        rails = {_rails(lib_id, index) for lib_id in found}
        named = voltage_variants(found, base, str(part.value)) or found
        return (named[0], rails.pop()) if len(rails) == 1 and None not in rails else None
    return None


def _strips(circuit) -> list:
    """The ``U*`` parts drawn as a pin-header symbol, one entry per ref."""
    from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
    of = {p.ref: p for p in reversed(circuit.parts) if p.ref[:1] == "U"}
    return [of[r] for r in sorted(of)
            if is_strip(of[r].symbol or default_symbol_for(r, of[r].footprint))]


def pinout_mismatches(circuit, index: StockIndex | None = None) -> list[dict]:
    """``parts.pinout_mismatch`` rows; none where KiCad's libraries are not installed."""
    strips = _strips(circuit)
    if not strips:
        return []
    index = stock_index() if index is None else index
    pads_of = pads_by_ref((n.name, n.nodes) for n in circuit.nets)
    return [row for part in strips
            if (known := _stock_rails(part, index))
            and (row := _row(part, pads_of.get(part.ref, {}), *known, index))]


def _row(part, pads: Mapping[str, str], lib_id: str, rails: tuple, index: StockIndex
         ) -> dict | None:
    ground, supply = rails
    hot = sorted(p for p in ground if is_positive_supply(pads.get(p, "")))
    cold = sorted(p for p in supply if is_ground_name(pads.get(p)))
    if not hot or not cold:
        return None
    pins = index.pins(lib_id)
    drawn = ", ".join(f"{pad} on {pads[pad]!r}" for pad in sorted(ground | supply) if pad in pads)
    return {
        "rule": "parts.pinout_mismatch",
        "message": f"{part.ref} ({part.value}, {part.footprint}) is drawn as a plain strip "
                   f"and its pads disagree with the library symbol {lib_id}: it has "
                   f"{described(pins)}, the spec has {drawn}. Check the datasheet's pinout for "
                   "this package and rewire the pads that are wrong. Do not swap the symbol in "
                   "before that: it would draw a different circuit.",
        "refs": [part.ref], "nets": sorted({pads[p] for p in hot + cold})}
