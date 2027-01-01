"""Multi-unit symbol instance support (SR-229).

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 146-240 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

import dataclasses
import re

from silkrein.core.authoring.pcb.spec_model import CircuitSpec
from silkrein.core.supply_pins import is_ground, name_supply_pins, nets_by_part
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for

# --- multi-unit instance support (SR-229) ---

#: The placement-alias shape ``_expand_multi_unit_instances`` mints. Anchored
#: so ``real_ref_of`` can recover the shared Reference statelessly (SR-1038).
_ALIAS_RE = re.compile(r"^(.+)#u(\d+)$")


def real_ref_of(part, catalog) -> str | None:
    """The real shared Reference behind a SR-229 placement alias, else ``None``.

    Stateless inverse of the ``<ref>#u<unit>`` aliasing so a pipeline that
    threads parts through many stages (sch_gd, SR-1038) doesn't have to carry
    the ``alias → real`` map to its serializer. Guarded three ways so a user
    ref that merely LOOKS alias-shaped can't be mangled: the suffix must
    match the part's own declared ``unit``, and the symbol must actually be
    multi-unit. (``_expand_multi_unit_instances`` additionally refuses specs
    where a minted alias collides with an existing ref.)
    """
    m = _ALIAS_RE.match(part.ref)
    if not m:
        return None
    if int(m.group(2)) != int(getattr(part, "unit", 1) or 1):
        return None
    lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
    try:
        if not catalog.is_multi_unit(lib_id):
            return None
    except Exception:
        return None
    return m.group(1)


def _instance_pin_numbers(catalog, lib_id: str, part) -> list[str]:
    """Pads KiCad renders for THIS placed instance.

    Multi-unit symbols (SR-229) draw only the placed unit's pins (plus the
    unit-0 commons); enumerating the whole symbol against one instance
    would evaluate sibling units' pins at phantom world positions — all
    units share the lib-local origin, so a sibling pin lands ON/around the
    placed body (the LIMITATIONS.md ``no_connect_connected`` trap) and
    poisons NC markers / pin indexes / obstacle maps. Single-unit symbols
    return the exact legacy whole-symbol call (byte-identical output).
    """
    if catalog.is_multi_unit(lib_id):
        return catalog.pin_numbers(lib_id, int(getattr(part, "unit", 1) or 1))
    return catalog.pin_numbers(lib_id)


def _units_decoupled(circuit: CircuitSpec, chips, catalog, owner) -> dict[str, str]:
    """``{capacitor: "U1#u3.8"}``: each ``decouples`` at a part of ``chips`` (placed per unit),
    pointed at the unit that is meant (#1255). ``owner(ref, pad)`` is the alias that has the pad.

    That is the unit of the pin named. Where no pin is named it is the unit of the supply pin
    the board takes (:mod:`silkrein.core.supply_pins`), and so it is for a pin the capacitor
    shares no rail with, though the board goes to the pin named even then.
    The text after the ref stays, so a pin is still looked for on the sheet as the author wrote
    it, and the sheet chooses among the unit's pins where none is named, as it does for a
    single-unit part. A capacitor that shares only ground with its chip is left out."""
    said = {p.ref: str(p.decouples).partition(".") for p in circuit.parts if p.decouples}
    said = {cap: to for cap, to in said.items() if to[0] in chips and to[0] != cap}
    if not said:
        return {}
    on = nets_by_part(circuit.nets)

    def shares(cap: str, chip: str, pin: str) -> bool:
        net = on.get(chip, {}).get(pin)
        return net is not None and not is_ground(net) and net in on.get(cap, {}).values()

    def pin_info(symbol: str, pad: str) -> tuple[str, str]:
        try:
            return catalog.pin_type(symbol, pad), catalog.pin_name(symbol, pad)
        except (LookupError, ValueError, OSError):
            return "", ""

    bare = {cap for cap, (chip, _dot, pin) in said.items() if not shares(cap, chip, pin)}
    parts = [dataclasses.replace(p, decouples=said[p.ref][0]) if p.ref in bare else p
             for p in circuit.parts]
    named = name_supply_pins(parts, circuit.nets, pin_info)
    pins = {cap: named[cap].partition(".")[2] if cap in bare else said[cap][2]
            for cap in said if cap not in bare or cap in named}
    return {cap: owner(said[cap][0], pin) + said[cap][1] + said[cap][2]
            for cap, pin in pins.items()}


def _aimed(part, at: dict[str, str]):
    """``part`` with its ``decouples`` at the unit in ``at``. The sheet's hidden
    ``MCP_Decouples`` field keeps the target of the spec: a unit's alias is no reference."""
    if part.ref not in at:
        return part
    return dataclasses.replace(
        part, decouples=at[part.ref],
        properties={"MCP_Decouples": part.decouples, **part.properties})


def _expand_multi_unit_instances(
    circuit: CircuitSpec, catalog,
) -> tuple[CircuitSpec, dict[str, str]]:
    """Rewrite multi-unit sibling entries to unique placement ALIASES (SR-229).

    The legacy pipeline keys placement / label / wire / NC / lock state by
    ``ref``; a multi-unit part (one spec entry per placed unit, one shared
    ref) would collapse into a single dict slot. Give each instance the
    alias ref ``<ref>#u<unit>`` and re-point every net node at the alias of
    the unit that OWNS the pin (``catalog.pin_unit``; unit-0 common pins go
    to the lowest placed unit). A ``decouples`` at such a part is pointed at the
    unit too (:func:`_units_decoupled`). Everything downstream then treats the
    instances as ordinary distinct parts; the returned ``alias → real ref``
    map is inverted at symbol-emission time so the file carries the real
    shared Reference (KiCad ties units into one component by matching it).

    Specs without multi-unit groups return unchanged with an empty map —
    the byte-identical path for every pre-SR-229 spec. Consequences of the
    alias model (documented in LIMITATIONS.md): the sidecar lock keys
    multi-unit instances by alias, and human edits to their positions are
    kept stable via the lock but cannot be re-detected from the sheet
    (every instance carries the same Reference).
    """
    groups: dict[str, list] = {}
    for p in circuit.parts:
        groups.setdefault(p.ref, []).append(p)
    mu = {r: ps for r, ps in groups.items() if len(ps) > 1}
    if not mu:
        return circuit, {}

    alias_of: dict[tuple[str, int], str] = {}
    alias_to_real: dict[str, str] = {}
    for ref, ps in mu.items():
        for p in ps:
            alias = f"{ref}#u{int(p.unit)}"
            if alias in groups:
                raise ValueError(
                    f"multi-unit placement alias {alias!r} collides with an "
                    "existing part ref — rename that part")
            alias_of[(ref, int(p.unit))] = alias
            alias_to_real[alias] = ref

    lowest_unit = {ref: min(int(p.unit) for p in ps) for ref, ps in mu.items()}
    placed_units = {ref: {int(p.unit) for p in ps} for ref, ps in mu.items()}
    lib_of = {
        ref: (ps[0].symbol or default_symbol_for(ref, ps[0].footprint))
        for ref, ps in mu.items()
    }

    def _owner(ref: str, pad: str) -> str:
        u = catalog.pin_unit(lib_of[ref], pad)
        if u == 0:
            u = lowest_unit[ref]
        if u not in placed_units[ref]:
            raise ValueError(
                f"net node ({ref!r}, {pad!r}): pin belongs to unit {u} of "
                f"{lib_of[ref]!r} but the spec only places units "
                f"{sorted(placed_units[ref])} — add a spec entry for that unit")
        return alias_of[(ref, u)]

    at = _units_decoupled(circuit, mu, catalog, _owner)                     # #1255
    new_parts = [
        dataclasses.replace(p, ref=alias_of[(p.ref, int(p.unit))])
        if p.ref in mu else p
        for p in (_aimed(p, at) for p in circuit.parts)
    ]

    new_nets = [
        dataclasses.replace(n, nodes=[
            (_owner(r, pad), pad) if r in mu else (r, pad)
            for (r, pad) in n.nodes
        ])
        for n in circuit.nets
    ]
    return (
        dataclasses.replace(circuit, parts=new_parts, nets=new_nets),
        alias_to_real,
    )


def bond_common_pin_renderings(circuit: CircuitSpec, catalog,
                               alias_to_real: dict[str, str]) -> CircuitSpec:
    """Give every placed unit its own node on each unit-0 COMMON pin (SR-1042).

    ``_expand_multi_unit_instances`` binds a unit-0 common pin (the VCC/GND
    pins a quad buffer declares outside any gate unit) to the LOWEST placed
    unit's alias, so exactly one instance gets a wire/label. But KiCad *draws*
    a unit-0 pin on EVERY placed unit, and each unlabelled rendering becomes
    its own ``unconnected-(U2D-VCC-Pad14)`` net — 6 ``different_unit_net`` ERC
    errors on the pic_programmer demo, on BOTH engines (they share the
    expansion). Fanning the node out to every alias puts a label / power glyph
    on each rendering, which is what the hand-drawn original does.

    **Call this AFTER placement, before wiring/label emission.** The fan-out is
    a RENDERING fact, not a connectivity one: a unit-0 pin is one physical pin
    drawn N times, so feeding the extra nodes to the placer would tell the
    spring model that VCC pulls on all four gate bodies. Measured on
    pic_programmer/legacy: fanning out before ``_place_parts`` re-arranged the
    sheet and fused CLOCK-RB6 + Net-(R13-Pad1) into VCC (34/34 → 31/34
    partitions, 1 extra); fanning out after it holds 34/34 with 0 extra and
    takes ERC 8 → 2.

    The netlist is unchanged by the fan-out — KiCad merges the renderings back
    into the single component pin — so pin-set partitions over ``(real_ref,
    pad)`` are identical. Empty ``alias_to_real`` (every pre-SR-229 spec) returns
    the circuit object UNCHANGED.
    """
    if not alias_to_real:
        return circuit

    part_of = {p.ref: p for p in circuit.parts}
    # real ref → its placement aliases, ordered by unit (deterministic emission)
    by_real: dict[str, list[str]] = {}
    for alias, real in alias_to_real.items():
        if alias in part_of:
            by_real.setdefault(real, []).append(alias)
    for aliases in by_real.values():
        aliases.sort(key=lambda a: int(getattr(part_of[a], "unit", 1) or 1))

    def _is_common(alias: str, pad: str) -> bool:
        part = part_of.get(alias)
        if part is None:
            return False
        real = alias_to_real[alias]
        lib_id = part.symbol or default_symbol_for(real, part.footprint)
        try:
            return catalog.pin_unit(lib_id, pad) == 0
        except Exception:
            return False

    changed = False
    new_nets = []
    for net in circuit.nets:
        nodes: list[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for (r, pad) in net.nodes:
            if r in alias_to_real and _is_common(r, pad):
                for alias in by_real.get(alias_to_real[r], (r,)):
                    if (alias, pad) not in seen:
                        seen.add((alias, pad))
                        nodes.append((alias, pad))
                        changed = changed or alias != r
            else:
                nodes.append((r, pad))
        new_nets.append(dataclasses.replace(net, nodes=nodes))
    if not changed:
        return circuit
    return dataclasses.replace(circuit, nets=new_nets)
