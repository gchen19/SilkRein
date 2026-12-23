"""The pure helpers behind :func:`~.export.export_to_csxcad` (SR-1671, moved verbatim).

Netclass clearances, trace corners, via radii, region clipping, pour geometry and
staleness, crop-edge stitch sites, via anti-pads, the z-stack and the loss-tangent
resolution — every function ``export_to_csxcad`` composes and nothing that touches a
CSXCAD structure. ``export.py`` re-exports each name, so ``export._crop_stitch_points``
still resolves; a test that REBINDS one must patch every binding (``tests/util/rebind``).
"""
from __future__ import annotations

import bisect
import math
import re
from dataclasses import replace
from pathlib import Path
from typing import Optional

from silkrein.analysis.analysis.pdn import detect_stale_fills
from silkrein.core.analysis.pdn_parse import copper_layers_on, pad_rect_of

# Default via barrel radius (mm) — only for boards that omit size AND drill.
_DEFAULT_VIA_RADIUS_MM = 0.15
# Via barrel plating thickness (mm) — barrel outer radius = drill/2 + plating.
# Matches analysis.pdn.DEFAULT_VIA_PLATING_UM (25 µm, IPC Class 2).
_VIA_PLATING_MM = 0.025
# Drawing priorities of a through-hole pad (#659, .tht_pads): over the pours (10) and a
# keepout's cut (15), its clearance under every other carve (20), its metal over them and
# under tracks, SMD pads and vias (30), which so keep their cells inside it.
PRIO_THT_CARVE = 18
PRIO_THT_LAND = 28
PRIO_THT_BARREL = 29
# Anti-pad clearance fallback (mm) when a pour carries no (connect_pads
# (clearance …)) AND the project file yields no netclass clearance —
# KiCad's zone-clearance UI default.
_DEFAULT_ANTIPAD_CLEARANCE_MM = 0.5


def _netclass_clearance_mm(pcb_path) -> Optional[float]:
    """The Default netclass copper clearance (mm) from the board's sibling
    ``.kicad_pro``, or ``None`` when there is no project file / no parseable
    value.

    Issue SR-288 suspect 4: when a pour omits ``connect_pads (clearance …)``,
    KiCad's filler falls back to the *netclass* clearance — carving at the
    0.5 mm UI default instead over-widens the modeled coplanar gap (solar's
    Default class is 0.1 mm, 5×). Per-net class assignments aren't threaded
    (v1: the Default class covers the fixture boards); the measured solar
    gate net is unaffected either way — its zones all carry an explicit
    clearance, and the modeled 0.16 mm gap matches the filled polygon's
    0.1605 mm ground truth.
    """
    import json

    pro = Path(pcb_path).with_suffix(".kicad_pro")
    try:
        classes = (json.loads(pro.read_text())
                   .get("net_settings", {}).get("classes", []))
    except (OSError, ValueError):
        return None
    for c in classes:
        if c.get("name") == "Default" and isinstance(
                c.get("clearance"), (int, float)) and c["clearance"] > 0:
            return float(c["clearance"])
    return None


def _net_class_clearances(pcb_path) -> tuple[dict, dict, list]:
    """Per-net netclass support for the carve fallback (SR-288 residue, folded
    per the 2026-07-18 kickoff lane D): ``(clearances, assignments,
    patterns)`` from the sibling ``.kicad_pro`` —

    * ``clearances``: class name → copper clearance (mm), positive only;
    * ``assignments``: net name → class name (KiCad 8's
      ``netclass_assignments``; values may be strings or one-element lists);
    * ``patterns``: ``(wildcard, class name)`` rows from KiCad's
      ``netclass_patterns`` (fnmatch-style), in file order.

    Measured moot on solar (its zones all carry explicit clearances and its
    project has no assignments) — real on boards that use classes: a pour
    that omits its own clearance is filled at the *track's* class clearance,
    and carving an RF-class 0.3 mm gap at the Default 0.1 mm would model a
    3× too-tight coplanar gap. Empty structures when there is no project
    file / nothing parseable.
    """
    import json

    pro = Path(pcb_path).with_suffix(".kicad_pro")
    try:
        ns = json.loads(pro.read_text()).get("net_settings", {})
    except (OSError, ValueError):
        return {}, {}, []
    clearances = {
        c["name"]: float(c["clearance"]) for c in ns.get("classes", [])
        if isinstance(c, dict) and isinstance(c.get("name"), str)
        and isinstance(c.get("clearance"), (int, float))
        and c["clearance"] > 0}
    assignments: dict = {}
    raw = ns.get("netclass_assignments")
    if isinstance(raw, dict):
        for net, cls in raw.items():
            if isinstance(cls, list):
                cls = cls[0] if cls else None
            if isinstance(cls, str):
                assignments[net] = cls
    patterns = [(p["pattern"], p["netclass"])
                for p in ns.get("netclass_patterns", [])
                if isinstance(p, dict) and isinstance(p.get("pattern"), str)
                and isinstance(p.get("netclass"), str)]
    return clearances, assignments, patterns


