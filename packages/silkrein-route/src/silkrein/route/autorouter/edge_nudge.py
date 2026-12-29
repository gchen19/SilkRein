"""SR-2071 — move the few pieces of routed copper that sit inside the board-edge
clearance back out of it, instead of routing the whole board again.

Freerouting is not told ``copper_edge_clearance`` (:mod:`edge_keepout`), so an
unwalled route can leave a via or a track end a fraction of the rule from the
outline. The SR-1981 answer is a second full route behind an edge band, kept only
when strictly better — and on the rp2040 ``tools_3`` board that re-route trades
the 2 edge errors (one GND via and its 0.22 mm stub, 0.015 mm inside the rule)
for 2 open USB nets, a tie, so the board shipped with its edge errors.

The offending copper is local and named by DRC: each ``copper_edge_clearance``
violation carries the uuid of the track or via. :func:`nudge_off_edge` moves
exactly those points — a via centre, a track end — perpendicular to the edge
until the copper there clears the rule, and takes every other routed track end
and via at the same point with it, so nothing is disconnected. Nothing is
routed. The caller grades the result with a fresh DRC and keeps it only when it
is strictly better (:func:`nudge_is_better`); a nudge that runs a track into a
neighbour, or off its pad, is thrown away.

Any outline (:mod:`edge_outline` steps a point off a slanted edge or an arc, #491),
top-level ``(segment …)`` / ``(via …)`` only (Freerouting lays no arcs), and never
``locked`` copper or copper that was on the input board — that is the user's.
The input board's copper is found by geometry, not uuid
(:func:`input_copper_uuids`): KiCad's SES import deletes every unlocked track
and via and lays the session's wires back with fresh uuids (SR-2092).

Pure functions over board text and DRC reports.
"""
from __future__ import annotations

import re

from .edge_outline import CHORD_ERROR_MM, clear_point, track_distance

#: Extra distance (mm) past the rule a nudged point is given: KiCad reports and
#: compares at 0.1 µm, and a point clamped exactly onto the rule can read as
#: 0.4999.
NUDGE_SAFETY_MM = 0.002

#: A nudge longer than this is not a nudge: the copper is somewhere it was
#: routed to on purpose (an edge connector's escape), and dragging it across
#: the board would lay a track nobody routed. Left for the walled re-route.
MAX_NUDGE_MM = 1.0

_POINT_TOL_MM = 1e-4

_HEAD = re.compile(r"[ \t]?\((segment|via)(?![\w])")
_XY = re.compile(r"\((?P<tag>start|end|at)\s+(?P<x>[-\d.eE+]+)\s+(?P<y>[-\d.eE+]+)\)")
_UUID = re.compile(r'\(uuid\s+"?([0-9a-fA-F-]+)"?\)')
_HALF = re.compile(r"\((?:width|size)\s+([-\d.eE+]+)")
_LOCKED = re.compile(r"\blocked\b(?!\s+no)")
_LAYERS = re.compile(r'\(layers?((?:\s+"?[^\s()"]+"?)+)\s*\)')
_LAYER_NAME = re.compile(r'"?([^\s()"]+)"?')

#: Grid (mm) on which the input board's copper is matched in the routed board:
#: the SES round trip is exact at KiCad's 0.1 µm, so 1 µm is loose, not lossy.
_SHAPE_TOL_MM = 1e-3

_SHORTS = ("shorting_items", "tracks_crossing")


def edge_offender_uuids(report: dict | None) -> list[str]:
    """uuids of every item named by a ``copper_edge_clearance`` ERROR in a
    kicad-cli DRC report (the outline's own uuid included — it matches no
    copper)."""
    out: list[str] = []
    for v in ((report or {}).get("violations") or []):
        if v.get("type") != "copper_edge_clearance" or str(v.get("severity", "error")) != "error":
            continue
        for it in v.get("items") or []:
            u = it.get("uuid")
            if u and u not in out:
                out.append(u)
    return out


