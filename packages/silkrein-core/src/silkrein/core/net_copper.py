"""How many separate pieces of copper a net is in, and which pads are on each (#989).

:func:`copper_pieces` reads a parsed board, so a ``.kicad_pcb`` and the board open in
KiCad (whose text KiCad gives) get one answer from one function. ``count`` is KiCad's:
the net's ``unconnected_items`` in its DRC, plus one.

**The rule, measured on KiCad 10.0.9** (``tests/test_copper_pieces_989.py`` holds each
line against a live DRC). Two items of a net are one piece where their copper overlaps on
a layer, whether or not a track ends there: two tracks that cross in their middles are
joined, and so is a track that only runs over the corner of a pad. Then:

* a via or a plated pad joins every layer it spans. Where an unused land is taken off
  (``remove_unused_layers``) only the hole counts, and a pour touches it only on the
  layers ``zone_layer_connections`` names, when the file has that list;
* each filled polygon is an item of its own. A piece made of fills alone is not in
  ``count``: KiCad asks for no connection to it. ``fills_alone`` says how many there are;
* a track, a via or a drawing with nothing else on it is a piece, and KiCad does ask;
* pads that the footprint calls a jumper are one piece. Net-tie pads are not;
* a pad with no copper (a paste aperture, a bare hole) is on no piece.

**A count is given only when it is certain.** A wrong "one piece" reads as a finished net,
so ``count`` is ``None`` and ``not_decided`` says why when:

* a zone has no stored fill, or one in the form KiCad 6 wrote, on any of its layers;
* a fill is stale: it reaches out of its zone's outline, or copper of another net lies in
  it, which no fresh fill allows. The second is the sign
  ``analysis.pdn_reference_plane.detect_stale_fills`` goes by, looked for here over the
  whole of a track and not at its two ends, since a track through a pour cuts it;
* copper of another net touches the net's own. KiCad moves such a track to the net of the
  pad it finds first, so its count depends on more than the net;
* what decides the count is closer than :data:`TOLERANCE_MM`, or is a land, a text or a
  drawing on no net, that KiCad reads in a way of its own.

A fill that another edit made stale (a track taken away, a wider clearance) has no sign in
the board: the answer is for the fill as it is stored.
"""
from __future__ import annotations

import itertools
from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np
import sexpdata

from . import sexpr
from .analysis.net_route_path import _Sets
from .copper_geometry import Shape, _at, _expand_copper, _layers_of, _pts, _Reader
from .copper_overlap import (
    TOLERANCE_MM,
    Blob,
    blobs,
    box_at,
    chamfered,
    gap,
    to_segments,
    touch,
)
from .copper_raster import rot

#: Before this format a file that does not say ``(filled_areas_thickness no)`` holds fills
#: to be drawn with a pen of the zone's minimum width.
_FILLS_AS_DRAWN = 20250210
#: How many pieces are listed, and pads on each.
MAX_PIECES, MAX_PADS = 20, 12
_CHORD_MM = 0.001
#: One step of KiCad's grid, and half of the next: a corner rounded on to a slanting edge.
_NM = 1.5e-6


@dataclass
class _Item:
    """One thing of copper. ``sure`` is what is copper for certain on each layer and
    ``land`` what may be there besides."""
    kind: str                       # pad | via | track | drawing | fill
    net: str
    sure: dict[str, list[Blob]] = field(default_factory=dict)
    land: dict[str, list[Blob]] = field(default_factory=dict)
    pad: str = ""                   # "U1.3"
    part: int = -1                  # which footprint
    number: str = ""
    no_pour: frozenset[str] = frozenset()   # layers where a pour does not connect


def _yes(node: list, tag: str) -> bool:
    found = sexpr.first(node, tag)
    return found is not None and (len(found) < 2
                                  or (sexpr._sym(found[1]) or str(found[1])) in ("yes", "true"))


def _drilled(node: list, at: tuple[float, float]) -> Blob | None:
    """The hole of a pad or a via, a slot as the largest circle in it."""
    drill = sexpr.first(node, "drill")
    size = [float(v) for v in (drill or [])[1:] if isinstance(v, (int, float))]
    return Blob([at], min(size) / 2) if size else None


