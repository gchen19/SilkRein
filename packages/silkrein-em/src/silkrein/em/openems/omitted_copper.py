"""Copper of the board that the openEMS export does not draw (#636).

The exporter skips some copper: pads at an angle other than 0/90 degrees, all but the
last SMD pad of a part that repeats a pad number, Bezier curves, text, and every pad,
track, pour and via that has no net. It said so for the turned pads only, so a solve
with a piece of the board missing read like any other. This module takes the census of
it. It reads the parsed board and nothing else: what is drawn, its priorities and the
mesh do not depend on it.

* :func:`scan` lists every item left out, with its outline.
* :func:`census` is the short form a result carries: at most
  :data:`ITEMS_PER_KIND` items of a kind, and the full counts.
* :func:`warning_lines` is one line per kind.
* :func:`gate_view` is what the antenna gate makes of it: a reason to refuse for
  copper that belongs to the antenna, a warning for the rest.

Not counted, because nothing is missing from the model: non-plated holes, a pad
wholly inside drawn copper of its own net, copper outside a region crop or on a
layer the model has not, and every pad when the caller asked for no pads.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

from silkrein.analysis.analysis.antenna_rules import _bbox, _point_strictly_in_poly
from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import (
    _footprint_ref,
    _net_name_of,
    _net_tables,
    _num,
    _parse_at,
    _parse_keepouts,
    _parse_zones,
    _rotate,
    _Track,
    _track_layer,
    pad_rect_of,
    zone_copper_polygons,
)
from silkrein.core.analysis.pdn_parse import copper_layers_on as _on
from silkrein.core.copper_raster import bezier_points, circle_points

from .export_geometry import (
    _DEFAULT_VIA_RADIUS_MM,
    _clip_segment_to_rect,
    _covering_copper,
    _disc_inside_polygon,
    _dist_point_seg,
    _rect_inside_polygon,
    _trace_corners,
    _via_radius_mm,
    is_multilayer_pad,
    multilayer_pad_is_turned,
)
from .polygon_clip import clip_to_rect

#: kind -> (what the line says before the names, after them, what to do about it).
KINDS = {
    # only in a record from before #659, which drew them
    "tht_pad": ("through-hole pad(s) not drawn",
                "neither their copper nor their barrels are in the solve",
                "through-hole pads are drawn now, solve it again"),
    "rotated_pad": ("pad(s) at non-90° angles skipped",
                    "v1 draws axis-aligned pad rectangles only",
                    "turn the part to a multiple of 90°"),
    "repeated_pad": ("pad(s) not drawn because their part uses the pad number again",
                     "only its last pad of a number is drawn",
                     "give each pad of the part its own number"),
    "unnetted_pad": ("pad(s) with no net not drawn", "", "give the pad a net"),
    "unnetted_track": ("track(s) with no net not drawn", "", "give the track a net"),
    "unnetted_zone": ("copper pour(s) with no net not drawn", "", "give the pour a net"),
    "unnetted_via": ("via(s) with no net not drawn", "", "give the via a net"),
    "curve": ("copper Bezier curve(s) not drawn", "",
              "draw the curve as arcs or as a polygon"),
    "text": ("text(s) on a copper layer not drawn", "", "move the text off the copper"),
}
#: Items of one kind a result lists; ``counts`` always has them all.
ITEMS_PER_KIND = 10
#: Names a warning line gives.
NAMES_SHOWN = 4
#: A rule area this near the radiator's box is the antenna's, as in the fab
#: package's refill check.
KEEPOUT_TOUCH_MM = 1.0
#: Chord error of an outline taken only to see where it lies, mm.
_ERR_MM = 0.02
#: Mean advance of KiCad's stroke font and its line pitch, in character sizes.
_TEXT_ADVANCE, _TEXT_PITCH = 0.9, 1.6

_XY = tuple[float, float]


@dataclass(frozen=True)
class Omitted:
    """One item left out, with the outlines (mm) of its copper."""

    kind: str
    layers: tuple[str, ...]
    at: _XY
    polys: tuple = ()
    ref: str | None = None
    pad: str | None = None
    net: str | None = None

    def item(self) -> dict:
        return {"kind": self.kind, "ref": self.ref, "pad": self.pad, "net": self.net,
                "layer": ",".join(self.layers), "at": [round(v, 3) for v in self.at]}


# --- the census -----------------------------------------------------------------


def _pad_ring(pad: Any) -> list[_XY]:
    rect = pad_rect_of(pad)
    if pad.shape == "circle":
        return circle_points(rect.cx, rect.cy, rect.w / 2.0, _ERR_MM)
    return rect.corners()


def _pad_covered(pcb: dict, pad: Any, layer: str, net_id, fill_mode: bool) -> bool:
    """Is the pad's copper wholly inside one piece of drawn copper it belongs to:
    a track, pour or drawn pad of its own net, or a copper graphic (which has none)?"""
    covers = _covering_copper(pcb, layer, net_id)
    covers += [tuple(zip(*pad_rect_of(p).corners(), strict=True)) for p in pcb["pads"].values()
               if net_id is not None and p.net_id == net_id and p.copper is None
               and [ly for ly in p.layers if ly.endswith(".Cu")] == [layer]
               and _pad_kind(p, [layer], "net") is None]
    for z in pcb["zones"]:
        if net_id is not None and z.net_id == net_id and layer in z.layers:
            polys = zone_copper_polygons(z, layer)[0] if fill_mode else [z.outline]
            covers += [([x for x, _ in p], [y for _, y in p]) for p in polys if len(p) >= 3]
    rect = pad_rect_of(pad)
    if pad.shape == "circle":
        return any(_disc_inside_polygon(rect.cx, rect.cy, rect.w / 2.0, xs, ys)
                   for xs, ys in covers)
    hw, hh = rect.w / 2.0, rect.h / 2.0
    return any(_rect_inside_polygon(
        -hw, -hh, hw, hh, *zip(*map(rect.to_local, xs, ys), strict=True)) for xs, ys in covers)


def _pad_kind(pad: Any, modelled: list[str], net: str) -> str | None:
    """Why the exporter's pad stages pass this pad over, or ``None`` when one draws it."""
    if not net:
        return "unnetted_pad"
    if is_multilayer_pad(pad, modelled):
        return "rotated_pad" if multilayer_pad_is_turned(pad) else None
    off = (pad.rot_deg or 0.0) % 90.0
    turned = min(off, 90.0 - off) > 1e-6
    return "rotated_pad" if turned and pad.copper is None else None


