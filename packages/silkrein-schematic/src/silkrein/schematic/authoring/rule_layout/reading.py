"""What the layout knows of a spec before it places anything.

Every part is identified first (:mod:`..part_identity`), and everything after that follows from
its kind and the roles of its pins. A part drawn with a symbol that does not express it gets one
that does: KiCad's own when its pin numbers fit the nets and the package, else a box that names
its pins. Pin NUMBERS never change, so the netlist and the pads of the board stay the same, and
every change is listed in ``Reading.substitutions``.
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from dataclasses import dataclass, replace

from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.stock_symbols import stock_index

from ..part_identity import identify_parts, pin_sides
from ..part_identity.conventions import convention_for
from ..part_identity.kinds import TRANSISTORS
from ..part_identity.pin_names import pin_role
from ..part_identity.rails import is_ground_name
from ..part_identity.symbol_rules import by_terminals
from .bodies import identities, packages, split
from .box import box_id
from .box_need import against_the_flow, cramped, hidden_supplies, is_picture, stock_copy
from .equal_boxes import equals
from .net_use import NetUse, left_open, net_uses, with_uses
from .rail_names import is_supply_name
from .sheet import Drawing
from .split_nets import real
from .stacked import with_stacked
from .supply_in import feeds_the_chip, passes_on
from .unnamed import box_pads, fits_pads, guess_stands, usual_symbol
from .values import CHIPS, REGULATORS, value_num

_BULK = 4e-6  # farads; from here on a capacitor serves the rail, not one pin


@dataclass(frozen=True)
class Substitution:
    """One part drawn with another symbol than the spec names. ``how`` is ``stock`` (a KiCad
    symbol) or ``box`` (a box made for this sheet); ``why`` says what was wrong."""

    ref: str
    old: str
    new: str
    how: str
    why: str


class Reading:
    """A spec, read. ``spec``: a copy with drawable symbols, and ``source`` the spec as given,
    but for the pins stacked on a wired one, which are on its net (:mod:`.stacked`), and the
    names its nets are drawn under (``renamed``, ``{name in the spec: name on the sheet}``); in
    both a package with several gates in use is listed by its bodies (:mod:`.bodies`). ``parts``:
    what each part is. ``whole``: the same for the packages. ``boxes``: ``{ref: pads}`` of the
    parts this package draws as a box. ``unknown``: parts nobody can identify, each with the
    reason."""

    def __init__(self, source, index=None, names=None, told=(), bare=(), alone=None,
                 folds=()):  # fmt: skip
        index = stock_index() if index is None else index
        self.names = dict(names or {})
        self.told = frozenset(told)  # signals that go by name from the start
        self.bare = frozenset(bare)  # supply pins that no rail leads to: a symbol of their own
        # connectors that stand for themselves on a sheet that goes by name (:mod:`.by_name`)
        self.alone = None if alone is None else frozenset(alone)
        self.folds = frozenset(folds)  # where a chain turns to its next row (:mod:`.folds`)
        self.given = source
        source = with_stacked(source)
        found = identify_parts(source, index)
        uses = net_uses(source, found.parts)
        self.classes = {u.name: u.cls for u in uses.values()}
        uses |= {n: NetUse("S", name) for n, name in self.names.items()}
        self.renamed = {n: u.name for n, u in uses.items() if u.name != n}
        self.source = with_uses(source, uses)
        self.spec = copy.deepcopy(self.source)
        if self.renamed:
            found = identify_parts(self.spec, index)
        self.violations = found.violations
        self.substitutions, self.boxes, self.parts = [], {}, found.parts
        self.types = {}  # ref of a box -> {pad: electrical type}, where somebody states it
        if self._swap(index):
            self.parts = identify_parts(self.spec, index).parts
        self.unknown = {
            r: p.conflict or p.evidence for r, p in self.parts.items() if p.kind == "unknown"
        }
        self.whole = self.parts
        self.kinds = {r: self.kind(r) for r in self.parts}
        self._boxes(index)
        self.kinds = {r: self.kind(r) for r in self.parts}
        self.chips = {r for r, kind in self.kinds.items() if kind in CHIPS}

    def with_names(self, names, told=(), bare=(), alone=None, folds=None):
        """The same spec read with a ``{net: name}`` for signals that have none of their own. The
        signals of ``told`` go by name from the start, no rail leads to the pins of ``bare``, and
        the connectors of ``alone`` stand for themselves, and chains turn at the nets of
        ``folds``."""
        names = {**self.names, **names}
        told = {*names.values(), *self.told, *told}
        turns = {names.get(real(n), real(n)) + n[len(real(n)):]
                 for n in (self.folds if folds is None else folds)}  # fmt: skip
        return Reading(self.given, names=names, told=told, bare={*self.bare, *bare},
                       alone=self.alone if alone is None else alone,
                       folds=turns)  # fmt: skip

    def kind(self, ref):
        """What the part is; one drawn as a box counts as a chip."""
        kind = self.parts[ref].kind if ref in self.parts else "unknown"
        return "ic" if ref in self.boxes and kind not in CHIPS else kind

    def open_violations(self):
        """The symbol rules the spec breaks and the drawing does not mend. A box names the pins
        of a chip; it is no picture of a transistor or an amplifier."""
        mended = {s.ref for s in self.substitutions if s.how == "stock" or self._a_box(s.ref)}
        return [v for v in self.violations if not set(v.refs) <= mended]

    def _a_box(self, ref):
        """Does a reader expect a part of this kind as a box?"""
        rule = convention_for(self.parts[ref])
        return rule is None or rule.shape == "box"

    # --- the pins
    def pin(self, ref, pad):
        """The :class:`PinIdentity` of one pad, or ``None``."""
        part = self.parts.get(ref)
        return part and part.pins.get(str(pad))

    def role(self, ref, pad):
        """What the pin does, one of the roles of the identity; ``None`` when nobody knows. The
        input of a regulator is a ``supply``: it feeds the chip. So is the ``IN`` of a chip that
        nothing else feeds (:mod:`.supply_in`)."""
        pin = self.pin(ref, pad)
        if pin is None or pin.role in ("unknown", "signal"):
            return None
        if pin.role == "supply" and "VOUT" in str(pin.net).upper() and "net's name" in pin.evidence:
            return None  # a chip that nobody knows may just as well make its VOUT
        if pin.role == "input" and (self.parts[ref].kind in REGULATORS or self._fed_by(ref, pin)):
            return "supply"
        return pin.role

    def _fed_by(self, ref, pin):
        """Is the chip fed by this input? One gate of a package does not show all its pins."""
        return self.kind(ref) in CHIPS and ref in self.whole \
            and feeds_the_chip(self.parts[ref], pin, self._is_supply)

    def gives(self, ref, pad):
        """Is this the output or the switch pin of a regulator, or the output of another chip
        that turns a supply into one? That is one on a net called ``VOUT``, or one that its symbol
        types as a power output, as that of a load switch, whatever the net is called."""
        part, role = self.parts[ref], self.role(ref, pad)
        if part.kind in REGULATORS:
            return role in ("output", "switch", "bootstrap")
        return (
            part.kind == "ic"
            and role == "output"
            and passes_on(part, part.pins[pad], self._is_supply, ref in self.whole)
        )

    def name(self, ref, pad):
        """The pin's own name, empty when nobody gives one."""
        pin = self.pin(ref, pad)
        return re.sub(r"[~{}]", "", pin.name) if pin else ""

    def stands(self, ref):
        """Is the part a transistor or a shunt reference, drawn with its current running down?"""
        part = self.parts[ref]
        return part.kind == "shunt_reference" or TRANSISTORS & {part.kind, part.symbol_kind}

    def sides(self, ref):
        """``{pad: "left" | "right" | "up" | "down"}`` by the convention of the part's kind."""
        return pin_sides(self.parts[ref])

    def _is_ground(self, net):
        return self.classes[net] == "G" if net in self.classes else is_ground_name(net)

    def _is_supply(self, net):
        return self.classes[net] == "P" if net in self.classes else is_supply_name(net)

    def capacitor_role(self, ref):
        """``bulk`` or ``bypass`` for a capacitor from a supply to ground, ``pin_bypass`` for one
        on a pin that only wants a capacitor, else ``None``."""
        part = self.parts.get(ref)
        if part is None or part.kind not in ("capacitor", "polarized_capacitor"):
            return None
        nets = [p.net for p in part.pins.values() if p.net]
        live = [n for n in nets if not self._is_ground(n)]
        if len(nets) != 2 or len(live) != 1:
            return "bypass" if live and all(map(self._is_supply, live)) else None
        on = {self.role(r, q.pad) for r, p in self.parts.items() for q in p.pins.values()
              if q.net == live[0]}  # fmt: skip
        if self._is_supply(live[0]) or "supply" in on or self._switched(live[0]):
            return "bulk" if value_num(part.value) >= _BULK else "bypass"
        return "pin_bypass" if "bias" in on else None

    def _switched(self, net):
        """Is the net a supply that a chip passes on, no regulator but a load switch? Its name need
        not say so (``USBC3_VBUS``)."""
        return any(q.net == net and q.type == "power_out" and self.gives(r, q.pad)
                   for r, p in self.parts.items() if p.kind == "ic" for q in p.pins.values())

    # --- the symbols
    def _swap(self, index):
        """Give every part a symbol that expresses it. True when something changed."""
        why = {r: v for v in self.violations for r in v.refs}
        libs = self.spec.get("_lib_symbols") or {}
        if not all(p.given for p in self.parts.values()):
            parse_spec(self.spec, strict=False)  # it registers the footprints of the libraries
        for raw in self.spec.get("parts") or ():
            part = self.parts.get(str(raw.get("ref")))
            if part is None or self._done(part.ref):
                continue
            hit = why.get(part.ref)
            new = hit and hit.replacement
            if not new and part.strip:
                new = by_terminals(part, index) or _amplifier(part, index)
            if new in libs or (new and not part.given and not fits_pads(part, new, index)):
                new = None
            if not new and not part.given:
                new = usual_symbol(part, self.spec, index)
            if new:
                self._note(part, new, "stock", hit)
                raw["symbol"] = new
        return bool(self.substitutions)

    def _done(self, ref):
        return any(s.ref == ref for s in self.substitutions)

    def _note(self, part, new, how, hit=None):
        why = hit.rule if hit else "parts.strip_without_pin_names" if part.strip \
            else "the spec names no symbol" if how == "stock" \
            else "nothing says which symbol it takes"
        self.substitutions.append(Substitution(part.ref, part.symbol, new, how, why))

    def _bodies(self, d):
        """List every package with several gates in use by its bodies, in all that is read. ``d``
        is a drawing of the spec as it was; returns the one of the spec as it is now."""
        parted = packages(d, self.spec)
        if not parted:
            return d
        self.parts = identities(self.parts, parted, d)
        self.kinds = {r: self.kind(r) for r in self.parts}
        self.source, self.spec = split(self.source, d, parted), split(self.spec, d, parted)
        return Drawing(copy.deepcopy(self.spec), kinds=self.kinds)

    def _boxes(self, index):
        """Pick the parts that are drawn as a box: a chip on a header symbol, a part nobody can
        name, and a project symbol nobody could read. A plain rectangle of the project whose
        pins stand against the flow of the drawing is one with its pins sorted by what they do."""
        own = self.spec.get("_lib_symbols") or {}
        d = self._bodies(Drawing(copy.deepcopy(self.spec), kinds=self.kinds))
        given = {str(p.get("ref")): p.get("symbol") for p in self.spec.get("parts") or ()}
        given_types = {str(p.get("ref")): _declared_types(p) for p in self.spec.get("parts") or ()}
        self.sockets = {r for r in d.parts if self._socket(d, r)}
        for ref in self.sockets & (self.alone or set()):
            self.parts[ref] = replace(self.parts[ref], kind="connector")
        for ref, part in self.parts.items():
            guess = not given.get(ref)
            lost = part.kind == "unknown" and (part.strip or guess)
            lost = lost or (guess and (_lacks_a_pad(d, ref) or not guess_stands(part)))
            strip = part.strip and part.kind not in ("connector", "test_point", "mechanical")
            if lost or strip:
                said = given_types.get(ref) or {}
                self.boxes[ref] = pads = box_pads(part, said) if guess else list(part.pins)
                known = {p: part.pins[p] for p in pads if p in part.pins}
                self.parts[ref] = replace(part, pins=known)  # the guessed symbol had others
                self.types[ref] = {q: t for q, t in said.items() if t in PIN_TYPES}
                self._note(part, box_id(part.value, ref), "box")
        for ref in d.parts:
            if (joined := _stacked(d, ref)) and ref not in self.boxes:
                boxed = self.parts[ref].kind in CHIPS  # a connector is never a box
                if not boxed or d.cat.is_multi_unit(d.parts[ref].symbol):
                    raise StackedPins(ref, d.parts[ref].symbol, *joined)
                self._box_for(d, ref, joined_pads(ref, d.parts[ref].symbol, *joined))
            if self._off_grid(d, ref):
                self._box_for(d, ref, "its pins do not lie on one grid of 1.27 mm")
        self._joined_by_name(d)
        for ref, part in self.parts.items():
            if ref in self.boxes or part.kind not in CHIPS or ref not in d.parts:
                continue
            lib = d.parts[ref].symbol
            tied = [q.num for q in d.pins(ref) if q.net and q.type == "no_connect"]
            if tied and not d.cat.is_multi_unit(lib):  # KiCad leaves such a pin off its net
                self._box_for(
                    d, ref, f"the spec wires pad {', '.join(tied)}, which the symbol marks as open"
                )
                continue
            if self._good(d, ref, own, index):
                continue
            if facing := _facing(d, ref):
                self._box_for(d, ref, f"its pins {' and '.join(facing)} point at each other")
            elif lib in own and cramped(d, ref, own[lib]):
                self._box_for(d, ref, "its pin names cannot be read")
            elif lib in own and against_the_flow(d, ref, self, own[lib]):
                self._box_for(d, ref, "its pins stand against the flow")
        for group in equals(d.parts, [r for r in d.parts if self._may_be_boxed(d, r)]):
            if boxed := [r for r in group if r in self.boxes]:
                for ref in (r for r in group if r not in self.boxes):
                    self._box_for(d, ref, f"{boxed[0]}, the same part, is drawn as a box")
        self._open(d)

    def _socket(self, d, ref):
        """May this "chip" be the header of another board? Its symbol has all pins on one side, more
        than one of them a ground. A chip on a header symbol is none, and a pin that is only tied to
        ground does not count. Whether it is drawn as one, :func:`.by_name.on_names` says."""
        part = self.parts[ref]
        pins = d.pins(ref) if part.kind == "ic" and not part.strip and ref not in d.units else []
        grounds = [q for q in pins if q.net and self._is_ground(q.net)
                   and ((said := self.name(ref, q.num)) in ("", q.num) or is_ground_name(said))]
        return len({q.out for q in pins}) == 1 and len(grounds) > 1

    def _may_be_boxed(self, d, ref):
        return ref in self.boxes or (
            self.parts[ref].kind in CHIPS and self._a_box(ref)
            and not d.cat.is_multi_unit(d.parts[ref].symbol)
        )

    def _open(self, d):
        """Take out the nets that join nothing: pins on one point of one symbol, under the name
        KiCad gives to pins left open. A symbol or a flag there would be all that is on the net,
        which KiCad calls an error; an open pin has a cross."""
        drawn = [r for r in d.parts if r not in self.boxes]
        at = {(r, q.num): (r, q.at) for r in drawn for q in d.pins(r)}
        none = {n["name"] for n in self.spec.get("nets") or () if left_open(n["name"])
                and len({at.get((str(r), str(p)), (r, p)) for r, p in n["nodes"]}) == 1}
        for spec in (self.source, self.spec) if none else ():
            spec["nets"] = [n for n in spec["nets"] if n["name"] not in none]

    def _off_grid(self, d, ref):
        """Can no place of the part have every wired pin on the drawing grid? A two-pin part and
        one of several units are no box and stay as they are."""
        return ref not in self.boxes and len(d.pins(ref)) > 2 and len(d.off_grid(ref)) > 1 \
            and not d.cat.is_multi_unit(d.parts[ref].symbol)

    def _joined_by_name(self, d):
        """Box the chips whose symbol hides a supply pin that KiCad would join, by the pin's name,
        to another net than the spec's: the net of that name, or that of a like pin elsewhere."""
        hidden = {ref: [q for q in d.pins(ref) if q.num in names]
                  for ref in d.parts if ref not in self.boxes
                  if (names := hidden_supplies(d.cat.block(d.parts[ref].symbol)))}  # fmt: skip
        fixed = {r for r in hidden
                 if self.parts[r].kind not in CHIPS or d.cat.is_multi_unit(d.parts[r].symbol)}
        named = {n["name"] for n in self.spec.get("nets") or ()}
        for refs in (sorted(hidden.keys() - fixed), sorted(fixed)):
            nets = defaultdict(set)  # name of a hidden pin -> the nets the spec has it on
            for q in (q for r in hidden if r not in self.boxes for q in hidden[r]):
                nets[q.name].add(q.net)
            for ref in refs:
                wrong = next((q for q in hidden[ref] if q.name != q.net
                              and (q.name in named or len(nets[q.name]) > 1)), None)  # fmt: skip
                if wrong is None:
                    continue
                why = (f"KiCad joins its hidden pin {wrong.num} to the net {wrong.name}, and the "
                       "spec has it on another")  # fmt: skip
                if ref in fixed:
                    msg = f"{ref} ({d.parts[ref].symbol}): {why}"
                    raise ValueError(msg)
                self._box_for(d, ref, why)

    def _good(self, d, ref, own, index):
        """Is the symbol of the part one to draw as it is: KiCad's own, or a picture of the part
        that needs no names at its pins?"""
        lib = d.parts[ref].symbol
        if d.cat.is_multi_unit(lib) or not self._a_box(ref) or \
                is_picture(d.cat.block(lib), len(d.pins(ref))):
            return True
        if lib not in own:
            return lib in index
        return stock_copy(lib, own[lib], index, self.parts[ref].kind)

    def _box_for(self, d, ref, why):
        """Draw a part as a box that keeps the names and the electrical types of its symbol. KiCad
        leaves a ``no_connect`` pin off its net, so one that the spec wires has no type left."""
        pins, was = d.pins(ref), d.parts[ref].symbol
        self.boxes[ref] = [q.num for q in pins]
        self.types[ref] = {q.num: "passive" if q.net and q.type == "no_connect" else q.type
                           for q in pins}  # fmt: skip
        self.substitutions = [s for s in self.substitutions if s.ref != ref]
        self.substitutions.append(
            Substitution(ref, was, box_id(self.parts[ref].value, ref), "box", why)
        )


