"""#767 — a spec that names sheets on some parts and none on others builds as a hierarchy.

``schematic_to_spec`` writes that shape for a project with parts on its root page
(``sheet: null``). A hierarchy's root page here holds sheet boxes only, so the parts with
no sheet go on ONE generated sub-sheet (:func:`seat_root_parts`), and the build says so
(:func:`mixed_sheet_warnings`). The plan is the one the same spec gets with that name
written on the parts by hand.

One mixed spec stays flat, as every mixed spec did before: one that also spreads the units
of a part over two named sheets, which no hierarchy can draw (SR-2433). With every part
named such a spec is refused; a mixed one always built, so it still does, with the reason.
"""
from __future__ import annotations

from dataclasses import replace

from silkrein.schematic.authoring.sch.multi_unit_sheets import (
    format_sheet_conflicts,
    multi_unit_sheet_conflicts,
)

#: The generated sheet, and what it is called when a sheet or the project has that name.
ROOT_SHEET = "root"
_FALLBACK = "root_sheet"
#: How many refs / sheet names a warning lists before it counts the rest.
_SHOWN = 8


def _listed(names: list[str]) -> str:
    shown = ", ".join(names[:_SHOWN])
    more = len(names) - _SHOWN
    return f"{shown}, … (+{more} more)" if more > 0 else shown


def _named_and_rootless(parts) -> tuple[list[str], list[str]]:
    """``(sheets the parts name, refs with no sheet)``, each once and in spec order. A
    unit with no sheet stands with its siblings, so its ref counts as named."""
    homed = {p.ref for p in parts if p.sheet is not None}
    return (list(dict.fromkeys(p.sheet for p in parts if p.sheet is not None)),
            list(dict.fromkeys(p.ref for p in parts if p.ref not in homed)))


def generated_root_sheet(parts, project_name: str | None = None) -> str | None:
    """The name of the sub-sheet the parts with no sheet go on; ``None`` when the spec is
    not mixed, or cannot be a hierarchy (module docstring). Each sheet is a file beside
    the project's own root schematic, so the name differs from all of them, letter case
    apart."""
    named, rootless = _named_and_rootless(parts)
    if not named or not rootless or multi_unit_sheet_conflicts(parts):
        return None
    taken = {name.lower() for name in (*named, project_name or "")}
    name, n = ROOT_SHEET, 1
    while name in taken:
        name = _FALLBACK if n == 1 else f"{_FALLBACK}_{n}"
        n += 1
    return name


def seat_root_parts(circuit, project_name: str | None = None):
    """``circuit`` with its parts that name no sheet on the generated one; the same object
    when there is none to generate. They are marked ``sheet_generated``: the name is no
    block the author declared, so the board placer does not group by it (#1335). The units
    of a part are unified first (``unify_multi_unit_sheets``), so none is torn from its
    siblings."""
    name = generated_root_sheet(circuit.parts, project_name)
    if name is None:
        return circuit
    return replace(circuit, parts=[
        replace(p, sheet=name, sheet_generated=True) if p.sheet is None else p
        for p in circuit.parts])


def mixed_sheet_warnings(parts, project_name: str | None = None) -> list[str]:
    """One warning for a mixed spec (``parts`` as the spec wrote them): the generated
    sheet, or ``sheets flattened`` and the reason; ``[]`` for any other spec."""
    named, rootless = _named_and_rootless(parts)
    if not named or not rootless:
        return []
    who = (f"{len(rootless)} part(s) have no 'sheet' ({_listed(rootless)}) while others "
           f"name {len(named)} sheet(s) ({_listed(sorted(named))})")
    name = generated_root_sheet(parts, project_name)
    if name is None:
        spread = format_sheet_conflicts(multi_unit_sheet_conflicts(parts))
        return [(f"sheets flattened: {who}, and the units of a part are on different "
                 f"sheets: {spread}. No hierarchy can draw that, so the sheet names are "
                 "ignored: the schematic is ONE flat sheet, or pages the planner cuts "
                 "when it is too large for one. Give every unit of a part the same "
                 "'sheet' to keep the sheets.")]
    return [(f"sheets: {who}, so they are drawn on a generated sub-sheet {name!r}. Set "
             "'sheet' on those parts to choose its name, or to put them on other sheets.")]