def _pads(pcb: dict, modelled: list[str], fill_mode: bool) -> Iterator[Omitted]:
    for pad in pcb.get("all_pads") or pcb["pads"].values():
        layers, (w, h) = _on(pad.layers, modelled), pad.size_mm
        net = pcb["net_names"].get(pad.net_id) or ""
        kind = _pad_kind(pad, modelled, net)
        # the SMD stage draws ``pcb["pads"]``, one pad to a number
        if (kind is None and not is_multilayer_pad(pad, modelled)
                and pcb["pads"].get((pad.ref, pad.number)) is not pad):
            kind = "repeated_pad"
        # a non-plated hole is copper only where its land is wider than the hole
        bare_hole = pad.kind == "np_thru_hole" and (
            max(w, h) <= max(pad.drill_mm) + 1e-6 or not any(pad.drill_mm))
        if kind is None or not layers or w <= 0 or h <= 0 or bare_hole:
            continue
        if len(layers) == 1 and _pad_covered(pcb, pad, layers[0], pad.net_id if net else None,
                                             fill_mode):
            continue
        yield Omitted(kind, layers, pad.world_at, (_pad_ring(pad),), pad.ref, pad.number,
                      net or None)


def _strokes(points: list[_XY], width: float, region) -> tuple:
    """A stroked path as one rectangle per chord, cut to the region."""
    out = []
    for a, b in pairwise(points):
        seg = (*a, *b) if region is None else _clip_segment_to_rect(*a, *b, region)
        corners = _trace_corners(*seg, width) if seg else None
        if corners is not None:
            out.append(list(zip(*corners, strict=True)))
    return tuple(out)


