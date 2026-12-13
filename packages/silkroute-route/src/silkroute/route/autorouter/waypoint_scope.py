"""What a waypoint-steered route may touch, and what it says afterwards (SR-3259).

``route_through_waypoints`` autoroutes the whole board to steer a few nets. On
the paid ``rf_layout_rules`` run that meant: asked to route SWDIO and SWDCLK, it
also merged the RF_FEED / RF_ANT segments, laid a half-finished RESET_N track
ending in a dangling via, left a dead stub at each waypoint while reporting
``steered: true``, cut a GND stitching via off its pour, and answered
``ok: true, unconnected: 3`` with no "before" to read the 3 against.

Three things live here, each a pure function over board text or DRC reports:

* **scope** — :func:`drop_new_foreign_copper` takes out copper the router laid
  on a net nobody named, and :func:`other_nets_delta` is the census that proves
  every other net's copper is what the input had;
* **spurs** — :func:`waypoint_degree` tells a route THROUGH a waypoint from a
  dead-end stub TO it (the testpad is gone, so the stub connects nothing), and
  :func:`prune_spur` removes the stub;
* **verdict** — :func:`route_regressions` compares the before/after DRC by net
  rather than by count (SWDIO and SWDCLK closing while GND opened twice read
  3 -> 3), and lists the dangling tracks and vias the route added.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from .finish_adoption import _block_net, _copper_spans, _net_names

_NUM = r"(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)"
_POINT_TOL_MM = 0.01           # a track end "at" a point (FR rounds to 0.1 um)
_DANGLING_TYPES = ("track_dangling", "via_dangling")


# --- copper blocks -----------------------------------------------------------

def _kind(block: str) -> str:
    m = re.match(r"\((\w+)", block)
    return m.group(1) if m else ""


def _pt(block: str, key: str) -> tuple[float, float] | None:
    m = re.search(rf"\({key}\s+{_NUM}\s+{_NUM}", block)
    return (float(m.group(1)), float(m.group(2))) if m else None


def _layers(block: str) -> tuple[str, ...]:
    m = re.search(r"\(layers?\s+([^)]*)\)", block)
    return tuple(re.findall(r'"([^"]+)"', m.group(1))) if m else ()


def _geometry_key(block: str) -> tuple:
    """A copper block's geometry, free of uuid / lock flag / number formatting
    (pcbnew re-saves ``7.7000`` as ``7.7``) and of a segment's direction."""
    pts = sorted(tuple(round(v, 4) for v in p)
                 for key in ("start", "end", "at") if (p := _pt(block, key)))
    mid = _pt(block, "mid")
    sizes = tuple(round(float(m.group(1)), 4) for key in ("width", "size", "drill")
                  if (m := re.search(rf"\({key}\s+{_NUM}", block)))
    return (_kind(block), tuple(pts), mid and tuple(round(v, 4) for v in mid),
            sizes, tuple(sorted(_layers(block))))


def _copper(text: str) -> list[tuple[int, int, str, str]]:
    """``(start, end, net, block)`` of every top-level track, arc and via."""
    names = _net_names(text)
    return [(a, b, _block_net(text[a:b], names), text[a:b])
            for a, b in _copper_spans(text)]


def _without_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """``text`` minus ``spans``, each taken out with its own line."""
    out, pos = [], 0
    for a, b in sorted(spans):
        start = text.rfind("\n", 0, a) + 1
        if text[start:a].strip():          # something else shares the line
            start = a
        out.append(text[pos:start])
        pos = b + 1 if text[b:b + 1] == "\n" and start != a else b
    out.append(text[pos:])
    return "".join(out)


# --- scope -------------------------------------------------------------------

def foreign_census(text: str, nets: set[str]) -> Counter:
    """``Counter[(net, geometry)]`` over the copper of every net NOT in ``nets``."""
    return Counter((net, _geometry_key(block))
                   for _a, _b, net, block in _copper(text) if net not in nets)


