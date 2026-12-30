"""SR-2167 — turn a coincident PWR_FLAG off its own rail glyph's ink.

When ``_place_flags`` cannot de-stack a net's driver flag onto a clear lateral
stub (a busy node, a dense pin bank, or the sheet-wide revert), the serializer
falls back to emitting the flag COINCIDENT with the glyph it rides, at rot 0.
A rot-0 PWR_FLAG grows UP from its anchor. So does a rot-0 rail arrow (+3V3,
VCC, VDD, ...) and a rot-180 GND, and when the two share an anchor and a
direction the flag's diamond is drawn straight over the arrow / triangle: the
mark reads as a smudge (13 such stacks in 13 of the 101 goldens at the time of
writing, ``boot_strap_pullup``'s +3V3 and ``four_sided_chip``'s upward GND
among them).

Since #915 this is the LAST resort: :mod:`.flag_own_place` first looks for a place of the
flag's own on its net, with the clearance tests below, and asks this module only when there
is none.

The scorer keeps a same-anchor flag COSMETIC on purpose (SR-2155 / PR SR-2160), so
this is fixed where it is made: the flag stays on the SAME anchor (same node,
same net, so ERC's ``power_pin_not_driven`` is untouched) but is turned to a
rotation PERPENDICULAR to the glyph, so stem and diamond hang off to the side
and the glyph's ink is left alone.

The repair is narrow, in the SR-1101 sense (a sheet without the defect is
byte-identical): it fires only when the coincident rot-0 flag points the same
way as its glyph and its rot-0 box touches nothing else (so a turn never hides
a collision a scorer frame was pricing), and a new rotation is taken only when
its box lands on nothing — no part body, no other glyph or flag, no wire across it (a foreign
wire is ``wire_over_power_glyph``; any wire running INTO it past the anchor
graze is ``wire_through_own_power_body``). When neither side clears, the flag
stays at rot 0 as before.

The decision is a pure function of the geometry and is taken in the SHIP frame
only (``serialize(turn_stacked_flags=True)``: the public writer and the golden
harness). Taken in the candidate / selection frames as well, it re-ranked them:
the in-memory frames are ink-blind, and the stacked flag's box was what priced a
glyph sitting on a label there (solar_charger_pd +1 LETHAL ``power_glyph_on_label``,
mcu_quad_decoupling's ``{}`` build a new ``inter_net_power_symbol_overlap``).
"""
from __future__ import annotations

from itertools import pairwise

PWR_FLAG = "power:PWR_FLAG"

#: Flag rotations tried when rot 0 overprints the glyph, in order. A rot-0 flag
#: can only share a direction with an UP glyph, so 270 (grows RIGHT) and 90
#: (LEFT) are perpendicular to it and 180 (DOWN) is opposite. The opposite side
#: is last because it is usually where the glyph's stub comes in (the pierce
#: test then refuses it); it is the one left when a lateral pin's stub takes
#: one side and the glyph's own Value text the other (usb_front_end_micro).
_SIDE_ROTS = (270, 90, 180)


def _direction(lib: str, rot: int) -> tuple[float, float]:
    from ..sch.power_glyph_ink import _is_ground
    from .occupancy import _GND_EXTENT, _RAIL_EXTENT
    table = _GND_EXTENT if (lib != PWR_FLAG and _is_ground(lib)) else _RAIL_EXTENT
    return table.get(int(rot) % 360, table[0])


def flag_overprints_glyph(glyph_lib: str, glyph_rot: int, flag_rot: int = 0) -> bool:
    """A flag at ``flag_rot`` on the glyph's own anchor grows the same way the
    glyph does — its diamond is drawn over the glyph's arrow / triangle."""
    if glyph_lib == PWR_FLAG:
        return False
    return _direction(glyph_lib, glyph_rot) == _direction(PWR_FLAG, flag_rot)


def _flag_up_own_pin(ps, glyph_lib: str, sym) -> bool:
    """SR-2800: would ``ps``'s coincident rot-0 flag at ``sym`` be drawn back along
    the pin its (stubless) glyph sits on?"""
    if glyph_lib == PWR_FLAG:
        return False
    from .glyph_reface import faces_into_own_pin
    return faces_into_own_pin(ps, 0, sym=sym, lib=PWR_FLAG)


