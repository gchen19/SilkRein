"""SR-1651 — a PWR_FLAG does not NAME a net.

Whoever placed it — the SR-319 injection in ``glue._run_once`` or a Layer-2
template marking an external input (opamp_noninverting VIN,
hysteresis_comparator VSENSE, opamp_sallen_key V_IN, window_comparator VREF) —
a net whose only named sheet item is a flag leaves its pin on an anonymous net:
kicad-cli ``pin_not_connected``. The hand fix is a flag PLUS a local label;
:func:`name_flag_only_nets` adds the label when nothing on the sheet names the
net.

Runs in ``_run_once`` AFTER R3's ``_horizontalize_net_labels`` (and after the
port-label tier, which may already name the net): the label is oriented along
its pin's OUTWARD axis — text growing away from the body — and R3 must not
rotate a vertical one back across the pin. KiCad takes a label's text
DIRECTION from ``justify`` at both horizontal and vertical rotations (SR-192), so
a downward label is rot 270 + justify right, a leftward one rot 180 + justify
right.

Anchor (SR-1651 follow-up): the flag's own connection point is the first
candidate, but a label bonded at an IC power-pin tip lays its connection pad
(2.54 mm, ``LABEL_CONNECTION_PAD_MM``) back over that pin's name — a
``label_over_pin_text`` SOFT on every op-amp's V+/V- — and a label beside a
flag can land on the flag's glyph. So every pin tip, every wire end / corner
and every 2.54 mm step along the inside of a straight wire of the net is a
candidate too, each at its outward orientation first (then the horizontal,
then the vertical ones), and the anchor whose label footprint overlaps the
least pin text / power glyph / label / body / annotation / foreign-wire area
wins; ties keep the earlier candidate, i.e. the flag's own point. A label
chosen inside a wire splits that wire there, so its anchor is a wire end for
the internal netlist (which bonds by coincidence) as well as for KiCad.
"""
from __future__ import annotations

import math

from ..sch.bbox_touch import overlap_area
from .ir import LabelGlyph

_PWR_FLAG_LIB = "power:PWR_FLAG"
_GRID_MM = 1.27


_overlap = overlap_area  # SR-2400: the shared, touch-tolerant overlap


_HORIZONTAL = ((0.0, ""), (180.0, "right"))      # text +X, -X
_VERTICAL = ((90.0, ""), (270.0, "right"))        # text -Y (up), +Y (down)


def _orientations(ow) -> list[tuple[float, str]]:
    """``(rotation, justify)`` whose text extends along ``ow`` first, then the
    horizontal ones (R3: gold labels are horizontal), then the vertical ones —
    a flag's glyph stands on one side of its point, so text leaving on the
    other side is the one way to share the point without covering it.
    ``justify`` ``""`` serializes as ``left``."""
    ox, oy = ow
    if abs(ox) >= abs(oy):
        first = _HORIZONTAL[0] if ox > 0 else _HORIZONTAL[1]
    else:
        first = _VERTICAL[0] if oy < 0 else _VERTICAL[1]
    return [first] + [o for o in _HORIZONTAL + _VERTICAL if o != first]


def _on_seg(pt, a, b, tol: float = 1e-3) -> bool:
    (x, y), (ax, ay), (bx, by) = pt, a, b
    if abs(ax - bx) < tol:
        return abs(x - ax) < tol and min(ay, by) - tol <= y <= max(ay, by) + tol
    if abs(ay - by) < tol:
        return abs(y - ay) < tol and min(ax, bx) - tol <= x <= max(ax, bx) + tol
    return False


def _wire_boxes(geometry, at, net=None) -> list:
    """Every wire's scorer box (0.1 mm thick) except the wires bonded at ``at``
    and, when ``net`` is given, the wires OF ``net``.

    SR-1710: the scorer never prices a label over its own net's wire
    (``pair_classify._wire_x_label``: "same-net is legitimate"), but this cost
    did — so the one anchor that cleared the foreign wire (an op-amp V- label
    hanging off the pin's dog-leg, its text running beside the net's own
    vertical wire) cost MORE than the anchors that grazed the foreign one, and
    the label shipped on the graze."""
    out = []
    for w in geometry.wires:
        if _on_seg(at, w.a, w.b):
            continue
        if net is not None and getattr(w, "net", None) == net:
            continue
        x0, x1 = sorted((w.a[0], w.b[0]))
        y0, y1 = sorted((w.a[1], w.b[1]))
        out.append((x0 - 0.05, y0 - 0.05, x1 + 0.05, y1 + 0.05))
    return out


