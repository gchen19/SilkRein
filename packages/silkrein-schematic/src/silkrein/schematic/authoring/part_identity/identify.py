"""What each part of a spec IS, before anything is placed (#366).

Evidence is weighed in this order; the first that speaks wins, and ``confidence`` says how
far to trust it:

1. declared in the spec: ``parts[].type``, ``parts[].pins`` (``{"5": {"name": "FB", "role":
   "feedback"}}``), then a pin list written in ``purpose`` (``Pin 1=GND, 2=VOUT, 3=VIN``);
2. the symbol's own library and pin names;
3. a stock KiCad symbol the value names, its pin numbers in agreement with the nets;
4. a word in the value (``LDO_3V3``);
5. the netlist around the part;
6. the letters of the reference designator.

Two sources that contradict each other give ``unknown`` and a ``conflict`` that says why.
A pin NUMBER alone is never evidence. Pure: nothing is written, and the same spec gives the
same answer on the same symbol libraries.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from silkrein.core.authoring.sch.net_roles import rail_role
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkrein.parts.authoring.stock_symbols import (
    StockIndex,
    StockPin,
    pads_by_ref,
    parse_pins,
    part_numbers,
    properties_of,
    stock_index,
    variant_volts,
)

from .contradictions import clash, contradictions
from .flow import with_flow
from .kinds import (
    KINDS,
    OPPOSITE,
    TRANSISTORS,
    footprint_kind,
    is_strip,
    kind_of_pins,
    purpose_kind,
    reference_kind,
    says_led,
    strip_pads,
    symbol_kind,
    value_words_kind,
)
from .pin_names import (
    PASSIVES,
    REGULATORS,
    ROLES,
    name_role,
    norm,
    pin_role,
    split_index,
)
from .rails import is_below_ground, is_ground_name, is_lower, is_positive_supply, rail_volts
from .stock_match import StockMatch, match_stock

#: Below this a kind or a role is reported as ``unknown``.
SURE = 0.6
_ALIKE = 4                           # so many numbered pins of one name do one job
_SYNTH = "kicad_mcp_synth:"        # a box whose pins are named after the nets
_NO_NAME = re.compile(r"~?|PIN_?\d+|P?\d+")
_PIN_LIST = re.compile(r"(?<![\w.\-])(\d+)\s*=\s*([+\-]?[A-Za-z][\w+\-/]*)")
#: The remark behind an entry of the list: ``1=RF_OUT (filtered input)``.
_PIN_REMARK = re.compile(r"(?<![\w.\-])(\d+)\s*=\s*[+\-]?[A-Za-z][\w+\-/]*\s*\(([^()]*)\)")
_TYPES = {"resistor": "resistor", "capacitor": "capacitor", "inductor": "inductor",
          "diode": "diode", "led": "led", "crystal": "crystal", "fuse": "fuse",
          "ferrite": "ferrite_bead", "connector": "connector", "op-amp": "opamp"}


#: Kinds that share a drawing: a symbol of one family cannot stand for a part of another.
_FAMILY = {**dict.fromkeys(TRANSISTORS, "transistor"), **dict.fromkeys(REGULATORS, "regulator"),
           **dict.fromkeys(("opamp", "comparator"), "amplifier"),
           **dict.fromkeys(("diode", "led"), "diode")}


@dataclass(frozen=True)
class PinIdentity:
    """One pad: the pin's name (``""`` when nobody names it), its role and the evidence.
    ``type`` is the electrical type its symbol gives it, empty where no symbol names the pin."""

    pad: str
    name: str
    role: str
    confidence: float
    evidence: str
    net: str | None = None
    type: str = ""


@dataclass(frozen=True)
class PartIdentity:
    """One part. ``kind`` is a key of :data:`.kinds.KINDS`. ``symbol`` is the one the build
    draws; ``strip`` marks a generic header symbol. ``flow`` is for a connector: ``input``
    (its supply feeds the sheet), ``output`` (the sheet feeds it) or ``unknown``."""

    ref: str
    kind: str
    confidence: float
    evidence: str
    symbol: str
    value: str = ""
    footprint: str = ""
    strip: bool = False
    symbol_kind: str | None = None
    conflict: str = ""
    stock: StockMatch = field(default_factory=StockMatch)
    pins: Mapping[str, PinIdentity] = field(default_factory=dict)
    flow: str = "unknown"
    given: bool = True                  # the spec names the symbol; else it is the default
    against: tuple[str, ...] = ()       # what the spec says against the pins of its own symbol

    @property
    def words(self) -> str:
        """``a linear regulator``, for a message."""
        return KINDS[self.kind]

    def pads_with(self, role: str) -> list[str]:
        """The pads whose role is ``role``, in the order of ``pins``."""
        return [pad for pad, pin in self.pins.items() if pin.role == role]


@dataclass
class _Part:
    """One reference as read: its spec entry, symbol, pins and nets."""

    raw: dict
    ref: str
    symbol: str
    given: bool                         # the spec names the symbol; else it is the default
    pads: dict[str, str]
    pins: dict[str, StockPin]
    text: str
    stock: StockMatch = field(default_factory=StockMatch)
    carried: bool = False                   # the spec brings a copy of the symbol
    alone: frozenset[str] = frozenset()     # its nets with no other chip or transistor on them

    @property
    def told(self) -> dict[str, str]:
        """``{pad: name}`` as the author gives them, declared or in the pin list."""
        said = {pad: str(pin.get("name") or "") for pad, pin in self.declared.items()}
        return {**_written_pins(self), **{pad: name for pad, name in said.items() if name}}

    @property
    def value(self) -> str:
        return str(self.raw.get("value") or "")

    @property
    def footprint(self) -> str:
        return str(self.raw.get("footprint") or "")

    @property
    def declared(self) -> dict[str, dict]:
        """``parts[].pins``: ``{pad: {"name", "role"}}``; a bare string is the name."""
        given = self.raw.get("pins")
        return {str(pad): pin if isinstance(pin, dict) else {"name": str(pin)}
                for pad, pin in given.items()} if isinstance(given, dict) else {}

    @property
    def wired_by_name(self) -> bool:
        """The spec wires the pins by function (``["U1", "FB"]``), not by number or by a
        ball's row and column."""
        return not any(pad.isdigit() for pad in self.pads) \
            and any(re.fullmatch(r"[A-Za-z]{3,}|[AKGDSBCE]", pad) for pad in self.pads)

    @property
    def drawn_pads(self) -> set[str]:
        """The pads of the symbol; the numbers of a strip mean nothing beside pins by name."""
        if self.wired_by_name and is_strip(self.symbol):
            return set()
        return {*self.pins, *strip_pads(self.symbol)}

    @property
    def named(self) -> bool:
        """The symbol says what its pins are."""
        return not is_strip(self.symbol) and not self.symbol.startswith(_SYNTH) \
            and any(not _NO_NAME.fullmatch(norm(p.name)) for p in self.pins.values())