def _ink_rects(sym, rot: int) -> list[tuple[float, float, float, float]]:
    """What a PWR_FLAG at ``rot`` actually inks from anchor ``sym``: the stem
    strip and the diamond's box (the SR-2155 ink model)."""
    from ..sch.pwr_flag_glyph_ink import (
        PWR_FLAG_DIAMOND_HALF_MM,
        PWR_FLAG_STEM_HALF_MM,
        PWR_FLAG_STEM_MM,
        PWR_FLAG_TIP_MM,
    )
    dx, dy = _direction(PWR_FLAG, rot)
    ax, ay = sym

    def span(near: float, far: float, half: float):
        if dx == 0:
            lo, hi = sorted((ay + dy * near, ay + dy * far))
            return (ax - half, lo, ax + half, hi)
        lo, hi = sorted((ax + dx * near, ax + dx * far))
        return (lo, ay - half, hi, ay + half)

    return [span(0.0, PWR_FLAG_STEM_MM, PWR_FLAG_STEM_HALF_MM),
            span(PWR_FLAG_STEM_MM, PWR_FLAG_TIP_MM, PWR_FLAG_DIAMOND_HALF_MM)]


def _anchor_branches(sym, segments, eps: float = 1e-6) -> set:
    """The axis directions ink already leaves anchor ``sym`` in: a segment ending
    there adds one, a segment running through it adds both (SR-2509)."""
    sx, sy = sym
    out = set()
    for a, b in segments:
        for p, q in ((a, b), (b, a)):
            if abs(p[0] - sx) > eps or abs(p[1] - sy) > eps:
                continue
            dx, dy = q[0] - sx, q[1] - sy
            if abs(dx) > eps and abs(dy) <= eps:
                out.add((1.0 if dx > 0 else -1.0, 0.0))
            elif abs(dy) > eps and abs(dx) <= eps:
                out.add((0.0, 1.0 if dy > 0 else -1.0))
        (ax, ay), (bx, by) = a, b
        vertical = abs(ax - bx) <= eps and abs(ax - sx) <= eps
        horizontal = abs(ay - by) <= eps and abs(ay - sy) <= eps
        if vertical and min(ay, by) + eps < sy < max(ay, by) - eps:
            out |= {(0.0, 1.0), (0.0, -1.0)}
        elif horizontal and min(ax, bx) + eps < sx < max(ax, bx) - eps:
            out |= {(1.0, 0.0), (-1.0, 0.0)}
    return out


def _pin_lines(parts: dict, catalog) -> list:
    """Every drawn pin as a segment, tip -> the body edge it grows from."""
    from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import body_world_bbox, pin_world_position
    out = []
    for p in parts.values():
        try:
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
            bx0, by0, bx1, by1 = body_world_bbox(p, lib, catalog)
            pads = catalog.pin_numbers(lib)
        except Exception:
            continue
        for pad in pads:
            try:
                tx, ty = pin_world_position(p, str(pad), catalog)
            except Exception:
                continue
            if tx > bx1:
                root = (bx1, ty)
            elif tx < bx0:
                root = (bx0, ty)
            elif ty > by1:
                root = (tx, by1)
            elif ty < by0:
                root = (tx, by0)
            else:
                continue                        # tip inside the body: no pin line
            out.append(((tx, ty), root))
    return out


def _value_text_box(q, ps, glyph_lib: str, sym, glyph_rot: int):
    """The drawn Value text of power symbol ``q`` (None when hidden), where
    ``emit_power_symbol`` puts it: centred ``POWER_VALUE_OFFSET_MM`` along the
    glyph's extent, turned with the glyph (SR-2509; it was 3 mm along the pin's
    outward and upright, the pre-SR-2230 spot)."""
    from ..sch.label_geometry import power_value_text_anchor
    from ..sch.power_symbols import power_symbol_for
    from .rail_value_slot import value_ink
    if q is ps:
        lib, at, rot = glyph_lib, sym, glyph_rot
    else:
        lib = getattr(q, "lib", None) or power_symbol_for(q.net)
        at = getattr(q, "sym_at", None) or getattr(q, "at", None)
        rot = getattr(q, "rotation", 0)
        if lib is None:                      # SR-468: a glyphless net shows its name
            lib = ""
    if at is None or lib.endswith(":GND") or (lib == PWR_FLAG and q is ps):
        return None
    if lib == PWR_FLAG:                      # an explicit flag hides its Value
        return None
    rot = int(rot or 0) % 360
    # a glyphless net is drawn as a flag that shows its Value (SR-468)
    anchor = power_value_text_anchor(str(q.net), at, rot, lib_id=lib or PWR_FLAG)
    return value_ink(str(q.net), anchor, rot)


