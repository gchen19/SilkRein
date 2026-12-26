"""Where a reference via may legally go: return-path companions (#243), RF fences (#265).

:func:`silkrein.authoring.authoring.return_path.add_return_path_vias` used to
drop every companion GND via at a fixed ``+x`` offset of ``radius_mm`` with no
look at what was already there — onto a foreign track, outside the board, off
the reference pour. Worse, its default ``radius_mm=0.5`` with 0.6 mm vias put
the companion's copper 0.1 mm INTO the signal via's: every default stitch was a
short. This module is the legality half of the fix.

:class:`SiteChecker` reads the board once and answers "is a reference via of
this size legal at (x, y) across these copper layers?" against:

* **copper clearance** to every foreign-net track, arc, via and pad on a layer
  of the via's span — the pair's clearance being KiCad's
  ``max(board min_clearance, netclass of either net, .kicad_dru clearance)``;
* **hole clearance** (via hole ↔ foreign copper, foreign hole ↔ via copper);
* **hole-to-hole** against every via and drilled pad, of ANY net (a drill
  crowding a drill is a fab reject whatever the nets);
* **the board edge**: inside the ``Edge.Cuts`` outline (cut-outs count), the
  via's copper at least ``min_copper_edge_clearance`` from every outline edge;
* **rule areas** that bar vias on a layer of the span;
* **the reference pour**: the point lies inside a reference-net zone outline on
  at least two copper layers of the span — the planes the stitch is there to
  tie together (the same rule :func:`...pcb.stitching._joins_two_pours` applies
  to the B'.3 grid). A zone OUTLINE is what the pour will cover once refilled;
  a stale fill is not consulted.

**Conservative on rules it cannot evaluate.** A ``.kicad_dru`` rule carries a
condition this module does not run, so every ``clearance`` / ``hole_clearance``
/ ``hole_to_hole`` / ``edge_clearance`` minimum found in the file is applied to
EVERY pair. That can refuse a site KiCad would accept, never the reverse. The
rules used are returned (:meth:`SiteRules.as_dict`) so the caller sees them.

**Two rules it does know** (#885), the pad-only ones a build writes
(:mod:`silkrein.core.authoring.component_hole_rule`), at any value but with exactly
the build's name, constraint and condition. ``pad_hole_to_hole`` is between two pad
holes, so no via is held to it. ``pad_hole_to_track`` is held beside a component pad
only, and there both ways round: the pad's hole to the via's copper and the via's
hole to the pad's copper. A rule of either name that was edited is a rule like any other.

Every check keeps a small margin (:data:`MARGIN_MM`) above the floor: DRC works
in integer nanometres and the emitted coordinates are rounded to 0.1 µm.
"""
from __future__ import annotations

import fnmatch
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import (
    _net_name_of,
    _net_tables,
    _parse_keepouts,
    _parse_zones,
    _rotate,
    zone_copper_polygons,
)
from silkrein.core.authoring.component_hole_rule import (
    PITCH_RULE,
    TRACK_RULE,
    VIA_LIKE_HOLE_MM,
)
from silkrein.core.authoring.dru_owned_rule import without
from silkrein.core.copper_geometry import read_board_copper
from silkrein.core.copper_raster import arc_points
from silkrein.core.pad_copper import iter_file_pad_copper
from silkrein.core.pad_rect import parse_at

#: Every legality test keeps this much above the rule's floor (mm).
MARGIN_MM = 0.005

#: KiCad's defaults when a board has no ``.kicad_pro`` beside it.
_DEFAULT_CLEARANCE_MM = 0.2
_DEFAULT_HOLE_TO_HOLE_MM = 0.25
_DEFAULT_HOLE_CLEARANCE_MM = 0.25
_DEFAULT_EDGE_CLEARANCE_MM = 0.5

_DRU_RE = re.compile(
    r"\(constraint\s+(clearance|hole_to_hole|hole_clearance|edge_clearance)\s+"
    r"\(min\s+([\d.]+)\s*(mm|mil|um)?\s*\)")
_UNIT_MM = {None: 1.0, "mm": 1.0, "mil": 0.0254, "um": 0.001}