# Fallback dielectric when the board carries no stackup.
_FALLBACK_EPS_R = 4.5          # SR-2554: the emitter default stack, not 4.4
_FALLBACK_DIELECTRIC_MM = 1.53  # (unreachable via the accessor; kept consistent)
_FALLBACK_COPPER_MM = 0.035
# Vacuum permittivity (F/m) — for the lossy-dielectric kappa, no openEMS import.
_EPS0 = 8.854187817620389e-12


def _sanitize(net: str) -> str:
    s = re.sub(r"[^0-9A-Za-z]+", "_", net).strip("_")
    return s or "net"


def _trace_corners(x0, y0, x1, y1, width_mm):
    """The 4 corners of a track segment's rectangle (perpendicular offset)."""
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    if length <= 0:
        return None
    px, py = -dy / length, dx / length   # unit perpendicular
    hw = width_mm / 2.0
    xs = [x0 + hw * px, x1 + hw * px, x1 - hw * px, x0 - hw * px]
    ys = [y0 + hw * py, y1 + hw * py, y1 - hw * py, y0 - hw * py]
    return xs, ys


#: Two copper edges closer than this are one edge, mm: a tenth of KiCad's 1 nm
#: grid, a million times the float noise it is there to absorb.
_SAME_EDGE_TOL_MM = 1e-7


def _snap_to_edges(values, edges: set, tol: float = _SAME_EDGE_TOL_MM) -> list:
    """``values`` with each one that lies within ``tol`` of a coordinate
    already in ``edges`` replaced by that coordinate (the nearest; the lower on
    a tie).

    A graphic's edge is a decimal in the file; the same edge of the track it
    continues is ``y0 + width / 2`` in floating point, which can land one ulp
    off (SR-3315). The mesher keeps ONE line for the two, and the engine takes a
    mesh edge lying on a polygon's boundary as metal only where the two are
    equal — so one of the two primitives loses a whole row of PEC edges along
    that side. Drawing the later primitive ON the earlier one's edge removes
    the tie-break. ``edges`` is a :class:`_SharedEdges` (its ``ordered``, no
    sort) or any iterable of coordinates."""
    if not edges:
        return list(values)
    ordered = edges.ordered if isinstance(edges, _SharedEdges) else sorted(edges)
    out = []
    for v in values:
        k = bisect.bisect_left(ordered, v)
        near = [ordered[j] for j in (k - 1, k) if 0 <= j < len(ordered)]
        best = min(near, key=lambda e: abs(e - v))
        out.append(best if abs(best - v) <= tol else v)
    return out


class _SharedEdges:
    """One axis of the coordinates the exporter has drawn so far, kept sorted
    (SR-3335): what every later primitive's coordinates are snapped to.

    It reads like the ``set`` it replaces (``update``, ``in``, ``len``,
    iteration in ascending order), and those are the edges the mesher gets a
    line for. ``note`` adds coordinates that are drawn but get NO line (a pour
    fill's vertices, SR-712): later primitives still land on them, the mesher
    never sees them. ``ordered`` is both together."""

    def __init__(self, values=()):
        self._forced: list = []
        self.ordered: list = []
        self.update(values)

    @staticmethod
    def _insert(into: list, value) -> None:
        k = bisect.bisect_left(into, value)
        if k == len(into) or into[k] != value:
            into.insert(k, value)

    def add(self, value) -> None:
        self._insert(self._forced, value)
        self._insert(self.ordered, value)

    def update(self, values) -> None:
        for v in values:
            self.add(v)

    def note(self, values) -> None:
        """Snap targets that are not mesh lines. One merge for the lot: a
        board's fills carry 10^5 vertices."""
        self.ordered = sorted({*self.ordered, *values})

    def __iter__(self):
        return iter(self._forced)

    def __len__(self) -> int:
        return len(self._forced)

    def __bool__(self) -> bool:
        return bool(self.ordered)

    def __contains__(self, value) -> bool:
        k = bisect.bisect_left(self._forced, value)
        return k < len(self._forced) and self._forced[k] == value


def _on_or_inside(x, y, xs, ys, eps=1e-6) -> bool:
    """Point-in-polygon (even-odd) that counts the boundary as inside."""
    n = len(xs)
    inside = False
    for i in range(n):
        ax, ay, bx, by = xs[i], ys[i], xs[(i + 1) % n], ys[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = ((x - ax) * dx + (y - ay) * dy) / seg2 if seg2 > 0 else 0.0
        t = min(1.0, max(0.0, t))
        if math.hypot(ax + t * dx - x, ay + t * dy - y) <= eps:
            return True
        if (ay > y) != (by > y) and x < ax + (y - ay) * dx / dy:
            inside = not inside
    return inside


def _edge_enters(ax, ay, bx, by, x0, y0, x1, y1) -> bool:
    """Does segment a→b pass through the OPEN rectangle (x0, y0)–(x1, y1)?
    Liang–Barsky clip; touching the rectangle's boundary does not count."""
    t0, t1 = 0.0, 1.0
    dx, dy = bx - ax, by - ay
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q <= 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 >= t1:
            return False
    return True


def _rect_inside_polygon(x0, y0, x1, y1, xs, ys, eps=1e-6) -> bool:
    """True when the axis-aligned rectangle lies wholly inside (or on) the
    simple polygon ``xs, ys`` (SR-2624): every corner on or inside it, and no
    polygon edge reaching into the rectangle's interior (a notch between
    corners)."""
    if len(xs) < 3:
        return False
    if not all(_on_or_inside(px, py, xs, ys, eps)
               for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))):
        return False
    a, b, c, d = x0 + eps, y0 + eps, x1 - eps, y1 - eps
    if a >= c or b >= d:
        return True
    n = len(xs)
    return not any(_edge_enters(xs[i], ys[i], xs[(i + 1) % n], ys[(i + 1) % n], a, b, c, d)
                   for i in range(n))