def _scene(ps, glyph_lib: str, sym, glyph_rot: int, parts: dict, catalog, geometry):
    """Everything a PWR_FLAG placed for ``ps`` must stay off, split by how it is
    judged. Glyph boxes at the anchor itself (``ps``'s own glyph included) are
    kept apart in ``anchor_boxes``: a TURN shares that anchor by design, a
    RELOCATION must clear them."""
    from ..sch.label_geometry import (
        bboxes_for_label_rotations,
        bboxes_for_power_symbol_rotations,
    )
    from ..sch.power_symbols import power_symbol_for
    from .glyph_reface import _safe_body_bbox

    sx, sy = sym
    foreign, same = [], []
    for w in getattr(geometry, "wires", ()) or ():
        (same if getattr(w, "net", None) == ps.net else foreign).append((w.a, w.b))
    same.extend(pairwise(getattr(ps, "stub", None) or ()))

    def _at(p):
        return abs(p[0] - sx) < 1e-6 and abs(p[1] - sy) < 1e-6

    own = bboxes_for_power_symbol_rotations(ps.net, sym, lib_id=glyph_lib)
    boxes: list = []
    anchor_boxes: list = [own.get(int(glyph_rot) % 360, own[0])]
    for other in getattr(geometry, "power_symbols", ()) or ():
        if other is ps:
            continue
        # Another symbol's stub reaches the scorer with net '' — foreign to all.
        for run in (getattr(other, "stub", None) or (),
                    getattr(other, "flag_stub", None) or ()):
            foreign.extend(pairwise(run))
        at = getattr(other, "sym_at", None) or getattr(other, "at", None)
        if at is not None:
            lib = (getattr(other, "lib", None) or power_symbol_for(other.net)
                   or "power:GND")
            tab = bboxes_for_power_symbol_rotations(other.net, at, lib_id=lib)
            box = tab.get(int(getattr(other, "rotation", 0) or 0) % 360, tab[0])
            (anchor_boxes if _at(at) else boxes).append(box)
        fa = getattr(other, "flag_at", None)
        if fa is not None:
            box = bboxes_for_power_symbol_rotations(other.net, fa, lib_id=PWR_FLAG)[0]
            (anchor_boxes if _at(fa) else boxes).append(box)
    # Text the flag must not be drawn on: every visible rail Value (its OWN
    # glyph's included — a lateral pin puts "VDD" beside the anchor, on the very
    # side a turned flag would take: mcu_quad_decoupling) and every net label.
    texts: list = []        # judged against the DRAWN flag, not its keep-out box
    for q in getattr(geometry, "power_symbols", ()) or ():
        box = _value_text_box(q, ps, glyph_lib, sym, glyph_rot)
        if box is not None:
            texts.append(box)
    for lab in getattr(geometry, "labels", ()) or ():
        tab = bboxes_for_label_rotations(
            str(lab.net), lab.at, 1.27, justify=getattr(lab, "justify", "") or "left")
        # a net label is judged on the keep-out box, as the scorer's LETHAL
        # power_glyph_on_label reads it
        boxes.append(tab.get(int(getattr(lab, "rotation", 0) or 0) % 360, tab[0]))
    bodies = [bb for bb in (_safe_body_bbox(p, catalog) for p in parts.values())
              if bb is not None]
    # A part's pin LINES are ink too: a stubless glyph on a lateral IC pin tip
    # has the pin running straight out of the anchor, and a flag turned that way
    # lies on it (solar_charger_pd's +5V on U-IN1).
    pins = _pin_lines(parts, catalog)
    return {"foreign": foreign, "same": same, "pins": pins, "boxes": boxes,
            "anchor_boxes": anchor_boxes, "texts": texts, "bodies": bodies}


def coincident_flag_rotation(ps, glyph_lib: str, sym, glyph_rot: int,
                             parts: dict, catalog, geometry) -> int:
    """The rotation to emit ``ps``'s COINCIDENT driver flag at (anchor ``sym``).

    ``0`` (the legacy emit) unless that would overprint the glyph; then the
    first perpendicular (then opposite) rotation whose box is clear, else ``0``."""
    return _turn(ps, glyph_lib, sym, glyph_rot, parts, catalog, geometry)[0]