def _centre(polys) -> _XY:
    xs = [x for p in polys for x, _ in p]
    ys = [y for p in polys for _, y in p]
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def _tracks(doc: list, names: dict, modelled: list[str], region) -> Iterator[Omitted]:
    # direct children only: a polygon's ``pts`` holds ``(arc …)`` nodes too
    for node in doc[1:]:
        if sexpr.tag_of(node) not in ("segment", "arc") or _net_name_of(node, names):
            continue
        layers = _on([_track_layer(node)], modelled)
        ends = [sexpr.first(node, k) for k in ("start", "mid", "end")]
        if not layers or ends[0] is None or ends[2] is None:
            continue
        a, mid, b = ((_num(p[1]), _num(p[2])) if p else None for p in ends)
        path = _Track(a, b, 0.0, layers[0], 0, mid=mid).path(_ERR_MM)
        polys = _strokes(path, _num(sexpr.value_of(node, "width", 0.2)), region)
        if polys:
            yield Omitted("unnetted_track", layers, _centre(polys), polys)


def _in_region(at: _XY, region) -> bool:
    return region is None or (region[0] <= at[0] <= region[2] and region[1] <= at[1] <= region[3])


def _vias(doc: list, names: dict, modelled: list[str], region) -> Iterator[Omitted]:
    for node in doc[1:]:
        if sexpr.tag_of(node) != "via" or _net_name_of(node, names):
            continue
        at = _parse_at(node)[:2]
        spec = [str(x) for x in (sexpr.first(node, "layers") or [])[1:]]
        layers = tuple(modelled) if spec == ["F.Cu", "B.Cu"] else _on(spec, modelled)
        size = max(_num(sexpr.value_of(node, k, 0.0)) for k in ("size", "drill"))
        if layers and _in_region(at, region):
            ring = circle_points(*at, size / 2.0 or _DEFAULT_VIA_RADIUS_MM, _ERR_MM)
            yield Omitted("unnetted_via", layers, at, (ring,))


def _zones(doc: list, names: dict, modelled: list[str], region,
           fill_mode: bool) -> Iterator[Omitted]:
    net = sexpr.loads("(net -1)")          # the parser drops a pour whose net it cannot read
    for node in sexpr.find_all(doc, "zone"):
        if _net_name_of(node, names):
            continue
        named = [c for c in node if sexpr.tag_of(c) != "net"] + [net]
        for z in _parse_zones(named, {}, modelled):
            per_layer = {ly: zone_copper_polygons(z, ly)[0] if fill_mode else [z.outline]
                         for ly in z.layers}
            if region is not None:
                per_layer = {ly: [c for p in polys for c in clip_to_rect(p, region)]
                             for ly, polys in per_layer.items()}
            per_layer = {ly: [p for p in polys if len(p) >= 3]
                         for ly, polys in per_layer.items()}
            polys = tuple(p for ps in per_layer.values() for p in ps)
            if polys:
                yield Omitted("unnetted_zone", tuple(ly for ly, ps in per_layer.items() if ps),
                              _centre(polys), polys)


def _curves(doc: list, names: dict, modelled: list[str], region) -> Iterator[Omitted]:
    for home, tag in [(doc, "gr_curve"),
                      *((fp, "fp_curve") for fp in sexpr.find_all(doc, "footprint"))]:
        fx, fy, frot = _parse_at(home) if tag == "fp_curve" else (0.0, 0.0, 0.0)
        for node in home[1:]:
            if sexpr.tag_of(node) != tag:
                continue
            spec = sexpr.first(node, "layers") or sexpr.first(node, "layer") or []
            layers = _on(spec[1:], modelled)
            pts = [_rotate(_num(p[1]), _num(p[2]), -frot)
                   for p in (sexpr.first(node, "pts") or [])[1:] if sexpr.tag_of(p) == "xy"]
            if not layers or len(pts) != 4:
                continue
            path = bezier_points(*((fx + x, fy + y) for x, y in pts), _ERR_MM)
            width = _num(sexpr.value_of(sexpr.first(node, "stroke") or node, "width", 0.0))
            polys = _strokes(path, width, region)
            if polys:
                yield Omitted("curve", layers, _centre(polys), polys,
                              _footprint_ref(home) if tag == "fp_curve" else None,
                              net=_net_name_of(node, names) or None)


