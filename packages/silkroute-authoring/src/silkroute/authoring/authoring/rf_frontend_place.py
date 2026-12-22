"""Where each part of an RF front end goes: the geometry behind ``plan_rf_frontend``.

Everything is laid out in the corner frame :mod:`.rf_frontend` describes, once per
candidate (a corner and a row direction), and the best candidate that fits the
board is kept. A footprint is only ever turned in steps of 90 degrees, never
mirrored: the frame may be left-handed on the board, so every rotation is chosen
by where a pad ends up, not by adding an angle.

Spacing uses the placer's own envelope (pads plus its courtyard clearance, joined
with the drawn courtyard), so a posed block never reads as an overlap to the
placer that has to hold it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise

CORNERS = ("bottom_right", "top_right", "bottom_left", "top_left")
RUNS = ("x", "y")

#: Between two parts' envelopes, which already hold a clearance each.
_GAP_MM = 0.05
#: Between an envelope and the board edge.
_EDGE_MM = 0.25
#: From the copper-free rectangle to the nearest matching part's envelope.
_KEEPOUT_GAP_MM = 0.2
#: From the feed's bend to the first part's envelope.
_BEND_MM = 0.3
#: The chip antenna's land end to the board edge, as on the vendor board.
_LAND_TO_EDGE_MM = 0.5
#: A ground pin this close to the ANT pin takes the first shunt part's ground.
_NEAR_GROUND_MM = 1.0
#: Half width of the lane left for the feed in the no-track areas.
_LANE_MM = 0.5
_EPS = 1e-6


@dataclass
class Placed:
    """One laid-out candidate, in board coordinates."""
    corner: str
    run: str
    poses: dict[str, tuple[float, float, float]]
    keepout: tuple | None
    lines: list[dict]
    feed_length_mm: float
    crystal: dict | None
    frame: _Frame
    satellites: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    candidates: list[dict] = field(default_factory=list)

    def track_bars(self, clearance, line_mm: float) -> list[tuple]:
        """The bare corner on either side of the feed, as board rectangles.

        KiCad reports any track in a rule area that bars tracks, whatever the
        custom rules exempt, so the feed's own lane has to be left out of it."""
        mid, half = clearance.width_mm / 2.0, max(_LANE_MM, line_mm / 2.0 + 0.1)
        spans = ((0.0, mid - half), (mid + half, clearance.width_mm))
        return [self.frame.rect(a, 0.0, b, clearance.length_mm) for a, b in spans if b > a]


class _Frame:
    """Corner frame: origin at a board corner, X along the row, Y across it."""

    def __init__(self, corner: str, run: str, outline) -> None:
        x0, y0, x1, y1 = outline
        right, bottom = corner.endswith("right"), corner.startswith("bottom")
        self.origin = (x1 if right else x0, y1 if bottom else y0)
        h, v = (-1.0 if right else 1.0, 0.0), (0.0, -1.0 if bottom else 1.0)
        w, d = x1 - x0, y1 - y0
        self.ex, self.ey, self.lx, self.ly = (h, v, w, d) if run == "x" else (v, h, d, w)

    def vec(self, dx: float, dy: float) -> tuple[float, float]:
        """A board-frame offset, read along the frame's X and Y."""
        return (dx * self.ex[0] + dy * self.ex[1], dx * self.ey[0] + dy * self.ey[1])

    def rect(self, x0: float, y0: float, x1: float, y1: float) -> tuple:
        """A frame rectangle as the board's ``(x0, y0, x1, y1)``."""
        a, b = self.board(x0, y0), self.board(x1, y1)
        return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))

    def board(self, x: float, y: float) -> tuple[float, float]:
        return (round(self.origin[0] + x * self.ex[0] + y * self.ey[0], 4),
                round(self.origin[1] + x * self.ex[1] + y * self.ey[1], 4))


class _Body:
    """One part at one rotation, measured in the frame relative to its origin."""

    def __init__(self, frame: _Frame, part, rot: float) -> None:
        from silkroute.layout.authoring.pcb.footprint_geom import (
            courtyard_offset_rect,
            pad_world_positions,
        )
        self.part, self.rot = part, rot
        self.pads = {n: frame.vec(*p) for n, p in
                     pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot).items()}
        x0, y0, x1, y1 = courtyard_offset_rect(part, rot_deg=rot)
        a, b = frame.vec(x0, y0), frame.vec(x1, y1)
        self.box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        x0, y0, x1, y1 = courtyard_offset_rect(part, rot_deg=rot, clearance_mm=0.0)
        a, b = frame.vec(x0, y0), frame.vec(x1, y1)
        self.land = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def _turned(frame: _Frame, part, want: tuple[float, float], vector) -> _Body:
    """``part`` at the rotation where ``vector(body)`` points along ``want``."""
    for rot in (0.0, 90.0, 180.0, 270.0):
        body = _Body(frame, part, rot)
        vx, vy = vector(body)
        size = math.hypot(vx, vy)
        if size > _EPS and (vx * want[0] + vy * want[1]) / size > 0.999:
            return body
    from .rf_frontend import FrontendError
    msg = (f"{part.ref}: footprint {part.footprint} has no 90-degree turn that lines its "
           "pads up with the RF line")
    raise FrontendError(msg)


