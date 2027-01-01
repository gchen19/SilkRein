"""#904 — the holes in a board's pads as they are drilled, and what a via or track keeps from
each.

A hole is the segment ``a``-``b`` grown by ``r``: a point for a round drill, the line between
the two end arcs for a slot (``(drill oval W H)``), turned with its pad. A slot read as a
round hole of its longer axis is too large across its narrow side.

How far a via stays away is :mod:`.hole_room`'s to say; :func:`via_misfit` and
:func:`track_misfit` are the arithmetic for a placer that has the board's pads:

* the via's hole to every pad's hole, on any net, at ``min_hole_to_hole``. KiCad's DRC tests
  round holes only, so a refusal beside a slot can be stricter than DRC;
* beside a pad of another net, the via's hole to the pad's copper and the pad's hole to the
  via's copper, at the board's rule or a component hole's.

:class:`BoardHoles` reads both the pads and the distances from a board file.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .. import sexpr
from ..kicad_files import read_project
from ..pad_copper import PadCopper, iter_file_pad_copper
from ..pad_rect import _unit, parse_at
from .hole_room import HoleRoom, dru_minima, hole_room, pad_hole_need, read_hole_room

_TOL = 1e-6
Point = tuple[float, float]
#: KiCad's own rule for a board whose project states none, for either distance.
KICAD_HOLE_MM = 0.25


def _to_segment(x: float, y: float, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    span = dx * dx + dy * dy
    t = 0.0 if span <= 0 else max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / span))
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def _between(a: Point, b: Point, c: Point, d: Point) -> float:
    """Distance between two segments, 0 where they cross."""
    def side(p, q, r) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0.0
    return min(_to_segment(*a, c, d), _to_segment(*b, c, d),
               _to_segment(*c, a, b), _to_segment(*d, a, b))


@dataclass(frozen=True)
class PadHole:
    a: Point
    b: Point
    r: float

    @classmethod
    def round(cls, at: Point, drill_mm: float) -> PadHole:
        return cls(at, at, drill_mm / 2.0)

    @classmethod
    def drilled(cls, at: Point, sizes: Iterable[float], angle_deg: float) -> PadHole | None:
        """The hole of a pad at ``at``: ``sizes`` is one diameter or a slot's width and
        height, ``angle_deg`` the pad's angle in the frame ``at`` is in. ``None`` without one."""
        sizes = [float(s) for s in sizes]
        if not sizes or max(sizes) <= 0:
            return None
        w, h = (sizes[0], sizes[0]) if len(sizes) < 2 else sizes[:2]
        if w == h:
            return cls.round(at, w)
        c, s = _unit(angle_deg)
        half = abs(w - h) / 2.0
        # the pad's own x or y axis, as the file turns it: R(-angle)
        dx, dy = (half * c, -half * s) if w > h else (half * s, half * c)
        return cls((at[0] - dx, at[1] - dy), (at[0] + dx, at[1] + dy), min(w, h) / 2.0)

    def moved(self, to: Callable[[float, float], Point]) -> PadHole:
        """This hole in another frame, ``to`` being the rigid move of a point into it."""
        a = to(*self.a)
        return PadHole(a, a if self.a == self.b else to(*self.b), self.r)

    def gap(self, x: float, y: float) -> float:
        """From a point to the hole's edge; negative inside it."""
        return _to_segment(x, y, self.a, self.b) - self.r

    def track_gap(self, a: Point, b: Point) -> float:
        """From a track's centre line to the hole's edge."""
        return _between(a, b, self.a, self.b) - self.r


def drill_sizes(pad) -> list[float]:
    """The numbers of a pad node's ``(drill …)``: one for a round hole, two for a slot."""
    return [float(v) for v in (sexpr.first(pad, "drill") or [])[1:] if isinstance(v, (int, float))]


@dataclass(frozen=True)
class DrilledPad:
    name: str
    net: str
    kind: str
    hole: PadHole
    #: from a point to the pad's copper, 0 or less inside it
    copper_gap: Callable[[float, float], float]
    #: the larger axis of a slot
    drill_mm: float


