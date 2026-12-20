"""Track / via shorts that ``kicad-cli pcb drc`` does not report (SR-3400).

The second half of SR-3375 (:mod:`.drc_graphic_shorts` is the first): kicad-cli
10.0.0 takes the net of every track and via from the PADS of the copper cluster
it is joined to. A track or via whose cluster holds no pad of its own net is
given the net of what it touches before the rule checks run, so with no copper
graphic involved these are all silent, on every copper layer, as stored and
with ``--refill-zones`` alike (``LIMITATIONS.md``, "DRC cannot see a short
between pad-less copper"):

* a track crossing, ending on or lying over a track of another net;
* a track through, ending in or grazing a pad of another net;
* a via on a track, in a pad or over a via of another net.

Put a pad on each net and the same geometry is ``tracks_crossing`` /
``shorting_items`` / ``clearance``. A routed stub, a stitching via or a whole
pad-less net (an RF structure, a coupon) that lands on another net therefore
passes DRC with at most a ``track_dangling`` warning.

:func:`find_track_shorts` checks the geometry by the nets the FILE declares:
every track and via against every other-net track, via and pad on the same
layer. It does not work out which clusters KiCad re-nets — that would need
KiCad's whole connectivity (zone fills, footprint copper) and a wrong guess
either misses or doubles. Instead every different-net contact is found, and
:func:`merge_into_report` drops the ones KiCad's own report already names.

Cost, since this runs on every routed board: one parse of the board (shared
with the graphic check), a sort-and-sweep over the bounding boxes on each layer
that keeps only different-net neighbours, and a vectorised distance over those
(segment / segment and segment / rectangle; anything else — a custom or
trapezoid pad — goes through :func:`.drc_graphic_shorts.core_distance`). A board
with no track or via is answered from a text scan.

A track or via with NO net is reported when it directly joins two nets (KiCad:
silent bare, ``tracks_crossing`` twice anchored), not when it touches one.

A CHAIN of no-net tracks, vias and graphics that joins two nets is
:mod:`.drc_nonet_chains` (SR-3401), run by the same :func:`merge_into_report`.

Not checked here: pad against pad (both nets have a pad, KiCad reports it),
zone fills (KiCad reports a stored fill as ``clearance``; a refill carves), a
no-net PAD (KiCad reports it against any netted copper), and the inner layers
of a via or pad that drops its unused annular rings (only the barrel is left
there; counted in ``not_checked``).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import drc_graphic_shorts as gs
from . import drc_nonet_chains as nc
from . import sexpr
from .drc_graphic_shorts import MAX_ERR_MM, TOUCH_TOL_MM

NOTE = ("different-net track / via / pad copper in contact: kicad-cli re-nets a track "
        "or via whose net has no pad in its copper and reports nothing")

_TRACK_RE = re.compile(r"\((?:segment|via|arc)\s")

#: Candidate pairs handled per sweep chunk (bounds the working arrays).
_CHUNK_PAIRS = 1_000_000


def without_zones(text: str) -> str:
    """``text`` with its board-level ``(zone …)`` blocks cut out.

    Neither check reads a zone, and the stored fills are most of a poured board's
    bytes (solar_charger: 2.0 MB → 0.8 MB), so the parse is what this saves. It
    relies on how KiCad lays the file out — a top-level item opens at one tab and
    closes with a lone ``\t)`` line; a block that does not balance its parentheses
    that way (another writer, a parenthesis inside a name) is left in."""
    out, pos = [], 0
    while True:
        a = text.find("\n\t(zone", pos)
        b = text.find("\n\t)\n", a) if a >= 0 else -1
        if b < 0:
            break
        # another item opening first means this zone closed some other way (all on one
        # line, say): the lone ``)`` found is that item's, which must not go too (#264)
        c = text.find("\n\t(", a + 1, b)
        end = c if c >= 0 else b + 3
        block = text[a:end]
        out.append(text[pos:a] if block.count("(") == block.count(")") else text[pos:end])
        pos = end
    out.append(text[pos:])
    return "".join(out)


# -- the parts of one layer ------------------------------------------------------
class _Layer:
    """Every track / via / pad part on one layer as flat arrays.

    A part is one point, segment or polygon core grown by a radius. ``seg`` holds
    the first and last core point (a point is a zero-length segment); ``quad``
    marks a four-point core (a rect / roundrect pad), whose corners are in
    ``corners``; ``other`` marks any other polygon."""

    def __init__(self, layer: str, items: list[gs._Item], net_id: dict[str, int]):
        rows = [(k, pts, r) for k, it in enumerate(items)
                for pts, r in it.parts.get(layer, ())]
        n = len(rows)
        self.item = np.fromiter((r[0] for r in rows), dtype=np.int64, count=n)
        self.radius = np.fromiter((r[2] for r in rows), dtype=float, count=n)
        self.cores = [r[1] for r in rows]
        size = np.fromiter((len(c) for c in self.cores), dtype=np.int64, count=n)
        self.seg = np.zeros((n, 2, 2))
        self.corners = np.zeros((n, 4, 2))
        self.box = np.zeros((n, 4))
        for k, c in enumerate(self.cores):
            self.seg[k, 0], self.seg[k, 1] = c[0], c[-1]
            if len(c) == 4:
                self.corners[k] = c
            self.box[k, :2], self.box[k, 2:] = c.min(axis=0), c.max(axis=0)
        self.box[:, :2] -= self.radius[:, None]
        self.box[:, 2:] += self.radius[:, None]
        self.quad = size == 4
        self.other = (size == 3) | (size > 4)
        self.net = np.fromiter((net_id[items[k].net] for k in self.item), dtype=np.int64,
                               count=n)
        self.is_pad = np.fromiter((items[k].kind == "pad" for k in self.item), dtype=bool,
                                  count=n)
        self.slack = np.fromiter((items[k].slack for k in self.item), dtype=float, count=n)


def _near_pairs(lay: _Layer, pad: float):
    """Yield ``(i, j)`` index arrays of parts whose boxes come within ``pad`` and
    that could be a short: different nets, not pad against pad, and no pad without
    a net (a track or via without one may still bridge two nets)."""
    n = len(lay.item)
    order = np.argsort(lay.box[:, 0], kind="stable")
    box, net, is_pad = lay.box[order], lay.net[order], lay.is_pad[order]
    # the parts after ``k`` (by left edge) whose left edge is not past k's right edge
    count = np.searchsorted(box[:, 0], box[:, 2] + pad, side="right") - np.arange(n) - 1
    ends = np.cumsum(count)
    start = 0
    while start < n:
        stop = max(start + 1, int(np.searchsorted(ends, ends[start] - count[start]
                                                  + _CHUNK_PAIRS, side="right")))
        cnt = count[start:stop]
        i = np.repeat(np.arange(start, stop), cnt)
        j = np.arange(len(i)) - np.repeat(np.cumsum(cnt) - cnt, cnt) + i + 1
        keep = (net[i] != net[j]) & ~(is_pad[i] & is_pad[j]) \
            & ((net[i] > 0) | ~is_pad[i]) & ((net[j] > 0) | ~is_pad[j]) \
            & (box[i, 1] <= box[j, 3] + pad) & (box[j, 1] <= box[i, 3] + pad)
        if keep.any():
            yield order[i[keep]], order[j[keep]]
        start = stop


# -- vectorised distances --------------------------------------------------------
def _cross(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    return u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]


def _point_seg(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    ll = np.einsum("ij,ij->i", ab, ab)
    t = np.clip(np.einsum("ij,ij->i", p - a, ab) / np.where(ll > 0.0, ll, 1.0), 0.0, 1.0)
    d = p - (a + t[:, None] * ab)
    return np.hypot(d[:, 0], d[:, 1])


def seg_seg_distance(a1: np.ndarray, a2: np.ndarray, b1: np.ndarray,
                     b2: np.ndarray) -> np.ndarray:
    """Distance between segments ``a1→a2`` and ``b1→b2``, row by row (0 when they
    cross). A segment may be a point."""
    da, db = a2 - a1, b2 - b1
    crossing = (_cross(da, b1 - a1) * _cross(da, b2 - a1) < 0.0) & \
               (_cross(db, a1 - b1) * _cross(db, a2 - b1) < 0.0)
    d = np.minimum(np.minimum(_point_seg(a1, b1, b2), _point_seg(a2, b1, b2)),
                   np.minimum(_point_seg(b1, a1, a2), _point_seg(b2, a1, a2)))
    return np.where(crossing, 0.0, d)


def seg_quad_distance(a1: np.ndarray, a2: np.ndarray, quad: np.ndarray) -> np.ndarray:
    """Distance between segments and convex four-point polygons ``(n, 4, 2)``, row
    by row (0 when the segment crosses the polygon or lies inside it)."""
    d = np.full(len(a1), np.inf)
    side = np.empty((len(a1), 4))
    for k in range(4):
        p, q = quad[:, k], quad[:, (k + 1) % 4]
        d = np.minimum(d, seg_seg_distance(a1, a2, p, q))
        side[:, k] = _cross(q - p, a1 - p)
    inside = (side > 0.0).all(axis=1) | (side < 0.0).all(axis=1)
    return np.where(inside, 0.0, d)


def _core_gaps(lay: _Layer, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    """Core-to-core distance of each candidate pair."""
    gap = np.empty(len(i))
    qi, qj = lay.quad[i], lay.quad[j]
    generic = lay.other[i] | lay.other[j] | (qi & qj)
    simple = ~generic & ~qi & ~qj
    if simple.any():
        a, b = lay.seg[i[simple]], lay.seg[j[simple]]
        gap[simple] = seg_seg_distance(a[:, 0], a[:, 1], b[:, 0], b[:, 1])
    for mask, s, q in ((~generic & qj, i, j), (~generic & qi, j, i)):
        if mask.any():
            a = lay.seg[s[mask]]
            gap[mask] = seg_quad_distance(a[:, 0], a[:, 1], lay.corners[q[mask]])
    for k in np.flatnonzero(generic):
        gap[k] = gs.core_distance(lay.cores[i[k]], lay.cores[j[k]])[0]
    return gap


# -- the check -------------------------------------------------------------------
def _drop_unused_rings(board: gs._Board, doc: list) -> int:
    """A via or pad with ``remove_unused_layers`` keeps its annular ring only on the
    layers where it connects; elsewhere only the barrel is left. Which layers those
    are is KiCad's connectivity to decide, so the item is checked on its outer
    layers only. Returns how many items were cut down."""
    cut: set[str] = set()

    def note(node: list) -> None:
        # KiCad 9+ writes the flag on every through-hole pad, mostly as ``no``; a
        # bare ``(remove_unused_layers)`` is the older spelling of ``yes``
        flag = sexpr.first(node, "remove_unused_layers")
        if flag is not None and (len(flag) < 2 or gs._s(flag[1]) not in ("no", "false")):
            uuid = sexpr.value_of(node, "uuid", None) or sexpr.value_of(node, "tstamp", "")
            cut.add(gs._s(uuid))

    for node in doc:
        tag = sexpr.tag_of(node)
        if tag == "via":
            note(node)
        elif tag == "footprint":
            for child in node:
                if sexpr.tag_of(child) == "pad":
                    note(child)
    cut.discard("")
    n = 0
    for item in board.others:
        if item.uuid in cut and len(item.parts) > 2:
            order = [layer for layer in board.rd.copper if layer in item.parts]
            item.parts = {layer: item.parts[layer] for layer in (order[0], order[-1])}
            n += 1
    return n


def find_track_shorts(pcb: Path | str, *, tol_mm: float = TOUCH_TOL_MM,
                      text: str | None = None, doc: list | None = None,
                      board: gs._Board | None = None) -> dict[str, Any]:
    """Every different-net contact between a track or via and another track, via or
    pad of ``pcb``, by the nets the file declares.

    Returns ``{"checked": True, "tracks": n, "vias": n, "pads": n, "candidates": k,
    "violations": [...], "not_checked": {...}, "tied_nets": [...], "elapsed_s": t}``.
    Each violation is shaped like KiCad's ``shorting_items`` (the two items) with
    ``silkroute_short`` giving the layer, the two nets and the place; a pair that
    meets on several layers (a via in a through-hole pad) is one violation, on the
    first of them. Nets tied by a footprint's ``net_tie_pad_groups`` are not
    reported; a track or via with NO net that touches two nets is one violation of
    three items, itself first. ``candidates`` counts the pairs whose distance was
    computed.
    """
    t0 = time.perf_counter()
    empty = {"checked": True, "tracks": 0, "vias": 0, "pads": 0, "candidates": 0,
             "violations": [], "not_checked": {}, "tied_nets": []}
    if board is None:
        if text is None:
            text = without_zones(Path(pcb).read_text(errors="replace"))
        if not _TRACK_RE.search(text):          # a text scan: nothing to pair up
            return {**empty, "elapsed_s": round(time.perf_counter() - t0, 4)}
        doc = sexpr.loads(text) if doc is None else doc
        board = gs._Board(doc)
    items = board.others
    kinds = [i.kind for i in items]
    not_checked: dict[str, int] = {}
    if doc is not None:
        cut = _drop_unused_rings(board, doc)
        if cut:
            not_checked["unused_ring_inner_layers"] = cut
    net_id = {"": 0}
    for it in items:
        net_id.setdefault(it.net, len(net_id))
    violations: list[dict[str, Any]] = []
    done: set[tuple[int, int]] = set()
    #: a no-net track / via → {net it touches: (item, layer, place)}
    bridges: dict[int, dict[str, tuple[gs._Item, str, tuple[float, float]]]] = {}
    candidates = 0
    for layer in board.rd.copper if kinds.count("track") + kinds.count("via") else ():
        lay = _Layer(layer, items, net_id)
        if not len(lay.item):
            continue
        for i, j in _near_pairs(lay, tol_mm + 2.0 * MAX_ERR_MM):
            candidates += len(i)
            slack = tol_mm + lay.slack[i] + lay.slack[j]
            hit = _core_gaps(lay, i, j) - lay.radius[i] - lay.radius[j] <= slack
            for a, b in zip(lay.item[i[hit]].tolist(), lay.item[j[hit]].tolist(), strict=True):
                ia, ib = sorted((a, b))
                x, y = items[ia], items[ib]
                if (ia, ib) in done or frozenset((x.net, y.net)) in board.tied:
                    continue
                done.add((ia, ib))
                where = gs.contact(x.parts[layer], y.parts[layer], tol_mm + x.slack + y.slack) \
                    or tuple(x.parts[layer][0][0][0].tolist())
                if x.net and y.net:
                    violations.append(gs._violation([x, y], [x.net, y.net], layer, where,
                                                    note=NOTE))
                elif x.net or y.net:
                    k, other = (ia, y) if not x.net else (ib, x)
                    bridges.setdefault(k, {}).setdefault(other.net, (other, layer, where))
    # a track or via with no net is only a short when it joins two nets
    for k, touched in bridges.items():
        nets = sorted(touched)
        pair = next(((a, b) for n, a in enumerate(nets) for b in nets[n + 1:]
                     if frozenset((a, b)) not in board.tied), None)
        if pair:
            (ia, layer, where), (ib, _, _) = touched[pair[0]], touched[pair[1]]
            violations.append(gs._violation([items[k], ia, ib], list(pair), layer, where,
                                            note=NOTE))
    return {"checked": True, "tracks": kinds.count("track"), "vias": kinds.count("via"),
            "pads": kinds.count("pad"), "candidates": candidates,
            "violations": violations, "not_checked": not_checked,
            "tied_nets": sorted(sorted(p) for p in board.tied),
            "elapsed_s": round(time.perf_counter() - t0, 4)}


# -- merging both checks into a DRC report ----------------------------------------
def merge_into_report(pcb: Path | str, report: dict | None,
                      report_file: Path | str | None = None,
                      ) -> dict[str, dict[str, Any]] | None:
    """Add the declared-net shorts KiCad did not report to ``report`` (and its file).

    Runs the copper-graphic check (SR-3375), the track / via check (SR-3400) and the
    no-net chain check (SR-3401) off one parse of the board. Returns ``{"graphic":
    summary, "track": summary, "chain": summary}`` — each with ``shorts`` (the
    number merged) and ``already_reported`` in place of its ``violations`` — or
    ``None`` when there is no report to merge into.
    """
    if report is None:
        return None
    text = without_zones(Path(pcb).read_text(errors="replace"))
    graphics, tracks = gs.has_copper_graphics(text), bool(_TRACK_RE.search(text))
    doc = sexpr.loads(text) if graphics or tracks else None
    board = gs._Board(doc) if doc is not None else None
    # before any check: a ring KiCad has removed from an inner layer is not copper
    # there, and a graphic of another net lying where it was is no short (SR-3401)
    cut = _drop_unused_rings(board, doc) if board is not None else 0
    in_graphics = gs.find_graphic_shorts(pcb, text=text, board=board if graphics else None)
    in_tracks = find_track_shorts(pcb, text=text, doc=doc, board=board if tracks else None)
    for found, ran in ((in_graphics, graphics), (in_tracks, tracks)):
        if cut and ran:
            found["not_checked"]["unused_ring_inner_layers"] = cut
    in_chains = nc.find_chain_shorts(board, claimed=nc.claimed_links(in_graphics, in_tracks))
    # KiCad names a contact by its two items, whatever else it reports: a collision
    # violation holding the same pair is that contact, and it is not added again
    new, graphic = gs.split_reported(in_graphics, report)
    fresh, track = gs.split_reported(in_tracks, report)
    links, chain = nc.split_reported(in_chains, report)
    if new or fresh or links:
        report.setdefault("violations", []).extend(new + fresh + links)
        if report_file is not None:
            Path(report_file).write_text(json.dumps(report, indent=2))
    return {"graphic": graphic, "track": track, "chain": chain}


__all__ = ["NOTE", "find_track_shorts", "merge_into_report", "seg_quad_distance",
           "seg_seg_distance", "without_zones"]