def pad_order(pad: str) -> tuple:
    """Sort key: ``A2`` before ``A10``, and ``2`` before ``10``."""
    m = re.match(r"^([A-Za-z]*)(\d*)", pad)
    return (m[1], int(m[2] or 0), pad) if m else ("", 0, pad)


def _symbol(lib_id: str, blocks: Mapping[str, str], index: StockIndex) -> tuple[dict, str]:
    """``(pins, description)`` of the symbol a part is drawn with."""
    block = blocks.get(lib_id)
    if block is None:
        prop, pins = index.properties(lib_id), index.pins(lib_id)
    else:
        prop = properties_of(block)
        try:
            pins = parse_pins(block)
        except Exception:              # an authored block KiCad itself may refuse
            pins = {}
    return pins, f"{prop.get('Description', '')} {prop.get('ki_keywords', '')}".strip()


def _read(spec: Mapping, index: StockIndex) -> dict[str, _Part]:
    pads = pads_by_ref((n.get("name", ""), n.get("nodes") or ()) for n in spec.get("nets") or ())
    blocks = spec.get("_lib_symbols") or {}
    out: dict[str, _Part] = {}
    for raw in spec.get("parts") or ():
        ref = str(raw.get("ref") or "")
        if not ref or ref in out:                       # a second unit of the same part
            continue
        given = str(raw.get("symbol") or "")
        lib_id = given or default_symbol_for(ref, str(raw.get("footprint") or ""))
        own = pads.get(ref, {})
        pins, text = _symbol(lib_id, blocks, index)
        out[ref] = _Part(raw, ref, lib_id, bool(given), own, pins, text,
                         carried=lib_id in blocks)
    on = Counter(net for p in out.values() if reference_kind(p.ref) not in _BESIDE
                 for net in set(p.pads.values()))
    for p in out.values():
        mpn = p.raw.get("mpn") or (p.raw.get("properties") or {}).get("MPN")
        p.alone = frozenset(net for net in p.pads.values() if on[net] == 1)
        p.stock = match_stock(p.raw.get("value"), mpn, p.raw.get("footprint"), p.pads, index,
                              told=p.told, alone=p.alone)
    return out