def drop_new_foreign_copper(text: str, src_text: str,
                            nets: set[str]) -> tuple[str, dict[str, int]]:
    """Take out the tracks and vias on a net outside ``nets`` that ``src_text``
    (the input board) did not have — what the router laid for a net it was not
    asked to route. Returns ``(text, {net: blocks removed})``.

    Keyed on geometry, not on the lock flag or the uuid: a block the input
    carried is never removed, whatever the import did to its bookkeeping."""
    had = foreign_census(src_text, nets)
    spans, dropped = [], Counter()
    for a, b, net, block in _copper(text):
        if net in nets or _kind(block) == "arc":
            continue
        if (net, _geometry_key(block)) not in had:
            spans.append((a, b))
            dropped[net] += 1
    return (_without_spans(text, spans) if spans else text), dict(sorted(dropped.items()))


def other_nets_delta(src_text: str, out_text: str, nets: set[str]) -> dict[str, dict]:
    """``{net: {"removed": n, "added": n}}`` for every net outside ``nets``
    whose copper geometry differs between the input and the output. ``{}``
    is the proof that the route touched only the nets it was given."""
    before, after = foreign_census(src_text, nets), foreign_census(out_text, nets)
    out: dict[str, dict] = {}
    for (net, _key), n in (before - after).items():
        out.setdefault(net, {"removed": 0, "added": 0})["removed"] += n
    for (net, _key), n in (after - before).items():
        out.setdefault(net, {"removed": 0, "added": 0})["added"] += n
    return dict(sorted(out.items()))


# --- spurs -------------------------------------------------------------------

def _near(p, q, tol: float = _POINT_TOL_MM) -> bool:
    return math.hypot(p[0] - q[0], p[1] - q[1]) <= tol


def _interior(p, s, e, tol: float = _POINT_TOL_MM) -> bool:
    """``p`` lies on segment ``s``-``e``, away from both ends (a T-junction)."""
    if _near(p, s, tol) or _near(p, e, tol):
        return False
    dx, dy = e[0] - s[0], e[1] - s[1]
    l2 = dx * dx + dy * dy
    if l2 == 0.0:
        return False
    t = ((p[0] - s[0]) * dx + (p[1] - s[1]) * dy) / l2
    if not 0.0 < t < 1.0:
        return False
    return math.hypot(p[0] - (s[0] + t * dx), p[1] - (s[1] + t * dy)) <= tol


def _net_tracks(text: str, net: str):
    """``(segments, vias)`` of ``net``: segments as ``(a, b, start, end)`` with
    their span in ``text``, vias as points."""
    segs, vias = [], []
    for a, b, n, block in _copper(text):
        if n != net:
            continue
        if _kind(block) == "segment":
            s, e = _pt(block, "start"), _pt(block, "end")
            if s and e:
                segs.append((a, b, s, e))
        elif _kind(block) == "via" and (at := _pt(block, "at")):
            vias.append(at)
    return segs, vias


def waypoint_degree(text: str, net: str, x: float, y: float) -> dict:
    """How ``net``'s copper meets the point: ``ends`` track ends at it, a
    ``via`` on it, a track passing over it (``through_track``). ``spur`` is
    exactly one track end and nothing else — a stub that stops at the point."""
    p = (x, y)
    segs, vias = _net_tracks(text, net)
    ends = sum(_near(p, s) + _near(p, e) for _a, _b, s, e in segs)
    via = any(_near(p, v) for v in vias)
    over = any(_interior(p, s, e) for _a, _b, s, e in segs)
    return {"ends": ends, "via": via, "through_track": over,
            "spur": ends == 1 and not via and not over}


def prune_spur(text: str, net: str, x: float, y: float,
               pads: list[tuple[float, float, float]]) -> tuple[str, int]:
    """Remove the dead-end stub of ``net`` that stops at ``(x, y)``: the track
    ending there, then each track that removal leaves dead-ended, back to the
    first point where something else of the net is attached — another track
    end, a T onto a track, a via, or a pad (``pads``: ``(x, y, radius)`` of
    every pad on the board). Returns ``(text, segments removed)``."""
    p, removed = (x, y), 0
    for _ in range(64):
        segs, vias = _net_tracks(text, net)
        at_p = [s for s in segs if _near(p, s[2]) or _near(p, s[3])]
        blocked = (len(at_p) != 1 or any(_near(p, v) for v in vias)
                   or any(_interior(p, s, e) for _a, _b, s, e in segs)
                   or (removed and any(math.hypot(p[0] - px, p[1] - py) <= r
                                       for px, py, r in pads)))
        if blocked:
            break
        a, b, s, e = at_p[0]
        p = e if _near(p, s) else s
        text = _without_spans(text, [(a, b)])
        removed += 1
    return text, removed


