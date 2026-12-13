"""MCP tools — schematic diff (SR-2581).

Importing this module REGISTERS its tool on the shared ``mcp`` instance. It is
its own module because ``tools/authoring.py`` is size-ratcheted (SR-1665).
"""
from __future__ import annotations

from silkroute.authoring.authoring import sch_diff
from silkroute.server.mcp_app import mcp


@mcp.tool()
def diff_schematics(sch_a: str, sch_b: str, nets: bool = True) -> dict:
    """Diff two ``.kicad_sch`` files (``sch_a`` = before, ``sch_b`` = after),
    keeping ELECTRICAL changes apart from position-only ones. Read-only.

    Give the ROOT sheet of each side: the hierarchy is walked and every sheet
    instance compared under its name path (``sheets.compared``); a sub-sheet
    file that is not on disk refuses the diff by name (``ok: false``).

    Result halves:

    * ``parts`` — ``added`` / ``removed`` / ``changed`` (value, footprint,
      lib_id, ``field:<name>``, dnp / in_bom / on_board, sheet), matched by
      reference + unit; ``reannotated`` (same symbol, new reference);
      ``lib_symbols_changed``.
    * ``nets`` — ``renamed`` / ``merged`` / ``split`` / ``changed`` (pins
      gained or lost) / ``added`` / ``removed``, from ``kicad-cli`` netlists
      of both sides, not from wire geometry. ``checked: false`` + ``reason``
      when kicad-cli gave no netlist (or ``nets=False``).
    * ``position_only`` — ``symbols`` moved / rotated / mirrored, ``labels``
      (and power glyphs) moved, ``fields`` moved, ``sheets`` moved, and
      ``wiring``: per-sheet counts of wires / junctions / graphics redrawn.
    * ``labels`` — labels and power glyphs added / removed / renamed; their
      electrical effect, if any, is what ``nets`` reports.

    ``electrical_change`` is true when ``parts``, ``sheets`` or ``nets`` has
    any entry, false for a pure re-layout, and ``None`` when nothing differs
    but the nets were not checked. ``identical`` means nothing differs at all.
    """
    return sch_diff.diff_schematics(sch_a, sch_b, nets=nets)