#: The parts that can share a net called ``GATE`` or ``VOUT`` with the one it is named after.
_BESIDE = PASSIVES | {"diode", "led", "connector", "test_point", "mechanical"}


# --- kind --------------------------------------------------------------------------

def _symbol_says(p: _Part) -> str | None:
    if not p.given or is_strip(p.symbol) or p.symbol.startswith(_SYNTH):
        return None
    return symbol_kind(p.symbol, p.text, [q.name for q in p.pins.values()])


def _says_type(p: _Part, _parts) -> tuple | None:
    declared = _TYPES.get(str(p.raw.get("type") or "").strip().lower())
    return declared and (declared, 1.0, f'"type": {p.raw["type"]!r} in the spec', "")


def _says_symbol(p: _Part, _parts) -> tuple | None:
    """The kind the part's symbol draws, against what else is known of the part."""
    drawn = _symbol_says(p)
    if drawn is None:
        return None
    stock, said = p.stock.kind, f"its symbol {p.symbol}"
    if (conflict := _conflict(p, drawn, said)):
        return "unknown", 0.0, "the evidence conflicts", conflict
    if drawn == "transistor" and stock in OPPOSITE and p.stock.exact:
        return stock, .85, f"its value is KiCad's {p.stock.named}", ""
    if drawn == "diode" and says_led("", p.value, p.footprint):
        return "led", .8, "its value or footprint says LED", ""
    if drawn == "capacitor" and footprint_kind(p.footprint) == "polarized_capacitor":
        return "polarized_capacitor", .8, f"footprint {p.footprint}", ""
    return drawn, .95, said, ""


def _conflict(p: _Part, drawn: str, said: str) -> str:
    """What the value or the reference says against the symbol, or ``""``."""
    stock = p.stock.kind if p.stock.exact else None
    if {drawn, stock} in ({"opamp", "comparator"}, {"diode", "led"}) \
            and not says_led("", p.value, p.footprint):
        what = f"{KINDS[stock]} (KiCad's {p.stock.named})"
        return f"{said} is {KINDS[drawn]} and its value {p.value} is {what}"
    if (drawn in OPPOSITE and stock == OPPOSITE[drawn]) \
            or (stock in _FAMILY and drawn in _FAMILY and _FAMILY[stock] != _FAMILY[drawn]):
        return (f"{said} is {KINDS[drawn]} and its value {p.value} is {KINDS[stock]} "
                f"(KiCad's {p.stock.named})")
    by_ref = reference_kind(p.ref)
    if drawn in PASSIVES and by_ref in ("ic", "transistor"):
        return f"{said} is {KINDS[drawn]} and its reference stands for {KINDS[by_ref]}"
    return ""


def _says_frequency(p: _Part, _parts) -> tuple | None:
    """``X1`` or ``Y1`` with the value ``16MHz`` and two signals: a crystal. With a supply it is
    an oscillator module, which this does not name."""
    clock = re.match(r"(X|Y|XTAL)\d", p.ref) and re.search(r"\d\s*[KM]?HZ", p.value.upper())
    live = {net for net in p.pads.values() if not is_ground_name(net)}
    if not clock or len(live) != 2 or any(map(is_positive_supply, live)):
        return None
    return "crystal", .8, f"its value {p.value} is a frequency", ""


def _says_connector(p: _Part, _parts) -> tuple | None:
    if footprint_kind(p.footprint) == "connector":
        return "connector", .9, f"footprint {p.footprint}", ""
    if reference_kind(p.ref) == "connector" and not p.stock.kind \
            and footprint_kind(p.footprint) is None:
        return "connector", .9, f"reference {p.ref}", ""
    return None