def _covering_copper(pcb: dict, layer: str, net_id) -> list:
    """Copper polygons on ``layer`` that a pad (or, SR-3029, a via's annular pad)
    of ``net_id`` may hide inside without changing the model (SR-2624): the net's own tracks,
    and copper graphics (netless by the file format, drawn as filled copper all
    the same). Pours are left out on purpose: a pad in a pour carries its own
    clearance carve and thermal logic."""
    out = []
    for t in pcb.get("tracks", []):
        if t.layer == layer and t.net_id == net_id and t.width_mm > 0:
            c = _trace_corners(t.start[0], t.start[1], t.end[0], t.end[1], t.width_mm)
            if c is not None:
                out.append(c)
    for gp in pcb.get("graphic_polys", []):
        if layer not in gp.layers or len(gp.outline) < 2:
            continue
        if gp.width_mm > 0 and len(gp.outline) == 2:
            (sx, sy), (ex, ey) = gp.outline
            c = _trace_corners(sx, sy, ex, ey, gp.width_mm)
            if c is not None:
                out.append(c)
        elif len(gp.outline) >= 3:
            out.append(([p[0] for p in gp.outline], [p[1] for p in gp.outline]))
    return out


def _disc_inside_polygon(cx, cy, r, xs, ys, eps=1e-6) -> bool:
    """True when the disc lies wholly inside (or tangent to) the simple
    polygon ``xs, ys`` (SR-3029): its centre is inside and no polygon edge comes
    closer to it than ``r``."""
    if len(xs) < 3 or not _on_or_inside(cx, cy, xs, ys, eps):
        return False
    n = len(xs)
    for i in range(n):
        ax, ay, bx, by = xs[i], ys[i], xs[(i + 1) % n], ys[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = ((cx - ax) * dx + (cy - ay) * dy) / seg2 if seg2 > 0 else 0.0
        t = min(1.0, max(0.0, t))
        if math.hypot(ax + t * dx - cx, ay + t * dy - cy) < r - eps:
            return False
    return True


def is_multilayer_pad(pad, modelled) -> bool:
    """Is this a pad for :mod:`.tht_pads` (#659)? The SMD stage draws a pad that names
    one modelled copper layer and no other; this is the rest."""
    cu = [ly for ly in pad.layers if ly.endswith(".Cu")]
    return bool(cu) and ("*.Cu" in cu or len(cu) != 1 or cu[0] not in modelled)


def slot_drill(pad) -> bool:
    return abs(pad.drill_mm[0] - pad.drill_mm[1]) > 1e-6


def pad_on_layer(pad, layer: str):
    """The pad as it is on ``layer``: itself, or what its stack has there (#659)."""
    stack = dict(getattr(pad, "stack", ()))
    own = stack.get(layer) or (stack.get("Inner") if layer.startswith("In") else None)
    return replace(pad, **{"copper": None, "chamfer": (0.0, ()), "corner_ratio": 0.0,
                           "rect_delta_mm": (0.0, 0.0), **own}) if own else pad


def _pad_shapes(pad) -> list:
    """The pad once for every shape it has on some layer."""
    return [pad, *(pad_on_layer(pad, layer) for layer, _ in getattr(pad, "stack", ()))]


def multilayer_pad_is_turned(pad) -> bool:
    """Is it off the quarter turns in a way that shows on some layer? A disc and a custom
    pad's polygons are drawn at any angle; a rectangle and a slot are not."""
    def round_(p) -> bool:
        return p.copper is not None or p.shape == "circle" or (
            p.shape == "oval" and abs(p.size_mm[0] - p.size_mm[1]) < 1e-6)
    off = (pad.rot_deg or 0.0) % 90.0
    return min(off, 90.0 - off) > 1e-6 and (
        slot_drill(pad) or not all(map(round_, _pad_shapes(pad))))


def _via_radius_mm(via) -> float:
    """Outer copper radius (mm) of a via — the **annular pad** radius.

    Prefers the pad radius (``size_mm / 2`` — the via's widest copper extent),
    falls back to the **drill** radius (``drill_mm / 2``), and finally to
    ``_DEFAULT_VIA_RADIUS_MM`` when the board carries neither (older parse /
    bare boards). This is the pad-disk radius and the anti-pad's inner
    reference; the barrel between layers is thinner — see
    :func:`_via_barrel_radius_mm`.
    """
    if getattr(via, "size_mm", 0.0) and via.size_mm > 0:
        return via.size_mm / 2.0
    if getattr(via, "drill_mm", 0.0) and via.drill_mm > 0:
        return via.drill_mm / 2.0
    return _DEFAULT_VIA_RADIUS_MM


def _via_barrel_radius_mm(via) -> float:
    """Plated-barrel outer radius (mm) — what the field sees between layers.

    The real barrel is a plated hole: outer radius = ``drill/2`` + plating
    (~25 µm). At PEC the outer surface is what matters, so a solid cylinder at
    that radius is the honest model (the hollow interior is invisible to the
    exterior field). Falls back to the pad radius when the drill is unknown,
    then to the default — and never exceeds the pad radius (a barrel wider
    than its pad would be un-manufacturable; clamp keeps a degenerate board
    from inverting the geometry).
    """
    r_pad = _via_radius_mm(via)
    if getattr(via, "drill_mm", 0.0) and via.drill_mm > 0:
        return min(via.drill_mm / 2.0 + _VIA_PLATING_MM, r_pad)
    return r_pad


def _clip_segment_to_rect(x0, y0, x1, y1, rect):
    """Liang–Barsky segment↔rect clip → clipped ``(x0, y0, x1, y1)`` or
    ``None`` when the segment lies entirely outside ``rect`` =
    ``(xmin, ymin, xmax, ymax)``. Degenerate (zero-length) results are
    returned as-is; the caller's ``_trace_corners`` drops them."""
    xmin, ymin, xmax, ymax = rect
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - xmin), (dx, xmax - x0),
                 (-dy, y0 - ymin), (dy, ymax - y0)):
        if p == 0:
            if q < 0:
                return None          # parallel and outside this edge
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return None
            t0 = max(t0, r)
        else:
            if r < t0:
                return None
            t1 = min(t1, r)
    if t0 > t1:
        return None
    return (x0 + t0 * dx, y0 + t0 * dy, x0 + t1 * dx, y0 + t1 * dy)


