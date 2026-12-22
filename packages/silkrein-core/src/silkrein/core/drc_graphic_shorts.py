"""Shorts through copper graphics that ``kicad-cli pcb drc`` does not report (SR-3375).

KiCad's connectivity pass decides the net of every track, via and netted copper
graphic from the PADS of the copper it is joined to. A piece of copper whose
connected cluster holds no pad — or pads of one net only — is quietly given
that net before the rule checks run, so two differently-netted items that touch
or overlap read as one net and nothing is reported: no ``shorting_items``, no
``clearance``, no ``unconnected_items``. Measured on kicad-cli 10.0.0, as stored
and with ``--refill-zones`` alike (``LIMITATIONS.md``, "DRC cannot see a short
between pad-less copper"):

* two netted ``gr_poly`` with no pad on either net: silent at 0 gap, at any
  overlap and when one lies inside the other — while a 1 nm gap is a
  ``clearance`` error;
* a track, via or pad of another net overlapping a netted polygon whose net has
  no pad: silent;
* a no-net copper polygon bridging two such nets: silent;
* the same geometries with a pad on each net: ``shorting_items``, naming the
  same two items this module names.

A board the distributed-element emitter writes is exactly the silent kind: its
strips are netted ``gr_poly`` and it has no footprint at all (the 20 % bandpass
of SR-3343 was a shorted filter with zero DRC errors).

:func:`find_graphic_shorts` therefore checks the geometry itself, by the nets
the FILE declares: every graphic on a copper layer — board-level or inside a
footprint, bezier curves included — against every other-net graphic, track, via
and pad on that layer. :func:`merge_into_report`
adds what KiCad did not already report to the DRC report as ``shorting_items``
errors (the precedent is the SR-2727 NPTH merge), so every consumer that reads the
report as pass/fail sees them.

Cost is proportional to the board's copper graphics: a board with none is
answered from a text scan, without parsing it.

Footprint graphics (SR-3401): kicad-cli does not re-net a graphic inside a
footprint, nor copper text, so it reports each of them against any netted copper
it meets, pad or no pad. They are read here all the same — a footprint graphic
is a link in a chain of no-net copper (:mod:`.drc_nonet_chains`), and two netted
graphics of ONE footprint are the pair KiCad never compares — and whatever KiCad
already names is dropped by the merge.

Not checked here (named in the result's ``not_checked`` where it can be
counted): zone fills (KiCad reports a stored fill that touches as ``clearance``
and a refill carves the pour clear), copper TEXT (KiCad reports it against every
netted item in every probe, and its outline is KiCad's font to draw), and
pad-less tracks or vias that touch other-net copper with no graphic involved —
those are :mod:`.drc_track_shorts` (SR-3400), which shares this module's board
reader.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import sexpr
from .copper_geometry import (
    KINDS,
    Shape,
    _at,
    _is_filled,
    _Reader,
    _s,
    _stroke_width,
    _xy,
)
from .copper_raster import rot
from .legacy_keys import is_ours, with_old_keys

#: Two shapes this close or closer are in contact (mm): half of KiCad's 1 nm
#: unit. KiCad reports a 1 nm gap as a ``clearance`` error by itself; 0 it does not.
TOUCH_TOL_MM = 0.5e-6

#: Chord error of a flattened arc or circle (mm).
MAX_ERR_MM = 0.001

NOTE = ("different-net copper in contact through a copper graphic: kicad-cli re-nets "
        "copper whose net has no pad and reports nothing")

#: KiCad violation types that already say "these two items collide".
_COLLISION_TYPES = frozenset({"shorting_items", "clearance", "tracks_crossing"})

#: The shapes the check reads, on the board (``gr_``) or in a footprint (``fp_``).
#: Copper TEXT is not one of them, so a board whose only copper graphic is text is
#: not parsed for it (it is counted in ``not_checked`` when another graphic causes
#: the parse).
_GRAPHIC_RE = re.compile(r"\((?:gr|fp)_(?:poly|rect|circle|line|arc|curve)\b")
_PAREN_OR_STRING_RE = re.compile(r'[()]|"(?:[^"\\]|\\.)*"')
_CU_LAYER_RE = re.compile(r'\(layers?\s[^()]*\.Cu\b')
_GRAPHIC_NAMES = {"poly": "Polygon", "rect": "Rectangle", "circle": "Circle",
                  "line": "Line", "arc": "Arc", "curve": "Curve"}

Part = tuple[np.ndarray, float]                 # (core points (n, 2), inflate radius)


@dataclass
class _Item:
    kind: str                                   # graphic | track | via | pad
    desc: str                                   # KiCad-style, layer left out
    net: str
    uuid: str
    #: ``{layer: [Part, ...]}``
    parts: dict[str, list[Part]] = field(default_factory=dict)
    span: str = ""                              # a via's "F.Cu - B.Cu"
    #: how far the drawn shape may fall short of the true one (a flattened curve)
    slack: float = 0.0
    owner: str = ""                             # a footprint graphic's reference

    def describe(self, layer: str) -> str:
        if self.kind == "pad":                  # "Pad 1 [B] of U1", already netted
            return f"{self.desc} on {layer}"
        of = f" of {self.owner}" if self.owner else ""
        return f"{self.desc} [{self.net or '<no net>'}]{of} on {self.span or layer}"


# -- the cheap gate -------------------------------------------------------------
def has_copper_graphics(text: str) -> bool:
    """True when the board text holds a ``gr_*`` or ``fp_*`` shape on a copper layer.

    A pad primitive is also spelled ``gr_poly`` but carries no layer, so it does
    not count; nor does anything on ``Edge.Cuts``, silk or a courtyard.
    """
    for m in _GRAPHIC_RE.finditer(text):
        # a shape's own layer is the first one written after it opens; when that is
        # not copper (silk, a courtyard — most of a footprint) it cannot be ours.
        # When it is, it may still be a later item's (a pad primitive has none), so
        # the parentheses are walked to make sure
        k = text.find("(layer", m.end())
        if k < 0:
            return False
        if ".Cu" not in text[k:text.find(")", k)]:
            continue
        depth = 0
        for tok in _PAREN_OR_STRING_RE.finditer(text, m.start()):
            ch = tok.group()
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    if _CU_LAYER_RE.search(text, m.start(), tok.end()):
                        return True
                    break
    return False


# -- geometry -------------------------------------------------------------------
def _core(shape: Shape) -> Part | None:
    """A shape as a point, segment or polygon grown by a radius."""
    op, a = shape.op, shape.args
    if op == "circle":
        return np.array([[a[0], a[1]]], dtype=float), float(a[2])
    if op == "capsule":
        return np.array([a[0], a[1]], dtype=float), float(a[2]) / 2.0
    if op == "rrect":
        cx, cy, w, h, rad, deg = a
        rad = max(0.0, min(float(rad), w / 2.0, h / 2.0))
        hw, hh = w / 2.0 - rad, h / 2.0 - rad
        pts = []
        for u, v in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
            du, dv = rot(u, v, -deg)
            pts.append((cx + du, cy + dv))
        return np.array(pts, dtype=float), rad
    if op == "poly" and len(a[0]) >= 3:
        return np.array(a[0], dtype=float), 0.0
    return None


def _bbox(parts: list[Part]) -> tuple[float, float, float, float]:
    lo = np.min([p.min(axis=0) - r for p, r in parts], axis=0)
    hi = np.max([p.max(axis=0) + r for p, r in parts], axis=0)
    return float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])


def _edges(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if len(pts) <= 2:
        return pts[:1], pts[-1:]
    return pts, np.roll(pts, -1, axis=0)


def _cross(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    return u[..., 0] * v[..., 1] - u[..., 1] * v[..., 0]


def _point_segment(p: np.ndarray, a: np.ndarray, b: np.ndarray):
    """Distance from points ``p`` to segments ``a→b`` and the nearest point on each."""
    ab = b - a
    ll = np.sum(ab * ab, axis=-1)
    t = np.clip(np.sum((p - a) * ab, axis=-1) / np.where(ll > 0.0, ll, 1.0), 0.0, 1.0)
    near = a + t[..., None] * ab
    return np.hypot(*np.moveaxis(p - near, -1, 0)), near


def _inside(pt: np.ndarray, poly: np.ndarray) -> bool:
    """Even-odd test of one point against a polygon."""
    a, b = poly, np.roll(poly, -1, axis=0)
    straddle = (a[:, 1] > pt[1]) != (b[:, 1] > pt[1])
    if not straddle.any():
        return False
    a, b = a[straddle], b[straddle]
    x = a[:, 0] + (pt[1] - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
    return bool(np.count_nonzero(x > pt[0]) % 2)


def core_distance(pa: np.ndarray, pb: np.ndarray) -> tuple[float, tuple[float, float]]:
    """Distance between two cores (0 when they cross or one holds the other) and a
    point where it is attained."""
    a1, a2 = (x[:, None, :] for x in _edges(pa))
    b1, b2 = (x[None, :, :] for x in _edges(pb))
    da, db = a2 - a1, b2 - b1
    o1, o2 = _cross(da, b1 - a1), _cross(da, b2 - a1)
    o3, o4 = _cross(db, a1 - b1), _cross(db, a2 - b1)
    crossing = (o1 * o2 < 0.0) & (o3 * o4 < 0.0)
    if crossing.any():
        i, j = np.argwhere(crossing)[0]
        t = o3[i, j] / (o3[i, j] - o4[i, j])
        at = a1[i, 0] + t * da[i, 0]
        return 0.0, (float(at[0]), float(at[1]))
    best, where = np.inf, (float(pa[0][0]), float(pa[0][1]))
    for p, s, e in ((a1, b1, b2), (a2, b1, b2), (b1, a1, a2), (b2, a1, a2)):
        d, near = _point_segment(p, s, e)
        k = np.unravel_index(np.argmin(d), d.shape)
        if d[k] < best:
            best, where = float(d[k]), (float(near[k][0]), float(near[k][1]))
    if best > 0.0:
        # no edge meets an edge, so each core is wholly inside or outside the other
        if len(pb) >= 3 and _inside(pa[0], pb):
            return 0.0, (float(pa[0][0]), float(pa[0][1]))
        if len(pa) >= 3 and _inside(pb[0], pa):
            return 0.0, (float(pb[0][0]), float(pb[0][1]))
    return best, where


def contact(parts_a: list[Part], parts_b: list[Part],
            tol: float = TOUCH_TOL_MM) -> tuple[float, float] | None:
    """Where two items' copper touches or overlaps, or ``None``."""
    for pa, ra in parts_a:
        for pb, rb in parts_b:
            d, where = core_distance(pa, pb)
            if d - ra - rb <= tol:
                return where
    return None