def _says_value(p: _Part, _parts) -> tuple | None:
    stock, by_ref = p.stock.kind, reference_kind(p.ref)
    vague = stock == "transistor" and purpose_kind(p.raw.get("purpose"), by_ref)
    chip = by_ref == "connector" and p.stock.exact and p.footprint.startswith("Package_")
    if stock and not vague and (stock != "ic" or by_ref in ("ic", None) or chip):
        how = "is" if p.stock.exact else "is of the family of"
        return (stock, .85 if p.stock.exact else .75,
                f"its value {how} KiCad's {p.stock.named}", "")
    if says_led("", p.value, p.footprint):
        return "led", .8, "its value or footprint says LED", ""
    if (word := value_words_kind(p.value)) and by_ref in ("ic", "transistor", None):
        return word, .7, f"the word in its value {p.value!r}", ""
    if (word := purpose_kind(p.raw.get("purpose"), by_ref)):
        return word, .75, "its purpose", ""
    return None


def _says_nets(p: _Part, parts: Mapping[str, _Part]) -> tuple | None:
    """A regulator the netlist gives away. Two rails and a ground on a part with many
    signals is a level shifter or a radio, so the linear form asks for no signal at all."""
    if reference_kind(p.ref) not in ("ic", None):
        return None
    nets = list(p.pads.values())
    roles = {rail_role(net)[0] for net in nets}
    coil = {net for q in parts.values() if reference_kind(q.ref) == "inductor"
            for net in q.pads.values()}
    if "switch" in roles and (roles & {"boot", "feedback"}
                              or any(rail_role(n)[0] == "switch" and n in coil for n in nets)):
        return ("switching_regulator", .7,
                "the nets: a switch node with an inductor, a bootstrap or a feedback pin", "")
    if len(nets) <= 8 and not coil & set(nets) and kind_of_pins(set(nets)) == "linear_regulator":
        return ("linear_regulator", .65,
                "the nets: an input, an output, a ground and no signal", "")
    return ("linear_regulator", .65,
            "the nets: two rails of different voltage, a ground and no signal", "") \
        if _two_rails(p, nets) else None


def _two_rails(p: _Part, nets: list[str]) -> bool:
    if p.value and not re.search(r"\d", p.value):
        return False                    # a stand-in called ``LOAD`` may have two supplies
    rails = {n for n in nets if is_positive_supply(n)}
    volts = {rail_volts(n) for n in rails} - {None}
    if not _POWER_PACKAGE.search(p.footprint.upper()):
        return False                    # a sensor has a core and an I/O supply
    return len(nets) <= 6 and len(rails) == len(volts) == 2 and any(map(is_ground_name, nets)) \
        and all(n in rails or is_ground_name(n) for n in nets)


#: The packages linear regulators come in. A supply pair on another one is a chip's own.
_POWER_PACKAGE = re.compile(r"(^|:)(SOT|SC-|TO-|TO_|D2?PAK|TO|DFN|WDFN|$)")


def _says_footprint(p: _Part, _parts) -> tuple | None:
    made_for = footprint_kind(p.footprint)
    return made_for and (made_for, .8, f"footprint {p.footprint}", "")


def _says_reference(p: _Part, _parts) -> tuple | None:
    by_ref = reference_kind(p.ref)
    return by_ref and (by_ref, .8 if by_ref in PASSIVES else SURE, f"reference {p.ref}", "")


def _says_header(p: _Part, _parts) -> tuple | None:
    """A header symbol somebody chose, on a part nothing else identifies. One of the generic
    symbols is a choice only where the spec carries its copy, as one read from a sheet does; in
    a spec written by hand it stands for a part without a symbol."""
    header = p.given and is_strip(p.symbol) \
        and (p.carried or not p.symbol.startswith("Connector_Generic"))
    return ("connector", SURE, f"its symbol {p.symbol}", "") if header else None


#: The sources of a part's kind, the strongest first. Each answers ``(kind, confidence,
#: evidence, conflict)`` or nothing.
_KIND_SOURCES = (_says_type, _says_symbol, _says_frequency, _says_connector, _says_value,
                 _says_nets, _says_footprint, _says_reference, _says_header)


def _kind(p: _Part, parts: Mapping[str, _Part]) -> tuple[str, float, str, str]:
    return next(filter(None, (says(p, parts) for says in _KIND_SOURCES)),
                ("unknown", 0.0, "nothing says what it is", ""))


# --- pins --------------------------------------------------------------------------

