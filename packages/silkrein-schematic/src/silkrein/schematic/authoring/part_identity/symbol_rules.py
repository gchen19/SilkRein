"""Symbol rule violations: a part drawn with a symbol that does not express what it is (#366).

Owner rule O13. A chip on a pin-header symbol reads as a header, and a layout that follows
the conventions of a part's kind cannot follow them for a part it cannot see. Each violation
names the part, what it is, how that is known, and the symbol to use WHEN one exists whose
pin numbers agree with the nets and the package. A symbol that exists but disagrees is named
as such and never offered: swapping it in would draw a different circuit.

A chip that nothing identifies further (``MCU``, ``LOAD``) gets the mild rule
``parts.strip_without_pin_names``, one row for the sheet. No part is in two rows.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from silkrein.core.authoring.sch.net_roles import is_ground_net
from silkrein.parts.authoring.stock_symbols import StockIndex, described, stock_index

from .identify import PartIdentity, pad_order
from .kinds import KINDS, OPPOSITE, TRANSISTORS, footprint_kind, reference_kind
from .rails import is_below_ground, is_lower

#: Each rule and its severity in ``check_spec``. None refuses a build.
RULES: dict[str, str] = {
    "parts.chip_as_connector": "warning",
    "parts.symbol_wrong_kind": "warning",
    "parts.symbol_wrong_polarity": "warning",
    "parts.symbol_wrong_pins": "warning",
    "parts.anonymous_symbol": "warning",
    "parts.unpolarised_symbol": "warning",
    "parts.connector_as_chip": "warning",
    "parts.strip_without_pin_names": "info",
}
_STILL = frozenset({"connector", "test_point", "mechanical", "unknown"})
_CHIPS = frozenset({"linear_regulator", "switching_regulator", "charge_pump", "mcu", "ic",
                    "voltage_reference", "shunt_reference", "opamp", "comparator"})
#: Kinds that ``default_symbol_for`` gives the resistor symbol when the spec names none.
_NOT_A_RESISTOR = _CHIPS | TRANSISTORS | {"crystal", "switch", "fuse", "battery", "thyristor",
                                          "transformer", "relay", "resistor_array"}
_GRAPHICS = re.compile(r"\((polyline|arc|bezier|circle|text)\b")


@dataclass(frozen=True)
class Violation:
    """One broken symbol rule. ``replacement`` is a symbol that fits as it stands;
    ``rejected`` one that KiCad has for the part and that the nets contradict."""

    rule: str
    refs: tuple[str, ...]
    message: str
    kind: str
    evidence: str
    replacement: str | None = None
    rejected: str | None = None

    def row(self) -> dict:
        """The ``{rule, message, refs, nets}`` row the spec check makes a finding of."""
        return {"rule": self.rule, "message": self.message, "refs": list(self.refs), "nets": ()}


def _who(p: PartIdentity) -> str:
    return f"{p.ref} ({', '.join(x for x in (p.value, p.footprint) if x) or p.symbol})"


def _advice(p: PartIdentity, swap: str | None) -> str:
    """What to do about ``p``: the swap, why the obvious one is wrong, or what is missing."""
    if swap:
        proof = "its pin numbers agree with the nets and the package" \
            if (swap == p.stock.lib_id and p.stock.proven) or swap.startswith("Device:") else \
            "its pins are where the spec says they are" if swap != p.stock.lib_id else \
            "it is drawn for this package and nothing in the spec contradicts its pin numbers"
        return f'Use "symbol": "{swap}": {proof}.'
    if p.stock.lib_id and p.stock.why:
        return (f"KiCad has {p.stock.lib_id} ({described(p.stock.pin_map)}), but it does not "
                f"fit this part as wired: {p.stock.why}. Do not swap it in; check the pinout in "
                "the datasheet first.")
    if p.stock.exact and p.stock.named:
        return (f"KiCad's {p.stock.named} is not drawn for this package by name, so nothing says "
                "that its pin numbers fit: compare them with the datasheet before you use it, or "
                'give the part a "symbol" of its own under "_lib_symbols".')
    return ("No installed KiCad symbol was found whose pin numbers are proven to fit; give it "
            'a "symbol" that shows what it is and names its pins (one under "_lib_symbols" '
            "will do).")


def _violation(rule: str, p: PartIdentity, fault: str, swap: str | None) -> Violation:
    rejected = p.stock.lib_id if not swap and p.stock.why else None
    return Violation(rule, (p.ref,), f"{_who(p)} {fault}. {_advice(p, swap)}", p.kind,
                     p.conflict or p.evidence, swap, rejected)


def _stock_swap(p: PartIdentity) -> str | None:
    return p.stock.lib_id if p.stock.agrees else None


def _plain_swap(p: PartIdentity, index: StockIndex) -> str | None:
    """The ``Device`` symbol of a two-pin part, whose two pins are alike, or of a four-pad
    crystal with its case pads on ground."""
    nets = {pad: pin.net for pad, pin in p.pins.items()}
    name = {"resistor": "Device:R", "capacitor": "Device:C", "inductor": "Device:L",
            "ferrite_bead": "Device:FerriteBead", "fuse": "Device:Fuse",
            "crystal": "Device:Crystal"}.get(p.kind)
    if p.kind == "crystal" and set(nets) == {"1", "2", "3", "4"} \
            and is_ground_net(nets["2"]) and is_ground_net(nets["4"]):
        name = "Device:Crystal_GND24"
    return name if name and set(index.pins(name)) == set(nets) else None


_TERMINALS = {"gate": "G", "drain": "D", "source": "S", "base": "B", "collector": "C",
              "emitter": "E"}


def by_terminals(p: PartIdentity, index: StockIndex) -> str | None:
    """The library symbol of a transistor whose polarity and terminals are known:
    ``Q_NMOS_GSD`` for one with the gate on pad 1, the source on 2 and the drain on 3, and
    ``Device:Q_NMOS`` for one the spec wires by ``G``, ``D`` and ``S``."""
    if p.kind not in OPPOSITE:
        return None
    pads = {pad: _TERMINALS.get(pin.role) for pad, pin in p.pins.items()}
    if len(pads) != 3 or None in pads.values() or len(set(pads.values())) != 3:
        return None
    name = f"Q_{p.kind.upper()}"
    if set(pads) == {"1", "2", "3"}:
        lib = "Transistor_FET" if p.kind in ("nmos", "pmos") else "Transistor_BJT"
        name = f"{lib}:{name}_{''.join(pads[q] for q in '123')}"
    else:
        name = f"Device:{name}"
    return name if {pad: pin.name for pad, pin in index.pins(name).items()} == pads else None


def _strip(p: PartIdentity, index: StockIndex) -> Violation | None:
    """A part that is not a connector on a pin-header symbol. ``None`` for a stand-in, which
    the mild rule takes."""
    if not p.stock.named and p.kind in ("ic", "mcu"):
        return None
    return _violation("parts.chip_as_connector", p,
                      f"is {p.words} ({p.evidence}) but is drawn with the pin-header symbol "
                      f"{p.symbol}, so it reads as a connector",
                      _stock_swap(p) or _plain_swap(p, index)
                      or (None if p.stock.why else by_terminals(p, index)))


def _polarity(p: PartIdentity, index: StockIndex) -> Violation:
    """The value proves the other polarity than the symbol draws."""
    swap = _stock_swap(p)
    drawn, right = str(p.symbol_kind), str(p.stock.kind)
    if swap is None:
        lib, _, name = p.symbol.partition(":")
        pair = {"nmos": "NMOS", "pmos": "PMOS", "npn": "NPN", "pnp": "PNP"}
        twin = f"{lib}:{name.replace(pair[drawn], pair[right])}"
        same = {pad: pin.name for pad, pin in index.pins(twin).items()}
        if twin != p.symbol and same and same == {
                pad: pin.name for pad, pin in index.pins(p.symbol).items()}:
            swap = twin
    fault = (f"is {KINDS[right]} (its value is KiCad's {p.stock.named}) but its symbol "
             f"{p.symbol} draws {KINDS[drawn]}, with the arrow the other way")
    return _violation("parts.symbol_wrong_polarity", p, fault, swap)


def _drawn_wrong(p: PartIdentity, index: StockIndex) -> Violation | None:
    drawn = p.symbol_kind
    if p.conflict and drawn in OPPOSITE and p.stock.kind == OPPOSITE[drawn]:
        return _polarity(p, index)
    if p.conflict:
        return _violation("parts.symbol_wrong_kind", p, f"is drawn wrongly: {p.conflict}",
                          _stock_swap(p))
    if p.kind == "led" and drawn == "diode" and p.symbol.startswith(("Device:", "Diode:")):
        swap = "Device:LED" if _same_pins(index, p.symbol, "Device:LED") else None
        return _violation("parts.symbol_wrong_kind", p,
                          f"is an LED ({p.evidence}) but its symbol {p.symbol} draws a plain "
                          "diode", swap)
    if p.kind == "polarized_capacitor" and drawn in (None, "capacitor") \
            and p.symbol.startswith("Device:C"):
        return _unpolarised(p)
    if not p.given and p.symbol.startswith("Device:") and p.kind in _NOT_A_RESISTOR:
        return _violation("parts.symbol_wrong_kind", p,
                          f"is {p.words} ({p.evidence}) but names no \"symbol\", so it is drawn "
                          f"as {p.symbol}", _stock_swap(p) or _plain_swap(p, index))
    return None


def _wrong_pins(p: PartIdentity) -> Violation | None:
    """A named symbol whose pin numbers are not the part's: it draws a different circuit."""
    if not p.against:
        return None
    return _violation("parts.symbol_wrong_pins", p,
                      f"is drawn with {p.symbol}, whose pins are not the part's as wired: "
                      f"{'; '.join(p.against)}", _stock_swap(p))