def _fmt(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _key(x: float, y: float) -> tuple[int, int]:
    return (round(x / _POINT_TOL_MM), round(y / _POINT_TOL_MM))


def _copper_blocks(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` character spans of every top-level ``(segment …)`` /
    ``(via …)`` block — top-level being at most one indent character deep, the
    way KiCad and our emitter both write them. A block ends where its
    parentheses balance, so the one-line and the one-atom-per-line dialects
    both parse."""
    spans, pos, n = [], 0, len(text)
    while pos < n:
        eol = text.find("\n", pos)
        eol = n if eol < 0 else eol
        if _HEAD.match(text, pos, eol):
            depth, i, in_str = 0, pos, False
            while i < n:
                ch = text[i]
                if ch == '"':
                    in_str = not in_str
                elif not in_str:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            break
                i += 1
            spans.append((pos, min(i + 1, n)))
            pos = min(i + 1, n)
            continue
        pos = eol + 1
    return spans


def _copper_items(pcb_text: str) -> list[dict]:
    """Every top-level track and via as ``{span, uuid, half, pts, locked,
    shape}`` — ``shape`` being what :func:`input_copper_uuids` matches on."""
    items = []
    for a, b in _copper_blocks(pcb_text):
        body = pcb_text[a:b]
        u = _UUID.search(body)
        half = _HALF.search(body)
        pts = [(p.group("tag"), float(p.group("x")), float(p.group("y")))
               for p in _XY.finditer(body)]
        if not pts or half is None:
            continue
        layer = _LAYERS.search(body)
        items.append({"span": (a, b), "uuid": u.group(1) if u else None,
                      "half": float(half.group(1)) / 2.0, "pts": pts,
                      "locked": bool(_LOCKED.search(body)),
                      "shape": (_HEAD.match(body).group(1),
                                tuple(_LAYER_NAME.findall(layer.group(1))) if layer else (),
                                round(float(half.group(1)) / _SHAPE_TOL_MM),
                                tuple(sorted((round(x / _SHAPE_TOL_MM), round(y / _SHAPE_TOL_MM))
                                             for _, x, y in pts)))})
    return items


def input_copper_uuids(routed_text: str, input_text: str) -> set[str]:
    """uuids of the copper in ``routed_text`` that was already on the input
    board ``input_text``: the same uuid, or the same kind, layer(s), width and
    points (to 1 µm).

    The uuid alone is not enough (SR-2092, measured on rp2040 ``blind_6``): the
    SES import (``pcbnew.ImportSpecctraSES``) deletes every UNLOCKED track and
    via on the board and lays the session's wires back with fresh uuids — 604
    of 604 unlocked items came back renamed, the one locked segment kept its
    uuid. A real Freerouting route of that board kept 1 uuid of 605; by shape
    592 of the 605 were found. Copper the router moved is not found by either
    test; by then it is the router's."""
    theirs = _copper_items(input_text)
    ids = {it["uuid"] for it in theirs if it["uuid"]}
    shapes = {it["shape"] for it in theirs}
    return {it["uuid"] for it in _copper_items(routed_text)
            if it["uuid"] and (it["uuid"] in ids or it["shape"] in shapes)}


def _apply_moves(pcb_text: str, items: list[dict], moves: dict) -> tuple[str, int]:
    """``pcb_text`` with every unlocked item's points rewritten per ``moves``
    (point key → new ``(x, y)``), and how many blocks changed."""
    out, last, n_items = [], 0, 0
    for it in items:
        if it["fixed"] or not any(_key(x, y) in moves for _, x, y in it["pts"]):
            continue
        a, b = it["span"]

        def repl(p: re.Match) -> str:
            to = moves.get(_key(float(p.group("x")), float(p.group("y"))))
            if to is None:
                return p.group(0)
            return f"({p.group('tag')} {_fmt(to[0])} {_fmt(to[1])})"

        out.append(pcb_text[last:a])
        out.append(_XY.sub(repl, pcb_text[a:b]))
        last = b
        n_items += 1
    out.append(pcb_text[last:])
    return "".join(out), n_items


def _clear_spot(x: float, y: float, inset: float, box, rings,
                reach: float) -> tuple[float, float] | None:
    """The nearest spot ``inset`` clear of the outline; ``None`` when there is none (beside
    ``rings``: none within ``reach``)."""
    if rings:
        return clear_point(rings, x, y, inset + CHORD_ERROR_MM, reach)
    x0, y0, x1, y1 = box
    if x1 - x0 <= 2 * inset or y1 - y0 <= 2 * inset:
        return None
    return min(max(x, x0 + inset), x1 - inset), min(max(y, y0 + inset), y1 - inset)


def _worse_items(items: list[dict], moves: dict, rings, rule_mm: float) -> list[dict]:
    """The moved tracks and vias that end nearer an edge than they were, and nearer than
    the rule. Both ends of a track can be clear while the copper between them lies on a
    slot, and KiCad counts one error for a track however far into the slot it is."""
    out = []
    for it in items:
        was = [(x, y) for _, x, y in it["pts"]]
        now = [moves.get(_key(*p), p) for p in was]
        if it["fixed"] or now == was:
            continue
        gap = track_distance(rings, now[0], now[-1])
        if gap < rule_mm + it["half"] and gap < track_distance(rings, was[0], was[-1]) - 1e-6:
            out.append(it)
    return out


def nudge_off_edge(pcb_text: str, uuids, outline_mm, rule_mm: float, *,
                   safety_mm: float = NUDGE_SAFETY_MM,
                   max_nudge_mm: float = MAX_NUDGE_MM,
                   protected=(), rings=None) -> tuple[str, dict]:
    """``(new_text, info)`` — ``pcb_text`` with the copper named by ``uuids``
    moved ``rule_mm`` clear of the rectangle ``outline_mm = (x0, y0, x1, y1)``, or
    of ``rings`` (:func:`.edge_keepout.board_rings`) when the board is not one or has
    a cut-out. A move that would bring copper nearer another edge is not made.

    For each named track or via, each of its points (track ends, via centre)
    is clamped into the outline inset by ``rule_mm + r + safety_mm``, where
    ``r`` is the largest half-width / radius of the routed copper meeting at
    that point; every unlocked track end and via at a moved point moves with
    it. ``protected`` uuids (the input board's copper,
    :func:`input_copper_uuids`) are held like ``locked`` copper: never moved,
    and a point they meet does not move. ``info``: ``moved``
    (``[{from, to, shift_mm, items}]``), ``n_items`` (blocks rewritten),
    ``skipped`` (``[{uuid, why}]`` — locked, on the input board, or further
    than ``max_nudge_mm`` from where it must be), ``not_copper`` (uuids that
    name no top-level track or via: the outline, a pad, a zone).
    The text is returned unchanged when nothing moves.
    """
    box = tuple(float(v) for v in outline_mm)
    wanted = set(uuids or [])
    items = _copper_items(pcb_text)
    held = set(protected or ())
    for it in items:
        it["fixed"] = it["locked"] or it["uuid"] in held
    at_point: dict[tuple[int, int], list[dict]] = {}
    for it in items:
        for _, x, y in it["pts"]:
            at_point.setdefault(_key(x, y), []).append(it)

    found = {it["uuid"] for it in items if it["uuid"] in wanted}
    moves: dict[tuple[int, int], tuple[float, float]] = {}
    moved, skipped = [], []
    for it in items:
        if it["uuid"] not in wanted:
            continue
        if it["fixed"]:
            skipped.append({"uuid": it["uuid"],
                            "why": "locked" if it["locked"] else "on the input board"})
            continue
        for _, x, y in it["pts"]:
            k = _key(x, y)
            if k in moves:
                continue
            here = at_point[k]
            if any(o["fixed"] for o in here):
                skipped.append({"uuid": it["uuid"], "why": (
                    "meets locked copper" if any(o["locked"] for o in here)
                    else "meets copper from the input board")})
                continue
            r = max(o["half"] for o in here)
            inset = float(rule_mm) + r + safety_mm
            spot = _clear_spot(x, y, inset, box, rings, max_nudge_mm)
            if spot is None:
                skipped.append({"uuid": it["uuid"], "why": (
                    f"no clear spot within {max_nudge_mm:g} mm" if rings else "outline too small")})
                continue
            nx, ny = spot
            shift = ((nx - x) ** 2 + (ny - y) ** 2) ** 0.5
            if shift <= 1e-9:
                continue
            if shift > max_nudge_mm:
                skipped.append({"uuid": it["uuid"],
                                "why": f"{shift:.3f} mm from clear (> {max_nudge_mm:g})"})
                continue
            moves[k] = (nx, ny)
            moved.append({"from": (x, y), "to": (round(nx, 6), round(ny, 6)),
                          "shift_mm": round(shift, 6),
                          "items": sorted({o["uuid"] or "?" for o in here})})

    while rings and (worse := _worse_items(items, moves, rings, float(rule_mm))):
        for it in worse:
            skipped.append({"uuid": it["uuid"], "why": "the move brings it nearer another edge"})
            for _, x, y in it["pts"]:
                moves.pop(_key(x, y), None)
        moved = [m for m in moved if _key(*m["from"]) in moves]

    info = {"moved": moved, "n_items": 0, "skipped": skipped,
            "not_copper": sorted(wanted - found)}
    if not moves:
        return pcb_text, info

    text, info["n_items"] = _apply_moves(pcb_text, items, moves)
    return text, info


def nudge_is_better(before: dict, after: dict) -> tuple[bool, str]:
    """``(keep, why)`` — whether the nudged board replaces the routed one.

    ``before`` / ``after`` are graded route results (``drc_errors_by_type``,
    ``unconnected_after``). Kept only when it has fewer
    ``copper_edge_clearance`` errors, no more unconnected items, and no DRC
    error type the routed board has fewer of — a nudge may not buy the edge
    rule with a clearance error or a short.
    """
    a, b = before.get("drc_errors_by_type"), after.get("drc_errors_by_type")
    if a is None or b is None:
        return False, "a board was not graded"
    ua, ub = int(before.get("unconnected_after") or 0), int(after.get("unconnected_after") or 0)
    ea, eb = a.get("copper_edge_clearance", 0), b.get("copper_edge_clearance", 0)
    tail = (f"copper_edge_clearance {ea} -> {eb}, unconnected {ua} -> {ub}, "
            f"DRC errors {sum(a.values())} -> {sum(b.values())}")
    worse = {t: (a.get(t, 0), n) for t, n in b.items() if n > a.get(t, 0)}
    if worse:
        return False, f"the nudge added errors {worse} ({tail})"
    if ub > ua:
        return False, f"the nudge opened a connection ({tail})"
    if eb >= ea:
        return False, f"the nudge cleared nothing ({tail})"
    return True, tail


def added_shorts(result: dict) -> dict[str, int]:
    """``shorting_items`` / ``tracks_crossing`` errors a route ADDED, by type
    (empty when none, or when the route was not graded)."""
    added = result.get("drc_errors_added_by_type") or {}
    return {t: int(added[t]) for t in _SHORTS if added.get(t)}


_NET_IN_DESC = re.compile(r"\[([^\]]+)\]")


def self_short_report(result: dict) -> dict | None:
    """``{added, nets, pairs, warning}`` when a graded route ADDED
    ``shorting_items`` / ``tracks_crossing`` errors, else ``None``.

    SR-2071: Freerouting 2.2.4 can write two nets across each other in its own
    ``.ses`` (rp2040 ``tools_3`` behind a 0.5 mm edge band: CC1 over
    USB_CONN_DM, 9 mm from any band). Nothing downstream repairs that, and a
    board with a short is not a board with a DRC nit — so it is named, with
    the nets, at the top of the result instead of inside a count.
    """
    added = added_shorts(result)
    if not added:
        return None
    pairs: list[list[str]] = []
    for v in ((result.get("drc_after") or {}).get("violations") or []):
        if v.get("type") not in _SHORTS or str(v.get("severity", "error")) != "error":
            continue
        nets = sorted({m.group(1) for it in v.get("items") or []
                       for m in [_NET_IN_DESC.search(it.get("description") or "")] if m})
        if nets and nets not in pairs:
            pairs.append(nets)
    nets = sorted({n for pr in pairs for n in pr})
    return {
        "added": added, "nets": nets, "pairs": pairs,
        "warning": (f"ROUTER SELF-SHORT: this route added {added} — the routed board "
                    f"shorts {' / '.join(' x '.join(pr) for pr in pairs) or 'nets'}"
                    ". Do not fabricate it. Rip up those nets (delete_tracks(nets=[…])) "
                    "and route them again, or route with a different "
                    "board_edge_clearance_mm."),
    }
