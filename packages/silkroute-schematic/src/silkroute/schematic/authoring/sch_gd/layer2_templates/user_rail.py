"""Spec ``draw`` ``rail`` entry — draw a net as one straight trunk with a tap
from each pin, through parts that already stand where they will ship (#442).

A reference-design template (#437) puts every part where the datasheet figure
puts it, but its connections were still left to the generic router, which
labels any net with more than three pins (``max_wire_fanout``) and so labelled
exactly the rails the figure draws — VIN across the input caps, VOUT across the
output caps, the FB node. A ``rail`` entry says *draw this net*::

    "draw": [{"rail": "VIN"}, {"rail": "VOUT", "axis": "h"}]

The engine looks for a COMB: one horizontal (``axis: "h"``) or vertical
(``"v"``) trunk, and from each of the net's pin tips a tap that leaves the pin
along its own outward direction and turns at most once onto the trunk. The
trunk's coordinate is searched (each pin row or column, then grid steps out
past the group) unless ``at_mm`` fixes it. Of the clean combs, the shortest
is drawn; each bend counts as two pin pitches of wire. The trunk is split at
every tap, so each pin and each tap meets the rail at a wire END.

A comb is CLEAN when no segment of it

* runs through the interior of any part's body;
* touches any pin line (tip to body edge) other than at the tip of a pin on
  the rail's own net, where its tap starts — so it neither shorts a foreign
  pin nor runs along its own;
* touches a wire an earlier emission drew;

and when no trunk point takes taps from both sides (a 4-way junction).

Contracts, the same as the rest of ``draw``:

* **Only parts that stand still.** Every part on the net must be pinned
  (``sch_at_mm``, #405) or posed by an earlier ``draw`` entry or motif in this
  pass. A rail through a part the solver still moves would be drawn where the
  part was.
* **All or nothing.** The rail reaches every pin of the net, and the net is
  claimed (``handled_nets``) so the router does not label it as well. A net
  with no clean comb is declined with the reason, and the router owns it as
  before — never a partial rail.
* **Named at an end.** The rail carries its net's name at one end of the
  trunk, text pointing away from it, when that spot is clear; otherwise the
  naming pass names it like any wired net. Mid-trunk, a label's text would lie
  along its own wire (``label_struck_by_own_wire``).
* **Not a detour.** The best clean comb is still declined when its wire is
  longer than 1.5x its pins' half-perimeter plus two pitches per pin -- a loop
  round the parts reads worse than the labels it would replace.
* **Not a power rail.** A net drawn with power symbols (``GND``, ``+3V3``)
  keeps them; a rail entry on one declines.
* **Default-absent ⇒ byte-identical.** No ``rail`` entry, no code here runs.
"""
from __future__ import annotations

import dataclasses
import itertools

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _GRID_MM, _bbox_interior_hit, _emitted_pads, _lib_id
from ..draw_keys import _INTERNAL_KEYS, RAIL_KEYS
from ..ir import LabelGlyph, LocalLayout, WireSeg

_XY = tuple[float, float]
_EPS = 1e-6
_PITCH = 2.54
#: how far past the outermost pin a searched trunk may stand, in pitches
_TRUNK_REACH = 8
#: stub lengths tried for a pin whose outward axis is parallel to the trunk
_STUBS = (_PITCH, 2 * _PITCH, 3 * _PITCH)
#: cost of one bend, in mm of wire
_BEND_MM = 2 * _PITCH
#: a rail longer than this many times its pins' half-perimeter (plus two pitches
#: per pin for the taps) is declined: past that a label reads better than a loop
#: round the parts (measured: a 244 mm SW rail round a 22-pin connector strip)
_MAX_STRETCH = 1.5



def is_rail_entry(entry) -> bool:
    return isinstance(entry, dict) and "rail" in entry


