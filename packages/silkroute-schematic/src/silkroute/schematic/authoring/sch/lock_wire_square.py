"""SR-3635: square the wires a lock re-pose slanted, and keep their labels on them.

``gd_bridge._gd_apply_lock_pins`` moves a preserved part back by dragging each
wire END from the old pad tip onto the new one (``_remap_part_rigid``). When the
part moved across the wire's axis, the straight run that ended on the pin turns
into a diagonal; when it moved along the axis, the run shrinks. Either way a net
label that sat on the run between its ends is left where it was — off the wire.
On opamp_inverter that is ``OUT``: the sheet's netlist names the net
``Net-(U1-Pin_1)`` while the board's pads say ``OUT``, and ``netlist_partition``
reports it ``renamed`` (28 of the U1 hand moves on a ±10.16 mm grid).

:func:`square_dragged_wires` redraws each such diagonal as an L from its fixed
end — the last leg along the new pin's own axis unless that L crosses a body or a
foreign pin and the other one does not — and moves a label that was on the old
run onto the new one: kept where it was if that point is still on the run, else
carried with the pin, else onto the nearest point of the run.
``_gd_repair_reposed_wires`` runs after it and may still redraw a run end to end
(it does not know about labels), so :func:`reattach_labels` then puts back on
its net's wires any label that was on them before the re-pose and is not now.
"""

from __future__ import annotations

_EPS = 1e-6
# What resolving a pin of an unknown or half-built symbol raises.
# A pin stub: it is not crossed from one pitch inside the tip; the tip itself is.
_STUB, _STUB_SKIP = 2.54, 0.1
_GRID = 1.27
_OVERLAP = 0.1                           # a doubled wire, as wire_cleanup counts one
_UNRESOLVED = (KeyError, ValueError, AttributeError, TypeError, IndexError)


def wire_ends(res) -> list[tuple]:
    """The ``(a, b)`` of every wire, in order — the before-picture of a lock
    re-pose, which mutates the wires in place."""
    return [(w.a, w.b) for w in res.geometry.wires]


def _ortho(a, b) -> bool:
    return abs(a[0] - b[0]) < _EPS or abs(a[1] - b[1]) < _EPS


def _on_seg(p, a, b) -> bool:
    if not _ortho(a, b):
        return False
    return (min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS)


def _nearest_on_seg(p, a, b):
    return (min(max(p[0], min(a[0], b[0])), max(a[0], b[0])),
            min(max(p[1], min(a[1], b[1])), max(a[1], b[1])))


def _nearest(p, segs):
    return min((_nearest_on_seg(p, a, b) for a, b in segs),
               key=lambda q: abs(q[0] - p[0]) + abs(q[1] - p[1]))


def _obstacles(res) -> tuple[list, dict]:
    """Every body bbox, and ``{rounded pin tip: (ref, pad, outward unit)}`` for
    every pin."""
    from ..sch_gd._util import _lib_id
    from .geometry import body_world_bbox, pin_outward_unit, pin_world_position

    def one(ref, part):
        try:
            box = body_world_bbox(part, _lib_id(part), res.catalog)
            pins = [(pin_world_position(part, str(pad), res.catalog),
                     str(pad), pin_outward_unit(part, str(pad), res.catalog))
                    for pad in res.catalog.pin_numbers(_lib_id(part))]
        except _UNRESOLVED:
            return                            # an unresolvable symbol is no obstacle
        boxes.append(box)
        for xy, pad, u in pins:
            tips[(round(xy[0], 3), round(xy[1], 3))] = (str(ref), pad, u)

    boxes, tips = [], {}
    for ref, part in res.parts.items():
        one(ref, part)
    return boxes, tips


def _boxes_meet(a, b, box) -> bool:
    lo_x, hi_x = sorted((a[0], b[0]))
    lo_y, hi_y = sorted((a[1], b[1]))
    x0, y0, x1, y1 = box
    return lo_x <= x1 + _EPS and hi_x >= x0 - _EPS and lo_y <= y1 + _EPS and hi_y >= y0 - _EPS


def _overlap(a, b, c, d) -> float:
    """Length two orthogonal segments share along one line (0 when not collinear)."""
    if abs(a[1] - b[1]) < _EPS and abs(c[1] - d[1]) < _EPS and abs(a[1] - c[1]) < _EPS:
        i = 0
    elif abs(a[0] - b[0]) < _EPS and abs(c[0] - d[0]) < _EPS and abs(a[0] - c[0]) < _EPS:
        i = 1
    else:
        return 0.0
    return min(max(a[i], b[i]), max(c[i], d[i])) - max(min(a[i], b[i]), min(c[i], d[i]))


def _wires_clear(a, b, net, wires) -> bool:
    """True when the leg ``a``-``b`` of ``net`` touches no other net's wire and
    doubles none of its own net's."""
    for c, d, n2 in wires:
        if n2 == net:
            if _overlap(a, b, c, d) > _OVERLAP:
                return False
        elif not _ortho(c, d):
            # a slanted wire (another drag's) joins only at its ends
            if _on_seg(c, a, b) or _on_seg(d, a, b):
                return False
        elif _boxes_meet(a, b, (min(c[0], d[0]), min(c[1], d[1]),
                                max(c[0], d[0]), max(c[1], d[1]))):
            return False
    return True


