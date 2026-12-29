"""Edge.Cuts outline generation and page centering.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Optional

from silkrein.core.authoring.pcb.spec_model import (
    CircuitSpec,
    PartSpec,
)
from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry
from silkrein.parts.authoring.pcb.pad_offsets import copper_pads

from .emit_geom import (
    _effective_pose,
    _rotate2,
)
from .sexpr_emit import _deterministic_uuid

# --- Edge.Cuts outline ------------------------------------------------------

# Line width for the Edge.Cuts rectangle. 0.1mm is KiCad's default hairline
# for mechanical layers — thin enough that DRC ignores it as infinitesimal,
# thick enough to be visible in fab drawings.
_EDGE_CUTS_WIDTH_MM = 0.1
# Default margin added around the part bbox. 5mm gives SMT assembly clearance
# for rails + edge finger placement; callers override if they need tighter.
_DEFAULT_OUTLINE_MARGIN_MM = 5.0


def _compute_pad_bbox(parts: list[PartSpec]) -> Optional[tuple[float, float, float, float]]:
    """World-coord bounding box of every pad across every part.

    Iterates pads via :data:`FOOTPRINT_CATALOG` entries so we see the same
    geometry the emitter writes. Returns ``None`` when the spec has no pads
    (empty circuit — caller should skip the outline).

    SR-3561: a pad is boxed on its COPPER; one whose drill carries an
    ``(offset …)`` reaches that far past the box round its position.
    """
    min_x = min_y = math.inf
    max_x = max_y = -math.inf
    seen = False
    for part in parts:
        cat = catalog_entry(part)
        bx, by, brot = _effective_pose(part)
        for (_num, (px, py), (pw, ph)) in copper_pads(cat):
            hw, hh = pw / 2, ph / 2
            for cx, cy in ((px - hw, py - hh), (px + hw, py - hh),
                           (px - hw, py + hh), (px + hw, py + hh)):
                rx, ry = _rotate2(cx, cy, brot)
                wx, wy = bx + rx, by + ry
                if wx < min_x: min_x = wx
                if wy < min_y: min_y = wy
                if wx > max_x: max_x = wx
                if wy > max_y: max_y = wy
                seen = True
    return (min_x, min_y, max_x, max_y) if seen else None


def _fitted_bbox(parts: list[PartSpec], margin_mm: float
                 ) -> tuple[float, float, float, float] | None:
    """The box a fitted board's cut is drawn ``margin_mm`` round: the pad bbox, wider
    only where that cut would cross a part's courtyard (#121).

    A module's antenna end, a battery holder or a card slot can reach further past its
    pads than the margin. The cut then goes round the courtyard instead, so it holds
    every courtyard, as the outline the placer judged its placement on does. The
    courtyard is the one :func:`outline_fit.check_outline_fit` (and so
    ``check_placement``) reads. Where the margin covers them all this is the pad bbox."""
    pads = _compute_pad_bbox(parts)
    if pads is None:
        return None
    from .footprint_geom import courtyard_rect_world
    x0, y0, x1, y1 = pads
    for part in parts:
        x, y, rot = _effective_pose(part)
        cx0, cy0, cx1, cy1 = courtyard_rect_world(part, at=(x, y), rot_deg=rot)
        x0, y0 = min(x0, cx0 + margin_mm), min(y0, cy0 + margin_mm)
        x1, y1 = max(x1, cx1 - margin_mm), max(y1, cy1 - margin_mm)
    return (x0, y0, x1, y1)


# --- page centering (Phase 14d follow-up) ----------------------------------

# The emitter writes (paper "A4") — KiCad PCB A4 is landscape, 297 x 210 mm,
# with PCB coordinate (0,0) at the page's top-left. A placer-floorplanned board
# lands near that origin (top-left), leaving the page mostly empty; we
# rigid-translate it to the page centre for legible PDF/PNG plots.
_PAPER_A4_MM = (297.0, 210.0)
# Bottom-right title-block corner to keep a large board clear of (w, h from the
# bottom-right). Small boards centred on the page never reach it.
_TITLE_BLOCK_RESERVE_MM = (120.0, 42.0)
_PAGE_MARGIN_MM = 10.0


def _content_bbox(circuit: CircuitSpec) -> Optional[tuple[float, float, float, float]]:
    """Board content bbox: the pad bbox unioned with any mounting holes."""
    bb = _compute_pad_bbox(circuit.parts)
    if bb is None:
        return None
    minx, miny, maxx, maxy = bb
    board = getattr(circuit, "board", None)
    if board is not None:
        for mh in board.mounting_holes:
            r = mh.diameter_mm / 2.0
            x, y = mh.at_mm
            minx, miny = min(minx, x - r), min(miny, y - r)
            maxx, maxy = max(maxx, x + r), max(maxy, y + r)
        for fid in board.fiducials:
            r = fid.mask_dia_mm / 2.0
            x, y = fid.at_mm
            minx, miny = min(minx, x - r), min(miny, y - r)
            maxx, maxy = max(maxx, x + r), max(maxy, y + r)
    return (minx, miny, maxx, maxy)


def _center_on_page(circuit: CircuitSpec, paper: tuple[float, float] = _PAPER_A4_MM
                    ) -> CircuitSpec:
    """Rigid-translate a placed circuit so its content bbox centres on ``paper``.

    Returns a new ``CircuitSpec`` with every part's board pose (and any mounting
    holes) shifted by a single deterministic offset — relative geometry, and so
    DRC / routing / courtyard / pad-gap properties, are unchanged. Used on the
    placer path so the emitted board sits in the middle of the sheet instead of
    jammed against the top-left origin. No-op (returns the input) when the
    circuit has no pad geometry or is already centred.
    """
    bb = _content_bbox(circuit)
    if bb is None:
        return circuit
    minx, miny, maxx, maxy = bb
    pw, ph = paper
    off_x = pw / 2.0 - (minx + maxx) / 2.0
    off_y = ph / 2.0 - (miny + maxy) / 2.0

    # Title-block guard: if the centred board would intrude the bottom-right
    # title block, nudge up/left just enough to clear it (smaller move first).
    tb_w, tb_h = _TITLE_BLOCK_RESERVE_MM
    tb_x0, tb_y0 = pw - tb_w, ph - tb_h
    if maxx + off_x > tb_x0 and maxy + off_y > tb_y0:
        clear_left = (maxx + off_x) - tb_x0
        clear_up = (maxy + off_y) - tb_y0
        if clear_left <= clear_up:
            off_x -= clear_left
        else:
            off_y -= clear_up
    # Keep the board on the page (top-left >= margin).
    off_x = max(off_x, _PAGE_MARGIN_MM - minx)
    off_y = max(off_y, _PAGE_MARGIN_MM - miny)
    off_x, off_y = round(off_x, 4), round(off_y, 4)
    if off_x == 0.0 and off_y == 0.0:
        return circuit

    def _shift_xy(xy: tuple[float, float]) -> tuple[float, float]:
        return (round(xy[0] + off_x, 4), round(xy[1] + off_y, 4))

    new_parts = []
    for p in circuit.parts:
        if p.pcb_at_mm is not None:
            new_parts.append(replace(p, pcb_at_mm=_shift_xy(p.pcb_at_mm)))
        else:
            new_parts.append(replace(p, at_mm=_shift_xy(p.at_mm)))
    board = getattr(circuit, "board", None)
    if board is not None and board.mounting_holes:
        board = replace(board, mounting_holes=[
            replace(mh, at_mm=_shift_xy(mh.at_mm)) for mh in board.mounting_holes])
    # SR-760: a DECLARED fiducial is a pinned coordinate like a mounting hole and
    # has to ride the same rigid translation, or it drifts off the corner it
    # was authored on. Auto-placed ones are resolved after this runs.
    if board is not None and board.fiducials:
        board = replace(board, fiducials=[
            replace(f, at_mm=_shift_xy(f.at_mm)) for f in board.fiducials])
    return replace(circuit, parts=new_parts, board=board)


def _emit_edge_cuts_rect(
    bbox: tuple[float, float, float, float],
    margin_mm: float,
) -> str:
    """Emit a ``(gr_rect …)`` on ``Edge.Cuts`` enclosing ``bbox`` + ``margin``."""
    min_x, min_y, max_x, max_y = bbox
    x1, y1 = min_x - margin_mm, min_y - margin_mm
    x2, y2 = max_x + margin_mm, max_y + margin_mm
    # Snap to 0.01mm so two builds of the same spec emit identical text.
    x1, y1, x2, y2 = (round(v, 4) for v in (x1, y1, x2, y2))
    uuid = _deterministic_uuid(f"edge-cuts/{x1}/{y1}/{x2}/{y2}")
    return (
        f"\t(gr_rect\n"
        f"\t\t(start {x1:.4f} {y1:.4f})\n"
        f"\t\t(end {x2:.4f} {y2:.4f})\n"
        f"\t\t(stroke (width {_EDGE_CUTS_WIDTH_MM}) (type solid))\n"
        f'\t\t(layer "Edge.Cuts")\n'
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def _emit_edge_cuts_explicit(bbox: tuple[float, float, float, float]) -> str:
    """Edge.Cuts rect at the exact ``bbox`` (no margin) — for BoardSpec.size_mm."""
    return _emit_edge_cuts_rect(bbox, 0.0)


def _emit_edge_cuts_poly(points: list[tuple[float, float]]) -> str:
    """Emit a ``(gr_poly …)`` board outline on ``Edge.Cuts`` through ``points``.

    The polygon is implicitly closed (KiCad joins the last vertex back to the
    first). Vertices are snapped to 0.0001 mm so a re-build of the same spec is
    byte-identical. For ``BoardSpec.outline_polygon`` — a non-rectangular board
    edge. The scorer / placer treat the outline by its bounding rect (a coarse
    containment gate), so a strongly concave polygon isn't fully enforced at
    placement time; convex / rounded-rect shapes are the supported V1 case.
    """
    pts = [(round(x, 4), round(y, 4)) for x, y in points]
    uuid = _deterministic_uuid("edge-cuts-poly/" + "/".join(
        f"{x}:{y}" for x, y in pts))
    xy_lines = "\n".join(f"\t\t\t(xy {x:.4f} {y:.4f})" for x, y in pts)
    return (
        f"\t(gr_poly\n"
        f"\t\t(pts\n"
        f"{xy_lines}\n"
        f"\t\t)\n"
        f"\t\t(stroke (width {_EDGE_CUTS_WIDTH_MM}) (type solid))\n"
        f"\t\t(fill no)\n"
        f'\t\t(layer "Edge.Cuts")\n'
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


_STROKE = f"\t\t(stroke (width {_EDGE_CUTS_WIDTH_MM}) (type solid))\n"


def _emit_edge_cuts_edge(edge) -> str:
    """One side of an outline with arcs: a ``gr_arc``, or a ``gr_line``."""
    tag = "gr_line" if edge.mid is None else "gr_arc"
    pts = [("start", edge.start), *([] if edge.mid is None else [("mid", edge.mid)]),
           ("end", edge.end)]
    where = [(key, f"{x:.4f}", f"{y:.4f}") for key, (x, y) in pts]
    uuid = _deterministic_uuid(f"edge-cuts-{tag}/" + "/".join(f"{x}:{y}" for _k, x, y in where))
    return (f"\t({tag}\n"
            + "".join(f"\t\t({key} {x} {y})\n" for key, x, y in where)
            + _STROKE
            + f'\t\t(layer "Edge.Cuts")\n\t\t(uuid "{uuid}")\n\t)')


def _emit_edge_cuts_circle(at: tuple[float, float], diameter_mm: float) -> str:
    x, y, r = *at, diameter_mm / 2.0
    uuid = _deterministic_uuid(f"edge-cuts-circle/{x:.4f}:{y:.4f}/{diameter_mm:.4f}")
    return (f"\t(gr_circle\n\t\t(center {x:.4f} {y:.4f})\n\t\t(end {x + r:.4f} {y:.4f})\n"
            + _STROKE
            + f'\t\t(fill no)\n\t\t(layer "Edge.Cuts")\n\t\t(uuid "{uuid}")\n\t)')


def _emit_cutout(cutout) -> list[str]:
    """The ``Edge.Cuts`` graphics of one ``board.cutouts`` entry."""
    if cutout.circle is not None:
        return [_emit_edge_cuts_circle(*cutout.circle)]
    if all(e.mid is None for e in cutout.edges):
        return [_emit_edge_cuts_poly([e.start for e in cutout.edges])]
    return [_emit_edge_cuts_edge(e) for e in cutout.edges]


def emit_board_edges(board, polygon, bbox, margin_mm: float) -> list[str]:
    """Everything a board draws on ``Edge.Cuts``: the outline as its lines and arcs,
    its polygon, or the rectangle ``bbox`` + ``margin_mm``, then the cutouts."""
    edges = getattr(board, "outline_edges", None)
    if edges:
        out = [_emit_edge_cuts_edge(e) for e in edges]
    elif polygon is not None:
        out = [_emit_edge_cuts_poly(polygon)]
    elif bbox is not None:
        out = [_emit_edge_cuts_rect(bbox, margin_mm)]
    else:
        out = []
    for cutout in getattr(board, "cutouts", None) or ():
        out += _emit_cutout(cutout)
    return out
