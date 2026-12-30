"""MCP tools — a project's schematic as titled blocks on several sheets (#719).

Importing this module REGISTERS its tools on the shared ``mcp`` instance. The work is
``silkrein.authoring.sheets``; how an agent uses the two is the ``hierarchical-schematic`` skill.
"""
from __future__ import annotations

from silkrein.authoring import sheets as block_sheets
from silkrein.server.mcp_app import mcp


@mcp.tool()
def check_sheets(spec_path: str) -> dict:
    """Check whether a circuit's division into sheets and titled blocks draws well. Call it before
    ``compose_sheets``, until ``errors`` is empty. Takes seconds and writes nothing.

    ``spec_path``: a JSON file with the spec of ``build_project``. In it, ``parts[].sheet`` puts a
    part on a sheet, ``sheets`` (``name``, ``title``) orders the sheets, and ``clusters`` makes the
    blocks: ``{"name": "usb", "title": "USB-C input", "parts": ["J1", "D1", "R1"]}``. A chip is one
    part (``U1``, never ``U1B``): its units stand in one block. If those of a big chip get a frame
    each, ``"sections": {"U1B": "Port B"}`` in its cluster titles them. Blocks of 5 to 15 parts and
    up to 30 joined pins, one function each, read best. A sheet without clusters is divided by a
    rule, which knows no titles.

    * ``errors`` — must be corrected: a part on no sheet or in no block, a title used twice.
    * ``warnings`` — ``big_block``, ``no_title``, ``unnamed_net``, ``split_block`` (chips that only
      named signals join get a block each), ``notes_not_drawn`` (it draws no ``annotations``), and
      ``open_net``: a signal that ends at one pin is often a part or pin the spec forgot.
    * ``sheets[].blocks[]`` — ``parts``, ``joined_pins``, ``nets_out`` (nets that go on elsewhere).
    * ``moves`` — parts the tool will draw in another block than asked, each with its reason: a
      crystal at its chip, a protection part at its plug.
    """
    return block_sheets.check_sheets(spec_path)


@mcp.tool()
def compose_sheets(
    spec_path: str,
    out_dir: str,
    project_name: str,
    sheets: list[str] | None = None,
    effort: str = "full",
) -> dict:
    """Draw a circuit of many parts as a KiCad hierarchy: titled blocks on sheets, and a top page
    that joins them. You say what stands together (see ``check_sheets``); the tool sets every
    position, wire, name and page size. ``build_project`` is for one small sheet and for the board.

    ``effort="preview"`` is quick, for looking at a division; ``"full"`` (default) takes about a
    minute per 100 parts. ``sheets`` draws only those named; the others that the project has stay,
    and only their changed blocks are drawn. Unchanged blocks are kept from the last call, so
    correcting one is cheap.

    * ``ok`` — every part is drawn and ``netlist`` (KiCad's own) equals the spec's nets.
    * ``erc`` — ``error_list``, ``warning_list`` and the counts of both.
    * ``sheets[]`` — ``png`` of each page, and its ``blocks``: ``result`` (``drawn``,
      ``declined`` with ``why``), ``flaws`` (crossings, detours), ``texts`` that touch something,
      ``symbols_replaced`` (drawn with another symbol than the spec's; read each), ``rules_missed``,
      ``titles_not_drawn`` (of ``sections``: no such unit, or no frame was worth it),
      ``reused`` (kept, or a copy of an equal block).
      Look at every page once. ``part_of``: a sheet too full for one page became several.
    * ``parts_not_drawn`` — of declined blocks; their frame on the page says NOT DRAWN. Divide
      such a block and call again.
    * ``spec_as_drawn`` — the spec with the sheets and blocks that were drawn, and names for nets
      that had none. ``names_on_pages``: names written otherwise, without the path of a sheet or
      ``/``.
    * ``warnings`` — as in ``check_sheets``; ``backed_up`` names the copies of files
      it replaced: changed by hand, or the new nets are wrong or were not compared.

    The board: ``build_project(<spec_as_drawn>, out_dir, project_name, schematic=False)``, then
    ``compose_sheets`` again (seconds; it adds the sheets to the project file), then
    ``sync_board_to_schematic(pcb, in_place=True)`` for the net names.
    """
    return block_sheets.compose_sheets(
        spec_path, out_dir, project_name, sheets=sheets, effort=effort)
