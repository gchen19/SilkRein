"""Blocks for a sheet whose spec declares none: every chip takes the parts it reaches first.

A group over :data:`MAX` parts is cut in reference order, and small leftovers share a block. An
agent that says what the blocks are does better; this is what a project gets without one.
"""

from __future__ import annotations

import collections
import re

from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

MAX = 15  # parts of a block
CHIP_PINS = 5
_RAIL = re.compile(
    r"[+-]?\d*V|[+-]\d|.*GND|V(CC|DD|SS|IN|PP|BUS)|-?VAA", re.IGNORECASE
)  # the start of a supply's name


def blocks_by_rule(spec: dict) -> dict:
    """``{"sheets": [{"name", "blocks": [{"name", "parts"}]}], "by_rule": [sheet]}``."""
    where = {p["ref"]: p.get("sheet") or "main" for p in spec["parts"]}
    catalog = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})
    pins = {p["ref"]: _pin_count(catalog, p.get("symbol")) for p in spec["parts"]}
    power = {n["name"] for n in spec["nets"] if _RAIL.match(n["name"].split("/")[-1])}
    sheets = [{"name": s, "blocks": _blocks(s, {r for r in where if where[r] == s},
                                            spec["nets"], pins, power)}
              for s in dict.fromkeys(where.values())]  # fmt: skip
    return {"sheets": sheets, "by_rule": [s["name"] for s in sheets]}


def _pin_count(catalog, symbol) -> int:
    try:
        catalog.ensure(symbol)
        return len(re.findall(r"\(pin\s", catalog.block(symbol) or ""))
    except (KeyError, LookupError, ValueError, TypeError):
        return 0


def _blocks(sheet, mine, nets, pins, power) -> list:
    if len(mine) <= MAX:
        return [{"name": sheet, "parts": sorted(mine)}]
    nets = [{"name": n["name"], "nodes": [x for x in n["nodes"] if x[0] in mine]} for n in nets]
    chip = around_chips(mine, pins, nets, power)
    groups, rest, out = {}, [], []
    for r in sorted(mine):
        groups.setdefault(chip.get(r, "rest"), []).append(r)
    for name, refs in groups.items():
        if len(refs) < 3 and pins.get(refs[0], 0) < CHIP_PINS:
            rest += refs
        else:
            out += [(name, refs[i : i + MAX]) for i in range(0, len(refs), MAX)]
    out += [("rest", rest[i : i + MAX]) for i in range(0, len(rest), MAX)]
    seen, named = collections.Counter(), []
    for name, refs in out:
        seen[name] += 1
        named.append({"name": name if seen[name] == 1 else f"{name} {seen[name]}", "parts": refs})
    return named


def around_chips(parts, pins, nets, power) -> dict[str, str]:
    """``{part: its chip}``. Every chip is a group; every other part joins the chip it reaches in
    the fewest steps over signals through parts that are no chips (a tie: the chip with more pins
    on the part's own nets, then the one with more pins, then the lower reference). Parts that
    reach no chip are called ``orphan:`` and the first of those they hang together with."""
    on, members = collections.defaultdict(set), {}
    for n in nets:
        if n["name"] not in power and len(n["nodes"]) > 1:
            members[n["name"]] = refs = {r for r, _p in n["nodes"] if r in parts}
            for r in refs:
                on[r].add(n["name"])
    chips = sorted(r for r in parts if pins.get(r, 0) >= CHIP_PINS)
    label = {c: c for c in chips}
    front = chips
    while front:
        near = collections.defaultdict(set)
        for r in front:
            for net in on[r]:
                for q in members[net] - set(label):
                    near[q].add(label[r])
        front = []
        for q, found in sorted(near.items()):
            shared = {c: sum(c in members[net] for net in on[q]) for c in found}
            label[q] = min(found, key=lambda c, k=shared: (-k[c], -pins.get(c, 0), c))
            front.append(q)
    for r in sorted(parts):
        if r in label:
            continue
        group, todo = set(), [r]
        while todo:
            if (x := todo.pop()) not in group:
                group.add(x)
                todo += [q for net in on[x] for q in members[net] if q not in label]
        label |= dict.fromkeys(group, f"orphan:{min(group)}")
    return label