def rail_keys_error(entry: dict) -> str | None:
    bad = sorted(str(k) for k in entry if k not in RAIL_KEYS and k not in _INTERNAL_KEYS)
    if bad:
        return f"unknown key(s) {bad} on a 'rail' entry; valid: {sorted(RAIL_KEYS)}"
    if not isinstance(entry.get("rail"), str) or not entry["rail"].strip():
        return "'rail' names a net: a non-empty string"
    if entry.get("axis") not in (None, "h", "v"):
        return f"'axis' is 'h' or 'v', not {entry.get('axis')!r}"
    at = entry.get("at_mm")
    if at is not None and (isinstance(at, bool) or not isinstance(at, (int, float))):
        return f"'at_mm' is the trunk's y (axis h) or x (axis v) in mm, not {at!r}"
    if at is not None and entry.get("axis") is None:
        return "'at_mm' needs 'axis': it is a y for 'h' and an x for 'v'"
    return None


# -- geometry ----------------------------------------------------------------

def _r(p) -> _XY:
    return (round(float(p[0]), 4), round(float(p[1]), 4))


def _part_now(ctx, ref):
    """The part as it stands in this pass (an earlier emission's pose wins)."""
    part = ctx.part_at.get(ref)
    pose = (getattr(ctx, "placed_so_far", None) or {}).get(ref)
    if part is not None and pose is not None:
        part = dataclasses.replace(part, at_mm=pose[0], rotation_deg=pose[1])
    return part


def _pin_lines(ctx, pin_net) -> list[tuple[_XY, _XY, str]]:
    """``(tip, root, net)`` for every drawn pin of every part; ``net`` is ``""``
    for an unconnected pin."""
    out = []
    for ref in ctx.part_at:
        part = _part_now(ctx, ref)
        try:
            bx0, by0, bx1, by1 = body_world_bbox(part, _lib_id(part), ctx.catalog)
            pads = _emitted_pads(part, ctx.catalog)
        except Exception:
            continue
        for pad in pads:
            try:
                tx, ty = pin_world_position(part, str(pad), ctx.catalog)
            except Exception:
                continue
            if tx > bx1 + _EPS:
                root = (bx1, ty)
            elif tx < bx0 - _EPS:
                root = (bx0, ty)
            elif ty > by1 + _EPS:
                root = (tx, by1)
            elif ty < by0 - _EPS:
                root = (tx, by0)
            else:
                root = (tx, ty)
            out.append((_r((tx, ty)), _r(root), pin_net.get((str(ref), str(pad)), "")))
    return out


def _bodies(ctx) -> list[tuple[float, float, float, float]]:
    out = []
    for ref in ctx.part_at:
        part = _part_now(ctx, ref)
        try:
            out.append(body_world_bbox(part, _lib_id(part), ctx.catalog))
        except Exception:
            continue
    return out


def _on_seg(p, a, b) -> bool:
    return (min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
            and abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) < _EPS)


def _touch(a, b, c, d) -> bool:
    """Do segments a-b and c-d share any point (crossing, T, overlap)?"""
    def orient(o, u, v):
        return (u[0] - o[0]) * (v[1] - o[1]) - (u[1] - o[1]) * (v[0] - o[0])
    d1, d2, d3, d4 = orient(c, d, a), orient(c, d, b), orient(a, b, c), orient(a, b, d)
    if ((d1 > _EPS and d2 < -_EPS) or (d1 < -_EPS and d2 > _EPS)) and \
            ((d3 > _EPS and d4 < -_EPS) or (d3 < -_EPS and d4 > _EPS)):
        return True
    return (_on_seg(a, c, d) or _on_seg(b, c, d) or _on_seg(c, a, b) or _on_seg(d, a, b))


@dataclasses.dataclass
class _Obstacles:
    bodies: list
    pin_lines: list          # (tip, root, net)
    wires: list              # (a, b)

    def seg_error(self, a: _XY, b: _XY, net: str, own_tips: set) -> str | None:
        if a == b:
            return None
        for bb in self.bodies:
            if _bbox_interior_hit((a, b), bb):
                return f"a rail segment {a}->{b} runs through a part body"
        for tip, root, pnet in self.pin_lines:
            if not _touch(a, b, tip, root):
                continue
            # the one allowed contact: the segment ENDS at the tip of an own-net
            # pin and leaves it outward (it touches the line at the tip only)
            if (pnet == net and tip in own_tips and _on_seg(tip, a, b)
                    and not _on_seg(root, a, b) and not _interior_overlap(a, b, tip, root)):
                continue
            if pnet == net:
                return f"a rail segment {a}->{b} runs along or across its own pin at {tip}"
            return f"a rail segment {a}->{b} touches the pin at {tip} on net {pnet or '(none)'}"
        for wa, wb in self.wires:
            if _touch(a, b, wa, wb):
                return f"a rail segment {a}->{b} touches a wire already drawn ({wa}->{wb})"
        return None