# -- reading the board ----------------------------------------------------------
class _Board:
    def __init__(self, doc: list):
        self.rd = _Reader(doc, MAX_ERR_MM)
        self.nets: dict[int, str] = {}
        for node in doc:
            if sexpr.tag_of(node) == "net" and len(node) >= 3 and isinstance(node[1], int):
                self.nets[node[1]] = str(node[2])
        self.graphics: list[_Item] = []
        self.others: list[_Item] = []
        self.tied: set[frozenset[str]] = set()
        self.footprint_graphics = 0
        for node in doc:
            tag = sexpr.tag_of(node) or ""
            if tag in ("segment", "arc"):
                item = self._add(self.others, "track", "Track", node, self.rd.track, node)
                if item is not None and tag == "arc":
                    item.slack = MAX_ERR_MM
            elif tag == "via":
                item = self._add(self.others, "via", "Via", node, self.rd.via, node)
                if item is not None:
                    span = [_s(x) for x in (sexpr.first(node, "layers") or [])[1:]]
                    item.span = " - ".join(span[:2])
            elif tag == "footprint":
                self._footprint(node)
            elif tag.startswith("gr_"):
                self._graphic(node, tag[3:], lambda x, y: (x, y))

    def _graphic(self, node: list, kind: str, tf, owner: str = "") -> _Item | None:
        """One ``gr_*`` / ``fp_*`` shape as an item of :attr:`graphics`. ``tf`` maps
        its coordinates to board mm; ``owner`` is its footprint's reference."""
        name = _GRAPHIC_NAMES.get(kind, kind)
        item = self._add(self.graphics, "graphic", name, node, self.rd.graphic, node, tf)
        if item is not None:
            item.owner = owner
            self._curves(item, kind, node, tf)
        return item

    @staticmethod
    def _curves(item: _Item, kind: str, node: list, tf) -> None:
        """A filled circle is kept exact; any other curve was flattened to chords
        that lie inside it by up to :data:`MAX_ERR_MM`, which becomes its slack."""
        c, e = _xy(sexpr.first(node, "center")), _xy(sexpr.first(node, "end"))
        if kind == "circle" and c and e and _is_filled(node):
            r = float(np.hypot(e[0] - c[0], e[1] - c[1])) + _stroke_width(node) / 2.0
            item.parts = {layer: [(np.array([tf(*c)], dtype=float), r)]
                          for layer in item.parts}
        elif kind in ("circle", "arc", "curve") or (
                kind == "poly" and sexpr.first(sexpr.first(node, "pts") or [], "arc")):
            item.slack = MAX_ERR_MM

    def net_of(self, node: list) -> str:
        net = sexpr.first(node, "net")
        if net is None or len(net) < 2:
            return ""
        if len(net) > 2 and isinstance(net[2], str):
            return net[2]
        if isinstance(net[1], int):
            return self.nets.get(net[1], f"#{net[1]}") if net[1] else ""
        return _s(net[1])

    def _add(self, into: list[_Item], kind: str, desc: str, node: list, draw, *args,
             ) -> _Item | None:
        """Draw one board item through the copper reader and keep its shapes."""
        self.rd.shapes = {c: {k: [] for k in KINDS} for c in self.rd.copper}
        draw(*args)
        parts: dict[str, list[Part]] = {}
        for layer, kinds in self.rd.shapes.items():
            cores = [c for shapes in kinds.values() for c in map(_core, shapes) if c]
            if cores:
                parts[layer] = cores
        if not parts:
            return None
        uuid = sexpr.value_of(node, "uuid", None) or sexpr.value_of(node, "tstamp", "")
        item = _Item(kind, desc, self.net_of(node), _s(uuid), parts)
        into.append(item)
        return item

    def _footprint(self, node: list) -> None:
        fx, fy, frot = _at(node)

        def tf(u: float, v: float) -> tuple[float, float]:
            # the file keeps a flipped footprint's items already mirrored, on their
            # back-side layers: position and rotation are the whole transform
            du, dv = rot(u, v, -frot)
            return fx + du, fy + dv

        ref = "?"
        for child in node:
            tag = sexpr.tag_of(child)
            if len(child) > 2 and (tag, _s(child[1])) in (
                    ("property", "Reference"), ("fp_text", "reference")):
                ref = _s(child[2])
                break
        pad_nets: dict[str, str] = {}
        for child in node:
            tag = sexpr.tag_of(child) or ""
            if tag == "pad" and len(child) > 3:
                num = _s(child[1])
                item = self._add(self.others, "pad", f"Pad {num}", child,
                                 self.rd.pad, child, fx, fy, frot)
                if item is not None:
                    item.desc = f"Pad {num} [{item.net or '<no net>'}] of {ref}"
                    pad_nets.setdefault(num, item.net)
                    if _flattened_primitive(child):
                        item.slack = MAX_ERR_MM
            elif tag.startswith("fp_") and \
                    any(name.endswith(".Cu") for name in _layers(child)) and \
                    self._graphic(child, tag[3:], tf, owner=ref) is not None:
                self.footprint_graphics += 1
        # KiCad's net tie: the pads of one group may be joined by copper
        for group in (sexpr.first(node, "net_tie_pad_groups") or [])[1:]:
            nets = {pad_nets.get(n.strip(), "") for n in str(group).split(",")} - {""}
            self.tied.update(frozenset((a, b)) for a in nets for b in nets if a < b)


