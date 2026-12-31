"""#915 — a driver PWR_FLAG stands on its own piece of its net, not on another mark's anchor.

The search engine used to leave a flag that ``_place_flags`` could not de-stack on
the anchor of its rail glyph, or of the label that names its net, and only turned it
when its ink met the glyph's (:mod:`.pwr_flag_unstack`). On hand-finished sheets 90 of
101 flags stand alone, so the anchor is now the last resort: :func:`own_place` looks
beside each glyph of the net, the flag's own first, for

* a written wire end or corner of the net that carries no other mark, or
* a short stub (2.54, then 5.08 mm) off the glyph or off such a point,

no farther than :data:`REACH_MM` from that glyph. Every candidate passes the clearance
test a relocated flag always had to pass (keep-out box off bodies, glyphs, labels, texts
and foreign wires), and none may turn its node into a four-way cross. The nearest wins.

Decided in the SHIP frame only, for the reason ``pwr_flag_unstack`` gives: seen by the
candidate frames, a moved flag re-ranks them.
"""
from __future__ import annotations

from dataclasses import replace
from itertools import chain

from ..sch.power_symbols import power_symbol_for
from .ir import WireSeg
from .pwr_flag_unstack import (
    _RELOCATE_ROTS,
    _STUB_DIRS,
    _STUB_LENGTHS,
    PWR_FLAG,
    _anchor_branches,
    _direction,
    _flag_clearance,
    _scene,
    _stub_clears,
    place_coincident_flag,
)
from .rail_value_slot import _NC_HALF, pin_number_ink

#: How far from a glyph of its net a flag may stand (mm, along the axes). Farther than
#: this a reader no longer sees which mark the flag belongs to.
REACH_MM = 12.7

#: Space between a flag's keep-out box and a wire of another net (mm): a diamond whose
#: corner touches that wire reads as joined to it.
_FOREIGN_GAP_MM = 0.25

#: What a candidate costs beside its distance: a new wire, and a flag that does not stand
#: upright, are each worth a short walk to avoid.
_STUB_COST_MM = 1.27
_TURN_COST_MM = {0: 0.0, 270: 1.27, 90: 1.27, 180: 3.81}


def _key(p) -> tuple[float, float]:
    return (round(p[0], 3), round(p[1], 3))


def _way(lib, rot) -> tuple[float, float]:
    dx, dy = _direction(lib, rot)
    return float(dx), float(dy)


def _apart(p, q) -> float:
    return abs(p[0] - q[0]) + abs(p[1] - q[1])


def _beside_foreign(box, foreign) -> bool:
    """Does a wire of another net run through ``box`` or closer to it than the gap?"""
    gap = _FOREIGN_GAP_MM
    return any(min(a[0], b[0]) < box[2] + gap and max(a[0], b[0]) > box[0] - gap
               and min(a[1], b[1]) < box[3] + gap and max(a[1], b[1]) > box[1] - gap
               for a, b in foreign)


def _marks(geometry) -> tuple[set, dict]:
    """``(anchors no flag may take, {anchor: ways the glyphs there grow})`` of the sheet."""
    taken, ways = set(), {}
    for q in getattr(geometry, "power_symbols", ()) or ():
        at = getattr(q, "sym_at", None) or getattr(q, "at", None)
        if at is not None:
            taken.add(_key(at))
            lib = getattr(q, "lib", None) or power_symbol_for(q.net) or PWR_FLAG
            ways.setdefault(_key(at), set()).add(
                _way(lib, int(getattr(q, "rotation", 0) or 0)))
        if getattr(q, "flag_at", None) is not None:
            taken.add(_key(q.flag_at))
    taken |= {_key(lab.at) for lab in getattr(geometry, "labels", ()) or ()}
    return taken, ways


def _bases(ps, sym, geometry, named) -> list:
    """The marks beside which the flag may stand: ``sym`` first, then the net's other rail
    glyphs (and, for a net that labels name, its labels), the nearest first."""
    others = [
        getattr(q, "sym_at", None) or q.at
        for q in getattr(geometry, "power_symbols", ()) or ()
        if q is not ps and q.net == ps.net and getattr(q, "lib", None) != PWR_FLAG
        and power_symbol_for(q.net)
    ]
    if named:
        others += [lab.at for lab in geometry.labels if lab.net == ps.net]
    marks = {_key(at): at for at in others if at is not None and _key(at) != _key(sym)}
    return [sym, *sorted(marks.values(), key=lambda p: (_apart(p, sym), p))]


