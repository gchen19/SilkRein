"""The owner's drafting rules (O1 to O14), checked on a finished drawing.

Each check answers with what it found, one phrase per fault, and with ``None`` when the drawing
has nothing the rule is about. A rule that nobody can test yet says so; it never counts as met.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from ..part_identity import CONNECTOR
from ..part_identity.kinds import is_strip
from .board_names import board_nets
from .box_need import is_plain
from .buses import own_names
from .channels import misfits
from .connectivity import pieces, place
from .copies import stage_of
from .counts import crossing, metrics
from .flow import power_flow, stays
from .known_caps import known_part, users
from .loops import way_between
from .net_use import is_auto_name
from .notes import wire_leads_to, wire_shows
from .own_ground import SHARED, OwnGround, bypass
from .pulls import pulls
from .rail_groups import one_rail
from .split_nets import real
from .values import AMPLIFIERS, CHIPS, PLUGS, natural

_OUT = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


@dataclass(frozen=True)
class Rule:
    """One rule on one drawing. ``met`` is ``None`` when the rule does not apply or cannot be
    tested (``findings`` then says why), and when the spec leaves it open: ``undecided`` then
    names what the spec does not say."""

    id: str
    text: str
    met: bool | None
    findings: tuple[str, ...] = ()
    undecided: tuple[str, ...] = ()


def check_rules(d, m, left=(), faults=None):
    """Every owner rule as a :class:`Rule`. ``m`` is the model the drawing was made from;
    ``left`` names the notes and outlines that found no room; ``faults`` is what
    :func:`.counts.metrics` says of the drawing, for a caller who has asked it already."""
    sheet = _Sheet(d, m, tuple(left), metrics(d) if faults is None else faults)
    out = []
    for rule, text, check in _RULES:
        found = check(sheet)
        left_open = tuple(_unsaid(sheet)) if rule == "O4" else ()
        met = None if found is None or (left_open and not found) else not found
        out.append(Rule(rule, text, met, tuple(found or ()), left_open))
    out.insert(
        9, Rule("O10", _O10, None, ("no test: a spec does not say which parts are a module",))
    )
    return tuple(out)


class _Sheet:
    """The drawing with what the checks share: which pins one drawn wire joins."""

    def __init__(self, d, m, left, faults):
        self.d, self.m, self.reading, self.left = d, m, m.reading, left
        self.piece, self._find, _names = pieces(d)
        self.on = defaultdict(list)  # net -> pins that are on the sheet
        for r in d.parts:
            for q in d.pins(r):
                if q.net:
                    self.on[q.net].append(q)
        self.crossed = faults.get("crossing", ())
        self.over = faults.get("wire_through_body", ())

    def wire_of(self, pin):
        """The piece of drawn wire a pin is on."""
        return self.piece[pin.ref, pin.num]

    def piece_at(self, at):
        """The piece of drawn wire at a point."""
        return self._find(place(at))

    def pieces_of(self, pins):
        """How many pieces of wire the pins are on."""
        return len({self.wire_of(q) for q in pins})

    def role(self, pin):
        """What the pin does."""
        return self.reading.role(pin.ref, pin.num)


def _boxed_chips(s):
    """O1."""
    return [
        f"{r} is drawn as a connector strip"
        for r, p in s.d.parts.items()
        if is_strip(p.symbol) and s.d.kinds.get(r) not in PLUGS | {"mechanical"}
    ]


def _drawn_rails(s):
    """O2. A rail may be in several pieces, each with its own symbol, but not inside one group of
    parts (:mod:`.rail_groups`), and no piece may be joined by a text alone."""
    shown = {n for n, *_ in s.d.powers}
    rails = {n for n in s.on if s.m.c(n) in ("P", "G") and s.pieces_of(s.on[n]) > 1}
    alone, found = _own_symbols(s), []
    for net in sorted(shown | rails):
        for g in one_rail(s, net, alone):
            at = ", ".join(f"{q.ref} pin {q.num}" for q in g)
            found.append(f"{net} has {len(g)} symbols where one straight rail fits: {at}")
        with_symbol = {s.piece_at(at) for n, at, _turn in s.d.powers if n == net}
        texts = {s.wire_of(q): q for q in reversed(s.on[net])} if net in rails else {}
        found += [f"{net} is joined to {q.ref} pin {q.num} by a text, not by its symbol"
                  for piece, q in sorted(texts.items()) if piece not in with_symbol]  # fmt: skip
    return found if shown or rails else None


def _own_symbols(s):
    """The parts that keep a ground symbol of their own: an op-amp, the capacitor at its supply
    pin where a wire joins them, and a crystal with its load capacitors."""
    amps = {r for r, k in s.d.kinds.items() if k in AMPLIFIERS}
    clocks = {r for o in s.m.osc.values() for r in o.refs}
    caps = {
        c
        for c, pin, who in _bypass_caps(s)
        if _wired_to(s, pin, {who} & amps if who else amps)
    }
    return amps | clocks | caps


def _feedback_nets(s):
    """The inverting inputs that a feedback part returns to."""
    loops = {dev for _a, _b, dev in s.m.fb.values() if s.d.kinds.get(dev) in AMPLIFIERS}
    return {
        q.net for net in s.on.values() for q in net if q.ref in loops and s.role(q) == "inverting"
    }


def _no_crossed_feedback(s):
    """O3. Of an output tied straight to its own inverting input the tie counts: the net may cross
    others on its way to the next part."""
    nets, d = _feedback_nets(s), s.d
    ties = {k: v for k, v in s.m.taps.items()
            if s.m.c(k[1]) == "S" and d.kinds.get(k[0]) in AMPLIFIERS}  # fmt: skip
    if not (nets or ties):
        return None
    found = [f"{a} crosses {b}" for a, b in s.crossed if nets & {a, b}]
    for (ref, net), (gives, reads) in sorted(ties.items()):
        at = {q.num: q.at for q in d.pins(ref)}
        ways = [way_between(d, net, at[g], at[r]) for g in gives for r in reads
                if g in at and r in at]  # fmt: skip
        others = {n for way in ways for leg in way for n, a, b in d.wires
                  if n != net and crossing(*leg, a, b)}  # fmt: skip
        found += [f"{net} crosses {n} at {ref}" for n in sorted(others) if net not in nets]
    return found


def _bypass_caps(s, roles=("bypass", "pin_bypass")):
    """``[(capacitor, its pin on the rail, the part it is known to serve or None)]``."""
    out = []
    for c in s.d.parts:
        if s.reading.capacitor_role(c) not in roles:
            continue
        live = [q for q in s.d.pins(c) if q.net and s.m.c(q.net) != "G"]
        out += [(c, q, known_part(s.d, s.m.source, s.reading, c, q.net)) for q in live[:1]]
    return out


def _wired_to(s, pin, refs):
    """Does a drawn wire join the pin to a chip of ``refs`` on its net?"""
    return any(s.wire_of(k) == s.wire_of(pin) for k in s.on[pin.net] if k.ref in refs)


def _bypass_shown(s):
    """O4, for the capacitors whose part is known. Where the spec names the chip, the wire must
    lead there and nowhere else first. The capacitors of two chips share no ground wire."""
    named = {str(p.get("ref")) for p in s.m.source["parts"] if p.get("decouples")}

    def shown(c, pin, who):
        return wire_leads_to(s.d, pin, who) if c in named else _wired_to(s, pin, {who})

    told = " ".join(t for t, _at in s.d.notes)
    caps = _bypass_caps(s)
    dark = [
        f"nothing shows which pin {c} serves"
        for c, pin, who in caps
        if who and s.d.kinds.get(who) in CHIPS and not shown(c, pin, who)
        and c not in told and not _in_range(c, told)
    ]  # fmt: skip
    mixed = [f"{' and '.join(', '.join(g) for g in groups)} {SHARED}"
             for groups in OwnGround(s.d, bypass(s.m)).mixed()]  # fmt: skip
    return dark + mixed if caps or mixed else None


def _unsaid(s):
    """O4, the others: ``C2, C3 on +3V3`` where no wire shows a chip that the rail feeds, or any
    chip where none is known to be fed by it. The chip that makes the rail is not what a small
    capacitor is there for; a bulk one serves the rail of the chips that are known."""
    by = defaultdict(list)
    for c, pin, who in _bypass_caps(s, ("bypass", "pin_bypass", "bulk")):
        fed = users(s.d, s.reading, c, pin.net)
        if who or (fed and s.reading.capacitor_role(c) == "bulk"):
            continue
        if not wire_shows(s.d, pin, fed or s.reading.chips):
            by[pin.net].append(c)
    return [f"{', '.join(caps)} on {net}" for net, caps in sorted(by.items())]


def _in_range(ref, text):
    """Is ``C3`` inside a ``C1-C4`` of the text?"""
    head = ref.rstrip("0123456789")
    number = ref[len(head) :]
    for word in text.replace(",", " ").replace(":", " ").split():
        a, dash, b = word.partition("-")
        if dash and number and a.startswith(head) and b.startswith(head):
            lo, hi = a[len(head) :], b[len(head) :]
            if lo.isdigit() and hi.isdigit() and int(lo) <= int(number) <= int(hi):
                return True
    return False


def _wired_feedback(s):
    """O5. Of an output that its own chip taps, the tie has to be a wire; the rest of its net may
    go by name."""
    nets = {n for n, pins in s.on.items() for q in pins if s.role(q) == "feedback"}
    nets = {n for n in nets | _feedback_nets(s) if s.m.c(n) == "S" and len(s.on[n]) > 1}
    taps = {(r, n): pads for (r, n), pads in s.m.taps.items() if s.m.c(n) == "S"}  # no rail
    if not (nets or taps):
        return None
    found = [f"{n} is joined by name" for n in sorted(nets) if s.pieces_of(s.on[n]) > 1]
    found += [
        f"{ref} pins {', '.join((*gives, *reads))} on {n} are joined by name"
        for (ref, n), (gives, reads) in sorted(taps.items())
        if n not in nets and len({s.piece[ref, p] for p in (*gives, *reads)}) > 1
    ]
    return found + [f"{n} runs over {r}" for n, r in s.over if n in nets]


def _wired_pulls(s):
    """O6. At the transistor of a copied stage the resistor is wired to that one."""
    pulled, found, stage = pulls(s.m), [], stage_of(s.m)
    for q in (q for r, n in pulled.items() for q in s.d.pins(r) if q.net == real(n)):
        ends = [k for k in s.on[q.net] if k.ref in s.m.dev]
        mine = [k for k in ends if q.ref in stage and stage.get(k.ref) == stage[q.ref]]
        ends = mine or [k for k in ends if s.d.kinds.get(k.ref) in CHIPS] or ends
        if ends and all(s.wire_of(k) != s.wire_of(q) for k in ends):
            found.append(f"{q.ref} is joined to {q.net} by name")
    return found if pulled else None


def _buses(s):
    """O7. The signals of a bundle that somebody named have their names at the pins, and no bus. A
    bus is for those without a name."""
    named = {n for ns, *_ in s.d.buses for n in ns if not is_auto_name(n)}
    wired = {n for n, own in own_names(s.m).items() if _wired_to_own(s, n, own)} - named
    found = [f"{', '.join(sorted(named, key=natural))} have names of their own and are on a bus"
             ] * bool(named)  # fmt: skip
    found += [f"{n} is wired, and the bundle it is of has names at its pins"
              for n in sorted(wired, key=natural)]  # fmt: skip
    if not s.m.buses and not s.d.buses:
        return found if s.m.at_pins else None
    ends = [at for at, _way in s.d.bus_entries]
    buses = [list(dict.fromkeys(map(real, ns))) for ns in s.m.buses.values()]
    buses += [list(ns) for ns, *_ in s.d.buses if not any(set(ns) <= set(b) for b in buses)]
    entries = {
        n: [s.piece_at(at) for k, a, b in s.d.wires if k == n for at in ends if at in (a, b)]
        for ns in buses
        for n in ns
    }  # a line that runs over the bus enters it and leaves it
    for ns in buses:
        off = [n for n in ns if len(entries[n]) < 2]
        found += [f"{', '.join(off)} not on the bus"] * bool(off)
        away = defaultdict(list)
        for n in (n for n in ns if n not in off):
            for r in sorted({q.ref for q in s.on[n] if s.d.kinds.get(q.ref) == "connector"}):
                if all(s.wire_of(q) not in entries[n] for q in s.on[n] if q.ref == r):
                    away[r].append(n)
        found += [f"{', '.join(k)} of {r} not on the bus" for r, k in away.items()]
    return found


def _wired_to_own(s, net, own):
    """Does a wire of the net join a pin of one of its ``own`` parts to another chip or
    connector?"""
    on = defaultdict(set)
    for q in s.on[net]:
        if q.ref in s.m.dev:
            on[s.wire_of(q)].add(q.ref)
    return any(len(refs) > 1 and refs & own for refs in on.values())


def _said(s):
    """O8."""
    if not (s.d.notes or s.d.regions or s.left):
        return None
    return [f"no room for: {text}" for text in s.left]


def _filtered_supplies(s):
    """O9."""
    nets = [n for n in s.on if s.m.c(n) == "P" and s.m.filtered(n)]
    found = []
    for n in nets:
        filters = [q for q in s.on[n] if s.m.kind[q.ref] in ("L", "FB", "R")]
        facing = [q for q in s.on[n] if s.d.kinds.get(q.ref) in CHIPS and q.out == (-1, 0)]
        found += [
            f"{q.ref} pin {q.num} faces the filter of {n} and is not wired to it"
            for q in facing
            if all(s.wire_of(q) != s.wire_of(k) for k in filters)
        ]
    return found if nets else None


def _output_rails(s):
    """O11."""
    nets = [n for n in s.on if s.m.output_name(n)]
    drawn = {n for n, *_ in s.d.powers}
    if not nets:
        return None
    return [f"{n} is drawn as a supply and no regulator makes it" for n in nets
            if n in drawn and not s.m.made(n)]  # fmt: skip


def _tags(s):
    """O12. The author's own name written along a wire is no tag: it leads nowhere."""
    found, sought = [], board_nets(s.m) | s.d.named
    for n in sorted({n for n, *_ in s.d.labels} - sought):
        ends = {q.ref for q in s.on[n] if q.ref not in s.m.two}
        inside = s.m.drv[n] and s.m.use[n]  # something here gives it and something reads it
        whole = s.pieces_of(s.on[n]) == 1 and not _header(s, n)
        if inside and len(ends) > 1 and whole:
            found.append(f"{n} is wired on this sheet and carries a name as well")
        elif whole and len(s.on[n]) > 1 and stays(s.m, n):
            found.append(f"{n} ends on this sheet and carries a tag")
    return found