def _flattened_primitive(pad: list) -> bool:
    """True when a custom pad holds a primitive the reader flattened to chords: an
    arc, a stroked circle or a polygon with an arc in it (a filled circle is exact)."""
    for prim in (sexpr.first(pad, "primitives") or [])[1:]:
        tag = sexpr.tag_of(prim) if isinstance(prim, list) else None
        if tag == "gr_arc" or (tag == "gr_circle" and not _is_filled(prim)) or (
                tag == "gr_poly" and sexpr.first(sexpr.first(prim, "pts") or [], "arc")):
            return True
    return False


def _layers(node: list) -> list[str]:
    lay = sexpr.first(node, "layers") or sexpr.first(node, "layer") or []
    return [_s(x) for x in lay[1:]]


# -- the check ------------------------------------------------------------------
def _entry(item: _Item, layer: str, where: tuple[float, float]) -> dict[str, Any]:
    return {"description": item.describe(layer),
            "pos": {"x": round(where[0], 6), "y": round(where[1], 6)},
            "uuid": item.uuid}


def _violation(items: list[_Item], nets: list[str], layer: str,
               where: tuple[float, float], note: str = NOTE) -> dict[str, Any]:
    return with_old_keys({
        "description": f"Items shorting two nets (nets {nets[0]} and {nets[1]})",
        "items": [_entry(i, layer, where) for i in items],
        "severity": "error", "type": "shorting_items",
        "silkrein_note": note,
        "silkrein_short": {"layer": layer, "nets": nets,
                           "at": {"x": round(where[0], 6), "y": round(where[1], 6)}}})