def _same_pins(index: StockIndex, a: str, b: str) -> bool:
    def names(lib_id: str) -> dict[str, str]:
        return {pad: pin.name for pad, pin in index.pins(lib_id).items()}
    return bool(names(b)) and names(a) == names(b)


def _unpolarised(p: PartIdentity) -> Violation:
    """KiCad's ``CP_*`` footprints and its polarised symbol both number the + side 1, so the
    swap fits unless the nets say that pad 1 is the lower side."""
    pad1, pad2 = (p.pins[q].net if q in p.pins else None for q in ("1", "2"))
    fault = f"is a polarised capacitor ({p.evidence}) but its symbol {p.symbol} shows no polarity"
    if is_lower(pad1, pad2):
        swap = None
        advice = (f"Device:C_Polarized would put its + side, pin 1, on {pad1!r} and its - side on "
                  f"{pad2!r}: check which pad is + before you use it.")
    else:
        swap = "Device:C_Polarized"
        advice = (f'Use "symbol": "{swap}": its pin 1 is the + side, as pad 1 of the footprint is.')
    return Violation("parts.unpolarised_symbol", (p.ref,), f"{_who(p)} {fault}. {advice}", p.kind,
                     p.evidence, swap, None if swap else "Device:C_Polarized")


def _reversed(p: PartIdentity) -> Violation | None:
    """A polarised capacitor whose + side is on the lower of two nets that say so."""
    plus, minus = (next((q.net for q in p.pins.values() if q.role == role), None)
                   for role in ("positive", "negative"))
    if p.kind != "polarized_capacitor" or not plus or not minus or not is_lower(plus, minus) \
            or not (is_ground_net(plus) or is_below_ground(plus)):
        return None
    return Violation(
        "parts.symbol_wrong_polarity", (p.ref,),
        f"{_who(p)} is a polarised capacitor with its + side on {plus!r} and its - side on "
        f"{minus!r}, which is higher. Turn it round, or it fails when the board is powered.",
        p.kind, p.evidence)


