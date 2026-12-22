"""What sits too close to an antenna on a board: copper, noise sources, metal.

The keep-out rules (:mod:`~silkroute.analysis.analysis.antenna_rules`,
:mod:`.chip_antenna_static`) say whether the antenna's own clearance is drawn.
Nothing said whether a buck inductor stands 3 mm from the chip, or a coin-cell
holder covers it from the back: a board can pass every keep-out rule and still
desensitise its own receiver. :func:`check_antenna_proximity` measures the
board file and ranks what is near.

Two kinds of trouble, two kinds of limit:

* **Copper in the clearance** detunes the antenna. Its limit is the vendor's:
  the catalog rectangle of a chip antenna, else the outline the footprint
  ships, else the keep-out the board draws. Only without all three does a rule
  of thumb stand in, and the finding is then weaker.
* **Noise sources and metal nearby** (switchers, crystals, connectors,
  batteries, screws, other antennas) have no vendor number that holds across
  boards. Every such limit is a RULE OF THUMB, says so in ``limits``, and can
  be replaced by the caller.

Distances are edge to edge in plan, from the box round the antenna's own copper
to the part's courtyard (or pads). Board thickness is ignored, so a part under
the antenna on the other side reads 0. No field is solved: a distance is not a
detuning or a sensitivity loss in dB.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

from silkroute.analysis.analysis.annotate import annotate
from silkroute.analysis.analysis.antenna_rules import _antenna_geometry
from silkroute.analysis.analysis.graph import NetGraph
from silkroute.analysis.analysis.layout_rules import (
    derive_switcher_keepouts,
    switcher_keepouts_by_name,
)
from silkroute.analysis.analysis.pdn import _point_in_poly
from silkroute.core import sexpr
from silkroute.core.analysis.pdn_parse import (
    _parse_at,
    _parse_pcb,
    pad_rect_of,
    zone_copper_polygons,
)
from silkroute.core.component_values import parse_value
from silkroute.parts.threed.heights import heuristic_height_mm

from .chip_antenna import resolve_entry
from .chip_antenna_static import (
    _feed_chain,
    chip_antenna_keepout_rect,
    chip_board_facts,
    chip_land_mismatch,
)

__all__ = ["DEFAULT_LIMITS_MM", "check_antenna_proximity"]

_THUMB = "rule of thumb"
_C_MM_HZ = 299_792_458e3
#: ``{name: (mm, what it is and where it comes from)}``. Not one of the
#: distances is a vendor's: datasheets give a copper clearance and nothing for
#: a switcher or a battery.
DEFAULT_LIMITS_MM: dict[str, tuple[float, str]] = {
    name: (mm, f"{_THUMB}: {what}") for name, mm, what in (
        ("copper_mm", 3.0, ("used only when no catalog rectangle, footprint outline or "
                            "drawn keep-out says how far copper must stay")),
        ("switcher_mm", 10.0, "switching inductors and switch-node copper"),
        ("clock_mm", 5.0, "crystals, oscillators, clock and USB data copper"),
        ("hs_connector_mm", 10.0, ("USB, HDMI, Ethernet and similar connectors, whose "
                                   "cable carries noise and is itself metal")),
        ("connector_mm", 5.0, "any other connector"),
        ("metal_mm", 10.0, ("batteries, shields, screws, magnets; a twelfth of a "
                            "free-space wavelength when the frequency is known")),
        ("tall_part_mm", 5.0, "parts at least tall_height_mm high"),
        ("tall_height_mm", 3.0, "height from which a part counts as tall"),
        ("other_antenna_mm", 30.0, ("a quarter of a free-space wavelength between "
                                    "antennas (30.6 mm at 2.45 GHz)")),
    )
}
#: Limits that follow the wavelength, as a fraction of it.
_LAMBDA_FRAC = {"metal_mm": 1.0 / 12.0, "other_antenna_mm": 0.25}
#: Below this a "small antenna" is a coil or a stub, whose reach is its own size:
#: a quarter wavelength (5.5 m at 13.56 MHz) would put every board out of bounds.
_LAMBDA_F_MIN_HZ = 100e6
#: More signal nets than this is a module or an IC, not an antenna (catalog: 2).
_MAX_ANTENNA_NETS = 4
#: Overlap below this is copper that touches the clearance's edge, not in it.
_TOUCH_MM = 0.01
#: From here up an inductor filters or converts power; matching parts are nH.
_POWER_INDUCTOR_H = 100e-9
#: "10" on an inductor parses as ten henry: a value with no unit, not a reading.
_NO_INDUCTOR_H = 1.0
#: KiCad's name for the net of a pin nothing is wired to.
_UNCONNECTED = "unconnected-("
#: The shared classifier reads any "d-" as USB D-, ``Net-(LED-K)`` included.
_USB_NET = re.compile(r"USB|(^|[^A-Za-z])D[+-]|(^|_)D[PMN]\d?(_|$)", re.IGNORECASE)
_SEVERITY = ("high", "medium", "low")

_HS_CONNECTOR = re.compile(
    r"USB|TYPE-?C|HDMI|DisplayPort|RJ-?45|Ethernet|SATA|PCIe?|M\.2|SFP", re.IGNORECASE)
_CONNECTOR_REF = re.compile(r"^(J|P|CN|CON|USB|HDMI|RJ)\d")
_KHZ = re.compile(r"khz|32[.k]768|\dk$")
_CRYSTAL_LIB = re.compile(r"^(Crystal|Oscillator)", re.IGNORECASE)
_ANTENNA_REF = re.compile(r"^(AE|ANT)\d", re.IGNORECASE)
_ANTENNA_LIB = re.compile(r"^(RF_)?Antenna|:IFA_")
#: Parts no :data:`_METAL` word applies to: a "Motor driver" IC, a "CR0402" resistor.
_NOT_METAL_REF = re.compile(r"^(R|RN|C|L|FB|D|Q|U|IC|TP|SW)\d")
#: ``group: what its footprint or value is called``.
_METAL = {
    "battery": re.compile(r"Battery|CoinCell|\bCR\d{4}\b", re.IGNORECASE),
    "shield": re.compile(r"Shield(ing)?[_:]|RF_Shielding|Shield_?Can", re.IGNORECASE),
    "screw": re.compile(r"MountingHole|Screw|Standoff", re.IGNORECASE),
    "magnet_or_motor": re.compile(r"Buzzer|Speaker|Motor|Vibrat|Transducer|Heatsink",
                                  re.IGNORECASE),
}
#: ``group: (limit, why)`` of the parts :func:`_classify` names.
_PART_RULES = {
    "switching_inductor": ("switcher_mm", (
        "the inductor of a switching converter radiates its harmonics into the "
        "antenna and raises the receiver's noise floor")),
    "power_inductor": ("switcher_mm", (
        "its value makes it a power inductor, not a matching part: if a converter "
        "drives it (an SoC's internal DC/DC does) it radiates into the antenna")),
    "inductor_value_unknown": ("switcher_mm", (
        "its value could not be read: if this is a power inductor it radiates into "
        "the antenna; a matching inductor is nH and harmless here")),
    "rf_module": ("other_antenna_mm", (
        "a radio module often carries its own antenna: if this one does, the two "
        "couple and detune each other")),
    "crystal": ("clock_mm", (
        "crystal harmonics fall in the band and the transmitter couples back into "
        "the oscillator")),
    "crystal_khz": ("clock_mm", (
        "a kHz crystal is weak as a source, and sensitive to the transmitter")),
    "other_antenna": ("other_antenna_mm", (
        "two antennas this close couple and detune each other; at one frequency "
        "each also absorbs what the other radiates")),
    "battery": ("metal_mm", (
        "a battery or its holder is a large conductor: it detunes the antenna "
        "and shadows it")),
    "shield": ("metal_mm", "a shield can is a grounded wall beside the antenna"),
    "screw": ("metal_mm", (
        "a metal screw or standoff here is a conducting post; nylon would not matter")),
    "magnet_or_motor": ("metal_mm", "a metal-bodied part this size loads the antenna"),
    "hs_connector": ("hs_connector_mm", (
        "the plug and cable are metal beside the antenna, and the data lines "
        "carry noise in band")),
    "connector": ("connector_mm", (
        "a mated plug and its wires are metal beside the antenna")),
}
#: Groups worth a look, never more.
_SOFT = ("crystal_khz", "inductor_value_unknown", "rf_module")


# --- plan geometry: boxes, segments, polygons (mm) --------------------------

def _box_gap(a: tuple, b: tuple) -> float:
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))


def _foot(p: tuple, a: tuple, b: tuple) -> tuple:
    """The point of segment ``a``-``b`` nearest to ``p``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll))
    return a[0] + t * dx, a[1] + t * dy


