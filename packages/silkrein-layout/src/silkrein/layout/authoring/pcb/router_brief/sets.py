"""The information sets that are arithmetic on the netlist, the rules and the layers (#1054)."""
from __future__ import annotations

import itertools
import math
from collections import Counter

import numpy as np
from silkrein.core import sexpr
from silkrein.core.control_nets import is_control_name

from ..placement_channels import _is_ic
from ..placement_pin_order import pin_order
from .copper import shapes_meet
from .region import covers, edge_gap, ends, inside
from .view import View, at_least

#: Grid steps a grid router would consider, mm.
STEPS_MM = (0.05, 0.0635, 0.1, 0.127, 0.2, 0.254)
ON_GRID_MM = 0.005
#: A pour that covers this much of a pad, or half of a smaller one, is joined to it (KiCad does
#: so at 0.027 mm2 and not much below).
JOINS_MM2 = 0.02
SAMPLE_MM = 0.02


def r(v: float, nd: int = 3) -> float:
    return round(float(v), nd)


def rules_set(v: View) -> dict:
    """What KiCad will hold the copper to, resolved to each net."""
    nets = v.nets
    # Nets of one class can differ: a second class may set what the first leaves open.
    members: dict[tuple, list[str]] = {}
    for net in nets:
        members.setdefault((v.class_name(net), *v.of(net).values()), []).append(net)
    classes = []
    for (name, *_), held in sorted(members.items(), key=lambda kv: -len(kv[1])):
        c = v.of(held[0])
        classes.append({"class": name, "nets": len(held), **{k: at_least(x) for k, x in c.items()},
                        "pitch": r(c["track_width"] + c["clearance"]),
                        **({} if name == "Default" else {"net_names": held})})
    keep = {k: at_least(v.minima[k]) for k in (
        "min_clearance", "min_track_width", "min_via_diameter", "min_through_hole_diameter",
        "min_via_annular_width", "min_hole_clearance", "min_hole_to_hole",
        "min_copper_edge_clearance")}
    own = {f"{p.ref}.{p.num}": at_least(p.own_clearance_mm) for p in v.pads if p.own_clearance_mm}
    dru = v.pcb.with_suffix(".kicad_dru")
    margins = Counter(at_least(v.mask_margin(p)) for p in v.pads)
    wide = sum(v.mask_margin(p) > (p.own_clearance_mm or v.of(p.net)["clearance"])
               for p in v.pads if p.net in v.nets)
    return {"source": v.rules_from,
            "classes": classes, "board_minima": keep,
            "classes_with_doubtful_sizes": v.doubtful,
            "via_hole_to_hole": at_least(v.floors["via_hole_to_hole"]),
            "pads_with_own_clearance": own,
            "mask": {"pads_by_margin": [{"margin": m, "pads": n} for m, n in
                                        sorted(margins.items())],
                     "pads_that_need_more_than_clearance": wide,
                     "why": "foreign copper inside a pad's mask opening is a solder-mask error. "
                            "Hold each pad to its own margin (mask_margin in the problem file): "
                            "the largest one, kept from every pad, closes ways that are open"},
            "custom_rules": dru.read_text(errors="replace") if dru.is_file() else None}


def _zone_facts(v: View) -> list[dict]:
    out = []
    root = v.doc[0] if isinstance(v.doc[0], list) else v.doc
    for z in sexpr.find_all(root, "zone"):
        fill = sexpr.first(z, "fill") or []
        hatch = sexpr.first(z, "connect_pads") or []
        if sexpr.first(z, "keepout") or "teardrop" in str(sexpr.first(z, "attr")):
            continue
        mode = next((str(x) for x in hatch[1:] if not isinstance(x, list)), "thermal")
        out.append({"min_thickness": sexpr.value_of(z, "min_thickness"),
                    "clearance": sexpr.value_of(hatch, "clearance") if hatch else None,
                    "pads": {"yes": "solid", "no": "not connected"}.get(mode, mode),
                    "thermal_gap": sexpr.value_of(fill, "thermal_gap") if fill else None,
                    "spoke": sexpr.value_of(fill, "thermal_bridge_width") if fill else None})
    return [dict(t) for t in sorted({tuple(d.items()) for d in out}, key=str)]


