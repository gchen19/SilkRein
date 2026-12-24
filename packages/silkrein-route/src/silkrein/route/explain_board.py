"""What KiCad finds wrong with a routed board, read into nets and places (#143).

:func:`new_problems` grades a routed board against the board it was routed from. The rest
turns a DRC item, which is a line of text and one point, into a net of the board and the spot
where the copper is: KiCad gives a track by its start, wherever along it the gap or the error
is.
"""
from __future__ import annotations

import contextlib
import math
import re
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

#: Between brackets, up to the LAST one: a bus net is called ``D[0]``.
_NET = re.compile(r"\[(.*)\]")
#: KiCad calls a routed arc "Track (arc)"; "Arc" is a drawing.
_COPPER = re.compile(r"(Track|Via|(\w+ )?pad )", re.IGNORECASE)
#: What DRC gives a net, "<no net>" too; a drawing on a mask layer has none.
_HAS_NET = re.compile(r"(Track|Via|Zone|(\w+ )?pad )|\[.*\]", re.IGNORECASE)
_RULES = (".kicad_pro", ".kicad_dru")
#: A pad this far outside its pour's outline still counts as in it.
POUR_REACH_MM = 0.25
#: How a board file spells characters a net name may hold; DRC prints the plain ones.
_SPELT = {"slash": "/", "backslash": "\\", "dblquote": '"', "quote": "'", "lt": "<", "gt": ">",
          "bar": "|", "colon": ":", "brace": "{", "space": " ", "tab": "\t", "return": "\n"}


class DrcFailedError(RuntimeError):
    """KiCad gave no DRC report, so nothing is known about the board."""

    def __init__(self, pcb: Path, why: str):
        super().__init__(f"KiCad could not check {pcb.name}: {why}")


@contextlib.contextmanager
def staged(pcb: Path, rules_of: Path):
    """A throw-away copy of ``pcb`` under exactly the rules of ``rules_of``. The project beside
    a routed board may be missing, or hold rules an intent changed."""
    with tempfile.TemporaryDirectory(prefix="silkrein_explain_") as td:
        copy = Path(td) / pcb.name
        shutil.copy2(pcb, copy)
        for suffix in _RULES:
            if rules_of.with_suffix(suffix).is_file():
                shutil.copy2(rules_of.with_suffix(suffix), copy.with_suffix(suffix))
        yield copy


def _report(pcb: Path, rules_of: Path, cli, *, refill: bool) -> dict:
    from silkrein.core.drc import DRC_COULD_NOT_RUN
    with staged(pcb, rules_of) as copy:
        try:
            res = cli.drc(copy, report_path=copy.with_suffix(".drc.json"), rules_from=rules_of,
                          schematic_parity=False, refill_zones=refill)
        except DRC_COULD_NOT_RUN as exc:
            raise DrcFailedError(pcb, str(exc)) from exc
    if res.report is None:
        said = str(getattr(res, "stderr", "") or "").strip()[-300:]
        raise DrcFailedError(pcb, said or "it wrote no report and said nothing")
    return res.report


def _by_opening(violations: list[dict]) -> tuple[dict[str, dict[str, dict]], list[dict]]:
    """``({a mask opening drawn on the board: {net: its bridge}}, every other violation)``."""
    openings: dict[str, dict[str, dict]] = defaultdict(dict)
    rest = []
    for v in violations:
        items = v.get("items") or []
        drawn = [i for i in items if not _HAS_NET.search(str(i.get("description", "")))]
        if v["type"] != "solder_mask_bridge" or len(drawn) != 1 or len(items) < 2:
            rest.append(v)
            continue
        other = next(i for i in items if i is not drawn[0])
        net = (_NET.search(str(other.get("description", ""))) or [None, ""])[1]
        key = other["uuid"] if net in ("", "<no net>") else net
        openings[drawn[0]["uuid"]].setdefault(key, v)
    return openings, rest


def _new_errors(had: list[dict], has: list[dict]) -> tuple[list[dict], list[dict]]:
    """``(new, all)`` errors of the routed board that are the route's.

    Of the nets that meet in one drawn mask opening KiCad reports every net but the first it
    came to, and which one that is changes from run to run. How many it reports does not, so
    an opening has as many new bridges as it has more nets now, one row per net. The pads in
    it count for that, and a row may name a pad instead of the track beside it."""
    from silkrein.core.drc_delta import match_violations

    from .autorouter.route_verdict import is_routing_error
    (before, had), (after, has) = _by_opening(had), _by_opening(has)
    bridges = []
    for opening, nets in after.items():
        old = before.get(opening) or {}
        likely = sorted(nets, key=lambda n: (n in old, not any(
            str(i.get("description", "")).startswith(("Track", "Via"))
            for i in nets[n]["items"]), n))
        bridges += [nets[n] for n in likely[:max(0, len(nets) - len(old))]]
    had, has = ([v for v in vs if is_routing_error(v)] for vs in (had, has))
    return match_violations(had, has).added + bridges, has + bridges


def new_problems(before: Path, pcb: Path, cli) -> tuple[list[dict], list[dict], dict]:
    """``(new errors, opens, all errors by type)`` of ``pcb`` under ``before``'s rules, the
    same errors ``autoroute``'s verdict counts. ``before`` is graded with its pours filled in
    memory: what the pour breaks by itself (a starved thermal) is not the route's error.
    Raises :class:`DrcFailedError` when either board could not be graded."""
    reports = [_report(before, before, cli, refill=True), _report(pcb, before, cli, refill=False)]
    added, errors = _new_errors(*([v for v in r.get("violations") or []
                                   if v.get("severity", "error") == "error"] for r in reports))
    by_type: dict[str, int] = defaultdict(int)
    for v in errors:
        by_type[v["type"]] += 1
    return added, list(reports[1].get("unconnected_items") or []), dict(by_type)