@dataclass(frozen=True)
class SiteRules:
    """The floors a new via is held to, from the board's own project."""
    clearance_mm: float
    hole_to_hole_mm: float
    hole_clearance_mm: float
    edge_clearance_mm: float
    default_class_clearance_mm: float = _DEFAULT_CLEARANCE_MM
    class_clearance_mm: dict = field(default_factory=dict)     # class → mm
    patterns: tuple = ()                                        # (pattern, class)
    assignments: dict = field(default_factory=dict)             # net → [class]
    source: str = "default"
    #: the build's ``pad_hole_to_track``, 0.0 where the file has none (#885)
    pad_hole_to_track_mm: float = 0.0

    def hole_clearance(self, component_pad: bool) -> float:
        """Hole to foreign copper, between a via and a component pad or anything else."""
        return max(self.hole_clearance_mm, self.pad_hole_to_track_mm if component_pad else 0.0)

    def net_clearance(self, net: str | None) -> float:
        """The netclass clearance of ``net`` (max over every class it is in)."""
        classes = set(self.assignments.get(net or "", ()))
        for pattern, cname in self.patterns:
            if net and (pattern == net or fnmatch.fnmatchcase(net, pattern)):
                classes.add(cname)
        vals = [self.class_clearance_mm[c] for c in classes if c in self.class_clearance_mm]
        return max(vals) if vals else self.default_class_clearance_mm

    def pair_clearance(self, a: str | None, b: str | None) -> float:
        return max(self.clearance_mm, self.net_clearance(a), self.net_clearance(b))

    def as_dict(self) -> dict:
        return {"source": self.source,
                "min_clearance_mm": self.clearance_mm,
                "hole_to_hole_mm": self.hole_to_hole_mm,
                "hole_clearance_mm": self.hole_clearance_mm,
                "component_pad_hole_clearance_mm": self.hole_clearance(True),
                "edge_clearance_mm": self.edge_clearance_mm}


def _pro_rules(pro: Path) -> tuple[dict, dict] | None:
    try:
        data = json.loads(pro.read_text())
    except (OSError, ValueError):
        return None
    rules = ((data.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    return rules, data.get("net_settings") or {}


def _largest_minima(text: str) -> dict[str, float]:
    """The largest minimum of each constraint kind anywhere in ``text``."""
    out: dict[str, float] = {}
    for kind, val, unit in _DRU_RE.findall(text):
        mm = float(val) * _UNIT_MM[unit or None]
        out[kind] = max(out.get(kind, 0.0), mm)
    return out


def _dru_minima(dru: Path) -> tuple[dict[str, float], float]:
    """What ``dru`` asks of a new via: the largest minimum of each constraint kind over
    every rule but the build's two pad-only ones, and the largest ``pad_hole_to_track``."""
    try:
        text = dru.read_text(errors="replace")
    except OSError:
        return {}, 0.0
    beside_pad = "".join(m.group(0) for m in TRACK_RULE.find(text))
    spans = [m.span() for rule in (PITCH_RULE, TRACK_RULE) for m in rule.find(text)]
    return (_largest_minima(without(text, spans)),
            _largest_minima(beside_pad).get(TRACK_RULE.constraint, 0.0))


def _assignments(ns: dict) -> dict[str, list[str]]:
    raw = ns.get("netclass_assignments") or {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): ([str(v)] if isinstance(v, str) else [str(x) for x in v or []])
            for k, v in raw.items()}


def read_site_rules(pcb_path: Path | str) -> SiteRules:
    """The clearance / hole / edge floors from the ``.kicad_pro`` and
    ``.kicad_dru`` beside ``pcb_path``; KiCad's defaults where there are none."""
    pcb = Path(pcb_path)
    got = _pro_rules(pcb.with_suffix(".kicad_pro"))
    dru, pad_track = _dru_minima(pcb.with_suffix(".kicad_dru"))
    if got is None:
        rules, ns, source = {}, {}, "default"
    else:
        rules, ns = got
        source = "project"
    if dru or pad_track:
        source += "+dru"

    def floor(key: str, default: float, dru_kind: str) -> float:
        v = rules.get(key)
        base = float(v) if isinstance(v, (int, float)) and v >= 0 else default
        return max(base, dru.get(dru_kind, 0.0))

    classes = {str(c.get("name")): float(c.get("clearance", _DEFAULT_CLEARANCE_MM))
               for c in ns.get("classes") or [] if c.get("name")}
    patterns = tuple((str(p.get("pattern")), str(p.get("netclass")))
                     for p in ns.get("netclass_patterns") or [] if p.get("pattern"))
    min_clr = rules.get("min_clearance")
    return SiteRules(
        clearance_mm=max(float(min_clr) if isinstance(min_clr, (int, float)) else 0.0,
                         dru.get("clearance", 0.0)),
        hole_to_hole_mm=floor("min_hole_to_hole", _DEFAULT_HOLE_TO_HOLE_MM, "hole_to_hole"),
        hole_clearance_mm=floor("min_hole_clearance", _DEFAULT_HOLE_CLEARANCE_MM,
                                "hole_clearance"),
        edge_clearance_mm=floor("min_copper_edge_clearance", _DEFAULT_EDGE_CLEARANCE_MM,
                                "edge_clearance"),
        default_class_clearance_mm=classes.get("Default", _DEFAULT_CLEARANCE_MM),
        class_clearance_mm=classes, patterns=patterns, assignments=_assignments(ns),
        source=source, pad_hole_to_track_mm=pad_track)


# --- candidate order ---------------------------------------------------------

_CARDINALS = ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))
_DIAGONALS = ((1.0, 1.0), (-1.0, 1.0), (-1.0, -1.0), (1.0, -1.0))
#: Ring search: this many radius steps from ``radius_mm`` to ``2·radius_mm``,
#: and this many angles per ring (cardinals, diagonals, then the rest).
RING_STEPS = 10
RING_ANGLES = 16