def _header(s, net):
    """A numbered header pin shows no function: the name on its wire is the pin's name (O10)."""
    return any(q.ref in s.m.conn for q in s.on[net])


def _symbols(s):
    """O13."""
    return [f"{', '.join(v.refs)}: {v.message}" for v in s.reading.open_violations()]


def _conventions(s):
    """O14. KiCad's own chip symbols are drawn as they come; a box, a transistor and a shunt
    reference stand as their kind wants it, unless the symbol is a plain rectangle: the owner takes
    its pins in package order too. A filtered supply faces its filter (O9), and the
    switch pin of a boost converter its inductor."""
    found = []
    pictures = {r for r in s.m.upright if not is_plain(s.d.cat.block(s.d.parts[r].symbol))}
    for r in sorted({*s.m.strip, *pictures}):
        usual = s.reading.sides(r)
        for q in s.d.pins(r):
            side = usual.get(q.num)
            if side is None or not q.net or q.out == _OUT[side]:
                continue
            if r in s.m.upright and _mirrored(s, r, q):
                s.m.strays[r, q.num] = "the part mirrors its twin"
            if (r, q.num) in s.m.strays:
                continue
            found.append(f"{r} pin {q.num} ({s.role(q)}) is not {side}")
    found += _off_the_edge(s)
    unlike = misfits(s.m, s.d.body)
    found += [f"{b} is not drawn like {a}, whose block it repeats" for a, b in unlike]
    for r in s.m.conn:
        flow = power_flow(s.m, r)
        if flow and any(q.net and q.out != _OUT[CONNECTOR.faces[flow]] for q in s.d.pins(r)):
            found.append(f"connector {r} is an {flow} and does not face {CONNECTOR.faces[flow]}")
        elif _turned_away(s, r):
            found.append(f"connector {r} does not face its circuit")
    return found


