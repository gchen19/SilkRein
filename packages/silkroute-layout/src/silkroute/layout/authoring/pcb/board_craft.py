"""SR-2545 — ``report_board_craft``: located rulers for what a layout reviewer looks at.

``judge_pcb.md`` asks a VLM about decoupling distance, track angles, vias under
parts, fanout and signals on planes. Each of those is a fact of the board
file. This is five rulers that read it, each returning ROWS with a ref, a pad
or net, board coordinates (mm) and a layer:

1. ``decoupling`` — per IC power pin, the nearest capacitor bridging that
   pin's net to ground: distance, side, vias on the copper between them;
2. ``track_angles`` — segments by direction class, 90° and acute corners at
   joints, arcs apart; per net and board-wide;
3. ``vias`` — per net, and per footprint (inside its courtyard: own net in a
   pad / own net beside a pad / foreign);
4. ``escape`` — per fine-pitch or area-array part: which net pads have copper
   leaving them, the stub to the first bend or via, the layer; per ring and
   via-offset regularity (dogbones) for an area array;
5. ``plane_signal`` — tracks of a foreign net on a layer declared a plane.

There are NO weights and NO combined score, on purpose: route-free scalars
were refuted as selectors (SR-1012, SR-1457 E2). These are report columns.

Everything is decided from the board alone; each section's ``heuristic``
string says how, and :data:`BLIND_SPOTS` what that misses.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from silkroute.core.analysis.pdn_parse import _net_tables, _parse_zones

from .board_craft_copper import (
    NetGraph,
    Seg,
    Via,
    build_graphs,
    in_pad,
    layer_types,
    pad_on_layer,
    read_copper,
    stack_order,
)
from .placement_board import (
    _GROUND_NAME,
    BoardPad,
    BoardPart,
    BoardUnreadable,
    PlacedBoard,
    read_placed_board_doc,
)

SECTIONS = ("decoupling", "track_angles", "vias", "escape", "plane_signal")

# Reference prefixes that are never an IC however many pads they have.
_NOT_IC_PREFIX = frozenset((
    "J", "P", "CN", "CON", "X", "XA", "SW", "S", "K", "TP", "H", "MH", "FID", "BT", "F",
    "T", "TR", "Y", "ANT", "AE", "M", "R", "RN", "RV", "C", "L", "FB", "D", "LED", "Q", "JP"))
_REF_PREFIX = re.compile(r"^([A-Za-z]+)")
_CAP_FOOTPRINT = re.compile(r"(?:^|[:_/])CP?_|capacitor", re.IGNORECASE)
_RAIL_NAME = re.compile(
    r"^(?:[+-]?\d+V\d*\w*|[+-]?\d+\.\d+V\w*|[+-]\d+\w*|\+\w+"
    r"|[ADP]?V(?:CC|DD|EE|BUS|BAT|BATT|IN|OUT|SYS|REF|CORE|IO|PP|DRV|REG|PWR)\w*"
    r"|V\d+[VP]?\d*\w*)$", re.IGNORECASE)
_POWER_PINTYPES = ("power_in", "power_out")

BLIND_SPOTS = {
    "decoupling": [
        ("an IC is a part with >= ic_min_pads distinct pads whose reference prefix is not a "
        "connector/passive/discrete one — a module called J*, or a 4-pin regulator, is missed"),
        ("a power pin is a pad typed power_in/power_out (KiCad's own saves carry pin types; "
         "boards "
        "our emitter wrote do not), or ANY pad on a poured net, a power net class, or a rail-like "
        "NAME (+3V3, VDD*, VBUS…) — a rail called Net-(U1-Pad3) is missed, an enable pin strapped "
        "to a rail is counted (pin_type / pin_name are echoed so it can be discounted), and a "
        "switch node typed power_in shows up as a power pin with no capacitor"),
        "ground is by name (GND*, VSS*); a capacitor between two rails is not a candidate",
        ("the nearest capacitor is taken whatever its value — a bulk cap counts as decoupling; "
        "one capacitor can be the nearest for several pins (shared_by says how many)"),
        ("the via count is on the shortest TRACK path of the supply side only; through a pour it "
        "is 0 or 1 per end from the pour's OUTLINE, not its fill; the ground return is not walked"),
    ],
    "track_angles": [
        ("a corner is two straight segments meeting end to end on one layer; a bend hidden under "
        "a pad or a via is listed with covered_by and kept out of the headline counts"),
        ("junctions_acute counts every 45 deg branch off a trunk, which most routers draw on "
        "purpose; two tracks of one net laid over each other are not reported at all"),
        "direction classes use angle_tol_deg; a sub-0.1 mm jog a router leaves is still counted",
        "arcs are counted, never classified, and a joint with an arc is not a corner",
        ("a corner of a track buried in a pour of its own net is still listed (solar_charger's "
        "GND corner at 163.685, 97.135 is invisible on the copper)"),
    ],
    "vias": [
        ("under a part = via centre inside the courtyard rectangle (the pad box + 0.25 mm when "
         "the "
        "footprint draws none), and the via reaches the part's side; a via whose copper only "
        "overlaps the courtyard edge is not counted"),
        "in a pad = via CENTRE inside the pad's box",
    ],
    "escape": [
        ("a pad has escaped when a track of its net leaves the pad box, a via sits in it, or its "
         "net "
        "is poured on its layer (outline, not fill — a starved thermal is not seen)"),
        "stub length starts at the track's last vertex inside the pad, not at the pad edge",
        ("rings come from the pad grid of the footprint; a staggered or irregular array gets "
        "approximate rings"),
    ],
    "plane_signal": [
        ("a plane layer is an INNER copper layer whose net-bearing zones cover >= plane_min_cover "
         "of "
        "the board box by OUTLINE; an outer pour is listed but not judged unless asked"),
        ("whether the foreign track actually cuts the return path of a net above it is not "
         "analysed "
        "(analyze_reference_plane_crossings_tool does that)"),
    ],
}


def _r(v: float) -> float:
    return round(float(v), 3) + 0.0


def _pt(xy) -> list[float]:
    return [_r(xy[0]), _r(xy[1])]


def _natural(text: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(text))]


def _is_ground(net: str) -> bool:
    return bool(net) and bool(_GROUND_NAME.match(net) or _GROUND_NAME.match(net.split("/")[-1]))


def _pad_layer(pad: BoardPad, part: BoardPart) -> str:
    if "*.Cu" in pad.layers:
        return "*.Cu"
    return pad.layers[0] if pad.layers else f"{part.side}.Cu"


def _numbered(part: BoardPart) -> dict[str, list[BoardPad]]:
    out: dict[str, list[BoardPad]] = defaultdict(list)
    for p in part.pads:
        if p.num and p.layers:
            out[p.num].append(p)
    return out


# --- 1. decoupling -----------------------------------------------------------

def _is_ic(part: BoardPart, ic_min_pads: int) -> bool:
    m = _REF_PREFIX.match(part.ref)
    prefix = m.group(1).upper() if m else ""
    return prefix not in _NOT_IC_PREFIX and len(_numbered(part)) >= ic_min_pads


def _is_cap(part: BoardPart) -> bool:
    if len(_numbered(part)) != 2:
        return False
    return bool(re.match(r"^C\d", part.ref) or _CAP_FOOTPRINT.search(part.footprint))


def _power_why(pad: BoardPad, board: PlacedBoard, class_nets: set[str]) -> str | None:
    if not pad.net or _is_ground(pad.net):
        return None
    if pad.pintype in _POWER_PINTYPES:
        return "pintype"
    # Any other pin type is NOT taken as "not power": hand-drawn symbols type a
    # supply pin input / passive / unspecified (solar_charger U4.1 IN is "input").
    why = None
    if "no_connect" in pad.pintype:
        pass
    elif any(z["net"] == pad.net for z in board.pours):
        why = "poured_net"
    elif pad.net in class_nets:
        why = "net_class"
    elif _RAIL_NAME.match(pad.net.split("/")[-1]):
        why = "net_name"
    return why


def _reach_pour(pad: BoardPad, g: NetGraph | None, pour_layers: set[str]) -> int | None:
    """Vias between ``pad`` and a pour of its net: 0, 1, or None (not reached)."""
    if "*.Cu" in pad.layers or pour_layers & set(pad.layers):
        return 0
    node = g.pad_node.get(pad.name) if g else None
    if node is None:
        return None
    best = None
    for n in g.reach(node):
        other = g.nodes[n]
        if other.kind == "pad" and ("*.Cu" in other.pad.layers
                                    or pour_layers & set(other.pad.layers)):
            return 0
        if other.kind == "via" and pour_layers & set(other.via.layers):
            best = 1
    return best


def _supply_path(pin: BoardPad, cap_pad: BoardPad, board: PlacedBoard,
                 graphs: dict[str, NetGraph]) -> dict:
    g = graphs.get(pin.net)
    if g is not None and pin.name in g.pad_node and cap_pad.name in g.pad_node:
        hit = g.shortest(g.pad_node[pin.name], g.pad_node[cap_pad.name])
        if hit is not None:
            return {"kind": "tracks", "length_mm": _r(hit[0]), "vias": hit[1]}
    pour_layers = board.pour_layers(pin.net)
    if pour_layers:
        a, b = _reach_pour(pin, g, pour_layers), _reach_pour(cap_pad, g, pour_layers)
        if a is not None and b is not None:
            return {"kind": "pour", "vias": a + b, "pour_layers": stack_order(pour_layers)}
    return {"kind": "none"}


def _decoupling(board: PlacedBoard, graphs: dict[str, NetGraph], ic_min_pads: int) -> dict:
    class_nets = board.power_nets() - board.poured_nets()
    caps = []                             # (part, {net: pad})
    for part in board.parts.values():
        if _is_cap(part):
            (a, *_), (b, *_) = _numbered(part).values()
            caps.append((part, a, b))
    rows: list[dict] = []
    ics: list[dict] = []
    used: Counter = Counter()
    for part in sorted(board.parts.values(), key=lambda p: _natural(p.ref)):
        if not _is_ic(part, ic_min_pads):
            continue
        n_power = 0
        for num, group in sorted(_numbered(part).items(), key=lambda kv: _natural(kv[0])):
            why = _power_why(group[0], board, class_nets)
            if why is None:
                continue
            n_power += 1
            net = group[0].net
            best = None
            for cpart, a, b in caps:
                for near, far in ((a, b), (b, a)):
                    if near.net != net or not _is_ground(far.net):
                        continue
                    for pin in group:
                        d = math.hypot(pin.at[0] - near.at[0], pin.at[1] - near.at[1])
                        if best is None or d < best[0]:
                            best = (d, pin, cpart, near, far)
            pin = best[1] if best else group[0]
            row = {"ref": part.ref, "pad": num, "net": net, "at": _pt(pin.at),
                   "layer": _pad_layer(pin, part), "side": part.side, "why_power": why,
                   "pin_name": pin.pinfunction or None, "pin_type": pin.pintype or None}
            if best is None:
                row.update({"cap": None, "finding": "no_capacitor_to_ground_on_this_net"})
            else:
                d, _pin, cpart, near, far = best
                used[cpart.ref] += 1
                row.update({
                    "cap": cpart.ref, "cap_pad": near.num, "cap_at": _pt(near.at),
                    "cap_layer": _pad_layer(near, cpart), "cap_side": cpart.side,
                    "same_side": cpart.side == part.side, "dist_mm": _r(d),
                    "gap_mm": _r(max(0.0, pin.gap_to(near))),
                    "path": _supply_path(pin, near, board, graphs),
                    "cap_ground": {"pad": far.num, "net": far.net, "at": _pt(far.at)}})
            rows.append(row)
        ics.append({"ref": part.ref, "footprint": part.footprint, "side": part.side,
                    "pads": len(_numbered(part)), "power_pins": n_power})
    for row in rows:
        if row["cap"]:
            row["shared_by"] = used[row["cap"]]
    with_cap = [r for r in rows if r["cap"]]
    return {
        "heuristic": (
            f"IC = >= {ic_min_pads} distinct pads and a reference prefix that is not a connector, "
            "passive or discrete. Power pin = pad typed power_in/power_out, or any pad on a "
            "poured net, a power net class, or a rail-like net name (why_power says which); "
            "ground nets (GND*, VSS*) excluded. Capacitor = two-pad part C<n> or a C_/Capacitor "
            "footprint with one pad on the pin's net and the other on ground. dist_mm is pad "
            "centre to pad centre, gap_mm copper to copper."),
        "counts": {"ics": len(ics), "power_pins": len(rows), "with_cap": len(with_cap),
                   "without_cap": len(rows) - len(with_cap),
                   "cap_on_other_side": sum(1 for r in with_cap if not r["same_side"]),
                   "path_tracks": sum(1 for r in with_cap if r["path"]["kind"] == "tracks"),
                   "path_pour": sum(1 for r in with_cap if r["path"]["kind"] == "pour"),
                   "path_none": sum(1 for r in with_cap if r["path"]["kind"] == "none"),
                   "capacitors_seen": len(caps)},
        "ics": ics, "rows": rows}


# --- 2. track angles -----------------------------------------------------------

def _direction_class(seg: Seg, tol: float) -> str:
    a = seg.heading % 180.0
    if min(a, 180.0 - a) <= tol:
        return "0"
    if abs(a - 90.0) <= tol:
        return "90"
    if abs(a - 45.0) <= tol or abs(a - 135.0) <= tol:
        return "45"
    return "other"


def _interior(at, p, q) -> float:
    """Angle (deg) at ``at`` between the copper going to ``p`` and to ``q``:
    180 = straight on, 90 = a right-angle corner, below 90 = acute."""
    ux, uy = p[0] - at[0], p[1] - at[1]
    vx, vy = q[0] - at[0], q[1] - at[1]
    n = math.hypot(ux, uy) * math.hypot(vx, vy)
    if n == 0:
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, (ux * vx + uy * vy) / n))))


def _covered(g: NetGraph, n: int) -> str | None:
    pads = g.hubs(n, "pad")
    if pads:
        return f"pad {pads[0].pad.name}"
    return "via" if g.hubs(n, "via") else None


def _corners(net: str, g: NetGraph, st: dict, tol: float) -> list[dict]:
    """Corner rows of one net; bumps the net's counters in ``st``."""
    corners: list[dict] = []
    for n, node in enumerate(g.nodes):
        if node.kind != "pt":
            continue
        edges = [(m, s) for m, w, s in g.pt_edges(n) if s is not None and w > 1e-6]
        if len(edges) < 2:
            continue
        if any(s.arc for _m, s in edges):
            st["arc_joints"] += 1
            continue
        joint = "corner" if len(edges) == 2 else "junction"
        for i in range(len(edges)):
            for j in range(i + 1, len(edges)):
                ang = _interior(node.at, g.nodes[edges[i][0]].at, g.nodes[edges[j][0]].at)
                if ang >= 180.0 - tol or ang <= tol:      # straight on / laid over itself
                    continue
                if ang < 90.0 - tol:
                    kind = "acute"
                elif ang <= 90.0 + tol and joint == "corner":
                    kind = "right"
                else:
                    if joint == "corner":
                        st["bends_45" if abs(ang - 135.0) <= tol else "bends_other"] += 1
                    continue
                cover = _covered(g, n)
                if cover:
                    st["covered_corners"] += 1
                elif joint == "junction":
                    st["junctions_acute"] += 1
                else:
                    st["corners_90" if kind == "right" else "corners_acute"] += 1
                corners.append({"net": net, "layer": node.layer, "at": _pt(node.at),
                                "angle_deg": _r(ang), "kind": kind, "joint": joint,
                                "covered_by": cover})
    return corners


