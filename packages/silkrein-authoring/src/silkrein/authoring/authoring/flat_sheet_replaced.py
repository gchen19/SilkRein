"""#1335 — say so when a hierarchy replaces the flat sheet of an earlier build.

The lock of a flat sheet keeps its part positions for the next flat build. When the same project
is drawn on sheets, each sheet is laid out anew and what somebody moved by hand on the flat one
is lost. That stays; this makes the build say it, once: afterwards the file is the root page.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.schematic.authoring.sch.rule_bridge import by_hand, read_mark

_SHOWN = 8


def replaced_flat_sheet_warnings(sch_path: Path | str) -> list[str]:
    """One warning when ``sch_path``, about to become the root page of a hierarchy, is a flat
    sheet with parts placed by hand, or one whose lock cannot tell; else ``[]``. Call it before
    the schematic is written."""
    name, flat = Path(sch_path).name, by_hand(sch_path)
    redrawn = (f"{name}: the schematic was one flat sheet and is now drawn on several sheets, each "
               "laid out anew. ")
    keep = ("To keep them, build with auto_split=False and no 'sheet' on any part, or in another "
            "directory")
    if flat.poses:
        refs = list(flat.poses)
        more = f" and {len(refs) - _SHOWN} more" if len(refs) > _SHOWN else ""
        return [(f"{redrawn}The positions of {len(refs)} part(s) placed by hand are lost: "
                 f"{', '.join(refs[:_SHOWN])}{more}. {keep}.")]
    if flat.others and read_mark(sch_path) is None:
        return [(f"{redrawn}Its lock does not say which parts were placed by hand; any such "
                 f"positions are lost. {keep}.")]
    return []


__all__ = ["replaced_flat_sheet_warnings"]
