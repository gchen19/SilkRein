"""Which chip pin each bypass capacitor is for, worked out once for the sheet and the board (#1305).

A spec says it with ``decouples``. Where it says nothing, the capacitor belongs to the chip the
schematic draws it at (the rule of ``rule_layout.serves``), and the board follows. :func:`paired`
works that out and leaves it in the spec as ``_decoupling``, ``{"C7": "U3.5"}``: the rule layout and
``compose_sheets`` read it there, ``parse_spec`` hands it to the board placer as
``CircuitSpec.decoupling``. The search engine (``sch_gd``) reads ``decouples`` alone: its own choice
for an undeclared capacitor is neither followed nor changed here.

A capacitor the rule names no chip for (a bulk one on a rail no chip of the sheet makes, or too few
for the chips of a rail) is not in the map, and the placer settles it by its own rule.
:func:`pairs_used` tells an author both, in a form to copy into the spec.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from silkrein.layout.authoring.pcb.decap_infer import infer_decouples
from silkrein.layout.authoring.pcb.decap_supply import name_supply_pins
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.rule_layout import drawn_pairs
from silkrein.schematic.authoring.sch.rule_bridge import layout_spec

KEY = "_decoupling"


def _undeclared(spec: Mapping) -> bool:
    return any(str(p.get("ref", "")).startswith("C") and not p.get("decouples")
               for p in spec.get("parts") or ())


def _homes(spec: Mapping) -> dict[str, tuple]:
    """``{part: (its sheet, its block)}`` of a spec that divides the circuit, else empty."""
    block = {str(r): c["name"] for c in spec.get("clusters") or () for r in c["parts"]}
    home = {}
    for p in spec["parts"]:             # a unit without a sheet stands with the others
        ref = str(p["ref"])
        home[ref] = (p.get("sheet") or home.get(ref, (None,))[0], block.get(ref))
    return home if len(set(home.values())) > 1 else {}


def decoupling(spec: Mapping, extra_lib_symbols: dict | None = None) -> dict[str, str]:
    """``{capacitor: "U3.5"}``: where the sheet draws each bypass capacitor, declared or not. The
    pin is the chip's supply pin on the capacitor's rail; several capacitors are spread over
    several pins, the smallest first. Raises what the parser and the layout's reading raise."""
    chips = drawn_pairs(layout_spec(dict(spec), extra_lib_symbols), _homes(spec))
    circuit = parse_spec({k: v for k, v in spec.items() if k != KEY}, strict=False)
    told = {p.ref: str(p.decouples) for p in circuit.parts if p.decouples}
    parts = [replace(p, decouples=told.get(p.ref) or chips.get(p.ref)) for p in circuit.parts]
    named = name_supply_pins(parts, circuit.nets)       # also a regulator's output, a connector
    named |= infer_decouples(circuit.parts, circuit.nets, None, chips)
    named |= {c: t for c, t in told.items() if "." in t}
    return {c: named[c] for c in chips if c in named}


def paired(spec, extra_lib_symbols: dict | None = None) -> tuple[object, list[str]]:
    """``(the spec with its pairs, warnings)``. The very spec where it declares every capacitor or
    is no JSON object. A spec the rule cannot read keeps no pairs, and the warning says so."""
    if not isinstance(spec, dict) or not _undeclared(spec):
        return spec, []
    bare = {k: v for k, v in spec.items() if k != KEY}
    try:
        return {**bare, KEY: decoupling(bare, extra_lib_symbols)}, []
    except Exception as exc:  # a spec that is wrong is refused by the build, with its own words
        why = f"{type(exc).__name__}: {exc}".partition(" in any of:")[0]
    said = ("decoupling_not_read: which chip the schematic draws the capacitors without "
            f"`decouples` at could not be worked out ({why}), so the board placer went by its "
            "own rule. Write `decouples` on them to choose.")
    return bare, [said]


def pairs_used(circuit, placement: Mapping | None) -> dict[str, dict]:
    """``{"C7": {"decouples": "U3.5", "from": "schematic"}}`` for the capacitors whose spec says
    nothing: the line to write, and who chose it, the ``schematic`` or the board ``placer``.
    ``placement``: the placer's report. ``board_used`` stands beside a pair the placer did not
    follow (a layout recipe has its own, a fixed part stays): what it used, or ``None``."""
    used = (placement or {}).get("decouples_inferred") or {}
    out: dict[str, dict] = {}
    for ref in dict.fromkeys(p.ref for p in circuit.parts if not p.decouples):
        drawn, mine = circuit.decoupling.get(ref), used.get(ref)
        if drawn is None and mine is None:
            continue
        row = {"decouples": drawn or mine, "from": "schematic" if drawn else "placer"}
        if drawn and mine and _chip(drawn) == _chip(mine):
            row["decouples"] = mine
        elif drawn and placement:
            row["board_used"] = mine
        out[ref] = row
    return out


def _chip(target: str) -> str:
    return target.partition(".")[0]