def _joins(v: View, sides, pad) -> bool:
    """Does the pour with these sides cover enough of ``pad`` to join it?"""
    x0, y0, x1, y1 = pad.rect
    a, b = sides
    cut = ((np.minimum(a, b) <= (x1, y1)) & (np.maximum(a, b) >= (x0, y0))).all(1).any()
    if not cut:                                 # no side of the pour near: all of it or none
        return bool(covers(sides, np.array([[(x0 + x1) / 2, (y0 + y1) / 2]]))[0])
    n = [int(np.clip(np.ceil(d / SAMPLE_MM), 8, 60)) for d in (x1 - x0, y1 - y0)]
    xs, ys = (lo + (hi - lo) * (np.arange(k) + 0.5) / k
              for lo, hi, k in ((x0, x1, n[0]), (y0, y1, n[1])))
    polys, r = v.copper(pad)
    on = np.zeros((n[1], n[0]), bool)
    for poly in polys:
        on |= inside([poly], xs, ys) | (edge_gap([poly], xs, ys, r + 0.01) <= r)
    i, j = np.nonzero(on)
    each = (x1 - x0) * (y1 - y0) / n[0] / n[1]
    hit = covers(sides, np.stack([xs[j], ys[i]], 1)).sum()
    return bool(hit) and hit * each >= min(JOINS_MM2, len(i) * each / 2)


def _under(v: View, z, net: str) -> dict[str, set[int]]:
    """``{layer: the pieces of net, by number, that the pour z joins there}``."""
    sides = ends(v.shape(z))
    low, high = sides[0].min(0), sides[0].max(0)
    out: dict[str, set[int]] = {ly: set() for ly in z.layers}
    for k, piece in enumerate(v.pieces.get(net, [])):
        for p in piece:
            on = [ly for ly in z.layers if (p.through or ly in p.layers) and k not in out[ly]]
            allowed = v.connect.get(id(p), 0 if z.connect_mode == "none" else 1)
            if on and allowed and (p.rect[:2] <= high).all() and (p.rect[2:] >= low).all() \
                    and _joins(v, sides, p):
                for ly in on:
                    out[ly].add(k)
    return out


def _sheets(v: View, zones: list) -> list[tuple[str, set[int]]]:
    """``(layer, the zones, by number, that are one sheet of copper on it)``. A zone on two
    layers is two sheets: only what goes through the board joins them."""
    out = []
    for ly in v.placed.copper_layers:
        group = [{k} for k, z in enumerate(zones) if ly in z.layers]
        for i, j in itertools.combinations(sorted(set().union(*group)), 2):
            a, b = (next(g for g in group if k in g) for k in (i, j))
            if a is not b and shapes_meet(v.shape(zones[i]), v.shape(zones[j])):
                group = [*(g for g in group if g is not a and g is not b), a | b]
        out += [(ly, g) for g in group]
    return out


def _groups_left(v: View, net: str, plane: bool) -> int:
    """Groups of pads of ``net`` once each of its pours has joined the pads it covers. With
    ``plane`` the pour that carries the net counts too: each group then needs one way to it."""
    group = [[k] for k in range(len(v.pieces.get(net, [])))]
    reached = False
    zones = [z for z in v.zones if v.names.get(z.net_id) == net]
    under = [_under(v, z, net) for z in zones]
    for ly, sheet in _sheets(v, zones):
        on = set().union(*(under[k][ly] for k in sheet))
        hit = [g for g in group if on & set(g)]
        reached |= bool(plane and hit and net in (*v.planes.get(ly, ()), *v.flood.get(ly, ())))
        if len(hit) > 1:
            group = [*(g for g in group if not on & set(g)), [k for g in hit for k in g]]
    return len(group) - (reached or not plane)


