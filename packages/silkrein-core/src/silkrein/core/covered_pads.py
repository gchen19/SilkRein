"""Pads whose middle lies under copper their own footprint draws to another net's pad (#143).

A footprint that joins two pads of different nets with drawn copper is a net tie. KiCad allows
the joint only when the footprint says so (``net_tie_pad_groups``). Without that the drawing is
copper of no net, and a track that ends at the middle of the pad, where routers aim, meets it.
On two bench boards Trouting, KRT and Freerouting reached none of the 10 pads found here without
an error; the 8 drawn-on pads with a clear middle were each reached without one by at least one
of them, 6 by two or more. It is not proof that no track fits: ``free_mm`` says how
far the pad stands out.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from . import sexpr
from .copper_geometry import _at
from .copper_raster import rot
from .drc_graphic_shorts import (
    MAX_ERR_MM,
    _bbox,
    _Board,
    _edges,
    _inside,
    _point_segment,
    contact,
    has_copper_graphics,
)

#: Spacing of the points a pad's outline is tested by (mm).
STEP_MM = 0.05

#: The margin of the box tests (mm). They only choose what :func:`contact` is asked, so they
#: must not be stricter than its own tolerance.
SLACK_MM = 2.0 * MAX_ERR_MM


class _Footprint(_Board):
    """One footprint read as a board of its own, so its drawings, pads and net ties are only
    its own: a reference may repeat, and a tie of one footprint says nothing of another."""

    def __init__(self, header: list, node: list):
        self.at: dict[int, np.ndarray] = {}
        self.frame = _at(node)
        super().__init__([*header, node])

    def _add(self, into, kind, desc, node, draw, *args):
        item = super()._add(into, kind, desc, node, draw, *args)
        if item is not None and kind == "pad":
            fx, fy, frot = self.frame
            u, v = _at(node)[:2]
            du, dv = rot(u, v, -frot)
            self.at[id(item)] = np.array([fx + du, fy + dv])
        return item


def _outline(core: np.ndarray, r: float) -> np.ndarray:
    """The outline of a pad's ``core`` grown by ``r``, as points no further than about
    :data:`STEP_MM` apart. Some lie within the pad instead, which changes no largest gap."""
    turn = np.linspace(0.0, 2.0 * np.pi, max(16, int(2.0 * np.pi * r / STEP_MM)) if r else 1,
                       endpoint=False)
    out = [(core[:, None] + r * np.stack([np.cos(turn), np.sin(turn)], axis=1)).reshape(-1, 2)]
    for a, b in zip(core, np.roll(core, -1, axis=0), strict=True):
        length = float(np.hypot(*(b - a)))
        side = a + (b - a) * np.linspace(0.0, 1.0, int(length / STEP_MM) + 2)[:, None]
        off = r * np.array([a[1] - b[1], b[0] - a[0]]) / (length or 1.0)
        out += [side + off, side - off] if r else [side]
    return np.concatenate(out)


def _gaps(pts: np.ndarray, drawn: list) -> np.ndarray:
    """How far each of ``pts`` is from the copper ``drawn``: 0 or less within it, however deep."""
    best = np.full(len(pts), np.inf)
    for core, r in drawn:
        a, b = _edges(core)
        d = _point_segment(pts[:, None], a[None], b[None])[0].min(axis=1)
        if len(core) >= 3:
            d[[_inside(p, core) for p in pts]] = 0.0
        best = np.minimum(best, d - r)
    return best


def _near(parts: list, box: tuple) -> list:
    """The ``parts`` whose bounding box meets ``box``, or misses it by a rounding error."""
    x0, y0, x1, y1 = box[0] - SLACK_MM, box[1] - SLACK_MM, box[2] + SLACK_MM, box[3] + SLACK_MM
    out = []
    for part in parts:
        a0, b0, a1, b1 = _bbox([part])
        if a0 <= x1 and a1 >= x0 and b0 <= y1 and b1 >= y0:
            out.append(part)
    return out


def _touch(a: list, b: list) -> bool:
    """Do two items' parts meet? A drawn arc is many chords, so only the near ones are asked."""
    a = _near(a, _bbox(b))
    b = _near(b, _bbox(a)) if a else []
    return bool(b) and contact(a, b) is not None


def _pieces(drawings: list[list]) -> list[list]:
    """``drawings`` joined into pieces of copper: a drawing may be several lines that meet."""
    boxes = np.array([_bbox(d) for d in drawings])
    of = list(range(len(drawings)))              # the piece of each drawing, by its first one

    def root(i: int) -> int:
        while of[i] != i:
            of[i] = i = of[of[i]]
        return i
    for i, (x0, y0, x1, y1) in enumerate(boxes):
        b = boxes[:i]
        for k in np.flatnonzero((b[:, 0] <= x1 + SLACK_MM) & (b[:, 2] >= x0 - SLACK_MM)
                                & (b[:, 1] <= y1 + SLACK_MM) & (b[:, 3] >= y0 - SLACK_MM)):
            if root(i) != root(int(k)) and _touch(drawings[i], drawings[k]):
                of[root(i)] = root(int(k))
    pieces: dict[int, list] = {}
    for i, d in enumerate(drawings):
        pieces.setdefault(root(i), []).extend(d)
    return list(pieces.values())


def _covered(fp: _Footprint, clearance_mm: float) -> list[dict[str, Any]]:
    out = []
    pads = [i for i in fp.others if i.net]
    layers = {layer for g in fp.graphics if not g.net for layer in g.parts}
    for layer in sorted(layers) if len({p.net for p in pads}) > 1 else ():
        for drawn in _pieces([g.parts[layer] for g in fp.graphics
                              if not g.net and layer in g.parts]):
            touched = [p for p in pads if layer in p.parts and _touch(p.parts[layer], drawn)]
            for p in touched:
                others = sorted({q.net for q in touched if q.net != p.net
                                 and frozenset((p.net, q.net)) not in fp.tied})
                if not others or len(p.parts) != 1 \
                        or _gaps(fp.at[id(p)][None], drawn)[0] >= clearance_mm:
                    continue
                free = max(float(_gaps(_outline(core, r), drawn).max())
                           for core, r in p.parts[layer])
                out.append({"pad": p.desc, "uuid": p.uuid, "net": p.net, "joined_to": others,
                            "layer": layer, "free_mm": round(max(free, 0.0), 3)})
    return out


def covered_pads(pcb: Path | str, clearance_mm: float) -> list[dict[str, Any]]:
    """``[{"pad": "Pad 2 [N] of NT1", "uuid", "net", "joined_to", "layer", "free_mm"}]``: every
    pad on one copper layer whose position is less than ``clearance_mm`` from copper of no net
    that its footprint draws from it to a pad of another net, without a net tie between them."""
    text = Path(pcb).read_text(errors="replace")
    if not has_copper_graphics(text):
        return []
    doc = sexpr.loads(text)
    header = [n for n in doc if sexpr.tag_of(n) not in (
        "footprint", "segment", "arc", "via", "zone") and
        not str(sexpr.tag_of(n) or "").startswith("gr_")]
    return [row for n in doc if sexpr.tag_of(n) == "footprint"
            and any(str(sexpr.tag_of(c) or "").startswith("fp_") for c in n)
            for row in _covered(_Footprint(header, n), clearance_mm)]


__all__ = ["covered_pads"]