def _candidates(layer: str, items: list[_Item]):
    rows = [(i, _bbox(i.parts[layer])) for i in items if layer in i.parts]
    return [r[0] for r in rows], np.array([r[1] for r in rows], dtype=float).reshape(-1, 4)


def _shorts_on(layer: str, board: _Board, tol: float) -> list[dict[str, Any]]:
    subjects = [g for g in board.graphics if layer in g.parts]
    if not subjects:
        return []
    items, boxes = _candidates(layer, board.graphics + board.others)
    out: list[dict[str, Any]] = []
    done: set[frozenset[int]] = set()
    for g in subjects:
        x0, y0, x1, y1 = _bbox(g.parts[layer])
        pad = tol + 2.0 * MAX_ERR_MM
        near = np.flatnonzero((boxes[:, 0] <= x1 + pad) & (boxes[:, 2] >= x0 - pad) &
                              (boxes[:, 1] <= y1 + pad) & (boxes[:, 3] >= y0 - pad))
        touched: dict[str, tuple[_Item, tuple[float, float]]] = {}
        for k in near:
            o = items[k]
            if o is g or not o.net or o.net == g.net or (g.net and o.net in touched) \
                    or frozenset((g.net, o.net)) in board.tied \
                    or frozenset((id(g), id(o))) in done:
                continue
            where = contact(g.parts[layer], o.parts[layer], tol + g.slack + o.slack)
            if where is None:
                continue
            if g.net:
                done.add(frozenset((id(g), id(o))))
                out.append(_violation([g, o], [g.net, o.net], layer, where))
            else:
                touched.setdefault(o.net, (o, where))
        # a no-net graphic is only a short when it joins two nets
        nets = sorted(touched)
        pair = next(((a, b) for i, a in enumerate(nets) for b in nets[i + 1:]
                     if frozenset((a, b)) not in board.tied), None)
        if pair:
            (ia, where), (ib, _) = touched[pair[0]], touched[pair[1]]
            out.append(_violation([g, ia, ib], list(pair), layer, where))
    return out