def _spots(base, points, taken, crowded):
    """``(cost, flag point, rotation, stub)`` of every place in reach of ``base``, cheapest
    first. ``crowded(p, ways)``: would these new branches make ``p`` a four-way cross?"""
    near = [p for p in points if _apart(p, base) <= REACH_MM + 1e-6 and _key(p) != _key(base)]
    out = [
        (_apart(p, base) + _TURN_COST_MM[r], p, r, ())
        for p in near if _key(p) not in taken
        for r in _RELOCATE_ROTS if not crowded(p, _way(PWR_FLAG, r))
    ]
    for p in [base, *near]:
        for length in _STUB_LENGTHS:
            for (dx, dy), r in _STUB_DIRS:
                q = (round(p[0] + dx * length, 4), round(p[1] + dy * length, 4))
                far = _apart(p, base) + length
                if far > REACH_MM + 1e-6 or _key(q) in taken or crowded(p, (dx, dy)):
                    continue
                out.append((far + _STUB_COST_MM + _TURN_COST_MM[r], q, r, (p, q)))
    return sorted(out)


def _texts(sc, parts, catalog, geometry, fields, hidden_numbers) -> list:
    """What a flag of its own must not be drawn on beside the bodies: names, part fields,
    pin numbers and no-connect crosses. A pin tip is a wire end like any other, and beside
    it stands the pin's number."""
    crosses = [(x - _NC_HALF, y - _NC_HALF, x + _NC_HALF, y + _NC_HALF)
               for x, y in getattr(geometry, "no_connects", ()) or ()]
    return [*sc["texts"], *(fields() if fields is not None else ()),
            *pin_number_ink(parts, catalog, hidden_numbers), *crosses]


def callout_boxes(elements) -> list:
    """The boxes of the sheet's group titles and notes, from the elements as written: a
    ``(text_box …)`` whole, its empty part included, as the sheet's checks read it. A title
    the shipped sheet leaves out counts too, so that every frame puts the flag in one place."""
    from silkrein.core import sexpr

    from ..sch.text_layout import annotation_text_bbox
    out = []
    for element in elements:
        node = sexpr.loads(element)
        at = sexpr.first(node, "at")
        x, y = (float(v) for v in at[1:3])
        size = sexpr.first(node, "size")
        if size is not None:
            out.append((x, y, x + float(size[1]), y + float(size[2])))
        else:
            font = sexpr.first(sexpr.first(sexpr.first(node, "effects"), "font"), "size")
            turn = int(float(at[3])) if len(at) > 3 else 0
            out.append(annotation_text_bbox(str(node[1]), (x, y), font_size_mm=float(font[1]),
                                            rotation_deg=turn))
    return out


def own_place(ps, sc: dict, sym, points, moved, geometry, *, named=False):
    """``(point, rotation, keep-out box, stub)`` of a place of its own for ``ps``'s flag, or
    ``None`` when nothing in reach of any mark of the net is clear.

    ``sc`` is :func:`.pwr_flag_unstack._scene` of the anchor ``sym``, ``points`` the wire
    ends that are electrically its node, ``moved`` the keep-outs of the flags already
    placed on this sheet; ``named``: labels, not glyphs, name the net."""
    marks, grows = _marks(geometry)
    segs = sc["foreign"] + sc["same"] + sc["pins"]
    clear = _flag_clearance(ps, sc, moved)
    points = sorted({_key(p): p for p in points}.values())
    if named:
        grows.pop(_key(sym), None)          # the glyph there is the flag itself: it leaves

    def crowded(p, way):
        return len(_anchor_branches(p, segs) | grows.get(_key(p), set()) | {way}) >= 4

    ranked = [_spots(b, points, marks, crowded) for b in _bases(ps, sym, geometry, named)]
    for strict in (True, False):
        for _cost, p, r, stub in chain.from_iterable(ranked):
            if stub and not _stub_clears(stub, sc, moved):
                continue
            box = clear(p, r, strict, (stub,) if stub else ())
            if box is not None and not _beside_foreign(box, sc["foreign"]):
                return p, r, box, list(stub)
    return None


def _with_drawn(geometry, drawn):
    """``geometry`` with the stubs already drawn for other flags of the sheet as wires of
    their nets. They are written straight to the file, so nothing else shows them here."""
    return replace(geometry, wires=[*geometry.wires, *drawn]) if drawn else geometry