def _interior_points(geometry, net: str, step: float = 2.54) -> list[tuple[tuple, tuple]]:
    """``(point, (1, 0))`` at every ``step`` along the inside of each straight
    wire of ``net`` — a label there is bonded once the wire is split at it."""
    out = []
    for w in geometry.wires:
        if getattr(w, "net", None) != net:
            continue
        (ax, ay), (bx, by) = w.a, w.b
        length = abs(bx - ax) + abs(by - ay)
        if (abs(ax - bx) > 1e-3 and abs(ay - by) > 1e-3) or length < 2 * step - 1e-6:
            continue
        ux, uy = (bx - ax) / length, (by - ay) / length
        k = 1
        while k * step < length - 1e-6:
            out.append(((round(ax + ux * k * step, 4), round(ay + uy * k * step, 4)), (1.0, 0.0)))
            k += 1
    return out


def _grid_half_up(v: float) -> float:
    """``v`` on the 1.27 mm connection grid, a half-step rounded UP — never
    banker's ``round`` (SR-1531: at an exact half-step that is a coin toss)."""
    return round(math.floor(v / _GRID_MM + 0.5) * _GRID_MM, 4)


def _half_step_points(geometry, net: str, taken) -> list[tuple[tuple, tuple]]:
    """``(point, (1, 0))`` at every 1.27 mm grid step inside each straight wire
    of ``net`` that :func:`_interior_points` (2.54 mm pitch, wires of 5.08 mm
    or more) does not already offer.

    SR-1710: a net wire with a FOREIGN wire running parallel one grid step
    (1.27 mm) beside it leaves every 2.54 mm candidate grazing that wire — the
    label's text (or its connection pad) is wider than the 1.27 mm corridor.
    The way out is usually the net's SHORT perpendicular wire (an op-amp V-
    pin's 3.81 mm dog-leg), which the 2.54 mm pitch never sampled: one grid
    step along it moves the label off the corridor. Appended after every older
    candidate, so a tie still keeps the earlier anchor and a sheet that had a
    clean spot is unchanged."""
    seen = {(round(p[0], 3), round(p[1], 3)) for p in taken}
    out = []
    for w in geometry.wires:
        if getattr(w, "net", None) != net:
            continue
        (ax, ay), (bx, by) = w.a, w.b
        if abs(ax - bx) > 1e-3 and abs(ay - by) > 1e-3:
            continue
        length = abs(bx - ax) + abs(by - ay)
        ux, uy = (bx - ax) / max(length, 1e-9), (by - ay) / max(length, 1e-9)
        k = 1
        while k * _GRID_MM < length - 1e-6:
            p = (_grid_half_up(ax + ux * k * _GRID_MM), _grid_half_up(ay + uy * k * _GRID_MM))
            key = (round(p[0], 3), round(p[1], 3))
            if key not in seen and _on_seg(p, w.a, w.b) and not any(
                    abs(p[0] - e[0]) + abs(p[1] - e[1]) < 1e-3 for e in (w.a, w.b)):
                seen.add(key)
                out.append((p, (1.0, 0.0)))
            k += 1
    return out


def _split_wire_at(geometry, net: str, at) -> None:
    """Split the ``net`` wire whose inside ``at`` lies on, so ``at`` is an end."""
    from dataclasses import replace
    for i, w in enumerate(geometry.wires):
        if getattr(w, "net", None) != net or not _on_seg(at, w.a, w.b):
            continue
        if any(abs(at[0] - e[0]) + abs(at[1] - e[1]) < 1e-3 for e in (w.a, w.b)):
            return
        geometry.wires[i:i + 1] = [replace(w, b=at), replace(w, a=at)]
        return


def _wire_points(geometry, net: str, tips: set) -> list[tuple[tuple, tuple]]:
    """``(point, outward)`` for each distinct wire end / corner of ``net`` that
    is not a pin tip. A dead end's outward continues its wire; a point shared by
    two or more of the net's wires gets ``(1, 0)`` (every orientation is tried
    anyway — this only orders the ties)."""
    ends: dict = {}
    for w in geometry.wires:
        if getattr(w, "net", None) != net:
            continue
        for p, q in ((w.a, w.b), (w.b, w.a)):
            key = (round(p[0], 3), round(p[1], 3))
            ends.setdefault(key, []).append((p, q))
    out = []
    for key in sorted(ends):
        if key in tips:
            continue
        segs = ends[key]
        p, q = segs[0]
        ow = (1.0, 0.0)
        if len(segs) == 1:
            dx, dy = p[0] - q[0], p[1] - q[1]
            if abs(dx) >= abs(dy):
                ow = (1.0 if dx > 0 else -1.0, 0.0)
            else:
                ow = (0.0, 1.0 if dy > 0 else -1.0)
        out.append((p, ow))
    return out