def _hidden(node: list) -> bool:
    return any(sexpr._sym(t) == "hide" or (
        sexpr.tag_of(t) == "hide" and sexpr._sym(t[-1]) != "no")
               for part in (node, sexpr.first(node, "effects") or []) for t in part[1:])


def _text_ring(node: list, text: str) -> list[_XY]:
    """The box of a text, round its own anchor and at its own angle. The stroke
    font's widths are averaged, so its ends are good to a character."""
    start, end = sexpr.first(node, "start"), sexpr.first(node, "end")
    if start and end:                                            # a text box
        return _rect(_num(start[1]), _num(start[2]), _num(end[1]), _num(end[2]))
    effects = sexpr.first(node, "effects") or []
    size = sexpr.first(sexpr.first(effects, "font") or [], "size") or [None, 1.0, 1.0]
    lines = text.replace("\\n", "\n").split("\n")
    w = max(map(len, lines)) * _TEXT_ADVANCE * _num(size[2])
    h = (1.0 + _TEXT_PITCH * (len(lines) - 1)) * _num(size[1])
    just = {sexpr._sym(t) for t in (sexpr.first(effects, "justify") or [])[1:]}
    dx = (("left" in just) - ("right" in just)) * (-0.5 if "mirror" in just else 0.5) * w
    dy = (("top" in just) - ("bottom" in just)) * 0.5 * h
    angle = _parse_at(node)[2]
    return [_rotate(x, y, -angle) for x, y in
            _rect(dx - w / 2.0, dy - h / 2.0, dx + w / 2.0, dy + h / 2.0)]


def _texts(doc: list, modelled: list[str], region) -> Iterator[Omitted]:
    tags = ("gr_text", "gr_text_box", "fp_text", "fp_text_box", "property")
    for home in (doc, *sexpr.find_all(doc, "footprint")):
        ref, (fx, fy, frot) = None if home is doc else _footprint_ref(home), _parse_at(home)
        for node in home[1:]:
            if sexpr.tag_of(node) not in tags or _hidden(node):
                continue
            layers = _on((sexpr.first(node, "layer") or [])[1:], modelled)
            text = str(node[1 if sexpr.tag_of(node).startswith("gr_") else 2]) if layers else ""
            if not text.strip():
                continue
            ring = _text_ring(node, text.replace("${REFERENCE}", ref or ""))
            # a text's place turns with its footprint; its angle is the board's
            x, y, _angle = _parse_at(node)
            dx, dy = _rotate(x, y, -frot)
            if sexpr.first(node, "at") is None:
                ring = [_rotate(px, py, -frot) for px, py in ring]
            ring = [(fx + dx + px, fy + dy + py) for px, py in ring]
            if _in_region(_centre([ring]), region):
                yield Omitted("text", layers, _centre([ring]), (ring,), ref)


def scan(pcb_path: Path | str, pcb: dict, *, layers, fill_mode: bool, draw_pads: bool = True,
         region_mm=None) -> list[Omitted]:
    """Every piece of copper the export of ``pcb`` leaves out.

    ``pcb`` is the parsed board as the export reads it (cropped when it crops),
    ``layers`` the copper layers it models. The file is read once more for the
    items the parser drops because they have no net."""
    doc, modelled = sexpr.load(pcb_path), list(layers)
    region = None
    if region_mm is not None:
        x0, y0, x1, y1 = region_mm
        region = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    names = _net_tables(doc)[0]
    pads = _pads(pcb, modelled, fill_mode) if draw_pads else ()
    return [*(p for p in pads if _in_region(p.at, region)),
            *_tracks(doc, names, modelled, region),
            *_zones(doc, names, modelled, region, fill_mode),
            *_vias(doc, names, modelled, region),
            *_curves(doc, names, modelled, region),
            *_texts(doc, modelled, region)]


