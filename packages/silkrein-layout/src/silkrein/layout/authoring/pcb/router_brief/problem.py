"""The board as plain numbers, for the router program itself (#1054).

Every router written for #919 had its own reader of ``.kicad_pcb`` files, and four of the five
crash on a board that names its nets instead of numbering them. This file is that reading done
once: no s-expressions, no local frames, no classes to look up. Millimetres, y down, angles as
KiCad has them (counter-clockwise on screen).
"""
from __future__ import annotations

import itertools
import math
from dataclasses import replace

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import (
    _extract_net_id,
    _net_tables,
    _parse_pcb,
    _track_layer,
    copper_layers_on,
    pad_rect_of,
)
from silkrein.core.authoring.outline_shape import arc_points
from silkrein.core.copper_geometry import trapezoid_corners
from silkrein.core.pad_outline import copper_polygons

from .copper import drawings
from .view import View, at_least, mst

FORMAT = "silkrein.router_problem/3"
#: KiCad's numbers for ``zone_connect``.
POUR_JOINS = {0: "none", 1: "thermal", 2: "solid", 3: "thru_hole_only"}

#: Arcs of the outline are given as chords, which lie up to this far inside or outside them.
CHORD_MM = 0.01

#: Said in the file itself: an agent whose board has no keepout sees only an empty list, and the
#: agents of the pilot guessed the names (``experiments/router_brief_1054``).
FIELDS = {
    "net": "an index into nets; -1 is no net, or on a pad also a net of that pad alone, whose "
           "distance is the pad's keep",
    "nets.role": "signal: tracks have to join it. poured: a plane, or a pour over half of an outer "
                 "layer, carries it and joins most of its pads when filled. nothing_to_join: "
                 "listed only because others keep its distance from copper it has",
    "layers": "signals_allowed is false, and plane_nets are its nets, where the designer "
              "declared the layer power or pours cover half of it: advice, no rule of KiCad",
    "connections": "[net, pad, pad, mm]: one spanning tree per net, poured nets too; pads are "
                   "indices into pads. Tracks and vias in existing are not taken off: they may "
                   "have made a connection already",
    "pairs": "[net, net]: differential pairs, by the names of the nets",
    "pads": "at, copper {shape, centre, size, angle, corner_radius, "
            "polygons if no such shape}, layers, "
            "copper_on {layer: copper} where a layer has another land, "
            "drill [w, h], "
            "plated (no layers and not plated: a bare hole; keep min_hole_clearance, "
            "and min_copper_edge_clearance from one that is not round), "
            "clearance (its own, in place of the class's; for a bare hole the larger of it and "
            "min_hole_clearance), pour (how a pour joins it, in place of the pour's own connect), "
            "mask_margin "
            "(on an outer layer, copper of another net nearer than this is a solder-mask error, "
            "also where the clearance is smaller), keep, keep_inner",
    "keep": "the one distance to hold: from this copper (or from the wall of a bare hole) to "
            "copper of any other net. Every rule of the project is in it: clearance, mask opening, "
            "hole. Between two things the larger of their keeps holds; but a track may come as "
            "near to a pad with a clearance of its own as that pad's keep, whatever its net asks; "
            "a via no nearer than its net's via_hole_keep, if there is one, because of its hole. "
            "On a pad keep_inner is the same for inner layers, where it is less. nets: keep is for "
            "tracks, via_keep for vias of that size. keep_no_net: for copper in existing that has "
            "no net. keep_edge: from the outline, cutouts and edge_lines. Not in it: hole "
            "to hole (via_hole_to_hole, wall to wall, also within a net), custom rules, and "
            "openings that the mask has besides those of pads and new vias (drawn ones, and those "
            "of vias in existing)",
    "angle": "degrees, counter-clockwise on screen",
    "minima": "least values, rounded up. Where the project says 0 for a track, a via or its hole, "
              "it is that of the smallest class",
    "classes_with_doubtful_sizes": "a guess, look at them: the track is more than twice as wide as "
                                   "most pads of the class are long, or the via over ten times "
                                   "its hole. Wide tracks to small pads can be meant; in some "
                                   "projects the class is simply wrong",
    "rules_from": "project, or KiCad's defaults where the board has no project with rules: then "
                  "the sizes and clearances of nets and the minima are not the designer's. What a "
                  "pad or a pour asks for itself still is",
    "zones": "a pour, filled after routing: {net, layers, clearance, connect: thermal | solid | "
             "none | thru_hole_only, min_thickness, thermal_gap, spoke_width, priority (higher "
             "is filled first), outline, holes}. Pads of its net that it covers are joined: "
             "thermal by spokes, solid without a gap, thru_hole_only plated holes by spokes and "
             "SMD pads solid; only none joins no pad",
    "keepouts": "{layers, bars, outline, holes}. bars: which of copperpour, footprints, pads, "
                "tracks, vias it bars. holes: areas inside the outline that are not barred. Read "
                "them: a keepout can be a ring round the whole board",
    "existing.tracks": "[net, layer, x1, y1, x2, y2, width]",
    "existing.vias": "[net, x, y, diameter, drill, [first layer, last layer]]",
    "existing.graphics": "{net, layers, outline, width, solid}: a line of that width along the "
                         "outline, and all inside it if solid; a text is a box round it",
    "cutouts": "holes in the board, as polygons; copper keeps min_copper_edge_clearance",
    "edge_lines": "[x1, y1, x2, y2]: more lines that copper keeps min_copper_edge_clearance from "
                  "(the Margin layer, and the drawn edge where outline_is_closed is false)",
}