def _emitted_flag_rot(ps, at, parts, catalog, geometry) -> int:
    """The rotation the serializer will DRAW ``ps``'s PWR_FLAG at.

    SR-1710: the placer dispatches a glyph's rotation from its net's rail glyph
    (``power_symbol_for(net) or GND``), and the serializer's SR-1632 re-face
    (:func:`glyph_reface.repair_glyph_drawn_into_own_body`) turns a stubless
    PWR_FLAG that rotation draws INTO its own part. Pricing the label against
    the pre-re-face box (window_comparator's VREF: the diamond pointing down
    into R1) costs a spot the shipped flag then covers. Asking the repair
    itself keeps the two frames on one answer."""
    rot = round(getattr(ps, "rotation", 0) or 0) % 360
    if parts is None or catalog is None:
        return rot
    try:
        from .glyph_reface import repair_glyph_drawn_into_own_body
        return int(repair_glyph_drawn_into_own_body(
            _PWR_FLAG_LIB, ps, at, rot, parts, catalog, geometry)) % 360
    except Exception:
        return rot


def _obstacles(geometry, parts, catalog, ref_bboxes, skip=None) -> list:
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations
    from .layer1_geometry.port_label import annotation_zones_by_ref, pin_text_zones_by_pad
    from .layer1_geometry.wire_label import _glyph_justify, _label_bbox
    from .occupancy import power_symbol_bbox
    hex_nets = getattr(geometry, "hex_label_nets", frozenset())
    obs = list((ref_bboxes or {}).values())
    for ps in geometry.power_symbols:
        if ps is skip:
            continue
        at = ps.sym_at if ps.sym_at is not None else ps.at
        rot = round(getattr(ps, "rotation", 0) or 0) % 360
        try:
            if getattr(ps, "lib", None) == _PWR_FLAG_LIB:
                tab = bboxes_for_power_symbol_rotations(ps.net, at, lib_id=_PWR_FLAG_LIB)
                rot = _emitted_flag_rot(ps, at, parts, catalog, geometry)
                obs.append(tab.get(rot, tab[0]))
            else:
                obs.append(power_symbol_bbox(ps.net, at, rotation=rot))
            if getattr(ps, "flag_at", None) is not None:     # its de-stacked flag
                tab = bboxes_for_power_symbol_rotations(ps.net, ps.flag_at,
                                                        lib_id=_PWR_FLAG_LIB)
                obs.append(tab[0])
        except Exception:
            pass
    obs.extend(_label_bbox(o.net, o.at, round(o.rotation) % 360, _glyph_justify(o),
                           hex_nets) for o in geometry.labels)
    if parts is not None and catalog is not None:
        try:
            obs.extend(pin_text_zones_by_pad(parts, catalog).values())
            for boxes in annotation_zones_by_ref(parts, catalog).values():
                obs.extend(boxes)            # per ref: (Reference box, Value box)
        except Exception:
            pass
    return obs


def _candidates(geometry, ps, pins, pin_outward) -> list:
    """Label anchors for ``ps``'s net, in tie-break order: the flag's point,
    each pin tip, each wire end / corner, then each 2.54 mm step inside a wire."""
    ref, pad, _xy = pins[0]
    flag_at = ps.sym_at if ps.sym_at is not None else ps.at
    cands = [(flag_at, pin_outward(ref, pad), f"{ref}.{pad} flag")]
    cands += [(xy, pin_outward(r, p), f"{r}.{p}") for r, p, xy in pins]
    tips = {(round(xy[0], 3), round(xy[1], 3)) for _r, _p, xy in pins}
    cands += [(xy, ow, "wire point") for xy, ow in _wire_points(geometry, ps.net, tips)]
    inside = _interior_points(geometry, ps.net)
    cands += [(xy, ow, "wire inside") for xy, ow in inside]
    taken = [c[0] for c in cands]
    cands += [(xy, ow, "wire inside") for xy, ow in _half_step_points(geometry, ps.net, taken)]
    return cands