def _turn(ps, glyph_lib, sym, glyph_rot, parts, catalog, geometry):
    """``(rotation, why)`` — ``why`` is ``"clear"`` (no overprint), ``"turned"``,
    ``"tangled"`` (the rot-0 flag already touches something else: left alone) or
    ``"blocked"`` (every side is taken). The scene is returned for reuse."""
    # SR-2800: a stubless glyph hanging BELOW its pin (a GND triangle on a cap's bottom
    # pin) leaves the rot-0 flag clear of the glyph and drawn straight back up the
    # pin, over its number and into the part. That is a turn too.
    # Asked only where the flag was "clear" before, so every overprint decision
    # (and its tangle test) is the one it always was.
    overprints = flag_overprints_glyph(glyph_lib, glyph_rot, 0)
    up_pin = not overprints and _flag_up_own_pin(ps, glyph_lib, sym)
    if not up_pin and not overprints:
        return 0, "clear", None

    from ..sch.boundary_score import (
        _GLYPH_PIERCE_MIN_MM,
        _glyph_pierce_run_pen,
        _overlap_area,
    )
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations
    from ..sch.power_symbols import _segment_crosses_bbox

    table = bboxes_for_power_symbol_rotations(ps.net, sym, lib_id=PWR_FLAG)
    sc = _scene(ps, glyph_lib, sym, glyph_rot, parts, catalog, geometry)
    foreign, same = sc["foreign"], sc["same"] + sc["pins"]
    boxes, bodies = sc["boxes"], sc["bodies"]
    inked = sc["texts"] + bodies

    # Only a flag whose rot-0 box touches NOTHING but its own glyph is turned:
    # a stack already tangled with a label, wire or other glyph is a different
    # defect, and turning it would only move which thing the flag sits beside.
    # (SR-2800: not asked of a flag drawn up its own pin — its rot-0 box is IN its
    # own part, which is the defect being turned, not a second one.)
    rot0 = table[0]
    if not up_pin and (
            any(_segment_crosses_bbox(a, b, rot0) for a, b in foreign)
            or any(_overlap_area(rot0, bb) > 0.0 for bb in boxes + bodies)):
        return 0, "tangled", sc

    # A turned flag is one more branch at the anchor: on a node that already
    # branches three ways it would draw a four-way cross (ferrite_bead_pi's +3V3:
    # glyph up, wire down, bead pin right — the judge's base win, SR-2509).
    branches = _anchor_branches(sym, same + foreign)
    branches.add(tuple(float(c) for c in _direction(glyph_lib, glyph_rot)))
    for r in _SIDE_ROTS:
        box = table[r]
        if up_pin and flag_overprints_glyph(glyph_lib, glyph_rot, r):
            continue                        # off the pin, onto the glyph: no gain
        if len(branches | {tuple(float(c) for c in _direction(PWR_FLAG, r))}) >= 4:
            continue
        if any(_segment_crosses_bbox(a, b, box) for a, b in foreign):
            continue
        if any(run > _GLYPH_PIERCE_MIN_MM and pen > _GLYPH_PIERCE_MIN_MM
               for run, pen in (_glyph_pierce_run_pen(s, box, sym)
                                for s in same + foreign)):
            continue
        if any(_overlap_area(box, bb) > 0.0 for bb in boxes):
            continue
        # Value text and part bodies are judged against the DRAWN ink (stem strip +
        # diamond): the 3.03 mm keep-out reaches a resistor body 1.27 mm below
        # a stubless glyph's anchor that the diamond clears (level_shifter's
        # +5V), and a lateral pin's own Value text beside the stem.
        if any(_overlap_area(rect, bb) > 0.0
               for rect in _ink_rects(sym, r) for bb in inked):
            continue
        return r, "turned", sc
    return 0, "blocked", sc


# ---------------------------------------------------------------------------
# SR-2179 — relocate the flag along its net when no side of the anchor is free.
# ---------------------------------------------------------------------------

#: Rotations tried at a relocated anchor: upright first (the conventional
#: flag), then the sides, then hanging down.
_RELOCATE_ROTS = (0, 270, 90, 180)


