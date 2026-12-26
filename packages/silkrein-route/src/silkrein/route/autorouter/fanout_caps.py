"""SR-2925 — the fanout stage connects the decouplers placed under an area array.

``board.backside_decouplers`` (SR-2564, SR-2710, SR-2924) puts a two-pad cap on the
other side of the board, inside the array's ball field, its supply pad as
close to the decoupled ball as fits and clear of every other ball's escape via
site. It stamps no copper: the cap reaches its ball through a via, and that via
is the fanout's to place. This module is how the fanout stage
(:mod:`.fanout_stage`) is told about those caps — from the board alone, since
``autoroute`` gets a ``.kicad_pcb`` and no placement report.

**Which caps.** A part on the side opposite an area array with exactly two
SMD pads, both inside the array's ball field grown by one pitch.

**Per cap pad** (each netted pad on its own, so the ground pad is handled the
same way as the supply pad):

1. A via of the pad's net already inside the pad — the ball's via-in-pad when
   the cap sits right under its ball — connects it: ``shared_via``.
2. Else the nearest candidate that fits, within ``REACH_PITCHES`` pitches of
   the pad, with a straight stub on the cap's layer from the pad centre to the
   via centre:

   * a via the fanout already kept on the pad's net (the decoupled ball's own
     via: ``stub_to_shared_via``), then
   * a new via of the board's ``Default`` size (``own_via``) at a lattice cell
     centre, or — only with via-in-pad consent and a fab that permits it — on
     the centre of a ball of the pad's net or of the cap pad itself.

   Candidates within one pitch of a ball of the pad's net go first, then a
   shared via before a new one, then the shorter stub.

**The legality oracle** is the one the rest of the stage uses: a new via is
judged by ``report_bga_escape``'s site arithmetic
(:func:`bga_escape.via_site_checker`) and checked for hole-to-hole and copper
spacing against every via kept so far; a stub is checked against every pad of
another net on its layer, every kept via of another net (copper and hole) and
every kept track of another net on its layer. Class clearances and the board's
floors throughout; a via's hole at the board's via-only rule when it has one
(SR-2986, ``authoring/via_hole_rule.py``), a pad's hole at ``min_hole_clearance``, and
anything beside a component's plated pad at the board's rule for one (#896,
``authoring/hole_room.py``).
A pad nothing fits for is reported ``connected: None`` with the binding rule of
the nearest candidate, and left to the router.

What it does not do (``BLIND_SPOTS``).
"""
from __future__ import annotations

import math
from collections import Counter
from itertools import pairwise

from silkrein.core.authoring.hole_room import pad_hole_need

REACH_PITCHES = 2.0
_TOL = 1e-6
_SAMPLE_MM = 0.02

BLIND_SPOTS = [
    ("a cap is recognised from the board alone: a two-pad SMD part on the other side, inside "
     "the ball field; which ball it decouples is not known here, so a via near ANY ball of the "
     "pad's net counts"),
    ("the stub is one straight track on the cap's side; a cap whose every straight stub is "
     "blocked is left to the router"),
    ("a new via off a ball gets no copper to the ball on the array's side: on a poured net the "
     "plane joins them, otherwise the router has to"),
]


# ---------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------

def _pt_rect(x: float, y: float, r) -> float:
    """Distance from a point to an axis-aligned rect (0 inside)."""
    dx = max(r[0] - x, 0.0, x - r[2])
    dy = max(r[1] - y, 0.0, y - r[3])
    return math.hypot(dx, dy)


def _pad_gap(pad, x: float, y: float) -> float:
    """Distance from ``(x, y)`` to ``pad``'s copper edge; <= 0 inside it."""
    return _pt_rect(x, y, pad.core) - pad.radius


def _samples(a, b) -> list[tuple[float, float]]:
    n = max(1, math.ceil(math.dist(a, b) / _SAMPLE_MM))
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]


def _pt_seg(p, a, b) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy)


def _seg_seg(a1, a2, b1, b2) -> float:
    """Shortest distance between two segments."""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2 = orient(a1, a2, b1), orient(a1, a2, b2)
    o3, o4 = orient(b1, b2, a1), orient(b1, b2, a2)
    if o1 * o2 < 0 and o3 * o4 < 0:
        return 0.0
    return min(_pt_seg(a1, b1, b2), _pt_seg(a2, b1, b2), _pt_seg(b1, a1, a2),
               _pt_seg(b2, a1, a2))