def _r(v: float) -> float:
    return round(float(v), 4)


def _pts(points) -> list[list[float]]:
    return [[_r(x), _r(y)] for x, y in points]


def _spot(number: str, at) -> tuple[str, float, float]:
    return number, round(at[0], 3), round(at[1], 3)


def _wall(need: float, drill: float, land: float, off: float = 0.0) -> float:
    """What a distance from a hole still asks for outside a land of that width round it, whose
    middle is ``off`` from the hole's."""
    return min(need, need - (land - drill) / 2 + off)


def _keeps(v: View, pad, row: dict) -> dict:
    """The one distance other nets keep from ``pad``: the largest of its rules."""
    if not row["layers"]:                       # a bare hole: measured from its wall
        asked = [pad.own_clearance_mm or 0.0, v.minima["min_hole_clearance"]]
        if v.is_open_slot(pad):
            asked.append(v.minima["min_copper_edge_clearance"])
        return {"keep": at_least(max(asked))}
    inner = pad.own_clearance_mm or v.of(pad.net)["clearance"]
    if row.get("drill"):
        need = max(v.minima["min_hole_clearance"],
                   v.minima["min_copper_edge_clearance"] if v.is_open_slot(pad) else 0.0)
        inner = max(inner, *(_wall(need, w, s, math.dist(row["at"], c["centre"]))
                             for c in (row["copper"], *row.get("copper_on", {}).values())
                             for w, s in zip(sorted(row["drill"]), sorted(c["size"]), strict=True)))
    keep, inner = at_least(max(inner, v.mask_margin(pad))), at_least(inner)
    return {"keep": keep, **({"keep_inner": inner} if inner < keep and len(row["layers"]) > 2
                             else {})}


def _net_keeps(v: View, net: str, least: float) -> dict:
    """``least``: the smallest clearance a pad here has of its own."""
    c = v.of(net)
    hole = _wall(v.minima["min_hole_clearance"], c["via_drill"], c["via_diameter"])
    return {"keep": at_least(c["clearance"]),
            "via_keep": at_least(max(c["clearance"], hole, v.via_mask)),
            **({"via_hole_keep": at_least(hole)} if hole > least else {})}


def _pads(v: View, raw: list, number: dict[str, int]) -> tuple[list[dict], dict[int, int]]:
    """``(rows, {id(pad): its row})``: every pad and hole, also of a part without a name."""
    drawn: dict[tuple, list] = {}
    for p in {repr(p): p for p in raw}.values():        # one written twice is one pad
        drawn.setdefault(_spot(p.number, p.world_at), []).append(p)
    holes = [p for p in v.placed.pads if not p.layers and p.drill_mm]
    out, row_of = [], {}
    for pad in (*v.pads, *holes):
        same = drawn.get(_spot(pad.num, pad.at))
        row_of[id(pad)] = len(out)
        out.append(_pad_row(v, pad, same.pop(0) if same else None, number))
    return out, row_of


def _copper(p) -> dict:
    rect = pad_rect_of(p)
    out = {"shape": p.shape or "rect", "centre": [_r(rect.cx), _r(rect.cy)],
           "size": [_r(rect.w), _r(rect.h)], "angle": _r(rect.angle_deg),
           "corner_radius": _r(p.corner_ratio * min(rect.w, rect.h))}
    if p.copper is not None and (p.copper.is_custom or p.copper.outline):
        out["polygons"] = [_pts(q) for q in copper_polygons(p.copper, 0.01)]
    elif any(p.rect_delta_mm):                          # ``size`` is the box that holds it
        out["polygons"] = [_pts(trapezoid_corners(rect.cx, rect.cy, *p.size_mm, p.rect_delta_mm,
                                                  rect.angle_deg))]
    return out


