"""Why a DRC error is on a routed board: the rule was missing, or it was broken (#143).

Moved from ``kicad_mcp/scripts/route_failure_census.py`` (#434), which still uses it.
A rule gap is an error no router can avoid from the rules it was given, so the treatment is
to give it the rule. A router defect is copper that breaks a rule the board states.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .rule_view import KICAD_CLASS

#: A routed arc is a "Track (arc)"; what DRC calls "Arc" is a drawing.
ROUTED = ("Track", "Via")
ALSO_CLEARANCE = ("clearance", "shorting_items", "tracks_crossing")
#: A pad-local mask margin above this (a 3 mm battery-clip opening) is left alone: a
#: net-class clearance that wide routes nothing.
LOCAL_MARGIN_CAP_MM = 0.3
EPS_MM = 0.01
#: The evidence of a bridge no clearance can prevent, and no intent field describes.
DRAWN_MASK = "the copper crosses a mask opening that is drawn on the board, not a pad's"
_CONDUCTOR = re.compile(r"(Track|Via|Zone|(\w+ )?pad )", re.IGNORECASE)
#: Fewer than this many mm of a board side is no strip.
_MIN_STRIP_MM = 0.2


def item_key(v: dict) -> tuple:
    return tuple(sorted(i.get("uuid", "") for i in v.get("items") or []))


def on_routed_copper(v: dict) -> bool:
    return any(str(i.get("description", "")).startswith(ROUTED) for i in v.get("items") or [])


def at_drawn_opening(v: dict) -> bool:
    """A mask bridge at an opening that is drawn on the board. KiCad may name the pad in it
    instead of the track."""
    return v["type"] == "solder_mask_bridge" and not all(
        _CONDUCTOR.match(str(i.get("description", ""))) for i in v.get("items") or [])


def board_rules(pcb: Path | str) -> dict:
    """Mask margins, floors and net classes of a board, from its own files. A field a class
    leaves out is ``None``: KiCad takes it from the net's next class (:func:`class_values`)."""
    pcb = Path(pcb)
    text = pcb.read_text(errors="replace")
    try:
        pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    except (OSError, ValueError):
        pro = {}

    def num(name: str) -> float:
        m = re.search(rf"\({name} (-?[\d.]+)\)", text)
        return float(m.group(1)) if m else 0.0

    settings = pro.get("net_settings") or {}
    rules = ((pro.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    return {
        "mask_margin": num("pad_to_mask_clearance"),
        "mask_min_width": num("solder_mask_min_width"),
        "local_margins": sorted(float(x) for x in
                                re.findall(r"\(solder_mask_margin (-?[\d.]+)\)", text)),
        "min_annular": rules.get("min_via_annular_width", 0.0),
        "min_hole": rules.get("min_through_hole_diameter", 0.0),
        "min_track": rules.get("min_track_width", 0.0),
        "classes": [{"name": c["name"], "priority": c.get("priority", 0),
                     **{k: c.get(k) for k in KICAD_CLASS}}
                    for c in settings.get("classes") or [] if c.get("name")],
        "assignments": {net: [c] if isinstance(c, str) else list(c or ()) for net, c in
                        (settings.get("netclass_assignments") or {}).items()},
        "patterns": settings.get("netclass_patterns") or [],
        "nets": sorted(set(re.findall(r'\(net (?:\d+ )?"([^"]+)"\)', text))),
    }


def classify(v: dict, rules: dict, clearance_pairs: set) -> tuple[str, str]:
    """``(cause, why)`` of one net-new error on routed copper. ``clearance_pairs``: the item
    pairs (:func:`item_key`) that also break clearance."""
    kind = v["type"]
    if kind == "solder_mask_bridge":
        if item_key(v) in clearance_pairs:
            return "router_defect", "bridge on copper that also breaks clearance"
        if at_drawn_opening(v):
            return "rule_gap", DRAWN_MASK
        return "rule_gap", "mask opening wider than the net-class clearance"
    if kind == "annular_width":
        m = re.search(r"actual ([\d.]+)", v.get("description", ""))
        actual = float(m.group(1)) if m else -1.0
        sizes = [class_values([c["name"], "Default"], rules) for c in rules["classes"]]
        rings = [(c["via_diameter"] - c["via_drill"]) / 2 for c in sizes]
        if any(abs(r - actual) < 0.002 for r in rings):
            return "rule_gap", "net-class via ring under the board minimum"
        return "router_defect", "via smaller than its net class"
    return "router_defect", kind


def _ceil(x: float) -> float:
    return math.ceil(x * 100 - 1e-9) / 100


def _matches(pattern: str, net: str) -> bool:
    """As KiCad matches a net-class pattern: the name itself, a wildcard with only ``*`` and
    ``?``, or a regular expression, each against the whole name."""
    glob = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
    if pattern == net or re.fullmatch(glob, net):
        return True
    try:
        return re.fullmatch(pattern, net) is not None
    except re.error:
        return False


def classes_of(net: str, rules: dict) -> list[str]:
    """The net classes of ``net``, the one that wins first (KiCad writes the highest priority
    as the lowest number), ``Default`` last."""
    rank = {c["name"]: c.get("priority", 0) for c in rules["classes"]}
    named = [*(rules.get("assignments") or {}).get(net, ()),
             *(p["netclass"] for p in rules["patterns"] if _matches(p["pattern"], net))]
    own = {c for c in named if c in rank and c != "Default"}
    return [*sorted(own, key=lambda c: (rank[c], c)), "Default"]


def class_values(names: list[str], rules: dict) -> dict:
    """What a net in the classes ``names`` gets: each field from the first that sets it."""
    by_name = {c["name"]: c for c in rules["classes"]}
    return {k: next((v for n in names if (v := by_name.get(n, {}).get(k)) is not None), kicad)
            for k, kicad in KICAD_CLASS.items()}


def _holders(held: list[dict], nets: list[str]) -> dict[str, dict]:
    """``{net: the class of the intent it is in}``."""
    return {n: c for c in reversed(held) for n in nets
            if n in (c.get("nets") or ()) or any(_matches(p, n) for p in c.get("patterns") or ())}


def rule_fix_intent(rules: dict, only: set[str] | None = None,
                    held: list[dict] | tuple = ()) -> dict:
    """The net classes that close the two expressible rule gaps: clearance up to the widest
    mask margin not above the cap (+ the mask web, + EPS), via ring up to the board minimum.
    One intent class per set of board classes (``only``: just these nets). No net gets a lower
    clearance than the board gives it.

    ``held``: the net classes the intent already has. A net can be in one intent class only,
    so a net of theirs is treated by a change to its class, and a new net joins the others."""
    margins = [rules["mask_margin"]] + [m for m in rules["local_margins"]
                                        if m <= LOCAL_MARGIN_CAP_MM]
    need_clr = _ceil(max(margins) + rules["mask_min_width"] + EPS_MM)
    holder, by_name = _holders(list(held), rules["nets"]), {c["name"]: c for c in held}
    out: dict[str, dict] = {}
    for net in rules["nets"]:
        if only is not None and net not in only:
            continue
        names, mine = classes_of(net, rules), holder.get(net)
        board = class_values(names, rules)
        has = board | {k: mine[f"{k}_mm"] for k in board
                       if mine and mine.get(f"{k}_mm") is not None}
        fix = {"clearance_mm": need_clr} if has["clearance"] < need_clr else {}
        need_dia = _ceil(has["via_drill"] + 2 * rules["min_annular"])
        # a class drill under the board's minimum hole is not a via to widen
        if has["via_diameter"] < need_dia and has["via_drill"] >= max(rules["min_hole"], EPS_MM):
            fix |= {"via_diameter_mm": need_dia, "via_drill_mm": has["via_drill"]}
        if not fix:
            continue
        if mine:
            entry = out.setdefault(mine["name"], {"name": mine["name"]})
        else:
            name = "_".join(names[:-1] or names) + "_fix"
            entry = out.setdefault(name, {
                "name": name, "nets": list((by_name.get(name) or {}).get("nets") or ())})
            entry["nets"] = sorted({*entry["nets"], net})
            if len(names) > 1:        # an intent class takes what it leaves out from Default
                fix = {f"{k}_mm": v for k, v in board.items()} | fix
        entry |= {k: max(v, entry.get(k, 0.0)) for k, v in fix.items()}
    for name, entry in out.items():
        same = [class_values(classes_of(n, rules), rules)["clearance"]
                for n, c in holder.items() if c["name"] == name]
        if "clearance_mm" in entry and same:
            entry["clearance_mm"] = max(entry["clearance_mm"], *same)
    return {"net_classes": list(out.values())}


def _signed_area(loop: list) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(loop, [*loop[1:], loop[0]],
                                                         strict=True)) / 2


def edge_strips(pcb: Path | str, band_mm: float, gap_mm: float) -> list[dict]:
    """Hard keep-outs ``band_mm`` wide along the inside of every board edge, cut-outs too,
    whatever the outline's shape. A pad whose centre a strip would close off opens a window
    ``gap_mm`` wider than itself; one that only reaches into it can be left the other way.

    Freerouting's own edge wall covers rectangular outlines only (#491). On a board with
    another outline strips like these took it from 18-29 edge errors to none."""
    from silkrein.core.copper_geometry import read_board_copper
    from silkrein.core.region_geometry import polygon_hits_rect
    from silkrein.route.autorouter.routability_locate import BoardGeometry
    loops = read_board_copper(pcb, max_err_mm=0.05).outline_loops
    geometry = BoardGeometry.load(pcb)
    pads = [(p["pos"], math.hypot(*p["half"]) if p["half"] else 0.5)
            for p in (geometry.pads if geometry else [])]
    if not loops or band_mm <= 0:
        return []
    out: list[dict] = []
    for loop in loops:
        # a loop inside an odd number of others is a cut-out; a second board is not
        depth = sum(polygon_hits_rect([other], (*loop[0], 0.0, 0.0))
                    for other in loops if other is not loop)
        # the inside of the board is left of an outer loop's edges, and right of a cut-out's
        side = (1 if _signed_area(loop) > 0 else -1) * (-1 if depth % 2 else 1)
        for a, b in zip(loop, [*loop[1:], loop[0]], strict=True):
            out += _side_strips(a, b, side, band_mm, gap_mm, pads, len(out))
    return out


def _side_strips(a, b, side: int, band: float, gap: float, pads: list, n: int) -> list[dict]:
    length = math.dist(a, b)
    if length < _MIN_STRIP_MM:
        return []
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = -uy * side, ux * side
    windows = []
    for (x, y), reach in pads:
        off = (x - a[0]) * nx + (y - a[1]) * ny
        if -gap < off < band + gap:
            along = (x - a[0]) * ux + (y - a[1]) * uy
            windows.append((along - reach - gap, along + reach + gap))
    spans, start = [], 0.0
    for lo, hi in sorted(windows):
        if min(lo, length) - start >= _MIN_STRIP_MM:
            spans.append((start, min(lo, length)))
        start = max(start, hi)
    if length - start >= _MIN_STRIP_MM:
        spans.append((start, length))
    out = []
    for lo, hi in spans:
        p, q = (a[0] + ux * lo, a[1] + uy * lo), (a[0] + ux * hi, a[1] + uy * hi)
        quad = [p, q, (q[0] + nx * band, q[1] + ny * band), (p[0] + nx * band, p[1] + ny * band)]
        out.append({"name": f"edge_{n + len(out)}", "layer": "*", "hard": True,
                    "polygon_mm": [[round(x, 3), round(y, 3)] for x, y in quad]})
    return out
