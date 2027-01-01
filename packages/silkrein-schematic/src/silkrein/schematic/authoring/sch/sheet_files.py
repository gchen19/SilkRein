"""A sheet is drawn to ``<name>.kicad_sch`` beside the root schematic ``<project>.kicad_sch``, so
none may have the name of the project (#1335)."""
from __future__ import annotations

from silkrein.core.sch_build_error import SchematicBuildError


def refuse_sheet_named_as_project(part_sheet: dict, project_name: str) -> None:
    """Raise when a sheet of ``part_sheet`` (``{ref: sheet}``) has the file name of the root
    schematic, which would overwrite it. Letter case does not count: on Windows and macOS the
    two names are one file."""
    for name in sorted({s for s in part_sheet.values() if s is not None}):
        if name.lower() != project_name.lower():
            continue
        refs = sorted({r for r, s in part_sheet.items() if s == name})
        msg = (f"sheet {name!r} ({', '.join(refs[:8])}{', …' if len(refs) > 8 else ''}) has the "
               f"name of the project: both would be written to {project_name}.kicad_sch, and the "
               "root schematic would replace the sheet and its parts")
        raise SchematicBuildError(
            "sheet_plan", msg, sheet=name, parts=refs,
            hint="give the sheet (or the subsystem it is named after) another name, or pass "
                 "another project_name")


__all__ = ["refuse_sheet_named_as_project"]