def _seg_enters(a: tuple, b: tuple, box: tuple) -> bool:
    """Liang-Barsky: does the segment share a point with the box?"""
    t0, t1 = 0.0, 1.0
    for i in (0, 1):
        d = b[i] - a[i]
        lo, hi = box[i] - a[i], box[i + 2] - a[i]
        if d == 0:
            if lo > 0 or hi < 0:
                return False
            continue
        u, v = sorted((lo / d, hi / d))
        t0, t1 = max(t0, u), min(t1, v)
        if t0 > t1:
            return False
    return True


def _seg_gap(a: tuple, b: tuple, box: tuple) -> float:
    if _seg_enters(a, b, box):
        return 0.0
    corners = ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))
    return min(*(math.dist(c, _foot(c, a, b)) for c in corners),
               _box_gap((*a, *a), box), _box_gap((*b, *b), box))


def _poly_gap(poly: list, box: tuple) -> float:
    if _point_in_poly(box[0], box[1], poly):
        return 0.0
    return min(_seg_gap(a, b, box) for a, b in pairwise([*poly, poly[0]]))


# --- the board as shapes -----------------------------------------------------

@dataclass(frozen=True)
class _Copper:
    kind: str               # track | via | pad | pour | graphic
    net: str
    layers: tuple
    points: tuple           # a point, a polyline, or a closed polygon
    half: float = 0.0       # half width of a stroke, radius of a via
    closed: bool = False
    from_outline: bool = False      # an unfilled pour, read by its outline

    def gap(self, box: tuple) -> float:
        if self.closed:
            g = _poly_gap(list(self.points), box)
        elif len(self.points) == 1:
            g = _box_gap((*self.points[0], *self.points[0]), box)
        else:
            g = min(_seg_gap(a, b, box) for a, b in pairwise(self.points))
        return max(0.0, g - self.half)

    def nearest_point(self, box: tuple) -> list:
        """A point of this copper to look at: where it comes closest to the
        middle of ``box`` (centreline of a stroke)."""
        c = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
        if self.closed and _point_in_poly(*c, list(self.points)):
            return [round(v, 2) for v in c]
        run = [*self.points, self.points[0]]
        best = min((_foot(c, a, b) for a, b in pairwise(run)),
                   key=lambda q: math.dist(q, c))
        return [round(v, 2) for v in best]


