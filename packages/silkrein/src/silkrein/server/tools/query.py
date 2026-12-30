"""MCP tools — query.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkrein.server.mcp_app import (
    _describe_circuit,
    mcp,
    queries,
)


@mcp.tool()
def find_footprints(
    value: Optional[str] = None,
    ref_prefix: Optional[str] = None,
    layer: Optional[str] = None,
    in_rect_mm: Optional[list] = None,
    on_net: Optional[str] = None,
    fixed: Optional[bool] = None,
    constraints_path: Optional[str] = None,
    pcb_path: Optional[str] = None,
) -> dict:
    """Filter a board's footprints by value, ref prefix, layer, bbox, net, or fixed status.

    Pass ``pcb_path`` to read a ``.kicad_pcb`` file (no KiCad needed); without it the
    board open in KiCad is read. ``source`` says which: ``file`` | ``live``.

    All filters are optional and AND-combined. Returns
    ``{ok, source, count, footprints}`` with bbox_mm attached to each footprint.

    ``fixed`` + ``constraints_path`` select refs by placement-constraint
    membership. Useful for "show me all fixed connectors" or
    "which refs are free to move?"
    """
    return queries.find_footprints(
        value=value, ref_prefix=ref_prefix, layer=layer,
        in_rect_mm=in_rect_mm, on_net=on_net,
        fixed=fixed, constraints_path=constraints_path, pcb_path=pcb_path,
    )


@mcp.tool()
def describe_net(net_name: str, pcb_path: Optional[str] = None) -> dict:
    """Return every pad / track / via / zone on the named net, with its track length and widths.

    Pass ``pcb_path`` to read a ``.kicad_pcb`` file (no KiCad needed); without it the
    board open in KiCad is read. ``source`` says which: ``file`` | ``live``.

    ``counts`` has the pads, tracks, vias and zones; ``metrics`` the length of all its
    tracks (``track_length_mm``, and by layer) and the narrowest and widest one. The length is
    the copper drawn, stubs included and vias not.

    ``copper_pieces.count`` is how many separate pieces the net's copper is in: 1 is a net
    with nothing missing, by KiCad's own rule. ``pieces`` lists the pads on each (the first
    12, with ``pad_count``). ``count`` is null when it cannot be told, and ``not_decided``
    says why: a zone with no fill or a stale one, another net's copper touching this one.
    ``fills_alone`` counts pour islands joined to nothing, which are in no count. For every
    open net at once, by KiCad's DRC: ``list_unrouted_nets``.

    Pads are resolved back to their parent footprint references. ``tracks``
    lists segments and arcs (``kind``; an arc has ``mid_mm``); any other item
    type is counted by name in ``other``.
    """
    return queries.describe_net(net_name, pcb_path=pcb_path)


@mcp.tool()
def describe_region(x_mm: float, y_mm: float, w_mm: float, h_mm: float,
                    pcb_path: Optional[str] = None) -> dict:
    """Return the footprints / tracks / vias / zones that reach into the rect.

    Pass ``pcb_path`` to read a ``.kicad_pcb`` file (no KiCad needed); without it the
    board open in KiCad is read. ``source`` says which: ``file`` | ``live``.

    Copper counts at its full width, so a track passing straight through is
    listed. Each track, arc and via says ``relation``: ``inside`` | ``crosses``.
    A zone's ``filled_layers_in_region`` names the layers with copper there.
    """
    return queries.describe_region(x_mm, y_mm, w_mm, h_mm, pcb_path=pcb_path)


@mcp.tool()
def board_summary(run_drc: bool = True, pcb_path: Optional[str] = None) -> dict:
    """Summarize a board's dimensions, stackup, counts, and DRC.

    Pass ``pcb_path`` to read a ``.kicad_pcb`` file; without it the board open in KiCad is
    read. ``source`` says which: ``file`` | ``live``. A file needs KiCad for the DRC only,
    which runs on a copy; ``drc_summary.checked`` is false, with the reason, where it could
    not run.

    A stackup row's ``thickness`` is in nm.
    Set ``run_drc=False`` for a counts-only view without the ~1s DRC cost.
    """
    return queries.board_summary(run_drc=run_drc, pcb_path=pcb_path)


# --- Phase 4a authoring: JSON circuit spec → .kicad_pcb ---


@mcp.tool()
def describe_circuit(spec: dict) -> dict:
    """Validate a circuit spec and report its parts, nets and coverage warnings.

    ``spec`` schema:
      ``{"parts": [{"ref", "value", "footprint", "at_mm"?: [x, y],
      "rotation_deg"?, "pcb_at_mm"?: [x, y], "pcb_rotation_deg"?, "layer"?}, ...],
      "nets": [{"name", "nodes": [[ref, pad], ...]}, ...]}``

    **Where parts go.** ``at_mm`` / ``rotation_deg`` seed the place on a searched sheet; changing
    one can redraw the schematic, the slow part of a build. ``pcb_at_mm`` / ``pcb_rotation_deg``
    place the footprint and never change the schematic; where absent, the board uses ``at_mm`` /
    ``rotation_deg``. ``sch_at_mm`` / ``sch_rotation_deg`` pose only the symbol: pins the sheet
    holds exactly (``schematic_pins``), or the build refuses. ``{"ref": "U1", ...,
    "pcb_rotation_deg": 90}`` turns U1's footprint and leaves the sheet as it was.
    ``place_board=True`` holds a part at its ``pcb_at_mm`` / ``pcb_rotation_deg`` and places the
    others round it; a layout recipe or ``<name>.constraints.json`` entry wins, and a pose not kept
    is in the warnings. ``place_board=False`` emits the positions as given. Unset, a part with its
    own position stays there. Parts stacked on one point go to the placer.

    Passive footprints: ``"01005"``, ``"0201"``, ``"0402"``, ``"0603"``, ``"0805"``, ``"1206"``
    (``list_passive_packages`` has pads and areas).

    Returns ``floating_pads`` (on no net) and ``conflicting_pads`` (on more than one).
    ``check_spec`` checks far more before a build.
    """
    return _describe_circuit(spec)




@mcp.tool()
def check_spec(spec: dict) -> dict:
    """Check a circuit spec BEFORE building it: read-only, no KiCad, no files, seconds.

    Same ``spec`` as ``build_project``, judged by the build's own decisions:

    * ``findings`` — ``{rule, severity (error|warning|info), refs, nets, sheet,
      message}``; every message says what to change. Rules: ``structure.*`` (parse
      refusal, bad keys, pad on two nets, one-node nets, a supply pin in no net, a
      node with no pad, a part with both pins on one net), ``netplan.*`` (a rail
      nothing feeds, one rail under two spellings, port directions, a ``local`` net
      over several sheets, power-like name with no power symbol), ``parts.*``
      (unknown symbol, unreadable value, LED or flyback diode backwards, LED resistor
      missing or wrong, SDA on SCL, D+ on D-, wrong pinout, an IC drawn as a strip),
      ``sheets.*`` (parts with no sheet, small or overfull sheets, a subsystem cut
      across sheets), ``poses.*`` (no ``at_mm``, stacked or overlapping parts,
      ``rotation_deg`` without ``pcb_rotation_deg``), ``motif.*``, ``schematic.*``
      (a build refusal forecast, with its ``code``: a bad ``sch_at_mm``, a motif).
    * ``pins_not_in_spec`` — ``{ref: [pin]}``: drawn as no-connect though the spec
      never says so. Read it. A pin left open on purpose goes in the part's
      ``no_connect: {pin: reason}``.
    * ``sheets`` — per sheet: parts, nets, cross-sheet nets, subsystems.
    * ``sheet_layout`` — ``drawn_by`` ``rule`` or ``search``. The next two hold for ``search``.
    * ``net_plan`` — per net: ``kind`` (power | global | hierarchical | local),
      ``sheets``, port ``direction`` per sheet and its source, ``label``.
    * ``motif_forecast`` — per sheet: Layer-2 motifs that would anchor (``matches``),
      ``unclaimed_refs``, ``not_forecast`` with why, ``lever_gated`` (opt-in levers).
    * ``wiring`` — LEDs, load diodes, bus pins seen, ``not_assessed``.

    ``ok`` is false when any finding is an error. Fix errors before ``build_project``,
    which runs this check too (``spec_check`` in its result). It refuses what it cannot
    build and a supply pin in no net; a rail nothing feeds is only a warning there.
    """
    from silkrein.authoring.authoring.spec_check import check_spec as _check_spec
    return _check_spec(spec)


@mcp.tool()
def plan_spec(spec: dict, seed_poses: bool = False, infer_clusters: bool = False) -> dict:
    """Plan a circuit spec BEFORE building it: no KiCad, no files, about a second.

    Fills ONLY fields the spec leaves empty, each with the answer the build itself
    reaches, so the plan becomes readable and editable; never overwrites a value.
    Returns ``{spec, report}``: run ``check_spec`` on ``spec``, then ``build_project``.

    * ``sheets`` — the build's sheet plan: planned pages as part ``sheet`` plus a
      ``sheets`` block (``split: never``) when no part names a sheet; else just the
      block for the authored sheets, in root page order.
    * ``clusters`` — one per authored ``subsystem``; ``infer_clusters=True`` also
      writes the inferred (Louvain) grouping on a multi-sheet plan. ``motif`` /
      ``anchor`` only where the motif forecast says the declaration is ``matched``.
    * nets — ``net_style: global`` on unstyled cross-sheet nets; per-sheet
      ``direction`` on hierarchical nets whose pin types name the driver.
    * ``seed_poses=True`` — a coarse ``at_mm`` / ``rotation_deg`` per unposed part
      (blocks in flow order, anchor first, passives by the pin they attach to).
      sch_gd reads the positions only on a sheet of ONE block; and ``at_mm`` is the
      board position of a part with no ``pcb_at_mm``, so seed poses change the board
      (``report.warnings``).

    ``report`` has ``sheets`` / ``clusters`` / ``nets`` / ``poses`` sections of
    ``filled`` / ``kept`` / ``skipped`` rows ``{field, value, reason}``.
    """
    from silkrein.authoring.authoring.spec_plan import plan_spec as _plan_spec
    return _plan_spec(spec, seed_poses=seed_poses, infer_clusters=infer_clusters)