def _best_anchor(geometry, net, cands, obs, hex_nets):
    """``(cost, at, rot, justify, why)`` of the cheapest label over ``cands``;
    ties keep the earlier candidate / orientation."""
    from .layer1_geometry.wire_label import _label_bbox
    best = None
    for at, ow, why in cands:
        here = obs + _wire_boxes(geometry, at, net)
        for rot, just in _orientations(ow):
            bb = _label_bbox(net, at, round(rot), just or "left", hex_nets)
            cost = sum(_overlap(bb, o) for o in here)
            if best is None or cost < best[0] - 1e-9:
                best = (cost, at, rot, just, why)
    return best


def _near(p, q, tol: float = 1e-3) -> bool:
    return abs(p[0] - q[0]) + abs(p[1] - q[1]) < tol


def _stub_plan(ps, pins, pin_outward):
    """``(tip, outward, mid, end, rot, flag_box, stub_box)`` for a stubless
    PWR_FLAG coincident on one of ``pins``' tips with a clean axis-aligned
    outward, or None. The stub runs two grid steps out (2.54 mm) and the glyph
    stands at its end, facing away from the pin."""
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations

    flag_pt = ps.sym_at if ps.sym_at is not None else ps.at
    tip = next(((r, pad, xy) for r, pad, xy in pins if _near(xy, flag_pt)), None)
    if (tip is None or getattr(ps, "flag_at", None) is not None
            or not _near(ps.at, flag_pt)
            or [p for p in (getattr(ps, "stub", None) or []) if not _near(p, flag_pt)]):
        return None
    ref, pad, xy = tip
    try:
        ow = pin_outward(ref, pad)
        if ow is None or (abs(ow[0]) > 1e-6) == (abs(ow[1]) > 1e-6):
            return None                           # not a clean axis-aligned pin
        ox = 0.0 if abs(ow[0]) < 1e-6 else math.copysign(1.0, ow[0])
        oy = 0.0 if abs(ow[1]) < 1e-6 else math.copysign(1.0, ow[1])
        mid = (_grid_half_up(xy[0] + ox * _GRID_MM), _grid_half_up(xy[1] + oy * _GRID_MM))
        end = (_grid_half_up(xy[0] + ox * 2 * _GRID_MM),
               _grid_half_up(xy[1] + oy * 2 * _GRID_MM))
        tab = bboxes_for_power_symbol_rotations(ps.net, end, lib_id=_PWR_FLAG_LIB)
    except Exception:
        return None

    def _reach(k):
        b = tab[k]
        return ((b[0] + b[2]) / 2 - end[0]) * ox + ((b[1] + b[3]) / 2 - end[1]) * oy

    rot = max(sorted(tab), key=_reach)            # the glyph stands away from the pin
    # The stub's box starts just off the tip, so the pin it leaves is not "hit".
    sx0, sx1 = sorted((xy[0] + ox * 0.1, end[0]))
    sy0, sy1 = sorted((xy[1] + oy * 0.1, end[1]))
    stub_box = (sx0 - 0.05, sy0 - 0.05, sx1 + 0.05, sy1 + 0.05)
    return xy, ow, mid, end, rot, tab[rot], stub_box


def _stub_lands_clear(geometry, ps, plan, circuit, pin_xy, parts, catalog,
                      ref_bboxes) -> bool:
    """The stub and the moved glyph touch no body, glyph, label, pin text,
    annotation or foreign wire, and cover no foreign pin tip."""
    xy, _ow, _mid, _end, _rot, flag_box, stub_box = plan
    boxes = (flag_box, stub_box)
    clear_of = (_obstacles(geometry, parts, catalog, ref_bboxes, skip=ps)
                + _wire_boxes(geometry, xy, ps.net))
    if any(_overlap(b, o) > 1e-9 for b in boxes for o in clear_of):
        return False
    tips = [pin_xy(r, p) for net in (getattr(circuit, "nets", ()) or ())
            if net.name != ps.net for r, p in net.nodes]
    return not any(t is not None and b[0] <= t[0] <= b[2] and b[1] <= t[1] <= b[3]
                   for t in tips for b in boxes)


