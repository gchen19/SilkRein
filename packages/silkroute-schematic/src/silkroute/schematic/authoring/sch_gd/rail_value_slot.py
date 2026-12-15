"""SR-2387 — where a rail's net name is drawn when the slot above its arrow is taken.

Since SR-2230 a rail glyph's Value sits past the arrow tip along the glyph's extent
(``label_geometry.power_value_text_anchor``; SR-2310 put it at KiCad's own 3.556 mm).
That slot is inside the glyph box every placer reserves, but the placers do not
see everything a reader does: a no-connect X, a pin number, a part's Reference /
Value as finally written. Measured with the ``kicad-cli sch export svg`` text
oracle over the 101 ``sch_gd_emit`` goldens after SR-2350, 11 of 147 visible rail
names on 8 sheets touched one (``C3+3V3`` read as one string, VCC on J1's pin
number, +3V3 beside an NC X) — the three sheets the blind judge still preferred
round 6 on are among them.

This runs at emit time, when every part field has been written and the wires,
no-connects and glyphs are final. The above slot is kept whenever it is clear;
only a blocked name moves, to beside the arrowhead (the side with more room),
and only if that side is clear. Only text moves, so connectivity, the placers'
boxes and the scorer's glyph box are untouched.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from contextlib import suppress
from itertools import pairwise

from ..sch.label_geometry import (
    PWR_FLAG_ALONG_MM,
    PWR_FLAG_LATERAL_MM,
    bboxes_for_label_rotations,
    is_rail_glyph,
    oriented_text_bbox,
    power_glyph_extent_unit,
    power_value_text_anchor,
)
from ._util import _XY, _BBox

#: Ship the slot choice. Off reproduces SR-2350's drawing byte for byte.
RAIL_VALUE_SLOT = True

#: A name closer than this to other ink reads as touching it (the census's bar).
CLEAR_MM = 0.25
_FONT = 1.27
#: Stock rail arrow: tip 2.54 mm out, head ±0.762 mm wide (KiCad power library).
_ARROW_LEN, _ARROW_HALF_W = 2.54, 0.762
#: GND-family triangle as the stock library draws it.
_GND_LEN, _GND_HALF_W = 2.54, 1.27
#: Beside the arrowhead: text centred on the head's mid-height, one gap clear.
_SIDE_ALONG = 1.27
_SIDE_GAP = 0.4
_NC_HALF = 0.635

PRIMITIVE_PWR_FLAG = "power:PWR_FLAG"


#: Per-character ADVANCE of KiCad's 1.27 mm stroke font, side bearings included
#: (the SVG oracle's ``textLength``: 3.83 mm for "VCC"). Text is measured by its
#: advance, not its stroke ink: two names whose strokes are 1.1 mm apart on one
#: baseline read as one word ("C3+3V3", bq25622_charger), which the ink band
#: calls clear and the advance box does not.
_ADVANCE = 1.277


def text_box(centre: _XY, n_chars: int, rot: float, *, justify_h: str = "center",
             justify_v: str = "center") -> _BBox:
    """The advance box KiCad gives a 1.27 mm single-line field at ``centre``."""
    return oriented_text_bbox(centre, text_w=max(n_chars, 1) * _ADVANCE,
                              perp_up=_FONT / 2, perp_down=_FONT / 2,
                              rotation_deg=0 if round(rot) % 180 == 0 else 90,
                              justify_h=justify_h, justify_v=justify_v,
                              mirror=round(rot) % 360 in (180, 270))


def value_ink(net: str, centre: _XY, rot: int) -> _BBox:
    """The box a rail Value centred on ``centre`` occupies (the text turns with
    the glyph)."""
    return text_box(centre, len(net), rot)


def _frame(net: str, rot: int, lib: str) -> tuple[_XY, _XY]:
    """Extent unit ``e`` and its right-hand lateral ``n`` in screen coords."""
    ex, ey = power_glyph_extent_unit(net, rot, lib_id=lib)
    return (ex, ey), (-ey, ex)


def slot_candidates(net: str, sym: _XY, rot: int, lib: str) -> list[list[_XY]]:
    """Text centres in preference TIERS: above the tip (SR-2310's slot); above the
    tip but slid to one side, so the name still caps its arrow while leaving
    room on the other; slid one :data:`CLEAR_MM` further (#100: on KiCad 10.0.9
    a pin number sits 0.1 mm closer than the slid slot allows); beside the
    arrowhead on either side."""
    (ex, ey), (nx, ny) = _frame(net, rot, lib)
    ax, ay = power_value_text_anchor(net, sym, rot, lib_id=lib)
    x0, y0, x1, y1 = value_ink(net, (0.0, 0.0), rot)
    half_len = max(x1 - x0, y1 - y0) / 2.0
    slide = max(half_len - _ARROW_HALF_W, 0.0)
    lat = _ARROW_HALF_W + _SIDE_GAP + half_len
    return [
        [(ax, ay)],
        [(ax + nx * s * slide, ay + ny * s * slide) for s in (1.0, -1.0)],
        [(ax + nx * s * (slide + CLEAR_MM), ay + ny * s * (slide + CLEAR_MM))
         for s in (1.0, -1.0)],
        [(sym[0] + ex * _SIDE_ALONG + nx * s * lat, sym[1] + ey * _SIDE_ALONG + ny * s * lat)
         for s in (1.0, -1.0)],
    ]


def glyph_ink(net: str, at: _XY, rot: int, lib: str) -> _BBox:
    """The drawn glyph (arrow, triangle or flag diamond) without its text."""
    if lib.endswith("PWR_FLAG"):
        length, half = PWR_FLAG_ALONG_MM, PWR_FLAG_LATERAL_MM / 2.0
    elif is_rail_glyph(lib):
        length, half = _ARROW_LEN, _ARROW_HALF_W
    else:
        length, half = _GND_LEN, _GND_HALF_W
    (ex, ey), (nx, ny) = _frame(net, rot, lib)
    pts = [(at[0] + ex * a + nx * b, at[1] + ey * a + ny * b)
           for a in (0.0, length) for b in (-half, half)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def gap(a: _BBox, b: _BBox) -> float:
    """Clear distance between two boxes; negative = overlap depth."""
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    if dx == 0.0 and dy == 0.0:
        return -min(a[2] - b[0], b[2] - a[0], a[3] - b[1], b[3] - a[1])
    return math.hypot(dx, dy)


def _seg_box(a: _XY, b: _XY) -> _BBox:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def min_gap(box: _BBox, obstacles: Iterable[_BBox]) -> float:
    return min((gap(box, o) for o in obstacles), default=math.inf)


def choose_value_at(net: str, sym: _XY, rot: int, lib: str,
                    obstacles: list[_BBox]) -> tuple[_XY, _BBox]:
    """``(centre, box)`` for the rail's name: the above slot when it is clear of
    ``obstacles`` (and its own glyph) by :data:`CLEAR_MM`; else the roomiest
    clear slot of the first tier that has one; else, when nothing is clear, the
    roomiest slot that at least touches nothing and beats the above slot by
    :data:`CLEAR_MM`; else the above slot unchanged."""
    own = glyph_ink(net, sym, rot, lib)
    tiers = []
    for tier in slot_candidates(net, sym, rot, lib):
        row = []
        for c in tier:
            box = value_ink(net, c, rot)
            row.append((min(min_gap(box, obstacles), gap(box, own)), c, box))
        tiers.append(row)
    above = tiers[0][0]
    if above[0] >= CLEAR_MM:
        return above[1], above[2]
    for row in tiers[1:]:
        clear = [r for r in row if r[0] >= CLEAR_MM]
        if clear:
            best = max(clear, key=lambda r: r[0])
            return best[1], best[2]
    rest = [r for row in tiers[1:] for r in row]
    best = max(rest, key=lambda r: r[0])
    if best[0] >= 0.0 and best[0] >= above[0] + CLEAR_MM:
        return best[1], best[2]
    return above[1], above[2]


def part_field_ink(lines: Iterable[str]) -> list[_BBox]:
    """The drawn band of every visible Reference / Value of a real part already
    written to ``lines`` — power symbols excluded (their names are what is
    being placed). ``serialize_emit._part_field_boxes`` is a keep-out (full
    length on both sides of the anchor) and, cached once, can hold power
    names too, so it is not reused here."""
    from silkroute.core import sexpr

    from ..sch.netclass_flags import _hidden
    body = "\n".join(ln for ln in lines if ln.lstrip().startswith("(symbol")
                     and '(lib_id "power:' not in ln)
    try:
        tree = sexpr.loads(f"(sheet\n{body}\n)")
    except Exception:
        return []
    out: list[_BBox] = []
    for node in tree[1:]:
        if not (isinstance(node, list) and sexpr.tag_of(node) == "symbol"
                and sexpr.first(node, "lib_id")):
            continue
        at = sexpr.first(node, "at")
        sym_rot = float(at[3]) if at is not None and len(at) > 3 else 0.0
        for prop in node:
            if not (isinstance(prop, list) and sexpr.tag_of(prop) == "property"):
                continue
            lits = [c for c in prop[1:] if not isinstance(c, list)]
            pat = sexpr.first(prop, "at")
            if len(lits) < 2 or not str(lits[1]) or pat is None or _hidden(prop):
                continue
            just = sexpr.first(sexpr.first(prop, "effects") or [], "justify") or []
            toks = {str(t) for t in just[1:]}
            jh = "left" if "left" in toks else "right" if "right" in toks else "center"
            jv = "top" if "top" in toks else "bottom" if "bottom" in toks else "center"
            ang = (float(pat[3]) if len(pat) > 3 else 0.0) + sym_rot
            out.append(text_box((float(pat[1]), float(pat[2])), len(str(lits[1])),
                                ang, justify_h=jh, justify_v=jv))
    return out


#: KiCad draws a pin NUMBER centred on the drawn pin, this far to the pin's
#: left-hand side (above a horizontal pin, left of a vertical one), at 1.27 mm.
#: Measured on the SVG oracle (flasher_astable, debug_header_updi3): 0.89 mm on
#: every pin. Per character the drawn span is ~1.31 mm, the band 1.27 mm.
_PIN_NUM_OFFSET, _PIN_NUM_CHAR, _PIN_NUM_H = 0.89, 1.31, 1.27
#: KiCad 10.0.9 draws every pin number 0.1016 mm (4 mil) further out than that
#: (0.991 mm; 10.0.0 and 10.0.4 at 0.889, #100). The box spans both, so a name
#: placed here clears the number whichever KiCad draws the sheet.
_PIN_NUM_DRIFT = 0.1016


def numbers_hidden_libs(lines: Iterable[str]) -> set[str]:
    """lib_ids whose emitted ``lib_symbols`` entry hides its pin numbers."""
    from silkroute.core import sexpr

    from ..sch.obstacle_pool_parser_libsym import _pin_numbers_hidden
    out: set[str] = set()
    for ln in lines:
        if not ln.lstrip().startswith("(symbol") or "(lib_id " in ln:
            continue
        try:
            node = sexpr.loads(ln)
        except Exception:
            continue
        if _pin_numbers_hidden(node):
            out.add(str(node[1]))
    return out


def pin_number_ink(parts: dict, catalog, hidden: set[str]) -> list[_BBox]:
    """Where KiCad draws every visible pin number."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import body_world_bbox, pin_world_position
    out: list[_BBox] = []
    for p in parts.values():
        try:
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
            if lib in hidden:
                continue
            bx0, by0, bx1, by1 = body_world_bbox(p, lib, catalog)
            pads = catalog.pin_numbers(lib)
        except Exception:
            continue
        for pad in pads:
            try:
                tx, ty = pin_world_position(p, str(pad), catalog)
            except Exception:
                continue
            if bx0 <= tx <= bx1 and by0 <= ty <= by1:
                continue                        # tip inside the body: no pin line
            rx = min(max(tx, bx0), bx1)
            ry = min(max(ty, by0), by1)
            mx, my = (tx + rx) / 2.0, (ty + ry) / 2.0
            half = len(str(pad)) * _PIN_NUM_CHAR / 2.0
            if abs(ty - ry) < 1e-6:             # horizontal pin: number above it
                cy = my - _PIN_NUM_OFFSET
                out.append((mx - half, cy - _PIN_NUM_H / 2 - _PIN_NUM_DRIFT,
                            mx + half, cy + _PIN_NUM_H / 2))
            else:                               # vertical pin: number to its left
                cx = mx - _PIN_NUM_OFFSET
                out.append((cx - _PIN_NUM_H / 2 - _PIN_NUM_DRIFT, my - half,
                            cx + _PIN_NUM_H / 2, my + half))
    return out


def scene_obstacles(geometry, parts: dict, catalog, *,
                    fields: Callable[[], list] | None = None,
                    hidden_numbers: set[str] = frozenset()) -> dict:
    """Everything a rail name must stay off, except the other rails' names
    (the emitter tracks those as it decides them). Built once per sheet."""
    from ..sch.pin_text_obstacles import _pin_text_obstacles
    from ..sch.power_symbols import power_symbol_for
    from .glyph_reface import _safe_body_bbox
    from .pwr_flag_unstack import _pin_lines

    boxes: list[_BBox] = []
    boxes.extend(fields() if fields is not None else ())
    with suppress(Exception):
        boxes.extend(_pin_text_obstacles(parts, catalog))
    boxes.extend(pin_number_ink(parts, catalog, hidden_numbers))
    boxes.extend((p[0] - _NC_HALF, p[1] - _NC_HALF, p[0] + _NC_HALF, p[1] + _NC_HALF)
                 for p in getattr(geometry, "no_connects", ()) or ())
    boxes.extend(_seg_box(w.a, w.b) for w in getattr(geometry, "wires", ()) or ())
    boxes.extend(_seg_box(tip, root) for tip, root in _pin_lines(parts, catalog))
    for part in parts.values():
        bb = _safe_body_bbox(part, catalog)
        if bb is not None:
            boxes.append(bb)
    for lab in getattr(geometry, "labels", ()) or ():
        tab = bboxes_for_label_rotations(
            str(lab.net), lab.at, _FONT, justify=getattr(lab, "justify", "") or "left")
        boxes.append(tab.get(int(getattr(lab, "rotation", 0) or 0) % 360, tab[0]))
    glyphs: list[tuple[object, _BBox]] = []
    for q in getattr(geometry, "power_symbols", ()) or ():
        for run in (getattr(q, "stub", None) or (), getattr(q, "flag_stub", None) or ()):
            boxes.extend(_seg_box(a, b) for a, b in pairwise(run))
        at = getattr(q, "sym_at", None) or getattr(q, "at", None)
        if at is not None:
            lib = getattr(q, "lib", None) or power_symbol_for(q.net) or "power:GND"
            glyphs.append((q, glyph_ink(q.net, at, int(getattr(q, "rotation", 0) or 0), lib)))
        fa = getattr(q, "flag_at", None)
        if fa is not None:
            glyphs.append((None, glyph_ink(q.net, fa, 0, PRIMITIVE_PWR_FLAG)))
    return {"boxes": boxes, "glyphs": glyphs}