def _interior_overlap(a, b, p, q) -> bool:
    """Collinear segments a-b and p-q overlap along more than a point."""
    if not (_on_seg(p, a, b) or _on_seg(q, a, b) or _on_seg(a, p, q) or _on_seg(b, p, q)):
        return False
    pts = sorted({_r(x) for x in (a, b, p, q) if _on_seg(x, a, b) and _on_seg(x, p, q)})
    return len(pts) >= 2


# -- the search --------------------------------------------------------------

def _tap(tip: _XY, out: _XY, axis: str, c: float, stub: float):
    """The tap from ``tip`` onto trunk ``c``: ``(points, foot)`` or ``None`` when the
    pin faces away from the trunk."""
    ox, oy = out
    along = 1 if axis == "h" else 0          # coordinate the trunk fixes
    perp_out = oy if axis == "h" else ox     # pin's outward component toward the trunk
    gap = c - tip[along]
    if abs(perp_out) > 0.5:                  # the pin points across the trunk
        if abs(gap) < _EPS:
            return [tip], tip
        if (gap > 0) != (perp_out > 0):
            return None
        foot = (tip[0], c) if axis == "h" else (c, tip[1])
        return [tip, foot], foot
    if abs(gap) < _EPS:                      # pin parallel to the trunk, on its line
        return [tip], tip
    knee = (tip[0] + ox * stub, tip[1] + oy * stub)
    foot = (knee[0], c) if axis == "h" else (c, knee[1])
    return [tip, knee, foot], foot


def _comb(tips, axis, c, net, obs: _Obstacles):
    """``(cost, segments)`` of the best clean comb on trunk ``c``, or a reason."""
    own = {t for t, _o in tips}
    segs: list[tuple[_XY, _XY]] = []
    feet: dict[_XY, set] = {}
    cost = 0.0
    along = 0 if axis == "h" else 1
    for tip, out in tips:
        best, why = None, None
        stubs = _STUBS if abs(out[1 if axis == "h" else 0]) < 0.5 else (0.0,)
        for stub in stubs:
            got = _tap(tip, out, axis, c, stub)
            if got is None:
                why = f"the pin at {tip} faces away from the trunk"
                break
            pts, foot = got
            pts = [_r(p) for p in pts]
            tap = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1) if pts[i] != pts[i + 1]]
            err = next((e for e in (obs.seg_error(a, b, net, own) for a, b in tap) if e), None)
            if err:
                why = err
                continue
            length = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in tap)
            best = (tap, _r(foot), length + _BEND_MM * max(0, len(tap) - 1))
            break
        if best is None:
            return None, why
        tap, foot, tcost = best
        segs.extend(tap)
        cost += tcost
        side = 0 if not tap else (1 if (tap[-1][0][1 - along] < c) else -1)
        feet.setdefault(foot, set()).add(side)
    xs = sorted(f[along] for f in feet)
    if len(feet) < 2 and not segs:
        return None, "the net has fewer than two distinct pin tips"
    lo, hi = xs[0], xs[-1]
    for f, sides in feet.items():
        interior = lo + _EPS < f[along] < hi - _EPS
        if interior and {1, -1} <= sides:
            return None, f"taps reach the trunk from both sides at {f} (a 4-way junction)"
    stops = sorted(set(xs))
    for u, v in itertools.pairwise(stops):
        a = _r((u, c) if axis == "h" else (c, u))
        b = _r((v, c) if axis == "h" else (c, v))
        err = obs.seg_error(a, b, net, own)
        if err:
            return None, err
        segs.append((a, b))
        cost += v - u
    return (cost, segs), None