def _off_the_edge(s):
    """Supply connectors with something of their own circuit on the outside."""
    found = []
    centre = {r: (b[0] + b[2]) / 2 for r in s.d.parts for b in [s.d.body(r)]}
    for r in s.m.conn:
        side = {"input": -1, "output": 1}.get(power_flow(s.m, r))
        if not side:
            continue
        live = [q for q in s.d.pins(r) if q.net and s.m.c(q.net) != "G"]
        near = {k.ref for q in live for k in s.on[q.net] if s.wire_of(k) == s.wire_of(q)}
        near -= set(s.m.conn)
        out = [q for q in sorted(near) if (centre[q] - centre[r]) * side > 0]
        if out:
            way = "left" if side < 0 else "right"
            found.append(f"connector {r} does not stand {way} of {', '.join(out)}")
    return found


def _turned_away(s, ref):
    """Does a one-sided connector have most of the pins it is wired to behind its back?"""
    pins = [q for q in s.d.pins(ref) if q.net]
    if len({q.out for q in pins}) != 1 or not pins[0].out[0]:
        return False
    ahead = [
        (far.at[0] - q.at[0]) * q.out[0]
        for q in pins
        if s.m.c(q.net) == "S"
        for k in s.on[q.net]
        if k.ref != ref and s.wire_of(k) == s.wire_of(q)
        for far in _behind_a_part(s, ref, k)
    ]
    return sum(v < 0 for v in ahead) > len(ahead) / 2


