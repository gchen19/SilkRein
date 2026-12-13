"""Shorts through a CHAIN of no-net copper that ``kicad-cli pcb drc`` does not report (SR-3401).

:mod:`.drc_graphic_shorts` (SR-3375) and :mod:`.drc_track_shorts` (SR-3400) report a
no-net graphic, track or via that DIRECTLY joins two nets. Copper with no net can
also reach the second net through more copper with no net, and kicad-cli 10.0.0
is silent there too while neither net has a pad (it gives the whole run the net
of what it touches). Measured, bare boards, as stored:

* track A — no-net ``gr_poly`` — no-net ``gr_poly`` — track B: silent;
* track A — no-net track — no-net track — track B: silent (``track_dangling``);
* track A — no-net track — no-net via — no-net track on the other side — track B:
  silent;
* track A — no-net track — no-net ``gr_poly`` — track B: silent;
* a netted ``gr_poly`` A — no-net track — track B: silent (neither older check
  pairs a no-net TRACK with a GRAPHIC);
* two net-tie footprints whose tie copper overlaps: silent with pads on both
  nets, because KiCad compares a footprint graphic with netted copper only.

With a pad on each net every one of the first five is two ``shorting_items`` /
``tracks_crossing`` entries, each naming a link of the chain and the netted item
it meets.

:func:`find_chain_shorts` groups the no-net graphics (board-level and footprint),
tracks and vias that touch one another — a via joins its layers — and reports a
group that touches two nets no ``net_tie_pad_groups`` ties. One violation per
group, shaped like KiCad's ``shorting_items``: the link touching the first net,
that net's item, then the link touching the second net (when it is another one)
and that net's item.

Not a link: a PAD with no net (KiCad reports it against any netted copper it
meets, and against a no-net graphic) and copper TEXT (the same, measured).
"""
from __future__ import annotations

import time
from typing import Any

import numpy as np

from . import drc_graphic_shorts as gs
from .drc_graphic_shorts import MAX_ERR_MM, TOUCH_TOL_MM

NOTE = ("different-net copper joined through a chain of copper with no net: kicad-cli "
        "gives the chain the net of what it touches and reports nothing")

#: At most this many of a group's uuids are listed in a violation.
_LIST_MAX = 20

#: ``{net: (link index, netted item, layer, place)}``
Touch = dict[str, tuple[int, "gs._Item", str, tuple[float, float]]]


def _boxes(items: list[gs._Item], layer: str) -> tuple[list[int], np.ndarray]:
    rows = [(k, gs._bbox(it.parts[layer])) for k, it in enumerate(items) if layer in it.parts]
    return [r[0] for r in rows], np.array([r[1] for r in rows], dtype=float).reshape(-1, 4)


def _near(box: np.ndarray, boxes: np.ndarray, pad: float) -> np.ndarray:
    return np.flatnonzero((boxes[:, 0] <= box[2] + pad) & (boxes[:, 2] >= box[0] - pad) &
                          (boxes[:, 1] <= box[3] + pad) & (boxes[:, 3] >= box[1] - pad))