def _candidates(tips, axis, entry) -> list[float]:
    if entry.get("at_mm") is not None:
        return [float(entry["at_mm"])]
    k = 1 if axis == "h" else 0
    vals = sorted({round(t[k], 4) for t, _o in tips})
    out = list(vals)
    for n in range(1, _TRUNK_REACH + 1):
        out += [round(vals[0] - n * _PITCH, 4), round(vals[-1] + n * _PITCH, 4)]
    lo, hi = vals[0], vals[-1]
    step = _GRID_MM * 2
    v = lo + step
    while v < hi - _EPS:
        out.append(round(v, 4))
        v += step
    return list(dict.fromkeys(out))


def _refusal(ctx, name: str, net) -> str | None:
    """Why ``net`` cannot carry a rail at all, before any geometry, or ``None``."""
    from ...sch.power_symbols import power_symbol_for
    if net is None:
        return f"no net named {name!r} in the spec"
    if power_symbol_for(name):
        return (f"{name!r} is drawn with power symbols; a rail entry draws a "
                "signal net (its power symbols already name the rail)")
    if any(getattr(w, "net", None) == name for w in getattr(ctx, "wires_so_far", ()) or ()):
        return f"{name!r} is already drawn by an earlier motif or draw entry"
    posed = getattr(ctx, "placed_so_far", None) or {}
    loose = sorted({str(r) for r, _p in net.nodes
                    if str(r) not in posed
                    and getattr(ctx.part_at.get(str(r)), "sch_at_mm", None) is None})
    if loose:
        return (f"{loose} not pinned (sch_at_mm) or posed: a rail is only drawn "
                "through parts that stay where they stand")
    return None


def _net_tips(ctx, net) -> tuple[dict[_XY, tuple[int, int]] | None, str]:
    """``{tip: outward}`` for the net's distinct pin tips (stacked pins count once)."""
    tips: dict[_XY, tuple[int, int]] = {}
    for r, p in net.nodes:
        part = _part_now(ctx, str(r))
        if part is None:
            return None, f"{r} is not on this sheet"
        try:
            tip = _r(pin_world_position(part, str(p), ctx.catalog))
            out = pin_outward_unit(part, str(p), ctx.catalog)
        except Exception as exc:
            return None, f"cannot resolve pin {r}.{p}: {exc}"
        tips.setdefault(tip, (round(out[0]), round(out[1])))
    if len(tips) < 2:
        return None, f"{net.name!r} has fewer than two distinct pin tips"
    return tips, ""


def _stretch_cap(tip_list) -> float:
    xs = [t[0] for t, _o in tip_list]
    ys = [t[1] for t, _o in tip_list]
    return _MAX_STRETCH * ((max(xs) - min(xs)) + (max(ys) - min(ys))) + 2 * _PITCH * len(tip_list)


def _box_hit(bb, a, b) -> bool:
    """Does segment a-b enter box ``bb`` (edges included)?"""
    lo_x, hi_x = sorted((a[0], b[0]))
    lo_y, hi_y = sorted((a[1], b[1]))
    return lo_x <= bb[2] and hi_x >= bb[0] and lo_y <= bb[3] and hi_y >= bb[1]


