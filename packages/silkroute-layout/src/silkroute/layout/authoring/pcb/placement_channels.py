"""SR-1892 item 3 — the channel report: the arithmetic SR-1883's agents did by hand.

All three report-arm agents counted tracks through a named gap ("eight nets
leave U1's lower side between C5 and C6 — do eight tracks fit?"), checked
whether an SMD ground pad had room for its via, and re-derived an IC's pin
order against its neighbour before turning it. The one gap an agent got wrong
was found only indirectly through a router probe. This is that arithmetic,
route-free and local:

* ``sides`` — per side of every multi-pin SMD part, named in the BOARD frame
  (a part turned 90 has its footprint-left side at the board's top or bottom;
  SR-2042): how many signal pins must leave it, and, for each gap between the
  named obstacles in front of that side, how many of them must pass through it
  against how many tracks fit at the net-class width and clearance.
  ``gaps_state`` says why ``gaps`` is empty when it is — nothing within
  ``depth_mm`` (``clear``), nothing to route (``no_signals``) or no free
  interval at all (``walled``) — and ``fans`` names the parts standing between
  a side and the part it sends three or more signals to;
* ``via_room`` — SMD pads on a poured net (they need a via to reach the pour)
  and on power nets with no legal via site next to the pad;
* ``power_pins`` — each IC power pin: whether a signal fan-out encloses it,
  the nearest same-net pad of another part (its capacitor) and the distance;
* ``pin_order`` — an IC against each part it shares >= ``min_shared_nets``
  signal nets with: how many of those connections cross at every rotation of
  the neighbour, which nets cross, how few the pinouts allow, and the rotation
  that removes crossings ("rotate U2 by 90: 6 -> 0"). See
  :mod:`placement_pin_order`.

It replaces the prototype's geometry-only what-if swaps, whose top suggestion
on nearly every run swapped capacitors across rails. Nothing here proposes
exchanging parts, and the only move suggested is turning a part about its own
centre against the pins it actually connects to. A suggested rotation is not
checked for legality — rebuild and run ``check_placement``.

Model limits, stated so the numbers are not over-read: obstacles are pad
copper (a SMD part's pad bounding box; each through pad on its own), one
routing layer, straight escape perpendicular to the side, nothing routed.
"""
from __future__ import annotations

import math
from pathlib import Path

from .placement_board import BoardPad, BoardPart, BoardUnreadable, PlacedBoard, read_placed_board
from .placement_pin_order import pin_order

_MIN_IC_PADS = 6
_MAX_ROWS = 40
# side -> (outward normal, tangent) in the footprint-local frame
_SIDE_AXES = {"left": ((-1.0, 0.0), (0.0, 1.0)), "right": ((1.0, 0.0), (0.0, 1.0)),
              "top": ((0.0, -1.0), (1.0, 0.0)), "bottom": ((0.0, 1.0), (1.0, 0.0))}
# The board-frame name of the side that faces each world direction (y down).
_BOARD_SIDE = {"-x": "left", "+x": "right", "-y": "top", "+y": "bottom"}
_BOARD_ORDER = ("left", "top", "right", "bottom")
_MIN_FAN = 3               # a side sends this many signals to one part: a fan
_MAX_IN_FAN = 8


def _r(v: float) -> float:
    return round(float(v), 3)


def _smd_pads(part: BoardPart) -> list[BoardPad]:
    return [p for p in part.pads if p.layers and not p.through]


def _is_ic(part: BoardPart) -> bool:
    return len(_smd_pads(part)) >= _MIN_IC_PADS


def _pad_side(pad: BoardPad, half: tuple[float, float], centre: tuple[float, float]) -> str | None:
    """Which side of its footprint a pad sits on (local frame), ``None`` for a
    central pad (an exposed pad). A pad longer than wide points out of its side."""
    x, y = pad.local_at[0] - centre[0], pad.local_at[1] - centre[1]
    hx, hy = max(half[0], 1e-6), max(half[1], 1e-6)
    if abs(x) < 0.35 * hx and abs(y) < 0.35 * hy:
        return None
    w, h = pad.local_size
    if w > 1.2 * h:
        horizontal = True
    elif h > 1.2 * w:
        horizontal = False
    else:
        horizontal = abs(x) / hx >= abs(y) / hy
    if horizontal:
        return "right" if x > 0 else "left"
    return "bottom" if y > 0 else "top"


