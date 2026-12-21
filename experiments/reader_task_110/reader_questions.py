"""#110 part C, step 1 — reader-task questions generated from kicad-cli's netlist of a sheet.

usage (repo root): PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python experiments/reader_task_110/reader_questions.py
                   SHEET.kicad_sch [--seed S] [--max 10] [--pair OTHER.kicad_sch]

Prints the questions and their mechanical answer key as JSON. With --pair, the two sheets must carry the
same netlist (`same_netlist`), or nothing is generated (`PairRefused`).

What a question may ask is decided by the netlist AND by what the drawing can show: a pin is named in a
question only when its symbol shows the pin number or name (`(pin_numbers (hide yes))` hides them on a
Device:C, on a crystal, and on the crystal_load_caps "MCU"), because a question the drawing cannot answer
measures nothing. Families (plan, `design/reader_task_test_110_2026-12-18.md`), at most 3 of each:

  pin_neighbours  which other parts are on the net of an identifiable pin (or, for a part whose pins the
                  drawing does not identify, on any of its non-rail nets)            -> set of refdes
  net_members     every part with a pin on a named net                              -> set of refdes
  rail_of         the one non-ground named net that powers a U part                 -> net name
  decoupling      capacitors between a U part's supply net and ground               -> set of refdes
  value           the value of the part of a kind between two places; every part matching the description
                  must carry the same value, or the question is dropped            -> value
  path            the series chain of two-pin parts between two non-rail places, when exactly one chain
                  exists, also when a chain may pass through an IC or a connector   -> ordered refdes

Every question is a `spec` (family + structured descriptors). `solve(spec, netlist)` computes its key from
any netlist; `render(spec)` writes its text. Relabelling (`relabel_*`) maps refs and local net names in the
sheet text, the specs and the keys together, so a relabelled sheet's own netlist re-derives the relabelled
key (the test asserts it).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
if str(REPO / "kicad_mcp") not in sys.path:
    sys.path.insert(0, str(REPO / "kicad_mcp"))
import kicad_mcp  # noqa: F401  (puts this checkout's packages/*/src on sys.path)

_sexpr = importlib.import_module("silkroute.core.sexpr")      # importable only after kicad_mcp
loads, tag_of = _sexpr.loads, _sexpr.tag_of

GROUND = re.compile(r"^(GND|AGND|DGND|PGND|SGND|GNDA|GNDD|GNDPWR|GNDREF|VSS|VSSA|0V|EARTH|CHASSIS)$", re.IGNORECASE)
FAMILIES = ("pin_neighbours", "net_members", "rail_of", "decoupling", "value", "path")
PER_FAMILY = 3
MAX_QUESTIONS = 10
MAX_NEIGHBOURS = 5          # a pin question whose answer is a long list is a counting task, not a reading one
MAX_NET_MEMBERS = 8
MAX_PATH_PARTS = 4
CANT_TELL = "CANT_TELL"
KIND_WORDS = {               # lib symbol name (after the colon) -> the word a question uses
    "R": "resistor", "R_Small": "resistor", "R_US": "resistor",
    "C": "capacitor", "C_Small": "capacitor", "C_Polarized": "capacitor", "CP": "capacitor",
    "L": "inductor", "L_Small": "inductor", "FerriteBead": "ferrite bead", "FerriteBead_Small": "ferrite bead",
    "LED": "LED", "LED_Small": "LED", "D": "diode", "D_Small": "diode", "D_Schottky": "diode",
    "D_Zener": "diode", "Crystal": "crystal", "Crystal_Small": "crystal", "Resonator": "resonator",
}


class PairRefused(ValueError):
    """The two sheets of a pair do not carry the same netlist; no questions are generated for it."""


# ------------------------------------------------------------------------------------------------ netlist
@dataclass
class Netlist:
    comps: dict                       # ref -> {"value": str, "lib": "Lib:Name"}
    nets: dict                        # net name -> frozenset((ref, pin))
    pintype: dict = field(default_factory=dict)   # (ref, pin) -> kicad pin type

    def net_of(self, ref: str, pin: str) -> str:
        for name, nodes in self.nets.items():
            if (ref, pin) in nodes:
                return name
        raise KeyError((ref, pin))

    def pins_of(self, ref: str) -> dict:
        """{pin: net} for one part, no-connect pins left out."""
        return {p: n for n, nodes in self.nets.items() for r, p in nodes if r == ref and not is_nc(self, r, p, n)}

    def parts_on(self, net: str) -> set:
        return {r for r, _ in self.nets[net]}


def is_auto(name: str) -> bool:
    return name.startswith(("Net-(", "unconnected-(", "<code"))


def is_local(name: str) -> bool:
    return name.startswith("/")


def is_rail(name: str) -> bool:
    """A global named net: a power symbol's (or global label's) name."""
    return not is_auto(name) and not is_local(name)


def display(name: str) -> str:
    return name[1:] if is_local(name) else name


def is_ground(name: str) -> bool:
    return is_rail(name) and bool(GROUND.match(name))


def is_nc(nl: Netlist, ref: str, pin: str, net: str) -> bool:
    return "no_connect" in nl.pintype.get((ref, pin), "") or net.startswith("unconnected-(")


def netlist_from_xml(root) -> Netlist:
    comps = {}
    for c in root.findall(".//components/comp"):
        ref = c.get("ref")
        if ref.startswith("#"):
            continue
        ls = c.find("libsource")
        comps[ref] = {"value": c.findtext("value") or "",
                      "lib": f"{ls.get('lib')}:{ls.get('part')}" if ls is not None else ""}
    nets, pintype = {}, {}
    for n in root.findall(".//nets/net"):
        nodes = set()
        for x in n.findall("node"):
            if x.get("ref").startswith("#"):
                continue
            nodes.add((x.get("ref"), x.get("pin")))
            pintype[(x.get("ref"), x.get("pin"))] = x.get("pintype") or ""
        if nodes:
            nets[n.get("name") or f"<code {n.get('code')}>"] = frozenset(nodes)
    return Netlist(comps, nets, pintype)


def load_netlist(sch: Path | str) -> Netlist:
    """kicad-cli's netlist of the sheet, through the same exporter build_project's netlist_partition uses."""
    from silkroute.core.authoring.netlist_partition import export_netlist
    return netlist_from_xml(export_netlist(sch))


def same_netlist(a: Netlist, b: Netlist, *, b_may_name_auto: bool = False) -> dict:
    """What differs between two netlists; {} when they are the same.

    Same = the same parts with the same values and symbols, the same partition of pins into nets, and the
    same name on every net either side names. KiCad's auto-names (``Net-(U1-Pin_5)``) are derived from
    which pin a wire happens to reach first, so an auto-named net is compared by its pins only. With
    ``b_may_name_auto`` a net auto-named in ``a`` may carry a drawn name in ``b`` (the label-soup control
    must draw SOME label on every net; its names for those nets appear in no question or key)."""
    diff = {}
    if a.comps != b.comps:
        diff["comps"] = {r: (a.comps.get(r), b.comps.get(r)) for r in sorted(set(a.comps) | set(b.comps))
                         if a.comps.get(r) != b.comps.get(r)}
    pa, pb = {v: k for k, v in a.nets.items()}, {v: k for k, v in b.nets.items()}
    if set(pa) != set(pb):
        diff["partition"] = {"only_a": sorted(sorted(s) for s in set(pa) - set(pb)),
                             "only_b": sorted(sorted(s) for s in set(pb) - set(pa))}
    names = []
    for nodes in set(pa) & set(pb):
        na, nb = pa[nodes], pb[nodes]
        if is_auto(na) and is_auto(nb):
            continue
        if is_auto(na) and b_may_name_auto:
            continue
        if na != nb:
            names.append((na, nb))
    if names:
        diff["names"] = sorted(names)
    return diff


# --------------------------------------------------------------------------------- what the sheet shows
_tag = tag_of


def _hidden(node) -> bool:
    """`(pin_numbers (hide yes))` (KiCad 8+) or `(pin_numbers hide)` (older)."""
    for x in node[1:]:
        if tag_of([x]) == "hide" or (tag_of(x) == "hide" and len(x) > 1 and tag_of([x[1]]) == "yes"):
            return True
    return False


def sheet_pin_ids(sheet_text: str) -> dict:
    """{ref: {pin_number: label}} for every pin the DRAWING identifies: "pin 3 (VI)", "pin 3" or "pin VI".
    A pin whose symbol hides both its number and its name is absent."""
    tree = loads(sheet_text)
    libs = {}
    for node in tree[1:]:
        if _tag(node) != "lib_symbols":
            continue
        for sym in node[1:]:
            if _tag(sym) != "symbol":
                continue
            show_num = show_name = True
            pins = {}
            stack = [sym]
            while stack:
                n = stack.pop()
                for x in n[1:]:
                    t = _tag(x)
                    if t == "pin_numbers" and _hidden(x):
                        show_num = False
                    elif t == "pin_names" and _hidden(x):
                        show_name = False
                    elif t == "symbol":
                        stack.append(x)
                    elif t == "pin":
                        name = next((y[1] for y in x if _tag(y) == "name"), "")
                        num = next((y[1] for y in x if _tag(y) == "number"), "")
                        if not any(_tag(y) == "hide" for y in x):
                            pins[str(num)] = str(name)
            libs[str(sym[1])] = (show_num, show_name, pins)
    out = {}
    for node in tree[1:]:
        if _tag(node) != "symbol":
            continue
        lib = next((str(y[1]) for y in node if _tag(y) == "lib_id"), "")
        ref = next((str(y[2]) for y in node if _tag(y) == "property" and str(y[1]) == "Reference"), "")
        if not ref or ref.startswith("#") or lib not in libs:
            continue
        show_num, show_name, pins = libs[lib]
        names = [n for n in pins.values()]
        ids = {}
        for num, name in pins.items():
            named = show_name and name not in ("", "~") and names.count(name) == 1 and name != num
            if show_num and named:
                ids[num] = f"pin {num} ({name})"
            elif show_num:
                ids[num] = f"pin {num}"
            elif named:
                ids[num] = f"pin {name}"
        out[ref] = ids
    return out


# --------------------------------------------------------------------------------------- descriptors
# A descriptor names a place on the drawing without naming an auto-named net:
#   {"t": "net", "name": "VIN"}            a named net (shown as a label or a power symbol)
#   {"t": "pin", "ref": "U1", "pin": "3"}  the net at an identifiable pin
#   {"t": "part", "ref": "Y1"}             any non-rail net with a pin of that part
def resolve(desc: dict, nl: Netlist, *, loose: bool = False) -> set:
    """The nets a descriptor names. `loose` reads a part descriptor the way a hasty reader might, as ANY net
    of the part, rails included; a value question is kept only when both readings give one answer."""
    t = desc["t"]
    if t == "net":
        return {n for n in nl.nets if not is_auto(n) and display(n) == desc["name"]}
    if t == "pin":
        return {nl.net_of(desc["ref"], desc["pin"])}
    if t == "part":
        return {n for n in nl.pins_of(desc["ref"]).values() if loose or not is_rail(n)}
    raise ValueError(t)


def desc_text(desc: dict, ids: dict) -> str:
    t = desc["t"]
    if t == "net":
        return f"net {desc['name']}"
    if t == "pin":
        return f"{desc['ref']} {ids[desc['ref']][desc['pin']]}"
    return desc["ref"]


def kind_word(nl: Netlist, ref: str) -> str | None:
    return KIND_WORDS.get(nl.comps[ref]["lib"].split(":", 1)[-1])


def is_cap(nl: Netlist, ref: str) -> bool:
    return kind_word(nl, ref) == "capacitor"


def two_pin(nl: Netlist, ref: str) -> tuple | None:
    pins = nl.pins_of(ref)
    return tuple(pins[p] for p in sorted(pins)) if len(pins) == 2 else None


def is_ic(ref: str) -> bool:
    return bool(re.match(r"^(U|IC)\d", ref))


# ----------------------------------------------------------------------------------------------- solve
def solve(spec: dict, nl: Netlist):
    """The answer key of one question, computed from a netlist (None when the netlist has no answer)."""
    f = spec["family"]
    if f == "pin_neighbours":
        at = spec["at"]
        nets = resolve(at, nl) if at["t"] == "pin" else resolve({"t": "part", "ref": at["ref"]}, nl)
        return sorted({r for n in nets for r in nl.parts_on(n)} - {at["ref"]})
    if f == "net_members":
        nets = resolve({"t": "net", "name": spec["net"]}, nl)
        return sorted({r for n in nets for r in nl.parts_on(n)})
    if f == "rail_of":
        names = _supply_nets(nl, spec["ref"])
        return display(names[0]) if len(names) == 1 else None
    if f == "decoupling":
        a, g = resolve(spec["at"], nl), resolve({"t": "net", "name": spec["gnd"]}, nl)
        return sorted(r for r in nl.comps if is_cap(nl, r) and (two := two_pin(nl, r))
                      and ((two[0] in a and two[1] in g) or (two[1] in a and two[0] in g)))
    if f == "value":
        m = _value_matches(nl, spec)
        vals = {norm_value(nl.comps[r]["value"]) for r in m}
        return nl.comps[m[0]]["value"] if m and len(vals) == 1 else None
    if f == "path":
        chains = _chains(nl, resolve(spec["a"], nl), resolve(spec["b"], nl))
        return chains[0] if len(chains) == 1 else None
    raise ValueError(f)


def _loose_chains(nl: Netlist, start: set, end: set) -> list:
    """Chains a reader might also take: through ANY part (an IC or a connector from one of its nets to
    another included) and across any non-rail net. A path question is kept only when this reading, too,
    finds exactly one chain. The pilot's first question set asked "from VIN to GND" ([C1]); the model read
    VIN -> U1 -> +3V3 -> R1 -> D1 -> GND on the label-soup sheet, which is why rail endpoints are now
    refused and this second reading exists."""
    out = []

    def walk(net, chain):
        if len(chain) >= MAX_PATH_PARTS:
            return
        for r in sorted(nl.comps):
            if r in chain:
                continue
            nets = set(nl.pins_of(r).values())
            if net not in nets:
                continue
            for nxt in sorted(nets - {net}):
                if nxt in end:
                    out.append([*chain, r])
                elif not is_rail(nxt) and nxt not in start:
                    walk(nxt, [*chain, r])
    for s in sorted(start):
        walk(s, [])
    return out


def _supply_nets(nl: Netlist, ref: str) -> list:
    pins = nl.pins_of(ref)
    pwr = [n for p, n in pins.items() if nl.pintype.get((ref, p)) == "power_in"]
    cand = pwr if pwr else [n for n in pins.values() if is_rail(n)]
    return sorted({n for n in cand if not is_auto(n) and not is_ground(n)})


def _value_matches(nl: Netlist, spec: dict, *, loose: bool = False) -> list:
    a, b = resolve(spec["a"], nl, loose=loose), resolve(spec["b"], nl, loose=loose)
    out = []
    for r in sorted(nl.comps):
        two = two_pin(nl, r)
        if kind_word(nl, r) != spec["kind"] or not two:
            continue
        if (two[0] in a and two[1] in b) or (two[1] in a and two[0] in b):
            out.append(r)
    return out


def _near_nets(desc: dict, nl: Netlist) -> set:
    """Where a reader looks for the part a value question describes: a named net itself, or every net of
    the part a pin or part descriptor names (its rails included)."""
    if desc["t"] == "net":
        return resolve(desc, nl)
    return set(nl.pins_of(desc["ref"]).values())


def value_without_locating(spec: dict, nl: Netlist) -> str | None:
    """Why a value question can be answered without finding the part it describes, or None.

    Two cases, both meaning that reading ANY nearby part of the asked kind gives the key:
      - two or more parts of the kind have a pin on a candidate net (`_near_nets` of either end) and all
        carry one value. Session 1 asked for "the capacitor between Q1 pin 3 and Q2 pin 1" on the flasher,
        whose two capacitors are both 10uF; the reader flagged it as a bad question;
      - every part of the kind on the whole sheet carries one value (a sheet with one resistor, one LED).
    One part near the ends with other values elsewhere on the sheet is kept: finding it is the task."""
    kind = [r for r in sorted(nl.comps) if kind_word(nl, r) == spec["kind"]]
    near = _near_nets(spec["a"], nl) | _near_nets(spec["b"], nl)
    mates = [r for r in kind if set(nl.pins_of(r).values()) & near]

    def one_value(refs):
        return len({norm_value(nl.comps[r]["value"]) for r in refs}) == 1
    if len(mates) >= 2 and one_value(mates):
        return f"every {spec['kind']} on the candidate nets ({', '.join(mates)}) is {nl.comps[mates[0]]['value']}"
    if kind and one_value(kind):
        return f"every {spec['kind']} on the sheet ({', '.join(kind)}) is {nl.comps[kind[0]]['value']}"
    return None


def session_questions(qs: list, nl: Netlist, ids: dict) -> tuple:
    """(kept, dropped): an earlier session's question list under the current rules. The surviving
    questions keep their ids, specs and keys, so a crossover compares the same questions; only their text
    is rendered again. `dropped` is [{"id", "family", "reason"}]."""
    kept, dropped = [], []
    for q in qs:
        why = value_without_locating(q["spec"], nl) if q["family"] == "value" else None
        if why:
            dropped.append({"id": q["id"], "family": q["family"], "reason": why})
        else:
            kept.append({**q, "text": render(q["spec"], ids)})
    return kept, dropped


def _chains(nl: Netlist, start: set, end: set) -> list:
    """Every series chain of two-pin parts (passives and discretes, not connectors) from a net in `start` to a net in `end`: each part's two pins on
    consecutive nets, every intermediate net holding exactly the two pins of its neighbours in the chain and
    no rail. Ordered refdes lists."""
    if start & end:
        return []
    out = []

    def walk(net, chain):
        if len(chain) >= MAX_PATH_PARTS:
            return
        for r in sorted(nl.comps):
            two = two_pin(nl, r) if kind_word(nl, r) else None     # a connector is not a series part
            if not two or r in chain or net not in two or two[0] == two[1]:
                continue
            nxt = two[1] if two[0] == net else two[0]
            if nxt in end:
                out.append([*chain, r])
            elif not is_rail(nxt) and nxt not in start and len(nl.nets[nxt]) == 2:
                walk(nxt, [*chain, r])
    for s in sorted(start):
        walk(s, [])
    return out


# ---------------------------------------------------------------------------------------------- render
def render(spec: dict, ids: dict) -> str:
    f = spec["family"]
    if f == "pin_neighbours":
        at = spec["at"]
        if at["t"] == "pin":
            return (f"Which other parts connect directly (on the same net) to {desc_text(at, ids)}? "
                    "Give their reference designators.")
        ex = spec.get("rails") or []
        clause = f"Not counting connections through {_join(ex)}, which" if ex else "Which"
        return (f"{clause} other parts connect directly (share a net) with {at['ref']}? "
                "Give their reference designators.")
    if f == "net_members":
        return f"List every part that has a pin on net {spec['net']}. Give their reference designators."
    if f == "rail_of":
        return f"Which supply net powers {spec['ref']}? Give the net name (not ground)."
    if f == "decoupling":
        return (f"Which capacitors connect directly between {desc_text(spec['at'], ids)} and {spec['gnd']}? "
                "Give their reference designators.")
    if f == "value":
        return (f"What is the value of the {spec['kind']} connected between {desc_text(spec['a'], ids)} and "
                f"{desc_text(spec['b'], ids)}? {VALUE_HINT}")
    if f == "path":
        return (f"Going from {desc_text(spec['a'], ids)} to {desc_text(spec['b'], ids)} through the parts in "
                "series, which parts are passed, in order? Give their reference designators in order.")
    raise ValueError(f)


def _join(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " or " + xs[-1]


VALUE_HINT = "Give the value (e.g. 10uF), not the reference designator."
ANSWER_KIND = {"pin_neighbours": "refset", "net_members": "refset", "rail_of": "net", "decoupling": "refset",
               "value": "value", "path": "path"}


# ------------------------------------------------------------------------------------------- candidates
def candidates(nl: Netlist, ids: dict) -> dict:
    """{family: [spec, ...]}: every question the netlist answers unambiguously and the drawing can show."""
    out = {f: [] for f in FAMILIES}
    grounds = sorted({display(n) for n in nl.nets if is_ground(n)})
    for ref in sorted(nl.comps):
        pins = nl.pins_of(ref)
        for pin in sorted(pins, key=_natkey):
            if pin in ids.get(ref, {}):
                others = nl.parts_on(pins[pin]) - {ref}
                if 1 <= len(others) <= MAX_NEIGHBOURS:
                    out["pin_neighbours"].append({"family": "pin_neighbours", "at": {"t": "pin", "ref": ref, "pin": pin}})
        if pins and not any(p in ids.get(ref, {}) for p in pins):
            rails = sorted({display(n) for n in pins.values() if is_rail(n)})
            spec = {"family": "pin_neighbours", "at": {"t": "part", "ref": ref}, "rails": rails}
            if 1 <= len(solve(spec, nl)) <= MAX_NEIGHBOURS:
                out["pin_neighbours"].append(spec)
    for n in sorted(nl.nets):
        if not is_auto(n) and 2 <= len(nl.parts_on(n)) <= MAX_NET_MEMBERS:
            out["net_members"].append({"family": "net_members", "net": display(n)})
    for ref in sorted(nl.comps):
        if not is_ic(ref):
            continue
        if len(_supply_nets(nl, ref)) == 1:
            out["rail_of"].append({"family": "rail_of", "ref": ref})
        if len(grounds) != 1:
            continue
        pins = nl.pins_of(ref)
        for pin in sorted(pins, key=_natkey):
            n = pins[pin]
            if is_auto(n) or is_ground(n):
                continue
            if not (is_rail(n) or nl.pintype.get((ref, pin)) in ("power_in", "power_out")):
                continue
            at = ({"t": "pin", "ref": ref, "pin": pin} if pin in ids.get(ref, {}) else {"t": "net", "name": display(n)})
            spec = {"family": "decoupling", "at": at, "gnd": grounds[0]}
            if solve(spec, nl) and spec not in out["decoupling"]:
                out["decoupling"].append(spec)
    for ref in sorted(nl.comps):
        two, kind = two_pin(nl, ref), kind_word(nl, ref)
        if not two or not kind or two[0] == two[1]:
            continue
        da, db = _describe(nl, ids, two[0], ref), _describe(nl, ids, two[1], ref)
        if not da or not db or da == db:
            continue
        spec = {"family": "value", "kind": kind, "a": da, "b": db}
        loose = {norm_value(nl.comps[r]["value"]) for r in _value_matches(nl, spec, loose=True)}
        if (ref in _value_matches(nl, spec) and solve(spec, nl) is not None and len(loose) == 1
                and not value_without_locating(spec, nl)):
            out["value"].append(spec)
    ends = []
    for n in sorted(nl.nets):
        if not is_auto(n):
            ends.append({"t": "net", "name": display(n)})
    for ref in sorted(ids):
        for pin in sorted(ids[ref], key=_natkey):
            try:
                n = nl.net_of(ref, pin)
            except KeyError:
                continue
            if is_auto(n) and not is_nc(nl, ref, pin, n):
                ends.append({"t": "pin", "ref": ref, "pin": pin})
    seen = set()
    for i, a in enumerate(ends):
        for b in ends[i + 1:]:
            ra, rb = resolve(a, nl), resolve(b, nl)
            key = (frozenset(ra), frozenset(rb))
            if ra & rb or key in seen or any(is_rail(n) for n in ra | rb):
                continue
            chains = _chains(nl, ra, rb)
            if len(chains) == 1 and len(_loose_chains(nl, ra, rb)) == 1:
                seen.add(key)
                seen.add((key[1], key[0]))
                out["path"].append({"family": "path", "a": a, "b": b})
    return out


def _describe(nl: Netlist, ids: dict, net: str, target: str) -> dict | None:
    if not is_auto(net):
        return {"t": "net", "name": display(net)}
    for r, p in sorted(nl.nets[net], key=lambda x: (x[0], _natkey(x[1]))):
        if r != target and p in ids.get(r, {}):
            return {"t": "pin", "ref": r, "pin": p}
    others = sorted(nl.parts_on(net) - {target})
    return {"t": "part", "ref": others[0]} if others else None


def _natkey(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s))]


def _canon(spec: dict) -> str:
    return json.dumps(spec, sort_keys=True)


# -------------------------------------------------------------------------------------------- generate
def generate(nl: Netlist, ids: dict, seed: str, max_questions: int = MAX_QUESTIONS) -> list:
    """Seeded: per family the candidates are sorted, shuffled by `seed:family` and cut to PER_FAMILY; the
    families are then taken round-robin (paths of two or more parts before one-part paths) up to
    `max_questions`. Same netlist + same drawing ids + same seed -> the same list."""
    cands = candidates(nl, ids)
    picked = {}
    for fam in FAMILIES:
        c = sorted(cands[fam], key=_canon)
        random.Random(f"{seed}:{fam}").shuffle(c)
        if fam == "path":
            c.sort(key=lambda s: len(solve(s, nl)) < 2)
        picked[fam] = c[:PER_FAMILY]
    order = []
    for i in range(PER_FAMILY):
        for fam in FAMILIES:
            if i < len(picked[fam]):
                order.append(picked[fam][i])
    order = order[:max_questions]
    return [question(spec, nl, ids, f"q{i:02d}") for i, spec in enumerate(order, 1)]


def question(spec: dict, nl: Netlist, ids: dict, qid: str) -> dict:
    key = solve(spec, nl)
    if key is None or key == []:
        raise ValueError(f"no unambiguous answer for {spec}")
    return {"id": qid, "family": spec["family"], "answer_kind": ANSWER_KIND[spec["family"]], "spec": spec,
            "text": render(spec, ids), "key": key}


def generate_pair(sheet_a: Path, sheet_b: Path, seed: str, max_questions: int = MAX_QUESTIONS, *,
                  b_may_name_auto: bool = False) -> list:
    """One question list for both sides of a pair; refuses a pair whose netlists differ (`same_netlist`), and
    re-derives every key from side b's own netlist as a second check."""
    na, nb = load_netlist(sheet_a), load_netlist(sheet_b)
    diff = same_netlist(na, nb, b_may_name_auto=b_may_name_auto)
    if diff:
        raise PairRefused(f"{Path(sheet_a).name} vs {Path(sheet_b).name}: netlists differ: {json.dumps(diff)[:600]}")
    ids_a, ids_b = sheet_pin_ids(Path(sheet_a).read_text()), sheet_pin_ids(Path(sheet_b).read_text())
    if ids_a != ids_b:
        raise PairRefused("the two sheets identify different pins (different symbols)")
    qs = generate(na, ids_a, seed, max_questions)
    bad = [q["id"] for q in qs if solve(q["spec"], nb) != q["key"]]
    if bad:
        raise PairRefused(f"side b's netlist gives other keys for {bad}")
    return qs