def _track_angles(segs: list[Seg], graphs: dict[str, NetGraph], tol: float) -> dict:
    blank = lambda: {"segments": 0, "length_mm": 0.0, "arcs": 0, "zero_length": 0,   # noqa: E731
                     "by_class": {k: {"n": 0, "mm": 0.0} for k in ("0", "45", "90", "other")},
                     "corners_90": 0, "corners_acute": 0, "junctions_acute": 0, "bends_45": 0,
                     "bends_other": 0, "covered_corners": 0, "arc_joints": 0}
    per: dict[str, dict] = defaultdict(blank)
    off_angle: list[dict] = []
    for s in segs:
        st = per[s.net]
        if s.arc:
            st["arcs"] += 1
            continue
        if s.length < 1e-6:
            st["zero_length"] += 1
            continue
        cls = _direction_class(s, tol)
        st["segments"] += 1
        st["length_mm"] += s.length
        st["by_class"][cls]["n"] += 1
        st["by_class"][cls]["mm"] += s.length
        if cls == "other":
            off_angle.append({"net": s.net, "layer": s.layer, "start": _pt(s.a), "end": _pt(s.b),
                              "length_mm": _r(s.length), "angle_deg": _r(s.heading % 180.0)})
    corners = [row for net, g in graphs.items() for row in _corners(net, g, per[net], tol)]
    per_net = []
    for net in sorted(per, key=_natural):
        st = per[net]
        st["length_mm"] = _r(st["length_mm"])
        for v in st["by_class"].values():
            v["mm"] = _r(v["mm"])
        per_net.append({"net": net, **st})
    board = blank()
    for st in per_net:
        for k, v in st.items():
            if k == "by_class":
                for cls, cv in v.items():
                    board["by_class"][cls]["n"] += cv["n"]
                    board["by_class"][cls]["mm"] = _r(board["by_class"][cls]["mm"] + cv["mm"])
            elif k != "net":
                board[k] = _r(board[k] + v) if k == "length_mm" else board[k] + v
    corners.sort(key=lambda r: (r["covered_by"] is not None, r["joint"] != "corner",
                                r["kind"] != "acute", _natural(r["net"]), r["at"]))
    return {
        "heuristic": (
            f"Direction class of a segment = its angle within {tol:g} deg of 0, 45 or 90 (mod "
            "180), else other. A corner is the interior angle where exactly two straight segments "
            "of a "
            "net meet on a layer: 90 = right, below 90 = acute. Where three or more meet (joint: "
            "junction) only acute pairs are listed, counted as junctions_acute — a 45 deg branch "
            "off a straight trunk is one. Anything under a pad or via is listed with covered_by "
            "and counted as covered_corners only."),
        "board": board, "per_net": per_net, "corners": corners, "off_angle_segments": off_angle}


