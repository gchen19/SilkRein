"""MCP tools — board ← schematic sync (SR-2582).

Importing this module REGISTERS its tool on the shared ``mcp`` instance. It is
its own module because ``tools/authoring.py`` is size-ratcheted (SR-1665).
"""
from __future__ import annotations

from silkroute.layout.authoring.pcb import board_schematic_sync
from silkroute.server.mcp_app import mcp


@mcp.tool()
def sync_board_to_schematic(
    pcb_path: str,
    sch_path: str | None = None,
    out_pcb: str | None = None,
    in_place: bool = False,
    verify: bool = True,
) -> dict:
    """Carry a schematic edited OUTSIDE ``build_project`` to its board — KiCad's
    *Update PCB from Schematic* for the edits that need no new geometry.

    ``sch_path`` is the ROOT sheet (default: the same-stem ``.kicad_sch`` beside
    the board). Every pad gets the net name ``kicad-cli``'s netlist of the
    schematic gives its pin, and footprint fields follow the symbol's:

    * ``sync.nets_renamed`` / ``nets_merged`` — a board net whose pads ALL moved
      to one schematic net is renamed (or merged into it) whole; its tracks,
      vias and zones follow.
    * ``sync.pads_renetted`` / ``pads_named`` — anything else changes pad by
      pad and the copper stays where it is: ``drc_delta`` shows the shorts and
      opens to re-route.
    * ``sync.fields_added`` / ``fields_updated`` — missing symbol fields added;
      ``Value``, ``Datasheet``, ``Description`` and mirrored fields rewritten.
    * ``sync.attrs_updated`` (SR-2612): footprint ``dnp`` / BOM / pos-file flags.
    * ``sync.extra_footprints`` / ``footprint_mismatch`` — reported, left alone.

    NEVER writes over the saved board unasked: give ``out_pcb``, or
    ``in_place=True``; with neither it is a dry run (``written: null``) that
    still returns the report and the delta. A board already in sync is written
    byte-identical (``changed: false``).

    ``drc_delta`` (``verify=True``) grades before and after beside the
    schematic with ``--schematic-parity`` and refilled zones: ``by_kind`` for
    ``violations``, ``unconnected_items``, ``schematic_parity`` (counts,
    ``added`` / ``removed``); ``drc_before`` / ``drc_after`` are full reports.
    ``net_names.renamed`` is empty when every pad agrees.

    Refuses (``ok: false``, ``refused``, ``refs``, nothing written):
    ``missing_footprint`` — a schematic part with no footprint on the board
    (placing one is ``build_project``'s job); ``duplicate_reference``;
    ``sheet_mismatch`` — a footprint linked to one sheet whose reference the
    schematic has on another; ``unverifiable`` — the delta could not be
    measured (``verify=False`` syncs without one).
    """
    return board_schematic_sync.sync_board_file(
        pcb_path, sch_path, out_pcb=out_pcb, in_place=in_place, verify=verify)
