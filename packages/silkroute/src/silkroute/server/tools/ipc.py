"""MCP tools — ipc.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkroute.server.mcp_app import (
    ipc,
    mcp,
)


@mcp.tool()
def ipc_check() -> dict:
    """Diagnose whether the KiCad IPC API is reachable (slice c prerequisite)."""
    return ipc.check()


@mcp.tool()
def ipc_list_footprints() -> dict:
    """List footprints on the board currently open in KiCad."""
    return ipc.list_footprints()


@mcp.tool()
def ipc_move_footprint(
    reference: str,
    x_mm: float,
    y_mm: float,
    run_drc: bool = True,
    batched: bool = False,
    constraints_path: Optional[str] = None,
    force: bool = False,
) -> dict:
    """Move a footprint to an absolute (x_mm, y_mm) on the open PCB.

    When ``batched=True``, stages into the active ``ipc_begin_batch``
    transaction and skips DRC. Otherwise pushes its own commit and returns
    a DRC delta, graded after a zone refill: ``added`` / ``removed`` violations,
    and ``moved`` ones (same items, new position or measured value).

    ``constraints_path`` — optional ``.constraints.json`` sidecar. Refs
    listed in its ``fixed`` block refuse to move unless ``force=True``.
    """
    return ipc.move_footprint(
        reference, x_mm, y_mm, run_drc=run_drc, batched=batched,
        constraints_path=constraints_path, force=force,
    )


@mcp.tool()
def ipc_rotate_footprint(reference: str, degrees: float, run_drc: bool = True,
                         batched: bool = False,
                         constraints_path: Optional[str] = None,
                         force: bool = False) -> dict:
    """Rotate a footprint by ``degrees`` (relative, positive = counter-clockwise).

    Returns before/after orientation plus the usual DRC delta when unbatched.
    ``constraints_path`` refuses fixed refs unless ``force=True``.
    ``footprint_items`` counts the part's items by kind before and after; if
    any (a 3D model, say) went missing the result is ``ok: False`` even though
    the change was committed — undo it in KiCad.
    """
    return ipc.rotate_footprint(
        reference, degrees, run_drc=run_drc, batched=batched,
        constraints_path=constraints_path, force=force,
    )


@mcp.tool()
def ipc_flip_footprint(reference: str, run_drc: bool = True, batched: bool = False,
                       constraints_path: Optional[str] = None,
                       force: bool = False) -> dict:
    """Move a footprint to the other side of the board with KiCad's own flip.

    Needs KiCad 10.0.6 or newer (its FlipItems call). On an older KiCad the
    call is refused before anything is committed: ``ok: False``,
    ``refused: "flip_unsupported"``, ``committed: False``, ``needs_kicad``, and
    a reason naming the KiCad found; flip the part in the PCB Editor instead.
    It never just sets the layer field, which left pads and art on the old side.
    Works in a batch. After the flip the part is read back: ``side_check``
    confirms the footprint, every SMD pad's copper / mask / paste and every
    silk / courtyard / fab item is on the new side and the pads were mirrored;
    ``footprint_items`` counts its items by kind before and after. Either one
    failing makes the result ``ok: False`` with what is wrong, though the
    change was committed (undo it in KiCad). ``constraints_path`` refuses
    fixed refs unless ``force=True``.
    """
    return ipc.flip_footprint(
        reference, run_drc=run_drc, batched=batched,
        constraints_path=constraints_path, force=force,
    )


@mcp.tool()
def ipc_set_footprint_layer(reference: str, layer: str, run_drc: bool = True,
                            batched: bool = False,
                            constraints_path: Optional[str] = None,
                            force: bool = False) -> dict:
    """Put a footprint on ``"F.Cu"`` or ``"B.Cu"``.

    The other side is a flip: exactly ``ipc_flip_footprint`` (KiCad 10.0.6+,
    refused before any commit on an older KiCad, same ``side_check`` and
    ``footprint_items`` read-back). The side it is already on is a no-op
    (``changed: False``, nothing committed); any other layer is refused.
    ``constraints_path`` refuses fixed refs unless ``force=True``.
    """
    return ipc.set_footprint_layer(
        reference, layer, run_drc=run_drc, batched=batched,
        constraints_path=constraints_path, force=force,
    )


@mcp.tool()
def ipc_add_track(
    net: str,
    layer: str,
    points_mm: list,
    width_mm: Optional[float] = None,
    run_drc: bool = True,
    batched: bool = False,
) -> dict:
    """Add a chain of tracks connecting ``points_mm`` on ``net`` / ``layer``.

    Each consecutive pair becomes one straight segment. ``width_mm`` defaults
    to the net's netclass width, else 0.2 mm with a warning: ``width_source`` says
    which. ``width_nm`` is the width KiCad created.
    """
    return ipc.add_track(net, layer, points_mm, width_mm=width_mm,
                         run_drc=run_drc, batched=batched)


@mcp.tool()
def ipc_delete_track(track_id: str, run_drc: bool = True, batched: bool = False) -> dict:
    """Delete a track by its KIID string (available from ``list_footprints`` /
    ``add_track`` output)."""
    return ipc.delete_track(track_id, run_drc=run_drc, batched=batched)


@mcp.tool()
def ipc_reroute_net(net: str, strategy: str = "straight_line", run_drc: bool = True,
                    batched: bool = False) -> dict:
    """Rewire ``net`` using a baseline strategy.

    ``strategy="delete_only"`` removes all existing tracks. ``strategy="straight_line"``
    additionally chains pad centers with straight F.Cu segments — a dumb
    placeholder to exercise DRC, not a real autorouter. ``width_source`` says where
    its track width came from.
    """
    return ipc.reroute_net(net, strategy=strategy, run_drc=run_drc, batched=batched)


@mcp.tool()
def ipc_add_via(
    net: str,
    layer_from: str,
    layer_to: str,
    x_mm: float,
    y_mm: float,
    run_drc: bool = True,
    batched: bool = False,
    diameter_mm: float | None = None,
    drill_mm: float | None = None,
    tented: bool | None = None,
    filled: bool | None = None,
    capped: bool | None = None,
) -> dict:
    """Create a via at (x_mm, y_mm) on ``net`` spanning ``layer_from`` → ``layer_to``.

    Diameter + drill are ``diameter_mm`` / ``drill_mm`` when given, else the
    net's netclass via size, else 0.45/0.30 mm — ``size_source`` says which.
    The returned ``diameter_nm`` / ``drill_nm`` are read back from the created
    via; ``size_matches_request`` is false (with a warning) if KiCad changed them.
    ``tented`` / ``filled`` / ``capped`` left unset follow the board setup; nothing
    is copied from a via already on the board.

    ``ok: False`` with ``error: "via_net_changed"``: the via is on the board, but
    KiCad holds it on another net or it meets another net's copper. DRC does not
    report that; delete the via or move it. ``via_net_check`` has the details (a
    batched via is checked by ``ipc_end_batch``; ``run_drc=False`` skips it).
    """
    return ipc.add_via(net, layer_from, layer_to, x_mm, y_mm,
                       run_drc=run_drc, batched=batched,
                       diameter_mm=diameter_mm, drill_mm=drill_mm,
                       tented=tented, filled=filled, capped=capped)


@mcp.tool()
def ipc_delete_via(via_id: str, run_drc: bool = True, batched: bool = False) -> dict:
    """Delete a via by its KIID string."""
    return ipc.delete_via(via_id, run_drc=run_drc, batched=batched)


# --- Phase 2 batch transactions ---


@mcp.tool()
def ipc_begin_batch(label: str = "batch", run_drc: bool = True) -> dict:
    """Open a batch transaction — subsequent mutations with ``batched=True``
    stage into a single kipy commit and skip per-call DRC.

    ``run_drc`` controls whether a "before" DRC snapshot is taken for the
    aggregate delta that ``ipc_end_batch`` produces. Only one batch may be
    active at a time.
    """
    return ipc.begin_batch(label=label, run_drc=run_drc)


@mcp.tool()
def ipc_end_batch(run_drc: bool = True) -> dict:
    """Push the active batch's commit and return per-op echoes + aggregate DRC delta
    (graded after a zone refill; ``moved`` = same violation, new position or value)."""
    return ipc.end_batch(run_drc=run_drc)


@mcp.tool()
def ipc_rollback_batch() -> dict:
    """Drop the active batch's commit without applying anything."""
    return ipc.rollback_batch()


@mcp.tool()
def ipc_batch_status() -> dict:
    """Return whether a batch is active and how many operations are staged."""
    return ipc.batch_status()


# --- Phase 3 read-only query surface ---