def board_pads(text: str) -> list[tuple[float, float, float]]:
    """``(x, y, radius)`` of every pad, radius = half its longer side."""
    from silkroute.core.analysis.pdn_parse import _iter_pads, _loads_board_text
    return [(p.world_at[0], p.world_at[1], max(max(p.size_mm) / 2.0, _POINT_TOL_MM))
            for p in _iter_pads(_loads_board_text(text), None)]


def has_zone_on(text: str, net: str) -> bool:
    """Does ``net`` own a copper zone? Its tracks may then be joined by the
    fill, which :func:`prune_spur` cannot see — such a net is not pruned."""
    return any(re.search(r'\(net_name\s+"' + re.escape(net) + r'"\)', z)
               or re.search(r'\(net\s+"' + re.escape(net) + r'"\)', z[:400])
               for z in text.split("\n\t(zone")[1:])


# --- verdict -----------------------------------------------------------------

def _item_net(item: dict) -> str:
    m = re.search(r"\[([^\]]*)\]", str(item.get("description", "")))
    return m.group(1) if m else ""


def unconnected_by_net(report: dict | None) -> dict[str, int]:
    """Unconnected items of a kicad-cli DRC report, counted per net."""
    out: Counter = Counter()
    for u in ((report or {}).get("unconnected_items") or []):
        nets = [n for n in map(_item_net, u.get("items") or []) if n]
        out[nets[0] if nets else "?"] += 1
    return dict(sorted(out.items()))


def _dangling(report: dict | None) -> list[dict]:
    out = []
    for v in ((report or {}).get("violations") or []):
        if v.get("type") not in _DANGLING_TYPES:
            continue
        for it in (v.get("items") or [{}])[:1]:
            pos = it.get("pos") or {}
            out.append({"type": v["type"], "net": _item_net(it),
                        "description": it.get("description", ""),
                        "x": pos.get("x"), "y": pos.get("y")})
    return out


def route_regressions(before: dict | None, after: dict | None) -> dict[str, Any]:
    """What a route made worse, from its before/after DRC reports.

    ``unconnected_added_by_net`` is per net, so two nets closing while a third
    opens twice is still reported; ``dangling_added`` is each ``track_dangling``
    / ``via_dangling`` the input did not have. ``regressed`` is True when either
    is non-empty, and ``warnings`` says so in one line each."""
    ub, ua = unconnected_by_net(before), unconnected_by_net(after)
    added = {n: ua[n] - ub.get(n, 0) for n in ua if ua[n] > ub.get(n, 0)}
    db, da = _dangling(before), _dangling(after)
    seen = Counter((d["type"], d["description"], d["x"], d["y"]) for d in db)
    new_dangling = []
    for d in da:
        key = (d["type"], d["description"], d["x"], d["y"])
        if seen[key] > 0:
            seen[key] -= 1
        else:
            new_dangling.append(d)
    warnings = []
    if added:
        warnings.append(
            f"REGRESSION: the route left net(s) more unconnected than the input had — "
            f"{added} (unconnected items {sum(ub.values())} before, {sum(ua.values())} "
            "after). A net listed here that you did not route was cut off by the new "
            "copper (a stitching via walled off from its pour, typically); see "
            "unconnected_after_by_net")
    if new_dangling:
        warnings.append(
            f"REGRESSION: the route added {len(new_dangling)} dangling track/via(s) the "
            "input did not have — " + "; ".join(
                f"{d['description']} at ({d['x']}, {d['y']})" for d in new_dangling[:6])
            + (" …" if len(new_dangling) > 6 else "") + "; see dangling_added")
    return {
        "unconnected_before": sum(ub.values()), "unconnected_after": sum(ua.values()),
        "unconnected_before_by_net": ub, "unconnected_after_by_net": ua,
        "unconnected_added_by_net": dict(sorted(added.items())),
        "dangling_before": len(db), "dangling_after": len(da),
        "dangling_added": new_dangling,
        "regressed": bool(added or new_dangling), "warnings": warnings,
    }