def _drop_lands(item: _Item, node: list, at: tuple[float, float], outer: set[str]) -> None:
    """Where ``remove_unused_layers`` may have taken a land off, the hole is what is sure."""
    if not _yes(node, "remove_unused_layers"):
        return
    kept = outer if _yes(node, "keep_end_layers") else set()
    hole = _drilled(node, at)
    for layer in [ly for ly in item.sure if ly not in kept]:
        item.land[layer] = item.sure[layer]
        item.sure[layer] = [hole] if hole else []
    if (named := sexpr.first(node, "zone_layer_connections")) is not None:
        listed = {str(sexpr._sym(n) or n) for n in named[1:]}
        item.no_pour = frozenset(ly for ly in item.land if ly not in listed)


class NetCopper:
    """The copper of a board, item by item. ``board`` has the parsed file (``root``), its
    copper layers (``copper``, front to back) and says an item's net (``net_of``)."""

    def __init__(self, board):
        self.board = board
        self.items: list[_Item] = []
        #: net -> why the copper of one of its items is not known
        self.unread: dict[str, str] = {}
        self.jumpers: dict[int, list[frozenset[str] | None]] = {}
        self._read = _Reader(board.root, _CHORD_MM)
        self._read.copper = board.copper
        version = sexpr.value_of(board.root, "version")
        self._thick_fills = isinstance(version, int) and version < _FILLS_AS_DRAWN
        self._parts = itertools.count()
        for node in board.root:
            self._add(node)
        self._index()

    def _add(self, node: list) -> None:
        tag = sexpr.tag_of(node)
        if tag in ("segment", "arc"):
            self._track(node)
        elif tag == "via":
            self._via(node)
        elif tag == "zone":
            self._zone(node)
        elif tag == "footprint":
            self._footprint(node)
        elif tag and tag.startswith("gr_"):
            self._drawing(node)

    def _shapes(self) -> dict[str, list[Blob]]:
        """What the reader has drawn since the last call."""
        rd = self._read
        drawn = {ly: blobs(s for kind in kinds.values() for s in kind)
                 for ly, kinds in rd.shapes.items()}
        rd.shapes = {ly: {k: [] for k in ("zones", "tracks", "pads", "vias", "graphics")}
                     for ly in self.board.copper}
        rd.not_counted.clear()
        return {ly: on for ly, on in drawn.items() if on}

    def _keep(self, item: _Item) -> None:
        if item.sure or item.land:
            self.items.append(item)

    def _track(self, node: list) -> None:
        if sexpr.first(node, "layers") is not None:     # it opens the mask over itself too
            layer = next((ly for ly in _layers_of(node) if ly in self.board.copper), "")
            node = [*node, [sexpdata.Symbol("layer"), layer]]
        self._read.track(node)
        self._keep(_Item("track", self.board.net_of(node), self._shapes()))

    def _via(self, node: list) -> None:
        net = self.board.net_of(node)
        self._read.via(node)
        item = _Item("via", net, self._shapes())
        if sexpr.first(node, "padstack") is not None:
            self.unread[net] = "a via of it has a land of its own on each layer"
        x, y, _ = _at(node)
        _drop_lands(item, node, (x, y), {*list(item.sure)[:1], *list(item.sure)[-1:]})
        self._keep(item)

    def _drawing(self, node: list) -> None:
        on = _expand_copper(_layers_of(node), self.board.copper)
        if not on:
            return
        net = self.board.net_of(node)
        self._read.graphic(node, lambda x, y: (x, y))
        lost = dict(self._read.not_counted)
        if lost and net:
            self.unread[net] = f"it has a {sexpr.tag_of(node)} that is not read"
        self._keep(_Item("drawing", net, self._shapes()))

    def _zone(self, node: list) -> None:
        on = _expand_copper(_layers_of(node), self.board.copper)
        if not on or sexpr.first(node, "keepout") is not None:
            return
        net = self.board.net_of(node)
        fills = [n for n in node if sexpr.tag_of(n) == "filled_polygon"]
        filled = set()
        for fill in fills:
            layer = (_layers_of(fill) or on)[0]
            pts = _pts(fill, _CHORD_MM)
            if len(pts) >= 3:
                filled.add(layer)
                self._keep(_Item("fill", net, {layer: [Blob(pts, solid=True)]}))
        name = str(sexpr.value_of(node, "name", ""))
        said = f"its zone {sexpr.quote(name)}" if name else "a zone of it"
        if missing := [ly for ly in on if ly not in filled]:
            self.unread[net] = (f"{said} has no stored fill on {', '.join(missing)}: fill the "
                                "zones in KiCad, save, and ask again")
        elif self._thick_fills and str(sexpr._sym(sexpr.value_of(
                node, "filled_areas_thickness", "yes"))) != "no":
            self.unread[net] = (f"{said} has a fill in the form of KiCad 6: fill the zones in a "
                                "current KiCad, save, and ask again")
        elif _outside(node, fills):
            self.unread[net] = (f"{said} has a stale fill, copper outside its outline: fill the "
                                "zones in KiCad, save, and ask again")

    def _footprint(self, node: list) -> None:
        part = next(self._parts)
        x, y, angle = _at(node)
        ref = _reference(node)
        groups: list[frozenset[str] | None] = [
            frozenset(str(sexpr._sym(n) or n) for n in group)
            for group in (sexpr.first(node, "jumper_pad_groups") or [])[1:]]
        if _yes(node, "duplicate_pad_numbers_are_jumpers"):
            groups.append(None)
        if groups:
            self.jumpers[part] = groups
        for child in node:
            tag = sexpr.tag_of(child)
            if tag == "zone":
                self._zone(child)
            elif tag == "pad":
                self._pad(child, part, ref, (x, y, angle))

    def _pad(self, node: list, part: int, ref: str, at: tuple[float, float, float]) -> None:
        net, number = self.board.net_of(node), str(sexpr._sym(node[1]) or node[1])
        self._read.pad(node, *at)
        lost = [k for k in self._read.not_counted if k.startswith(("pad_shape", "pad_prim"))]
        first = next((k["pads"][0] for k in self._read.shapes.values() if k["pads"]), None)
        item = _Item("pad", net, self._shapes(), pad=f"{ref}.{number}", part=part, number=number)
        if sexpr.first(node, "padstack") is not None:
            self.unread[net] = f"pad {item.pad} has a land of its own on each layer"
        elif lost:
            self.unread[net] = f"the shape of pad {item.pad} is not read"
        if first is not None and first.op == "rrect" and sexpr.first(node, "chamfer") is not None:
            _cut_corners(item, node, first)
        px, py, _ = _at(node)
        dx, dy = rot(px, py, -at[2])
        _drop_lands(item, node, (at[0] + dx, at[1] + dy),
                    {self.board.copper[0], self.board.copper[-1]})
        self._keep(item)

    # --- who touches whom ---------------------------------------------------

    def _index(self) -> None:
        """Every blob of each layer in one table of boxes."""
        self._by_net: dict[str, list[int]] = {}
        rows: dict[str, list] = {ly: [] for ly in self.board.copper}
        for i, item in enumerate(self.items):
            self._by_net.setdefault(item.net, []).append(i)
            for sure, by_layer in ((True, item.sure), (False, item.land)):
                for layer, on in by_layer.items():
                    rows.setdefault(layer, []).extend((i, b, sure) for b in on)
        self._rows = {ly: r for ly, r in rows.items() if r}
        self._boxes = {ly: np.asarray([b.box for _i, b, _s in r]) for ly, r in self._rows.items()}
        self._blobs_of: dict[int, list[tuple[str, int]]] = {}
        for ly, r in self._rows.items():
            for k, (i, _b, _s) in enumerate(r):
                self._blobs_of.setdefault(i, []).append((ly, k))

    def _beside(self, i: int) -> Iterator[tuple[int, Blob, Blob, bool, str]]:
        """``(j, blob of i, blob of j, both sure, layer)`` of the blobs whose boxes meet."""
        for layer, k in self._blobs_of[i]:
            _i, blob, sure = self._rows[layer][k]
            x0, y0, x1, y1 = blob.box
            box, t = self._boxes[layer], TOLERANCE_MM
            for m in np.nonzero((box[:, 0] <= x1 + t) & (box[:, 2] >= x0 - t)
                                & (box[:, 1] <= y1 + t) & (box[:, 3] >= y0 - t))[0].tolist():
                j, other, also = self._rows[layer][m]
                if j != i:
                    yield j, blob, other, sure and also, layer

    def _joins(self, pair: tuple[int, int], a: Blob, b: Blob, layer: str, *,
               sure: bool) -> bool | None:
        """Whether two items of the net are joined there; ``None`` if it is not certain."""
        met = touch(a, b)
        if met is False:
            return False
        one, other = (self.items[i] for i in pair)
        if "fill" in (one.kind, other.kind) and layer in one.no_pour | other.no_pour:
            return False
        if one.kind == other.kind == "fill":  # KiCad does not see two pours that only cross
            return _share_an_edge(a, b) or None
        return met if sure else None

    def pieces(self, net: str) -> dict:
        """The ``copper_pieces`` of the answer of ``describe_net``."""
        own = self._by_net.get(net, [])
        if not net:
            return not_decided("this is the copper on no net")
        if net in self.unread:
            return not_decided(self.unread[net])
        sure, doubts = _Sets(), []
        todo, seen = list(own), set(own)
        for i in todo:                       # grows: the netless copper reached so far
            mine = self.items[i]
            for j, a, b, both, layer in self._beside(i):
                other = self.items[j]
                if mine.net == other.net == net:
                    if j < i and sure.root(i) != sure.root(j):
                        met = self._joins((i, j), a, b, layer, sure=both)
                        if met:
                            sure.join(i, j)
                        elif met is None:
                            doubts.append((i, j))
                elif mine.net and other.net:
                    if (why := self._stranger(mine, other, a, b, both)) is not None:
                        return not_decided(why)
                elif not other.net and gap(a, b) < TOLERANCE_MM:
                    if mine.kind == "fill" and (why := self._stranger(mine, other, a, b, both)):
                        return not_decided(why)
                    doubts.append((i, j))
                    if j not in seen:
                        seen.add(j)
                        todo.append(j)
        self._join_jumpers(own, sure)
        return self._answer(own, sure, doubts)

    @staticmethod
    def _stranger(mine: _Item, other: _Item, a: Blob, b: Blob, both: bool) -> str | None:
        """What to say of an item not on the net that touches it, if that matters."""
        if mine.kind == "pad" and other.kind in ("pad", "fill"):
            return None                      # a net tie, or the other net's own stale fill
        if not both or gap(a, b) > (-TOLERANCE_MM if mine.kind == "fill" else TOLERANCE_MM):
            return None
        whose = f"net {other.net}" if other.net else "no net"
        what = f"a {other.kind} on {whose}"
        x, y = (max(a.box[0], b.box[0]) + min(a.box[2], b.box[2])) / 2, \
            (max(a.box[1], b.box[1]) + min(a.box[3], b.box[3])) / 2
        if mine.kind == "fill":
            return (f"its stored fill is stale: {what} lies in it at ({x:.3f}, {y:.3f}). Fill "
                    "the zones in KiCad, save, and ask again")
        return f"{what} touches its {mine.kind} at ({x:.3f}, {y:.3f})"

    def _join_jumpers(self, own: list[int], sets: _Sets) -> None:
        """Pads that are one through the part, as the footprint says."""
        first: dict[tuple, int] = {}
        for i in own:
            item = self.items[i]
            for k, group in enumerate(self.jumpers.get(item.part, ())) if item.pad else ():
                if group is None or item.number in group:
                    key = (item.part, k, item.number if group is None else "")
                    sets.join(first.setdefault(key, i), i)

    def _answer(self, own: list[int], sure: _Sets, doubts: list[tuple[int, int]]) -> dict:
        groups: dict[int, list[int]] = {}
        for i in own:
            groups.setdefault(sure.root(i), []).append(i)
        maybe, holds = _Sets(), set(groups)      # holds: the roots with copper of the net
        for i, j in doubts:
            a, b = (maybe.root(sure.root(n)) for n in (i, j))
            if a == b:
                continue
            if a in holds and b in holds:
                return not_decided(self._in_doubt((i, j)))
            maybe.join(a, b)
            holds |= {maybe.root(a)} if holds & {a, b} else set()
        kinds = [{self.items[i].kind for i in g} for g in groups.values()]
        rows = [self._row(g) for g, k in zip(groups.values(), kinds, strict=True) if k != {"fill"}]
        rows.sort(key=lambda r: (-r["pad_count"], -r["tracks"] - r["vias"], r["pads"]))
        out = {"count": len(rows), "pieces": rows[:MAX_PIECES],
               "fills_alone": sum(k == {"fill"} for k in kinds), "not_decided": None}
        if len(rows) > MAX_PIECES:
            out["pieces_not_listed"] = len(rows) - MAX_PIECES
        return out

    def _in_doubt(self, pair: tuple[int, int]) -> str:
        one, other = (self.items[i] for i in pair)
        if not other.net:
            return f"copper on no net (a {other.kind}) touches it and may join two of its pieces"
        said = " and ".join(f"pad {it.pad}" if it.pad else f"a {it.kind}" for it in (one, other))
        return f"whether {said} are joined is too close to tell: look at them in KiCad"

    def _row(self, group: list[int]) -> dict:
        items = [self.items[i] for i in group]
        pads = sorted({it.pad for it in items if it.kind == "pad"})
        return {"pads": pads[:MAX_PADS], "pad_count": sum(it.kind == "pad" for it in items),
                "tracks": sum(it.kind == "track" for it in items),
                "vias": sum(it.kind == "via" for it in items),
                "fills": sum(it.kind == "fill" for it in items)}