def _overlap(a: tuple, b: tuple) -> bool:
    return (min(a[2], b[2]) - max(a[0], b[0]) > _EPS
            and min(a[3], b[3]) - max(a[1], b[1]) > _EPS)


def _between(a: str, b: str):
    return lambda body: (body.pads[b][0] - body.pads[a][0], body.pads[b][1] - body.pads[a][1])


def _outward(pin: str):
    """The unit direction the side holding ``pin`` faces."""
    def direction(body: _Body) -> tuple[float, float]:
        x0, y0, x1, y1 = body.land
        px, py = body.pads[pin]
        rx, ry = (px - (x0 + x1) / 2) / (x1 - x0), (py - (y0 + y1) / 2) / (y1 - y0)
        return (math.copysign(1.0, rx), 0.0) if abs(rx) >= abs(ry) else (
            0.0, math.copysign(1.0, ry))
    return direction


def _from_centre(pin: str):
    return lambda body: body.pads[pin]


class _Layout:
    """One candidate, built with the row on Y = 0 and lifted into place at the end."""

    def __init__(self, nl, chain, soc_ref: str, antenna_ref: str, clearance,
                 frame: _Frame, satellites: dict) -> None:
        self.nl, self.chain, self.frame = nl, chain, frame
        self.soc_ref, self.antenna_ref, self.clearance = soc_ref, antenna_ref, clearance
        self.at: dict[str, tuple[_Body, float, float]] = {}
        self.leaves: set[str] = set()
        self.satellites = satellites
        self.dropped: list[str] = []
        self.soc = _turned(frame, nl.parts[soc_ref], (-1.0, 0.0), _outward(chain.ant_pin))
        self.crystals = _crystals(nl, soc_ref, self.soc, chain.ant_pin)
        self.side = self._shunt_side()

    # -- which side things hang on --

    def _shunt_side(self) -> float:
        """Away from the crystal that shares the ANT pin's side of the radio, else
        toward the board edge."""
        face = [c["dy"] for c in self.crystals if c["same_face"] and abs(c["dy"]) > _EPS]
        return -math.copysign(1.0, sum(face)) if face else -1.0

    def _first_shunt_side(self) -> float:
        """The part right at the ANT pin returns its ground to the radio's ground
        pin beside ANT when there is one."""
        px, py = self.soc.pads[self.chain.ant_pin]
        near = [(abs(y - py), y - py) for pin, (x, y) in self.soc.pads.items()
                if self.nl.pins[self.soc_ref].get(pin) in self.nl.ground
                and abs(x - px) < _NEAR_GROUND_MM and _EPS < abs(y - py) < _NEAR_GROUND_MM]
        return math.copysign(1.0, min(near)[1]) if near else self.side

    # -- the row --

    def build(self) -> None:
        parts, chain = self.nl.parts, self.chain
        cursor = self._antenna_end()
        for i in range(len(chain.nets) - 1, -1, -1):
            for ref, here, there in chain.shunts[i]:
                side = self.side if i else self._first_shunt_side()
                cursor = self._hang(ref, here, there, side, cursor)
            for row in chain.branches[i]:
                cursor = self._branch(row, cursor)
            if i:
                ref, near_soc, near_ant = chain.series[i - 1]
                body = _turned(self.frame, parts[ref], (1.0, 0.0),
                               _between(near_ant, near_soc))
                cursor = self._put(ref, body, cursor - body.box[0], -body.pads[near_soc][1])
        self._put(self.soc_ref, self.soc, cursor - self.soc.box[0],
                  -self.soc.pads[chain.ant_pin][1])
        self._leaves()
        self._lift()

    def _put(self, ref: str, body: _Body, x: float, y: float) -> float:
        self.at[ref] = (body, x, y)
        return x + body.box[2] + _GAP_MM

    def _antenna_end(self) -> float:
        """Place a connector on the row, or note where the chip's feed bends into it."""
        if self.clearance is not None:
            return self.clearance.width_mm / 2.0 + _BEND_MM
        body = _turned(self.frame, self.nl.parts[self.antenna_ref], (1.0, 0.0),
                       _from_centre(self.chain.feed_pin))
        return self._put(self.antenna_ref, body, _EDGE_MM - body.box[0],
                         -body.pads[self.chain.feed_pin][1])

    def _hang(self, ref: str, here: str, there: str, side: float, cursor: float) -> float:
        body = _turned(self.frame, self.nl.parts[ref], (0.0, side), _between(here, there))
        return self._put(ref, body, cursor - body.box[0], -body.pads[here][1])

    def _branch(self, row: dict, cursor: float) -> float:
        leaf = row["leaf"]
        if leaf is not None:
            pin = next(p for p, n in self.nl.pins[leaf].items() if n == row["net"])
            body = _turned(self.frame, self.nl.parts[leaf], (0.0, -self.side),
                           _from_centre(pin))
            if self.clearance is not None:       # its ground stays off the bare corner
                cursor = max(cursor, self.clearance.width_mm + _KEEPOUT_GAP_MM
                             - body.box[0] + body.pads[pin][0]
                             + self._branch_left(row))
        cursor = self._hang(row["ref"], row["pad"], row["far_pad"], self.side, cursor)
        if leaf is not None:
            self.at[leaf] = (body, self.at[row["ref"]][1] - body.pads[pin][0], 0.0)
            self.leaves.add(leaf)
        return cursor

    def _branch_left(self, row: dict) -> float:
        body = _turned(self.frame, self.nl.parts[row["ref"]], (0.0, self.side),
                       _between(row["pad"], row["far_pad"]))
        return body.box[0]

    def _leaves(self) -> None:
        """Seat each branch's connector beyond everything hanging on its side."""
        for ref in sorted(self.leaves):
            body, x, _ = self.at[ref]
            lo, hi = x + body.box[0], x + body.box[2]
            reach = [self._reach(b, y) for r, (b, bx, y) in self.at.items()
                     if r != ref and bx + b.box[0] < hi and bx + b.box[2] > lo]
            inner = -body.box[1] if self.side > 0 else body.box[3]
            self.at[ref] = (body, x, self.side * (max(reach) + _GAP_MM + inner))

    def _reach(self, body: _Body, y: float) -> float:
        return y + body.box[3] if self.side > 0 else -(y + body.box[1])

    def _lift(self) -> None:
        """Move the row away from the edge until nothing meets the bare corner or
        leaves the board, then seat the chip antenna."""
        low = min(y + b.box[1] for b, _, y in self.at.values())
        row_y = _EDGE_MM - low
        if self.clearance is not None:
            # whatever stands over the bare corner has to clear its far edge
            near = [y + b.box[1] for r, (b, x, y) in self.at.items()
                    if x + b.box[0] < self.clearance.width_mm + _KEEPOUT_GAP_MM]
            floor = max([-v for v in near], default=0.0)
            row_y = max(row_y, self.clearance.length_mm + _KEEPOUT_GAP_MM + floor)
        row_y = max(row_y, self._room_for_satellites())
        self.row_y = row_y
        self.at = {r: (b, x, y + row_y) for r, (b, x, y) in self.at.items()}
        if self.clearance is not None:
            self._chip()

    def _room_for_satellites(self) -> float:
        """The row height that puts every satellite on the board, or 0 when the
        board is too narrow for that."""
        spans = [(y + b.box[1], y + b.box[3]) for b, _, y in
                 [*self.at.values(), *self._satellite_poses().values()]]
        want = _EDGE_MM - min(lo for lo, _ in spans)
        return want if want + max(hi for _, hi in spans) + _EDGE_MM <= self.frame.ly else 0.0

    def _chip(self) -> None:
        nc = next(p for p in ("1", "2") if p != self.chain.feed_pin)
        part = self.nl.parts[self.antenna_ref]
        body = _turned(self.frame, part, (0.0, 1.0), _between(nc, self.chain.feed_pin))
        y = _LAND_TO_EDGE_MM - body.land[1]
        width = body.land[2] - body.land[0]
        if y + body.land[3] > self.clearance.length_mm or width > self.clearance.width_mm:
            from .rf_frontend import FrontendError
            msg = (f"{self.antenna_ref}: its {body.land[3] - body.land[1]:.2f} x {width:.2f} mm "
                   f"land does not fit the {self.clearance.length_mm} x "
                   f"{self.clearance.width_mm} mm clearance with the vendor's arrangement")
            raise FrontendError(msg)
        self.at[self.antenna_ref] = (body, self.clearance.width_mm / 2.0, y)

    # -- the radio's own neighbours --

    def _box(self, ref: str) -> tuple:
        body, x, y = self.at[ref]
        return (x + body.box[0], y + body.box[1], x + body.box[2], y + body.box[3])

    def _satellite_poses(self) -> dict[str, tuple[_Body, float, float]]:
        from silkroute.layout.authoring.pcb.footprint_geom import _rotate2
        soc, sx, sy = self.at[self.soc_ref]
        out = {}
        for ref, (dx, dy, rot) in self.satellites.items():
            ox, oy = self.frame.vec(*_rotate2(dx, dy, soc.rot))
            body = _Body(self.frame, self.nl.parts[ref], (soc.rot + rot) % 360.0)
            out[ref] = (body, sx + ox, sy + oy)
        return out

    def seat_satellites(self) -> None:
        """Turn each satellite with the radio; one that meets the chain, the bare
        corner, another satellite or the board edge is left to the placer."""
        taken = [self._box(r) for r in self.at]
        if self.clearance is not None:
            taken.append((0.0, 0.0, self.clearance.width_mm, self.clearance.length_mm))
        for ref, pose in self._satellite_poses().items():
            self.at[ref] = pose
            box = self._box(ref)
            inside = (box[0] >= 0 and box[1] >= 0 and box[2] <= self.frame.lx
                      and box[3] <= self.frame.ly)
            if inside and not any(_overlap(box, other) for other in taken):
                taken.append(box)
            else:
                del self.at[ref]
                self.dropped.append(ref)

    # -- what the caller reads --

    def needs(self) -> tuple[float, float]:
        """The board size along X and Y this layout takes."""
        return (max(x + b.box[2] for b, x, _ in self.at.values()) + _EDGE_MM,
                max(y + b.box[3] for b, _, y in self.at.values()) + _EDGE_MM)

    def pad(self, ref: str, pin: str) -> tuple[float, float]:
        body, x, y = self.at[ref]
        return x + body.pads[pin][0], y + body.pads[pin][1]

    def lines(self) -> list[dict]:
        """Each chain net's centre line, pad to pad."""
        chain, out = self.chain, []
        for i, net in enumerate(chain.nets):
            pts = [self.pad(s[0], s[1]) for s in chain.shunts[i]]
            pts += [self.pad(b["ref"], b["pad"]) for b in chain.branches[i]]
            pts.append(self.pad(chain.series[i][0], chain.series[i][1])
                       if i < len(chain.series) else self.pad(self.antenna_ref, chain.feed_pin))
            pts.append(self.pad(chain.series[i - 1][0], chain.series[i - 1][2])
                       if i else self.pad(self.soc_ref, chain.ant_pin))
            if i == len(chain.nets) - 1 and self.clearance is not None:
                feed = self.pad(self.antenna_ref, chain.feed_pin)
                row = sorted(p for p in pts if p != feed)
                pts = [feed, (feed[0], self.row_y), *row]
            else:
                pts = sorted(pts)
            out.append({"net": net, "points": [list(self.frame.board(*p)) for p in pts]})
            for b in (b for b in chain.branches[i] if b["leaf"] is not None):
                pin = next(p for p, n in self.nl.pins[b["leaf"]].items() if n == b["net"])
                ends = (self.pad(b["ref"], b["far_pad"]), self.pad(b["leaf"], pin))
                out.append({"net": b["net"], "points": [list(self.frame.board(*p))
                                                        for p in ends]})
        return out

    def crystal(self) -> dict | None:
        """How far the nearest crystal pin pair of the radio is from the antenna."""
        if not self.crystals:
            return None
        body, sx, sy = self.at[self.soc_ref]
        land, ax, ay = self.at[self.antenna_ref]
        cx, cy = ax + (land.land[0] + land.land[2]) / 2, ay + (land.land[1] + land.land[3]) / 2
        far = [(math.hypot(sx + c["at"][0] - cx, sy + c["at"][1] - cy), c)
               for c in self.crystals]
        dist, worst = min(far, key=lambda t: t[0])
        ant_y = body.pads[self.chain.ant_pin][1] + sy
        away = sy + worst["at"][1] > ant_y
        return {"ref": worst["ref"], "pins_to_antenna_mm": round(dist, 2),
                "side": "far" if away else "near"}