class _Groups:
    """Union-find over the links."""

    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, k: int) -> int:
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def join(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _scan(board: gs._Board, links: list[gs._Item], netted: list[gs._Item],
          tol: float) -> tuple[_Groups, list[Touch]]:
    """Join the links that touch one another and note the nets each link touches."""
    groups = _Groups(len(links))
    touch: list[Touch] = [{} for _ in links]
    pad = tol + 2.0 * MAX_ERR_MM
    for layer in board.rd.copper:
        li, lbox = _boxes(links, layer)
        if not li:
            continue
        ni, nbox = _boxes(netted, layer)
        for row, k in enumerate(li):
            a = links[k]
            for other in _near(lbox[row], lbox[row + 1:], pad) + row + 1:
                j = li[other]
                if groups.find(k) != groups.find(j) and gs.contact(
                        a.parts[layer], links[j].parts[layer],
                        tol + a.slack + links[j].slack) is not None:
                    groups.join(k, j)
            for other in _near(lbox[row], nbox, pad) if len(ni) else ():
                o = netted[ni[other]]
                if o.net in touch[k]:
                    continue
                where = gs.contact(a.parts[layer], o.parts[layer], tol + a.slack + o.slack)
                if where is not None:
                    touch[k][o.net] = (k, o, layer, where)
    return groups, touch


def _violation(links: list[gs._Item], members: list[int], pair: tuple[str, str],
               touched: Touch) -> dict[str, Any]:
    (ka, ia, layer, where), (kb, ib, layer_b, where_b) = touched[pair[0]], touched[pair[1]]
    v = gs._violation([links[ka], ia], list(pair), layer, where, note=NOTE)
    far = [ib] if kb == ka else [links[kb], ib]
    v["items"] += [gs._entry(i, layer_b, where_b) for i in far]
    uuids = [links[k].uuid for k in members if links[k].uuid]
    v["silkroute_short"]["chain"] = {"links": len(members), "uuids": uuids[:_LIST_MAX]}
    return v


def find_chain_shorts(board: gs._Board | None, *, tol_mm: float = TOUCH_TOL_MM,
                      claimed: frozenset[str] | set[str] = frozenset()) -> dict[str, Any]:
    """Every group of touching no-net copper of ``board`` that joins two nets.

    ``board`` is the parsed board both older checks share (``None``: nothing was
    parsed, so there is no copper to chain). ``claimed`` holds the uuids of the
    no-net items those checks already report as joining two nets by themselves; a
    group holding one is theirs and is not reported again.

    Returns ``{"checked": True, "links": n, "groups": g, "violations": [...],
    "scopes": [...], "tied_nets": [...], "elapsed_s": t}``. ``links`` counts the
    no-net graphics, tracks and vias; ``groups`` the groups that touch any net.
    ``scopes[k]`` is every uuid of violation ``k``'s group and of the netted items
    it touches — what :func:`split_reported` matches KiCad's report against.
    """
    t0 = time.perf_counter()
    out: dict[str, Any] = {"checked": True, "links": 0, "groups": 0, "violations": [],
                           "scopes": [], "tied_nets": []}
    if board is None:
        return {**out, "elapsed_s": round(time.perf_counter() - t0, 4)}
    everything = board.graphics + board.others
    links = [i for i in everything if not i.net and i.kind != "pad"]
    out["links"] = len(links)
    out["tied_nets"] = sorted(sorted(p) for p in board.tied)
    if links:
        groups, touch = _scan(board, links, [i for i in everything if i.net], tol_mm)
        members: dict[int, list[int]] = {}
        for k in range(len(links)):
            members.setdefault(groups.find(k), []).append(k)
        for ks in members.values():
            touched: Touch = {}
            scope = {links[k].uuid for k in ks}
            for k in ks:
                for net, hit in touch[k].items():
                    touched.setdefault(net, hit)
                    scope.add(hit[1].uuid)
            out["groups"] += bool(touched)
            nets = sorted(touched)
            pair = next(((a, b) for n, a in enumerate(nets) for b in nets[n + 1:]
                         if frozenset((a, b)) not in board.tied), None)
            if pair is None or any(links[k].uuid in claimed for k in ks):
                continue
            out["violations"].append(_violation(links, ks, pair, touched))
            out["scopes"].append(sorted(scope - {""}))
    return {**out, "elapsed_s": round(time.perf_counter() - t0, 4)}


def claimed_links(*found: dict[str, Any]) -> set[str]:
    """The no-net items the direct checks already report as joining two nets: the
    first item of each three-item violation of :mod:`.drc_graphic_shorts` /
    :mod:`.drc_track_shorts`."""
    return {v["items"][0]["uuid"] for f in found for v in f.get("violations", [])
            if len(v["items"]) == 3} - {""}


def split_reported(found: dict[str, Any], report: dict,
                   ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``found``'s violations that ``report`` does not already name, and the summary
    (``violations`` / ``scopes`` replaced by ``shorts`` and ``already_reported``).

    KiCad names a chain it sees link by link — a link with the netted item it
    meets, or with the next link — so a group is already reported when one of
    KiCad's collision entries holds two items of the group and its netted
    neighbours."""
    found = dict(found)
    seen = gs._kicad_pairs(report)
    new, known = [], 0
    for v, scope in zip(found.pop("violations"), found.pop("scopes"), strict=True):
        inside = set(scope)
        if any(pair <= inside for pair in seen):
            known += 1
        else:
            new.append(v)
    return new, {**found, "shorts": len(new), "already_reported": known}


__all__ = ["NOTE", "claimed_links", "find_chain_shorts", "split_reported"]