def _behind_a_part(s, ref, pin):
    """What a wire leads to that ends at this pin: a resistor in the line is not the circuit, the
    chips that its other end is wired to are. The pin itself where there is nothing like that."""
    other = [q for q in s.d.pins(pin.ref) if q.num != pin.num] if pin.ref in s.m.two else []
    if len(other) != 1 or not other[0].net or s.m.c(other[0].net) != "S":
        return [pin]
    far = [k for k in s.on[other[0].net] if k.ref != ref and k.ref in s.m.dev
           and s.wire_of(k) == s.wire_of(other[0])]  # fmt: skip
    return far or [pin]


def _mirrored(s, ref, pin):
    """Two transistors that face each other: this pin points at the like pin of the other."""
    return any(
        s.d.kinds[r] == s.d.kinds[ref]
        and s.d.slot(r, q.num) == s.d.slot(ref, pin.num)
        and q.out == (-pin.out[0], 0)
        for r in s.m.upright
        if r != ref
        for q in s.d.pins(r)
    )


_O10 = "an analog circuit is wired; connections between chips are named"
_RULES = (
    ("O1", "a chip is a box, never a connector strip", _boxed_chips),
    ("O2", "each group of parts hangs from one drawn supply and ground rail", _drawn_rails),
    ("O3", "no wire crosses the feedback of an amplifier", _no_crossed_feedback),
    ("O4", "a decoupling capacitor shows which part it serves", _bypass_shown),
    ("O5", "a feedback tap is always wired, never over a part", _wired_feedback),
    ("O6", "pull-ups and pull-downs are wired", _wired_pulls),
    ("O7", "a bundle of named signals has its names at the pins, one without names a bus", _buses),
    ("O8", "notes and outlines state what the board must keep", _said),
    ("O9", "a filtered supply is wired to a pin that faces its filter", _filtered_supplies),
    ("O11", "VOUT is a rail only where a regulator makes it", _output_rails),
    ("O12", "only a net that leaves the sheet carries a tag", _tags),
    ("O13", "a symbol expresses the part it stands for", _symbols),
    ("O14", "a part follows the drawing convention of its kind", _conventions),
)
