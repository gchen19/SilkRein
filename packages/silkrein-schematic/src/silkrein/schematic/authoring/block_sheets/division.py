"""The division of a project into sheets and blocks, repaired where a drawing would suffer.

Who writes a spec says which parts belong together. A few parts end up apart from what they are for
all the same: a crystal beside a connector, a pull-up on the sheet of the sensor, a gate resistor in
a bank. :func:`repaired` moves those, with a reason for each, and takes apart what only a bundle of
named wires holds together. The rules come from the owner's notes on whole projects (#719).
"""

from __future__ import annotations

import collections
import re

from .circuit import LITTLE, UNNAMED, Circuit
from .wiring import natural

MOST = 24  # parts in a block; the 15 of the rule layout are for a whole sheet
_COLUMN = 8  # parts of one kind in a block of their own
_SMALL = 6  # pins of a connector that is no big one
_MANY = 4  # so many named signals between two chips are a bundle
_BUS = re.compile(r"(^|[^A-Z])(SDA|SCL|I2C)", re.IGNORECASE)
_LOW = re.compile(r"GND|VSS|GROUND")
_PIN_NAMED = re.compile(r"Net-\((\w+)-([^()]*[A-Za-z]{2}[^()]*)\)")


class _Plan:
    """The blocks while the rules move parts between them."""

    def __init__(self, plan: dict, circuit: Circuit):
        self.c, self.moves, self.full = circuit, [], set()
        self.blocks = [
            {"sheet": s["name"], "name": b["name"], "parts": list(b["parts"])}
            for s in plan["sheets"]
            for b in s["blocks"]
        ]
        self.sheets = [s["name"] for s in plan["sheets"]]
        self.net_names, self.ruled = (
            dict(plan.get("net_names") or {}),
            set(plan.get("by_rule") or ()),
        )
        self.titles, self.untitled = (
            plan.get("titles") or {},
            [],
        )  # {part: title of the block it leads}

    def of(self, ref):
        return next((b for b in self.blocks if ref in b["parts"]), None)

    def move(self, refs, to, why):
        refs = [r for r in refs if self.of(r) is not to]
        if not refs or to is None:
            return False
        if len(to["parts"]) + len(refs) > MOST:
            self.full |= {(r, why) for r in refs}
            return False
        for r in refs:
            old = self.of(r)
            old["parts"].remove(r)
            self.moves.append(
                {
                    "part": r,
                    "why": why,
                    "from": f"{old['sheet']}/{old['name']}",
                    "to": f"{to['sheet']}/{to['name']}",
                }
            )
        to["parts"] += refs
        return True

    def stranded(self, ref):
        """Has the part signals, and none of them another pin in its block?"""
        mine, own = set(self.of(ref)["parts"]) - {ref}, self.c.signals(ref)
        return bool(own) and not any(r in mine for n in own for r, _p in self.c.on[n])

    def feeds(self, ref):
        """A diode from one supply to another belongs to the supplies, whatever their names are."""
        return self.c.kind.get(ref) == "diode" and any(
            n not in self.c.signal and "GND" not in n.upper() for n in self.c.nets[ref]
        )

    # --- the rules
    def left_behind(self):
        """Capacitors follow the transistors or chips of their block when all of those went to one
        other block: they are the decoupling of the supply those switch, and are too few for a bank
        of their own."""
        for b in self.blocks:
            here = f"{b['sheet']}/{b['name']}"
            gone = {m["part"]: m["to"] for m in self.moves if m.get("from") == here}
            supplies = set().union(*(self.c.nets[r] - self.c.signal for r in gone))
            if (
                gone
                and b["parts"]
                and len(set(gone.values())) == 1
                and len(b["parts"]) <= len(gone)
                and all(self.c.pins[r] > 2 for r in gone)
                and all(self.c.is_capacitor(r) and self.c.nets[r] & supplies for r in b["parts"])
            ):
                to = next(iter(gone.values()))
                self.move(
                    list(b["parts"]),
                    next(o for o in self.blocks if f"{o['sheet']}/{o['name']}" == to),
                    "with its part",
                )

    def crystals(self):
        for refs, chip in self.c.crystals:
            self.move(sorted(refs), self.of(chip), "crystal")

    def pull_ups(self):
        for r in sorted(self.c.nets):
            nets, own = self.c.nets[r], self.c.signals(r)
            if self.c.kind.get(r) != "resistor" or len(own) != 1 or len(nets) != 2:
                continue
            if self._of_pull_ups(self.of(r)):
                continue
            net = next(iter(own))
            if _BUS.search(net) and (on := [q for q, _p in self.c.on[net] if self.c.is_chip(q)]):
                self.move([r], self.of(max(on, key=lambda q: (self.c.pins[q], q))), "pull-up")

    def _across(self, ref):
        """The supply, when the part stands between one and a ground."""
        nets = self.c.nets[ref]
        ground = {n for n in nets if _LOW.search(n.upper())}
        rest = nets - ground
        return (
            next(iter(rest))
            if len(nets) == 2 and ground and len(rest) == 1 and not rest & self.c.signal
            else None
        )

    def gates(self):
        for r in sorted(self.c.nets):
            net = self._across(r) if self.c.kind.get(r) == "resistor" else None
            if net and len(on := sorted(set(self.c.gates[net]))) == 1:
                self.move([r], self.of(on[0]), "gate")

    def supplies(self):
        for r in sorted(self.c.nets):
            net = self._across(r) if self.c.is_capacitor(r) else None
            if not net or len(givers := sorted(set(self.c.gives.get(net, ())))) != 1:
                continue
            here = self.of(r)
            users = [
                q
                for q, _p in self.c.on[net]
                if q != r and q in here["parts"] and not (self.c.is_plug(q) and self.c.pins[q] < 2)
            ]
            if not users and self.of(givers[0])["sheet"] == here["sheet"]:
                self.move([r], self.of(givers[0]), "supply")

    def free_name(self, name, sheet, own=None):
        """``name``, with a number when another block of the sheet has it: a block is known by
        it."""
        used = {b["name"] for b in self.blocks if b["sheet"] == sheet and b is not own}
        return next(w for w in (name, *(f"{name} ({k})" for k in range(2, 99))) if w not in used)

    def buttons(self):
        for s in self.sheets:
            loose = [
                r
                for b in self.blocks
                if b["sheet"] == s
                for r in b["parts"]
                if self.c.is_switch(r) and self.stranded(r)
            ]
            if len(loose) < 2:
                continue
            home = next(
                (
                    b
                    for b in self.blocks
                    if b["sheet"] == s
                    and b["parts"]
                    and all(self.c.is_switch(r) for r in b["parts"])
                ),
                None,
            )
            if home is None:
                home = {"sheet": s, "name": self.free_name("Buttons", s), "parts": []}
                self.blocks.append(home)
            if self.move(loose, home, "buttons") and len(home["parts"]) > len(loose):
                home["name"] = self.free_name("Buttons and joystick", s, home)

    def _of_pull_ups(self, block):
        """Did somebody declare a block of nothing but resistors from signals to supplies?"""
        return (
            block["sheet"] not in self.ruled
            and len(block["parts"]) > 2
            and all(
                self.c.kind.get(r) == "resistor"
                and len(self.c.nets[r]) == 2
                and len(self.c.signals(r)) == 1
                for r in block["parts"]
            )
        )

    def strays(self):
        for _ in range(4):
            found = [
                r
                for b in self.blocks
                if not self._of_pull_ups(b)
                for r in b["parts"]
                if self.c.kind.get(r) in LITTLE and not self.feeds(r) and self.stranded(r)
            ]
            moved = False
            for r in found:
                if not self.stranded(r):
                    continue
                here = self.of(r)
                score = collections.Counter()
                for n in sorted(
                    self.c.signals(r)
                ):  # in order: a tie must not hang on the order of a set
                    near = {q for q, _p in self.c.on[n]} - {r}
                    for q in sorted(near):
                        b = self.of(q)
                        if (
                            b["sheet"] == here["sheet"]
                        ):  # a connector before a chip, a private net first
                            score[id(b)] += (2 if self.c.is_plug(q) else 1) / len(near)
                best = [b for b in self.blocks if score[id(b)]]
                if best:
                    moved |= self.move(
                        [r], max(best, key=lambda b: round(score[id(b)], 6)), "stranded"
                    )
            if not moved:
                return

    def guards(self):
        for r in sorted(self.c.nets):
            own = self.c.signals(r)
            if not self.c.is_guard(r) or not own:
                continue
            score = collections.Counter(
                q
                for n in sorted(own)
                for q in sorted({q for q, _p in self.c.on[n]})
                if self.c.is_plug(q)
            )
            if score and (top := score.most_common(1)[0])[1] >= min(2, len(own)):
                self.move([r], self.of(top[0]), "guard")

    def arrays(self):
        """Parts of one kind on the same shared signals, such as the LEDs of a matrix, stand in
        columns. They are left alone where no block holds them together with the part that drives
        them."""
        kinds = collections.defaultdict(list)
        for r in sorted(self.c.nets, key=natural):
            if self.c.pins[r] > 2 and not self.c.is_chip(r):
                kinds[self.of(r)["sheet"], self.c.symbol[r]].append(r)
        for (sheet, _symbol), alike in sorted(kinds.items()):
            pin = {
                r: {p: n for n in self.c.signals(r) for q, p in self.c.on[n] if q == r}
                for r in alike
            }
            many = collections.Counter(pair for r in alike for pair in pin[r].items())
            shared = {pair for pair, k in many.items() if k > 3}
            refs = [r for r in alike if len(shared & set(pin[r].items())) > 1]
            own = {
                r: sorted({n for p, n in pin[r].items() if (p, n) not in shared}, key=natural)
                for r in refs
            }
            blocks = {id(self.of(r)): self.of(r) for r in refs}
            drives = {q for r in refs for n in own[r] for q, _p in self.c.on[n]} - set(refs)
            if len(refs) < 4 or not any(drives & set(b["parts"]) for b in blocks.values()):
                continue
            refs.sort(key=lambda r: [natural(n) for n in own[r]])
            each = -(-len(refs) // -(-len(refs) // _COLUMN))
            for i in range(0, len(refs), each):
                some = refs[i : i + each]
                ends = [own[r][0].split("/")[-1] for r in (some[0], some[-1]) if own[r]]
                home = {
                    "sheet": sheet,
                    "parts": [],
                    "column": True,
                    "name": self.titles.get(some[0])
                    or " ".join(
                        [
                            self.c.value[some[0]] or some[0],
                            *([f"{ends[0]} to {ends[1]}"] if len(ends) > 1 else []),
                        ]
                    ),
                }
                self.blocks.append(home)
                self.move(some, home, "array")
                if some[0] not in self.titles:
                    self.untitled.append({"part": some[0], "sheet": sheet, "from": home["name"]})

    def pieces(self):
        """A block of the rule without a chip may hold parts that have nothing to do with each
        other. Small parts that hang together go to the chip on their sheet they are wired to; a
        group with the only part of a kind on its sheet, such as an antenna and its filter, gets a
        block."""
        for b in [b for b in self.blocks if b["sheet"] in self.ruled]:
            if b.get("column") or any(self.c.is_chip(r) or self.c.is_plug(r) for r in b["parts"]):
                continue
            left, groups = set(b["parts"]), []
            while left:
                group, todo = set(), [min(left, key=natural)]
                while todo:
                    r = todo.pop()
                    if r not in group:
                        group.add(r)
                        todo += sorted(
                            {q for n in self.c.signals(r) for q, _p in self.c.on[n]} & left - group
                        )
                left -= group
                groups.append(sorted(group, key=natural))
            for group in groups:
                nets = set().union(*(self.c.signals(r) for r in group))
                if all(self.c.kind.get(r) in LITTLE for r in group):
                    score = {
                        id(o): len(
                            {
                                n
                                for n in nets
                                if any(
                                    self.c.is_chip(q) and q in o["parts"] for q, _p in self.c.on[n]
                                )
                            }
                        )
                        for o in self.blocks
                        if o["sheet"] == b["sheet"]
                    }
                    best = max(
                        (o for o in self.blocks if o["sheet"] == b["sheet"]),
                        key=lambda o: score[id(o)],
                    )
                    if score[id(best)]:
                        self.move(group, best, "piece")
                elif len(groups) > 1 and len(group) > 2:
                    lead = next(r for r in group if self.c.kind.get(r) not in LITTLE)
                    sheet = [r for o in self.blocks if o["sheet"] == b["sheet"] for r in o["parts"]]
                    if sum(self.c.symbol[r] == self.c.symbol[lead] for r in sheet) > 1:
                        continue  # a key of a matrix, not a part of its own kind
                    home = {"sheet": b["sheet"], "name": self.c.title(lead), "parts": []}
                    self.blocks.append(home)
                    self.move(group, home, "piece")

    def banks(self):
        """A bank of capacitors that no agent gave a title goes to the one chip on its sheet that
        its supply feeds."""
        for b in list(self.blocks):
            nets = {self._across(r) for r in b["parts"] if self.c.is_capacitor(r)}
            if (
                not re.fullmatch(r"rest( \d+)?", b["name"])
                or len(nets) != 1
                or None in nets
                or not all(self.c.is_capacitor(r) and self._across(r) for r in b["parts"])
            ):
                continue
            net = next(iter(nets))
            fed = [
                o
                for o in self.blocks
                if o is not b
                and o["sheet"] == b["sheet"]
                and any(self.c.is_chip(q) for q, _p in self.c.on[net] if q in o["parts"])
            ]
            if len(fed) == 1:
                self.move(list(b["parts"]), fed[0], "bank")

    def chips(self):
        """Take apart what only a bundle of named wires holds together."""
        for b in list(self.blocks):
            big = [
                r
                for r in b["parts"]
                if self.c.is_chip(r) or (self.c.is_plug(r) and self.c.pins[r] > _SMALL)
            ]
            if len(big) < 2:
                continue
            group = {r: r for r in b["parts"]}

            def top(r, group=group):
                while group[r] != r:
                    r = group[r]
                return r

            inside = set(b["parts"])
            for n in sorted(self.c.signal, key=lambda n: (len(self.c.on[n]), n)):
                on = sorted({r for r, _p in self.c.on[n]} & inside)
                here = [r for r in on if r in big]
                if len(here) > 1 and not UNNAMED.match(n):  # a name can join these; each small part
                    keep = max(
                        here, key=lambda r: (self.c.pins[r], r)
                    )  # stays at the largest of them
                    on = [r for r in on if r not in here or r == keep]
                for r in on[1:]:
                    if not (
                        top(r) in map(top, big)
                        and top(on[0]) in map(top, big)
                        and top(r) != top(on[0])
                        and not UNNAMED.match(n)
                    ):
                        group[top(r)] = top(on[0])
            parts = collections.defaultdict(list)
            for r in b["parts"]:
                parts[top(r)].append(r)
            cores = [g for g in parts.values() if any(r in big for r in g)]
            if len(cores) < 2 or not self._bundled(cores, big):
                continue
            rest = [r for g in parts.values() if g not in cores for r in g]
            last, order = cores[0], b["parts"]
            for r in rest:  # a rail capacitor follows the chip listed before it
                before = [q for q in order[: order.index(r)] if self.c.is_chip(q)]
                last = next((g for g in cores if before and before[-1] in g), last)
                last.append(r)
            at, new = self.blocks.index(b), []
            for g in cores:
                lead = max((r for r in g if r in big), key=lambda r: self.c.pins[r])
                new.append(
                    {
                        "sheet": b["sheet"],
                        "name": self.titles.get(lead) or self.c.title(lead),
                        "parts": sorted(g, key=order.index),
                    }
                )
                if lead not in self.titles:
                    self.untitled.append({"part": lead, "sheet": b["sheet"], "from": b["name"]})
            self.blocks[at : at + 1] = new
            self.moves.append(
                {"block": f"{b['sheet']}/{b['name']}", "why": "chips", "into": len(cores)}
            )

    def _bundled(self, cores, big):
        """Do so many named signals run between two of the groups, or one bus over three of them?"""
        many = collections.Counter()
        for n in self.c.signal:
            on = [
                i for i, g in enumerate(cores) if any(r in g and r in big for r, _p in self.c.on[n])
            ]
            many.update((i, j) for i in on for j in on if i < j)
            if len(on) > 2:
                return True
        return any(v >= _MANY for v in many.values())

    def words(self):
        """The words nobody gave: a block of the rule is called by its largest chip or plug, and a
        net that KiCad numbered and that joins two blocks by the name of its pin."""
        used = {b["name"] for b in self.blocks}
        for b in self.blocks:
            m = re.fullmatch(r"(rest|orphan:\w+|[A-Z]+\d+)( \d+)?", b["name"])
            if not m or not b["parts"]:
                continue
            used.discard(b["name"])
            big = [r for r in b["parts"] if self.c.is_chip(r) or self.c.is_plug(r)]
            if big:
                name = self.c.title(max(big, key=lambda r: (self.c.is_chip(r), self.c.pins[r], r)))
            elif len(b["parts"]) < 5:
                name = ", ".join(sorted(b["parts"], key=natural))
            else:
                name = "Other parts" if m[1][0] in "ro" else f"Parts at {m[1]}"
            b["name"] = next(
                w for w in (name, *(f"{name} ({k})" for k in range(2, 99))) if w not in used
            )
            used.add(b["name"])
        taken = set(self.c.on)
        for n in sorted(self.c.on):
            m = _PIN_NAMED.fullmatch(n)
            if (
                m
                and not re.match(r"Pad|Pin_|~", m[2])
                and len({id(self.of(r)) for r, _p in self.c.on[n]}) > 1
            ):
                word = re.sub(r"\W+", "_", m[2]).strip("_")
                name = next((w for w in (word, f"{m[1]}_{word}") if w not in taken), None)
                if name:
                    self.net_names[n] = name
                    taken.add(name)

    def result(self) -> dict:
        return {
            "sheets": [
                {
                    "name": s,
                    "blocks": [
                        {"name": b["name"], "parts": b["parts"]}
                        for b in self.blocks
                        if b["sheet"] == s and b["parts"]
                    ],
                }
                for s in self.sheets
                if any(b["sheet"] == s and b["parts"] for b in self.blocks)
            ],
            "net_names": self.net_names,
            "moves": self.moves,
            "open_nets": self.c.open_nets(),
            "titles": self.titles,
            "untitled": self.untitled,
            "no_room": sorted(self.full),
        }


def repaired(circuit: Circuit, plan: dict) -> dict:
    """The plan ``{"sheets": [{"name", "blocks": [{"name", "parts"}]}], "titles", "by_rule"}`` with
    its blocks repaired, and ``net_names``, ``moves``, ``open_nets``, ``untitled`` and
    ``no_room``."""
    p = _Plan(plan, circuit)
    before = sorted(r for b in p.blocks for r in b["parts"])
    for rule in (
        p.crystals, p.pull_ups, p.gates, p.supplies, p.buttons, p.guards, p.arrays, p.strays,
        p.chips, p.strays, p.left_behind, p.pieces, p.banks, p.words,
    ):  # fmt: skip
        rule()
    out = p.result()
    if before != sorted(r for s in out["sheets"] for b in s["blocks"] for r in b["parts"]):
        msg = "the repair lost or doubled a part"
        raise AssertionError(msg)
    return out