# --- 3. vias -----------------------------------------------------------------

def _via_under(v: Via, part: BoardPart, board: PlacedBoard) -> dict | None:
    if f"{part.side}.Cu" not in v.layers:
        return None
    lx, ly = part.to_local(*v.at)
    x0, y0, x1, y1 = part.courtyard_local
    if not (x0 <= lx <= x1 and y0 <= ly <= y1):
        return None
    for pad in part.pads:
        if pad.layers and any(pad_on_layer(pad, ly_) for ly_ in v.layers) \
                and in_pad(board, pad, v.at):
            cls = "own_net_in_pad" if pad.net == v.net and v.net else "foreign"
            return {"ref": part.ref, "class": cls, "pad": pad.num}
    own = bool(v.net) and any(p.net == v.net for p in part.pads)
    return {"ref": part.ref, "class": "own_net_not_in_pad" if own else "foreign", "pad": None}


def _vias(board: PlacedBoard, vias: list[Via]) -> dict:
    rows: list[dict] = []
    per_net: dict[str, Counter] = defaultdict(Counter)
    per_fp: dict[str, dict] = {}
    for v in sorted(vias, key=lambda v: (_natural(v.net), v.at)):
        per_net[v.net]["vias"] += 1
        per_net[v.net][v.kind] += 1
        under = []
        for part in board.parts.values():
            hit = _via_under(v, part, board)
            if hit is None:
                continue
            under.append(hit)
            fp = per_fp.setdefault(part.ref, {
                "ref": part.ref, "footprint": part.footprint, "side": part.side,
                "at": _pt(part.at), "courtyard_source": part.courtyard_source,
                "own_net_in_pad": 0, "own_net_not_in_pad": 0, "foreign": 0, "vias": []})
            fp[hit["class"]] += 1
            fp["vias"].append({"at": _pt(v.at), "net": v.net, "class": hit["class"],
                               "pad": hit["pad"]})
        rows.append({"net": v.net, "at": _pt(v.at), "layers": [v.layers[0], v.layers[-1]],
                     "kind": v.kind, "size_mm": _r(v.size), "drill_mm": _r(v.drill),
                     "under": under})
    fps = sorted(per_fp.values(), key=lambda f: _natural(f["ref"]))
    return {
        "heuristic": (
            "A via is under a part when its centre is inside the part's courtyard rectangle and "
            "its barrel reaches the part's side. own_net_in_pad = centre inside a pad of the same "
            "net; own_net_not_in_pad = its net is on one of the part's pads; foreign = it is not "
            "(or it sits in a pad of another net)."),
        "counts": {"vias": len(vias),
                   "under_parts": sum(1 for r in rows if r["under"]),
                   "own_net_in_pad": sum(f["own_net_in_pad"] for f in fps),
                   "own_net_not_in_pad": sum(f["own_net_not_in_pad"] for f in fps),
                   "foreign": sum(f["foreign"] for f in fps)},
        "per_net": [{"net": n, "vias": c["vias"], "through": c["through"], "blind": c["blind"],
                     "micro": c["micro"]} for n, c in sorted(per_net.items(),
                                                           key=lambda kv: _natural(kv[0]))],
        "per_footprint": fps, "rows": rows}


