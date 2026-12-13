"""Feeder corridor — a small part standing on a feeder's way to its host steps off (SR-2849).

``feeder_order`` (SR-2793) puts a row of series parts in the order of the host pins
they feed, so each connection can be drawn with one corner and none crosses
another. Whether the wire is then drawn is the router's call, and the router has a
fixed fan of shapes per hop: when the one-corner shape passes through a part that
has nothing to do with the group, every other shape of the fan passes the host's
neighbouring pins or the next feeder, and the net falls back to a label pair.

On solar_charger_full the four 22 R resistors into J8 pins 5..8 stood in pin order
and pins 5 and 6 were wired, but pins 7 and 8 were not. What stood in the way was
never a label (labels are placed after the hops are routed): it was three parts.

* R7, a pull-up the solve had put under the row with its top pin exactly on pin 7's
  row. The router's keepout around that pin refused the wire.
* R33, another pull-up beside it, and R7 again: both bodies on pin 8's row.
* C35, a decoupling cap of U1 that the decap spread had pushed 14 mm up its
  consumer's outward axis and onto J8's pin 8 and pin 9 tips.

None of the three is wired to anything near: their nets are labels and rail
glyphs, so where they stand is free.

This pass runs after every placement pass and before pin geometry is taken, so it
reads the positions the router will read. For each group ``feeder_order`` would
act on whose connections are all one-corner and free of each other, it tests each
connection the way the router does (a segment entering a body, or the 1 mm keepout
around a pin of another net) and collects the parts in the way. A connection is
cleared only when every part on it may move: two-pin, small, not a feeder or a
host, and not owned by a template, an alignment group, a ``place``/``draw`` entry
or a fixed node. Each such part takes the nearest free spot on the grid, tried
first along the feeders' own pin direction (down the page for a row above its
rows), where "free" means clear of every group connection by a pin pitch and of
every other part and template wire by a grid step. A part with no free spot within
reach stays where it is and the net is labelled as before.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.cross_cluster import segment_enters_bbox_interior
from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _emitted_pads, _lib_id, _snap_grid
from .feeder_order import _conflicts, _feeders, _groups, _path
from .wire_label import WireLabelThresholds

#: Master switch. Off, the pass returns before reading anything.
FEEDER_CORRIDOR = True

_GRID_MM = 1.27
#: The router's keepout half-width around a foreign pin tip (``routing._PIN_KEEPOUT_MM``).
_PIN_KEEPOUT_MM = 1.0
#: A moved part keeps this far from every group connection (one pin pitch: the
#: next row of the host), and this far from other parts and template wires.
_WIRE_CLEAR_MM = 2.54
_PART_CLEAR_MM = 1.27
#: Furthest a part is moved, in grid steps, and the largest body that may move.
_MAX_STEPS = 8
_SMALL_BODY_MM = 8.0


def _grow(bb, d):
    return (bb[0] - d, bb[1] - d, bb[2] + d, bb[3] + d)


def _overlap(a, b, tol=0.1) -> bool:
    return (a[0] + tol < b[2] and b[0] + tol < a[2]
            and a[1] + tol < b[3] and b[1] + tol < a[3])


def _shape(part, catalog):
    """``(body bbox, [pin tips])`` in world coordinates, or ``None``."""
    try:
        body = body_world_bbox(part, _lib_id(part), catalog)
        tips = [pin_world_position(part, str(p), catalog)
                for p in _emitted_pads(part, catalog)]
    except Exception:
        return None
    return body, tips


def _footprint(shape):
    body, tips = shape
    xs = [body[0], body[2]] + [t[0] for t in tips]
    ys = [body[1], body[3]] + [t[1] for t in tips]
    return (min(xs), min(ys), max(xs), max(ys))


def _group_paths(refs, parts, feeders, catalog):
    """``{ref: (segments, feeder pin outward)}`` when the group's connections are
    all one-corner, within wire reach and free of each other, else ``None``."""
    reach = WireLabelThresholds().max_wire_span_mm
    paths = {}
    for r in refs:
        f = feeders[r]
        try:
            pin = pin_world_position(parts[r], f["pad"], catalog)
            out = pin_outward_unit(parts[r], f["pad"], catalog)
            host_xy = pin_world_position(parts[f["host"]], f["host_pad"], catalog)
        except Exception:
            return None
        out = (round(out[0]), round(out[1]))
        if abs(pin[0] - host_xy[0]) + abs(pin[1] - host_xy[1]) > reach:
            return None
        segs = _path(pin, out, host_xy, f["host_out"])
        if len(segs) != 2:
            return None
        paths[r] = (segs, out)
    if _conflicts([p[0] for p in paths.values()]):
        return None
    return paths


def _blockers(segs, own, shapes) -> set:
    """Refs whose body or pin keepout the connection enters, as the router tests it."""
    hit = set()
    for ref, (body, tips) in shapes.items():
        if ref in own:
            continue
        if any(segment_enters_bbox_interior(a, b, body) for a, b in segs):
            hit.add(ref)
            continue
        for t in tips:
            box = (t[0] - _PIN_KEEPOUT_MM, t[1] - _PIN_KEEPOUT_MM,
                   t[0] + _PIN_KEEPOUT_MM, t[1] + _PIN_KEEPOUT_MM)
            if any(segment_enters_bbox_interior(a, b, box) for a, b in segs):
                hit.add(ref)
                break
    return hit


def _free(shape, ref, all_segs, shapes, wires) -> bool:
    fp = _footprint(shape)
    near_wire = _grow(fp, _WIRE_CLEAR_MM)
    if any(segment_enters_bbox_interior(a, b, near_wire) for a, b in all_segs):
        return False
    near_part = _grow(fp, _PART_CLEAR_MM)
    if any(segment_enters_bbox_interior(a, b, near_part) for a, b in wires):
        return False
    return not any(_overlap(near_part, _footprint(other))
                   for r, other in shapes.items() if r != ref)


def _step_off(ref, away, parts, catalog, all_segs, shapes, wires):
    """The nearest grid spot where ``ref`` is free, or ``None``."""
    x, y = parts[ref].at_mm
    dirs = [away, (-away[0], -away[1]), (away[1], away[0]), (-away[1], -away[0])]
    for k in range(1, _MAX_STEPS + 1):
        for dx, dy in dirs:
            at = (_snap_grid(x + dx * k * _GRID_MM), _snap_grid(y + dy * k * _GRID_MM))
            shape = _shape(replace(parts[ref], at_mm=at), catalog)
            if shape is not None and _free(shape, ref, all_segs, shapes, wires):
                return at
    return None


def clear_feeder_corridors(parts, circuit, catalog, halves, *, locked=frozenset(),
                           frozen=frozenset(), wires=(), diag=None) -> dict:
    """Move small free parts off the one-corner connections of each feeder group.
    Mutates ``parts`` in place and returns ``{ref: (old_xy, new_xy)}``.

    ``locked`` is ``feeder_order``'s set (a group with a locked feeder or host is
    not a group); ``frozen`` are the parts no pass may move; ``wires`` are the
    template wires already drawn, as ``(a, b)`` pairs."""
    if not FEEDER_CORRIDOR:
        return {}
    feeders = _feeders(parts, circuit, catalog)
    groups = _groups(parts, feeders, catalog, halves, locked)
    if not groups:
        return {}
    todo = []           # (segments, own refs, feeder pin outward, net subject)
    for refs in groups:
        paths = _group_paths(refs, parts, feeders, catalog)
        if paths is None:
            continue
        todo.extend(
            (paths[r][0], {r, feeders[r]["host"]}, paths[r][1], r) for r in refs)
    if not todo:
        return {}
    shapes = {r: s for r in sorted(parts) if (s := _shape(parts[r], catalog)) is not None}
    held = set(frozen) | {r for refs in groups for r in refs}
    held |= {feeders[r]["host"] for refs in groups for r in refs}

    def _movable(ref) -> bool:
        body, tips = shapes[ref]
        return (ref not in held and len(tips) == 2
                and max(body[2] - body[0], body[3] - body[1]) < _SMALL_BODY_MM)

    movers: dict = {}   # ref -> (away, feeder it blocks)
    for segs, own, out, feeder in todo:
        hit = _blockers(segs, own, shapes)
        if not hit or not all(_movable(r) for r in hit):
            continue    # clear already, or something on it cannot move
        for r in sorted(hit):
            movers.setdefault(r, (out, feeder))
    all_segs = [s for segs, _own, _out, _f in todo for s in segs]
    wire_segs = [(w[0], w[1]) for w in wires]
    moved: dict = {}
    for ref in sorted(movers):
        away, feeder = movers[ref]
        old = tuple(parts[ref].at_mm)
        at = _step_off(ref, away, parts, catalog, all_segs, shapes, wire_segs)
        if at is None:
            if diag is not None:
                diag.record(
                    component="placement", subject=ref, decision="kept",
                    rule="feeder_corridor",
                    rationale=(f"{ref} stands on {feeder}'s connection to "
                               f"{feeders[feeder]['host']} and has no free spot within "
                               f"{_MAX_STEPS * _GRID_MM:.2f} mm; left where it is"))
            continue
        parts[ref] = replace(parts[ref], at_mm=at)
        shapes[ref] = _shape(parts[ref], catalog)
        moved[ref] = (old, at)
        if diag is not None:
            diag.record(
                component="placement", subject=ref, decision="moved",
                rule="feeder_corridor",
                rationale=(f"{ref} stood on {feeder}'s connection to "
                           f"{feeders[feeder]['host']}; {old} -> {at}"))
    return moved
