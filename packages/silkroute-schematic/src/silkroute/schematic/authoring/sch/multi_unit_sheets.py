"""SR-2433 — a multi-unit ref is ONE atom of the sheet plan.

A multi-unit part (SR-229) is one ``PartSpec`` per placed unit, all sharing a ref.
The sub-sheet emitter runs one ``build_sch`` per sheet on that sheet's slice of
the spec, so a ref whose units all sit on one sheet reaches that build whole —
exactly as a flat build would — and the single-sheet alias placement model draws
it. The one shape it cannot draw is a ref whose units are SPREAD across sheets:
every helper that keys by bare ref (``part_sheet``, the PWR_FLAG election, the
dict-spec subsetting) would then disagree with the per-part ``sheet`` filter.

So the hierarchy rule is per ref, not per design:

* every unit of a multi-unit ref must declare the same ``sheet``; a unit that
  declares none inherits its siblings' (:func:`unify_multi_unit_sheets`);
* a ref whose units declare more than one sheet is a conflict
  (:func:`multi_unit_sheet_conflicts`) — the build refuses it by name, with the
  sheets, instead of refusing every hierarchy that contains a quad op-amp;
* the subsystem partitioner and the real-estate planner both move the ref as
  one atom: the units share one ``subsystem`` after unification, so they land
  in one group / one cluster, and the planner's rewrite is keyed by ref already.
"""
from __future__ import annotations

from dataclasses import replace

from silkroute.core.authoring.pcb.spec_model import CircuitSpec, PartSpec


def _units_by_ref(parts: list[PartSpec]) -> dict[str, list[PartSpec]]:
    """``{ref: [unit entries]}`` for the refs that place more than one unit."""
    by_ref: dict[str, list[PartSpec]] = {}
    for p in parts:
        by_ref.setdefault(p.ref, []).append(p)
    return {r: us for r, us in by_ref.items() if len(us) > 1}


def multi_unit_sheet_conflicts(parts: list[PartSpec]) -> dict[str, list[str]]:
    """``{ref: sorted sheets}`` for every multi-unit ref whose units declare more
    than one distinct ``sheet``. A unit with no ``sheet`` is not a conflict — it
    inherits (see :func:`unify_multi_unit_sheets`). ``{}`` when every multi-unit
    ref sits on one sheet, and for every flat or single-unit spec."""
    out: dict[str, list[str]] = {}
    for ref, units in _units_by_ref(parts).items():
        sheets = sorted({u.sheet for u in units if u.sheet is not None})
        if len(sheets) > 1:
            out[ref] = sheets
    return out


def format_sheet_conflicts(conflicts: dict[str, list[str]]) -> str:
    """``"U6 spans ['afe', 'power']; U9 spans [...]"`` — the refusal's subject."""
    return "; ".join(f"{ref} spans {sheets}" for ref, sheets in sorted(conflicts.items()))


def unify_multi_unit_sheets(circuit: CircuitSpec) -> CircuitSpec:
    """Give every unit of a multi-unit ref the ref's one declared ``sheet`` and
    its one ``subsystem``, so the sheet planners see one atom.

    * ``sheet``: a unit that declares none inherits the sheet its siblings
      declare. A ref whose units declare DIFFERENT sheets is left exactly as
      written — that is the conflict :func:`multi_unit_sheet_conflicts` reports
      and the build refuses; silently picking one would move a unit the author
      placed.
    * ``subsystem``: the lowest unit's non-``None`` value, so the partitioner
      (groups by subsystem) and the planner (clusters by subsystem) cannot
      scatter the units across groups.

    Returns the input object itself when there is nothing to change (every
    pre-SR-229 spec, and every per-unit spec that is already uniform), so a flat
    build stays byte-identical.
    """
    groups = _units_by_ref(circuit.parts)
    if not groups:
        return circuit
    target: dict[str, tuple[str | None, str | None]] = {}
    for ref, units in groups.items():
        ordered = sorted(units, key=lambda u: u.unit)
        sheets = {u.sheet for u in ordered if u.sheet is not None}
        sheet = next(iter(sheets)) if len(sheets) == 1 else None
        subsystem = next((u.subsystem for u in ordered if u.subsystem is not None), None)
        target[ref] = (sheet, subsystem)
    changed = False
    new_parts: list[PartSpec] = []
    for p in circuit.parts:
        if p.ref in target:
            sheet, subsystem = target[p.ref]
            fields = {}
            if sheet is not None and p.sheet is None:
                fields["sheet"] = sheet
            if subsystem is not None and p.subsystem is None:
                fields["subsystem"] = subsystem
            if fields:
                changed = True
                new_parts.append(replace(p, **fields))
                continue
        new_parts.append(p)
    if not changed:
        return circuit
    return replace(circuit, parts=new_parts)


__all__ = [
    "format_sheet_conflicts",
    "multi_unit_sheet_conflicts",
    "unify_multi_unit_sheets",
]