def candidate_sites(radius_mm: float) -> list[dict]:
    """Offsets to try, in order: the 4 cardinals at ``radius_mm``, the 4
    diagonals, then rings from ``radius_mm`` out to ``2·radius_mm`` — nearest
    ring first, and within a ring the cardinals, the diagonals, then the
    remaining angles. Each is ``{dx, dy, kind, radius_mm, angle_deg}``."""
    out: list[dict] = []
    seen: set[tuple[float, float]] = set()

    def add(r: float, ang: float, kind: str) -> None:
        dx = round(r * math.cos(math.radians(ang)), 4)
        dy = round(r * math.sin(math.radians(ang)), 4)
        if (dx, dy) in seen:
            return
        seen.add((dx, dy))
        out.append({"dx": dx, "dy": dy, "kind": kind, "radius_mm": round(r, 4),
                    "angle_deg": round(ang % 360.0, 3)})

    for ux, uy in _CARDINALS:
        add(radius_mm, math.degrees(math.atan2(uy, ux)), "cardinal")
    for ux, uy in _DIAGONALS:
        add(radius_mm, math.degrees(math.atan2(uy, ux)), "diagonal")
    step = 360.0 / RING_ANGLES
    order = sorted(range(RING_ANGLES),
                   key=lambda k: (k * step % 90 != 0, k * step % 45 != 0, k))
    for i in range(RING_STEPS + 1):
        r = radius_mm * (1.0 + i / RING_STEPS)
        for k in order:
            add(r, k * step, "ring")
    return out


# --- the board, read once ---------------------------------------------------

def _seg_dist(px: float, py: float, a, b) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    span = dx * dx + dy * dy
    t = 0.0 if span <= 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / span))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _inside(px: float, py: float, poly) -> bool:
    hit = False
    j = len(poly) - 1
    for i in range(len(poly)):
        (xi, yi), (xj, yj) = poly[i], poly[j]
        if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def copper_order(doc: list) -> list[str]:
    """Copper layers top to bottom: ``F.Cu``, ``In1.Cu`` … ``InN.Cu``, ``B.Cu``
    (the layer table's own order is by id, and KiCad 9+ numbers ``B.Cu`` 2)."""
    names = []
    for layer in (sexpr.first(doc, "layers") or [])[1:]:
        if isinstance(layer, list) and len(layer) >= 2:
            name = str(layer[1]).strip('"')
            if name.endswith(".Cu"):
                names.append(name)

    def key(n: str) -> tuple[int, int]:
        if n == "F.Cu":
            return (0, 0)
        if n == "B.Cu":
            return (2, 0)
        m = re.match(r"In(\d+)\.Cu$", n)
        return (1, int(m.group(1)) if m else 0)
    return sorted(set(names), key=key)