def _end_label(name: str, segs, axis: str, c: float, obs: _Obstacles,
               own: set) -> tuple[LabelGlyph | None, tuple | None]:
    """The rail's name at a trunk END, its text pointing away from the rail (the
    pose ``label_struck_by_own_wire`` never reports), and the stub that carries
    it there (``None`` when the name sits on the end itself).

    Tried at each end, on the end and then one and two pitches out along a
    stub. A spot is taken when the stub is clean (as any rail segment) and the
    label footprint -- sized as a global label, the larger glyph -- touches no
    body, pin line, earlier wire, or segment of this rail. ``(None, None)`` when
    nothing is clear: the router's naming pass then names the net, as it names
    any wired net."""
    from ..layer1_geometry.wire_label import _label_bbox
    from ..occupancy import justify_for_label_outward, rotation_for_label_outward
    along = 0 if axis == "h" else 1
    pts = sorted({p for seg in segs for p in seg if abs(p[1 - along] - c) < _EPS},
                 key=lambda p: p[along])
    if not pts:
        return None, None
    ends = [(pts[0], (-1, 0)), (pts[-1], (1, 0))]
    if axis == "v":                    # labels end horizontal: read sideways off the end
        ends = [(pts[0], (1, 0)), (pts[0], (-1, 0)), (pts[-1], (1, 0)), (pts[-1], (-1, 0))]
    for ext in (0.0, _PITCH, 2 * _PITCH):
        for end, out in ends:
            at = _r((end[0] + out[0] * ext, end[1] + out[1] * ext))
            stub = (end, at) if ext else None
            if stub and (obs.seg_error(end, at, name, own)
                         or any(_touch(end, at, p, q) for p, q in segs if end not in (p, q))):
                continue
            rot, just = rotation_for_label_outward(out), justify_for_label_outward(out)
            try:
                bb = _label_bbox(name, at, rot, just, hex_nets=(name,))
            except Exception:
                continue
            if (any(_overlap(bb, b) for b in obs.bodies)
                    or any(_box_hit(bb, t, r) for t, r, _n in obs.pin_lines)
                    or any(_box_hit(bb, p, q) for p, q in obs.wires)
                    or any(_box_hit(bb, p, q) for p, q in segs if at not in (p, q))):
                continue
            return LabelGlyph(at=at, net=name, rotation=rot, justify=just), stub
    return None, None


def _overlap(a, b) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def plan_rail(ctx, entry, pin_net) -> tuple[list[WireSeg] | None, str, LabelGlyph | None]:
    """The rail's wires, a rationale and its end label (or ``None``); or
    ``(None, reason, None)``."""
    name = entry["rail"].strip()
    net = next((n for n in getattr(ctx.circuit, "nets", []) or [] if n.name == name), None)
    why = _refusal(ctx, name, net)
    if why:
        return None, why, None
    tips, why = _net_tips(ctx, net)
    if tips is None:
        return None, why, None
    tip_list = sorted(tips.items())
    obs = _Obstacles(_bodies(ctx), _pin_lines(ctx, pin_net),
                     [(_r(w.a), _r(w.b)) for w in getattr(ctx, "wires_so_far", ()) or ()])
    axes = [entry["axis"]] if entry.get("axis") else ["h", "v"]
    best, last_why = None, "no trunk position was tried"
    for axis in axes:
        for c in _candidates(tip_list, axis, entry):
            got, why = _comb(tip_list, axis, c, name, obs)
            if got is None:
                last_why = why
            elif best is None or got[0] < best[0] - _EPS:
                best = (got[0], got[1], axis, c)
    if best is None:
        return None, f"no clean rail for {name!r}: {last_why}", None
    cost, segs, axis, c = best
    cap = _stretch_cap(tip_list)
    length = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in segs)
    if length > cap + _EPS:
        why = (f"the cleanest rail for {name!r} is {length:.1f} mm, over the "
               f"{cap:.1f} mm a rail may stretch to for these pins: a label reads better")
        return None, why, None
    label, stub = _end_label(name, segs, axis, c, obs, {t for t, _o in tip_list})
    if stub:
        segs = [*segs, stub]
    wires = [WireSeg(a=a, b=b, net=name) for a, b in segs]
    return wires, (f"rail {name} on {'y' if axis == 'h' else 'x'}={c:g} "
                   f"({len(tips)} pin tips, {len(wires)} segments, {cost:.1f} mm; "
                   + (f"named at its end {label.at}" if label else "no clear end for its name")
                   + ")"), label


def emit_rail(ctx, idx: int, entry: dict, pin_net: dict) -> LocalLayout:
    """One ``rail`` entry as a Layer-2 emission (claims the net) or a decline
    (an empty emission and a ``declined`` record)."""
    wires, why, label = plan_rail(ctx, entry, pin_net)
    if ctx.diag is not None:
        ctx.diag.record(component="user_pose", subject=f"draw[{idx}]",
                        decision="posed" if wires else "declined",
                        rule="spec_draw_rail", rationale=why,
                        features={"placed": {}, "adopted": {},
                                  "claimed": [entry["rail"].strip()] if wires else []})
    if not wires:
        return LocalLayout()
    return LocalLayout(wires=wires, labels=[label] if label else [],
                       handled_nets=frozenset({entry["rail"].strip()}))