def _sides(part: BoardPart) -> dict[str, list[BoardPad]]:
    pads = _smd_pads(part)
    xs = [p.local_at[0] for p in pads]
    ys = [p.local_at[1] for p in pads]
    centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    half = ((max(xs) - min(xs)) / 2, (max(ys) - min(ys)) / 2)
    out: dict[str, list[BoardPad]] = {}
    for pad in pads:
        side = _pad_side(pad, half, centre)
        if side is not None:
            out.setdefault(side, []).append(pad)
    return {s: v for s, v in out.items() if len(v) >= 2}


def _facing(part: BoardPart, side: str) -> str:
    """The world direction a side faces: ``+x`` / ``-x`` / ``+y`` / ``-y``
    (board frame, y down)."""
    (nx, ny), _t = _SIDE_AXES[side]
    wx, wy = part.to_world(nx, ny)
    wx, wy = wx - part.at[0], wy - part.at[1]
    if abs(wx) >= abs(wy):
        return "+x" if wx > 0 else "-x"
    return "+y" if wy > 0 else "-y"


class _SideFrame:
    """(t, u) coordinates for one side: ``u`` grows outward from the footprint
    origin, ``t`` runs along the pad row."""

    def __init__(self, part: BoardPart, side: str):
        self.part = part
        self.n, self.t = _SIDE_AXES[side]

    def tu(self, x: float, y: float) -> tuple[float, float]:
        lx, ly = self.part.to_local(x, y)
        return (lx * self.t[0] + ly * self.t[1], lx * self.n[0] + ly * self.n[1])

    def world(self, t: float, u: float) -> tuple[float, float]:
        return self.part.to_world(t * self.t[0] + u * self.n[0], t * self.t[1] + u * self.n[1])

    def rect(self, rect) -> tuple[float, float, float, float]:
        pts = [self.tu(x, y) for x, y in ((rect[0], rect[1]), (rect[2], rect[1]),
                                          (rect[2], rect[3]), (rect[0], rect[3]))]
        ts = [p[0] for p in pts]
        us = [p[1] for p in pts]
        return (min(ts), min(us), max(ts), max(us))


def _obstacles(board: PlacedBoard, part: BoardPart) -> list[tuple[str, tuple]]:
    """Named copper obstacles for tracks leaving ``part`` on its own layer: one
    box per SMD part on that side, one per through pad."""
    out: list[tuple[str, tuple]] = []
    for other in board.parts.values():
        if other.ref == part.ref:
            continue
        smd = [p for p in other.pads if p.layers and not p.through]
        if smd and other.side == part.side:
            xs = [v for p in smd for v in (p.rect[0], p.rect[2])]
            ys = [v for p in smd for v in (p.rect[1], p.rect[3])]
            out.append((other.ref, (min(xs), min(ys), max(xs), max(ys))))
        out.extend((p.name, p.rect) for p in other.pads if p.through)
    return out


def _tracks_fit(width: float, track: float, clearance: float) -> int:
    return max(0, math.floor((width - clearance) / (track + clearance) + 1e-9))


def _free_gaps(near: list, t_lo: float, t_hi: float, u_open: float) -> list[dict]:
    """Free intervals along a pad row between consecutive obstacles (sorted by
    ``t``): ``{t0, t1, l, r, u}`` with ``l``/``r`` the bounding obstacle names
    (``None`` at an unbounded end)."""
    gaps: list[dict] = []
    cursor, left = t_lo, None
    for name, (ot0, ou0, ot1, _ou1) in near:
        if ot0 > cursor + 1e-6:
            gaps.append({"t0": cursor, "t1": ot0, "l": left, "r": name, "u": ou0})
        if ot1 > cursor:
            cursor, left = ot1, name
    if t_hi > cursor + 1e-6:
        gaps.append({"t0": cursor, "t1": t_hi, "l": left, "r": None, "u": u_open})
    return gaps