def _expand(layers, order: list[str]) -> set[str]:
    out: set[str] = set()
    for ly in layers:
        s = str(ly).strip('"')
        if s == "*.Cu":
            out |= set(order)
        elif s == "F&B.Cu":
            out |= {"F.Cu", "B.Cu"} & set(order)
        elif s in order:
            out.add(s)
    return out


def _layer_list(node) -> list[str]:
    multi, single = sexpr.first(node, "layers"), sexpr.first(node, "layer")
    if multi is not None:
        return [str(x).strip('"') for x in multi[1:]]
    if single is not None and len(single) >= 2:
        return [str(single[1]).strip('"')]
    return []


@dataclass
class _Hole:
    x: float
    y: float
    r: float          # drill radius (the larger half-axis of an oval)
    net: str | None
    what: str
    component: bool = False    # a component pad's (see :func:`_takes_a_lead`)


@dataclass
class _Cu:
    """One foreign copper item: ``dist(x, y)`` is centre-to-copper distance."""
    net: str | None
    layers: set
    what: str
    dist: object
    bbox: tuple
    component: bool = False


def _drill_sizes(pad) -> list[float]:
    """The hole's own sizes: one for a round hole, two for a slot, none without a hole."""
    return [float(v) for v in (sexpr.first(pad, "drill") or [])[1:] if isinstance(v, (int, float))]


def _takes_a_lead(pad) -> bool:
    """Whether ``pad_hole_to_track`` covers ``pad``: plated, on a hole larger than a via
    drawn as a pad. KiCad reads the hole's X; the larger axis covers a slot either way."""
    return (str(pad[2]) == "thru_hole"
            and max(_drill_sizes(pad), default=0.0) > VIA_LIKE_HOLE_MM + 1e-6)


