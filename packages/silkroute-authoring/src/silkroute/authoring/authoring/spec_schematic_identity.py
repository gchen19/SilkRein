"""SR-1969 — what the schematic of a spec WILL say about each part, without writing one.

The SR-1797 parity sync (:mod:`.pcb.schematic_parity_sync`) puts two things on the board that
only the schematic knows: each symbol's fields and KiCad's ``unconnected-(…)`` name for a
pin nothing connects. It reads them from the netlist ``kicad-cli`` exports from the emitted
schematic — so a board-only build (``build_project(schematic=False)``, SR-1728), which emits
none, shipped a board without them: 44 footprint fields and 2 pad nets short of the full
build's on ``rp2040_min``, 868 lines on the 89-part ``daq_node``, and 42 schematic-parity
items when that board was paired with the full build's schematic.

Neither is a drawing decision. Both are settled by the first two stages of the schematic
writer — before it places a part — from the spec and the symbol library alone, and this
module runs THE SAME functions in the same order, once per sheet
(:func:`_as_the_writer_sees_it` is ``sch_gd.glue._run_once`` up to its layout plan):

* fields — :func:`.sch.emit.emit_custom_properties` (the text the symbol block gets), with
  the R25 net-intent carrier of :func:`.sch.emit.net_intent_properties`. ``Subsystem`` is
  the spec's own: the writer's grouping used to overwrite ``part.subsystem`` when it folded
  a support-only block into its host, and this module had to build the layout plan just to
  reproduce that (SR-1992 moved the grouping's assignment to ``part.layout_group``);
* no-connect pads — every pad :func:`.sch_gd._util._emitted_pads` draws that no spec net
  names gets a ``(no_connect)`` marker from the writer, and KiCad calls a marked pin
  ``unconnected-(<ref><unit>-<pin name>-Pad<number>)``.

It is a PREDICTION of a file that does not exist, held to the real one by
``tests/test_build_project_1969_board_only_parity.py`` (board-only bytes == full-build
bytes). It is used only when there is no schematic to read: a full build, and a board-only
build into a directory that already holds a schematic, still read KiCad's own netlist —
that is the only source that sees a hand edit the lock preserved.
"""
from __future__ import annotations

import re

from silkroute.core import sexpr
from silkroute.schematic.authoring.sch.package_pin_numbers import is_endpoint_field, remap_endpoints

_PROP = re.compile(r'\(property\s+"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')


_unescape = sexpr.unescape      # KiCad's string reader, the writer's inverse (SR-3585)