def planes_set(v: View) -> dict:
    """Which layers are free for signals, and what each pour still needs."""
    layers = [{"layer": ly, **({"called_a_plane_because": v.plane_reason[ly]}
                              if ly in v.planes else {}),
               "role": "plane" if ly in v.planes else
               "signal, shared with a pour" if ly in v.flood else "signal",
               "nets": v.planes.get(ly) or v.flood.get(ly) or []}
              for ly in v.placed.copper_layers]
    where: dict[str, list[str]] = {}
    for ly, nets in (*v.planes.items(), *v.flood.items()):
        for n in nets:
            where.setdefault(n, []).append(ly)
    pours = []
    for net, on in sorted(where.items()):
        pieces = v.pieces.get(net, [])
        mine = [z for z in v.zones if v.names.get(z.net_id) == net and set(z.layers) & set(on)]
        pours.append({"net": net, "layers": sorted(on), "pads": len(pieces),
                      "pads_under_the_pour": len(set().union(*(
                          k for z in mine for k in _under(v, z, net).values()))),
                      "vias_or_tracks_needed": _groups_left(v, net, True)})
    total = sum(map(len, v.pieces.values()))
    need = sum(p["vias_or_tracks_needed"] for p in pours)
    small = Counter(v.names[z.net_id] for z in v.zones if v.names.get(z.net_id) in v.signals)
    return {"layers": layers, "signal_layers": v.signal_layers, "pours": pours,
            "share_of_pads_on_pours": r(sum(p["pads"] for p in pours) / max(1, total)),
            "vias_or_tracks_to_pours": need,
            "pads_under_the_pour_means": "inside its outline, and not set to stay apart from "
                                         "it: the fill can still leave some out",
            "local_pours": [{"net": n, "pours": small[n], "pads": len(v.pieces[n]),
                             "connections_left": _groups_left(v, n, False)}
                            for n in sorted(small)],
            "fill": _zone_facts(v),
            "split": [ly for ly, nets in v.planes.items() if len(nets) > 1]}


def nets_set(v: View, max_rows: int = 40) -> dict:
    """The connections to make, and the nets that ask for more than a connection."""
    length = {n: sum(e[2] for e in t) for n, t in v.trees.items()}
    ics = {p.ref for p in v.parts if _is_ic(p)}
    longest = sorted(length, key=lambda n: (-length[n], n))
    rows = [{"net": n, "pads": len(v.pieces[n]), "tree_mm": r(length[n], 1),
             "class": v.class_name(n)} for n in longest]
    pins = Counter(len(v.pieces[n]) for n in v.signals)
    pairs = [{"nets": [a, b], "width": r(v.of(a)["track_width"]),
              "clearance": r(v.of(a)["clearance"]),
              "pads": [len(v.pieces[a]), len(v.pieces[b])],
              "parts_both_touch": len({p.ref for p in v.nets[a]} & {p.ref for p in v.nets[b]})}
             for a, b in v.pairs]
    return {**v.outline_note, "parts": len(v.parts), "pads": len(v.pads), "ics": len(ics),
            "board_mm": [r(v.box[2] - v.box[0], 1), r(v.box[3] - v.box[1], 1)],
            "area_mm2": r(v.board_area, 1), "nets": len(v.nets), "signal_nets": len(v.signals),
            "connections": sum(len(v.pieces[n]) - 1 for n in v.nets),
            "pads_counted": "pads of a net that touch count as one",
            "signal_connections": sum(len(t) for t in v.trees.values()),
            "nets_by_pads": {str(k): pins[k] for k in sorted(pins)},
            "tree_mm": r(sum(length.values()), 1), "longest": rows[:max_rows],
            "longest_not_shown": max(0, len(rows) - max_rows),
            "pairs": pairs, "pairs_from": "net names",
            "crystal_or_control": sorted(
                n for n, pads in v.signals.items()
                if is_control_name(n) or any(p.ref.startswith("Y") for p in pads))}


