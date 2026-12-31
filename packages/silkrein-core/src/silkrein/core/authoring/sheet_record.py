"""Whether the sheets of a schematic are still as a tool left them (#1162).

Two tools note the SHA-256 of what they wrote beside it: ``compose_sheets`` in
``<project>.kicad_mcp.sheets.json``, and the search engine in ``<sheet>.kicad_mcp.reuse.json``.
A sheet with neither, the root of a searched hierarchy or a rule-drawn one for instance, is not
known, and that is not a yes.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from .board_record import sha256

COMPOSED = ".kicad_mcp.sheets.json"      # beside the project, after its name
SEARCHED = ".kicad_mcp.reuse.json"       # beside each sheet, after its name


def _table(path: Path, key: str) -> dict:
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get(key)
    except (OSError, ValueError, AttributeError):
        return {}
    return rows if isinstance(rows, dict) else {}


def left_by_tools(root: Path, sheets: Iterable[Path]) -> bool:
    """True when every one of ``sheets``, the files of the schematic ``root``, has the hash that
    the tool which drew it noted. One changed since, by hand or by a tool that edits a drawn
    sheet, makes it False: what it says now is not in the spec."""
    composed = _table(root.with_name(root.stem + COMPOSED), "files")

    def known(sheet: Path) -> bool:
        if not sheet.is_file():
            return False
        noted = {composed.get(sheet.name) if sheet.parent == root.parent else None,
                 _table(sheet.with_name(sheet.stem + SEARCHED), "file").get("sha256")}
        return sha256(sheet) in noted

    return all(map(known, sheets))