def census(rows: list[Omitted]) -> dict:
    """``{"items": [{kind, ref, pad, net, layer, at}…], "counts": {kind: n}}``."""
    return {"items": [r.item() for kind in KINDS
                      for r in [r for r in rows if r.kind == kind][:ITEMS_PER_KIND]],
            "counts": dict(Counter(r.kind for r in rows))}


# --- what a reader is told ------------------------------------------------------


def name_of(item: dict) -> str:
    """``J1.2`` for a pad, the owner or the kind and the place for the rest."""
    if item.get("ref") and item.get("pad") is not None:
        return f"{item['ref']}.{item['pad']}" if item["pad"] else f"{item['ref']} (unnumbered)"
    x, y = item.get("at") or (float("nan"), float("nan"))
    owner = f"{item['ref']} " if item.get("ref") else ""
    return f"{owner}{item.get('layer')} at ({x:g}, {y:g})"


def _short(names: list[str], total: int) -> str:
    shown = names[:NAMES_SHOWN]
    more = total - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def _names(found: dict, kind: str) -> list[str]:
    """The distinct names of one kind, in file order."""
    return list(dict.fromkeys(name_of(i) for i in found.get("items") or []
                              if i.get("kind") == kind))


def warning_lines(found: dict | None) -> list[str]:
    """One line per kind of copper left out; none for an older result without a census."""
    lines = []
    for kind, n in ((found or {}).get("counts") or {}).items():
        what, note, _fix = KINDS.get(kind, (f"{kind} not drawn", "", ""))
        names = _short(_names(found, kind), n)
        lines.append(f"{n} {what}" + (f" ({note})" if note else "")
                     + (f": {names}" if names else ""))
    return lines


def scan_and_warn(warnings: list, *args, **kw) -> list[Omitted]:
    """:func:`scan`, with a line per kind added to ``warnings``."""
    rows = scan(*args, **kw)
    warnings.extend(warning_lines(census(rows)))
    return rows


# --- the antenna gate -----------------------------------------------------------


def _crosses(a: _XY, b: _XY, c: _XY, d: _XY) -> bool:
    """Do two segments cross at a point inside both?"""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def _overlap(poly: list[_XY], area: list[_XY]) -> bool:
    """Do two outlines share an area? Touching along an edge does not count."""
    probes = [*poly, _centre([poly])]
    if any(_point_strictly_in_poly(x, y, area) for x, y in probes):
        return True
    if any(_point_strictly_in_poly(x, y, poly) for x, y in area):
        return True
    return any(_crosses(a, b, c, d) for a, b in pairwise([*poly, poly[0]])
               for c, d in pairwise([*area, area[0]]))


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[_XY]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _touch(p: list[_XY], q: list[_XY]) -> bool:
    """Do two outlines meet, over an area or along an edge?"""
    a, b = _bbox(p), _bbox(q)
    if (a[2] + _ERR_MM < b[0] or b[2] + _ERR_MM < a[0]
            or a[3] + _ERR_MM < b[1] or b[3] + _ERR_MM < a[1]):
        return False
    return _overlap(p, q) or any(
        _dist_point_seg(*v, *s, *e) <= _ERR_MM
        for ends, sides in ((p, q), (q, p)) for v in ends
        for s, e in pairwise([*sides, sides[0]]))


def _signal_copper(pcb: dict, line: list[_XY]) -> list[tuple[set, list[_XY]]]:
    """``(layers, outline)`` of every piece of drawn copper that is on no ground net: a
    known ground name, or a poured net other than that of a track on ``line``, the port."""
    from .match_board import is_ground_name
    ground = {z.net_id for z in pcb["zones"]} - {
        t.net_id for t in pcb["tracks"]
        if any(_touch(p, line) for p in _strokes(t.path(_ERR_MM), t.width_mm, None))}
    return _drawn_copper(pcb, {i for i, n in pcb["net_names"].items()
                               if n and i not in ground and not is_ground_name(n)})