def netlist_digest(nl: Netlist) -> str:
    """Name-independent for auto-named nets, so two drawings of one netlist share it."""
    parts = sorted((r, c["value"], c["lib"]) for r, c in nl.comps.items())
    nets = sorted((("" if is_auto(n) else n), sorted(v)) for n, v in nl.nets.items())
    return hashlib.sha256(json.dumps([parts, nets]).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------------------------- grader
_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0, "r": 1.0, "R": 1.0,
       "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
_UNIT = r"(?:F|H|Hz|Ω|ohms?|Ohms?)?"


def norm_value(s: str):
    """22pF, 22 pF, 22p -> 2.2e-11; 4k7, 4.7k, 4.7 kΩ -> 4700.0; anything else -> case-folded text."""
    t = str(s).strip().replace(" ", "").replace("Ω", "").replace("ohms", "").replace("ohm", "")
    m = re.fullmatch(r"([0-9]*\.?[0-9]+)([pnuµμmkKMGrR]?)" + _UNIT, t)
    if m:
        return float(m.group(1)) * _SI[m.group(2)]
    m = re.fullmatch(r"([0-9]+)([pnuµμkKMGrR])([0-9]+)" + _UNIT, t)
    if m:
        return float(f"{m.group(1)}.{m.group(3)}") * _SI[m.group(2)]
    return t.casefold()


def _tokens(s: str) -> list:
    s = re.sub(r"\band\b|->|→|=>|>", ",", str(s), flags=re.IGNORECASE)
    return [t.strip(" .;:'\"()[]{}") for t in re.split(r"[,;\s]+", s) if t.strip(" .;:'\"()[]{}")]


def is_hedge(answer) -> bool:
    if answer is None or answer == CANT_TELL or not str(answer).strip():
        return True
    a = re.sub(r"[^a-z]", "", str(answer).casefold())      # letters only: "can't tell" -> "canttell"
    return a in ("canttell", "cannottell", "cantell", "unknown", "notsure", "idk", "unclear") and not re.search(r"\d", str(answer))


def normalise(kind: str, answer):
    if kind in ("refset", "path"):
        toks = [t.upper() for t in (answer if isinstance(answer, list) else _tokens(answer))]
        return frozenset(toks) if kind == "refset" else tuple(toks)
    if kind == "net":
        a = str(answer).strip().strip("'\"")
        a = re.sub(r"^net\s+", "", a, flags=re.IGNORECASE)
        return a.lstrip("/").upper()
    if kind == "value":
        return norm_value(answer)
    raise ValueError(kind)


def sheet_names(nl: Netlist) -> dict:
    """What a lenient grade may recognise on a sheet: its reference designators and its net names."""
    return {"refs": sorted(nl.comps), "nets": sorted({display(n) for n in nl.nets if not is_auto(n)})}


def grade(q: dict, answer, names: dict | None = None) -> dict:
    """{"correct", "hedge", "lenient", "misread"}.

    `correct` is the strict grade: normalised set equality (refsets), sequence equality (paths), name
    equality (nets, case-insensitive, leading '/' dropped), numeric equality with SI prefixes (values).

    `lenient` needs the sheet's `names` (`sheet_names`) and reads past annotation; without them it equals
    `correct`. Session 1's reader wrote notes into answers ("(GND) so, C1, U1, ..."):
      refset, path  only the tokens that are reference designators on the sheet are kept;
      net           a rail name without its leading '+' ("3v3" for +3V3) when the sheet has no net of the
                    bare name;
      value         the one value-shaped token in the answer, when there is exactly one.
    `misread` marks a value question answered only with reference designators: the reader answered a
    different question, and a score leaves it out of the lenient count rather than grading it wrong."""
    if answer is None or is_hedge(answer):
        return {"correct": False, "hedge": True, "lenient": False, "misread": False}
    k = q["answer_kind"]
    got, want = normalise(k, answer), normalise(k, q["key"])
    ok = _same(k, got, want)
    lenient, misread = ok, False
    if names is not None and not ok:
        refs = {r.upper() for r in names["refs"]}
        toks = answer if isinstance(answer, list) else _tokens(answer)
        if k in ("refset", "path"):
            kept = [t.upper() for t in toks if t.upper() in refs]
            lenient = (frozenset(kept) if k == "refset" else tuple(kept)) == want
        elif k == "net":
            bare = {n.lstrip("/").upper() for n in names["nets"]}
            lenient = ("+" + got) == want and got not in bare
        elif k == "value":
            vals = {v for v in (norm_value(t) for t in toks) if isinstance(v, float)}
            lenient = len(vals) == 1 and _same(k, vals.pop(), want)
            misread = bool(toks) and all(t.upper() in refs for t in toks)
    return {"correct": bool(ok), "hedge": False, "lenient": bool(lenient), "misread": misread}


def _same(kind: str, got, want) -> bool:
    if kind == "value" and isinstance(got, float) and isinstance(want, float):
        return math.isclose(got, want, rel_tol=1e-6)
    return got == want


# --------------------------------------------------------------------------------------------- relabel
def relabel_maps(nl: Netlist, seed: str) -> tuple:
    """A consistent permutation: every ref keeps its prefix (everything before its trailing number: "LED",
    "RL", "Cl", or a whole number-less "Cvcc") and gets a fresh seeded number; every local (sheet-drawn) net
    name gets a fresh neutral name. Rails and global names stay.

    The prefix, not just the first letter, is kept because it is part of the drawing: the first session-2
    build keyed on the first letter and turned LED1 into L11 (an inductor's letter) and Cl1 into C5."""
    rng = random.Random(f"{seed}:relabel")
    by_letter = {}
    for r in sorted(nl.comps, key=_natkey):
        by_letter.setdefault(ref_prefix(r), []).append(r)
    refs = {}
    for letter, rs in sorted(by_letter.items()):
        nums = rng.sample(range(1, 10 * len(rs) + 20), len(rs))
        refs.update({r: f"{letter}{n}" for r, n in zip(rs, nums)})
    local = sorted({display(n) for n in nl.nets if is_local(n)})
    nums = rng.sample(range(1, 10 * len(local) + 20), len(local))
    nets = {n: f"SIG{k}" for n, k in zip(local, nums)}
    return refs, nets


def ref_prefix(ref: str) -> str:
    return re.sub(r"\d+$", "", ref) or ref


def relabel_sheet(text: str, refs: dict, nets: dict) -> str:
    def ref_sub(m):
        return m.group(1) + refs.get(m.group(2), m.group(2)) + m.group(3)
    text = re.sub(r'(\(property "Reference" ")([^"]*)(")', ref_sub, text)
    text = re.sub(r'(\(reference ")([^"]*)(")', ref_sub, text)

    def lab_sub(m):
        return m.group(1) + nets.get(m.group(2), m.group(2)) + m.group(3)
    return re.sub(r'(\((?:label|hierarchical_label) ")([^"]*)(")', lab_sub, text)


def _relabel_obj(x, refs, nets):
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k == "ref":
                out[k] = refs.get(v, v)
            elif k in ("name", "net", "gnd"):
                out[k] = nets.get(v, v)
            else:
                out[k] = _relabel_obj(v, refs, nets)
        return out
    if isinstance(x, list):
        return [_relabel_obj(v, refs, nets) for v in x]
    return x


def relabel_questions(qs: list, ids: dict, refs: dict, nets: dict) -> list:
    """The same questions in the new names: specs mapped, keys mapped, text re-rendered."""
    ids2 = {refs.get(r, r): v for r, v in ids.items()}
    out = []
    for q in qs:
        spec = _relabel_obj(q["spec"], refs, nets)
        k = q["key"]
        if q["answer_kind"] == "refset":
            key = sorted(refs.get(r, r) for r in k)
        elif q["answer_kind"] == "path":
            key = [refs.get(r, r) for r in k]
        elif q["answer_kind"] == "net":
            key = nets.get(k, k)
        else:
            key = k
        out.append({**q, "spec": spec, "key": key, "text": render(spec, ids2)})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sheet")
    ap.add_argument("--pair")
    ap.add_argument("--seed", default="110:reader-task")
    ap.add_argument("--max", type=int, default=MAX_QUESTIONS)
    a = ap.parse_args()
    if a.pair:
        qs = generate_pair(Path(a.sheet), Path(a.pair), a.seed, a.max)
    else:
        qs = generate(load_netlist(a.sheet), sheet_pin_ids(Path(a.sheet).read_text()), a.seed, a.max)
    json.dump(qs, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