def pad_hole_misfit(pads, floors: dict, net: str, at, size: float, drill: float) -> dict | None:
    """#896: the worst binding hole rule between a via of ``net`` at ``at`` and the pads
    that have a hole, or ``None``: hole to hole whatever the nets, and beside a pad of
    another net the room both ways round, as KiCad's DRC tries it: the via's hole to the
    pad's copper and the pad's hole to the via's copper."""
    worst = None
    for p in pads:
        if not p.drill_mm:
            continue
        to_hole = math.dist(p.at, at) - p.drill_mm / 2
        worst = misfit(worst, "min_hole_to_hole", floors["min_hole_to_hole"],
                       to_hole - drill / 2, p.name)
        if p.net and p.net == net:
            continue
        rule, need = pad_hole_need(floors, p.kind, p.drill_mm)
        room = min(_pad_gap(p, *at) - drill / 2, to_hole - size / 2)
        worst = misfit(worst, rule, need, room, p.name)
    return worst


def misfit(worst: dict | None, rule: str, need: float, actual: float, against: str
           ) -> dict | None:
    """``worst``, or this rule's row when it is broken by more."""
    if actual - need < -_TOL and (worst is None or actual - need < worst["margin_mm"]):
        return {"rule": rule, "need_mm": round(need, 4), "actual_mm": round(actual, 4),
                "margin_mm": round(actual - need, 4), "against": against}
    return worst


def _on_layer(layers, layer: str) -> bool:
    return "*.Cu" in layers or layer in layers


# ---------------------------------------------------------------------------
# which caps
# ---------------------------------------------------------------------------

def backside_caps(board, arr: dict, pitch: float) -> list:
    """The two-pad SMD parts on the other side of ``arr``'s part whose pads
    both lie inside its ball field grown by one pitch (``escape_plan.in_cap_box``),
    in ref order."""
    from silkrein.core.escape_plan import in_cap_box
    part = arr["part"]
    out = []
    for other in sorted(board.parts.values(), key=lambda p: p.ref):
        if other.ref == part.ref or other.side == part.side or len(other.pads) != 2:
            continue
        if any(p.kind != "smd" for p in other.pads):
            continue
        # SR-3005: the placer's box test (``fanout_sees``), tolerance and all
        if in_cap_box(arr["box"], pitch, [part.to_local(*p.at) for p in other.pads]):
            out.append(other)
    return out


def _lattice_points(arr: dict) -> list[tuple[str, tuple[float, float]]]:
    """``("cell", world)`` for every four-ball cell centre of the lattice."""
    xs = sorted({round(b.local_at[0], 4) for b in arr["balls"]})
    ys = sorted({round(b.local_at[1], 4) for b in arr["balls"]})
    mx = [(a + b) / 2 for a, b in pairwise(xs)]
    my = [(a + b) / 2 for a, b in pairwise(ys)]
    to_world = arr["part"].to_world
    return [("cell", to_world(x, y)) for x in mx for y in my]


# ---------------------------------------------------------------------------
# the judge
# ---------------------------------------------------------------------------