def misfit(worst: dict | None, rule: str, need: float, actual: float, against: str
           ) -> dict | None:
    """``worst``, or this rule's row when it is broken by more."""
    if actual - need < -_TOL and (worst is None or actual - need < worst["margin_mm"]):
        return {"rule": rule, "need_mm": round(need, 4), "actual_mm": round(actual, 4),
                "margin_mm": round(actual - need, 4), "against": against}
    return worst


def via_misfit(pads: Iterable[DrilledPad], floors: dict, net: str, at: Point, size: float,
               drill: float) -> dict | None:
    """The hole rule a via of ``net`` at ``at`` breaks by most, or ``None``:
    ``{rule, need_mm, actual_mm, margin_mm, against}``. ``floors`` is
    :meth:`.hole_room.HoleRoom.into`'s dict with ``min_hole_to_hole``."""
    worst = None
    for p in pads:
        to_hole = p.hole.gap(*at)
        worst = misfit(worst, "min_hole_to_hole", floors["min_hole_to_hole"],
                       to_hole - drill / 2, p.name)
        if p.net and p.net == net:
            continue
        rule, need = pad_hole_need(floors, p.kind, p.drill_mm)
        room = min(p.copper_gap(*at) - drill / 2, to_hole - size / 2)
        worst = misfit(worst, rule, need, room, p.name)
    return worst


def track_misfit(pads: Iterable[DrilledPad], floors: dict, net: str, a: Point, b: Point,
                 width: float) -> dict | None:
    """:func:`via_misfit` for a straight track: the holes of other nets to its copper."""
    worst = None
    for p in pads:
        if p.net and p.net == net:
            continue
        worst = misfit(worst, *pad_hole_need(floors, p.kind, p.drill_mm),
                       p.hole.track_gap(a, b) - width / 2, p.name)
    return worst


def misfit_text(bad: dict) -> str:
    """``bad`` in words, for a warning."""
    return (f"{bad['actual_mm']:g} mm from {bad['against']} where {bad['rule']} asks "
            f"{bad['need_mm']:g} mm")


def declined_vias_text(declined: list[dict]) -> str:
    """Why the vias of a generator's ``declined`` records were left out, and where: a pad
    in the way (``conflicts``), a hole (``hole_room``) or KiCad's DRC (``drc_types``)."""
    def why(r: dict) -> str:
        if r.get("hole_room"):
            return misfit_text(r["hole_room"])
        return "/".join([c["pad"] for c in r.get("conflicts") or ()] or r.get("drc_types") or ())
    crowded = "the ring would touch or crowd another net's copper"
    if any(r.get("hole_room") for r in declined):
        crowded += ", or the via would be too near a pad's hole"
    return crowded + ": " + ", ".join(
        f"{r['net']} at ({r['at_mm'][0]}, {r['at_mm'][1]}) [{why(r)}]" for r in declined)


# --- the distances --------------------------------------------------------------------

def _floors(room: HoleRoom, hole_to_hole_mm: float) -> dict:
    return room.into({"min_hole_to_hole": hole_to_hole_mm})