PIN_TYPES = frozenset({
    "input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified", "power_in",
    "power_out", "open_collector", "open_emitter", "no_connect",
})  # fmt: skip


def _declared_types(raw):
    """``{pad: type}`` of ``parts[].pins``."""
    pins = raw.get("pins")
    return {str(pad): pin.get("type") for pad, pin in pins.items() if isinstance(pin, dict)} \
        if isinstance(pins, dict) else {}


def _lacks_a_pad(d, ref):
    """Does the spec wire a pad the symbol does not have? The symbol picked for a part without
    one is a resistor when nothing says better, also for an eight-pin isolator."""
    if ref not in d.parts:
        return False
    return bool({p for r, p in d.net_of if r == ref} - {q.num for q in d.pins(ref)})


def _facing(d, ref):
    """Two level pins on different nets that point at each other: a wire from one runs into the
    other. A dual potentiometer drawn as one part has them."""
    pins = d.pins(ref)
    right = [a for a in pins if a.out == (1, 0)]
    return next(
        ((a.num, b.num) for a in right for b in pins
         if b.out == (-1, 0) and a.at[1] == b.at[1] and a.at[0] < b.at[0] and a.net != b.net),
        (),
    )  # fmt: skip


def _stacked(d, ref):
    """Two pins that the symbol puts on one point and the spec on different nets, or ``None``."""
    seen = {}
    for q in d.pins(ref):
        other = seen.setdefault(q.at, q)
        if other.net != q.net:
            return other, q
    return None