def _gap_rows(board: PlacedBoard, frame: _SideFrame, gaps: list[dict]) -> list[dict]:
    """The reported row for every gap a pin was assigned to and at least one
    named obstacle bounds."""
    default = board.classes["Default"]
    rows: list[dict] = []
    for g in gaps:
        through = g.get("pads") or []
        if not through or (g["l"] is None and g["r"] is None):
            continue
        cls = [board.net_class(p.net) for p in through]
        clr = max(c["clearance"] for c in cls)
        width = g["t1"] - g["t0"]
        need_mm = sum(c["track_width"] for c in cls) + (len(cls) + 1) * clr
        wx, wy = frame.world((g["t0"] + g["t1"]) / 2, g["u"])
        row = {"between": [g["l"] or "open", g["r"] or "open"], "at": [_r(wx), _r(wy)],
               "width_mm": _r(width), "need": len(through), "need_mm": _r(need_mm),
               "fit": _tracks_fit(width, default["track_width"], default["clearance"]),
               "pins": [p.num for p in through]}
        open_ended = g["l"] is None or g["r"] is None
        if open_ended:
            row["open"] = True
        row["fits"] = bool(open_ended or need_mm <= width + 1e-6)
        rows.append(row)
    return rows


def _hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Convex hull (monotone chain); fewer than 3 points when degenerate."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def half(seq):
        out: list = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 1e-12:
                out.pop()
            out.append(q)
        return out[:-1]
    return half(pts) + half(pts[::-1])


def _segment_hits_rect(a, b, rect) -> bool:
    """True iff segment ``ab`` passes through the open AABB ``rect``."""
    from .routability_oracle import _segments_cross
    x0, y0, x1, y1 = rect
    if any(x0 < q[0] < x1 and y0 < q[1] < y1 for q in (a, b)):
        return True
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    return any(_segments_cross(a, b, corners[k], corners[(k + 1) % 4]) for k in range(4))


def _fans(part: BoardPart, pads: list[BoardPad], obstacles, net_pads: dict,
          skip: set) -> list[dict]:
    """Where a side sends >= ``_MIN_FAN`` signals to ONE other part (an MCU
    side to the header it feeds), and what stands in between.

    The fan is the convex hull of the pin-to-pin connections' end points.
    ``in_fan`` names every part with pad copper inside it, with ``crosses`` =
    how many of the fan's straight connections pass over that copper (0 = it
    stands between two connections: they must spread round it). A part on one
    of the fan's own nets is not listed for that net's connection. ``in_fan:
    []`` is a finding too: the fan was analysed and nothing stands in it.
    """
    from .placement_check import _rect_poly, _sat_depth
    to: dict[str, list[tuple[BoardPad, BoardPad]]] = {}
    for pad in pads:
        mates = [o for o in net_pads.get(pad.net, ()) if o.ref != part.ref]
        if not pad.net or pad.net in skip or not mates:
            continue
        mate = min(mates, key=lambda o: math.dist(o.at, pad.at))
        to.setdefault(mate.ref, []).append((pad, mate))
    out: list[dict] = []
    for ref, links in to.items():
        if len(links) < _MIN_FAN:
            continue
        hull = _hull([q.at for link in links for q in link])
        found: dict[str, int] = {}
        for name, rect in obstacles:
            other = name.split(".")[0]
            if other == ref:
                continue
            if len(hull) >= 3 and _sat_depth(hull, _rect_poly(rect)) <= 0:
                continue
            hits = sum(1 for a, b in links
                       if all(o.ref != other for o in net_pads[a.net])
                       and _segment_hits_rect(a.at, b.at, rect))
            if len(hull) < 3 and not hits:
                continue
            found[other] = max(found.get(other, 0), hits)
        row = {"to": ref, "signals": len(links),
               "pins": [links[0][0].num, links[-1][0].num],
               "in_fan": [{"ref": r, "crosses": n} for r, n in
                          sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))[:_MAX_IN_FAN]]}
        if len(found) > _MAX_IN_FAN:
            row["in_fan_total"] = len(found)
        out.append(row)
    out.sort(key=lambda r: (-r["signals"], r["to"]))
    return out