@dataclass
class _Part:
    ref: str
    lib: str
    value: str
    side: str
    box: tuple
    nets: set = field(default_factory=set)

    @property
    def text(self) -> str:
        return f"{self.lib} {self.value}"


def _copper_items(pcb: dict, antenna_ref: str, graphics: Iterable) -> list[_Copper]:
    names = pcb["net_names"]

    def net(i) -> str:
        return names.get(i) or "<no net>"

    out = [_Copper("track", net(t.net_id), (t.layer,), tuple(t.path()), t.width_mm / 2.0)
           for t in pcb["tracks"]]
    out += [_Copper("via", net(v.net_id), tuple(v.layers), (v.at,), v.size_mm / 2.0)
            for v in pcb["vias"]]
    out += [_Copper("pad", net(p.net_id), tuple(p.layers),
                    tuple(pad_rect_of(p).corners()), closed=True)
            for p in pcb["all_pads"] if p.ref != antenna_ref and p.layers]
    for z in pcb["zones"]:
        for ly in z.layers:
            polys, source = zone_copper_polygons(z, ly)
            out += [_Copper("pour", net(z.net_id), (ly,), tuple(p), closed=True,
                            from_outline=source == "outline") for p in polys]
    out += [_Copper("graphic", net(getattr(g, "net_id", None)), tuple(g.layers),
                    tuple(g.outline), g.width_mm / 2.0, closed=len(g.outline) > 2)
            for g in graphics if g.owner is not None and g.owner != antenna_ref]
    return out