def _anonymous(p: PartIdentity, block: str) -> Violation | None:
    """A transistor or diode as a plain box: no terminal is named and nothing but the box is
    drawn. A vendor's symbol that draws the part and leaves its pins unnamed is fine."""
    if p.kind not in TRANSISTORS | {"diode", "led"} or not block or _GRAPHICS.search(block) \
            or any(pin.name and pin.evidence.startswith("symbol ") for pin in p.pins.values()):
        return None
    return _violation("parts.anonymous_symbol", p,
                      f"is {p.words} ({p.evidence}) but its symbol {p.symbol} is a box whose "
                      "pins have no names", _stock_swap(p))


def _connector(p: PartIdentity, made_for_one: bool) -> Violation | None:
    """A connector drawn as a chip; only where the footprint says connector as well."""
    if not made_for_one or p.symbol_kind not in _CHIPS:
        return None
    wired = len(p.pins)
    return Violation(
        "parts.connector_as_chip", (p.ref,),
        f"{_who(p)} is a connector (reference and footprint) but its symbol {p.symbol} draws "
        f"{KINDS[p.symbol_kind]}. Use a connector symbol with its {wired} pins in their "
        "physical order.", "connector", f"reference {p.ref} and footprint {p.footprint}")


def symbol_violations(parts: Mapping[str, PartIdentity], spec: Mapping,
                      index: StockIndex | None = None) -> list[Violation]:
    """Every broken symbol rule of ``spec``, one per part, in the spec's order; the stand-ins
    share one row at the end."""
    index = stock_index() if index is None else index
    blocks = spec.get("_lib_symbols") or {}
    out: list[Violation] = []
    plain: list[str] = []
    for p in parts.values():
        if not any(pin.net for pin in p.pins.values()):
            continue                                            # a logo, a fiducial, a hole
        plug = footprint_kind(p.footprint) == "connector"
        if p.kind == "connector" or (plug and reference_kind(p.ref) == "connector"):
            hit = _connector(p, plug and reference_kind(p.ref) == "connector")
        elif p.strip:
            hit = None if p.kind in _STILL else _strip(p, index)
            if hit is None and p.kind in _CHIPS and not spec.get("synth_ic_symbols"):
                plain.append(p.ref)
        elif p.symbol.startswith("kicad_mcp_synth:"):
            hit = None
        else:
            hit = _drawn_wrong(p, index) or _wrong_pins(p) or _reversed(p) \
                or _anonymous(p, blocks.get(p.symbol, ""))
        if hit:
            out.append(hit)
    if plain:
        out.append(_stand_ins(sorted(plain, key=pad_order)))
    return out


def _stand_ins(refs: list[str]) -> Violation:
    return Violation(
        "parts.strip_without_pin_names", tuple(refs),
        f"{len(refs)} IC(s) are drawn as a connector strip, so the sheet shows pad numbers and "
        f"no pin names: {', '.join(refs)}. Their values match no KiCad symbol, so only you can say "
        'what the pins are: give each a "symbol" that names them (KiCad\'s own, or one under '
        '"_lib_symbols").', "ic", "the value matches no KiCad symbol")

