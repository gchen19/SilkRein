"""Ground vias of a planned RF front end: under the radio and at every shunt part.

A shunt part of a 2.4 GHz match is only as good as its way to the ground plane:
a few millimetres of thin track are as many nanohenries, the size of the matching
inductors themselves. An autorouter joins ground pads to each other by whatever
track is free and still passes DRC, so
:func:`~silkrein.authoring.authoring.rf_frontend_route.route_rf_chain` seats
these vias, locked, before it runs: one beside each shunt part's ground pad and
each connector's, a grid in the radio's exposed pad, and a stub from the radio's
own ground pins to that pad. The shunt at the ANT pin is tied to the ground pin
beside it instead.
"""
from __future__ import annotations

import math
from itertools import pairwise
from pathlib import Path

from silkrein.core.authoring.pad_holes import BoardHoles
from silkrein.core.kicad_files import read_project

#: KiCad's own default via, for a board whose project states none.
_VIA_MM, _DRILL_MM, _CLEARANCE_MM = 0.6, 0.3, 0.15
#: From the via to the pad it serves: no via in a small pad, which would drink its solder.
_PAD_GAP_MM = 0.1
#: Copper to board edge, and drill to drill, at least.
_EDGE_MM, _HOLE_GAP_MM = 0.5, 0.5
#: A ground pad this wide both ways is an exposed pad and takes a grid of vias.
_EXPOSED_MM = 1.5
_GRID_MM = 1.2
#: A radio ground pin this close to a shunt's ground pad is its way to ground.
_TIE_MM = 1.5
#: Extra distance tried when the closest place is taken.
_STEPS_MM = (0.0, 0.2, 0.4, 0.7, 1.0, 1.4)


def via_rule(pcb_path: Path) -> tuple[float, float, float]:
    """``(diameter, drill, clearance)`` of the board's Default net class."""
    pro = pcb_path.with_suffix(".kicad_pro")
    try:
        classes = read_project(pro)["net_settings"]["classes"]
        row = next(c for c in classes if c.get("name") == "Default")
        return (float(row["via_diameter"]), float(row["via_drill"]), float(row["clearance"]))
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return _VIA_MM, _DRILL_MM, _CLEARANCE_MM


def _point_gap(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = 0.0 if size == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def segment_gap(a, b, c, d) -> float:
    """Distance between two centre lines; 0 where they cross."""
    def side(p, q, r) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0.0
    return min(_point_gap(a, c, d), _point_gap(b, c, d), _point_gap(c, a, b), _point_gap(d, a, b))


def _box_gap(a, b, box) -> float:
    """Distance from the centre line ``a``-``b`` to a rectangle; 0 inside it."""
    x0, y0, x1, y1 = box
    if x0 <= a[0] <= x1 and y0 <= a[1] <= y1:
        return 0.0
    ring = ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))
    return min(segment_gap(a, b, p, q) for p, q in pairwise(ring))


def _outline_gap(at, ring) -> float:
    """Distance from a point to a closed outline; 0 inside it."""
    x, y = at
    inside = False
    for (xa, ya), (xb, yb) in pairwise([*ring, ring[0]]):
        if (ya > y) != (yb > y) and x < (xb - xa) * (y - ya) / (yb - ya) + xa:
            inside = not inside
    return 0.0 if inside else min(_point_gap(at, p, q) for p, q in pairwise([*ring, ring[0]]))