def _courtyard_points(fp: list, rot_deg: float = 0.0) -> list[tuple]:
    """Points whose bounding box, once turned by ``rot_deg``, is the courtyard's.

    A rectangle is given by two corners in the file and needs all four here, and
    a circle the corners of the box that is square to the BOARD: two corners of
    a rectangle turned 135 degrees span no width at all."""
    out: list[tuple] = []
    for tag in ("fp_line", "fp_rect", "fp_poly", "fp_arc", "fp_circle"):
        for g in sexpr.find_all(fp, tag):
            if not str(sexpr.value_of(g, "layer", "")).endswith(".CrtYd"):
                continue
            pts = {k: sexpr.first(g, k) for k in ("start", "mid", "end", "center")}
            got = {k: (float(v[1]), float(v[2])) for k, v in pts.items() if v is not None}
            if tag == "fp_circle" and {"center", "end"} <= set(got):
                (cx, cy), r = got["center"], math.dist(got["center"], got["end"])
                turn = [math.radians(rot_deg + 45.0 + 90.0 * k) for k in range(4)]
                out += [(cx + r * math.sqrt(2.0) * math.cos(t),
                         cy + r * math.sqrt(2.0) * math.sin(t)) for t in turn]
                continue
            if tag == "fp_rect" and {"start", "end"} <= set(got):
                (x0, y0), (x1, y1) = got["start"], got["end"]
                out += [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
                continue
            out += got.values()
            if (poly := sexpr.first(g, "pts")) is not None:
                out += [(float(xy[1]), float(xy[2])) for xy in sexpr.find_all(poly, "xy")]
    return out


def _parts(doc: list, pcb: dict) -> list[_Part]:
    pads: dict[str, list] = {}
    for p in pcb["all_pads"]:
        pads.setdefault(p.ref, []).append(p)
    out = []
    for fp in sexpr.find_all(doc, "footprint"):
        props = {str(q[1]): str(q[2]) for q in sexpr.find_all(fp, "property") if len(q) >= 3}
        ref = props.get("Reference", "")
        fx, fy, rot = _parse_at(fp)
        c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        # y-down board frame: a footprint angle turns its children clockwise
        pts = [(fx + x * c + y * s, fy - x * s + y * c) for x, y in _courtyard_points(fp, rot)]
        if not pts:
            pts = [q for p in pads.get(ref, ()) for q in pad_rect_of(p).corners()]
        xs, ys = [p[0] for p in pts] or [fx], [p[1] for p in pts] or [fy]
        out.append(_Part(
            ref=ref, lib=str(fp[1]), value=props.get("Value", ""),
            side="bottom" if str(sexpr.value_of(fp, "layer", "")).startswith("B.") else "top",
            box=(min(xs), min(ys), max(xs), max(ys)),
            nets={pcb["net_names"].get(p.net_id) for p in pads.get(ref, ())} - {None, ""}))
    return out


def _graph(doc: list, parts: list[_Part]) -> NetGraph:
    """The board's own netlist, with the pin names KiCad saved on its pads."""
    nets: dict[str, list[dict]] = {}
    for fp in sexpr.find_all(doc, "footprint"):
        ref = next((str(q[2]) for q in sexpr.find_all(fp, "property")
                    if len(q) >= 3 and str(q[1]) == "Reference"), "")
        for pad in sexpr.find_all(fp, "pad"):
            net = sexpr.first(pad, "net")
            if net is None or not str(net[-1]):
                continue
            fn, pt = sexpr.first(pad, "pinfunction"), sexpr.first(pad, "pintype")
            nets.setdefault(str(net[-1]), []).append({
                "ref": ref, "pin": str(pad[1]),
                "pinfunction": str(fn[1]) if fn else None,
                "pintype": str(pt[1]) if pt else None})
    graph = NetGraph.from_describe({
        "components": [{"ref": p.ref, "value": p.value, "footprint": p.lib} for p in parts],
        "nets": [{"name": n, "nodes": nodes, "code": i}
                 for i, (n, nodes) in enumerate(sorted(nets.items()))]})
    annotate(graph)
    return graph


# --- the antenna and its clearance -------------------------------------------

def _catalog_entry(part: _Part, mpn: str | None):
    if mpn is not None:
        entry = resolve_entry(mpn)
        if entry.antenna_type != "chip":
            msg = (f"{entry.mpn} is a cabled {entry.antenna_type} antenna: it is not mounted on "
                   f"the board, so nothing on the board is measured from it")
            raise ValueError(msg)
        return entry
    try:
        return resolve_entry(part.value) if part.value else None
    except ValueError:
        return None


def _catalog_box(pcb_path: Path, ref: str, entry, warnings: list) -> tuple:
    facts = chip_board_facts(pcb_path, ref, entry)
    chip = facts["chip"]
    if (note := chip_land_mismatch(facts["pads_bbox"], entry, ref)):
        warnings.append(note)
    if chip is None:
        msg = "its pads give no body axis"
        raise ValueError(msg)
    return tuple(chip_antenna_keepout_rect(
        entry, chip["centre"], 0.0 if chip["axis"] == "x" else 90.0, facts["board_bbox"]))


def _region(pcb_path: Path, part: _Part, entry, geo: dict, pcb: dict,
            copper_mm: float | None, warnings: list) -> dict:
    """The box copper must stay out of, and who says so."""
    rad = geo["radiator"]
    if copper_mm is not None:
        return {"box": _grown(rad, copper_mm), "source": f"caller's copper_mm {copper_mm:g}",
                "vendor": True, "round": True}
    if entry is not None and entry.ground_clearance is None:
        warnings.append(f"the catalog records no clearance rectangle for {entry.mpn}")
    elif entry is not None:
        try:
            return {"box": _catalog_box(pcb_path, part.ref, entry, warnings), "vendor": True,
                    "source": (f"{entry.mpn} clearance {entry.ground_clearance.length_mm:g} x "
                               f"{entry.ground_clearance.width_mm:g} mm (vendor, catalog)")}
        except ValueError as exc:
            note = f"the catalog clearance of {entry.mpn} could not be placed: {exc}"
            warnings.append(note)
            got = _region(pcb_path, part, None, geo, pcb, None, warnings)
            return {**got, "unplaced": note}
    hint = geo["hint"]
    if hint is not None and hint[2] > hint[0] and hint[3] > hint[1]:
        return {"box": geo["hint"], "source": "the footprint's own Dwgs.User outline",
                "vendor": True}
    cx, cy = (rad[0] + rad[2]) / 2.0, (rad[1] + rad[3]) / 2.0
    over = [k for k in pcb["keepouts"]
            if k.blocks_copperpour and _point_in_poly(cx, cy, k.outline)]
    if over:
        # The smallest: a rule area over the whole board is not this clearance.
        boxes = [_bbox(k.outline) for k in over]
        return {"box": min(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])),
                "source": "the keep-out area drawn on the board", "vendor": True}
    mm, why = DEFAULT_LIMITS_MM["copper_mm"]
    warnings.append(f"nothing says how far copper must stay from {part.ref} (no catalog part, "
                    f"footprint outline or keep-out): {mm:g} mm round it is used")
    return {"box": _grown(rad, mm), "source": why, "vendor": False, "round": True}


def _bbox(pts) -> tuple:
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


def _grown(b: tuple, d: float) -> tuple:
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


# --- what is near ------------------------------------------------------------