def _side_report(board: PlacedBoard, part: BoardPart, side: str, pads: list[BoardPad],
                 obstacles, net_pads: dict, poured: set, depth: float,
                 skip_fan: set = frozenset()) -> dict:
    frame = _SideFrame(part, side)
    tu = {p.name: frame.rect(p.rect) for p in pads}
    pads = sorted(pads, key=lambda p: tu[p.name][0])
    u_edge = max(r[3] for r in tu.values())
    t_lo = min(r[0] for r in tu.values()) - depth
    t_hi = max(r[2] for r in tu.values()) + depth
    near: list[tuple[str, tuple]] = []
    for name, rect in obstacles:
        ot0, ou0, ot1, ou1 = frame.rect(rect)
        if ou1 > u_edge + 1e-6 and ou0 <= u_edge + depth and ot1 > t_lo and ot0 < t_hi:
            near.append((name, (ot0, ou0, ot1, ou1)))
    near.sort(key=lambda o: o[1][0])
    near_refs = {name.split(".")[0] for name, _r4 in near}
    gaps = _free_gaps(near, t_lo, t_hi, u_edge + depth / 2)
    counts = {"signals": 0, "local": 0, "poured": 0, "unconnected": 0}
    for pad in pads:
        if not pad.net or len(net_pads.get(pad.net, ())) < 2:
            counts["unconnected"] += 1
            continue
        if pad.net in poured:
            counts["poured"] += 1
            continue
        if any(o.ref in near_refs for o in net_pads[pad.net] if o.ref != part.ref):
            counts["local"] += 1          # ends on a part right in front of the side
            continue
        counts["signals"] += 1
        if not gaps:
            continue
        t = (tu[pad.name][0] + tu[pad.name][2]) / 2
        gap = min(gaps, key=lambda g: max(g["t0"] - t, t - g["t1"], 0.0))
        gap.setdefault("pads", []).append(pad)

    faces = _facing(part, side)
    rows = _gap_rows(board, frame, gaps)
    if rows:
        state = "listed"
    elif not counts["signals"]:
        state = "no_signals"          # nothing has to leave this side
    elif not near:
        state = "clear"               # analysed: no copper within depth in front
    else:
        state = "walled"              # obstacles in front leave no free interval
    out = {"part": part.ref, "side": _BOARD_SIDE[faces], "footprint_side": side,
           "faces": faces, "pins": [pads[0].num, pads[-1].num], **counts,
           "gaps_state": state, "gaps": rows}
    fans = _fans(part, pads, obstacles, net_pads, poured | skip_fan)
    if fans:
        out["fans"] = fans
    if board.outline is not None:
        ex, ey = frame.world((t_lo + t_hi) / 2, u_edge)
        o = board.outline
        dist = {"+x": o[2] - ex, "-x": ex - o[0], "+y": o[3] - ey, "-y": ey - o[1]}[out["faces"]]
        if dist <= depth:
            out["edge_mm"] = _r(dist)
    return out


def _probe(net: str, rect, radius: float = 0.0) -> BoardPad:
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return BoardPad(ref="", num="", net=net, at=(cx, cy), rect=rect, local_at=(0.0, 0.0),
                    local_size=(rect[2] - rect[0], rect[3] - rect[1]), layers=("*.Cu",),
                    core=(rect[0] + radius, rect[1] + radius, rect[2] - radius, rect[3] - radius),
                    radius=radius)


def _escape_corridors(ics: list[BoardPart], sides_of: dict, net_pads: dict, skip: set,
                      length: float) -> list[BoardPad]:
    """The strip each escaping signal pin's track occupies as it leaves its IC
    side — a via may not sit in a neighbour's way out."""
    out: list[BoardPad] = []
    for part in ics:
        for side, pads in sides_of[part.ref].items():
            frame = _SideFrame(part, side)
            for pad in pads:
                if not pad.net or pad.net in skip or len(net_pads.get(pad.net, ())) < 2:
                    continue
                t0, _u0, t1, u1 = frame.rect(pad.rect)
                pts = [frame.world(t, u) for t in (t0, t1) for u in (u1, u1 + length)]
                xs = [q[0] for q in pts]
                ys = [q[1] for q in pts]
                out.append(_probe(pad.net, (min(xs), min(ys), max(xs), max(ys))))
    return out