def _as_the_writer_sees_it(spec_dict: dict, catalog) -> tuple:
    """``(circuit, parts, intent)`` for ONE sheet's dict spec, by the steps of
    ``sch_gd.glue._run_once`` that precede placement: canonical order, a non-strict parse,
    the SR-1038 multi-unit aliases, the extra units, and the R25 carrier over the placed
    refs. The layout plan is not among them: it writes nothing a field is emitted from
    (SR-1992)."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch.emit import net_intent_properties
    from silkroute.schematic.authoring.sch.multi_unit_instances import _expand_multi_unit_instances
    from silkroute.schematic.authoring.sch_gd._util import _assign_extra_units
    from silkroute.schematic.authoring.sch_gd.spec_canon import canonicalize_spec_order
    spec = canonicalize_spec_order(spec_dict)
    circuit, _alias = _expand_multi_unit_instances(parse_spec(spec, strict=False), catalog)
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)
    return circuit, parts, net_intent_properties(spec.get("nets", []), parts.keys())


def _without_a_dict(circuit, catalog) -> tuple:
    """The same for a ``CircuitSpec`` input (a board-only build accepts one, SR-1729; a full
    build refuses it, so there is no schematic of it to agree with). Put in the writer's
    canonical order first, so it says what the dict it was parsed from says, and on COPIES
    of its parts: the unit expansion below rewrites them."""
    import dataclasses

    from silkroute.authoring.authoring.multi_unit_gate import _single_entry_offenders
    from silkroute.schematic.authoring.sch.emit import net_intent_properties
    from silkroute.schematic.authoring.sch.multi_unit_instances import _expand_multi_unit_instances
    from silkroute.schematic.authoring.sch_gd._util import _assign_extra_units
    from silkroute.schematic.authoring.sch_gd.spec_canon import canonicalize_spec_order
    # SR-1862, as ``expand_single_entry_multi_unit`` does it to a dict: a multi-unit part
    # listed once becomes one entry per unit its nets wire.
    decoupled = {str(p.decouples).split(".", 1)[0] for p in circuit.parts if p.decouples}
    units = {ref: sorted({*ref_units, *(int(p.unit or 1) for p in circuit.parts
                                        if p.ref == ref)})
             for ref, _lib, ref_units, _placed, _collide
             in _single_entry_offenders(circuit, catalog) if ref not in decoupled}
    per_unit = [dataclasses.replace(p, unit=u)
                for p in circuit.parts for u in units.get(p.ref, [p.unit])]
    canon = canonicalize_spec_order({
        "parts": [{"ref": p.ref, "part": p} for p in per_unit],
        "nets": [{"name": n.name, "nodes": [list(nd) for nd in n.nodes], "net": n}
                 for n in circuit.nets]})
    copy = dataclasses.replace(
        circuit, parts=[dataclasses.replace(d["part"]) for d in canon["parts"]],
        nets=[dataclasses.replace(d["net"], nodes=[tuple(nd) for nd in d["nodes"]])
              for d in canon["nets"]])
    copy, _alias = _expand_multi_unit_instances(copy, catalog)
    parts = {p.ref: p for p in copy.parts}
    _assign_extra_units(parts, copy, catalog)
    return copy, parts, net_intent_properties(copy.nets, parts.keys())


def _sheet_runs(circuit, spec_dict, catalog) -> list:
    """One ``(circuit, parts, intent)`` per sheet the writer would emit — the PLANNED
    circuit's sheets (``_plan_sheets``), each given the slice of the dict spec the hierarchy
    emitter gives it. A multi-unit part on a multi-sheet spec is the one shape the writer
    refuses outright (SR-968; board-only builds it with a warning, SR-1889): the only schematic
    of it that can be emitted is the flat one, so that is the one predicted."""
    if not isinstance(spec_dict, dict):
        return [_without_a_dict(circuit, catalog)]
    from silkroute.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet
    sheet_of = {p.ref: p.sheet for p in circuit.parts}
    sheets = set(sheet_of.values())
    if len(sheets) <= 1 or None in sheets:                   # one sheet: the dict as given
        return [_as_the_writer_sees_it(spec_dict, catalog)]
    if len(sheet_of) < len(circuit.parts):                   # multi-unit: the flat form
        flat = [{k: v for k, v in p.items() if k != "sheet"} for p in spec_dict["parts"]]
        return [_as_the_writer_sees_it({**spec_dict, "parts": flat}, catalog)]
    return [_as_the_writer_sees_it(_subset_spec_dict_for_sheet(spec_dict, sheet, sheet_of),
                                   catalog)
            for sheet in sorted(sheets)]


def _unconnected_name(ref: str, unit_letter: str, pin_name: str, number: str) -> str:
    """KiCad's default name for a no-connect pin (``SCH_PIN::GetDefaultNetName``): the unit
    letter rides on the reference only when the pin has a name of its own to disambiguate."""
    from silkroute.layout.authoring.pcb.schematic_parity_sync import _as_kicad_stores
    if pin_name and pin_name not in ("~", number):
        return _as_kicad_stores(f"unconnected-({ref}{unit_letter}-{pin_name}-Pad{number})")
    return _as_kicad_stores(f"unconnected-({ref}-Pad{number})")


def _sheet_renumbering(parts: dict, catalog) -> dict[str, dict[str, str]]:
    """SR-2282 — ``{ref: {pin number → pad}}`` of the parts whose symbol the writer will
    renumber onto its pads (:mod:`.sch.package_pin_numbers`, the same rule)."""
    from silkroute.schematic.authoring.sch.package_pin_numbers import symbol_renumbering
    from silkroute.schematic.authoring.sch_gd._util import _emitted_pads
    out: dict[str, dict[str, str]] = {}
    for alias, part in parts.items():
        try:
            pads = _emitted_pads(part, catalog)
        except Exception:
            continue
        mapping = symbol_renumbering(part, pads)
        if mapping:
            out[alias] = mapping
    return out


def identity_from_spec(circuit, spec_dict: dict | None = None, *,
                       extra_lib_symbols: dict | None = None,
                       stock_library_root=None) -> dict:
    """``{"fields": {ref: {name: value}}, "single_pin_nets": {(ref, pad): net_name},
    "not_derived": [ref, …]}`` — the first two shaped as
    :func:`.pcb.schematic_parity_sync.read_schematic_identity` returns them, predicted from
    the spec. ``not_derived`` lists the refs whose symbol could not be loaded: their fields
    are still known (they come from the spec), their no-connect pads are not (the name is
    built from the symbol's pin name)."""
    from silkroute.layout.authoring.pcb.schematic_parity_sync import _NOT_MIRRORED
    from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog
    from silkroute.schematic.authoring.sch.emit import emit_custom_properties
    from silkroute.schematic.authoring.sch.multi_unit_instances import real_ref_of
    from silkroute.schematic.authoring.sch_gd._util import _emitted_pads, _lib_id

    catalog = SymbolCatalog(stock_library_root=stock_library_root,
                            preloaded=extra_lib_symbols or {})
    fields: dict[str, dict[str, str]] = {}
    single: dict[tuple[str, str], str] = {}
    not_derived: list[str] = []
    for sheet, parts, intent in _sheet_runs(circuit, spec_dict, catalog):
        on_net = {(r, str(pad)) for net in sheet.nets for r, pad in net.nodes}
        renumber = _sheet_renumbering(parts, catalog)        # SR-2282
        for alias, part in parts.items():
            ref = real_ref_of(part, catalog) or part.ref
            text = emit_custom_properties(part, extra=intent.get(alias))
            for m in _PROP.finditer(text):
                name, value = _unescape(m.group(1)), _unescape(m.group(2))
                if renumber and is_endpoint_field(name):
                    value = remap_endpoints(value, renumber)
                # The netlist export carries no field whose value is empty.
                if value and name not in _NOT_MIRRORED:
                    fields.setdefault(ref, {}).setdefault(name, value)
            lib_id = _lib_id(part)
            try:
                pads = _emitted_pads(part, catalog)
                multi = catalog.is_multi_unit(lib_id)
            except Exception:   # a board needs no symbol: say which part, go on
                not_derived.append(ref)
                continue
            primary = int(getattr(part, "unit", 1) or 1)
            numbered = renumber.get(alias, {})
            for pad in pads:
                if (alias, str(pad)) in on_net:
                    continue
                unit = catalog.pin_unit(lib_id, pad) or primary
                letter = chr(ord("A") + unit - 1) if multi else ""
                number = numbered.get(str(pad), str(pad))
                single[(ref, number)] = _unconnected_name(
                    ref, letter, catalog.pin_name(lib_id, pad), number)
    return {"fields": fields, "single_pin_nets": single,
            "not_derived": sorted(set(not_derived))}