class GroundVias:
    """Seats vias one by one, each against everything already on the board."""

    def __init__(self, pcb: dict, lines: list[tuple], outline, rule: tuple,
                 holes: BoardHoles | None = None) -> None:
        """``lines``: the RF runs about to be drawn, as ``(net, a, b, width)``.
        ``holes``: the pads' holes and how far a via stays from each (#904)."""
        self.pad_holes = holes
        #: sites given up beside a pad's hole: ``{pad, at_mm, rule, need_mm, actual_mm, against}``
        self.refused: list[dict] = []
        from silkrein.core.analysis.pdn_parse import pad_rect_of
        names = pcb["net_names"]
        self.via, self.drill, self.clearance = rule
        self.pads = [(p, names.get(p.net_id), pad_rect_of(p).aabb()) for p in pcb["all_pads"]
                     if any(layer.endswith(".Cu") for layer in p.layers)]
        # every other copper as (net, a, b, half its width): a via is a run of no length
        self.copper = [(net, a, b, w / 2.0) for net, a, b, w in lines]
        self.copper += [(names.get(t.net_id), a, b, t.width_mm / 2.0)
                        for t in pcb["tracks"] for a, b in pairwise(t.path())]
        self.copper += [(names.get(v.net_id), v.at, v.at, v.size_mm / 2.0) for v in pcb["vias"]]
        self.holes = [v.at for v in pcb["vias"]]
        self.barred = [k.outline for k in pcb["keepouts"]
                       if k.blocks_vias and len(k.outline) >= 3]
        x0, y0, x1, y1 = outline
        self.board = (x0 + _EDGE_MM, y0 + _EDGE_MM, x1 - _EDGE_MM, y1 - _EDGE_MM)
        self.vias: list[tuple[str, tuple[float, float]]] = []
        self.stubs: list[tuple[str, tuple, tuple, float]] = []
        self.missing: list[str] = []
        self._grounded = False

    def _find(self, ref: str, pad: str) -> list[tuple]:
        return [row for row in self.pads if (row[0].ref, row[0].number) == (ref, pad)]

    def _clear(self, a, b, half: float, net: str, *own) -> bool:
        """A run keeps the clearance to other nets and stays off its net's other pads."""
        return (all(_box_gap(a, b, box) - half > (self.clearance - 1e-6 if n != net else 0.0)
                    for _p, n, box in self.pads if not any(box is o for o in own))
                and all(n == net or segment_gap(a, b, c, d) - half - h >= self.clearance - 1e-6
                        for n, c, d, h in self.copper))

    def _free(self, at, net: str, own) -> bool:
        r = self.via / 2.0
        x0, y0, x1, y1 = self.board
        return (x0 + r <= at[0] <= x1 - r and y0 + r <= at[1] <= y1 - r
                and all(_outline_gap(at, ring) > r for ring in self.barred)
                and all(math.dist(at, h) >= self.drill + _HOLE_GAP_MM for h in self.holes)
                and self._clear(at, at, r, net, own))

    def _has_room(self, at, net: str, pad: str, stubs=(), via: bool = True) -> bool:
        """The way to ground of ``pad`` at ``at``, free otherwise, against the holes of the
        board's pads: its via, and its ``stubs`` as ``(a, b, width)``."""
        if self.pad_holes is None:
            return True
        bad = self.pad_holes.via(net, at, self.via, self.drill) if via else None
        for a, b, width in stubs:
            bad = bad or self.pad_holes.track(net, a, b, width)
        if bad:
            self.refused.append({"pad": pad, "at_mm": [round(c, 4) for c in at], **bad})
        return not bad

    def _seat(self, at, net: str) -> None:
        self.vias.append((net, at))
        self.holes.append(at)
        self.copper.append((net, at, at, self.via / 2.0))

    def tie(self, ref: str, pad: str, net: str, radio: str, pins: list[str]) -> bool:
        """Join the shunt at the ANT pin to the radio's ground pin beside it, which
        :meth:`under` joined to the exposed pad: the return stays at the radio, and no
        via walls in the fine-pitch pins next to it."""
        if not self._grounded:
            return False
        for _p, _n, land in self._find(ref, pad):
            at = ((land[0] + land[2]) / 2.0, (land[1] + land[3]) / 2.0)
            for pin in (r for n in pins for r in self._find(radio, n)):
                box = pin[2]
                here = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
                sides = (box[2] - box[0], box[3] - box[1])
                if math.dist(here, at) > _TIE_MM or min(sides) >= _EXPOSED_MM:
                    continue
                half, i = min(sides) / 2.0, 0 if sides[0] >= sides[1] else 1
                out = list(here)            # straight past the pin's end, then across
                out[i] += math.copysign(sides[i] / 2.0 + half, at[i] - here[i])
                runs = ((here, tuple(out)), (tuple(out), at))
                if (all(self._clear(a, b, half, net, land, box) for a, b in runs)
                        and self._has_room(at, net, f"{ref}.{pad}", via=False,
                                           stubs=[(*run, 2.0 * half) for run in runs])):
                    for a, b in runs:
                        self._stub(net, a, b, 2.0 * half)
                    return True
        return False

    def _stub(self, net: str, a, b, width: float) -> None:
        ends = [(round(x, 4), round(y, 4)) for x, y in (a, b)]
        self.stubs.append((net, *ends, round(width, 3)))
        self.copper.append((net, *ends, width / 2.0))

    def beside(self, ref: str, pad: str, net: str) -> None:
        """One via next to each pad ``pad`` of ``ref``, the way out of the part first."""
        mine = [b for p, _n, b in self.pads if p.ref == ref]
        cx = sum(b[0] + b[2] for b in mine) / 2.0 / len(mine)
        cy = sum(b[1] + b[3] for b in mine) / 2.0 / len(mine)
        for found, _net, land in self._find(ref, pad):
            if found.kind == "thru_hole":       # its own barrel reaches the plane
                continue
            x, y = found.world_at
            out = math.atan2(y - cy, x - cx) if math.dist((x, y), (cx, cy)) > 1e-6 else 0.0
            out = round(out / (math.pi / 2)) * math.pi / 2
            x0, y0, x1, y1 = land
            width = min(x1 - x0, y1 - y0)
            for extra, turn in ((e, t) for e in _STEPS_MM for t in (0, 45, -45, 90, -90)):
                ux, uy = (math.cos(out + math.radians(turn)), math.sin(out + math.radians(turn)))
                half = min((x1 - x0) / 2 / abs(ux) if abs(ux) > 1e-6 else math.inf,
                           (y1 - y0) / 2 / abs(uy) if abs(uy) > 1e-6 else math.inf)
                reach = half + _PAD_GAP_MM + self.via / 2.0 + extra
                at = (round(x + reach * ux, 3), round(y + reach * uy, 3))
                if (self._free(at, net, land)
                        and self._clear((x, y), at, width / 2.0, net, land)
                        and self._has_room(at, net, f"{ref}.{pad}", [((x, y), at, width)])):
                    self._seat(at, net)
                    self._stub(net, (x, y), at, width)
                    break
            else:
                self.missing.append(f"{ref}.{pad}")

    def under(self, ref: str, pads: list[str], net: str) -> None:
        """A grid of vias in the exposed pad, and a stub from each ground pin to it."""
        rows = [r for p in pads for r in self._find(ref, p)]
        exposed = [b for _p, _n, b in rows if min(b[2] - b[0], b[3] - b[1]) >= _EXPOSED_MM]
        if not exposed:
            return
        land = max(exposed, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        x0, y0, x1, y1 = land
        room = [(hi - lo - self.via) / 2.0 for lo, hi in ((x0, x1), (y0, y1))]
        nx, ny = (int(r / _GRID_MM) for r in room)
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        grid = [(round(cx + i * _GRID_MM, 3), round(cy + j * _GRID_MM, 3))
                for i in range(-nx, nx + 1) for j in range(-ny, ny + 1)]
        for at in grid:
            if self._free(at, net, land) and self._has_room(at, net, f"{ref} exposed pad"):
                self._seat(at, net)
        self._grounded = any(at in grid for _n, at in self.vias)
        if not self._grounded:
            self.missing.append(f"{ref} exposed pad")
        for _pad, _net, small in rows:
            px, py = (small[0] + small[2]) / 2.0, (small[1] + small[3]) / 2.0
            if small is land or not (x0 < px < x1 or y0 < py < y1):
                continue
            end = (px, y0 if py < y0 else y1) if x0 < px < x1 else (x0 if px < x0 else x1, py)
            wide = small[2] - small[0], small[3] - small[1]
            self._stub(net, (px, py), end, min(wide))


def seat_ground(pcb: dict, plan: dict, lines: list[tuple], rule: tuple,
                holes: BoardHoles | None = None) -> GroundVias:
    """Every via and stub the plan's ``ground`` block asks for."""
    block = plan["ground"]
    seats = GroundVias(pcb, lines, block["outline_mm"], rule, holes)
    radio = block["radio"]
    for net in sorted({r["net"] for r in radio["pads"]}):
        seats.under(radio["ref"], [r["pad"] for r in radio["pads"] if r["net"] == net], net)
    for row in block["parts"]:
        pins = [r["pad"] for r in radio["pads"] if r["net"] == row["net"]]
        if not seats.tie(row["ref"], row["pad"], row["net"], radio["ref"], pins):
            seats.beside(row["ref"], row["pad"], row["net"])
    return seats