def _crystals(nl, soc_ref: str, soc: _Body, ant_pin: str) -> list[dict]:
    """Parts drawn as crystals that share two signal nets with the radio."""
    out = []
    ant = _outward(ant_pin)(soc)
    for ref, part in nl.parts.items():
        name = (part.symbol or "") + " " + part.footprint
        if not (ref.upper().startswith(("Y", "X")) or "crystal" in name.lower()):
            continue
        shared = {n for n in nl.pins.get(ref, {}).values() if n not in nl.ground}
        pins = [p for p, n in nl.pins[soc_ref].items() if n in shared]
        if len(pins) < 2:
            continue
        x = sum(soc.pads[p][0] for p in pins) / len(pins)
        y = sum(soc.pads[p][1] for p in pins) / len(pins)
        out.append({"ref": ref, "at": (x, y), "dy": y - soc.pads[ant_pin][1],
                    "same_face": all(_outward(p)(soc) == ant for p in pins)})
    return out


def place_chain(nl, chain, *, soc_ref: str, antenna_ref: str, clearance, outline,
                corner: str, run: str, satellites: dict | None = None) -> Placed:
    """The best candidate that fits, or a refusal that states the size needed."""
    from .rf_frontend import FrontendError
    trials = []
    for c in CORNERS if corner == "auto" else (corner,):
        for r in RUNS if run == "auto" else (run,):
            frame = _Frame(c, r, outline)
            lay = _Layout(nl, chain, soc_ref, antenna_ref, clearance, frame,
                          satellites or {})
            lay.build()
            nx, ny = lay.needs()
            lay.seat_satellites()
            fits = nx <= frame.lx + _EPS and ny <= frame.ly + _EPS
            vendor = frame.ly <= frame.lx + _EPS
            trials.append((c, r, frame, lay, (nx, ny), fits, vendor))
    rows = [{"corner": c, "run": r, "fits": fits, "vendor_orientation": vendor,
             "needs_board_mm": [round(v, 2) for v in ((nx, ny) if r == "x" else (ny, nx))],
             "crystal": lay.crystal(), "satellites_left_out": lay.dropped}
            for c, r, _f, lay, (nx, ny), fits, vendor in trials]
    good = [(row, t) for row, t in zip(rows, trials, strict=True) if row["fits"]]
    if not good:
        need = sorted({tuple(r["needs_board_mm"]) for r in rows}, key=lambda s: s[0] * s[1])
        msg = (f"the RF block does not fit the {outline[2] - outline[0]:g} x "
               f"{outline[3] - outline[1]:g} mm board; it needs at least "
               + " or ".join(f"{w:g} x {h:g} mm" for w, h in need))
        raise FrontendError(msg)
    good.sort(key=lambda g: (not g[0]["vendor_orientation"], len(g[0]["satellites_left_out"]),
                             -(g[0]["crystal"] or {}).get("pins_to_antenna_mm", 0.0)))
    row, (c, r, frame, lay, *_rest) = good[0]
    warnings = _notes(row, clearance, auto=corner == "auto")
    lines = lay.lines()
    keep = None
    if clearance is not None:
        keep = frame.rect(0.0, 0.0, clearance.width_mm, clearance.length_mm)
    on_chain = [ln for ln in lines if ln["net"] in chain.nets]
    length = sum(math.dist(p, q) for ln in on_chain
                 for p, q in pairwise(ln["points"]))
    return Placed(
        corner=c, run=r, keepout=keep, lines=lines, feed_length_mm=round(length, 2),
        poses={ref: (*frame.board(x, y), b.rot) for ref, (b, x, y) in lay.at.items()},
        crystal=row["crystal"], frame=frame, warnings=warnings, candidates=rows,
        satellites=[r for r in lay.satellites if r in lay.at])


def _notes(row: dict, clearance, *, auto: bool) -> list[str]:
    out = []
    if clearance is not None and not row["vendor_orientation"]:
        out.append("the antenna body lies along the board's long edge; the vendor's board "
                   "has it along the short edge, and its figures are for that arrangement")
    crystal = row["crystal"] or {}
    if clearance is not None and crystal.get("side") == "near":
        out.append(f"{crystal['ref']}'s pins are on the antenna's side of the radio, "
                   f"{crystal['pins_to_antenna_mm']} mm from it; "
                   + ("no corner of this board that seats as many parts beside the radio turns "
                      "them away" if auto else
                      "corner='auto' picks a corner that turns them away when one fits"))
    if row["satellites_left_out"]:
        out.append(f"{row['satellites_left_out']} do not fit beside the radio on this board "
                   "and are left to the placer: check their distance to the radio's pins")
    return out