def read_hole_floors(pcb: Path | str) -> dict:
    """What the ``.kicad_pro`` and ``.kicad_dru`` beside ``pcb`` ask of a new via's hole."""
    pcb = Path(pcb)
    try:
        data = read_project(pcb.with_suffix(".kicad_pro"))
        rules = ((data.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    except (OSError, ValueError, AttributeError):
        rules = {}

    def rule(key: str) -> float:
        v = rules.get(key)
        return float(v) if isinstance(v, (int, float)) and v >= 0 else KICAD_HOLE_MM

    other = dru_minima(pcb.with_suffix(".kicad_dru"))[0].get("hole_to_hole", 0.0)
    return _floors(read_hole_room(pcb, rule("min_hole_clearance")),
                   max(rule("min_hole_to_hole"), other))


def spec_hole_floors(board) -> dict:
    """:func:`read_hole_floors` before the files exist: what a build of the ``BoardSpec``
    ``board`` writes; KiCad's own rules for ``None``."""
    from .board_spec_rules import resolve_design_rules
    from .component_hole_rule import TRACK_RULE, component_hole_minimum
    from .via_hole_rule import via_hole_clearance_mm
    if board is None:
        return _floors(hole_room(KICAD_HOLE_MM, None, None), KICAD_HOLE_MM)
    rules = resolve_design_rules(board)
    return _floors(hole_room(rules.min_hole_clearance_mm,
                             component_hole_minimum(TRACK_RULE, board),
                             via_hole_clearance_mm(board)), rules.min_hole_to_hole_mm)


# --- the pads of a board file ------------------------------------------------------------

def _copper_gap(copper: PadCopper, pad) -> Callable[[float, float], float]:
    """Distance to the pad's copper with its round and its cut corners, which ``PadCopper``
    squares off."""
    rect, short = copper.rect, min(copper.rect.w, copper.rect.h)
    radius = 0.0
    if copper.shape in ("circle", "oval"):
        radius = short / 2.0
    elif copper.shape == "roundrect":
        radius = float(sexpr.value_of(pad, "roundrect_rratio", 0.0) or 0.0) * short
    cut = float(sexpr.value_of(pad, "chamfer_ratio", 0.0) or 0.0) * short
    corners = {str(c) for c in (sexpr.first(pad, "chamfer") or [])[1:]} if cut > 0 else set()
    if radius <= 0 and not corners:
        return copper.distance

    def gap(x: float, y: float) -> float:
        lx, ly = rect.to_local(x, y)
        if f"{'top' if ly < 0 else 'bottom'}_{'left' if lx < 0 else 'right'}" in corners:
            # to the cut face, where the ring is thinnest; past its ends a little under
            past = (abs(lx) - rect.w / 2.0 + abs(ly) - rect.h / 2.0 + cut) / math.sqrt(2.0)
            return max(copper.distance(x, y), past)
        return math.hypot(max(abs(lx) - rect.w / 2.0 + radius, 0.0),
                          max(abs(ly) - rect.h / 2.0 + radius, 0.0)) - radius
    return gap


def _net_name(pad, table: dict[str, str]) -> str:
    """The pad's net from either dialect: ``(net 3 "GND")``, ``(net "GND")`` or ``(net 3)``."""
    words = [str(v).strip('"') for v in (sexpr.first(pad, "net") or [])[1:]]
    return table.get(words[0], words[0]) if len(words) == 1 else words[-1] if words else ""


def read_drilled_pads(doc, ref: str | None = None) -> list[DrilledPad]:
    """Every pad of a parsed board that has a hole, pegs without a number included.
    ``ref`` names the part when the footprint itself does not."""
    table = {str(n[1]): str(n[2]).strip('"') for n in sexpr.find_all(doc, "net") if len(n) > 2}
    out = []
    for fp, pad, copper in iter_file_pad_copper(doc):
        sizes = drill_sizes(pad)
        if not sizes:
            continue
        fx, fy, turn = parse_at(fp)
        px, py, angle = parse_at(pad)
        c, s = _unit(turn)
        hole = PadHole.drilled((fx + px * c + py * s, fy - px * s + py * c), sizes, angle)
        if hole is None:
            continue
        part = ref or next((str(p[2]) for p in sexpr.find_all(fp, "property")
                            if len(p) > 2 and str(p[1]) == "Reference"), "?")
        number = str(pad[1]).strip('"')
        out.append(DrilledPad(f"{part}.{number}" if number else f"{part} (no number)",
                              _net_name(pad, table), str(sexpr._sym(pad[2]) or pad[2]),
                              hole, _copper_gap(copper, pad), max(sizes[:2])))
    return out


class BoardHoles:
    """A board's drilled pads and its hole rules, read once."""

    def __init__(self, pcb: Path | str) -> None:
        self.floors = read_hole_floors(pcb)
        self.pads = read_drilled_pads(sexpr.load(Path(pcb)))

    def via(self, net: str, at: Point, size: float, drill: float) -> dict | None:
        return via_misfit(self.pads, self.floors, net, at, size, drill)

    def track(self, net: str, a: Point, b: Point, width: float) -> dict | None:
        return track_misfit(self.pads, self.floors, net, a, b, width)