def _drawn_copper(pcb: dict, nets: set) -> list[tuple[set, list[_XY]]]:
    """``(layers, outline)`` of the copper on ``nets`` and of the copper graphics."""
    out = [({t.layer}, p) for t in pcb["tracks"] if t.net_id in nets
           for p in _strokes(t.path(_ERR_MM), t.width_mm, None)]
    for g in pcb["graphic_polys"]:
        polys = [g.outline] if len(g.outline) > 2 else _strokes(g.outline, g.width_mm, None)
        out += [(set(g.layers), p) for p in polys]
    out += [({ly}, p) for z in pcb["zones"] if z.net_id in nets for ly in z.layers
            for p in zone_copper_polygons(z, ly)[0] if len(p) >= 3]
    out += [(set(_on(p.layers, pcb["copper_layers"])), _pad_ring(p)) for p in pcb["all_pads"]
            if p.net_id in nets and min(p.size_mm) > 0]
    return out + [(_via_layers(v, pcb["copper_layers"]),
                   circle_points(*v.at, _via_radius_mm(v), _ERR_MM))
                  for v in pcb["vias"] if v.net_id in nets]


def _via_layers(via: Any, stack: list) -> set:
    """The layers a via passes: a blind one names only its two ends."""
    def depth(name: str) -> int:
        return {"F.Cu": 0, "B.Cu": 99}.get(name) or int(name[2:-3] or 0 if name[:2] == "In" else 0)
    at = [depth(ly) for ly in via.layers]
    return {ly for ly in stack if at and min(at) <= depth(ly) <= max(at)} | set(via.layers)


def _fed_copper(pcb: dict, port: dict | None) -> list[list[_XY]]:
    """The outlines of the port's site and of the copper joined to it, up to ground:
    the antenna's place on a board where no footprint names it."""
    if not port:
        return []
    (x, y), t = port["at"], max(port.get("width_mm") or 0, port.get("gap_mm") or 0) / 2.0
    site = _rect(x - t, y - t, x + t, y + t)
    reached = [({port.get("signal_layer", "F.Cu")}, site)]
    left = _signal_copper(pcb, site)
    for layers, outline in reached:                      # grows while it is read
        rest: list = []
        for c in left:
            (reached if c[0] & layers and _touch(c[1], outline) else rest).append(c)
        left = rest
    return [outline for _layers, outline in reached]


def _antenna_areas(doc: list, pcb: dict, radiator_bbox,
                   port: dict | None) -> list[tuple[list[_XY], set | None]]:
    """``(outline, layers)`` of the antenna's own ground: the radiator's box on every
    layer, and the rule areas that keep pours off it. On a board whose radiator the
    rules did not find, the areas that meet the feed port or copper joined to it: any
    other is some other part's, a screw's for one."""
    keepouts = [k for k in _parse_keepouts(doc, pcb["copper_layers"]) if k.blocks_copperpour]
    if not radiator_bbox:
        fed = _fed_copper(pcb, port) if keepouts else []
        return [(k.outline, set(k.layers)) for k in keepouts
                if any(_touch(p, k.outline) for p in fed)]
    x0, y0, x1, y1 = radiator_bbox
    t = KEEPOUT_TOUCH_MM
    near = _rect(x0 - t, y0 - t, x1 + t, y1 + t)
    return [(_rect(x0, y0, x1, y1), None),
            *((k.outline, set(k.layers)) for k in keepouts if _overlap(k.outline, near))]


def _rows(pcb_path: Path | str, found: dict, recipe: dict) -> list[Omitted]:
    """The solve's census with outlines: taken again from the board, because a
    result lists only the first items of a kind and gives one point for each. A
    census the board does not repeat is read as it stands."""
    from .export_stages import _export_inputs
    try:
        rows = _export_inputs(
            pcb_path, region_mm=recipe.get("region_mm"), margin_mm=0.0,
            pour_geometry=recipe.get("pour_geometry", "auto"), warnings=[],
            draw_pads=bool(recipe.get("draw_pads", True))).omitted
    except (RuntimeError, ValueError):
        rows = []
    if census(rows)["counts"] == found["counts"]:
        return rows
    return [Omitted(i["kind"], tuple(str(i.get("layer") or "").split(",")), tuple(i["at"]),
                    ([tuple(i["at"])],), i.get("ref"), i.get("pad"), i.get("net"))
            for i in found.get("items") or []]