@dataclass
class _Scan:
    """One antenna's surroundings while they are being measured."""
    radiator: tuple
    region: dict
    limits: dict
    findings: list = field(default_factory=list)
    nearest: dict = field(default_factory=dict)
    counts: dict = field(default_factory=dict)

    def near(self, group: str, item: str, gap: float) -> None:
        self.counts[group] = self.counts.get(group, 0) + 1
        if group not in self.nearest or gap < self.nearest[group]["distance_mm"]:
            self.nearest[group] = {"item": item, "distance_mm": round(gap, 2)}

    def part(self, group: str, p: _Part, limit: str, why: str, *, soft: bool = False) -> None:
        gap = _box_gap(p.box, self.radiator)
        self.near(group, p.ref or p.lib, gap)
        lim = self.limits[limit]
        if gap >= lim:
            return
        sev = "low" if soft else "high" if gap < lim / 2.0 else "medium"
        self.findings.append({
            "severity": sev, "kind": group, "item": p.ref or p.lib,
            "value": p.value, "footprint": p.lib, "side": p.side,
            "distance_mm": round(gap, 2), "limit_mm": round(lim, 2), "limit": limit,
            "at_mm": [round((p.box[0] + p.box[2]) / 2.0, 2),
                      round((p.box[1] + p.box[3]) / 2.0, 2)],
            "why": why})

    def net(self, group: str, name: str, items: list[_Copper], limit: str, why: str) -> None:
        if not items:
            return
        gap, c = min(((c.gap(self.radiator), c) for c in items), key=lambda r: r[0])
        self.near(group, name, gap)
        lim = self.limits[limit]
        if gap < lim:
            self.findings.append({
                "severity": "high" if gap < lim / 2.0 else "medium", "kind": group,
                "item": name, "copper": c.kind, "layer": ",".join(c.layers),
                "distance_mm": round(gap, 2), "limit_mm": round(lim, 2), "limit": limit,
                "at_mm": c.nearest_point(self.radiator), "why": why})


def _scan_clearance(scan: _Scan, copper: list[_Copper], own: set, keepouts: list) -> None:
    """Every net's copper inside the clearance box, one finding a net."""
    if scan.region.get("unplaced"):
        scan.findings.append({
            "severity": "high", "kind": "clearance_not_placed", "item": "clearance",
            "distance_mm": 0.0, "limit_mm": None, "limit": "clearance",
            "at_mm": [round((scan.radiator[i] + scan.radiator[i + 2]) / 2.0, 2) for i in (0, 1)],
            "why": scan.region["unplaced"]})
    box = _grown(scan.region["box"], -_TOUCH_MM)
    by_net: dict[str, list] = {}
    for c in copper:
        if c.net in own or c.gap(box) > 0:
            continue
        if c.from_outline and _barred(c, box, keepouts):
            continue
        by_net.setdefault(c.net, []).append(c)
    scan.counts["copper_in_clearance"] = len(by_net)
    for net, items in sorted(by_net.items()):
        gap, c = min(((c.gap(scan.radiator), c) for c in items), key=lambda r: r[0])
        kinds = sorted({i.kind for i in items})
        unfilled = all(i.from_outline for i in items)
        scan.findings.append({
            "severity": "high" if scan.region["vendor"] else "medium",
            "kind": "copper_in_clearance", "item": net,
            "copper": ",".join(kinds), "count": len(items),
            "layer": ",".join(sorted({ly for i in items for ly in i.layers})),
            "distance_mm": round(gap, 2), "limit_mm": None, "limit": "clearance",
            "at_mm": c.nearest_point(scan.radiator),
            "why": (f"copper of net {net} is inside the antenna's clearance "
                    f"({scan.region['source']}): it detunes the antenna"
                    + ("; the pour is unfilled and nothing stops it filling here"
                       if unfilled else ""))})


def _less_ground_strap(copper: list[_Copper], grounded: set, region: dict,
                       warnings: list, ref: str) -> list[_Copper]:
    """``copper`` without the ground tracks and vias in the clearance of an antenna
    that has a ground terminal: something must reach it. Pours stay."""
    if not grounded:
        return copper
    box = _grown(region["box"], -_TOUCH_MM)
    strap = [c for c in copper if c.net in grounded and c.kind in ("track", "via")
             and c.gap(box) == 0]
    if strap:
        warnings.append(f"{ref} has a ground terminal, so {len(strap)} ground track(s) / via(s) "
                        "in its clearance are not findings: keep only the vendor's strap")
    dropped = set(map(id, strap))
    return [c for c in copper if id(c) not in dropped]


def _barred(pour: _Copper, box: tuple, keepouts: list) -> bool:
    """Does one pour-barring rectangle cover all of ``box`` on the pour's layer?"""
    return any(k.blocks_copperpour and pour.layers[0] in k.layers
               and all(_point_in_poly(x, y, k.outline)
                       for x in (box[0], box[2]) for y in (box[1], box[3]))
               for k in keepouts)


def _switchers(graph: NetGraph) -> tuple[set, set]:
    """``(switch nets, inductor refs)`` by pin name, then by net name."""
    nets: set = set()
    inductors: set = set()
    for k in (*derive_switcher_keepouts(graph), *switcher_keepouts_by_name(graph)):
        nets.update(k.switch_nets)
        inductors.update(k.inductors)
    return nets, inductors


def _is_crystal(p: _Part) -> bool:
    return bool(_CRYSTAL_LIB.match(p.lib.split(":")[0]) or _CRYSTAL_LIB.match(p.lib.split(":")[-1])
                or re.match(r"^Y\d", p.ref))