def _clip_polygon_to_rect(poly: list, rect) -> list:
    """Sutherland–Hodgman polygon↔rect clip (poly = [(x, y), …], mm).

    Returns the clipped vertex list (may be empty). Convex clip window, so
    the result is a single polygon — good enough for pour outlines; a pour
    that crosses the region boundary gets a straight cut edge there."""
    xmin, ymin, xmax, ymax = rect

    def clip_edge(pts, inside, intersect):
        out = []
        n = len(pts)
        for i in range(n):
            cur, nxt = pts[i], pts[(i + 1) % n]
            cin, nin = inside(cur), inside(nxt)
            if cin:
                out.append(cur)
                if not nin:
                    out.append(intersect(cur, nxt))
            elif nin:
                out.append(intersect(cur, nxt))
        return out

    def x_cross(a, b, x):
        t = (x - a[0]) / (b[0] - a[0])
        return (x, a[1] + t * (b[1] - a[1]))

    def y_cross(a, b, y):
        t = (y - a[1]) / (b[1] - a[1])
        return (a[0] + t * (b[0] - a[0]), y)

    pts = list(poly)
    for inside, intersect in (
        (lambda p: p[0] >= xmin, lambda a, b: x_cross(a, b, xmin)),
        (lambda p: p[0] <= xmax, lambda a, b: x_cross(a, b, xmax)),
        (lambda p: p[1] >= ymin, lambda a, b: y_cross(a, b, ymin)),
        (lambda p: p[1] <= ymax, lambda a, b: y_cross(a, b, ymax)),
    ):
        if not pts:
            return []
        pts = clip_edge(pts, inside, intersect)
    return pts


_POUR_GEOMETRY_MODES = ("auto", "fill", "outline")

# (resolved path, mtime_ns, size) → detect_stale_fills rows. The check is a
# point-in-polygon sweep of every track/pad against every fill (~3 s on
# solar_charger's 35 981 fill vertices) and the region planner re-exports the
# same file once per ladder rung, so it is memoised on the file's identity —
# never on the parsed dict, which a crop rewrites.
_STALE_CACHE: dict[tuple, list] = {}


def _stale_fills_cached(pcb: dict, pcb_path) -> list:
    try:
        st = Path(pcb_path).stat()
        key = (str(Path(pcb_path).resolve()), st.st_mtime_ns, st.st_size)
    except OSError:
        return detect_stale_fills(pcb)
    if key not in _STALE_CACHE:
        if len(_STALE_CACHE) > 32:
            _STALE_CACHE.clear()
        _STALE_CACHE[key] = detect_stale_fills(pcb)
    return _STALE_CACHE[key]