def _unconnected(r: Omitted, rows: list[Omitted], pcb: dict) -> bool:
    """Is this a pad with no net that no other copper meets: a chip antenna's
    no-connect land, which its datasheet leaves floating? A pour on a net fills clear
    of it, whatever the outline of one saved unfilled covers. A pad through the board is
    not one: it has a barrel."""
    if r.kind != "unnetted_pad" or len(r.layers) > 1:
        return False
    others = [(set(o.layers), p) for o in rows if o is not r for p in o.polys]
    others += _drawn_copper({**pcb, "zones": []}, {i for i, n in pcb["net_names"].items() if n})
    return not any(layers & set(r.layers) and _touch(p, q)
                   for layers, q in others for p in r.polys)


def _on_antenna(rows: list[Omitted], pcb_path, antenna_ref: str, radiator_bbox,
                port: dict | None) -> list[Omitted]:
    """The rows that are the antenna's: its own footprint's, or inside its box or its
    keepout. A text counts only where it lies: the antenna's own name may stand well
    clear of it. Two never do: another part's repeated pad (a u.FL's second shield
    land), and a pad of the antenna that is joined to nothing."""
    from silkrein.core.analysis.pdn_parse import _parse_pcb
    pcb = _parse_pcb(pcb_path)
    areas = _antenna_areas(sexpr.load(pcb_path), pcb, radiator_bbox, port)

    def inside(r: Omitted) -> bool:
        return any((layers is None or layers & set(r.layers) or "*.Cu" in r.layers)
                   and any(_overlap(p, outline) for p in r.polys) for outline, layers in areas)
    out = []
    for r in rows:
        if r.ref == antenna_ref and r.kind != "text":
            its = not _unconnected(r, rows, pcb)
        else:
            its = r.kind != "repeated_pad" and inside(r)
        if its:
            out.append(r)
    return out


def gate_view(found: dict | None, pcb_path: Path | str, antenna_ref: str, *,
              radiator_bbox=None, port: dict | None = None, recipe: dict | None = None) -> dict:
    """``{reasons, warnings, record}`` for the antenna gate.

    Every kind left out is a warning. Copper of the antenna itself
    (:func:`_on_antenna`) is a reason as well: the solve was of another antenna, so
    the measurement is void, not the board. ``port`` is where the antenna is on a board
    no footprint of it names. ``record`` is what the verdict file keeps, ``None`` when
    the solve took no census."""
    if found is None:
        return {"reasons": [], "warnings": [], "record": None}
    record: dict = {"counts": dict(found.get("counts") or {}), "refs": {}, "on_antenna": []}
    if not record["counts"]:
        return {"reasons": [], "warnings": [], "record": record}
    record["refs"] = {k: _names(found, k) for k in record["counts"]}
    near = _on_antenna(_rows(pcb_path, found, recipe or {}), pcb_path, antenna_ref,
                       radiator_bbox, port)
    names = list(dict.fromkeys(name_of(r.item()) for r in near))
    record["on_antenna"] = names[:ITEMS_PER_KIND]
    reasons = []
    if near:
        fixes = "; ".join(dict.fromkeys(KINDS[r.kind][2] for r in near))
        reasons = [(f"rig failure: the solve left out copper of the antenna or inside its "
                    f"keepout ({_short(names, len(names))}), so it was not of this board: "
                    f"{fixes}")]
    return {"reasons": reasons, "record": record,
            "warnings": [f"copper left out of the solve: {line}" for line in warning_lines(found)]}


def recorded_warnings(record: Any) -> list[str]:
    """The warnings a recorded verdict's ``omitted_copper`` still owes a reader."""
    if not isinstance(record, dict):
        return []
    refs = record.get("refs") or {}
    lines = []
    for kind, n in (record.get("counts") or {}).items():
        what = KINDS.get(kind, (f"{kind} not drawn",))[0]
        names = _short(list(refs.get(kind) or []), n)
        lines.append(f"the recorded solve left out {n} {what}" + (f": {names}" if names else ""))
    return lines