def _inductance(p: _Part) -> float | None:
    """Henry of an ``L`` part, ``inf`` when its value cannot be read ("10uH 2A"
    is read by its first word); ``None`` for any other part."""
    if not re.match(r"^L\d", p.ref):
        return None
    words = p.value.split()
    got = parse_value(p.value) or (parse_value(words[0]) if words else None)
    return got or math.inf


def _classify(p: _Part, sw_inductors: set) -> str | None:
    """The :data:`_PART_RULES` group of a part worth measuring; the first match."""
    connector = p.lib.startswith("Connector") or bool(_CONNECTOR_REF.match(p.ref))
    metal = (None if _NOT_METAL_REF.match(p.ref) else
             next((group for group, pat in _METAL.items() if pat.search(p.text)), None))
    slow = bool(_KHZ.search(p.value.lower().replace(" ", "")))
    henry = _inductance(p)
    tests = (
        ("switching_inductor", p.ref in sw_inductors),
        ("power_inductor", henry is not None
         and _POWER_INDUCTOR_H <= henry < _NO_INDUCTOR_H),
        ("inductor_value_unknown", henry is not None and henry >= _NO_INDUCTOR_H),
        ("crystal_khz" if slow else "crystal", _is_crystal(p)),
        ("other_antenna", _ANTENNA_REF.match(p.ref) or _ANTENNA_LIB.search(p.lib)),
        ("battery", re.match(r"^BT\d", p.ref)),
        (metal, metal),
        (None, p.lib.startswith("TestPoint")),
        ("hs_connector", connector and _HS_CONNECTOR.search(p.text)),
        ("connector", connector),
        ("rf_module", p.lib.startswith("RF_Module")),
    )
    return next((group for group, hit in tests if hit), None)


def _scan_parts(scan: _Scan, parts: list[_Part], antenna_ref: str, own: set,
                sw_inductors: set) -> None:
    region = _grown(scan.region["box"], -_TOUCH_MM)
    for p in parts:
        if p.ref == antenna_ref:
            continue
        # Its matching parts, and a coax connector on its feed, belong at the
        # antenna; the radio itself does not belong inside the clearance.
        chain = bool(p.nets & own) and not re.match(r"^U\d", p.ref)
        got = None if chain and p.ref not in sw_inductors else _classify(p, sw_inductors)
        if got == "rf_module" and p.nets & own:
            got = None                      # the radio this antenna belongs to
        if got:
            limit, why = _PART_RULES[got]
            scan.part(got.removesuffix("_khz"), p, limit, why, soft=got in _SOFT)
            continue
        height = heuristic_height_mm(p.lib)[0]
        if height is not None and height >= scan.limits["tall_height_mm"]:
            scan.part("tall_part", p, "tall_part_mm",
                      f"about {height:g} mm high (typical for its package): its metal "
                      "stands beside the antenna")
        elif not chain and _box_gap(p.box, region) == 0 and p.box[0] < p.box[2]:
            scan.part("part_in_clearance", p, "_in_region",
                      f"its body is inside the antenna's clearance ({scan.region['source']})",
                      soft=True)


def _scan_nets(scan: _Scan, graph: NetGraph, copper: list[_Copper], own: set,
               sw_nets: set, crystal_nets: set) -> None:
    by_net: dict[str, list] = {}
    for c in copper:
        by_net.setdefault(c.net, []).append(c)
    for name in sorted(sw_nets - own):
        scan.net("switch_node_copper", name, by_net.get(name, []), "switcher_mm",
                 f"{name} is a switch node: every edge radiates from its copper")
    for name, tags in sorted(graph.net_tags.items()):
        if (name in own or name in sw_nets or tags.kind in ("ground", "power")
                or name.startswith(_UNCONNECTED)):
            continue
        cls = tags.signal_class
        if cls == "clock" or name in crystal_nets:
            scan.net("clock_net", name, by_net.get(name, []), "clock_mm",
                     f"{name} carries a clock whose harmonics reach the antenna's band")
        elif cls == "usb_data" and _USB_NET.search(name.rsplit("/", 1)[-1]):
            scan.net("usb_data_net", name, by_net.get(name, []), "clock_mm",
                     f"{name} is USB data: broadband noise beside the antenna")


def _limits(user: Any, f0_hz: float | None) -> tuple[dict, dict]:
    """``({name: mm}, {name: {mm, source}})``; ``ValueError`` on a bad input."""
    if user is not None and not isinstance(user, dict):
        msg = f"limits must be an object of name: mm, got {type(user).__name__}"
        raise ValueError(msg)
    unknown = sorted(set(user or {}) - set(DEFAULT_LIMITS_MM))
    if unknown:
        msg = f"unknown limits key(s) {unknown}; known: {list(DEFAULT_LIMITS_MM)}"
        raise ValueError(msg)
    values = {name: mm for name, (mm, _) in DEFAULT_LIMITS_MM.items()}
    if f0_hz and f0_hz >= _LAMBDA_F_MIN_HZ:
        values.update({k: frac * _C_MM_HZ / f0_hz for k, frac in _LAMBDA_FRAC.items()})
    given = {k: v for k, v in (user or {}).items() if v is not None}
    for name, mm in given.items():
        if (isinstance(mm, bool) or not isinstance(mm, (int, float))
                or not math.isfinite(mm) or mm <= 0):
            msg = f"limits[{name!r}] must be a positive number of mm, got {mm!r}"
            raise ValueError(msg)
        values[name] = float(mm)
    table = {name: {"mm": round(mm, 2),
                    "source": "caller" if name in given else DEFAULT_LIMITS_MM[name][1]}
             for name, mm in values.items()}
    return values, table


