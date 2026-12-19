"""MCP tools — query.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkroute.server.mcp_app import (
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
) -> dict:
    """Filter footprints on the open board by value, ref prefix, layer, bbox, net, or fixed status.

    All filters are optional and AND-combined. Returns
    ``{ok, count, footprints}`` with bbox_mm attached to each footprint when
    kipy can compute it.

    ``fixed`` + ``constraints_path`` select refs by placement-constraint
    membership. Useful for "show me all fixed connectors" or
    "which refs are free to move?"
    """
    return queries.find_footprints(
        value=value, ref_prefix=ref_prefix, layer=layer,
        in_rect_mm=in_rect_mm, on_net=on_net,
        fixed=fixed, constraints_path=constraints_path,
    )


@mcp.tool()
def describe_net(net_name: str) -> dict:
    """Return every pad / track / via / zone on the named net.

    Pads are resolved back to their parent footprint references.
    """
    return queries.describe_net(net_name)


@mcp.tool()
def describe_region(x_mm: float, y_mm: float, w_mm: float, h_mm: float) -> dict:
    """Return the footprints / tracks / vias / zones that reach into the rect.

    Copper counts at its full width, so a track passing straight through is
    listed. Each track, arc and via says ``relation``: ``inside`` | ``crosses``.
    A zone's ``filled_layers_in_region`` names the layers with copper there.
    """
    return queries.describe_region(x_mm, y_mm, w_mm, h_mm)


@mcp.tool()
def board_summary(run_drc: bool = True) -> dict:
    """Headline dims, stackup, counts, and DRC summary for the open board.

    Set ``run_drc=False`` for a counts-only view without the ~1s DRC cost.
    """
    return queries.board_summary(run_drc=run_drc)


# --- Phase 4a authoring: JSON circuit spec → .kicad_pcb ---


@mcp.tool()
def describe_circuit(spec: dict) -> dict:
    """Validate a circuit spec and report parts + nets + coverage warnings.

    ``spec`` schema:
      ``{"parts": [{"ref", "value", "footprint", "at_mm"?: [x, y],
      "rotation_deg"?, "pcb_at_mm"?: [x, y], "pcb_rotation_deg"?, "layer"?}, ...],
      "nets": [{"name", "nodes": [[ref, pad], ...]}, ...]}``

    **Where parts go.** ``at_mm`` and ``rotation_deg`` pose the symbol on the schematic
    sheet. Changing either can redraw the schematic, which is the slow part of a build.
    ``pcb_at_mm`` and ``pcb_rotation_deg`` place the footprint on the board. They never
    change the schematic. Where a ``pcb_`` field is absent, the board uses ``at_mm`` /
    ``rotation_deg``.
    To move or turn a footprint, set the ``pcb_`` fields. Example: ``{"ref": "U1", ...,
    "pcb_rotation_deg": 90}`` turns U1's footprint 90° on the board and leaves the sheet
    as it was.
    With ``place_board=True`` the board placer holds a part at its ``pcb_at_mm``, turned
    to ``pcb_rotation_deg``, and places the other parts around it; a part with only
    ``pcb_rotation_deg`` keeps that rotation at a point the placer picks. A layout recipe
    or ``<name>.constraints.json`` entry for the same part wins; a pose not kept is named
    in the warnings. ``place_board=False`` emits the spec's positions as given.
    With ``place_board`` unset, a part that has its own position is emitted where the spec
    put it, ``pcb_`` fields included. Parts stacked on one point go to the placer.

    Supported passive footprints: ``"01005"``, ``"0201"``, ``"0402"``,
    ``"0603"``, ``"0805"``, ``"1206"`` — call ``list_passive_packages`` for
    the live menu with pad geometry and area.
    Returns ``floating_pads`` (not assigned to any net) and ``conflicting_pads``
    (assigned to more than one net) so the agent can sanity-check before build.
    """
    return _describe_circuit(spec)




@mcp.tool()
def check_spec(spec: dict) -> dict:
    """Check a circuit spec BEFORE building it: read-only, no KiCad, no files, seconds.

    Same ``spec`` as ``build_project``. Reports what the build will make of it, using
    the build's own decisions:

    * ``findings`` — ``{rule, severity (error|warning|info), refs, nets, sheet,
      message}``; every message says what to change. Rules: ``structure.*`` (parse
      refusal, pad on two nets, multi-unit part across sheets, empty / one-node nets,
      parts in no net), ``sheets.*`` (mixed sheet / no-sheet parts — drawn flat,
      1-2 part sheets, sheets over the 25-part page, a subsystem cut across sheets,
      partitioner / auto-split pages), ``netplan.*`` (per-sheet direction naming an
      unknown sheet, ``local`` net spanning sheets, direction vs driver,
      hierarchical net with no direction, power-like name with no power symbol),
      ``poses.*`` (no ``at_mm``, stacked parts, overlapping bodies, ``rotation_deg``
      without ``pcb_rotation_deg`` when ``pcb_at_mm`` is used), ``motif.*``.
    * ``sheets`` — per sheet: parts, nets, cross-sheet nets, subsystems.
    * ``net_plan`` — per net: ``kind`` (power | global | hierarchical | local),
      ``sheets``, per-sheet port ``direction`` and its source, ``label`` for local
      nets (``one_global_label`` | ``plain``).
    * ``motif_forecast`` — per sheet: Layer-2 motifs that would anchor on the netlist
      (``matches``), ``unclaimed_refs``, recognizers that could not be forecast
      (``not_forecast``, with why), and ``lever_gated`` matches (opt-in levers).

    ``ok`` is false when any finding is an error. Fix errors before ``build_project``.
    """
    from silkroute.authoring.authoring.spec_check import check_spec as _check_spec
    return _check_spec(spec)