def _pad_row(v: View, pad, p, number: dict[str, int]) -> dict:
    row = {"ref": pad.ref, "pad": pad.num, "net": number.get(pad.net, -1),
           "at": [_r(pad.at[0]), _r(pad.at[1])]}
    if p is not None:
        row["copper"], on = _copper(p), v.placed.copper_layers
        lands = {ly: _copper(replace(p, **own)) for name, own in p.stack
                 for ly in (on[1:-1] if name == "Inner" else [name])}
        if lands := {ly: c for ly, c in lands.items() if ly in on and c != row["copper"]}:
            row["copper_on"] = lands
    else:                                       # the other reader skips a part with no reference
        q = pad.rect
        row["copper"] = {"shape": "rect", "size": [_r(x) for x in pad.local_size],
                         "centre": [_r((q[0] + q[2]) / 2), _r((q[1] + q[3]) / 2)],
                         "angle": _r(v.angle[id(pad)]), "corner_radius": _r(pad.radius)}
    row["layers"] = [] if v.is_bare_hole(pad) else list(pad.layers)
    if pad.drill_mm:
        row["drill"] = [_r(x) for x in (p.drill_mm if p is not None and max(p.drill_mm)
                                        else (pad.drill_mm, 2 * pad.hole_radius))]
        row["plated"] = pad.kind != "np_thru_hole"
    if pad.own_clearance_mm:
        row["clearance"] = at_least(pad.own_clearance_mm)
    if id(pad) in v.connect:
        row["pour"] = POUR_JOINS.get(v.connect[id(pad)], "thermal")
    if (margin := v.mask_margin(pad)) > 0:
        row["mask_margin"] = at_least(margin)
    return row | _keeps(v, pad, row)


def existing(v: View, number: dict[str, int]) -> dict:
    """The copper that is on the board already, with a net or without one. An arc is given as
    its chords; a via has the layers it spans."""
    ids = {n: k for k, n in v.names.items()}
    tracks, vias = [], []
    for node in v.doc:
        tag = sexpr.tag_of(node) if isinstance(node, list) else None
        if tag not in ("segment", "arc", "via"):
            continue
        net = number.get(v.names.get(_extract_net_id(node, ids) or 0, ""), -1)
        def at(key: str, node=node) -> tuple[float, float]:
            x, y = sexpr.first(node, key)[1:3]
            return float(x), float(y)
        if tag == "via":
            on = copper_layers_on(sexpr.first(node, "layers")[1:], v.placed.copper_layers)
            name = v.names.get(_extract_net_id(node, ids) or 0, "")
            drill = float(sexpr.value_of(node, "drill", 0) or 0) or v.of(name)["via_drill"]
            vias.append([net, *map(_r, (*at("at"), float(sexpr.value_of(node, "size")), drill)),
                         [on[0], on[-1]]])
            continue
        path = [at("start"), at("end")]
        if tag == "arc":
            path = [path[0], *arc_points(path[0], at("mid"), path[1])[1:]]
        wide, layer = float(sexpr.value_of(node, "width")), _track_layer(node)
        tracks += [[net, layer, *map(_r, (*a, *b, wide))] for a, b in itertools.pairwise(path)]
    return {"tracks": tracks, "vias": vias, "graphics": [
        {"net": number.get(g["net"], -1), "layers": list(g["layers"]),
         "outline": _pts(g["outline"]), "width": _r(g["width"]), "solid": g["solid"]}
        for g in drawings(v.doc, *_net_tables(v.doc))]}


def _held(v: View) -> list[str]:
    """Nets with nothing to join that have copper besides their pads: others keep their distance
    from it, and that is the distance of its class."""
    ids = {n: k for k, n in v.names.items()}
    copper = {v.names.get(_extract_net_id(node, ids) or 0, "") for node in v.doc
              if isinstance(node, list) and sexpr.tag_of(node) in ("segment", "arc", "via")}
    copper |= {v.names.get(z.net_id, "") for z in v.zones}
    copper |= {g["net"] for g in drawings(v.doc, *_net_tables(v.doc))}
    return sorted(n for n in copper if n and n not in v.nets)


