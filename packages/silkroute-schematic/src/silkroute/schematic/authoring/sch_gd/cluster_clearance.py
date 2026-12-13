"""SR-2517 — a ``place`` entry may not stack one boxed cluster on another's frame.

Every boxed subsystem is drawn as a rectangle around its EXPANDED content box
(bodies, power glyphs, labels, refdes — ``_expanded_subsystem_boxes``), padded
by ``SUBSYSTEM_BOX_MARGIN`` and, at the top, by ``SUBSYSTEM_TITLE_HEIGHT`` for
the title strip. The generic placer keeps blocks ``_BLOCK_GAP_MM`` apart, so
its frames never meet (0 of the 119 emit goldens has two intersecting frames).
A spec ``place`` entry is the one thing that decides cluster-to-cluster spacing
by hand: ``{"place": "U2", "relative_to": "U3", "side": "below", "gap_mm":
30.48}`` measures its gap between two INK boxes (body + pin tips), and knows
nothing of what the chains and the router will hang above ``U2`` afterwards.

Measured carrier: ``rs485_node`` (``experiments/authoring_ab_1792/
runs_r5_example/rs485_node/E_opus/probes/repro_frame_lift_v2s.spec.json``).
The RS-485 cluster's decap and its ``+5V`` glyph reach 12.8 mm above the
transceiver, so its frame top (49.98) sat 19.2 mm inside the Power frame
(bottom 69.22) and its title strip crossed the Power LED. Five frame pairs
intersected on that sheet.

The fix is at the entry that made the spacing. On the FINAL frame of a run
(every mover has run, so the content boxes are the ones that ship) the drawn
frames are compared; for each intersecting pair the entries that join one of
the two clusters to the rest of the sheet get their ``gap_mm`` widened by the
overlap, and the run is re-entered with that spec. A gap only ever grows, and
only along the side its author chose. A pair no entry can separate is left
alone and stays visible to the scorer.

Contracts: no ``place`` entry between boxed groups, or no intersecting frames
⇒ ``None`` ⇒ no re-run ⇒ byte-identical.
"""
from __future__ import annotations

import math

from silkroute.core.authoring.pcb.spec_model import layout_group_of

from ..sch.emit import SUBSYSTEM_BOX_MARGIN, SUBSYSTEM_TITLE_HEIGHT
from . import user_place
from ._util import _GRID_MM

_Box = tuple[float, float, float, float]

#: An overlap thinner than this (mm) is two frames sharing an edge, not a cross.
_TOUCH_MM = 0.01
#: side -> (axis, sign): which coordinate a wider gap moves, and which way.
_SIDE_AXIS = {"left": (0, -1.0), "right": (0, 1.0), "above": (1, -1.0), "below": (1, 1.0)}


def drawn_frames(boxes: dict) -> dict[str, _Box]:
    """The rectangle ``emit_subsystem_box`` draws around each content box."""
    m, th = SUBSYSTEM_BOX_MARGIN, SUBSYSTEM_TITLE_HEIGHT
    return {s: (b[0] - m, b[1] - m - th, b[2] + m, b[3] + m) for s, b in boxes.items()}


def frame_overlaps(frames: dict) -> list[tuple[str, str, float, float]]:
    """``(a, b, overlap_x, overlap_y)`` for every pair of frames that intersect."""
    out = []
    names = sorted(frames)
    for i, a in enumerate(names):
        fa = frames[a]
        for b in names[i + 1:]:
            fb = frames[b]
            ox = min(fa[2], fb[2]) - max(fa[0], fb[0])
            oy = min(fa[3], fb[3]) - max(fa[1], fb[1])
            if ox > _TOUCH_MM and oy > _TOUCH_MM:
                out.append((a, b, ox, oy))
    return out


def _joints(intents, group_of: dict, boxed) -> dict[str, list]:
    """``{group: [intent, ...]}`` — the entries that hang a boxed group off a
    part outside it."""
    out: dict[str, list] = {}
    for it in intents:
        g = group_of.get(it.ref)
        if it.relative_to is None or g not in boxed or group_of.get(it.relative_to) == g:
            continue
        out.setdefault(g, []).append(it)
    return out