def _try_flag_stub(geometry, ps, pins, pin_outward, circuit, pin_xy,
                   parts, catalog, ref_bboxes, hex_nets, best):
    """SR-1710 stub lever: a PWR_FLAG coincident on a pin tip leaves its net's
    label no point of its own — window_comparator's VREF is ONE pin (R1.1)
    with the flag on the tip, so every label orientation there touches the
    flag's stem or diamond. Give the flag a short wire stub (2.54 mm, two grid
    steps) straight out along the pin's outward axis, stand it at the stub's
    end facing outward, and offer the label the stub's root and its one grid
    step inside.

    Taken only when it is strictly cheaper than ``best`` (the no-stub pick)
    AND the stub plus the moved glyph land on nothing (:func:`_stub_lands_clear`).
    Otherwise ``ps`` is left exactly as it was and ``best`` is returned."""
    plan = _stub_plan(ps, pins, pin_outward)
    if plan is None or not _stub_lands_clear(geometry, ps, plan, circuit, pin_xy,
                                             parts, catalog, ref_bboxes):
        return best
    xy, ow, mid, end, rot, _fb, _sb = plan
    saved = (ps.sym_at, list(ps.stub or []), ps.rotation)
    ps.sym_at, ps.stub, ps.rotation = end, [xy, end], float(rot)
    obs = _obstacles(geometry, parts, catalog, ref_bboxes)
    cands = [(xy, ow, "stub root"), (mid, ow, "stub")]
    cands += [c for c in _candidates(geometry, ps, pins, pin_outward)[1:]
              if not _near(c[0], xy)]
    stubbed = _best_anchor(geometry, ps.net, cands, obs, hex_nets)
    if stubbed[0] < best[0] - 1e-9:
        if stubbed[4] == "stub":
            ps.stub = [xy, mid, end]               # the label's anchor is a wire end
        return stubbed
    ps.sym_at, ps.stub, ps.rotation = saved
    return best


def name_flag_only_nets(geometry, circuit, pin_xy, pin_outward, diag=None,
                        parts=None, catalog=None, ref_bboxes=None) -> None:
    """Append a local label (in place, to ``geometry.labels``) for every net whose
    only named sheet item is a ``power:PWR_FLAG``.

    ``pin_xy(ref, pad)`` / ``pin_outward(ref, pad)`` are ``_run_once``'s pin
    resolvers; ``parts`` / ``catalog`` / ``ref_bboxes`` feed the anchor choice
    (without them only labels, glyphs and wires are costed).
    ``diag`` (optional) records one ``flag_needs_a_name`` decision per label.
    """
    hex_nets = getattr(geometry, "hex_label_nets", frozenset())
    named = {getattr(lab, "net", None) for lab in geometry.labels}
    named |= {ps.net for ps in geometry.power_symbols
              if getattr(ps, "lib", None) != _PWR_FLAG_LIB}
    for ps in list(geometry.power_symbols):
        if getattr(ps, "lib", None) != _PWR_FLAG_LIB or ps.net in named:
            continue
        net_obj = next((n for n in circuit.nets if n.name == ps.net), None)
        if net_obj is None:
            continue
        pins = [(r, pad, pin_xy(r, pad)) for r, pad in net_obj.nodes
                if pin_xy(r, pad) is not None]
        if not pins:
            continue
        obs = _obstacles(geometry, parts, catalog, ref_bboxes)
        best = _best_anchor(geometry, ps.net, _candidates(geometry, ps, pins, pin_outward),
                            obs, hex_nets)
        if best[0] > 1e-9:
            best = _try_flag_stub(geometry, ps, pins, pin_outward, circuit, pin_xy,
                                  parts, catalog, ref_bboxes, hex_nets, best)
        cost, at, rot, just, why = best
        if why == "wire inside":
            _split_wire_at(geometry, ps.net, at)
        geometry.labels.append(LabelGlyph(at=at, net=ps.net, rotation=rot, justify=just))
        # Provenance (SR-1651 follow-up): this is a REPAIR label, not a port label.
        # ``_dropped_port_nets`` — the port_labels lever's trigger — counts a net
        # as no longer dropped once ANY label names it, so without this the repair
        # silently disarms that lever: measured on opamp_buffer,
        # opamp_differentiator and transimpedance_amp, whose production pick lost
        # ``port_labels`` and shipped a worse sheet (a HARD on the differentiator).
        geometry.flag_named_nets = frozenset(geometry.flag_named_nets) | {ps.net}
        named.add(ps.net)
        if diag is not None:
            diag.record(component="pwr_flag", subject=ps.net, decision="named",
                        rule="flag_needs_a_name",
                        rationale=f"PWR_FLAG-only net named at {why} rot {rot:g} "
                                  f"(overlap {cost:.2f} mm²)")