def not_decided(why: str) -> dict:
    """The answer when there is none: never a number."""
    return {"count": None, "pieces": [], "fills_alone": None, "not_decided": why}


def _outside(zone: list, fills: list[list]) -> bool:
    """Whether a fill reaches out of the zone's outline, as one does that was filled before
    the outline was drawn smaller. A rounded corner may cut an inner corner of it."""
    outline = Blob(_pts(sexpr.first(zone, "polygon"), _CHORD_MM), solid=True)
    for fill in fills:
        pts = np.asarray(_pts(fill, _CHORD_MM))
        for some in (pts[k:k + 512] for k in range(0, len(pts), 512)):
            out = some[~outline.holds(some)]
            if len(out) and to_segments(out, outline.p, outline.q).min(axis=1).max(
                    ) > _smoothing(zone) + TOLERANCE_MM:
                return True
    return False


def _smoothing(zone: list) -> float:
    fill = sexpr.first(zone, "fill")
    return float(sexpr.value_of(fill, "radius", 0.0)) if fill else 0.0


def _reference(node: list) -> str:
    for child in node:
        if sexpr.tag_of(child) in ("property", "fp_text") and len(child) > 2 and str(
                sexpr._sym(child[1]) or child[1]).lower() == "reference":
            return str(sexpr._sym(child[2]) or child[2])
    return ""


