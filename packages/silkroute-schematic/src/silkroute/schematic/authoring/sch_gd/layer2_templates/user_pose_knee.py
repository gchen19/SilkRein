"""SR-1855 — choose a ``to`` run's knee so the pose ships as it was drawn.

A ``to`` step (SR-1237) ends a chain on an existing pin with one orthogonal knee,
or three legs with ``jog_mm``. Until now the knee was picked from TWO
candidates (the axis-preferred L and the other L) against ``_path_blocked``,
which sees pin tips and 2-pin bodies only. A run that went through an IC body,
rode a body edge or lay over another net's wire therefore posed — and then
Layer 1's repair pass (``reroute_dirty_hops``) redrew it, reported in a
``posed_wires`` record. On the draw corpus: ``to_pin_end``'s SIG run went back
along the anchor row through U1; ``to_jog_three_legs``'s final leg rode U1's
body edge.

Rerouting-and-reporting stays the accepted behaviour for a posed run that is
genuinely dirty (decided on SR-1855). This module makes it rarer: when the run
the author asked for — or the default knee — is dirty by the SAME tests the
repair pass applies (``wire_cleanup._dirty_reason``: through a body, along a
body edge, across a foreign pin, a corner on a foreign pin, over another wire),
it searches a wider, deterministic candidate set and takes the first clean one.

Candidates, in order:

1. the author's ``corner`` (else the axis-preferred one) as an L, then the
   other corner as an L;
2. three-leg runs: for each corner in the same order, the long leg displaced to
   every 1.27 mm grid line from ``_SPAN_PAD_MM`` beyond one end to as far beyond
   the other — shortest total wire first, then the leg nearest the midpoint of
   the two ends, then the smaller offset.

A run that is already clean is never touched, so every sheet whose ``to`` runs
were clean is byte-identical; no ``draw`` chain ⇒ never called. When nothing in
the set is clean the original run stands and the repair pass handles it as
before (reroute and report). Obstacles are what the pose can see: the anchor,
the parts this pose placed, earlier motifs' and poses' parts and wires, and the
target — parts still at their generic seed are placed around the pose later.
"""
from __future__ import annotations

import contextlib
import dataclasses

from ..layer1_geometry.wire_cleanup import _dirty_reason
from .pose_dsl import snap

_GRID_MM = 1.27
#: how far past the two ends a displaced leg may go (mm) — a short detour, not a re-route
_SPAN_PAD_MM = 12.7
_PIN_TOL_MM = 0.2


def _pose_of(ctx, frame, ref):
    pose = frame.placed_parts.get(ref) or getattr(ctx, "placed_so_far", {}).get(ref)
    if pose is not None:
        return (pose[0][0], pose[0][1]), pose[1]
    part = ctx.part_at[ref]
    return (part.at_mm[0], part.at_mm[1]), part.rotation_deg


def _posed_part(ctx, frame, ref):
    center, rot = _pose_of(ctx, frame, ref)
    part = dataclasses.replace(ctx.part_at[ref], at_mm=center, rotation_deg=rot)
    if ref in frame.mirrors:
        part = dataclasses.replace(part, mirror=frame.mirrors[ref])
    return part


def obstacles(ctx, frame, t_ref, cur_net, segs, part_tips):
    """``(bodies {ref: bbox}, foreign_pins {(ref, pad): xy}, other_segs)`` the
    pose can see. ``part_tips(ref, center, rot)`` is user_pose's ``_part_tips``."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ...sch.geometry import body_world_bbox
    pin_net = {}
    for net in getattr(ctx.circuit, "nets", []) or []:
        for r, p in net.nodes:
            pin_net[(str(r), str(p))] = net.name
    refs = [r for r in dict.fromkeys(
        [frame.anchor[0] if frame.anchor else None, *frame.placed_parts,
         *getattr(ctx, "placed_so_far", {}), t_ref]) if r is not None and r in ctx.part_at]
    bodies, pins = {}, {}
    for ref in refs:
        part = _posed_part(ctx, frame, ref)
        with contextlib.suppress(Exception):     # a lib the catalog has no body for
            bodies[ref] = body_world_bbox(
                part, part.symbol or default_symbol_for(part.ref, part.footprint), ctx.catalog)
        center, rot = _pose_of(ctx, frame, ref)
        for pad, xy in part_tips(ref, center, rot):
            if pin_net.get((ref.split("#")[0], pad), pin_net.get((ref, pad))) != cur_net:
                pins[(ref, pad)] = xy
    other = [((w.a[0], w.a[1]), (w.b[0], w.b[1]))
             for w in getattr(ctx, "wires_so_far", ()) if getattr(w, "net", None) != cur_net]
    other += [(a, b) for a, b, n in segs if n != cur_net]
    return bodies, pins, other


def why_dirty(path, obs) -> str:
    """The repair pass's verdict on a run (``""`` = clean)."""
    bodies, pins, other = obs
    pts = [path[0][0]] + [b for _a, b in path]
    return _dirty_reason(pts, bodies, pins, _PIN_TOL_MM, other)


def candidates(node, tip, first, jog, l_path):
    """Every ``(corner, jog)`` after the base one, in search order."""
    other = "hv" if first == "vh" else "vh"
    out = [(c, 0.0) for c in (first, other) if not (c == first and not jog)]
    three = []
    for rank, c in enumerate((first, other)):
        axis = 1 if c == "hv" else 0          # hv displaces the leg in y, vh in x
        lo, hi = sorted((node[axis], tip[axis]))
        mid = (lo + hi) / 2
        k0 = int((lo - _SPAN_PAD_MM - node[axis]) // _GRID_MM)
        k1 = int((hi + _SPAN_PAD_MM - node[axis]) // _GRID_MM) + 1
        for k in range(k0, k1 + 1):
            j = round(k * _GRID_MM, 4)
            if not j or (c == first and abs(j - jog) < 1e-6):
                continue
            leg = snap(node[axis] + j)
            if abs(leg - node[axis]) < 1e-6 or abs(leg - tip[axis]) < 1e-6:
                continue                      # a zero-length leg: that is an L
            length = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in l_path(node, tip, c, j))
            three.append((rank, round(length, 3), round(abs(leg - mid), 3), abs(j), j, c))
    three.sort()
    return out + [(c, j) for *_k, j, c in three]


def choose(node, tip, corner, jog, obs, l_path, blocked):
    """``(corner, jog, note)`` — the base run when it is clean (``note`` None),
    else the first clean candidate (``note`` says what moved and why), else the
    base run (the repair pass will reroute and report it)."""
    base = l_path(node, tip, corner, jog)
    why = why_dirty(base, obs)
    if not why:
        return corner, jog, None
    for c, j in candidates(node, tip, corner, jog, l_path):
        path = l_path(node, tip, c, j)
        if not why_dirty(path, obs) and not blocked(path):
            return c, j, {"from": {"corner": corner, "jog_mm": jog},
                          "to": {"corner": c, "jog_mm": j}, "why": why}
    return corner, jog, None