# --- nets ------------------------------------------------------------------------------------

def net_table(names) -> dict[str, str]:
    """``{the name DRC prints: the name the board file holds}``."""
    return {re.sub(r"\{(\w+)\}", lambda m: _SPELT.get(m[1], m[0]), n): n for n in names}


def nets_of(v: dict, table: dict[str, str]) -> list[str]:
    """The nets a DRC row's items carry, as the board file spells them."""
    found = (_NET.search(str(i.get("description", ""))) for i in v.get("items") or [])
    return sorted({table.get(m[1], m[1]) for m in found if m and m[1] not in ("", "<no net>")})


# --- places ----------------------------------------------------------------------------------

def _along(p, a, b) -> tuple[float, float]:
    """The point of segment ``a``-``b`` nearest to ``p``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = 0.0 if not size else min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size))
    return a[0] + t * dx, a[1] + t * dy


def _crossing(s, t) -> tuple[float, float] | None:
    (a, b), (c, d) = s, t
    r, q = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1])
    det = r[0] * q[1] - r[1] * q[0]
    if abs(det) < 1e-12:
        return None
    u = ((c[0] - a[0]) * q[1] - (c[1] - a[1]) * q[0]) / det
    w = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / det
    return (a[0] + u * r[0], a[1] + u * r[1]) if 0 <= u <= 1 and 0 <= w <= 1 else None


def _nearest(s, t) -> tuple[tuple, tuple]:
    """The nearest points of two segments (a point is a segment of no length)."""
    if (x := _crossing(s, t)) is not None:
        return x, x
    pairs = [(p, _along(p, *t)) for p in s] + [(_along(p, *s), p) for p in t]
    return min(pairs, key=lambda pq: math.dist(*pq))


def _shape(item: dict, net: str, geometry) -> tuple[tuple, tuple]:
    """An item as a segment: a track by its two ends, anything else by its position."""
    p = (float(item["pos"]["x"]), float(item["pos"]["y"]))
    text = str(item.get("description", ""))
    if geometry is not None and text.startswith("Track"):
        ends = [(tuple(t["a"]), tuple(t["b"])) for t in geometry.tracks
                if t["net"] == net and min(math.dist(p, t["a"]), math.dist(p, t["b"])) < 0.002]
        # tracks that meet share the point; KiCad prints the length of the one it means. Its
        # layer is no help: DRC prints the name the user gave the layer
        m = re.search(r"length ([\d.]+)", text)
        said = float(m[1]) if m else 0.0
        if ends:
            return min(ends, key=lambda ab: abs(math.dist(*ab) - said))
    return p, p


def places_of(v: dict, table: dict[str, str], geometry,
              edges: list | tuple = ()) -> list[tuple[float, float]]:
    """Where the items of a DRC row come nearest to each other. A zone's own position is a
    corner of its outline, and a drawn line's is its start: neither says where, so a zone is
    left out, and so is a drawing beside copper. ``edges``: the sides of the board outline,
    for an error that is about them."""
    items = [i for i in v.get("items") or [] if "x" in (i.get("pos") or {})
             and not str(i.get("description", "")).startswith("Zone")]
    items = [i for i in items if _COPPER.match(str(i.get("description", "")))] or items
    shapes = [_shape(i, (nets_of({"items": [i]}, table) or [""])[0], geometry) for i in items]
    if v.get("type") == "copper_edge_clearance" and edges and shapes:
        points = [min((_nearest(shapes[0], e) for e in edges), key=lambda pq: math.dist(*pq))[0]]
    else:
        points = _nearest(*shapes[:2]) if len(shapes) > 1 else [s[0] for s in shapes]
    return [(round(x, 3), round(y, 3)) for x, y in points]


def outline_sides(pcb: Path) -> list[tuple]:
    from silkrein.core.copper_geometry import read_board_copper
    return [(tuple(a), tuple(b)) for loop in read_board_copper(pcb, max_err_mm=0.05).outline_loops
            for a, b in zip(loop, [*loop[1:], loop[0]], strict=True)]


def to_polygon(p, ring) -> float:
    """mm from ``p`` to the polygon; 0 inside."""
    from silkrein.core.region_geometry import point_segment_distance, polygon_hits_rect
    if polygon_hits_rect([ring], (p[0], p[1], 0.0, 0.0)):
        return 0.0
    return min(point_segment_distance(p, a, b)
               for a, b in zip(ring, [*ring[1:], ring[0]], strict=True))


def pour_outlines(pcb: Path) -> dict[str, list]:
    """``{net: [outline of each of its zones]}``."""
    from silkrein.core.analysis.pdn_parse import _parse_pcb
    doc = _parse_pcb(pcb)
    out: dict[str, list] = defaultdict(list)
    for z in doc["zones"]:
        if len(z.outline) > 2 and doc["net_names"].get(z.net_id):
            out[doc["net_names"][z.net_id]].append([tuple(p) for p in z.outline])
    return dict(out)


def in_pour(points, outlines: list) -> bool:
    """Every point lies in the outline of one of the net's zones, on whatever layer."""
    return bool(outlines) and all(
        any(to_polygon(p, ring) <= POUR_REACH_MM for ring in outlines) for p in points)