def tree_crossings(v: View) -> tuple[int, Counter]:
    """How often the straight trees of different signal nets cross, and per net."""
    seg = [(n, a, b) for n, t in v.trees.items() for a, b, _ in t]
    if len(seg) < 2:
        return 0, Counter()
    a = np.array([s[1] for s in seg])
    b = np.array([s[2] for s in seg])
    name = np.array([s[0] for s in seg])

    def side(p, q, x):
        return ((q[:, None, 0] - p[:, None, 0]) * (x[None, :, 1] - p[:, None, 1])
                - (q[:, None, 1] - p[:, None, 1]) * (x[None, :, 0] - p[:, None, 0]))

    aa, ab = side(a, b, a), side(a, b, b)
    split = aa * ab < -1e-9
    hit = np.triu(split & split.T & (name[:, None] != name[None, :]), 1)
    per: Counter = Counter()
    for i, j in zip(*np.nonzero(hit), strict=True):
        per[str(name[i])] += 1
        per[str(name[j])] += 1
    return int(hit.sum()), per


def order_set(v: View, max_rows: int = 20) -> dict:
    """How tangled the nets are: what vias and layer changes are for."""
    total, per = tree_crossings(v)
    edges = sum(len(t) for t in v.trees.values())
    ics = [p for p in v.parts if _is_ic(p)]
    groups = []
    for g in pin_order(v.placed, ics, v.poured, 3):
        n = g["shared_nets"]
        shared = n if isinstance(n, int) else len(n)
        most = shared * (shared - 1) // 2
        groups.append({"parts": [g["ic"], g["with"]], "nets": shared,
                       "crossed_pairs": g["crossings"], "of_pairs": most,
                       "least_the_pinouts_allow": g.get("forced")})
    groups.sort(key=lambda g: (-g["nets"], g["parts"]))
    return {"tree_crossings": total, "per_connection": r(total / max(1, edges), 2),
            "most_crossed_nets": dict(per.most_common(max_rows)),
            "part_pairs_are": "parts with 6 or more SMD pads that share 3 or more signal nets; "
                              "no other pair is looked at",
            "part_pairs": groups[:max_rows], "part_pairs_not_shown": max(0, len(groups) - max_rows)}


def _phase(xs: np.ndarray, h: float) -> tuple[float, float]:
    """The grid offset that serves most of ``xs``, and the share it serves."""
    rest = np.sort(np.mod(xs, h))
    # the widest window begins at a pad: slide it round, over the step's end too
    last = np.searchsorted(np.concatenate([rest, rest + h]), rest + 2 * ON_GRID_MM + 1e-6, "right")
    k = int((last - np.arange(len(rest))).argmax())
    held = min(int(last[k]) - k, len(rest))
    ends = np.concatenate([rest, rest + h])[[k, last[k] - 1]]
    return float(ends.mean() % h), held / len(rest)


def grid_set(v: View) -> dict:
    """What a grid of each step costs: pads off it, track room lost, cells to search."""
    fine = [p for part in v.parts if len(part.pads) >= 6 for p in part.pads if p.net and p.layers]
    pads = fine or [p for p in v.pads if p.net]
    xs, ys = (np.array([p.at[k] for p in pads]) for k in (0, 1))
    pitches = sorted({r(v.of(n)["track_width"] + v.of(n)["clearance"]) for n in v.signals})
    steps = []
    for h in STEPS_MM:
        (px, sx), (py, sy) = _phase(xs, h), _phase(ys, h)
        lost = {str(p): r(math.ceil(p / h - 1e-6) * h / p - 1, 2) for p in pitches if p > 0}
        steps.append({"step": h, "phase": [r(px), r(py)], "pads_on_grid_x": r(sx, 2),
                      "pads_on_grid_y": r(sy, 2), "track_pitch_lost": lost,
                      "cells": int(v.board_area / h / h * len(v.signal_layers))})
    turned = sum(1 for p in v.parts if abs(p.rot / 90 - round(p.rot / 90)) > 1e-3)
    return {"measured_on": "pads of parts with 6 or more" if fine else "all pads",
            "pads": len(pads), "track_pitches": pitches, "steps": steps,
            "parts_not_at_right_angles": turned}