def _resolve_pour_geometry(pcb: dict, requested: str, warnings: list[str],
                           pcb_path=None) -> tuple[bool, dict]:
    """Fill or outline for this board (issue SR-712), and why.

    Returns ``(use_fill, census)``. ``auto`` takes the fill when at least one
    zone carries ``filled_polygon`` geometry and :func:`detect_stale_fills`
    finds nothing — a stale fill (foreign-net copper inside it) is the
    SR-651/SR-662/SR-664 failure class in a new coat, so it drops the whole board
    to the outline path and says so. Zones WITHOUT fills on a board that has
    them fall back to their outline individually (``zone_copper_polygons``
    does that), and the census names them.
    """
    if requested not in _POUR_GEOMETRY_MODES:
        msg = (f"pour_geometry={requested!r}: expected one of "
               f"{_POUR_GEOMETRY_MODES}")
        raise ValueError(msg)
    zones = pcb.get("zones", [])
    with_fills = [z for z in zones if z.fills]
    without = [z for z in zones if not z.fills and len(z.outline) >= 3]
    census: dict = {
        "requested": requested,
        "zones": len(zones),
        "zones_with_fills": len(with_fills),
        "fill_islands": sum(len(p) for z in with_fills
                            for p in z.fills.values()),
        "fill_vertices": sum(len(poly) for z in with_fills
                             for polys in z.fills.values() for poly in polys),
        "stale_fills": [],
        "zones_outline_fallback": [],
    }
    if requested == "outline" or not with_fills:
        if requested == "fill" and not with_fills:
            msg = ("pour_geometry='fill' but no zone on this board carries a "
                   "filled_polygon — refill it in KiCad (kicad-cli pcb "
                   "export / the PCB editor's Fill All Zones) or pass "
                   "pour_geometry='outline' knowingly")
            raise ValueError(msg)
        census["mode"] = "outline"
        census["reason"] = ("requested" if requested == "outline"
                            else "board has no filled_polygon geometry")
        return False, census
    stale = (_stale_fills_cached(pcb, pcb_path) if pcb_path is not None
             else detect_stale_fills(pcb))
    census["stale_fills"] = stale
    if stale and requested != "fill":
        census["mode"] = "outline"
        census["reason"] = "stale fill"
        where = "; ".join(
            f"{r['kind']} of net {r['net_id']} at {r['at']} inside the "
            f"net-{r['zone_net_id']} pour on {r['layer']}" for r in stale[:3])
        warnings.append(
            f"{len(stale)} fill(s) are STALE — copper of another net lies "
            f"inside them ({where}{'; …' if len(stale) > 3 else ''}), so "
            f"the filled_polygon is not the filler's answer for this "
            f"routing (a fill that predates a reroute, or a synthetic one an "
            f"emitter wrote equal to the outline). Pours are drawn from "
            f"their OUTLINE with the clearance reconstruction instead. "
            f"Refill the board (KiCadCli.refill_zones / kicad-cli pcb drc "
            f"--refill-zones --save-board) to export the real copper.")
        return False, census
    if stale:
        warnings.append(
            f"pour_geometry='fill' on a board with {len(stale)} STALE "
            f"fill(s) — the modeled copper is NOT the board's copper.")
    census["mode"] = "fill"
    census["reason"] = "board carries filled_polygon geometry"
    if without:
        census["zones_outline_fallback"] = [
            {"net_id": z.net_id, "layers": list(z.layers)} for z in without]
        warnings.append(
            f"{len(without)} zone(s) carry no filled_polygon on a board that "
            f"otherwise does (nets "
            f"{sorted({z.net_id for z in without})}) — those are drawn from "
            f"their OUTLINE, solid, with no clearance reconstruction; an "
            f"unfilled zone is usually a rule area or a zone KiCad found "
            f"nothing to fill")
    return True, census


def _clip_pcb_to_region(pcb: dict, region, warnings: list[str]) -> dict:
    """Crop parsed-board geometry to ``region = (xmin, ymin, xmax, ymax)`` mm.

    Tracks are Liang–Barsky-clipped (a crossing segment keeps its in-region
    portion), pour outlines are Sutherland–Hodgman-clipped, vias are kept when
    their **centre** is inside (a pad disk may overhang the edge — harmless).
    Copper cut by the crop simply *ends* at the region boundary: with the
    absorbing air box added later, a crop edge behaves as an open (radiating /
    magnetic-wall-ish) termination, NOT as the continuation of the removed
    copper — the same convention as the plane-pair fixtures' open edges. The
    caller owns choosing a region whose boundary conditions make sense.
    Appends a per-kind kept/clipped/dropped census to ``warnings``."""
    x0, y0, x1, y1 = region
    rect = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    tracks_in, n_track_clipped, n_track_dropped = [], 0, 0
    for t in pcb["tracks"]:
        c = _clip_segment_to_rect(t.start[0], t.start[1], t.end[0], t.end[1], rect)
        if c is None:
            n_track_dropped += 1
            continue
        if (c[0], c[1]) != t.start or (c[2], c[3]) != t.end:
            n_track_clipped += 1
            t = replace(t, start=(c[0], c[1]), end=(c[2], c[3]))
        tracks_in.append(t)

    zones_in, n_zone_clipped, n_zone_dropped = [], 0, 0
    for z in pcb["zones"]:
        clipped = _clip_polygon_to_rect(z.outline, rect)
        if len(clipped) < 3:
            n_zone_dropped += 1
            continue
        zone = z
        if len(clipped) != len(z.outline) or clipped != list(z.outline):
            n_zone_clipped += 1
            zone = replace(zone, outline=clipped)
        if zone.fills:
            # Each island clips on its own (SR-712). A layer whose islands all
            # fall outside the crop keeps its key with an empty list — that
            # layer is voided inside the region, which is a real answer and
            # must not fall back to "solid outline".
            fills = {
                ly: [c for c in (_clip_polygon_to_rect(poly, rect)
                                 for poly in polys)
                     if len(c) >= 3 and _polygon_area_mm2(c) > 1e-9]
                for ly, polys in zone.fills.items()}
            if fills != zone.fills:
                zone = replace(zone, fills=fills)
        zones_in.append(zone)

    vias_in = [v for v in pcb["vias"]
               if rect[0] <= v.at[0] <= rect[2] and rect[1] <= v.at[1] <= rect[3]]
    n_via_dropped = len(pcb["vias"]) - len(vias_in)

    # Graphic copper (issue SR-651) clips like a pour — filled polys through
    # Sutherland–Hodgman, stroked segments through Liang–Barsky. Without this
    # the crop would silently draw an antenna's full radiator outside the
    # region it was asked to model.
    graphics_in, n_gfx_clipped, n_gfx_dropped = [], 0, 0
    for g in pcb.get("graphic_polys", []):
        if g.width_mm > 0 and len(g.outline) == 2:
            c = _clip_segment_to_rect(g.outline[0][0], g.outline[0][1],
                                      g.outline[1][0], g.outline[1][1], rect)
            if c is None:
                n_gfx_dropped += 1
                continue
            new_outline = [(c[0], c[1]), (c[2], c[3])]
        else:
            new_outline = _clip_polygon_to_rect(g.outline, rect)
            if len(new_outline) < 3:
                n_gfx_dropped += 1
                continue
        if new_outline != list(g.outline):
            n_gfx_clipped += 1
            graphics_in.append(replace(g, outline=new_outline))
        else:
            graphics_in.append(g)

    warnings.append(
        f"region crop {rect}: tracks {len(tracks_in)} kept "
        f"({n_track_clipped} clipped, {n_track_dropped} dropped), pours "
        f"{len(zones_in)} kept ({n_zone_clipped} clipped, {n_zone_dropped} "
        f"dropped), vias {len(vias_in)} kept ({n_via_dropped} dropped), "
        f"graphic copper {len(graphics_in)} kept ({n_gfx_clipped} clipped, "
        f"{n_gfx_dropped} dropped); crop "
        f"edges terminate open, not as the removed copper")
    out = dict(pcb)
    out["tracks"], out["zones"], out["vias"] = tracks_in, zones_in, vias_in
    out["graphic_polys"] = graphics_in
    return out