def _own_nets(pcb: dict, part: _Part, graph: NetGraph) -> tuple[set, set]:
    """``(the antenna's signal nets through its matching parts, ground nets)``."""
    ground = {n for n, t in graph.net_tags.items() if t.kind == "ground"}
    # A supply ends the chain as ground does: through a bias-tee inductor an
    # active antenna's feed reaches VCC, and all its copper would be excused.
    rails = ground | {n for n, t in graph.net_tags.items() if t.kind == "power"}
    signals = sorted(n for n in part.nets - ground if not n.startswith(_UNCONNECTED))
    if len(signals) > _MAX_ANTENNA_NETS:
        msg = (f"{part.ref} ({part.lib}) has {len(signals)} signal nets: a module or an IC, "
               f"not an antenna. A module's own antenna is not a footprint of its own, and "
               f"nothing here says where in the module it sits: follow the keep-out in the "
               f"module's datasheet")
        raise ValueError(msg)
    own: set = set()
    for net in signals:
        own.update(_feed_chain(pcb, net, part.ref, tuple(rails))["nets"])
    return own, ground


def check_antenna_proximity(
    pcb_path: str,
    antenna_ref: str,
    limits: dict | None = None,
    mpn: str | None = None,
    f0_hz: float | None = None,
) -> dict:
    """What on this board is too close to the antenna, how far, and why; ranked.

    Reads the ``.kicad_pcb`` only: no solver, about 1 s. ``antenna_ref`` is the
    antenna footprint (``AE1``). Looks for other nets' copper inside the
    antenna's clearance, switching inductors and switch-node copper, crystals,
    clock and USB data copper, USB / HDMI / other connectors, batteries,
    shields, screws, buzzers, tall parts and other antennas.

    The clearance is the vendor's: the catalog rectangle of a chip antenna
    (``mpn``, or the footprint's Value when the catalog knows it), else the
    footprint's own outline, else the keep-out drawn on the board. Every OTHER
    distance limit is a rule of thumb and is labelled so in ``limits``; pass
    ``limits={"switcher_mm": 8}`` to replace any (keys: copper_mm, switcher_mm,
    clock_mm, hs_connector_mm, connector_mm, metal_mm, tall_part_mm,
    tall_height_mm, other_antenna_mm). ``f0_hz`` scales the metal and
    other-antenna limits with the wavelength; the catalog band supplies it for
    a known chip.

    Distances are edge to edge in plan, so a part behind the antenna on the
    other side reads 0. ``high``: in the clearance, or under half the limit;
    ``medium``: under the limit; ``low``: worth a look. ``nearest`` gives the
    closest item of each kind even when it is far enough.

    Returns ``{ok, verdict: "clear" | "review" | "too_close", findings:
    [{severity, kind, item, distance_mm, limit_mm, limit, at_mm, why, ...}],
    counts, nearest, checked, clearance, limits, not_covered, warnings}`` or
    ``{ok: False, error}`` (a module or IC given as the antenna is refused). It
    does not predict detuning in MHz or lost sensitivity in dB, and cannot see
    the enclosure, cables or anything not placed on the board.
    """
    try:
        return _check(pcb_path, antenna_ref, limits, mpn, f0_hz)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def _load(pcb_path: Path) -> tuple[list, dict]:
    """The board, twice: as S-expressions and parsed; ``ValueError`` when it is none."""
    if not pcb_path.is_file():
        msg = f"{pcb_path} does not exist or is not a file"
        raise ValueError(msg)
    try:
        doc = sexpr.load(pcb_path)
        if sexpr.tag_of(doc) == "kicad_pcb":
            return doc, _parse_pcb(pcb_path)
        why = "its root is not (kicad_pcb ...)"
    except Exception as exc:        # the parser raises its own types and asserts
        why = f"{type(exc).__name__} {exc}".strip()
    msg = f"{pcb_path} could not be read as a .kicad_pcb: {why}"
    raise ValueError(msg)


def _frequency(entry, f0_hz: float | None, warnings: list) -> float | None:
    """The frequency the wavelength limits use, and what is odd about it."""
    if entry is not None and f0_hz is None:
        band = entry.bands[0]
        f0_hz = 1e6 * (band.center_mhz or (band.f_low_mhz + band.f_high_mhz) / 2.0)
    elif entry is not None and not any(b.contains(f0_hz / 1e6) for b in entry.bands):
        bands = [f"{b.f_low_mhz:g}-{b.f_high_mhz:g} MHz" for b in entry.bands]
        warnings.append(f"f0_hz {f0_hz / 1e6:g} MHz is outside the bands of {entry.mpn}: {bands}")
    if f0_hz is None:
        warnings.append("frequency unknown: the metal and other-antenna limits are the "
                        "2.45 GHz ones. Pass f0_hz")
    elif f0_hz < _LAMBDA_F_MIN_HZ:
        warnings.append(f"at {f0_hz / 1e6:g} MHz the reach of a coil follows its own size, not "
                        "the wavelength: the metal and other-antenna limits are the fixed ones")
    return f0_hz