class SiteChecker:
    """The board's obstacles, read once; :meth:`check` grades one site."""

    def __init__(self, pcb_path: Path | str, reference_net: str, *,
                 via_size_mm: float, via_drill_mm: float,
                 rules: SiteRules | None = None,
                 unfilled_pours_block: bool = True) -> None:
        """``unfilled_pours_block=False``: another net's zone is an obstacle only
        where it has stored fill. An unfilled one takes no via's net (measured, #264)
        and its first fill is carved round the via."""
        pcb_path = Path(pcb_path)
        doc = sexpr.load(pcb_path)
        self.reference_net = reference_net
        self.rules = rules or read_site_rules(pcb_path)
        self.r_cu = via_size_mm / 2.0
        self.r_hole = via_drill_mm / 2.0
        self.order = copper_order(doc)
        id_to_name, name_to_id = _net_tables(doc)
        self.copper: list[_Cu] = []
        self.holes: list[_Hole] = []
        self._read_tracks(doc, id_to_name)
        self._read_vias(doc, id_to_name)
        self._read_pads(doc, id_to_name)
        gid = name_to_id.get(reference_net)
        self.pours: dict[str, list] = {}
        for z in _parse_zones(doc, name_to_id, self.order):
            if gid is not None and z.net_id == gid:
                for ly in z.layers:
                    self.pours.setdefault(ly, []).append(z.outline)
            elif unfilled_pours_block or z.fills:
                self._read_foreign_zone(z, id_to_name.get(z.net_id) or None)
        self.keepouts = [k for k in _parse_keepouts(doc, self.order) if k.blocks_vias]
        board = read_board_copper(pcb_path)
        self.outline = board.outline_loops if board.outline_closed else []
        self.outline_edges = [(lp[i], lp[(i + 1) % len(lp)])
                              for lp in self.outline for i in range(len(lp))]
        r = self.rules
        #: no foreign item farther than this from a site can matter to it
        self._reach = self.r_cu + MARGIN_MM + max(
            r.clearance_mm, r.hole_clearance(True), r.default_class_clearance_mm,
            *r.class_clearance_mm.values(), 0.0)

    # -- reading ---------------------------------------------------------
    def _read_tracks(self, doc, id_to_name) -> None:
        for node in doc:
            tag = sexpr.tag_of(node) if isinstance(node, list) else None
            if tag not in ("segment", "arc"):
                continue
            start, end = sexpr.first(node, "start"), sexpr.first(node, "end")
            if not (start and end):
                continue
            a = (float(start[1]), float(start[2]))
            b = (float(end[1]), float(end[2]))
            pts = [a, b]
            mid = sexpr.first(node, "mid")
            if tag == "arc" and mid:
                pts = arc_points(a, (float(mid[1]), float(mid[2])), b, 0.002)
            half = float(sexpr.value_of(node, "width", 0.2)) / 2.0
            net = _net_name_of(node, id_to_name) or None
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            runs = list(pairwise(pts))
            self.copper.append(_Cu(
                net, _expand(_layer_list(node), self.order), f"track {net or '(no net)'}",
                lambda x, y, runs=runs, half=half: min(_seg_dist(x, y, p, q)
                                                       for p, q in runs) - half,
                (min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half)))

    def _read_vias(self, doc, id_to_name) -> None:
        for via in sexpr.find_all(doc, "via"):
            at = sexpr.first(via, "at")
            if not at or len(at) < 3:
                continue
            x, y = float(at[1]), float(at[2])
            r = float(sexpr.value_of(via, "size", 0.6)) / 2.0
            d = float(sexpr.value_of(via, "drill", 0.3)) / 2.0
            net = _net_name_of(via, id_to_name) or None
            lay = _layer_list(via)
            span = set(self.span(lay[0], lay[-1])) if len(lay) >= 2 else set(self.order)
            self.copper.append(_Cu(net, span, f"via {net or '(no net)'}",
                                   lambda px, py, x=x, y=y, r=r: math.hypot(px - x, py - y) - r,
                                   (x - r, y - r, x + r, y + r)))
            self.holes.append(_Hole(x, y, d, net, f"via {net or '(no net)'}"))

    def _read_pads(self, doc, id_to_name) -> None:
        for fp, pad, cu in iter_file_pad_copper(doc):
            ref = next((str(p[2]) for p in sexpr.find_all(fp, "property")
                        if len(p) >= 3 and str(p[1]) == "Reference"), "?")
            what = f"pad {ref}.{str(pad[1]).strip(chr(34))}"
            net = _net_name_of(pad, id_to_name) or None
            layers = _expand(_layer_list(pad), self.order)
            hx, hy = cu.rect.aabb_half()
            bbox = (cu.rect.cx - hx, cu.rect.cy - hy, cu.rect.cx + hx, cu.rect.cy + hy)
            if cu.primitives or cu.outline:
                bbox = (-math.inf, -math.inf, math.inf, math.inf)
            component = _takes_a_lead(pad)
            if layers:
                self.copper.append(_Cu(net, layers, what, cu.distance, bbox, component))
            nums = _drill_sizes(pad)
            if nums and max(nums) > 0:
                fx, fy, frot = parse_at(fp)
                px, py, _ = parse_at(pad)
                wx, wy = _rotate(px, py, -frot)
                self.holes.append(_Hole(fx + wx, fy + wy, max(nums) / 2.0, net, what, component))

    def _read_foreign_zone(self, zone, net: str | None) -> None:
        """Another net's pour is an obstacle where it is copper: its stored
        fill, or its outline when the board carries none. Measured on
        solar_charger: a GND via dropped inside a stale ``+BATT`` fill is loaded
        by KiCad ON ``+BATT`` — no DRC error, the stitch silently becomes a
        power via. Keeping the via clear of the fill also keeps it from
        notching that pour on refill."""
        for ly in zone.layers:
            for poly in zone_copper_polygons(zone, ly)[0]:
                xs, ys = [p[0] for p in poly], [p[1] for p in poly]
                edges = list(zip(poly, poly[1:] + poly[:1], strict=True))
                self.copper.append(_Cu(
                    net, {ly}, f"zone {net or '(no net)'} on {ly}",
                    lambda x, y, poly=poly, edges=edges: (
                        0.0 if _inside(x, y, poly)
                        else min(_seg_dist(x, y, a, b) for a, b in edges)),
                    (min(xs), min(ys), max(xs), max(ys))))

    # -- geometry --------------------------------------------------------
    def span(self, a: str, b: str) -> list[str]:
        """Every copper layer from ``a`` to ``b`` inclusive."""
        if a not in self.order or b not in self.order:
            return [ly for ly in (a, b) if ly in self.order] or list(self.order)
        i, j = sorted((self.order.index(a), self.order.index(b)))
        return self.order[i:j + 1]

    def pour_layers(self, x: float, y: float, span) -> list[str]:
        """Layers of ``span`` on which ``(x, y)`` lies inside a reference pour."""
        return [ly for ly in span
                if any(_inside(x, y, poly) for poly in self.pours.get(ly, ()))]

    def poured_layers(self, span) -> list[str]:
        """Layers of ``span`` the reference net is poured on anywhere."""
        return [ly for ly in span if self.pours.get(ly)]

    def has_pour_in_span(self, span) -> bool:
        return len(self.poured_layers(span)) >= 2

    def check(self, x: float, y: float, span, placed=(), *,
              min_pours: int = 2) -> str | None:
        """``None`` when a reference via at ``(x, y)`` over ``span`` is legal,
        else the first reason it is not (``category: detail``). ``placed`` is
        the reference vias this run has already added, ``[(x, y)]``;
        ``min_pours`` the reference-pour layers the via must land in."""
        span_set = set(span)
        return (self._edge_reason(x, y)
                or self._area_reason(x, y, span, span_set, min_pours)
                or self._hole_reason(x, y, placed)
                or self._copper_reason(x, y, span_set))

    def _edge_reason(self, x: float, y: float) -> str | None:
        if not self.outline:
            return None
        if sum(_inside(x, y, lp) for lp in self.outline) % 2 == 0:
            return "edge: outside the board outline"
        need = self.r_cu + self.rules.edge_clearance_mm + MARGIN_MM
        if any(_seg_dist(x, y, a, b) < need for a, b in self.outline_edges):
            return "edge: within the copper-to-edge clearance"
        return None

    def _area_reason(self, x: float, y: float, span, span_set: set,
                     min_pours: int) -> str | None:
        for k in self.keepouts:
            if span_set & set(k.layers) and _inside(x, y, k.outline):
                return f"keepout: {k.name or 'rule area'} bars vias"
        if len(self.pour_layers(x, y, span)) < min_pours:
            few = "two reference-pour layers" if min_pours == 2 else "one reference pour"
            return f"off_pour: on fewer than {few}"
        return None

    def _hole_reason(self, x: float, y: float, placed) -> str | None:
        rules, rc, rh, m = self.rules, self.r_cu, self.r_hole, MARGIN_MM
        for h in self.holes:
            dist = math.hypot(x - h.x, y - h.y)
            if dist - rh - h.r < rules.hole_to_hole_mm + m:
                return f"hole_to_hole: {h.what}"
            if h.net != self.reference_net and (
                    dist - rc - h.r < rules.hole_clearance(h.component) + m):
                return f"hole_clearance: {h.what}"
        for px, py in placed:
            if math.hypot(x - px, y - py) - 2 * rh < rules.hole_to_hole_mm + m:
                return "hole_to_hole: a companion via placed in this run"
        return None

    def _copper_reason(self, x: float, y: float, span_set: set) -> str | None:
        rules, rc, rh, m, reach = self.rules, self.r_cu, self.r_hole, MARGIN_MM, self._reach
        for c in self.copper:
            if c.net == self.reference_net or not (c.layers & span_set):
                continue
            x0, y0, x1, y1 = c.bbox
            if x < x0 - reach or x > x1 + reach or y < y0 - reach or y > y1 + reach:
                continue
            d = c.dist(x, y)
            if d - rc < rules.pair_clearance(self.reference_net, c.net) + m:
                return f"clearance: {c.what}"
            if d - rh < rules.hole_clearance(c.component) + m:
                return f"hole_clearance: {c.what}"
        return None


def tally(reasons) -> dict[str, int]:
    """``{category: count}`` of a list of :meth:`SiteChecker.check` reasons."""
    return dict(Counter(r.split(":", 1)[0] for r in reasons))