# --- 4. escape -----------------------------------------------------------------

def _min_pitch(pads: list[BoardPad]) -> float:
    best = math.inf
    for i, a in enumerate(pads):
        for b in pads[i + 1:]:
            d = math.hypot(a.local_at[0] - b.local_at[0], a.local_at[1] - b.local_at[1])
            if 1e-6 < d < best:
                best = d
    return best


def _rings(pads: list[BoardPad]) -> dict[str, int]:
    """Pad number → ring (0 = outermost) from the footprint's own pad grid."""
    def index(values):
        levels: list[float] = []
        for v in sorted(values):
            if not levels or v - levels[-1] > 0.05:
                levels.append(v)
        return lambda v: min(range(len(levels)), key=lambda k: abs(levels[k] - v)), len(levels)
    ix, nx = index(p.local_at[0] for p in pads)
    iy, ny = index(p.local_at[1] for p in pads)
    return {p.num: min(ix(p.local_at[0]), nx - 1 - ix(p.local_at[0]),
                       iy(p.local_at[1]), ny - 1 - iy(p.local_at[1])) for p in pads}


def _half(p) -> tuple[float, float]:
    size = getattr(p, "local_size", None) or getattr(p, "size", None) or (0.0, 0.0)
    return float(size[0]) / 2.0, float(size[1]) / 2.0