def _leg_clear(a, b, boxes, tips, own_tips) -> bool:
    """True when the orthogonal leg ``a``-``b`` enters no body, runs along no pin
    stub (the SR-3635 rake: a leg reaching a pin from its body side) and touches no
    pin tip outside ``own_tips`` (its net's)."""
    lo_x, hi_x = sorted((a[0], b[0]))
    lo_y, hi_y = sorted((a[1], b[1]))
    for x0, y0, x1, y1 in boxes:
        if lo_x < x1 - _EPS and hi_x > x0 + _EPS and lo_y < y1 - _EPS and hi_y > y0 + _EPS:
            return False
    for k, (_ref, _pad, (ux, uy)) in tips.items():
        if k not in own_tips and _on_seg(k, a, b):
            return False
        near = (k[0] - ux * _STUB_SKIP, k[1] - uy * _STUB_SKIP)
        far = (k[0] - ux * _STUB, k[1] - uy * _STUB)
        box = (min(near[0], far[0]), min(near[1], far[1]),
               max(near[0], far[0]), max(near[1], far[1]))
        if _boxes_meet(a, b, box):
            return False
    return True


def _routes(fixed, new, axis):
    """Candidate runs from ``fixed`` to the pin tip ``new``, best first: the two
    Ls (last leg along the pin's axis first), then the two Ls to a point one pitch
    out of the pin followed by the straight leg in."""
    def ls(p, q, along_x):
        level, plumb = (p[0], q[1]), (q[0], p[1])
        return [[(p, c), (c, q)] for c in ((level, plumb) if along_x else (plumb, level))]

    along_x = abs(axis[0]) >= abs(axis[1])
    out = (new[0] + axis[0] * _STUB, new[1] + axis[1] * _STUB)
    escape = [[*r, (out, new)] for r in ls(fixed, out, not along_x)]
    return ls(fixed, new, along_x) + escape


def _legs_for(fixed, new, axis, clear):
    """The first of :func:`_routes` whose every leg is ``clear``, or ``None`` —
    then the drag's diagonal stays, as before SR-3635, and only
    :func:`reattach_labels` acts on it."""
    for route in _routes(fixed, new, axis):
        legs = [(p, q) for p, q in route if p != q]
        if legs and all(clear(p, q) for p, q in legs):
            return legs
    return None


def _reseat_label(lab, legs, old_run, delta) -> bool:
    """Put ``lab`` back on ``legs`` if it sat on ``old_run``. True when moved."""
    p = lab.at
    if not _on_seg(p, *old_run) or any(_on_seg(p, a, b) for a, b in legs):
        return False
    carried = (p[0] + delta[0], p[1] + delta[1])
    lab.at = carried if any(_on_seg(carried, a, b) for a, b in legs) else _nearest(p, legs)
    return True


def square_dragged_wires(res, before: list[tuple], moved: list[str], net_pins=None) -> dict:
    """Square every wire the lock re-pose of ``moved`` slanted, and reseat the
    labels on every run it dragged (see the module docstring). Only a wire that was
    straight and had exactly one end dragged changes. ``net_pins`` (``{net:
    {(ref, pad)}}``) lets an L leg touch its own net's pins. Returns
    ``{"squared": n, "labels": n}``."""
    report = {"squared": 0, "labels": 0}
    if not moved:
        return report
    from dataclasses import replace

    geometry = res.geometry
    obstacles = None
    added = []
    for w, (a0, b0) in zip(list(geometry.wires), before, strict=True):
        a_moved, b_moved = w.a != a0, w.b != b0
        if a_moved == b_moved or not _ortho(a0, b0):
            continue
        fixed, old, new = (b0, a0, w.a) if a_moved else (a0, b0, w.b)
        if _ortho(fixed, new):
            legs = [(fixed, new)]             # moved along the run: still straight
        else:
            if obstacles is None:
                obstacles = _obstacles(res)
            boxes, tips = obstacles
            mine = (net_pins or {}).get(w.net, ())
            own = {k for k, (r, p, _u) in tips.items() if (r, p) in mine}
            own.add((round(new[0], 3), round(new[1], 3)))
            axis = tips.get((round(new[0], 3), round(new[1], 3)), ("", "", (1.0, 0.0)))[2]
            others = [(o.a, o.b, o.net) for o in [*geometry.wires, *added] if o is not w]
            legs = _legs_for(fixed, new, axis,
                             lambda p, q, b=boxes, t=tips, o=own, ws=others, n=w.net:
                             _leg_clear(p, q, b, t, o) and _wires_clear(p, q, n, ws))
            if legs is None:
                continue
            w.a, w.b = legs[0] if not a_moved else (legs[0][1], legs[0][0])
            added.extend(replace(w, a=p, b=q) for p, q in legs[1:])
            report["squared"] += 1
        delta = (new[0] - old[0], new[1] - old[1])
        for lab in geometry.labels:
            if lab.net == w.net and _reseat_label(lab, legs, (fixed, old), delta):
                report["labels"] += 1
    geometry.wires.extend(added)
    return report