def _on_segment(p, a, b, eps: float = 1e-6) -> bool:
    """``p`` lies on the axis-aligned segment ``a``-``b`` (ends included)."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    if abs(ax - bx) < eps and abs(px - ax) < eps:
        return min(ay, by) - eps <= py <= max(ay, by) + eps
    if abs(ay - by) < eps and abs(py - ay) < eps:
        return min(ax, bx) - eps <= px <= max(ax, bx) + eps
    return False


def _seg_box(a, b, eps: float = 1e-6):
    return (min(a[0], b[0]) - eps, min(a[1], b[1]) - eps,
            max(a[0], b[0]) + eps, max(a[1], b[1]) + eps)


def _stub_meets(stub, seg, p) -> bool:
    """The axis-aligned ``stub`` (starting at ``p``) touches ``seg`` anywhere
    but at ``p`` itself. For axis-aligned segments touching IS bbox overlap."""
    s0, t0 = _seg_box(*stub), _seg_box(*seg)
    x0, y0 = max(s0[0], t0[0]), max(s0[1], t0[1])
    x1, y1 = min(s0[2], t0[2]), min(s0[3], t0[3])
    if x0 > x1 or y0 > y1:
        return False
    return not (x1 - x0 < 1e-3 and y1 - y0 < 1e-3
                and abs((x0 + x1) / 2 - p[0]) < 1e-3 and abs((y0 + y1) / 2 - p[1]) < 1e-3)


#: Stub directions for a SR-2179 short dedicated stub, with the flag rotation that
#: grows on along the stub (away from the node): up, right, left, down.
_STUB_DIRS = (((0.0, -1.0), 0), ((1.0, 0.0), 270), ((-1.0, 0.0), 90), ((0.0, 1.0), 180))
_STUB_LENGTHS = (2.54, 5.08)


def _flag_clearance(ps, sc: dict, taken):
    """``clear(p, r, strict, extra)``: the keep-out box of a flag at ``p`` turned ``r`` when it
    lands on nothing of the scene, else ``None``. ``strict`` holds its keep-out box, and not
    just its drawn ink, off bodies and texts; ``extra`` are wires the flag brings along."""
    from ..sch.boundary_score import (
        _GLYPH_PIERCE_MIN_MM,
        _glyph_pierce_run_pen,
        _overlap_area,
    )
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations
    from ..sch.power_symbols import _segment_crosses_bbox

    segs = sc["foreign"] + sc["same"] + sc["pins"]
    hard = sc["boxes"] + sc["anchor_boxes"] + list(taken)
    soft = sc["bodies"] + sc["texts"]

    def clear(p, r, strict, extra=()):
        box = bboxes_for_power_symbol_rotations(ps.net, p, lib_id=PWR_FLAG)[r]
        for a, b in (*segs, *extra):
            if _on_segment(p, a, b):
                run, pen = _glyph_pierce_run_pen((a, b), box, p)
                if run > _GLYPH_PIERCE_MIN_MM and pen > _GLYPH_PIERCE_MIN_MM:
                    return None
            elif _segment_crosses_bbox(a, b, box):
                return None
        if any(_overlap_area(box, bb) > 0.0 for bb in hard):
            return None
        rects = [box] if strict else _ink_rects(p, r)
        if any(_overlap_area(rect, bb) > 0.0 for rect in rects for bb in soft):
            return None
        return box

    return clear


def _stub_clears(stub, sc: dict, taken) -> bool:
    """A new ``stub`` meets no wire or pin but at its start, and crosses no box."""
    from ..sch.power_symbols import _segment_crosses_bbox

    if any(_stub_meets(stub, seg, stub[0]) for seg in sc["foreign"] + sc["same"] + sc["pins"]):
        return False
    return not any(_segment_crosses_bbox(*stub, bb) for bb in (
        *sc["boxes"], *sc["anchor_boxes"], *taken, *sc["bodies"], *sc["texts"]))


def _relocation(ps, sc: dict, sym, points, taken) -> tuple | None:
    """``(point, rotation, keep-out box, stub)`` for a flag moved off a
    fully-blocked anchor onto its own net, or ``None`` when nothing clears.

    First onto another point of the net (``points``: its written wire ends /
    corners), as is — no new wire. Strict first: the flag's KEEP-OUT box must
    touch no part body, glyph, label, field / Value text or other relocated
    flag (``taken``), no wire may cross it, and a wire (or pin line) that
    meets the point may only graze it. Only when no point clears that is the
    drawn-ink test the turn uses for bodies and Value text accepted.

    Then — a net drawn with glyphs and next to no wire (solar_mcu_display's
    +5V has one 2-point stub) — on a short grid-aligned stub (2.54, then 5.08
    mm) off the anchor, a point of the net or another of the net's glyphs,
    the flag growing on along it.
    ``stub`` is ``[]`` for a plain relocation, else ``[start, flag point]``."""
    sx, sy = sym
    anchors = set()
    for q in [ps, *sc.get("others", ())]:
        for at in (getattr(q, "sym_at", None) or getattr(q, "at", None),
                   getattr(q, "flag_at", None)):
            if at is not None:
                anchors.add((round(at[0], 3), round(at[1], 3)))
    anchors.add((round(sx, 3), round(sy, 3)))

    def _key(p):
        return (round(p[0], 3), round(p[1], 3))

    def _near(p):
        return (abs(p[0] - sx) + abs(p[1] - sy), p[0], p[1])

    net_pts = sorted({_key(p): p for p in points}.values(), key=_near)
    cands = [p for p in net_pts if _key(p) not in anchors]

    clear = _flag_clearance(ps, sc, taken)

    for strict in (True, False):
        for p in cands:
            for r in _RELOCATE_ROTS:
                box = clear(p, r, strict)
                if box is not None:
                    return p, r, box, []

    # stubs start at the anchor, at the net's wire points, then at the anchors
    # of the net's OTHER glyphs (a glyph-drawn net: the flag rides beside one)
    starts = [sym] + [p for p in net_pts if _key(p) != _key(sym)]
    seen = {_key(p) for p in starts}
    for at in sorted((getattr(q, "sym_at", None) or q.at
                      for q in sc.get("others", ()) if q.net == ps.net
                      and getattr(q, "lib", None) != PWR_FLAG), key=_near):
        if _key(at) not in seen:
            seen.add(_key(at))
            starts.append(at)
    for strict in (True, False):
        for p in starts:
            for length in _STUB_LENGTHS:
                for (dx, dy), r in _STUB_DIRS:
                    q = (round(p[0] + dx * length, 4), round(p[1] + dy * length, 4))
                    stub = (p, q)
                    if _key(q) in anchors or not _stub_clears(stub, sc, taken):
                        continue
                    box = clear(q, r, strict, extra=(stub,))
                    if box is not None:
                        return q, r, box, [p, q]
    return None


def place_coincident_flag(ps, glyph_lib: str, sym, glyph_rot: int, parts: dict,
                          catalog, geometry, *, points=(), taken=None, fields=None):
    """``(anchor, rotation, stub)`` for ``ps``'s driver flag that would otherwise
    ride its glyph's anchor ``sym`` (ship frame only); ``stub`` is ``[]`` or
    the ``[start, anchor]`` wire a stub relocation adds.

    The SR-2167 turn first. When it declines because EVERY side of the anchor is
    taken (a connector pin row, a dense IC bank: rs485_node's +12V on J1, the
    large-tier +5V stacks) — or because the stacked flag already sits on
    something else besides its glyph (solar_mcu_display's GND, three glyphs
    and the flag on one anchor), which the turn leaves alone since turning
    only changes what the flag sits beside — the flag is moved along its own net to the nearest
    point in ``points`` (the net's emitted wire ends and corners) where it lands
    on nothing — the same node electrically, so ERC's ``power_pin_not_driven``
    is untouched, and no new wire or junction is drawn; failing that, onto a
    short new stub off the anchor or the net. ``taken`` (a list, grown
    in place) carries the keep-out boxes of flags already relocated on this
    sheet so two never land on each other; ``fields`` (a callable, asked only
    when a relocation is searched) returns the boxes of the parts' visible
    Reference / Value text. No clear point: rot 0 on the anchor, as before."""
    r, why, sc = _turn(ps, glyph_lib, sym, glyph_rot, parts, catalog, geometry)
    if why not in ("blocked", "tangled"):
        return sym, r, []
    sc["others"] = [q for q in getattr(geometry, "power_symbols", ()) or ()
                    if q is not ps]
    sc["texts"] = sc["texts"] + list(fields() if fields is not None else ())
    hit = _relocation(ps, sc, sym, points, taken if taken is not None else [])
    if hit is None:
        return sym, 0, []
    p, r, box, stub = hit
    if taken is not None:
        taken.append(box)
    return p, r, stub