def _written_pins(p: _Part) -> dict[str, str]:
    """``{pad: name}`` from a pin list in the part's ``purpose``, unless a net denies it."""
    text = str(p.raw.get("purpose") or "").replace("\N{MINUS SIGN}", "-")
    if not re.search(r"\bpins?\s*\d", text, re.IGNORECASE):
        return {}
    names = {pad: name for pad, name in _PIN_LIST.findall(text) if pad in p.pads}
    wrong = any((is_ground_name(names[q]) and is_positive_supply(p.pads[q]))
                or (is_positive_supply(names[q]) and is_ground_name(p.pads[q])) for q in names)
    return {} if wrong else names


def _remarked_role(p: _Part, kind: str, pad: str) -> str | None:
    """What the remark in the pin list says the pin does. A stand-in's pin is often called after
    its net, and then only the remark tells the end that reads ``RF_OUT`` from the one that
    drives it. A regulator's pins are named after what they do."""
    text = str(p.raw.get("purpose") or "")
    remark = dict(_PIN_REMARK.findall(text)).get(pad, "")
    said = set(re.findall(r"\b(input|output|supply)\b", remark.lower()))
    return said.pop() if len(said) == 1 and kind in ("ic", "mcu") else None


def _pin(p: _Part, kind: str, pad: str, written: Mapping[str, str]) -> PinIdentity:
    """The pin on ``pad``: declared, else what its kind settles, else what names it, else
    what its net says."""
    net, declared = p.pads.get(pad), p.declared.get(pad)
    if declared:
        name = str(declared.get("name") or "")
        role = declared.get("role") or pin_role(name, str(declared.get("type") or ""), kind)
        return PinIdentity(pad, name, role if role in ROLES else "unknown", 1.0,
                           '"pins" in the spec', net)
    return _pin_of_kind(p, kind, pad, net) or _named_pin(p, kind, pad, net, written) \
        or _pin_from_net(p, kind, pad, net)


def _pin_of_kind(p: _Part, kind: str, pad: str, net: str | None) -> PinIdentity | None:
    """The pins of a connector, which are its nets, and of a two-pin passive."""
    if kind == "connector":
        own = p.pins[pad].name if p.named and pad in p.pins else ""
        return PinIdentity(pad, own, _net_word(net), .9, "the net's name", net)
    if kind != "polarized_capacitor":
        return PinIdentity(pad, "", "passive", .9, f"a pin of {KINDS[kind]}", net) \
            if kind in PASSIVES else None
    side = {"1": "positive", "2": "negative"}.get(pad)
    if side and p.symbol.startswith("Device:C_Polarized"):
        return PinIdentity(pad, "", side, .95, f"symbol {p.symbol}", net)
    if side and footprint_kind(p.footprint) == kind \
            and not is_lower(p.pads.get("1"), p.pads.get("2")):
        return PinIdentity(pad, "", side, .75, "pad 1 of the footprint is the + side", net)
    return None


def _named_pin(p: _Part, kind: str, pad: str, net: str | None, written: Mapping[str, str]
               ) -> PinIdentity | None:
    """The pin somebody names: the symbol, the pin list in ``purpose``, the spec's own
    nodes, or the stock symbol the nets agree with."""
    own, stock = p.pins.get(pad), p.stock.pin_map.get(pad) if p.stock.agrees else None
    by_stock = pin_role(stock.name, stock.type, kind) if stock else "unknown"
    pin = None
    if own and p.named:
        pin = PinIdentity(pad, own.name, pin_role(own.name, own.type, kind), .95,
                          f"symbol {p.symbol}", net, own.type)
    elif pad in written:
        role = pin_role(written[pad], "", kind)
        if role in ("input", "output", "unknown"):
            role = _remarked_role(p, kind, pad) or role
        if "unknown" not in (role, by_stock) and role != by_stock:
            return PinIdentity(pad, "", "unknown", 0.0, f"purpose says {written[pad]} and "
                               f"{p.stock.lib_id} says {stock.name}", net)
        pin = PinIdentity(pad, written[pad], role, .9, "the pin list in purpose", net)
    elif p.wired_by_name and (role := pin_role(pad, "", kind)) != "unknown":
        pin = PinIdentity(pad, pad, role, .8, "the name the spec wires the pin by", net)
    elif stock:
        pin = PinIdentity(pad, stock.name, by_stock, .85, f"stock symbol {p.stock.lib_id}", net,
                          stock.type)
    return pin and _settled(pin, net)


