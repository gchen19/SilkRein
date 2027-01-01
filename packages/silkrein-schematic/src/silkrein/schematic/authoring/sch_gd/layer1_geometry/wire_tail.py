"""#546 — take back the wire a pass leaves behind when it vacates a wire end.

Two passes moved what held a wire's end and left the wire where it was, so the sheet
shipped a stub past its last connection (KiCad ERC ``unconnected_wire_endpoint``):

* ``port_label.place_port_labels`` re-poses a single-pin net's label at the cluster
  edge on a new stub from the pin. The guarded label slide had already run that label
  out on a longer stub; the old stub stayed, 10.16 mm past the label's new spot.
* ``wire_cleanup.orthogonalize_wires`` rebuilds the diagonal a cap nudge leaves as an
  L whose first leg runs back over the same net's trunk. Trunk and leg then both end
  at the old corner with nothing else on it, and the merge keeps that end as a tail.

:func:`retract_tail` is called by those passes, at the one point each vacated. It is
not a sweep over the finished sheet: a stub some other pass leaves still shows.
"""
from __future__ import annotations

from collections.abc import Collection
from itertools import pairwise

from ..ir import Geometry, WireSeg
from .foreign_pin_touch import _on_leg

_XY = tuple[float, float]
_EPS = 0.01


def _same(p: _XY, q: _XY) -> bool:
    return abs(p[0] - q[0]) <= _EPS and abs(p[1] - q[1]) <= _EPS


def _held_points(geometry: Geometry, pin_tips: Collection[_XY]) -> list[_XY]:
    """Every point that holds a wire without being a wire: pin tips, label anchors,
    no-connects, and each power glyph's pin, symbol and stub corners."""
    held = [tuple(p) for p in pin_tips]
    held += [tuple(lab.at) for lab in geometry.labels]
    held += [tuple(p) for p in geometry.no_connects]
    for ps in geometry.power_symbols:
        held += [tuple(p) for p in (ps.at, ps.sym_at, ps.flag_at) if p is not None]
        held += [tuple(p) for p in (*ps.stub, *ps.flag_stub)]
    return held


def repose_on_stub(geometry: Geometry, lab, pin: _XY, anchor: _XY,
                   pin_tips: Collection[_XY]) -> None:
    """Move the one label of a single-pin net to ``anchor`` and wire it to its ``pin``.

    When the label leaves a spot off the new stub, the wire it held there is taken
    back (:func:`retract_tail`). If a wire of the net already runs ``pin`` to ``anchor``,
    no second one is drawn over it (#1231), also when the label was at ``anchor`` before."""
    old, lab.at = tuple(lab.at), anchor
    if pin_tips and not _on_leg(old, pin, anchor):
        retract_tail(geometry, lab.net, old, pin_tips)
    drawn = any(w.net == lab.net and ((_same(w.a, pin) and _same(w.b, anchor))
                                      or (_same(w.b, pin) and _same(w.a, anchor)))
                for w in geometry.wires)
    if anchor != tuple(pin) and not drawn:
        geometry.wires.append(WireSeg(a=pin, b=anchor, net=lab.net))


def retract_tail(geometry: Geometry, net: str, at: _XY, pin_tips: Collection[_XY], *,
                 min_wires: int = 1) -> int:
    """Shorten the wires of ``net`` that end at ``at`` back to the first point that
    holds one, when nothing but them is at ``at``. In place; returns wires changed.

    ``at`` is a tail only when every wire touching it is of ``net``, ends there and
    leaves in one direction, and no pin tip, label, glyph, stub or no-connect is on
    it; otherwise nothing changes. The cut stops at the nearest held point or other
    wire's end on the way, so no connection is on the length removed. A wire holding
    nothing at all goes, and its far end is looked at in turn.

    ``pin_tips`` must be the LIVE tips of every netted pin. ``min_wires`` is how many
    wires must run off ``at`` together (2: only where a leg retraced a wire)."""
    held = _held_points(geometry, pin_tips)
    stubs = [leg for ps in geometry.power_symbols
             for pts in (ps.stub, ps.flag_stub) for leg in pairwise(pts)]
    changed = 0
    for _ in range(len(geometry.wires)):
        tail = _tail_wires(geometry, net, at, held, stubs)
        if len(tail) < min_wires:
            break
        (ux, uy), far = _direction(at, tail)
        ids = {id(w) for w, _end, _length in tail}
        stops = held + [p for w in geometry.wires if id(w) not in ids for p in (w.a, w.b)]
        stops += [p for leg in stubs for p in leg]
        # A tail wire's far end may land mid-span on another wire (a T).
        stops += [end for w, end, _length in tail
                  if any(id(o) not in ids and _on_leg(end, o.a, o.b) for o in geometry.wires)
                  or any(_on_leg(end, a, b) for a, b in stubs)]
        reach = [(p[0] - at[0]) * ux + (p[1] - at[1]) * uy
                 for p in stops if _on_leg(p, at, far)]
        cut = min([r for r in reach if r > _EPS],
                  default=max(length for _w, _end, length in tail))
        stop = (at[0] + ux * cut, at[1] + uy * cut)
        stop = next((p for p in stops if _same(p, stop)), stop)
        gone = {id(w) for w, _end, length in tail if length <= cut + _EPS}
        geometry.wires[:] = [w for w in geometry.wires if id(w) not in gone]
        for w, end, _length in tail:
            if id(w) not in gone:
                w.a, w.b = stop, end
        changed += len(tail)
        if len(gone) < len(tail):
            break
        at, min_wires = stop, 1
    return changed


def _tail_wires(geometry, net, at, held, stubs) -> list:
    """``[(wire, far end, length)]`` of the wires whose shared free end is ``at``;
    empty when something holds ``at``."""
    if any(_same(p, at) for p in held) or any(_on_leg(at, a, b) for a, b in stubs):
        return []
    out = []
    for w in geometry.wires:
        if not _on_leg(at, w.a, w.b):
            continue
        end = w.b if _same(w.a, at) else w.a if _same(w.b, at) else None
        if end is None or w.net != net:
            return []
        if not _same(end, at):
            out.append((w, end, abs(end[0] - at[0]) + abs(end[1] - at[1])))
    if not out or any(abs(e[0] - at[0]) > _EPS and abs(e[1] - at[1]) > _EPS for _w, e, _l in out):
        return []                                  # nothing here, or a diagonal
    u, _far = _direction(at, out)
    return out if all(_direction(at, [t])[0] == u for t in out) else []


def _direction(at, tail) -> tuple[_XY, _XY]:
    """The axis unit vector the longest of ``tail`` leaves ``at`` along, and its end."""
    _w, end, _length = max(tail, key=lambda t: t[2])
    dx, dy = end[0] - at[0], end[1] - at[1]
    u = (1.0 if dx > 0 else -1.0, 0.0) if abs(dx) > abs(dy) else (0.0, 1.0 if dy > 0 else -1.0)
    return u, end
