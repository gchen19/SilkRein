"""SR-1051 / SR-1981 — board-edge clearance for Freerouting, as a keep-out ring.

Nothing in the Specctra DSN KiCad exports tells Freerouting about the board
setup's ``copper_edge_clearance`` (0.5 mm by default). The ``(boundary …)`` it
does carry is an ordinary obstacle of the default clearance class, so
Freerouting keeps copper its own NET clearance (0.15 mm) off the Edge.Cuts
outline and no more: a board comes back "routed" and fails kicad-cli DRC with
``copper_edge_clearance`` on every track or via laid in between (SR-1981: 0.18 mm
measured on an rp2040 board, 8 errors over 3 of 6 agent-placed boards).

Freerouting honours ``(keepout …)`` polygons as walls on every copper layer,
which is the semantics of an edge band. So: read the DSN's own
``(boundary (path pcb 0 x y …))``, and when it is an axis-aligned rectangle
emit bands just inside it, in the dict shape :func:`dsn_si._keepout_blocks`
consumes (``{name, polygon}`` in mm, KiCad y-down). Any other outline gets its
band from :mod:`edge_outline` (#491), one strip along each edge.

Two things SR-1981 measured, and this module now does:

* **The band is ``rule − router clearance`` wide, not ``rule``.** A keep-out
  with no ``(clearance_class …)`` takes the default class, and Freerouting's
  search tree enlarges it by that clearance like any other obstacle (``javap``
  of 2.2.4: ``Structure.insert_keepout`` → ``ShapeSearchTree
  .calculate_tree_shapes(ObstacleArea)`` → ``clearance_compensation_value``).
  A band of the full rule therefore held copper ``rule + clearance`` (0.655 mm)
  off the edge: wider than the board asks, a pad legally at 0.5 mm reads as a
  clearance violation, and the channel it removes is what SR-1082 measured as
  lost nets. ``router_clearance_mm`` (default: the DSN's own structure-level
  ``(rule (clearance …))``) is subtracted, plus :data:`BAND_SAFETY_MM` for
  Freerouting's ~2 µm rounding.
* **A pad already inside the band is left reachable.** An edge-mounted
  connector whose pads sit in the band (castellations, card-edge fingers)
  would be walled in by its own keep-out,
  which Freerouting answers with an unroutable pin. Each such pad opens a
  window in the band, wide enough for the pad and one escape track.

The board's own rule is read by :func:`board_edge_rule_mm`; the orchestrator
applies it by default, so the router is told the rule the board is graded by.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .dsn_si import _UNIT_TO_UM, _detect_unit, _trace_defaults
from .edge_outline import band_areas, outline_ring, pad_polygon

_BOUNDARY = re.compile(
    r"\(boundary\s*\(path\s+pcb\s+[-\d.]+\s+(?P<coords>[-\d.\s]+)\)", re.DOTALL)
_FURTHER_PATH = re.compile(r"\s*\(path\s+pcb\s+[-\d.]+\s+(?P<coords>[-\d.\s]+)\)", re.DOTALL)
#: How KiCad writes a cut-out in the outline. A rule area or an unplated hole names a
#: copper layer where this says ``signal``.
_CUTOUT = re.compile(
    r'\(keepout\s+""\s*\(polygon\s+signal\s+[-\d.]+\s+(?P<coords>[-\d.\s]+)\)', re.DOTALL)

KICAD_DEFAULT_EDGE_CLEARANCE_MM = 0.5

#: Added to the band on top of ``rule − router clearance``. Freerouting rounds
#: copper a couple of µm inside the clearance it was given (the reason
#: ``clearance_margin_um`` exists); on the zero-margin retry nothing else
#: absorbs that, and the edge rule would be missed by 0.002 mm.
BAND_SAFETY_MM = 0.005


def board_edge_rule_mm(pcb: Path | str) -> tuple[float | None, str]:
    """``(clearance_mm, source)`` — the ``copper_edge_clearance`` KiCad DRC will
    grade ``pcb`` against, read off the sibling ``.kicad_pro``.

    ``design_settings.rules.min_copper_edge_clearance`` when the project states
    it, else KiCad's board-setup default (0.5 mm — what DRC applies to a board
    with no project, measured). ``(None, …)`` when the project sets the
    ``copper_edge_clearance`` check to ``ignore`` or the rule to 0: a board that
    does not grade the edge is not walled off it.
    """
    pro = Path(pcb).with_suffix(".kicad_pro")
    try:
        doc = json.loads(pro.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return KICAD_DEFAULT_EDGE_CLEARANCE_MM, "KiCad default (no readable .kicad_pro)"
    ds = ((doc.get("board") or {}).get("design_settings") or {}) if isinstance(doc, dict) else {}
    if str((ds.get("rule_severities") or {}).get("copper_edge_clearance", "")).lower() == "ignore":
        return None, "project sets copper_edge_clearance to ignore"
    val = (ds.get("rules") or {}).get("min_copper_edge_clearance")
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return KICAD_DEFAULT_EDGE_CLEARANCE_MM, "KiCad default (project states no value)"
    if val <= 0:
        return None, "project min_copper_edge_clearance is 0"
    return float(val), "project min_copper_edge_clearance"


def boundary_points_mm(dsn_text: str) -> list[tuple[float, float]]:
    """The DSN boundary path as KiCad-frame mm points (y down). Empty when
    the DSN carries no ``(boundary (path pcb …))``."""
    return next(iter(_outline_paths(dsn_text)), [])


def _outline_paths(dsn_text: str) -> list[list[tuple[float, float]]]:
    """Every path of the DSN's boundary, the largest first: KiCad writes an island in a
    cut-out before the board around it."""
    m = _BOUNDARY.search(dsn_text)
    if not m:
        return []
    scale = _UNIT_TO_UM[_detect_unit(dsn_text)] / 1000.0
    paths, at = [_points_mm(m, scale)], m.end()
    while more := _FURTHER_PATH.match(dsn_text, at):
        paths.append(_points_mm(more, scale))
        at = more.end()

    def size(pts) -> float:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return (max(xs) - min(xs)) * (max(ys) - min(ys)) if pts else 0.0
    return sorted(paths, key=size, reverse=True)


def _points_mm(m: re.Match, scale: float) -> list[tuple[float, float]]:
    raw = m.group("coords").split()
    if len(raw) < 4 or len(raw) % 2:
        return []
    return [(float(raw[i]) * scale, -float(raw[i + 1]) * scale)
            for i in range(0, len(raw), 2)]


def board_rings(dsn_text: str) -> list[list[tuple[float, float]]]:
    """Every edge of the board: the outline first, then any further one and the cut-outs,
    each with the board on its left (:mod:`.edge_outline`). Empty when the outline itself
    encloses nothing or crosses itself; a further one that does is left out."""
    rings = [outline_ring(p) for p in _outline_paths(dsn_text)]
    if not rings or rings[0] is None:
        return []
    scale = _UNIT_TO_UM[_detect_unit(dsn_text)] / 1000.0
    for cut in _CUTOUT.finditer(dsn_text):
        ring = outline_ring(_points_mm(cut, scale))
        rings.append(ring[::-1] if ring else None)
    return [r for r in rings if r]


def _is_axis_aligned_rect(pts: list[tuple[float, float]], tol: float = 1e-3) -> bool:
    if pts and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) != 4:
        return False
    xs = sorted({round(x, 3) for x, _ in pts})
    ys = sorted({round(y, 3) for _, y in pts})
    if len(xs) != 2 or len(ys) != 2:
        return False
    corners = {(x, y) for x in xs for y in ys}
    return all(any(abs(x - cx) <= tol and abs(y - cy) <= tol for cx, cy in corners)
               for x, y in pts)


# --- pads, read off the DSN -------------------------------------------------


def _sexpr(text: str) -> list:
    """Minimal Specctra reader: nested lists of string atoms. Quotes group, and
    are dropped (KiCad's DSN sets ``(string_quote ")``; names never nest them)."""
    root: list = []
    stack = [root]
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "(":
            new: list = []
            stack[-1].append(new)
            stack.append(new)
            i += 1
        elif ch == ")":
            if len(stack) > 1:
                stack.pop()
            i += 1
        elif ch.isspace():
            i += 1
        elif ch == '"' and not (len(stack[-1]) == 1 and stack[-1][0] == "string_quote"):
            j = text.find('"', i + 1)
            j = n if j < 0 else j
            stack[-1].append(text[i + 1:j])
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in "()":
                j += 1
            stack[-1].append(text[i:j])
            i = j
    return root


_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _nums(atoms) -> list[float]:
    """The numeric atoms of a node, in order; names and sub-lists are skipped."""
    return [float(a) for a in atoms if isinstance(a, str) and _NUMBER.fullmatch(a)]


def _padstack_extent(node: list) -> list[tuple[float, float, float]]:
    """A padstack's copper as ``(x, y, radius)`` discs in DSN units, whose
    union's bounding box is the pad's: polygon/path vertices carry half the
    aperture width, a circle is itself, a rect is its four corners."""
    pts: list[tuple[float, float, float]] = []
    for sh in node:
        if not (isinstance(sh, list) and sh and sh[0] == "shape"):
            continue
        for g in sh[1:]:
            if not (isinstance(g, list) and len(g) > 2):
                continue
            kind, v = g[0], _nums(g[2:])
            if kind == "circle" and v:
                ox, oy = (v[1], v[2]) if len(v) >= 3 else (0.0, 0.0)
                pts.append((ox, oy, v[0] / 2.0))
            elif kind in ("polygon", "path") and len(v) >= 3:
                pts.extend((v[k], v[k + 1], v[0] / 2.0) for k in range(1, len(v) - 1, 2))
            elif kind == "rect" and len(v) >= 4:
                pts.extend((x, y, 0.0) for x in (v[0], v[2]) for y in (v[1], v[3]))
    return pts


def pad_boxes_mm(dsn_text: str) -> list[tuple[str, float, float, float, float]]:
    """:func:`pad_discs_mm` as bounding boxes: ``(ref-pin, x0, y0, x1, y1)``."""
    return [(name, min(x - r for x, _, r in discs), min(y - r for _, y, r in discs),
             max(x + r for x, _, r in discs), max(y + r for _, y, r in discs))
            for name, discs in pad_discs_mm(dsn_text)]


def pad_discs_mm(dsn_text: str) -> list[tuple[str, list[tuple[float, float, float]]]]:
    """Every pad of every placed component as ``(ref-pin, [(x, y, radius), …])`` —
    its copper over all layers is what lies between the discs, KiCad-frame mm (y down).
    Read from the DSN's own ``placement`` + ``library``, so it is the geometry
    Freerouting will see. Empty when the DSN carries neither."""
    tree = _sexpr(dsn_text)
    pcb = next((n for n in tree if isinstance(n, list) and n and n[0] in ("pcb", "PCB")), None)
    if pcb is None:
        return []
    scale = _UNIT_TO_UM[_detect_unit(dsn_text)] / 1000.0
    images: dict[str, list[tuple[str, str, float, float, float]]] = {}
    extent: dict[str, list[tuple[float, float, float]]] = {}
    places: list[tuple[str, str, float, float, str, float]] = []
    for sec in pcb:
        if not (isinstance(sec, list) and sec):
            continue
        if sec[0] == "library":
            for n in sec[1:]:
                if not (isinstance(n, list) and len(n) > 1):
                    continue
                if n[0] == "padstack":
                    extent[n[1]] = _padstack_extent(n)
                elif n[0] == "image":
                    pins = images.setdefault(n[1], [])
                    for pin in n[2:]:
                        if not (isinstance(pin, list) and pin and pin[0] == "pin"):
                            continue
                        atoms = [a for a in pin[1:] if not isinstance(a, list)]
                        rot = next((_nums(a[1:2]) for a in pin[1:]
                                    if isinstance(a, list) and a and a[0] == "rotate"), [])
                        xy = _nums(atoms[-2:])
                        if len(atoms) >= 4 and len(xy) == 2:   # padstack name x y
                            pins.append((atoms[0], atoms[1], xy[0], xy[1],
                                         rot[0] if rot else 0.0))
        elif sec[0] == "placement":
            for comp in sec[1:]:
                if not (isinstance(comp, list) and len(comp) > 1 and comp[0] == "component"):
                    continue
                for pl in comp[2:]:
                    if isinstance(pl, list) and len(pl) >= 6 and pl[0] == "place":
                        v = _nums([pl[2], pl[3], pl[5]])
                        if len(v) == 3:
                            places.append((comp[1], pl[1], v[0], v[1], str(pl[4]), v[2]))
    out = []
    for image, ref, cx, cy, side, rot in places:
        c, s_ = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        flip = -1.0 if side == "back" else 1.0
        for padstack, pin, px, py, prot in images.get(image, []):
            pc, ps = math.cos(math.radians(prot)), math.sin(math.radians(prot))
            discs = []
            for sx, sy, r in extent.get(padstack) or [(0.0, 0.0, 0.0)]:
                fx = flip * (px + sx * pc - sy * ps)        # footprint frame
                fy = py + sx * ps + sy * pc
                wx, wy = cx + fx * c - fy * s_, cy + fx * s_ + fy * c
                discs.append((wx * scale, -wy * scale, r * scale))
            out.append((f"{ref}-{pin}", discs))
    return out


def _complement(lo: float, hi: float, windows: list[tuple[float, float]],
                min_len: float = 1e-6) -> list[tuple[float, float]]:
    """``[lo, hi]`` minus the union of ``windows``, as sorted intervals; a
    remainder shorter than ``min_len`` (a sliver between two pads) is dropped."""
    out, cur = [], lo
    for a, b in sorted(windows):
        if a > cur:
            out.append((cur, min(a, hi)))
        cur = max(cur, b)
        if cur >= hi:
            break
    if cur < hi:
        out.append((cur, hi))
    return [(a, b) for a, b in out if b - a > min_len]


def _rect_band_areas(box, band: float, halo: float, gap: float, pads) -> tuple[list[dict], list]:
    """:func:`.edge_outline.band_areas` for the rectangle ``box``: one keep-out a side,
    cut only where a pad opens a window."""
    x0, y0, x1, y1 = box
    win: dict[str, list[tuple[float, float]]] = {"top": [], "bottom": [], "left": [], "right": []}
    spared = []
    for name, bx0, by0, bx1, by1 in pads:
        if bx0 >= x1 or bx1 <= x0 or by0 >= y1 or by1 <= y0:
            continue                                # parked beside the board, or on another one
        hit = False
        for side, dist, lo, hi in (("top", by0 - y0, bx0, bx1), ("bottom", y1 - by1, bx0, bx1),
                                   ("left", bx0 - x0, by0, by1), ("right", x1 - bx1, by0, by1)):
            if dist < halo - 1e-9:
                win[side].append((lo - gap, hi + gap))
                hit = True
        if hit:
            spared.append(name)

    def rect(name, ax0, ay0, ax1, ay1):
        return {"name": f"edge_clearance_{name}",
                "polygon": [(ax0, ay0), (ax1, ay0), (ax1, ay1), (ax0, ay1), (ax0, ay0)]}

    areas = []
    for a, b in _complement(x0, x1, win["top"], band):
        areas.append(rect("top", a, y0, b, y0 + band))
    for a, b in _complement(x0, x1, win["bottom"], band):
        areas.append(rect("bottom", a, y1 - band, b, y1))
    for a, b in _complement(y0, y1, win["left"], band):
        areas.append(rect("left", x0, a, x0 + band, b))
    for a, b in _complement(y0, y1, win["right"], band):
        areas.append(rect("right", x1 - band, a, x1, b))
    return areas, sorted(spared)


def edge_keepout_areas_from_dsn(dsn_text: str, clearance_mm: float, *,
                                router_clearance_mm: float | None = None) -> dict:
    """``{areas, applied, reason, outline_mm, band_mm, router_clearance_mm, spared_pads,
    unwalled_loops}``.

    ``areas`` are ``{name, polygon}`` pieces that keep Freerouting's copper
    ``clearance_mm`` off the edge: rectangles along the top/bottom/left/right of a
    rectangular outline, strips along every edge of any other
    (:func:`.edge_outline.band_areas`). Empty, with ``reason``, when the outline is
    missing or degenerate, or the router's own clearance already covers the rule.

    The band is ``clearance_mm − router_clearance_mm + BAND_SAFETY_MM`` wide,
    because Freerouting adds its own clearance to a keep-out (module
    docstring). ``router_clearance_mm`` defaults to the DSN's structure-level
    ``(rule (clearance …))``; pass ``0`` for a band of the full rule. A side is
    one rectangle unless a pad reaches into ``band + router clearance`` of that
    edge; each such pad (``spared_pads``) opens a window of its own extent plus
    one clearance and one default track width either way. ``unwalled_loops`` counts the
    further edges that got no band, for :func:`board_rings` could not use them.
    """
    none = {"areas": [], "applied": False, "outline_mm": None, "band_mm": None,
            "router_clearance_mm": None, "spared_pads": [], "unwalled_loops": 0}
    if clearance_mm is None or clearance_mm <= 0:
        return {**none, "reason": "no clearance requested"}
    pts = boundary_points_mm(dsn_text)
    if not pts:
        return {**none, "reason": "no (boundary (path pcb …)) in DSN"}
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    rect, rings = _is_axis_aligned_rect(pts), board_rings(dsn_text)
    if not rings and not rect:
        return {**none, "outline_mm": (x0, y0, x1, y1),
                "reason": f"the {len(pts)}-point outline encloses nothing or crosses itself"}
    scale = _UNIT_TO_UM[_detect_unit(dsn_text)] / 1000.0
    def_w, def_c = _trace_defaults(dsn_text)
    rc = def_c * scale if router_clearance_mm is None else max(0.0, float(router_clearance_mm))
    c = float(clearance_mm)
    if c <= rc:
        return {**none, "outline_mm": (x0, y0, x1, y1), "router_clearance_mm": round(rc, 6),
                "reason": f"the router's own clearance ({rc:g} mm) already keeps copper "
                          f"{c:g} mm off the outline"}
    band = round(c - rc + (BAND_SAFETY_MM if rc > 0 else 0.0), 6)
    if (x1 - x0) <= 2 * band or (y1 - y0) <= 2 * band:
        return {**none, "outline_mm": (x0, y0, x1, y1),
                "reason": f"outline {x1 - x0:.2f}x{y1 - y0:.2f} mm too small for a "
                          f"{band} mm band"}

    # A pad whose copper comes within band + router clearance of an edge would
    # be inside the wall or in violation against it; give it a window.
    halo, gap = band + rc, rc + def_w * scale
    shape, areas, spared = "outline", [], []
    if rect:
        shape = "rectangular outline"
        areas, spared = _rect_band_areas((x0, y0, x1, y1), band, halo, gap,
                                         pad_boxes_mm(dsn_text))
    if cuts := len(rings) - 1 if rings else 0:
        shape += f" and {cuts} more edge loop(s)"
    drawn = len(_outline_paths(dsn_text)) + sum(1 for _ in _CUTOUT.finditer(dsn_text))
    walled = rings[1:] if rect else rings
    pads = [(name, pad_polygon(discs)) for name, discs in pad_discs_mm(dsn_text)] if walled else []
    for i, ring in enumerate(rings):
        if i or not rect:
            more, near = band_areas(ring, band, halo, gap, pads)
            areas += [{**a, "name": f"{a['name']}_{i}"} for a in more]
            spared = sorted({*spared, *near})
    reason = (f"{len(areas)} band(s) of {band:g} mm inside the {shape} "
              f"({c:g} mm rule minus {rc:g} mm router clearance)")
    if spared:
        reason += f"; windows left for {len(spared)} pad(s) already inside the band"
    if lost := drawn - (len(rings) or 1):
        reason += (f"; no wall along {lost} more edge loop(s): each encloses nothing, crosses "
                   "itself or has no usable outline around it")
    return {"areas": areas, "applied": bool(areas), "reason": reason,
            "outline_mm": (x0, y0, x1, y1), "band_mm": band,
            "router_clearance_mm": round(rc, 6), "spared_pads": spared, "unwalled_loops": lost}


def resolve_edge_keepout(pcb: Path | str, dsn_text: str,
                         board_edge_clearance_mm: float | None) -> tuple[list[dict], dict]:
    """``(areas, info)`` for one route — which rule, and the wall for it.

    ``board_edge_clearance_mm=None`` is the default: the rule ``pcb`` is graded
    by (:func:`board_edge_rule_mm`). A positive number overrides it; ``0`` turns
    the wall off. ``info`` is what the route result reports as
    ``edge_keepout``: ``clearance_mm``, ``source``, ``applied``, ``reason``,
    ``outline_mm``, ``n_areas``, ``band_mm``, ``router_clearance_mm``,
    ``spared_pads``, ``unwalled_loops``.
    """
    if board_edge_clearance_mm is None:
        edge_mm, source = board_edge_rule_mm(pcb)
        off_reason = source
    else:
        edge_mm, source = float(board_edge_clearance_mm), "caller"
        off_reason = "disabled by the caller (board_edge_clearance_mm=0)"
    if not edge_mm or edge_mm <= 0:
        return [], {"clearance_mm": None, "source": source, "applied": False,
                    "reason": off_reason, "outline_mm": None, "n_areas": 0,
                    "band_mm": None, "router_clearance_mm": None, "spared_pads": [],
                    "unwalled_loops": 0}
    ek = edge_keepout_areas_from_dsn(dsn_text, edge_mm)
    return ek["areas"], {
        "clearance_mm": float(edge_mm), "source": source, "applied": ek["applied"],
        "reason": ek["reason"], "outline_mm": ek["outline_mm"],
        "n_areas": len(ek["areas"]), "band_mm": ek["band_mm"],
        "router_clearance_mm": ek["router_clearance_mm"],
        "spared_pads": ek["spared_pads"], "unwalled_loops": ek["unwalled_loops"]}


def edge_route_score(result: dict) -> dict | None:
    """``{unconnected, drc_errors, total, by_type}`` of a graded route result,
    or ``None`` when it carries no DRC (``verify=False``)."""
    by_type = result.get("drc_errors_by_type")
    if by_type is None or result.get("unconnected_after") is None:
        return None
    unc, errs = int(result["unconnected_after"]), int(sum(by_type.values()))
    return {"unconnected": unc, "drc_errors": errs, "total": unc + errs,
            "by_type": dict(by_type)}


def walled_route_is_better(unwalled: dict, walled: dict) -> tuple[bool, str]:
    """``(keep_walled, why)`` — the SR-1981 adoption rule for the default route.

    The walled re-route replaces the unwalled one only when it is STRICTLY
    better on unconnected + DRC errors, carries no ``shorting_items`` /
    ``tracks_crossing`` (Freerouting wrote two nets across each other on one
    walled rp2040 route), and is not itself refused (``ok`` False) while the
    unwalled one was accepted. A tie keeps the route main always produced.
    """
    a, b = edge_route_score(unwalled), edge_route_score(walled)
    if a is None or b is None:
        return False, "a route was not graded — unwalled kept"
    shorts = {k: v for k, v in b["by_type"].items()
              if k in ("shorting_items", "tracks_crossing") and v}
    tail = (f"unwalled {a['unconnected']} unconnected + {a['drc_errors']} DRC, "
            f"walled {b['unconnected']} + {b['drc_errors']}")
    if shorts:
        return False, f"the walled route has {shorts} — unwalled kept ({tail})"
    if unwalled.get("ok") and not walled.get("ok"):
        return False, f"the walled route was refused ({walled.get('reason')}) — unwalled kept"
    if b["total"] < a["total"]:
        return True, f"walled kept ({tail})"
    return False, f"walled is not strictly better — unwalled kept ({tail})"