def _keep(ps, hit, moved, drawn):
    """Book the place ``hit`` for ``ps``'s flag, for the flags after it: ``(point, rotation,
    stub)``."""
    p, r, box, stub = hit
    moved.append(box)
    _keep_stub(ps, stub, drawn)
    return p, r, stub


def _keep_stub(ps, stub, drawn):
    if stub:
        drawn.append(WireSeg(a=stub[0], b=stub[1], net=ps.net))


def place_flag(ps, glyph_lib: str, sym, glyph_rot: int, parts: dict, catalog, geometry, *,
               points=(), moved: list, drawn: list, fields=None, hidden_numbers=frozenset(),
               callouts=()):
    """``(anchor, rotation, stub)`` of the driver flag of rail glyph ``ps`` at ``sym``: a place
    of its own, and only when there is none the shared anchor, as
    :func:`.pwr_flag_unstack.place_coincident_flag` turns or moves it there. ``moved`` (grown
    in place) and ``fields`` are that function's ``taken`` and ``fields``; ``drawn`` (grown in
    place too) holds the stubs of the flags placed before, a later flag's obstacles with
    their nets; ``hidden_numbers`` are the symbols whose pin numbers the sheet hides,
    ``callouts`` the :func:`callout_boxes`."""
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations

    geometry = _with_drawn(geometry, drawn)
    sc = _scene(ps, glyph_lib, sym, glyph_rot, parts, catalog, geometry)
    sc["texts"] = _texts(sc, parts, catalog, geometry, fields, hidden_numbers)
    sc["boxes"] = [*sc["boxes"], *callouts]
    hit = own_place(ps, sc, sym, points, moved, geometry)
    if hit is not None:
        return _keep(ps, hit, moved, drawn)
    p, r, stub = place_coincident_flag(ps, glyph_lib, sym, glyph_rot, parts, catalog,
                                       geometry, points=points, taken=moved, fields=fields)
    if p == sym:
        moved.append(bboxes_for_power_symbol_rotations(ps.net, p, lib_id=PWR_FLAG)[r])
    _keep_stub(ps, stub, drawn)
    return p, r, stub


def ridden_glyph(ps, geometry):
    """``(glyph, geometry without the rider)`` when the finish passes handed ``ps``'s flag to
    another rail glyph of the net (``flag_at`` = its anchor, no wire of its own:
    ``layer1_geometry.flag_riders``), else ``(None, geometry)``. Such a flag shares an anchor
    like one that never left its own glyph."""
    if ps.flag_at is None or len(ps.flag_stub or ()) > 1:
        return None, geometry
    for q in geometry.power_symbols:
        at = getattr(q, "sym_at", None) or q.at
        if (q is not ps and q.net == ps.net and getattr(q, "lib", None) != PWR_FLAG
                and power_symbol_for(q.net) and _apart(at, ps.flag_at) < 1e-3):
            alone = replace(ps, flag_at=None, flag_stub=[])
            return q, replace(geometry, power_symbols=[
                alone if o is ps else o for o in geometry.power_symbols])
    return None, geometry


def shares_a_label(ps, sym, geometry) -> bool:
    """Is a flag that IS its net's mark (no rail glyph) drawn on the label naming the net?"""
    return any(lab.net == ps.net and _apart(lab.at, sym) < 1e-3
               for lab in getattr(geometry, "labels", ()) or ())


def place_named_flag(ps, sym, rot: int, parts: dict, catalog, geometry, *,
                     points=(), moved: list, drawn: list, fields=None, hidden_numbers=frozenset(),
                     callouts=()):
    """:func:`place_flag` for a flag at ``sym`` that :func:`shares_a_label`; with no place of
    its own it stays as it is."""
    geometry = _with_drawn(geometry, drawn)
    sc = _scene(ps, PWR_FLAG, sym, rot, parts, catalog, geometry)
    sc["anchor_boxes"] = sc["anchor_boxes"][1:]     # the first is the flag that is leaving
    sc["texts"] = _texts(sc, parts, catalog, geometry, fields, hidden_numbers)
    sc["boxes"] = [*sc["boxes"], *callouts]
    hit = own_place(ps, sc, sym, points, moved, geometry, named=True)
    if hit is None:
        return sym, rot, []
    return _keep(ps, hit, moved, drawn)