def _thermal(pads) -> set[str]:
    """Pad numbers whose land is > 4x the median land: an exposed / thermal
    pad, which sits inside a QFN's ring without making it an array (SR-2958)."""
    areas = {p.num: 4.0 * w * h for p in pads for w, h in [_half(p)] if w * h > 0.0}
    if len(areas) < 3:
        return set()
    median = sorted(areas.values())[len(areas) // 2]
    return {n for n, a in areas.items() if a > 4.0 * median}


def _land_corners(p) -> list[tuple[float, float]]:
    """The corners of ``p``'s land in the footprint frame, round its COPPER
    (SR-3561): ``copper_local_at`` where the pad has one — a drill ``(offset …)``
    moves the copper off ``local_at``, the pad's position."""
    (x, y), (hw, hh) = getattr(p, "copper_local_at", None) or p.local_at, _half(p)
    return [(x - hw, y - hh), (x + hw, y - hh), (x + hw, y + hh), (x - hw, y + hh)]


def _hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Counter-clockwise convex hull (monotone chain)."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def chain(seq):
        out: list[tuple[float, float]] = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(q)
        return out[:-1]
    return chain(pts) + chain(pts[::-1])


def _hull_gap(p, hull: list[tuple[float, float]]) -> float:
    """Distance from ``p``'s copper to the nearest edge of the land pattern's
    convex outline (0 for a pad that forms part of it)."""
    corners = _land_corners(p)
    return min((((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) / length
                for (ax, ay), (bx, by) in zip(hull, hull[1:] + hull[:1], strict=True)
                if (length := math.hypot(bx - ax, by - ay)) > 1e-9
                for cx, cy in corners), default=math.inf)


def _interior_count(pads, rings: dict[str, int], pitch: float) -> int:
    """Pads inside the outer ring whose copper stands a quarter pitch clear
    of the land pattern's convex outline, thermal pads excluded (SR-2958).

    ``_rings`` alone counts grid LEVELS, so a QFN whose side pads sit at a few
    staggered offsets (a hot-rod WQFN), or whose corner pads sit on the
    diagonal, reads as several rings, though every one of its pads reaches
    the package edge and escapes outward."""
    if not math.isfinite(pitch) or len(pads) < 3:
        return 0
    hull, hot = _hull([c for p in pads for c in _land_corners(p)]), _thermal(pads)
    return sum(1 for p in pads if rings[p.num] >= 1 and p.num not in hot
               and _hull_gap(p, hull) > 0.25 * pitch)


def array_geometry(pads) -> tuple[float, dict[str, int], bool]:
    """``(smallest pitch, ring per pad number, is an area array)`` for one
    part's pads — anything with ``num`` and ``local_at`` (and ``local_size`` /
    ``size`` when known). An area array has >= 4 pads inside the outer ring of
    its own pad grid that stand clear of its outline, thermal pads excluded
    (SR-2958: a QFN is not one). The one detection ``escape`` and the SR-2550
    feasibility check share."""
    rings, pitch = _rings(pads), _min_pitch(pads)
    return pitch, rings, _interior_count(pads, rings, pitch) >= 4


def _heading(a, b) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360.0


def _turn(h0: float, h1: float) -> float:
    return abs((h1 - h0 + 180.0) % 360.0 - 180.0)


def _walk(g: NetGraph, u: int, first: tuple, tol: float) -> dict:
    """Follow the copper leaving a pad at ``u`` along edge ``first``."""
    m, w, seg = first
    layer = seg.layer
    start = _heading(g.nodes[u].at, g.nodes[m].at)
    head, prev, cur = start, u, m
    total = straight = w
    bent = seg.arc
    seen = {u, m}
    while True:
        vias = g.hubs(cur, "via")
        pads = g.hubs(cur, "pad")
        if vias:
            terminal, where = "via", vias[0].at
            break
        if pads:
            terminal, where = f"pad {pads[0].pad.name}", pads[0].at
            break
        onward = [e for e in g.pt_edges(cur) if e[0] != prev]
        if not onward:
            terminal, where = "open", g.nodes[cur].at
            break
        if len(onward) > 1 or onward[0][2] is None or onward[0][0] in seen:
            terminal, where = "junction", g.nodes[cur].at
            break
        nxt, w2, s2 = onward[0]
        new_head = _heading(g.nodes[cur].at, g.nodes[nxt].at)
        if s2.arc or _turn(head, new_head) > tol:
            bent = True
        total += w2
        if not bent:
            straight += w2
        head, prev, cur = new_head, cur, nxt
        seen.add(nxt)
    return {"layer": layer, "heading_deg": _r(start), "straight_mm": _r(straight),
            "ends": "bend" if bent else terminal.split(" ")[0],
            "reaches": terminal, "reaches_at": _pt(where),
            "to_via_mm": _r(total) if terminal == "via" else None,
            "_via_at": where if terminal == "via" else None}


def _pad_escape(pad: BoardPad, group: list[BoardPad], board: PlacedBoard,
                graphs: dict[str, NetGraph], tol: float) -> tuple[str | None, list[dict], list]:
    """(how, exits, via centres in the pad) for one pin (all pads of its number)."""
    g = graphs.get(pad.net)
    exits: list[dict] = []
    vias_in: list = []
    if g is not None:
        hubs = [n for n, node in enumerate(g.nodes) if node.kind == "pad" and node.pad in group]
        inside = {m for h in hubs for m, _w, _s in g.adj[h] if g.nodes[m].kind == "pt"}
        vias_in = [g.nodes[m].at for h in hubs for m, _w, _s in g.adj[h]
                   if g.nodes[m].kind == "via"]
        vias_in += [v.at for n in inside for v in g.hubs(n, "via") if v.at not in vias_in]
        exits = [_walk(g, u, edge, tol) for u in sorted(inside) for edge in g.pt_edges(u)
                 if edge[0] not in inside and edge[2] is not None]
    if exits:
        return "track", exits, vias_in
    if vias_in:
        return "via_in_pad", exits, vias_in
    if any("*.Cu" in p.layers or board.pour_layers(pad.net) & set(p.layers) for p in group):
        return "pour", exits, vias_in
    return None, exits, vias_in


def _via_pattern(part: BoardPart, offsets: list[tuple[float, float]]) -> dict:
    signed = Counter((round(dx, 2) + 0.0, round(dy, 2) + 0.0) for dx, dy in offsets)
    folded = Counter((abs(dx), abs(dy)) for dx, dy in signed.elements())
    n = len(offsets)
    return {"pads_with_via": n,
            "offsets": [{"offset_mm": list(k), "count": c} for k, c in signed.most_common()],
            "distinct_offsets": len(signed),
            "modal_share": _r(signed.most_common(1)[0][1] / n) if n else None,
            "modal_share_mirrored": _r(folded.most_common(1)[0][1] / n) if n else None}


def _escape(board: PlacedBoard, graphs: dict[str, NetGraph], *, fine_pitch_mm: float,
            min_pads: int, tol: float) -> dict:
    net_pads = Counter(p.net for p in board.pads if p.net)
    parts_out: list[dict] = []
    for part in sorted(board.parts.values(), key=lambda p: _natural(p.ref)):
        numbered = _numbered(part)
        if len(numbered) < min_pads:
            continue
        firsts = [g[0] for g in numbered.values()]
        pitch, rings, area = array_geometry(firsts)
        if not (pitch <= fine_pitch_mm + 1e-6 or area):
            continue
        rows: list[dict] = []
        offsets: list[tuple[float, float]] = []
        for num, group in sorted(numbered.items(), key=lambda kv: _natural(kv[0])):
            pad = group[0]
            if not pad.net:
                continue
            how, exits, vias_in = _pad_escape(pad, group, board, graphs, tol)
            via_at = vias_in[0] if vias_in else next(
                (e["_via_at"] for e in exits if e["_via_at"]), None)
            if via_at is not None:
                lv, lp = part.to_local(*via_at), pad.local_at
                offsets.append((lv[0] - lp[0], lv[1] - lp[1]))
            for e in exits:
                e.pop("_via_at")
            rows.append({"pad": num, "net": pad.net, "at": _pt(pad.at),
                         "layer": _pad_layer(pad, part), "ring": rings[num],
                         "single_pad_net": net_pads[pad.net] <= len(group),
                         "escaped": how is not None, "how": how, "exits": exits,
                         "via_at": _pt(via_at) if via_at is not None else None})
        need = [r for r in rows if not r["single_pad_net"]]
        entry = {
            "ref": part.ref, "footprint": part.footprint, "side": part.side, "at": _pt(part.at),
            "rot": _r(part.rot), "min_pitch_mm": _r(pitch), "area_array": area,
            "pads": len(numbered), "pads_with_net": len(rows), "pads_to_escape": len(need),
            "escaped": sum(1 for r in need if r["escaped"]),
            "not_escaped": [r["pad"] for r in need if not r["escaped"]],
            "by_how": dict(Counter(r["how"] or "none" for r in need)),
            "escape_layers": dict(Counter(e["layer"] for r in need for e in r["exits"])),
            "rows": rows}
        if area:
            by_ring: dict[int, list[dict]] = defaultdict(list)
            for r in need:
                by_ring[r["ring"]].append(r)
            entry["rings"] = [
                {"ring": k, "pads_to_escape": len(v), "escaped": sum(1 for r in v if r["escaped"]),
                 "with_via": sum(1 for r in v if r["via_at"]),
                 "by_how": dict(Counter(r["how"] or "none" for r in v))}
                for k, v in sorted(by_ring.items())]
            entry["via_pattern"] = _via_pattern(part, offsets)
        parts_out.append(entry)
    return {
        "heuristic": (
            f"A part is listed when it has >= {min_pads} pads and its smallest pad pitch is <= "
            f"{fine_pitch_mm:g} mm, or it is an area array (>= 4 pads inside the outer ring of its "
            "own pad grid). A pad has escaped when a track of its net leaves the pad box (how: "
            "track), a via sits in it (via_in_pad) or its net is poured on its layer (pour). Each "
            "exit gives the straight run from the pad to the first bend, via, junction or pad "
            "(straight_mm / ends) and the copper length to the first via (to_via_mm). Pads alone "
            "on their net are listed but not counted. via_pattern is the via position relative to "
            "its pad in the FOOTPRINT frame: one repeated offset is a regular dogbone fan."),
        "counts": {"parts": len(parts_out),
                   "area_arrays": sum(1 for p in parts_out if p["area_array"]),
                   "pads_to_escape": sum(p["pads_to_escape"] for p in parts_out),
                   "escaped": sum(p["escaped"] for p in parts_out),
                   "not_escaped": sum(len(p["not_escaped"]) for p in parts_out)},
        "parts": parts_out}


# --- 5. signal copper on plane layers -------------------------------------------

def _area(poly) -> float:
    ring = zip(poly, poly[1:] + poly[:1], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in ring)) / 2.0


def _plane_signal(board: PlacedBoard, segs: list[Seg], zones, net_names: dict,
                  layer_types: dict, *, min_cover: float, plane_layers,
                  include_outer: bool) -> dict:
    if board.outline:
        box = board.outline
    else:
        xs = [c for p in board.pads for c in (p.rect[0], p.rect[2])]
        ys = [c for p in board.pads for c in (p.rect[1], p.rect[3])]
        box = (min(xs), min(ys), max(xs), max(ys))
    box_area = max((box[2] - box[0]) * (box[3] - box[1]), 1e-9)
    cover: dict[str, float] = defaultdict(float)
    nets: dict[str, set[str]] = defaultdict(set)
    for z in zones:
        name = net_names.get(z.net_id, "")
        if not name or len(z.outline) < 3:
            continue
        xs, ys = [p[0] for p in z.outline], [p[1] for p in z.outline]
        w = max(0.0, min(max(xs), box[2]) - max(min(xs), box[0]))
        h = max(0.0, min(max(ys), box[3]) - max(min(ys), box[1]))
        for layer in z.layers:
            cover[layer] += min(_area(z.outline), w * h)
            nets[layer].add(name)
    planes: list[dict] = []
    for layer in stack_order(list(board.copper_layers) + list(plane_layers or [])):
        inner = layer not in ("F.Cu", "B.Cu")
        frac = min(1.0, cover.get(layer, 0.0) / box_area)
        if plane_layers is not None:
            declared = layer in plane_layers
            why = "named by the caller" if declared else "not named by the caller"
        elif frac < min_cover:
            if not nets.get(layer):
                continue
            declared = False
            why = f"zones cover {frac:.0%} of the board box, under {min_cover:.0%}"
        elif inner or include_outer:
            declared, why = True, f"zones cover {frac:.0%} of the board box"
        else:
            declared, why = False, "outer-layer pour (include_outer_pours=False)"
        planes.append({"layer": layer, "layer_type": layer_types.get(layer),
                       "nets": sorted(nets.get(layer, ()), key=_natural),
                       "cover": _r(frac), "inner": inner, "declared": declared, "why": why,
                       "foreign_segments": 0, "foreign_mm": 0.0, "own_net_segments": 0})
    by_layer = {p["layer"]: p for p in planes}
    rows: list[dict] = []
    for s in segs:
        plane = by_layer.get(s.layer)
        if plane is None:
            continue
        if s.net and s.net in plane["nets"]:
            plane["own_net_segments"] += 1
            continue
        plane["foreign_segments"] += 1
        plane["foreign_mm"] = _r(plane["foreign_mm"] + s.length)
        if plane["declared"]:
            rows.append({"net": s.net, "layer": s.layer, "start": _pt(s.a), "end": _pt(s.b),
                         "length_mm": _r(s.length), "arc": s.arc, "plane_nets": plane["nets"]})
    rows.sort(key=lambda r: (r["layer"], _natural(r["net"]), r["start"]))
    declared = [p for p in planes if p["declared"]]
    return {
        "heuristic": (
            "A layer is a plane when it is an INNER copper layer whose net-bearing zone outlines "
            f"cover >= {min_cover:.0%} of the board box (plane_layers names them explicitly; "
            "include_outer_pours adds poured outer layers). A track or arc on it whose net is "
            "not one of that layer's zone nets is a row; the plane's own net on it is counted, "
            "not listed. Undeclared poured layers are in planes with their counts and no rows. "
            "layer_type echoes the stackup's signal/power/mixed tag; it is not used (boards "
            "leave it at whatever the template had)."),
        "counts": {"plane_layers": len(declared), "segments": len(rows),
                   "length_mm": _r(sum(r["length_mm"] for r in rows)),
                   "nets": len({r["net"] for r in rows})},
        "planes": planes, "rows": rows}


# --- entry -------------------------------------------------------------------

_ROW_LISTS = (("decoupling", "rows"), ("track_angles", "corners"),
              ("track_angles", "off_angle_segments"), ("track_angles", "per_net"),
              ("vias", "rows"), ("vias", "per_footprint"), ("vias", "per_net"),
              ("escape", "parts"), ("plane_signal", "rows"))


def report_board_craft(
    pcb_path, *, sections=None, ic_min_pads: int = 5, fine_pitch_mm: float = 0.65,
    escape_min_pads: int = 8, angle_tol_deg: float = 1.0, plane_min_cover: float = 0.5,
    plane_layers=None, include_outer_pours: bool = False, max_rows: int = 0,
) -> dict:
    """Five located rulers over a board file (module docstring). No score.

    Returns ``{ok, pcb, routed, copper_layers, counts, params, <section>...,
    blind_spots}`` with one key per requested section (:data:`SECTIONS`; all
    by default). Every list is complete unless ``max_rows > 0``, in which case
    a list longer than that is cut and ``truncated`` records its full length —
    the ``counts`` are always of the whole board. An unreadable board is
    ``ok: False`` with a ``reason``; an unknown section name likewise.
    """
    want = list(SECTIONS) if not sections else list(sections)
    unknown = [s for s in want if s not in SECTIONS]
    if unknown:
        return {"ok": False, "pcb": str(pcb_path),
                "reason": f"unknown section(s) {unknown}; choose from {list(SECTIONS)}"}
    try:
        board, doc = read_placed_board_doc(pcb_path)
    except BoardUnreadable as exc:
        return {"ok": False, "pcb": str(pcb_path), "reason": str(exc)}
    net_names, name_to_id = _net_tables(doc)
    segs, vias, netless = read_copper(doc, board, net_names, name_to_id)
    graphs = build_graphs(board, segs, vias)
    out: dict = {
        "ok": True, "pcb": str(board.path), "routed": bool(segs or vias),
        "copper_layers": stack_order(board.copper_layers), "counts": {},
        "params": {"ic_min_pads": ic_min_pads, "fine_pitch_mm": fine_pitch_mm,
                   "escape_min_pads": escape_min_pads, "angle_tol_deg": angle_tol_deg,
                   "plane_min_cover": plane_min_cover, "plane_layers": plane_layers,
                   "include_outer_pours": include_outer_pours, "max_rows": max_rows}}
    counts = out["counts"] = {
        "parts": len(board.parts), "segments": sum(1 for s in segs if not s.arc),
        "arcs": sum(1 for s in segs if s.arc), "vias": len(vias),
        "copper_without_net": netless}
    if "decoupling" in want:
        sec = out["decoupling"] = _decoupling(board, graphs, ic_min_pads)
        counts.update({"power_pins": sec["counts"]["power_pins"],
                       "power_pins_without_cap": sec["counts"]["without_cap"],
                       "decaps_on_other_side": sec["counts"]["cap_on_other_side"]})
    if "track_angles" in want:
        sec = out["track_angles"] = _track_angles(segs, graphs, angle_tol_deg)
        counts.update({"off_angle_segments": len(sec["off_angle_segments"]),
                       "corners_90": sec["board"]["corners_90"],
                       "corners_acute": sec["board"]["corners_acute"]})
    if "vias" in want:
        sec = out["vias"] = _vias(board, vias)
        counts.update({"vias_under_parts": sec["counts"]["under_parts"],
                       "vias_foreign_under_parts": sec["counts"]["foreign"]})
    if "escape" in want:
        sec = out["escape"] = _escape(board, graphs, fine_pitch_mm=fine_pitch_mm,
                                      min_pads=escape_min_pads, tol=angle_tol_deg)
        counts.update({"fine_pitch_parts": sec["counts"]["parts"],
                       "pads_not_escaped": sec["counts"]["not_escaped"]})
    if "plane_signal" in want:
        zones = _parse_zones(doc, name_to_id, list(board.copper_layers))
        sec = out["plane_signal"] = _plane_signal(
            board, segs, zones, net_names, layer_types(doc), min_cover=plane_min_cover,
            plane_layers=plane_layers, include_outer=include_outer_pours)
        counts.update({"plane_layers": sec["counts"]["plane_layers"],
                       "signal_segments_on_planes": sec["counts"]["segments"]})
    if max_rows and max_rows > 0:
        for section, key in _ROW_LISTS:
            rows = out.get(section, {}).get(key)
            if rows is not None and len(rows) > max_rows:
                out.setdefault("truncated", {})[f"{section}.{key}"] = len(rows)
                out[section][key] = rows[:max_rows]
    out["blind_spots"] = {s: BLIND_SPOTS[s] for s in want}
    return out