def _rides(joints: dict, group_of: dict, root: str) -> set:
    """``root`` plus every group that hangs (only) off the groups already riding."""
    moved = {root}
    grew = True
    while grew:
        grew = False
        for g, its in joints.items():
            if g not in moved and all(group_of.get(it.relative_to) in moved for it in its):
                moved.add(g)
                grew = True
    return moved


def _moves(joints: dict, group_of: dict) -> list[tuple[str, int, float, set]]:
    """``(group, axis, sign, riders)`` for each group a wider gap can move: all
    of its joints push it the same way."""
    out = []
    for g in sorted(joints):
        sides = {it.side for it in joints[g]}
        if len(sides) == 1:
            axis, sign = _SIDE_AXIS[sides.pop()]
            out.append((g, axis, sign, _rides(joints, group_of, g)))
    return out


def _needs(overlaps, frames: dict, moves) -> dict[str, float]:
    """``{group: mm}`` — how far each movable group has to go to clear the
    pairs it can clear. The cheapest move wins a pair; a tie goes to the move
    that carries the fewest clusters."""
    need: dict[str, float] = {}
    for a, b, ox, oy in overlaps:
        best = None
        for g, axis, sign, riders in moves:
            if (a in riders) == (b in riders):
                continue          # both ride, or neither: the pair keeps its overlap
            mover, stayer = (a, b) if a in riders else (b, a)
            fm, fs = frames[mover], frames[stayer]
            ahead = (fm[axis] + fm[axis + 2]) - (fs[axis] + fs[axis + 2])
            if ahead * sign <= 0.0:
                continue          # widening would push it THROUGH the other frame
            cand = ((ox, oy)[axis], len(riders), g)
            if best is None or cand < best:
                best = cand
        if best is not None:
            need[best[2]] = max(need.get(best[2], 0.0), best[0])
    return need


def widened_spec(spec, parts: dict, catalog, geometry, diag=None):
    """The spec to re-run with, or ``None`` when no frame needs room.

    ``parts`` / ``geometry`` are a run's FINAL frame. Returns a copy of ``spec``
    whose cluster-joining ``place`` entries carry the wider ``gap_mm``."""
    draw = spec.get("draw") if isinstance(spec, dict) else None
    if not draw or not any(user_place.is_place_entry(e) for e in draw):
        return None
    from .serialize_frame import _expanded_subsystem_boxes
    boxes = _expanded_subsystem_boxes(parts, catalog, geometry)
    if len(boxes) < 2:
        return None
    frames = drawn_frames(boxes)
    overlaps = frame_overlaps(frames)
    if not overlaps:
        return None
    intents, _declines = user_place.parse_places(draw, parts, catalog)
    group_of = {r: layout_group_of(p) for r, p in parts.items()}
    joints = _joints(intents, group_of, boxes)
    need = _needs(overlaps, frames, _moves(joints, group_of))
    if not need:
        return None
    draw2 = list(draw)
    for g in sorted(need):
        step = math.ceil(need[g] / _GRID_MM - 1e-9) * _GRID_MM
        for it in joints[g]:
            draw2[it.index] = {**draw2[it.index], "gap_mm": round(it.gap_mm + step, 4)}
            if diag is not None:
                diag.record(
                    component="placement", subject=f"draw[{it.index}]", decision="re-run",
                    rule="cluster_frame_clearance",
                    rationale=(f"'place' {it.ref} {it.side} {it.relative_to} with gap "
                               f"{it.gap_mm:g} mm draws the frame of {g!r} across another "
                               f"cluster's frame by {need[g]:.2f} mm; gap widened to "
                               f"{it.gap_mm + step:g} mm so the frame and its title strip "
                               f"have room"),
                    margins={"cluster_frame_clearance": (0.0, 1.0)},  # → anomalies()
                )
    return {**spec, "draw": draw2}
