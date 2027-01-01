"""Where the name of a supply symbol goes when a symbol edit turns the symbol (#1258).

A name that moves rigidly stays level, so a quarter turn leaves it across the arrow. Here it is
put past the tip, at the distance the emitters use; and when something is already there, beside
the arrow. A name that lands free stays where the turn takes it, as the captions of a part do.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from silkrein.core.sexpr import tag_of

from .authoring.sch.label_geometry import POWER_VALUE_OFFSET_MM, is_rail_glyph
from .authoring.sch.text_layout import CHAR_WIDTH_RATIO
from .schematic_edit_model import (
    Sheet,
    child,
    children,
    lib_id_of,
    mirror_of,
    place_offset,
    rot_of,
    set_at,
    xy_of,
)
from .schematic_edit_verify import dumps_kicad

_Box = tuple[float, float, float, float]
#: The drawn length and half width of a stock supply or ground symbol, mm.
_TIP_MM, _HALF_MM = 2.54, 1.27
#: Clear paper between a name beside the symbol and the symbol, mm.
_BESIDE_MM = 0.4


def upright(node: list) -> tuple[int, int]:
    """The way a power symbol points when it stands as readers expect: ground down, supply up."""
    return (0, -1) if is_rail_glyph(lib_id_of(node) or "") else (0, 1)


def points_to(node: list) -> tuple[int, int]:
    """The way a placed power symbol extends from its pin, on the sheet (Y down)."""
    x, y = place_offset(0.0, -upright(node)[1], rot_of(node), mirror_of(node))
    return round(x), round(y)


def _name(node: list) -> tuple[list, _Box] | None:
    """``(the Value property, the box of its text)``; ``None`` when no name is drawn."""
    from .authoring.sch.obstacle_pool_parser_register import _power_value_text_bbox
    box = _power_value_text_bbox(node, round(rot_of(node)))
    value = next((p for p in children(node, "property") if str(p[1]) == "Value"), None)
    return None if box is None or value is None else (value, box)


def _glyph_box(node: list) -> _Box:
    (x, y), (dx, dy) = xy_of(node), points_to(node)
    side = (_HALF_MM * abs(dy), _HALF_MM * abs(dx))
    ends = (x, x + dx * _TIP_MM), (y, y + dy * _TIP_MM)
    return (min(ends[0]) - side[0], min(ends[1]) - side[1],
            max(ends[0]) + side[0], max(ends[1]) + side[1])


def meet(a: _Box, b: _Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _shared(a: _Box, b: _Box) -> float:
    """The area two boxes share, mm2; a wire counts as thin, not as nothing."""
    return (min(a[2], b[2]) - max(a[0], b[0]) + 0.01) * (min(a[3], b[3]) - max(a[1], b[1]) + 0.01)


def _places(node: list, value: list) -> list[tuple[float, float]]:
    """The middles a level name may take: past the tip, then on either side of the symbol."""
    (x, y), (dx, dy) = xy_of(node), points_to(node)
    size = child(child(child(value, "effects") or [], "font") or [], "size")
    high = float(size[2]) if size is not None and len(size) >= 3 else 1.27
    half = len(str(value[2])) * CHAR_WIDTH_RATIO * high / 2.0
    past = POWER_VALUE_OFFSET_MM + (half - high / 2.0 if dx else 0.0)
    off = _HALF_MM + _BESIDE_MM + (high / 2.0 if dx else half)
    # Level with the pin and outward first: a name that reaches back over the pin is in the way
    # of its wire, so it is centred on a lying symbol only when that is not free.
    alongs = dict.fromkeys((max(_TIP_MM / 2.0, half if dx else 0.0), _TIP_MM / 2.0))
    return [(x + dx * past, y + dy * past),
            *((x + dx * a + s * off * abs(dy), y + dy * a + s * off * abs(dx))
              for a in alongs for s in ((-1, 1) if dx else (1, -1)))]


def _put(node: list, value: list, at: tuple[float, float]) -> None:
    """Draw the name level and centred on ``at``."""
    set_at(value, at, 90 if round(rot_of(node)) % 180 else 0)
    effects = child(value, "effects")
    if effects is not None:
        effects[:] = [c for c in effects if tag_of(c) != "justify"]


def name_off_its_symbol(node: list) -> None:
    """Put the name of a turned power symbol past the tip when it lies across the symbol."""
    got = _name(node)
    if got and meet(got[1], _glyph_box(node)):
        _put(node, got[0], _places(node, got[0])[0])


def drawn_boxes(text: str) -> list[tuple[str, str, _Box]]:
    """``(kind, uuid, box)`` of everything drawn on the sheet ``text``."""
    from .authoring.sch.obstacle_pool import Kind
    from .authoring.sch.obstacle_pool_parser import build_pool_from_sch
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_symedit_") as td:
        path = Path(td) / "probe.kicad_sch"
        path.write_text(text)
        pool = build_pool_from_sch(path, drop_hidden_pin_names=True)
    return [(ob.kind.value, ob.uuid, tuple(ob.bbox)) for ob in pool.iter_obstacles()
            if ob.kind not in (Kind.PIN_TIP, Kind.SUBSYSTEM_REGION)]


def name_to_a_free_place(tree: list, node: list) -> None:
    """Move the name of ``node`` off whatever it lies on, to the first free place at the symbol.
    When none is free: to the one that covers least."""
    got = _name(node)
    if got is None:
        return
    value, here = got
    others = [c for c in tree if c is not node]
    sheet = Sheet.from_tree(others)
    around = [_glyph_box(node), *(b for _k, _u, b in drawn_boxes(dumps_kicad(others))),
              *(p.lead for s in sheet.instances() for p in sheet.pins_of(s) if p.length)]

    def touched(box: _Box) -> float:
        return sum(_shared(box, b) for b in around if meet(box, b))

    least = touched(here)
    was, best = [c if not isinstance(c, list) else list(c) for c in value], None
    for at in _places(node, value):
        if not least:
            break
        _put(node, value, at)
        area = touched(_name(node)[1])
        if area < least:
            least, best = area, at
    if best is None:
        value[:] = was
    else:
        _put(node, value, best)