def joined_pads(ref, symbol, a, b):
    """What a symbol that puts pins ``a`` and ``b`` on one point does to the spec."""
    nets = [q.net or "no net" for q in (a, b)]
    return (
        f"{symbol} joins the pads {a.num} and {b.num} of {ref}, and the spec puts them on "
        f"{nets[0]} and {nets[1]}"
    )


class StackedPins(ValueError):
    """The symbol joins two pads that the spec keeps apart."""

    def __init__(self, ref, symbol, a, b):
        super().__init__(joined_pads(ref, symbol, a, b))


def _amplifier(part, index):
    """A library triangle with the pins of a single amplifier the spec names pad by pad. Such
    symbols differ in their pin numbers alone, and the sheet shows the value of the spec."""
    want = {pad: p.role for pad, p in part.pins.items()}
    need = ["inverting", "negative_supply", "noninverting", "output", "supply"]
    low = {"ground": "negative_supply"}
    want = {pad: low.get(role, role) for pad, role in want.items()}
    if part.kind not in ("opamp", "comparator") or sorted(want.values()) != need:
        return None
    library = "Comparator:" if part.kind == "comparator" else "Amplifier_Operational:"
    return next(
        (
            name
            for name in index
            if name.startswith(library)
            and index.pads(name) == want.keys()
            and {pad: pin_role(p.name, p.type, part.kind) for pad, p in index.pins(name).items()}
            == want
            and len({p.unit for p in index.pins(name).values()}) == 1
        ),
        None,
    )
