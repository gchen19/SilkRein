"""#548 — a spec's library footprints against the fab's drill minimum, before a build.

The rule itself is :mod:`silkrein.core.authoring.pad_hole_rule`; this reads the
``.kicad_mod`` files a spec names, which core may not look up.
"""
from __future__ import annotations

from dataclasses import replace

from silkrein.core.authoring.pad_hole_rule import board_floors, pad_hole_conflicts, read_pad_holes

from .library_footprint import is_library_footprint_id, resolve_library_footprint_path


def spec_pad_hole_warnings(parts, board) -> list[dict]:
    """``validate_against_fab`` warnings for the ``Lib:Footprint`` ids in
    ``parts`` whose pad holes ``board``'s fab does not drill. An id that does
    not resolve, or is no library id, is left to the build, which reads the
    board it wrote."""
    below = board_floors(board)[1]
    refs: dict[str, list[str]] = {}
    for p in parts or []:
        if isinstance(p, dict) and is_library_footprint_id(p.get("footprint")):
            refs.setdefault(p["footprint"], []).append(str(p.get("ref") or ""))
    holes = []
    for fp_id, names in refs.items():
        path, _tried = resolve_library_footprint_path(fp_id)
        if path is None:
            continue
        found = read_pad_holes(path.read_text(errors="replace"), below_mm=below)
        holes += [replace(h, ref=ref, footprint=fp_id) for ref in names for h in found]
    return pad_hole_conflicts(holes, board)
