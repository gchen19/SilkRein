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
from collections import Counter, defaultdict
from pathlib import Path

from .mask_bridges import by_opening, new_bridges

#: Between brackets, up to the LAST one: a bus net is called ``D[0]``.
_NET = re.compile(r"\[(.*)\]")
#: KiCad calls a routed arc "Track (arc)"; "Arc" is a drawing.
_COPPER = re.compile(r"(Track|Via|(\w+ )?pad )", re.IGNORECASE)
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


def new_problems(before: Path, pcb: Path, cli, *,
                 refill: bool = False) -> tuple[list[dict], list[dict], dict]:
    """``(new errors, opens, all errors by type)`` of ``pcb`` under ``before``'s rules, the
    same errors ``autoroute``'s verdict counts, and every net the route brought into a mask
    opening drawn on the board (:mod:`.mask_bridges`). ``before`` is graded with its pours
    filled in memory: what the pour breaks by itself (a starved thermal) is not the route's
    error. ``refill`` does the same to ``pcb``, for one whose stored pours may be old. Raises
    :class:`DrcFailedError` when either board could not be graded."""
    from silkrein.core.drc_delta import match_violations

    from .autorouter.route_verdict import is_routing_error
    reports = [_report(before, before, cli, refill=True), _report(pcb, before, cli, refill=refill)]
    had, has = ([v for v in r.get("violations") or [] if v.get("severity", "error") == "error"]
                for r in reports)
    (openings_had, had_rest), (openings_has, has_rest) = by_opening(had), by_opening(has)
    bridges = new_bridges(openings_had, openings_has, before, pcb)
    added = match_violations(*([v for v in vs if is_routing_error(v)]
                               for vs in (had_rest, has_rest))).added + bridges
    counted = [v for v in has if is_routing_error(v)]
    counted += [v for v in bridges if not any(v is c for c in counted)]
    # one the user has excluded in KiCad is still listed, and is not for a router to close
    opens = [v for v in reports[1].get("unconnected_items") or [] if not v.get("excluded")]
    return (added, opens,
            dict(Counter(v["type"] for v in counted)))


# --- nets ------------------------------------------------------------------------------------

def as_printed(name: str) -> str:
    """``name`` as DRC prints it: the board file spells ``/`` in a net name ``{slash}``."""
    return re.sub(r"\{(\w+)\}", lambda m: _SPELT.get(m[1], m[0]), name)


def net_table(names) -> dict[str, str]:
    """``{the name DRC prints: the name the board file holds}``."""
    return {as_printed(n): n for n in names}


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


def pour_outlines(pcb: Path, layer: str | None = None) -> dict[str, list]:
    """``{net: [outline of each of its zones]}``, of those on ``layer`` when one is given."""
    from silkrein.core.analysis.pdn_parse import _parse_pcb
    doc = _parse_pcb(pcb)
    out: dict[str, list] = defaultdict(list)
    for z in doc["zones"]:
        if len(z.outline) > 2 and doc["net_names"].get(z.net_id) and (
                layer is None or layer in z.layers):
            out[doc["net_names"][z.net_id]].append([tuple(p) for p in z.outline])
    return dict(out)


def in_pour(points, outlines: list) -> bool:
    """Every point lies in the outline of one of the net's zones, on whatever layer."""
    return bool(outlines) and all(
        any(to_polygon(p, ring) <= POUR_REACH_MM for ring in outlines) for p in points)