def _on_net_copper(lab, wires) -> bool:
    """True when ``lab`` sits on a wire of its net — a slanted one too (SR-3659).

    A drag no L could square leaves a diagonal whose far end can carry the net's only
    label. Reading that label as off copper moved it to another of the net's wires and
    left the diagonal, and the pin it ends on, cut off from the net."""
    return any(w.net == lab.net and _seg_dist(lab.at, w.a, w.b) < _ON for w in wires)


def labels_on_copper(res) -> set[int]:
    """``id`` of every label that sits on a wire of its own net."""
    wires = res.geometry.wires
    return {id(lab) for lab in res.geometry.labels if _on_net_copper(lab, wires)}


def _spots(a, b):
    """The ends of the orthogonal segment ``a``-``b`` and every 1.27 mm grid point
    between them."""
    out = [a, b]
    i = 0 if abs(a[1] - b[1]) < _EPS else 1
    lo, hi = sorted((a[i], b[i]))
    k = int(lo / _GRID) + 1
    while k * _GRID < hi - _EPS:
        v = round(k * _GRID, 4)
        out.append((v, a[1]) if i == 0 else (a[0], v))
        k += 1
    return out


def _seg_dist(p, a, b) -> float:
    """How far ``p`` is from the segment ``a``-``b`` (slanted or not): the larger
    axis offset to the segment's nearest point."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n2 = dx * dx + dy * dy
    t = 0.0 if n2 < _EPS else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n2))
    return max(abs(p[0] - a[0] - t * dx), abs(p[1] - a[1] - t * dy))


#: How close a label anchor may be to a wire and still be ON it — KiCad's own
#: connection test is a hair, the files are written to 1e-4 mm.
_ON = 0.01


def _clear_spots(lab, wires, tips, net_pins) -> list:
    """The grid points of ``lab``'s net's orthogonal wires that keep a grid pitch
    from every other net's wire (slanted ones too: a drag's diagonal binds a label
    on it like any wire) and every other net's pin tip."""
    mine = (net_pins or {}).get(lab.net, ())
    foreign_tips = [k for k, (r, p, _u) in tips.items() if (r, p) not in mine]
    foreign = [(w.a, w.b) for w in wires if w.net != lab.net]
    return [q for w in wires if w.net == lab.net and _ortho(w.a, w.b)
            for q in _spots(w.a, w.b)
            if all(_seg_dist(q, a, b) >= _GRID - _EPS for a, b in foreign)
            and all(max(abs(q[0] - k[0]), abs(q[1] - k[1])) >= _GRID - _EPS
                    for k in foreign_tips)]


def _to_nearest(lab, spots) -> bool:
    if not spots:
        return False
    p = lab.at
    lab.at = min(spots, key=lambda q: abs(q[0] - p[0]) + abs(q[1] - p[1]))
    return True


def reattach_labels(res, was_on: set[int], moved: list[str], net_pins=None) -> int:
    """Move each label in ``was_on`` that no longer sits on a wire of its net onto
    the nearest grid point of one that keeps a grid pitch from every other net's
    wire and pin tip — a label a hair from a foreign wire is one nudge from a
    short. A label with no such point stays where it is. Returns the number moved."""
    if not moved:
        return 0
    wires = res.geometry.wires
    tips = None
    n = 0
    for lab in res.geometry.labels:
        if id(lab) not in was_on or _on_net_copper(lab, wires):
            continue
        if tips is None:
            tips = _obstacles(res)[1]
        n += _to_nearest(lab, _clear_spots(lab, wires, tips, net_pins))
    return n


def unseat_from_foreign_wires(res, moved: list[str], net_pins=None) -> int:
    """SR-3642: move each label whose anchor lies on ANOTHER net's wire onto the
    nearest clear grid point of its own net's wires (see :func:`_clear_spots`).

    A label binds every wire through its anchor, so one there is a short. A lock
    re-pose makes them: on ams1117, U1 moved 5.08 mm down slanted the VOUT run
    from C2 to U1.2 into a diagonal no L could replace, and the diagonal ran
    through the ``VIN`` label at C1.1 — VIN and VOUT one net, the build refused
    under ``strict_net_merge``. A label with no clear point stays (the net-merge
    check still refuses it). Returns the number moved."""
    if not moved:
        return 0
    wires = res.geometry.wires
    tips = None
    n = 0
    for lab in res.geometry.labels:
        if not any(w.net != lab.net and _seg_dist(lab.at, w.a, w.b) < _ON for w in wires):
            continue
        if tips is None:
            tips = _obstacles(res)[1]
        n += _to_nearest(lab, _clear_spots(lab, wires, tips, net_pins))
    return n
