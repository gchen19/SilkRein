"""#199 — a motif cluster may not be posed on top of an earlier motif cluster.

Layer 2 runs after placement. The solver placed every part as its own node,
an op-amp gate spaced by its own body, so it never saw what a motif would hang
around that gate. Each motif then poses its parts around its anchor, which
stays where the solver left it. Nothing compared one posed cluster with another.

Measured carrier: ``sk_lp_10k`` (an order-4 Sallen-Key low-pass). The solver
put U2 40.6 mm right of U1. ``opamp_sallen_key`` reaches about 45 mm left of
the gate's +IN (R2, then R1) and drops a deep OUT rail below it, so stage 2's
R3/C3/R4/C4 landed in stage 1's lower band: R3 on U1's V- pin, the VEE glyph
across R3, and stage 1's OUT rail through stage 2's caps.

The fix sits where the clusters are posed. When a motif's emission collides
with an earlier motif cluster, its anchor moves away from that cluster along x
(signal flow runs left to right), in grid steps, until the whole posed cluster
clears every earlier cluster and every other body. The motif is then emitted
again around the moved anchor. Nothing moves when:

* no two clusters collide (the common case, so goldens stay byte-identical);
* a spec ``place`` entry put the anchor where it stands;
* the anchor was placed by an earlier emission, or an earlier emission drew to
  the anchor's pins on a net it keeps — moving the anchor would strand that
  drawing;
* no clear slot exists within reach, or the re-emitted pose is not the shifted
  one. A ``declined`` record says which.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..pinned_sheet import held

_Box = tuple[float, float, float, float]

#: A motif with fewer placed parts is a satellite (one cap, one resistor), not a cluster.
MIN_CLUSTER_PARTS = 3
#: Shift step: keeps every pin on the 2.54 mm grid the solver left it on.
_STEP_MM = 2.54
#: Farthest the anchor may move (mm) before the shift is declined.
_MAX_SHIFT_MM = 254.0
#: A wire is drawn as a box this many mm either side of its line.
_WIRE_HALF = 0.3
#: How far a power glyph or label hangs off a pin the motif leaves to the router.
_GLYPH_REACH = 5.08
_GLYPH_HALF = 1.27
_EPS = 0.01


def _meets(a: _Box, b: _Box) -> bool:
    return (a[0] < b[2] - _EPS and b[0] + _EPS < a[2]
            and a[1] < b[3] - _EPS and b[1] + _EPS < a[3])


def _wire_box(w) -> _Box:
    return (min(w.a[0], w.b[0]) - _WIRE_HALF, min(w.a[1], w.b[1]) - _WIRE_HALF,
            max(w.a[0], w.b[0]) + _WIRE_HALF, max(w.a[1], w.b[1]) + _WIRE_HALF)


def _net_of_pin(ctx) -> dict:
    return {(str(r), str(p)): n.name
            for n in getattr(ctx.circuit, "nets", []) or [] for r, p in n.nodes}


def _posed(ctx, ref, pose, mirror=None):
    part = ctx.part_at.get(ref)
    if part is None:
        return None
    (xy, rot) = pose
    return replace(part, at_mm=(xy[0], xy[1]), rotation_deg=rot,
                   mirror=part.mirror if mirror is None else mirror)


def _part_boxes(ctx, part, handled: frozenset, pin_net: dict) -> list[_Box]:
    """The ink box of ``part`` (body and pin tips), plus a box for the glyph or
    label the router will hang off each pin on a net the motif leaves to it."""
    lib = _lib_id(part)
    try:
        bx0, by0, bx1, by1 = body_world_bbox(part, lib, ctx.catalog)
    except Exception:
        return []
    boxes = []
    try:
        pads = ctx.catalog.pin_numbers(lib)
    except Exception:
        pads = []
    for pad in pads:
        try:
            tx, ty = pin_world_position(part, str(pad), ctx.catalog)
        except Exception:
            continue
        bx0, by0, bx1, by1 = min(bx0, tx), min(by0, ty), max(bx1, tx), max(by1, ty)
        net = pin_net.get((part.ref, str(pad)))
        if net is None or net in handled:
            continue
        try:
            ox, oy = pin_outward_unit(part, str(pad), ctx.catalog)
        except Exception:
            continue
        ex, ey = tx + ox * _GLYPH_REACH, ty + oy * _GLYPH_REACH
        boxes.append((min(tx, ex) - _GLYPH_HALF * abs(oy) - _EPS,
                      min(ty, ey) - _GLYPH_HALF * abs(ox) - _EPS,
                      max(tx, ex) + _GLYPH_HALF * abs(oy) + _EPS,
                      max(ty, ey) + _GLYPH_HALF * abs(ox) + _EPS))
    boxes.insert(0, (bx0, by0, bx1, by1))
    return boxes


def _elements(ctx, local, pin_net: dict, dx: float = 0.0) -> list[tuple[_Box, object]]:
    """``(box, net)`` for every body/glyph (net ``None``) and wire of ``local``,
    shifted ``dx`` along x."""
    handled = frozenset(local.handled_nets)
    out: list[tuple[_Box, object]] = []
    for ref, ((x, y), rot) in local.placed_parts.items():
        part = _posed(ctx, ref, ((x + dx, y), rot), local.placed_mirror.get(ref))
        if part is not None:
            out.extend((b, None) for b in _part_boxes(ctx, part, handled, pin_net))
    for w in local.wires:
        b = _wire_box(w)
        out.append(((b[0] + dx, b[1], b[2] + dx, b[3]), w.net))
    return out


def _collides(mine, theirs) -> bool:
    for a, na in mine:
        for b, nb in theirs:
            if na is not None and na == nb:
                continue                  # one net's wires may meet
            if _meets(a, b):
                return True
    return False


def _center_x(elements) -> float:
    xs = [b[0] for b, _n in elements] + [b[2] for b, _n in elements]
    return (min(xs) + max(xs)) / 2.0 if xs else 0.0


def _dependents(ctx, anchor: str, local, emitted: list, pin_net: dict) -> list[str]:
    """Why the anchor may not move: earlier emissions that placed it, or that
    drew to one of its pins on a net they keep once ``local`` merges."""
    part = ctx.part_at.get(anchor)
    tips = set()
    try:
        for pad in ctx.catalog.pin_numbers(_lib_id(part)):
            t = pin_world_position(part, str(pad), ctx.catalog)
            tips.add((round(t[0], 2), round(t[1], 2)))
    except Exception:
        return ["anchor pins unresolved"]
    mine = set(local.placed_parts)
    members: dict[str, set] = {}
    for (r, _p), n in pin_net.items():
        members.setdefault(n, set()).add(r)
    why = []
    if anchor in set((getattr(ctx, "user_placed", None) or {}).values()):
        why.append(f"a spec `place` entry put {anchor} where it stands")
    if anchor in held(ctx.part_at):                     # #965
        why.append(f"{anchor} is pinned by its sch_at_mm / sch_rotation_deg")
    for name, prev in emitted:
        if anchor in prev.placed_parts:
            why.append(f"{name} placed {anchor}")
            continue
        shared = set(prev.placed_parts) & mine     # re-posed ⇒ their nets drop
        ends = [(w.net, p) for w in prev.wires for p in (w.a, w.b)]
        ends += [(s.net, s.at) for s in prev.power_symbols]
        ends += [(lb.net, lb.at) for lb in prev.labels]
        for net, p in ends:
            if (round(p[0], 2), round(p[1], 2)) in tips and not (members.get(net, set()) & shared):
                why.append(f"{name} drew {net} to {anchor}")
                break
    return why


def _obstacles(ctx, local, emitted: list, pin_net: dict) -> list:
    """Every earlier cluster's drawing, and every other part's ink box at its
    current pose (an earlier motif's pose if it has one)."""
    mine = set(local.placed_parts)
    out = []
    for _name, prev in emitted:
        if len(prev.placed_parts) >= MIN_CLUSTER_PARTS and not (set(prev.placed_parts) & mine):
            out.extend(_elements(ctx, prev, pin_net))
    for ref in sorted(ctx.part_at):
        if ref in mine:
            continue
        pose = ctx.placed_so_far.get(ref)
        part = ctx.part_at[ref] if pose is None else _posed(ctx, ref, pose)
        out.extend((b, None) for b in _part_boxes(ctx, part, frozenset(), {})[:1])
    return out


def _record(diag, prim, anchor, decision, rationale, features=None) -> None:
    if diag is not None:
        diag.record(component="templates", subject=f"{prim.name}:{anchor}",
                    decision=decision, rule="motif_cluster_clear",
                    rationale=rationale, features=features or {})


def clear_earlier_clusters(prim, m, ctx, local, emitted: list, *, diag=None):
    """``local``, or ``prim`` emitted again around an anchor moved along x so
    its cluster clears every earlier motif cluster (#199). See the module doc."""
    anchor = m.anchor.ref
    part = ctx.part_at.get(anchor)
    pose = local.placed_parts.get(anchor)
    if (part is None or pose is None or len(local.placed_parts) < MIN_CLUSTER_PARTS
            or abs(pose[0][0] - part.at_mm[0]) > _EPS or abs(pose[0][1] - part.at_mm[1]) > _EPS):
        return local                      # not a cluster posed round a standing anchor
    pin_net = _net_of_pin(ctx)
    mine = _elements(ctx, local, pin_net)
    hit = [(name, prev) for name, prev in emitted
           if len(prev.placed_parts) >= MIN_CLUSTER_PARTS
           and not (set(prev.placed_parts) & set(local.placed_parts))
           and _collides(mine, _elements(ctx, prev, pin_net))]
    if not hit:
        return local
    hit_names = sorted({f"{n}:{sorted(p.placed_parts)}" for n, p in hit})
    why = _dependents(ctx, anchor, local, emitted, pin_net)
    if why:
        _record(diag, prim, anchor, "declined",
                f"collides with {hit_names}, but the anchor cannot move: {why}")
        return local
    theirs = [e for _n, prev in hit for e in _elements(ctx, prev, pin_net)]
    sign = 1.0 if _center_x(mine) >= _center_x(theirs) else -1.0
    obstacles = _obstacles(ctx, local, emitted, pin_net)
    dx = None
    for k in range(1, int(_MAX_SHIFT_MM / _STEP_MM) + 1):
        d = sign * k * _STEP_MM
        if not _collides(_elements(ctx, local, pin_net, d), obstacles):
            dx = d
            break
    if dx is None:
        _record(diag, prim, anchor, "declined",
                f"collides with {hit_names}; no clear slot within {_MAX_SHIFT_MM} mm")
        return local
    ctx.part_at[anchor] = replace(part, at_mm=(part.at_mm[0] + dx, part.at_mm[1]))
    try:
        again = prim.emit(m, ctx)
    except Exception:
        again = None
    moved = again.placed_parts.get(anchor) if again is not None else None
    if (moved is None or abs(moved[0][0] - (pose[0][0] + dx)) > _EPS
            or abs(moved[0][1] - pose[0][1]) > _EPS
            or _collides(_elements(ctx, again, pin_net), obstacles)):
        ctx.part_at[anchor] = part
        _record(diag, prim, anchor, "declined",
                f"collides with {hit_names}; the pose re-emitted at dx={dx:+.2f} mm "
                "is not the shifted one")
        return local
    _record(diag, prim, anchor, "shifted",
            f"posed cluster collided with {hit_names}; anchor moved {dx:+.2f} mm along x",
            {"dx_mm": dx, "clusters": hit_names})
    return again