def _check(pcb_path, antenna_ref: str, limits, mpn, f0_hz) -> dict:
    if not isinstance(pcb_path, (str, Path)) or not pcb_path:
        msg = f"pcb_path must be the path of a .kicad_pcb, got {pcb_path!r}"
        raise ValueError(msg)
    pcb_path = Path(pcb_path)
    if f0_hz is not None and (isinstance(f0_hz, bool) or not isinstance(f0_hz, (int, float))
                              or not 1e6 <= f0_hz <= 1e11):
        msg = f"f0_hz must be a frequency in Hz (1e6 to 1e11), got {f0_hz!r}"
        raise ValueError(msg)
    _limits(limits, f0_hz)          # refuse a bad limit before reading the board
    doc, pcb = _load(pcb_path)
    parts = _parts(doc, pcb)
    me = next((p for p in parts if p.ref == antenna_ref), None)
    if me is None:
        msg = f"no footprint {antenna_ref!r} on this board"
        raise ValueError(msg)
    geo = _antenna_geometry(doc, pcb, antenna_ref)
    if geo["radiator"] is None:
        msg = f"footprint {antenna_ref!r} has no copper: there is nothing to measure from"
        raise ValueError(msg)
    warnings: list[str] = []
    entry = _catalog_entry(me, mpn)
    if (entry is None and geo["hint"] is None
            and not (_ANTENNA_REF.match(me.ref) or _ANTENNA_LIB.search(me.lib))):
        warnings.append(f"nothing on the board marks {me.ref} ({me.lib}) as an antenna: check "
                        "antenna_ref")
    f0_hz = _frequency(entry, f0_hz, warnings)
    values, table = _limits(limits, f0_hz)
    graph = _graph(doc, parts)
    own, ground = _own_nets(pcb, me, graph)
    if not own:
        warnings.append(f"no pad of {antenna_ref} carries a signal net: the antenna is not "
                        "connected, and its feed cannot be told from other copper")
    region = _region(pcb_path, me, entry, geo, pcb, (limits or {}).get("copper_mm"), warnings)
    copper = _copper_items(pcb, antenna_ref, pcb["graphic_polys"])
    scan = _Scan(geo["radiator"], region, {**values, "_in_region": math.inf})
    # A printed antenna's ground is half of it: with no outline to say where that
    # ground must stop, its nearness is not a finding.
    skip = own | (ground & me.nets if region.get("round") else set())
    _scan_clearance(scan, _less_ground_strap(copper, ground & me.nets, region, warnings,
                                             antenna_ref), skip, pcb["keepouts"])
    sw_nets, sw_inductors = _switchers(graph)
    _scan_parts(scan, parts, antenna_ref, own, sw_inductors)
    _scan_nets(scan, graph, copper, own, sw_nets,
               {n for p in parts if _is_crystal(p) for n in p.nets})
    return _report(scan, antenna_ref, entry, f0_hz, table, own, warnings)


def _report(scan: _Scan, antenna_ref: str, entry, f0_hz, table: dict, own: set,
            warnings: list) -> dict:
    for f in scan.findings:
        if f["limit"] == "_in_region":
            f.update(limit="clearance", limit_mm=None)
    scan.findings.sort(key=lambda f: (
        _SEVERITY.index(f["severity"]), f["limit"] != "clearance",
        f["distance_mm"] / (f["limit_mm"] or 1.0), f["kind"], f["item"]))
    counts = {s: sum(1 for f in scan.findings if f["severity"] == s) for s in _SEVERITY}
    return {
        "ok": True, "antenna_ref": antenna_ref,
        "verdict": ("too_close" if counts["high"] else
                    "review" if scan.findings else "clear"),
        "findings": scan.findings, "counts": counts,
        "nearest": scan.nearest, "checked": scan.counts,
        "antenna": {"mpn": entry.mpn if entry else None, "f0_hz": f0_hz,
                    "copper_bbox": [round(v, 3) for v in scan.radiator],
                    "feed_nets": sorted(own)},
        "clearance": {"rect_mm": [round(v, 3) for v in scan.region["box"]],
                      "source": scan.region["source"]},
        "limits": table,
        "not_covered": [
            "the enclosure, cables, display and hand: nothing off the board is seen",
            "board thickness: distances are in plan, parts on both sides count",
            "how far each item detunes or desenses the antenna: a distance is not dB",
            ("parts named in no way the board file shows (a converter without pin names, "
             "an SW-named net or an inductor value is not recognised)"),
            "high-speed nets other than USB and clocks (HDMI, Ethernet, memory, display)"],
        "warnings": warnings}