def features(v: View) -> dict:
    """What a router has to support to be right on this board."""
    raw = _parse_pcb(v.pcb)
    shapes: dict[str, int] = {}
    for p in raw["all_pads"]:
        shapes[p.shape or "rect"] = shapes.get(p.shape or "rect", 0) + 1
    turned = sum(1 for p in v.parts if abs(p.rot / 90 - round(p.rot / 90)) > 1e-3)
    return {"copper_already_on_the_board": {k: len(x) for k, x in existing(v, {}).items()},
            "keepouts": len(v.placed.keepouts), "cutouts": len(v.placed.cutouts),
            "outline": "closed" if v.closed else "not one closed shape: only its box is known",
            "pad_shapes": dict(sorted(shapes.items())), "parts_not_at_right_angles": turned,
            "parts_on_the_back": sum(1 for p in v.parts if p.side == "B"),
            "pours_on_signal_layers": sorted({ly for z in v.zones for ly in z.layers
                                              if ly in v.signal_layers}),
            "plane_layers": sorted(v.planes),
            "net_classes": len({v.class_name(n) for n in v.nets}),
            "pads_with_own_clearance": sum(1 for p in v.pads if p.own_clearance_mm),
            "custom_rules": v.pcb.with_suffix(".kicad_dru").is_file(),
            "differential_pairs": len(v.pairs)}


def problem(v: View) -> dict:
    """The whole routing problem. ``connections`` is one spanning tree per net, not an order:
    ``[net, pad, pad, mm]``, a pad by its place in ``pads``. Pads that touch are joined already."""
    raw = _parse_pcb(v.pcb)
    names = raw["net_names"]
    held = _held(v)
    nets = [*v.nets, *held]
    number = {n: i for i, n in enumerate(nets)}
    roles = dict.fromkeys(v.poured, "poured") | dict.fromkeys(held, "nothing_to_join")
    pads, row_of = _pads(v, raw["all_pads"], number)
    joins = []
    for net in v.nets:
        ends = v.ends(net)
        joins += [[number[net], row_of[id(ends[i])], row_of[id(ends[j])], _r(d)]
                  for i, j, d in mst([p.at for p in ends])]
    least = min((p.own_clearance_mm for p in v.pads if p.own_clearance_mm), default=math.inf)
    minima = {k: at_least(x) for k, x in v.minima.items()}
    minima["via_hole_to_hole"] = at_least(v.floors["via_hole_to_hole"])
    root = v.doc[0] if isinstance(v.doc[0], list) else v.doc
    zones = [{"net": number.get(names.get(z.net_id, ""), -1), "layers": list(z.layers),
              "clearance": at_least(z.clearance_mm), "connect": z.connect_mode,
              "min_thickness": _r(v.zone_more(z).get("min_thickness", 0.25)),
              "thermal_gap": _r(z.thermal_gap_mm), "spoke_width": _r(z.thermal_bridge_width_mm),
              "priority": z.priority, "outline": _pts(v.shape(z)[0]),
              "holes": [_pts(h) for h in v.shape(z)[1:]]}
             for z in v.zones]
    return {
        "format": FORMAT, "units": "mm, y down", "board": v.pcb.name, "fields": FIELDS,
        "file_version": sexpr.value_of(root, "version"),
        "layers": [{"name": ly, "signals_allowed": ly in v.signal_layers,
                    "plane_nets": [number[n] for n in v.planes.get(ly, []) if n in number]}
                   for ly in v.placed.copper_layers],
        "outline": _pts(v.placed.outline_polygon or [
            (v.box[0], v.box[1]), (v.box[2], v.box[1]), (v.box[2], v.box[3]),
            (v.box[0], v.box[3])]),
        "outline_is_closed": v.closed,
        "cutouts": [_pts(c) for c in v.placed.cutouts],
        "keep_no_net": at_least(v.of("")["clearance"]),
        "keep_edge": at_least(v.minima["min_copper_edge_clearance"] + CHORD_MM),
        "edge_lines": [[_r(x) for p in line for x in p] for line in v.edge_lines],
        "minima": minima,
        "classes_with_doubtful_sizes": v.doubtful,
        "rules_from": v.rules_from,
        "custom_rules_not_in_this_file": v.pcb.with_suffix(".kicad_dru").is_file(),
        "nets": [{"name": n, "class": v.class_name(n), "role": roles.get(n, "signal"),
                  "pads": sum(map(len, v.pieces.get(n, []))),
                  **{k: at_least(x) for k, x in v.of(n).items()},
                  **_net_keeps(v, n, least)}
                 for n in nets],
        "pads": pads,
        "pairs": [[number[a], number[b]] for a, b in v.pairs],
        "connections": joins,
        "zones": zones,
        "keepouts": [{"layers": list(copper_layers_on(k.layers, v.placed.copper_layers)),
                      "bars": sorted(k.bars), "outline": _pts(v.shape(k)[0]),
                      "holes": [_pts(h) for h in v.shape(k)[1:]]}
                     for k in v.placed.keepouts],
        "existing": existing(v, number)}
