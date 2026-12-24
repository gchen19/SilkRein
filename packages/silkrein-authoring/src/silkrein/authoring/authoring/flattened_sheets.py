"""#767 — say so when a spec that names sheets is drawn as ONE flat sheet.

``_plan_sheets`` takes the hierarchy path only when every part sits on a named
sheet. A spec that names a sheet on some parts and leaves ``sheet`` unset
(``null``) on others — the shape ``schematic_to_spec`` writes for a project
with parts on its root sheet — is drawn as one flat sheet and the names are
dropped. That is unchanged here; this module only makes the build say it.
"""
from __future__ import annotations

#: How many refs / sheet names a warning lists before it counts the rest.
_SHOWN = 8


def _listed(names: list[str]) -> str:
    shown = ", ".join(names[:_SHOWN])
    more = len(names) - _SHOWN
    return f"{shown}, … (+{more} more)" if more > 0 else shown


def flattened_sheet_warnings(authored_parts, hierarchical: bool) -> list[str]:
    """One warning when the author's parts name at least one sheet, at least one part
    names none, and the plan came out flat (``hierarchical`` false); else ``[]``.

    ``authored_parts`` are the parts as the spec wrote them, before the sheet planner
    (multi-unit refs already unified, so a unit that inherits its siblings' sheet is
    not counted as unnamed). A spec with no named sheet, and a spec that names one on
    every part, never warn: those are the flat and the hierarchical contract.
    """
    if hierarchical:
        return []
    named: dict[str, int] = {}
    rootless: list[str] = []
    for p in authored_parts:
        if p.sheet is None:
            if p.ref not in rootless:
                rootless.append(p.ref)
        else:
            named[p.sheet] = named.get(p.sheet, 0) + 1
    if not named or not rootless:
        return []
    return [(
        f"sheets flattened (#767): the spec names {len(named)} sheet(s) "
        f"({_listed(sorted(named))}) on {sum(named.values())} part(s), but "
        f"{len(rootless)} part(s) have no 'sheet' ({_listed(rootless)}). A hierarchy is "
        "built only when EVERY part names a sheet, so the schematic was drawn as ONE "
        "flat sheet and the sheet names were ignored. To keep the sheets, set 'sheet' on "
        "those parts too (any name for the parts of the root sheet).")]