def _polygon_area_mm2(poly: list) -> float:
    """Unsigned shoelace area. Sutherland–Hodgman on a CONCAVE ring (every
    fractured fill is one) can emit zero-area slivers along the clip edge
    where the ring's void passes through the rectangle; those are not
    copper and must not be drawn (SR-712)."""
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return abs(s) / 2.0


def _point_in_polygon(x: float, y: float, poly: list) -> bool:
    """Even-odd rule point-in-polygon (poly = [(x, y), …], mm)."""
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            x_cross = x0 + (y - y0) / (y1 - y0) * (x1 - x0)
            if x < x_cross:
                inside = not inside
    return inside


def _dist_point_seg(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _pad_within(pad, px: float, py: float, reach_mm: float) -> bool:
    """Is ``(px, py)`` within ``reach_mm`` of ``pad``? A ``custom`` pad by its
    copper, anchor and primitives (#310); any other by the disc of its larger
    side round its shape, which a drill offset puts beside its hole (#659). A pad
    stack by its shape on every layer."""
    def near(p) -> bool:
        if p.copper is not None:
            return p.copper.distance(px, py) <= reach_mm
        rect = pad_rect_of(p)
        return math.hypot(px - rect.cx, py - rect.cy) <= max(rect.w, rect.h) / 2.0 + reach_mm
    return any(map(near, _pad_shapes(pad)))


def _crop_stitch_points(
    pcb: dict,
    region: tuple,
    stitch_nets: list[str],
    layer_z: dict,
    *,
    pitch_mm: float = 2.5,
    inset_mm: float = 0.3,
    r_mm: float = _DEFAULT_VIA_RADIUS_MM,
    guard_mm: float = 0.1,
) -> list[dict]:
    """Model-only stitch-via sites along a crop's perimeter (issue SR-288).

    A region crop severs a net's out-of-crop interconnection: measured on
    solar_charger, the B.Cu GND coplanar pour kept exactly ONE stitching via
    to the In2 reference plane inside an 11×7 mm crop (the board's 100+ GND
    stitches all lie outside, and even a 6 mm margin keeps only 2) — the
    return path closes only capacitively and a routed net's S21 measures as
    a series capacitor (−24 dB at 50 MHz). In reality the cut pour continues
    into a massively stitched plane system; a λ/10-pitch ring of stitching
    is an electric wall (the SR-269 via-fence validation, applied here at the
    crop boundary), so drawing synthetic same-net vias along the perimeter
    represents the removed continuation.

    ``pcb`` is the **clipped** parse. Sites are sampled per region edge at
    ``pitch_mm`` (default 2.5 mm ≈ λg/10 at 5 GHz on FR4 — tighten for
    higher f_max), inset ``inset_mm`` into the crop. At each site, for each
    net in ``stitch_nets``, every *adjacent* copper-layer pair whose pours
    both contain the site gets a candidate barrel — skipped when any
    foreign-net copper intersects the barrel's z-span at that spot (foreign
    pour containing the site, or a foreign track/pad within
    ``r_mm + width/2 + guard_mm``; point-sampled like the carve — the same
    v1 honesty bound). Returns ``[{at, net, layer_lo, layer_hi, z_lo,
    z_hi}]``; the exporter draws one cylinder per entry.
    """
    x0, y0, x1, y1 = region
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    name_to_id = {n: i for i, n in pcb["net_names"].items()}
    zones = pcb["zones"]
    tracks = pcb["tracks"]
    pads = pcb.get("all_pads") or pcb["pads"].values()      # a repeated number too (#659)

    def _edge_samples():
        pts: set = set()
        nx = max(1, int(math.ceil((x1 - x0 - 2 * inset_mm) / pitch_mm)))
        ny = max(1, int(math.ceil((y1 - y0 - 2 * inset_mm) / pitch_mm)))
        for i in range(nx + 1):
            x = x0 + inset_mm + i * (x1 - x0 - 2 * inset_mm) / nx
            pts.add((round(x, 3), round(y0 + inset_mm, 3)))
            pts.add((round(x, 3), round(y1 - inset_mm, 3)))
        for i in range(ny + 1):
            y = y0 + inset_mm + i * (y1 - y0 - 2 * inset_mm) / ny
            pts.add((round(x0 + inset_mm, 3), round(y, 3)))
            pts.add((round(x1 - inset_mm, 3), round(y, 3)))
        return sorted(pts)

    def _foreign_blocks(px, py, net_id, z_lo, z_hi) -> bool:
        for z in zones:
            if z.net_id == net_id or len(z.outline) < 3:
                continue
            for ly in z.layers:
                zb_zt = layer_z.get(ly)
                if zb_zt and zb_zt[0] < z_hi and zb_zt[1] > z_lo \
                        and _point_in_polygon(px, py, z.outline):
                    return True
        for t in tracks:
            if t.net_id == net_id or t.width_mm <= 0:
                continue
            zb_zt = layer_z.get(t.layer)
            if not (zb_zt and zb_zt[0] < z_hi and zb_zt[1] > z_lo):
                continue
            if _dist_point_seg(px, py, t.start[0], t.start[1],
                               t.end[0], t.end[1]) <= \
                    r_mm + t.width_mm / 2.0 + guard_mm:
                return True
        for pad in pads:
            if pad.net_id == net_id:
                continue
            cu = copper_layers_on(pad.layers, layer_z)
            if not any(layer_z[ly][0] < z_hi and layer_z[ly][1] > z_lo
                       for ly in cu):
                continue
            if _pad_within(pad, px, py, r_mm + guard_mm):
                return True
        return False

    out: list[dict] = []
    for net in stitch_nets:
        net_id = name_to_id.get(net)
        if net_id is None:
            continue
        net_zones = [z for z in zones
                     if z.net_id == net_id and len(z.outline) >= 3]
        for (px, py) in _edge_samples():
            covered = sorted(
                {ly for z in net_zones for ly in z.layers
                 if ly in layer_z and _point_in_polygon(px, py, z.outline)},
                key=lambda ly: layer_z[ly][0])
            for lo, hi in zip(covered, covered[1:]):
                z_lo = layer_z[lo][0]
                z_hi = layer_z[hi][1]
                if _foreign_blocks(px, py, net_id, z_lo, z_hi):
                    continue
                out.append({"at": (px, py), "net": net,
                            "layer_lo": lo, "layer_hi": hi,
                            "z_lo": z_lo, "z_hi": z_hi})
    return out


def _via_antipads(via, zones, layer_z,
                  fallback_clearance_mm: float = _DEFAULT_ANTIPAD_CLEARANCE_MM,
                  ) -> list[dict]:
    """Anti-pad cutouts a via needs through foreign-net pours it pierces.

    For every zone whose net differs from the via's, on every copper layer
    both the pour and the via span, if the via sits inside the pour outline:
    one dielectric cylinder at ``pad_radius + clearance`` over that layer's
    copper z-range. ``clearance`` is the zone's parsed ``clearance_mm``;
    zones that omit it get ``fallback_clearance_mm`` — the Default netclass
    clearance when the project file yields one (issue SR-288, what KiCad's
    filler actually uses), else the 0.5 mm UI default (flagged via
    ``default_clearance`` so the exporter can warn — carving with a fallback
    is more honest than the alternative, which is a dead short to the plane).
    """
    out: list[dict] = []
    r_pad = _via_radius_mm(via)
    via_layers = set(via.layers)
    for z in zones:
        if z.net_id == via.net_id or len(z.outline) < 3:
            continue
        if not _point_in_polygon(via.at[0], via.at[1], z.outline):
            continue
        clearance = getattr(z, "clearance_mm", 0.0)
        default_clearance = not clearance or clearance <= 0
        if default_clearance:
            clearance = fallback_clearance_mm
        for layer in z.layers:
            if layer not in via_layers or layer not in layer_z:
                continue
            z_bot, z_top = layer_z[layer]
            out.append({
                "layer": layer,
                "z_bot": z_bot,
                "z_top": z_top,
                "radius_mm": r_pad + clearance,
                "default_clearance": default_clearance,
            })
    return out


def _build_z_stack(stackup, copper_layers, warnings):
    """Bottom-up z-ranges for copper layers + dielectric gaps from the stackup.

    Returns ``(layer_z, dielectrics, total_h)`` with z in mm, z=0 at the bottom
    copper. Falls back to a single-dielectric two-layer model when the board has
    no stackup block.
    """
    layer_z: dict[str, tuple[float, float]] = {}
    dielectrics: list[tuple[float, float, float]] = []
    if stackup:
        z = 0.0
        for layer in reversed(stackup):     # stackup is top→bottom; build up
            z_bot, z_top = z, z + layer.thickness_mm
            if layer.kind == "copper":
                layer_z[layer.name] = (z_bot, z_top)
            elif layer.kind == "dielectric" and layer.eps_r:
                dielectrics.append((layer.eps_r, z_bot, z_top))
            z = z_top
        return layer_z, dielectrics, z

    # No stackup: assume the first copper layer is the top signal layer and the
    # last is the bottom reference, one default dielectric between.
    warnings.append(
        "no (stackup) block — assuming a 2-layer model with "
        f"{_FALLBACK_DIELECTRIC_MM} mm εr {_FALLBACK_EPS_R} dielectric; pass a "
        "board with a stackup for real geometry"
    )
    t = _FALLBACK_COPPER_MM
    h = _FALLBACK_DIELECTRIC_MM
    bottom = copper_layers[-1] if copper_layers else "B.Cu"
    top = copper_layers[0] if copper_layers else "F.Cu"
    layer_z[bottom] = (0.0, t)
    dielectrics.append((_FALLBACK_EPS_R, t, t + h))
    layer_z[top] = (t + h, t + h + t)
    return layer_z, dielectrics, t + h + t


def _resolve_loss_tangent(loss_tangent, stackup) -> tuple:
    """Resolve ``loss_tangent`` against the board's declared stackup (SR-1182).

    Returns ``(effective, declared)``.

    * ``"stackup"`` — use what the board declares; ``None`` (lossless) when it
      declares nothing. A board with several dielectric layers at different
      tan δ takes the **largest**: the exporter carries one scalar, and of the
      available scalars the lossiest is the one that cannot flatter a verdict.
    * a number — used as given, so an explicit ``0`` is an explicit *lossless*
      and survives a default flip.
    * ``None`` — lossless, the historical default for every non-gate caller.

    ``declared`` is always what the board said, used or not, so a result can
    show that a lossless solve was a choice rather than an absence of data.
    """
    declared = None
    if stackup:
        vals = [sl.loss_tangent for sl in stackup
                if sl.kind == "dielectric" and sl.loss_tangent
                and sl.loss_tangent > 0]
        declared = max(vals) if vals else None
    if isinstance(loss_tangent, str):
        if loss_tangent != "stackup":
            msg = (f"loss_tangent must be a number, None, or 'stackup', "
                   f"got {loss_tangent!r}")
            raise ValueError(msg)
        return declared, declared
    return loss_tangent, declared


def _copper_sheet_planes(layer_z: dict) -> dict[str, float]:
    """The z (mm) each copper layer's zero-thickness sheet sits at, for lossy
    copper (issue SR-1613).

    openEMS's conducting-sheet extension is a surface-impedance model: it
    applies only to a 2-D primitive and carries the physical thickness as a
    material PARAMETER, so a finite-σ layer is drawn at ONE plane of its copper
    slab. Which plane is what keeps the board the same board:

    * an **outer** layer sits on its **dielectric-facing** face (the top
      layer's bottom, the bottom layer's top) — so the substrate between it and
      its reference keeps its full height, and the lumped port, which spans
      exactly that gap (``run._resolve_port``), still lands on copper. The
      first probe put every sheet at ``z_bot``: B.Cu's sheet then sat 35 µm
      below the port's ground end, and re(Z) at the low end of the sweep went
      −0.63 → 28.6 Ω (a series gap, not skin loss);
    * an **inner** layer sits on the face toward the NEARER outer surface —
      the face an outer-layer microstrip over an inner reference plane sees,
      the dominant RF case on a 4+-layer board. A port to or from an inner
      layer lands on these planes too (``run._resolve_port`` reads
      ``ExportedModel.copper_sheet_z_mm``).

    Vias are not sheets: they stay 3-D PEC (see ``_CsxBuilder.via_prop_for``).

    Each plane is the layer face's float EXACTLY — no rounding. openEMS takes
    the CSX in memory (no XML round trip), CSXCAD's ``IsInside`` is an exact
    comparison, and the carves that clear a foreign pour (track/pad clearance,
    via anti-pads, keepouts) span ``[z_bot, z_top]`` of the same layer: a sheet
    even 1e-16 below ``z_bot`` would sit outside every one of them. The mesh
    line is snapped onto this same float after smoothing (``run._prepare_sim``).
    """
    if not layer_z:
        return {}
    z_lo = min(zb for zb, _zt in layer_z.values())
    z_hi = max(zt for _zb, zt in layer_z.values())
    top = max(layer_z, key=lambda ly: layer_z[ly][1])
    bottom = min(layer_z, key=lambda ly: layer_z[ly][0])
    planes: dict[str, float] = {}
    for ly, (zb, zt) in layer_z.items():
        if ly == top and ly != bottom:
            planes[ly] = zb
        elif ly == bottom and ly != top:
            planes[ly] = zt
        elif ly == top:                     # a lone copper layer
            planes[ly] = zb
        else:
            planes[ly] = zt if (z_hi - zt) <= (zb - z_lo) else zb
    return planes
