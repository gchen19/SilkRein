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
from dataclasses import dataclass

from silkrein.core.authoring.sch.net_roles import is_ground_net
from silkrein.parts.authoring.stock_symbols import stock_index

from ..part_identity import identify_parts, pin_sides
from ..part_identity.kinds import TRANSISTORS
from ..part_identity.rails import is_below_ground, is_positive_supply
from .bodies import identities, packages, split
from .box import box_id
from .box_need import awkward, cramped
from .sheet import Drawing
from .values import CHIPS, REGULATORS, value_num

_TERMINALS = {"gate": "G", "drain": "D", "source": "S", "base": "B", "collector": "C",
              "emitter": "E"}  # fmt: skip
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
    """A spec, read. ``spec``: a copy with drawable symbols, and ``source`` the spec as given;
    in both a package with several gates in use is listed by its bodies (:mod:`.bodies`).
    ``parts``: what each part is. ``whole``: the same for the packages. ``boxes``:
    ``{ref: pads}`` of the parts this package draws as a box. ``unknown``: parts nobody can
    identify, each with the reason."""

    def __init__(self, source, index=None):
        index = stock_index() if index is None else index
        self.source, self.spec = source, copy.deepcopy(source)
        found = identify_parts(self.spec, index)
        self.violations = found.violations
        self.substitutions, self.boxes, self.parts = [], {}, found.parts
        if self._swap(index):
            self.parts = identify_parts(self.spec, index).parts
        for raw in self.spec.get("parts") or ():
            raw.pop("purpose", None)  # read; the drawing prints notes from the spec itself
        self.unknown = {
            r: p.conflict or p.evidence for r, p in self.parts.items() if p.kind == "unknown"
        }
        self.whole = self.parts
        self.kinds = {r: self.kind(r) for r in self.parts}
        self._boxes(index)
        self.kinds = {r: self.kind(r) for r in self.parts}
        self.chips = {r for r, kind in self.kinds.items() if kind in CHIPS}

    def kind(self, ref):
        """What the part is; one drawn as a box counts as a chip."""
        kind = self.parts[ref].kind if ref in self.parts else "unknown"
        return "ic" if ref in self.boxes and kind not in CHIPS else kind

    def open_violations(self):
        """The symbol rules the spec breaks and the drawing does not mend."""
        mended = {s.ref for s in self.substitutions}
        return [v for v in self.violations if not set(v.refs) <= mended]

    # --- the pins
    def pin(self, ref, pad):
        """The :class:`PinIdentity` of one pad, or ``None``."""
        part = self.parts.get(ref)
        return part and part.pins.get(str(pad))

    def role(self, ref, pad):
        """What the pin does, one of the roles of the identity; ``None`` when nobody knows. The
        input of a regulator is a ``supply``: it feeds the chip."""
        pin = self.pin(ref, pad)
        if pin is None or pin.role in ("unknown", "signal"):
            return None
        if pin.role == "supply" and "VOUT" in str(pin.net).upper() and "net's name" in pin.evidence:
            return None  # a chip that nobody knows may just as well make its VOUT
        if pin.role == "input" and self.parts[ref].kind in REGULATORS:
            return "supply"
        return pin.role

    def gives(self, ref, pad):
        """Is this the output or the switch pin of a regulator, or the output of another chip
        that turns a supply into one?"""
        part, role = self.parts[ref], self.role(ref, pad)
        if part.kind in REGULATORS:
            return role in ("output", "switch", "bootstrap")
        pins = part.pins.values()
        return (
            part.kind == "ic"
            and role == "output"
            and bool(re.match(r"V_?OUT", (part.pins[pad].net or "").upper()))
            and any(p.role == "input" and is_positive_supply(p.net or "") for p in pins)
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

    def capacitor_role(self, ref):
        """``bulk`` or ``bypass`` for a capacitor from a supply to ground, ``pin_bypass`` for one
        on a pin that only wants a capacitor, else ``None``."""
        part = self.parts.get(ref)
        if part is None or part.kind not in ("capacitor", "polarized_capacitor"):
            return None
        nets = [p.net for p in part.pins.values() if p.net]
        live = [n for n in nets if not is_ground_net(n)]
        if len(nets) != 2 or len(live) != 1:
            return "bypass" if live and all(is_positive_supply(n) or is_below_ground(n)
                                            for n in live) else None  # fmt: skip
        on = {self.role(r, q.pad) for r, p in self.parts.items() for q in p.pins.values()
              if q.net == live[0]}  # fmt: skip
        if is_positive_supply(live[0]) or is_below_ground(live[0]) or "supply" in on:
            return "bulk" if value_num(part.value) >= _BULK else "bypass"
        return "pin_bypass" if "bias" in on else None

    # --- the symbols
    def _swap(self, index):
        """Give every part a symbol that expresses it. True when something changed."""
        why = {r: v for v in self.violations for r in v.refs}
        libs = self.spec.get("_lib_symbols") or {}
        for raw in self.spec.get("parts") or ():
            part = self.parts.get(str(raw.get("ref")))
            if part is None or self._done(part.ref):
                continue
            hit = why.get(part.ref)
            new = hit and hit.replacement
            if not new and part.strip:
                new = _by_terminals(part, index)
            if new and new not in libs:
                self._note(part, new, "stock", hit)
                raw["symbol"] = new
        return bool(self.substitutions)

    def _done(self, ref):
        return any(s.ref == ref for s in self.substitutions)

    def _note(self, part, new, how, hit=None):
        why = hit.rule if hit else "parts.strip_without_pin_names" if part.strip \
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
        name, and a project symbol nobody could read."""
        own = self.spec.get("_lib_symbols") or {}
        d = self._bodies(Drawing(copy.deepcopy(self.spec), kinds=self.kinds))
        given = {str(p.get("ref")): p.get("symbol") for p in self.spec.get("parts") or ()}
        for ref, part in self.parts.items():
            guess = not given.get(ref)
            lost = part.kind == "unknown" and (part.strip or guess)
            lost = lost or (guess and _lacks_a_pad(d, ref))
            strip = part.strip and part.kind not in ("connector", "test_point", "mechanical")
            if lost or strip:
                self.boxes[ref] = list(part.pins)
                self._note(part, box_id(part.value, ref), "box")
        for ref in d.parts:
            _stacked(d, ref)
        for ref, part in self.parts.items():
            if ref in self.boxes or part.kind not in CHIPS or ref not in d.parts:
                continue
            lib = d.parts[ref].symbol
            tied = [q.num for q in d.pins(ref) if q.net and q.type == "no_connect"]
            if tied and not d.cat.is_multi_unit(lib):  # KiCad leaves such a pin off its net
                self.boxes[ref] = [q.num for q in d.pins(ref)]
                self.substitutions = [s for s in self.substitutions if s.ref != ref]
                why = f"the spec wires pad {', '.join(tied)}, which the symbol marks as open"
                self.substitutions.append(
                    Substitution(ref, lib, box_id(part.value, ref), "box", why)
                )
                continue
            if (lib in index and lib not in own) or d.cat.is_multi_unit(lib):
                continue
            hidden = lib in own and cramped(d, ref, own[lib])
            facing = _facing(d, ref)
            if hidden or facing or awkward(d, ref, self):
                self.boxes[ref] = [q.num for q in d.pins(ref)]
                why = (
                    "its pin names cannot be read" if hidden else
                    f"its pins {' and '.join(facing)} point at each other" if facing else
                    "its pins stand against the flow"
                )  # fmt: skip
                self.substitutions.append(
                    Substitution(ref, lib, box_id(part.value, ref), "box", why)
                )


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
    """Refuse a symbol that puts two pins on one point when the spec gives them different nets."""
    seen = {}
    for q in d.pins(ref):
        other = seen.setdefault(q.at, q)
        if other.net != q.net:
            raise StackedPins(ref, d.parts[ref].symbol, other, q)


class StackedPins(ValueError):
    """The symbol joins two pads that the spec keeps apart."""

    def __init__(self, ref, symbol, a, b):
        nets = [q.net or "no net" for q in (a, b)]
        super().__init__(
            f"{symbol} joins the pads {a.num} and {b.num} of {ref}, and the spec puts them on "
            f"{nets[0]} and {nets[1]}"
        )


def _by_terminals(part, index):
    """The library symbol of a transistor whose terminals are known: ``Q_NMOS_GSD`` for one with
    the gate on pad 1, the source on 2 and the drain on 3."""
    if part.kind not in TRANSISTORS:
        return None
    pads = {pad: _TERMINALS.get(p.role) for pad, p in part.pins.items()}
    if sorted(pads) != ["1", "2", "3"] or None in pads.values() or len(set(pads.values())) != 3:
        return None
    order = "".join(pads[p] for p in "123")
    lib = "Transistor_FET" if part.kind in ("nmos", "pmos") else "Transistor_BJT"
    name = f"{lib}:Q_{part.kind.upper()}_{order}"
    drawn = {pad: p.name for pad, p in index.pins(name).items()}
    return name if drawn == pads else None