def _via_site(board: PlacedBoard, pad: BoardPad, via_d: float, clearance: float,
              reach: float, corridors: list[BoardPad]) -> tuple[float, float] | None:
    """A legal via centre next to ``pad``: outside the pad, within ``reach`` of
    its edge, ``clearance`` from every other net's pad copper and from every
    other net's escape corridor, and inside the outline by the edge clearance.
    ``None`` when there is none."""
    r = via_d / 2
    cx, cy = pad.at
    half = max(pad.rect[2] - pad.rect[0], pad.rect[3] - pad.rect[1]) / 2
    span = half + reach + via_d + 4
    others = [p for p in (*board.pads, *corridors) if p.layers and p.net != pad.net
              and p.rect[0] - span < cx < p.rect[2] + span
              and p.rect[1] - span < cy < p.rect[3] + span]
    o = board.outline
    inset = board.edge_clearance_mm + r
    steps = max(1, round(reach / 0.25))
    for k in range(steps + 1):
        for i in range(16):
            a = 2 * math.pi * i / 16
            dx, dy = math.cos(a), math.sin(a)
            # distance from the pad centre to its rect edge along (dx, dy)
            hw, hh = (pad.rect[2] - pad.rect[0]) / 2, (pad.rect[3] - pad.rect[1]) / 2
            edge = min(hw / abs(dx) if abs(dx) > 1e-9 else math.inf,
                       hh / abs(dy) if abs(dy) > 1e-9 else math.inf)
            d = edge + r + k * 0.25
            vx, vy = cx + dx * d, cy + dy * d
            if o is not None and not (o[0] + inset <= vx <= o[2] - inset
                                      and o[1] + inset <= vy <= o[3] - inset):
                continue
            probe = _probe(pad.net, (vx - r, vy - r, vx + r, vy + r), r)
            if all(probe.gap_to(p) >= clearance - 1e-6 for p in others):
                return (vx, vy)
    return None


def _power_and_vias(board: PlacedBoard, ics: list[BoardPart], sides_of: dict, net_pads: dict,
                    poured: set, power: set, reach: float) -> tuple[dict, list[dict]]:
    """``(via_room, power_pins)``."""
    blocked: list[dict] = []
    checked = 0
    default = board.classes["Default"]
    corridors = _escape_corridors(ics, sides_of, net_pads, power,
                                  reach + default["via_diameter"])
    room: dict[str, bool] = {}
    for pad in board.pads:
        if not pad.layers or pad.through or pad.net not in power:
            continue
        needs = pad.net in poured and not (board.pour_layers(pad.net) & set(pad.layers))
        if not needs and pad.net in poured:
            continue
        cls = board.net_class(pad.net)
        site = _via_site(board, pad, cls["via_diameter"], cls["clearance"], reach, corridors)
        room[pad.name] = site is not None
        if needs:
            checked += 1
            if site is None:
                blocked.append({"pad": pad.name, "net": pad.net,
                                "at": [_r(pad.at[0]), _r(pad.at[1])]})
    via_room = {"needs_via": checked, "blocked": blocked, "reach_mm": reach,
                "via": [default["via_diameter"], default["via_drill"]]}

    pins: list[dict] = []
    for part in ics:
        for side, pads in sides_of[part.ref].items():
            frame = _SideFrame(part, side)
            row = sorted(pads, key=lambda p: frame.tu(*p.at)[0])
            for i, pad in enumerate(row):
                if pad.net not in power:
                    continue
                flank = [row[j] for j in (i - 1, i + 1) if 0 <= j < len(row)]
                enclosed = len(flank) == 2 and all(
                    f.net and f.net not in power and len(net_pads.get(f.net, ())) >= 2
                    for f in flank)
                has_room = room.get(pad.name, True)
                if pad.net in poured and has_room and not enclosed:
                    continue                  # a pour pin with its via site: nothing to say
                entry = {"pin": pad.name, "net": pad.net, "enclosed": enclosed,
                         "via_room": has_room}
                mates = [o for o in net_pads.get(pad.net, ()) if o.ref != part.ref]
                if mates and pad.net not in poured:
                    mate = min(mates, key=lambda o: math.dist(o.at, pad.at))
                    entry["nearest"] = mate.name
                    entry["dist_mm"] = _r(math.dist(mate.at, pad.at))
                pins.append(entry)
    return via_room, pins