class _Judge:
    """Spacing of a candidate stub or via against what is on the board and
    what has been kept so far, at the board's class clearances and floors."""

    def __init__(self, board, check, pads, segs: list[dict], vias: list[dict]):
        self.board, self.check = board, check
        self.floors, self.classes = check.floors, check.classes
        self.pads, self.segs, self.vias = pads, segs, vias
        # SR-2986: a via's hole is held at the board's via-only rule
        # (``via_hole_rule``: via to SMD pad / track / via), a pad's at the
        # board-wide one — KiCad's ``A.Type == 'Via' && (B.Type != 'Pad' ||
        # B.Pad_Type == 'SMD')``.
        self.via_hole = check.floors.get("via_hole_clearance",
                                         check.floors["min_hole_clearance"])

    def need(self, net_a: str, net_b: str) -> float:
        def cl(net):
            name = str(self.board.net_class(net).get("name", "Default")) if net else "Default"
            return (self.classes.get(name) or self.classes["Default"])["clearance"]
        return max(cl(net_a), cl(net_b), self.floors["min_clearance"])

    _worst = staticmethod(misfit)

    def stub(self, net: str, layer: str, a, b, width: float, skip_pad=None) -> dict | None:
        """``None`` when a track ``a``→``b`` fits, else the worst binding rule."""
        worst, half = None, width / 2.0
        pts = _samples(a, b)
        box = (min(a[0], b[0]) - 2, min(a[1], b[1]) - 2, max(a[0], b[0]) + 2,
               max(a[1], b[1]) + 2)
        for p in self.pads:
            if p is skip_pad or (p.net and p.net == net) or not _on_layer(p.layers, layer):
                continue
            if _pt_rect(p.at[0], p.at[1], box) > 0:
                continue
            gap = min(_pad_gap(p, *q) for q in pts) - half
            worst = self._worst(worst, "clearance", self.need(net, p.net), gap, p.name)
            if p.drill_mm:
                hole = min(math.dist(q, p.at) for q in pts) - p.drill_mm / 2 - half
                worst = self._worst(worst, *pad_hole_need(self.floors, p.kind, p.drill_mm),
                                    hole, p.name)
        for v in self.vias:
            if v["net"] == net:
                continue
            d = _pt_seg(v["at"], a, b)
            worst = self._worst(worst, "clearance", self.need(net, v["net"]),
                                d - v["size"] / 2 - half, f"via@{_r2(v['at'])}")
            worst = self._worst(worst, "min_hole_clearance", self.via_hole,
                                d - v["drill"] / 2 - half, f"via@{_r2(v['at'])}")
        for s in self.segs:
            if s["net"] == net or s["layer"] != layer:
                continue
            d = _seg_seg(a, b, s["start"], s["end"]) - half - s["width"] / 2
            worst = self._worst(worst, "clearance", self.need(net, s["net"]), d,
                                f"track@{_r2(s['start'])}")
        return worst

    def via(self, ref: str, net: str, at, size: float, drill: float) -> dict | None:
        """``None`` when a new through via fits, else the binding rule."""
        got = self.check(ref, net, at[0], at[1], size, drill)
        if not got["fits"]:
            b = got.get("binding") or {}
            return {"rule": b.get("rule"), "need_mm": b.get("need_mm"),
                    "actual_mm": b.get("actual_mm"), "margin_mm": got.get("margin_mm"),
                    "against": b.get("against")}
        worst = pad_hole_misfit(self.pads, self.floors, net, at, size, drill)
        for p in self.pads:
            if p.net and p.net == net:
                continue
            gap = _pad_gap(p, *at)
            if gap > 3.0:
                continue
            worst = self._worst(worst, "clearance", self.need(net, p.net), gap - size / 2,
                                p.name)
            if not p.drill_mm:
                worst = self._worst(worst, "min_hole_clearance", self.via_hole,
                                    gap - drill / 2, p.name)
        for v in self.vias:
            d = math.dist(v["at"], at)
            worst = self._worst(worst, "min_hole_to_hole", self.floors["min_hole_to_hole"],
                                d - (v["drill"] + drill) / 2, f"via@{_r2(v['at'])}")
            if v["net"] != net:
                worst = self._worst(worst, "clearance", self.need(net, v["net"]),
                                    d - (v["size"] + size) / 2, f"via@{_r2(v['at'])}")
        for s in self.segs:
            if s["net"] == net:
                continue
            d = _pt_seg(at, s["start"], s["end"]) - s["width"] / 2
            worst = self._worst(worst, "clearance", self.need(net, s["net"]), d - size / 2,
                                f"track@{_r2(s['start'])}")
            worst = self._worst(worst, "min_hole_clearance", self.via_hole,
                                d - drill / 2, f"track@{_r2(s['start'])}")
        return worst


def _r2(p) -> list[float]:
    return [round(p[0], 4), round(p[1], 4)]


# ---------------------------------------------------------------------------
# per pad
# ---------------------------------------------------------------------------

def _candidates(pad, arr: dict, vias: list[dict], pitch: float, in_pad_ok: bool) -> list:
    """``(key, kind, at, via-or-None)`` within reach of ``pad``, best first."""
    reach = REACH_PITCHES * pitch + _TOL
    mine = [b for b in arr["balls"] if b.net and b.net == pad.net]
    to_world = arr["part"].to_world
    balls_w = [to_world(*b.local_at) for b in mine]
    out = []

    def add(kind, at, via=None):
        d = math.dist(pad.at, at)
        if d > reach:
            return
        near = any(math.dist(at, w) <= pitch + 1e-3 for w in balls_w)
        out.append(((not near, kind != "shared", round(d, 4)), kind, at, via))

    for v in vias:
        if v["net"] == pad.net:
            add("shared", tuple(v["at"]), v)
    for _cell, at in _lattice_points(arr):
        add("cell", at)
    if in_pad_ok:
        for w in balls_w:
            add("ball", w)
        add("cap_pad", tuple(pad.at))
    out.sort(key=lambda c: (c[0], c[2]))
    return out