def find_graphic_shorts(pcb: Path | str, *, tol_mm: float = TOUCH_TOL_MM,
                        text: str | None = None, board: _Board | None = None,
                        ) -> dict[str, Any]:
    """Every different-net contact through a copper graphic of ``pcb``, board-level
    or inside a footprint.

    Returns ``{"checked": True, "copper_graphics": n, "netted_graphics": k,
    "footprint_graphics": f, "violations": [...], "not_checked": {...},
    "tied_nets": [...], "elapsed_s": t}`` (``f`` of the ``n`` are footprint
    graphics). Each violation is shaped like KiCad's ``shorting_items``
    (two items, or three when a no-net graphic bridges two nets: the graphic
    first) with ``silkrein_short`` giving the layer, the two nets and the
    place. Nets are the ones the file declares; the pads of one
    ``net_tie_pad_groups`` group tie their nets, and tied nets are not reported.
    ``text`` / ``board`` hand in a board already read (the track check of SR-3400
    shares the parse).
    """
    t0 = time.perf_counter()
    if board is None:
        if text is None:
            text = Path(pcb).read_text(errors="replace")
        if not has_copper_graphics(text):
            return {"checked": True, "copper_graphics": 0, "netted_graphics": 0,
                    "footprint_graphics": 0,
                    "violations": [], "not_checked": {}, "tied_nets": [],
                    "elapsed_s": round(time.perf_counter() - t0, 4)}
        board = _Board(sexpr.loads(text))
    violations: list[dict[str, Any]] = []
    for layer in board.rd.copper:
        violations.extend(_shorts_on(layer, board, tol_mm))
    not_checked = {k: v for k, v in board.rd.not_counted.items()
                   if k.startswith("copper_")}
    return {"checked": True, "copper_graphics": len(board.graphics),
            "netted_graphics": sum(1 for g in board.graphics if g.net),
            "footprint_graphics": board.footprint_graphics,
            "violations": violations, "not_checked": not_checked,
            "tied_nets": sorted(sorted(p) for p in board.tied),
            "elapsed_s": round(time.perf_counter() - t0, 4)}