def report_placement_channels(pcb_path: Path | str, *, depth_mm: float = 2.5,
                              via_reach_mm: float = 1.0, min_shared_nets: int = 3) -> dict:
    """Route-free channel arithmetic for a placed board.

    ``depth_mm`` is how far in front of an IC side an obstacle counts as
    bounding that side's escape; ``via_reach_mm`` how far from a pad's edge a
    via may sit and still be "at" the pad.

    Returns ``{ok, pcb, rules, poured_nets, sides, via_room, power_pins,
    pin_order}``:

    * ``depth_mm`` — the look-ahead the ``sides`` rows were computed at;
    * ``rules`` — ``{track, clearance, source}`` the ``fit`` counts use;
    * ``sides[]`` — ``part``, ``side`` (BOARD frame: the side of the part
      that faces the board's ``left``/``top``/``right``/``bottom`` as placed),
      ``footprint_side`` (the same side in the footprint's own frame at
      rotation 0), ``faces`` (board direction), ``pins`` ``[first, last]``,
      ``signals`` (pins that must leave), ``local`` (pins ending on a part
      right in front), ``poured``, ``unconnected``, optional ``edge_mm``,
      ``gaps_state`` and ``gaps[]``: ``between`` (obstacle names, ``"open"``
      at an unbounded end), ``at``, ``width_mm``, ``need`` (tracks that must
      pass), ``need_mm`` (their widths + clearances at their own net
      classes), ``fit`` (tracks that fit at the Default class), ``pins``,
      ``fits``. ``gaps_state`` is ``listed`` | ``clear`` (analysed: no pad
      copper within ``depth_mm`` in front of the row, so there is no gap to
      count through — NOT "nothing between here and the destination") |
      ``no_signals`` (no pin on this side has to leave) | ``walled``
      (obstacles cover the whole row: no free interval);
    * ``sides[].fans[]`` — present when the side sends >= 3 signals to one
      other part: ``to``, ``signals``, ``pins`` and ``in_fan``
      ``[{ref, crosses}]`` — every part with pad copper inside the hull of
      those connections, ``crosses`` of which pass straight over it.
      ``in_fan: []`` means the fan was analysed and is empty;
    * ``via_room`` — ``needs_via`` (SMD pads on a poured net with no pour on
      their layer), ``blocked[]`` (those with no legal via site within
      ``reach_mm``: clear of other nets' pads and of the strip a neighbouring
      signal pin escapes through);
    * ``power_pins[]`` — each IC power pin: ``pin``, ``net``, ``enclosed``
      (both neighbours are signals — a property of the PINOUT, identical on
      every placement of the part: it says the capacitor cannot sit in line
      with the pin, not that anything should move), ``via_room``, ``nearest``
      same-net pad of another part and ``dist_mm`` (the one field here a
      placement changes). A pin on a poured net is listed only when it is
      enclosed or has no via site;
    * ``pin_order[]`` — ``ic``, ``with``, ``shared_nets``, ``ic_pins``,
      ``crossings`` (straight pin-to-pin, now), ``by_rotation`` (the same
      count with the neighbour turned by each angle; ``"0"`` is now),
      ``crossing_nets`` ``{net: crossings it is in}``, ``detour`` (the fewest
      nets that, taken round or to another layer, leave the rest
      crossing-free), ``forced`` (the fewest crossings the two pinouts allow
      on one layer — no rotation or move goes below it) with ``forced_by``,
      and ``rotate`` ``{ref, by_deg, crossings, d_length_mm}`` when turning
      the neighbour strictly reduces them.

    ``ok: False`` with a ``reason`` when the board cannot be read.
    """
    try:
        board = read_placed_board(pcb_path)
    except BoardUnreadable as exc:
        return {"ok": False, "pcb": str(pcb_path), "reason": str(exc)}
    poured = board.poured_nets()
    power = board.power_nets()
    net_pads: dict[str, list[BoardPad]] = {}
    for pad in board.pads:
        if pad.net and pad.layers:
            net_pads.setdefault(pad.net, []).append(pad)
    ics = [p for p in board.parts.values() if _is_ic(p)]
    sides_of = {p.ref: _sides(p) for p in ics}
    sides: list[dict] = []
    for part in sorted(ics, key=lambda p: (-len(p.pads), p.ref)):
        obstacles = _obstacles(board, part)
        rows = [_side_report(board, part, side, pads, obstacles, net_pads, poured, depth_mm,
                             power)
                for side, pads in sides_of[part.ref].items()]
        sides.extend(sorted(rows, key=lambda r: _BOARD_ORDER.index(r["side"])))
    via_room, power_pins = _power_and_vias(board, ics, sides_of, net_pads, poured, power,
                                           via_reach_mm)
    default = board.classes["Default"]
    out = {
        "ok": True, "pcb": str(board.path), "depth_mm": depth_mm,
        "rules": {"track": default["track_width"], "clearance": default["clearance"],
                  "source": board.rules_source},
        "poured_nets": sorted(poured),
        "sides": sides,
        "via_room": via_room,
        "power_pins": power_pins[:_MAX_ROWS * 2],
        "pin_order": pin_order(board, ics, power, min_shared_nets)[:_MAX_ROWS],
    }
    if not ics:
        out["note"] = f"no SMD part with >= {_MIN_IC_PADS} pads: nothing to report per side"
    return out