def _connect_pad(ref, pad, arr, judge: _Judge, pitch, rules, in_pad_ok, plane_nets) -> dict:
    """Connect one cap pad; append what it stamps to the judge's lists."""
    row = {"pad": pad.name, "net": pad.net, "connected": None, "via": None,
           "stub_mm": 0.0, "why": None}
    layer = pad.layers[0]
    shared = next((v for v in judge.vias if v["net"] == pad.net
                   and _pad_gap(pad, *v["at"]) <= 0.0), None)
    if shared is not None:
        row.update(connected="shared_via", via=_r2(shared["at"]))
        return row
    first_fail = None
    for _key, kind, at, shared_via in _candidates(pad, arr, judge.vias, pitch, in_pad_ok):
        via = shared_via
        size, drill = (via["size"], via["drill"]) if via else (rules["via_size"],
                                                               rules["via_drill"])
        bad = None if via else judge.via(ref, pad.net, at, size, drill)
        inside = _pad_gap(pad, *at) <= 0.0
        if bad is None and not inside:
            bad = judge.stub(pad.net, layer, tuple(pad.at), at, rules["track_width"],
                             skip_pad=pad)
        if bad is not None:
            first_fail = first_fail or dict(bad, candidate=kind, at=_r2(at))
            continue
        if via is None:
            via = {"net": pad.net, "at": tuple(at), "size": size, "drill": drill,
                   "layers": ("F.Cu", "B.Cu"), "backside_cap": ref}
            judge.vias.append(via)
            row["new_via_on"] = kind
        if not inside:
            judge.segs.append({"net": pad.net, "layer": layer, "width": rules["track_width"],
                               "start": tuple(pad.at), "end": tuple(at),
                               "backside_cap": ref})
            row["stub_mm"] = round(math.dist(pad.at, at), 4)
        row.update(connected="stub_to_shared_via" if kind == "shared" else "own_via",
                   via=_r2(at), plane=pad.net in plane_nets)
        return row
    row["why"] = first_fail or {"reason": "no candidate within reach",
                                "reach_mm": round(REACH_PITCHES * pitch, 4)}
    return row


def connect_backside_caps(board, arrays: dict, check, entries: list[dict], *,
                          rules: dict, segs: list[dict], vias: list[dict],
                          consent: bool, existing: tuple[list, list] = ([], [])
                          ) -> tuple[list[dict], list[dict], list[str]]:
    """Connect the caps under every fanned area array. ``segs`` / ``vias``
    are what the fanout kept; ``existing`` the copper already on the board.
    Fills ``entry["backside_caps"]`` on each area-array entry and returns
    ``(new segments, new vias, warnings)`` to stamp."""
    judge = _Judge(board, check, board.pads, [*existing[0], *segs], [*existing[1], *vias])
    n_s, n_v = len(judge.segs), len(judge.vias)
    plane_nets = {z["net"] for z in board.pours if z["net"]}
    warnings: list[str] = []
    for entry in entries:
        if entry.get("kind") != "area_array" or not entry.get("ok"):
            continue
        ref, arr, pitch = entry["ref"], arrays[entry["ref"]], float(entry["pitch_mm"])
        permitted = (entry.get("via_in_pad") or {}).get("permitted")
        in_pad_ok = bool(consent) and permitted is not False
        caps = backside_caps(board, arr, pitch)
        if not caps:
            continue
        rows = [_connect_pad(ref, p, arr, judge, pitch, rules, in_pad_ok, plane_nets)
                for c in caps for p in sorted(c.pads, key=lambda q: q.num) if p.net]
        done = sum(r["connected"] is not None for r in rows)
        entry["backside_caps"] = {
            "caps": [c.ref for c in caps], "pads": len(rows), "connected": done,
            "by_how": dict(Counter(r["connected"] for r in rows if r["connected"])),
            "rows": rows, "blind_spots": list(BLIND_SPOTS)}
        if done < len(rows):
            warnings.append(
                f"{ref}: {len(rows) - done} of {len(rows)} pad(s) of the caps under it got no "
                "via within reach (see parts[].backside_caps.rows[].why); the router has "
                "to connect them")
    return judge.segs[n_s:], judge.vias[n_v:], warnings