def _settled(pin: PinIdentity, net: str | None) -> PinIdentity:
    """A pin whose name says nothing takes a rail from its net, and only a rail."""
    if pin.role != "unknown" or net is None:
        return pin
    word = _net_word(net)
    if word == "signal":
        return pin
    return replace(pin, role=word, confidence=.7, evidence="the net's name")


def _net_word(net: str | None) -> str:
    if net is None:
        return "nc"
    if is_ground_name(net):
        return "ground"
    if is_below_ground(net):
        return "negative_supply"
    return "supply" if is_positive_supply(net) else "signal"


def _pin_from_net(p: _Part, kind: str, pad: str, net: str | None) -> PinIdentity:
    """The role of a pad nobody names. A transistor's or diode's is never guessed, but for a
    gate whose net is called the gate."""
    if net is None:
        said = ("nc", SURE, "not wired")
    elif kind in _TERMINALS:
        called = [q for q, n in p.pads.items() if _GATE_NET.search(n.upper())]
        said = ("gate", .7, f"the net's name {net!r}") \
            if kind in ("transistor", "nmos", "pmos") and called == [pad] \
            else ("unknown", 0.0, "the symbol does not name the pin")
    elif is_ground_name(net) or is_below_ground(net):
        said = (_net_word(net), .9, "the net's name")
    elif kind in REGULATORS:
        said = _regulator_pin(p, net)
    elif kind == "ic" and (end := _converter_end(p, net)):
        said = (end, .7, "the chip turns VIN into VOUT")
    elif is_positive_supply(net):
        said = ("supply", .75, "the net's name")
    else:
        said = _signal_pin(kind, net)
    return PinIdentity(pad, "", *said, net)


_TERMINALS = TRANSISTORS | {"diode", "led", "shunt_reference", "polarized_capacitor", "thyristor"}
_GATE_NET = re.compile(r"GATE|DRV[HL]|(?<![A-Z])[HL]O(?![A-Z])")


def _converter_end(p: _Part, net: str) -> str | None:
    """``input`` or ``output`` for the two power ends of a chip that is on a net called ``VIN``
    and on one called ``VOUT``: a charge pump, say, whose kind nothing gives away."""
    ends = {n: said[0] for n in p.pads.values() if n and (said := name_role(n, True))
            and said[1] == 1.0 and re.match(r"V_?(IN|OUT)", n.upper())}
    return {"supply_in": "input", "output": "output"}.get(ends.get(net)) \
        if len(set(ends.values())) == 2 else None


def _signal_pin(kind: str, net: str) -> tuple[str, float, str]:
    """A chip's pad on a net named after a pin function. Which end of a net drives it, its
    name does not say, so no input and no output comes from here."""
    word = name_role(net, False)
    role = pin_role(net, "", kind) if word and word[1] == 1.0 else "unknown"
    if role in ("unknown", "input", "output") or kind in ("opamp", "comparator"):
        return "unknown", 0.0, "nothing names the pin"
    return role, .65, f"the net's name {net!r}"


def _regulator_pin(p: _Part, net: str) -> tuple[str, float, str]:
    """A regulator's pad from its net: named after a pin function, else one of two rails of
    which the higher must be the input. Two pads on the input rail may be IN and EN."""
    twins = sum(n == net for n in p.pads.values())
    doubt = ("unknown", 0.0, f"{twins} pads are on {net!r}: one may be the enable")
    if (name_role(net, True) or ("", 0))[1] == 1.0:
        role = pin_role(net, "", "switching_regulator")
        sure = role != "input" or twins == 1 or len(p.pads) > 8
        return (role, .75, f"the net's name {net!r}") if sure else doubt
    volts = {n: v for n in p.pads.values() if is_positive_supply(n)
             and (v := rail_volts(n)) is not None}
    if len(volts) == 2 and net in volts and len(set(volts.values())) == 2:
        if volts[net] < max(volts.values()):
            return "output", .7, "the lower of its two rails"
        return ("input", .7, "the higher of its two rails") if twins == 1 else doubt
    fed = any(name_role(n, True) == ("supply_in", 1.0) for n in p.pads.values())
    if fed and list(volts) == [net]:
        return "output", .7, "the only rail beside its input"
    return "unknown", 0.0, "the net does not say what the pin does"