def _share_an_edge(a: Blob, b: Blob) -> bool:
    """Corners of one polygon in the other, or on its edge, at two places: how KiCad joins
    two pours. It fills zones of one net and unlike priority edge to edge, to the nm."""
    met = []
    for one, two in ((a, b), (b, a)):
        x0, y0, x1, y1 = two.box
        p = one.p[(one.p[:, 0] >= x0 - _NM) & (one.p[:, 0] <= x1 + _NM)
                  & (one.p[:, 1] >= y0 - _NM) & (one.p[:, 1] <= y1 + _NM)]
        for pts in (p[k:k + 64] for k in range(0, len(p), 64)):
            near = two.edges((*pts.min(axis=0), *pts.max(axis=0)), _NM)
            on = two.holds(pts)
            if len(near):
                on |= to_segments(pts, two.p[near], two.q[near]).min(axis=1) <= _NM
            met.extend(pts[on])
            if len(met) > 1 and np.ptp(np.asarray(met), axis=0).max() > TOLERANCE_MM:
                return True
    return False


def _cut_corners(item: _Item, node: list, shape: Shape) -> None:
    """A pad with chamfers, its other corners sharp or round: a round one is sure up to its
    chord, and out to the sharp corner it may be copper."""
    cx, cy, w, h, round_, angle = shape.args
    chamfer = float(sexpr.value_of(node, "chamfer_ratio", 0.0)) * min(w, h)
    sure = chamfered(shape.args, chamfer,
                     (str(sexpr._sym(n) or n) for n in sexpr.first(node, "chamfer")[1:]))
    for layer in item.sure:
        item.sure[layer] = [sure]
        if round_:
            item.land[layer] = [box_at(cx, cy, w / 2, h / 2, angle)]


def copper_pieces(board, net: str) -> dict:
    """``{count, pieces, fills_alone, not_decided}`` of ``net`` on a parsed board."""
    try:
        return NetCopper(board).pieces(net)
    except (ValueError, TypeError, IndexError, KeyError) as exc:
        return not_decided(f"its copper cannot be read: {type(exc).__name__}: {exc}")


__all__ = ["MAX_PADS", "MAX_PIECES", "TOLERANCE_MM", "NetCopper", "copper_pieces",
           "not_decided"]