def _kicad_pairs(report: dict) -> set[frozenset[str]]:
    pairs: set[frozenset[str]] = set()
    for v in report.get("violations", []):
        if v.get("type") in _COLLISION_TYPES and not is_ours(v):
            uuids = [i.get("uuid") for i in v.get("items", [])]
            pairs.update(frozenset((a, b)) for a in uuids for b in uuids if a != b)
    return pairs


def merge_into_report(pcb: Path | str, report: dict | None,
                      report_file: Path | str | None = None) -> dict[str, Any] | None:
    """Add the shorts KiCad did not report to ``report`` (and its file).

    A contact KiCad already names — a collision violation holding the same two
    items, whatever its severity — is counted in ``already_reported`` and left to
    KiCad's own entry and the board's own severities. Returns the summary
    (``violations`` replaced by ``shorts``, the number merged), or ``None`` when
    there is no report to merge into.
    """
    if report is None:
        return None
    new, summary = split_reported(find_graphic_shorts(pcb), report)
    if new:
        report.setdefault("violations", []).extend(new)
        if report_file is not None:
            Path(report_file).write_text(json.dumps(report, indent=2))
    return summary


def split_reported(found: dict[str, Any], report: dict,
                   ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``found``'s violations that ``report`` does not already name, and the summary
    (``violations`` replaced by ``shorts`` and ``already_reported``)."""
    found = dict(found)
    seen = _kicad_pairs(report)
    new, known = [], 0
    for v in found.pop("violations"):
        uuids = [i["uuid"] for i in v["items"]]
        # two items: that pair; a bridge: the graphic with either net's item
        if any(frozenset((uuids[0], u)) in seen for u in uuids[1:]):
            known += 1
        else:
            new.append(v)
    return new, {**found, "shorts": len(new), "already_reported": known}


__all__ = ["NOTE", "TOUCH_TOL_MM", "contact", "core_distance", "find_graphic_shorts",
           "has_copper_graphics", "merge_into_report", "split_reported"]