# --- the whole spec ----------------------------------------------------------------

def identify(spec: Mapping, index: StockIndex | None = None) -> dict[str, PartIdentity]:
    """``{ref: PartIdentity}`` for every part of ``spec``, in the spec's order."""
    index = stock_index() if index is None else index
    parts = _read(spec, index)
    drivers = {str(n["driver"]): n.get("name") for n in spec.get("nets") or () if n.get("driver")}
    out: dict[str, PartIdentity] = {}
    for ref, p in parts.items():
        kind, confidence, evidence, conflict = _kind(p, parts)
        # a polarity in dispute does not put the names of the pins in dispute
        terms = p.stock.kind if conflict and p.stock.kind in OPPOSITE else kind
        written = {} if p.named else _written_pins(p)
        pads = sorted(p.drawn_pads | {*p.pads, *p.declared}, key=pad_order)
        pins = {pad: _pin(p, terms, pad, written) for pad in pads}
        for pad, pin in pins.items():
            if pin.role in ("unknown", "bidirectional") and f"{ref}/{pad}" in drivers \
                    and kind != "connector":
                pins[pad] = replace(pin, role="output", confidence=.9,
                                    evidence="the net's \"driver\"")
        if [pin.role for pin in pins.values()] == ["anode", "anode"]:
            pins = {pad: replace(pin, role="unknown") for pad, pin in pins.items()}  # a TVS pair
        pins = _one_family(pins)
        # a confidence is about the role; a pin nobody can place has none
        pins = {pad: pin if pin.role != "unknown" else replace(pin, confidence=0.0)
                for pad, pin in pins.items()}
        out[ref] = PartIdentity(
            ref, kind, confidence, evidence, p.symbol, p.value, p.footprint, is_strip(p.symbol),
            _symbol_says(p), conflict, p.stock, pins, given=p.given,
            against=tuple(_against_own(p, kind, index)))
    return {ref: with_flow(part, out) for ref, part in out.items()}


def _one_family(pins: dict[str, PinIdentity]) -> dict[str, PinIdentity]:
    """``AD0`` to ``AD7`` do one job, although ``AD0`` alone is an address strap."""
    families: dict[str, list[str]] = {}
    for pad, pin in pins.items():
        head, _n = split_index(norm(pin.name) or norm(pin.net))
        families.setdefault(head, []).append(pad)
    for pads in families.values():
        (role, many), = Counter(pins[pad].role for pad in pads).most_common(1)
        if len(pads) >= _ALIKE and many < len(pads) <= many + 1:
            like = next(pins[pad] for pad in pads if pins[pad].role == role)
            pins |= {pad: replace(pins[pad], role=role, confidence=like.confidence,
                                  evidence="the numbered pins beside it")
                     for pad in pads if pins[pad].role != role}
    return pins


def _against_own(p: _Part, kind: str, index: StockIndex) -> list[str]:
    """What the spec, and KiCad's own symbol of the part in this package, say against the pin
    numbers of the symbol the spec names. Empty for a symbol that names no pins."""
    if not p.given or not p.pads or kind == "connector" or is_strip(p.symbol):
        return []
    own = p.symbol.partition(":")[2]
    if not p.named:
        other = p.stock.lib_id and p.symbol != p.stock.lib_id and p.symbol in index \
            and len(p.pins) > 2 and part_numbers(own)
        return [f"it is KiCad's symbol of the {own}, another part"] if other else []
    drawn = _symbol_says(p) or kind
    if p.stock.lib_id in (None, p.symbol):
        return contradictions(drawn, p.pins, p.pads, p.told, p.alone)
    pins, volts = p.stock.pin_map, (variant_volts(p.symbol), variant_volts(p.stock.lib_id))
    out = [f"pad {pad} is {pins[pad].name} on KiCad's {p.stock.lib_id} and {q.name} on this one"
           for pad, q in p.pins.items() if pad in pins and pad in p.pads
           and clash(pin_role(q.name, q.type, drawn),
                     pin_role(pins[pad].name, pins[pad].type, p.stock.kind or drawn),
                     p.stock.kind or drawn)]
    if None not in volts and volts[0] != volts[1] and p.symbol in index:
        out.append(f"it is the {volts[0]} variant and the value {p.value} is the {volts[1]} one")
    return out or contradictions(drawn, p.pins, p.pads, p.told, p.alone)
