"""Draw the RF line of a planned front end as locked, straight tracks, and its grounds.

An autorouter gets a net class width but no reason to go straight, and the
antenna's feed has to cross a keepout that only the feed net may enter. The plan
from :func:`~silkrein.authoring.authoring.rf_frontend.plan_rf_frontend` already
knows the line, pad by pad, so :func:`route_rf_chain` writes it before the
autorouter runs. Every point is checked against the board first: a part that is
no longer where the plan put it refuses the call instead of drawing a stray track.
The vias that ground the shunt parts and the radio are :mod:`.rf_frontend_ground`.
"""
from __future__ import annotations

import math
import uuid
from itertools import pairwise
from pathlib import Path

from silkrein.core.authoring.pad_holes import BoardHoles, misfit_text

from .rf_frontend_ground import seat_ground, segment_gap, via_rule

_LAYER = "F.Cu"
_ON_PAD_MM = 0.02
_NS = uuid.UUID("7d0b7a4e-52b0-4c55-9a55-4e1f6a0c2b10")


def _error(msg: str) -> dict:
    return {"ok": False, "error": msg}


def _number(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _points_ok(points) -> bool:
    return (isinstance(points, list | tuple) and len(points) >= 2
            and all(isinstance(p, list | tuple) and len(p) == 2 and all(map(_number, p))
                    for p in points))


def _lines_of(plan: dict) -> list[dict]:
    lines = plan.get("lines") if isinstance(plan, dict) else None
    if not isinstance(lines, list) or not lines or not all(
            isinstance(ln, dict) and isinstance(ln.get("net"), str) and _points_ok(ln.get("points"))
            for ln in lines):
        msg = "plan must be the 'plan' block plan_rf_frontend returned (it holds 'lines')"
        raise ValueError(msg)
    return lines


def _segment_rect(a, b, width: float) -> tuple:
    h = width / 2.0
    return (min(a[0], b[0]) - h, min(a[1], b[1]) - h, max(a[0], b[0]) + h, max(a[1], b[1]) + h)


def _rect_gap(a, b) -> float:
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return math.hypot(dx, dy)


class _Pads:
    """The board's front-side pads with their nets, as rectangles."""

    def __init__(self, pcb_path: Path) -> None:
        from silkrein.analysis.analysis.pdn import _parse_pcb
        from silkrein.core.analysis.pdn_parse import pad_rect_of
        pcb = self.pcb = _parse_pcb(pcb_path)
        self.names = pcb["net_names"]
        self.rows = [(ref, num, self.names.get(p.net_id), p.world_at, pad_rect_of(p).aabb())
                     for (ref, num), p in pcb["pads"].items()
                     if _LAYER in p.layers or "*.Cu" in p.layers]
        self.routed = {self.names.get(t.net_id) for t in pcb["tracks"]}
        # what an earlier route left on this layer: (net, what, its path, half its width)
        self.copper = [(self.names.get(t.net_id), "a track", t.path(), t.width_mm / 2.0)
                       for t in pcb["tracks"] if t.layer == _LAYER]
        self.copper += [(self.names.get(v.net_id), "a via", [v.at, v.at], v.size_mm / 2.0)
                        for v in pcb["vias"]]

    def at(self, net: str, point) -> tuple | None:
        return next((r for r in self.rows if r[2] == net
                     and math.dist(r[3], point) <= _ON_PAD_MM), None)

    def nearest_other(self, net: str, rect) -> tuple[float, str]:
        return min(((_rect_gap(rect, box), f"{ref}.{num}")
                    for ref, num, n, _at, box in self.rows if n != net),
                   default=(math.inf, ""))


    def crossed(self, net: str, a, b, width: float) -> str | None:
        """What other net's track or via the run ``a``-``b`` would touch."""
        for other, what, path, half in self.copper:
            if other != net and any(segment_gap(a, b, p, q) <= width / 2.0 + half
                                    for p, q in pairwise(path)):
                return f"{what} of net {other!r}"
        return None


def _check_points(pads: _Pads, lines: list[dict]) -> None:
    """Both ends of every line, and all but its bend, are pads of its net."""
    for ln in lines:
        net, pts = ln["net"], ln["points"]
        off = [p for p in pts if pads.at(net, p) is None]
        if len(off) > 1 or (off and off[0] in (pts[0], pts[-1])):
            msg = (f"net {net!r}: no pad of that net at {off}; the board is not laid out as "
                   "the plan says, so plan it again or rebuild it from the planned spec")
            raise ValueError(msg)
        for a, b in pairwise(pts):
            if min(abs(a[0] - b[0]), abs(a[1] - b[1])) > 1e-3:
                msg = f"net {net!r}: {a} to {b} is not a horizontal or vertical run"
                raise ValueError(msg)


def _pin_width(pads: _Pads, line: dict, width: float) -> float:
    """The line no wider than the narrowest pad it lands on, measured across it.

    Only the ANT-pin net needs this: a fine-pitch radio pad is narrower than a
    50 ohm line, and a full-width track there would crowd the pins beside it."""
    pts = line["points"]
    axis = 1 if abs(pts[0][1] - pts[-1][1]) < 1e-3 else 0
    across = [box[2 + axis] - box[axis] for *_x, box in
              (r for r in (pads.at(line["net"], p) for p in pts) if r is not None)]
    return round(min([width, *across]), 4)


def _net_field(text: str, net: str) -> str:
    """``(net 3)`` on a board with a net table, ``(net "RF")`` on one without."""
    from silkrein.core import sexpr
    for row in sexpr.find_all(sexpr.loads(text), "net"):
        if len(row) >= 3 and str(row[2]) == net:
            return f"(net {row[1]})"
    return f"(net {sexpr.quote(net)})"


def route_rf_chain(pcb_path: str, plan: dict, width_mm: float | None = None,
                   out_path: str | None = None, ground_vias: bool = True) -> dict:
    """Draws the planned RF line and its ground vias on the board, locked, before autoroute.

    ``plan`` is the ``plan`` block ``plan_rf_frontend`` returned and ``pcb_path``
    the board ``build_project`` made from its spec. Run it before ``autoroute``,
    which then works around the locked line. ``width_mm`` defaults to the plan's
    solved width of each net; the net at the radio's ANT pin is held to the pin's own width.
    Writes in place unless ``out_path`` is given (no project file is copied).

    ``ground_vias`` also seats a via beside each shunt part's and connector's
    ground pad, a grid of vias in the radio's exposed pad (via in pad: have them
    filled or tented) and a stub from its ground pins to that pad. Left to an
    autorouter these are millimetres of thin track, which DRC passes and which
    is as many nanohenries as the matching parts. The board needs a ground plane
    for them to land on.

    Returns ``{ok, pcb, tracks, nets, length_mm, widths_mm, min_clearance_mm,
    nearest_pad, ground_vias, warnings}``; a pad with no room for a via is named
    in ``warnings``. Refuses, writing nothing, when a pad is not where the plan
    put it, a net already has tracks, or a track would touch another net's pad,
    track or via.
    Everything else is the autorouter's. Run DRC afterwards.
    """
    try:
        return _route(Path(pcb_path), plan, width_mm, Path(out_path or pcb_path),
                      ground_vias=ground_vias)
    except (ValueError, OSError) as exc:
        return _error(str(exc))


def _ground_rows(pcb_path: Path, pads: _Pads, plan: dict, runs: list[tuple],
                 text: str) -> tuple[list[str], int, list[str], list[dict]]:
    """``(file rows, number of vias, warnings, sites refused beside a pad's hole)``."""
    if not isinstance(plan.get("ground"), dict):
        why = "the plan has no 'ground' block, so no ground via was seated: plan again"
        return [], 0, [why], []
    rule = via_rule(pcb_path)
    try:
        seats = seat_ground(pads.pcb, plan, runs, rule, BoardHoles(pcb_path))
    except (KeyError, TypeError) as exc:
        msg = f"the plan's 'ground' block is not the one plan_rf_frontend wrote ({exc!r})"
        raise ValueError(msg) from exc
    warnings = []
    if seats.missing:
        warnings.append(f"no room for a ground via at {', '.join(seats.missing)}: seat one by "
                        "hand as close to the pad as it goes")
    if seats.refused:
        first = seats.refused[0]
        warnings.append(f"{len(seats.refused)} ground via or stub site(s) refused beside a pad's "
                        f"hole, the first for {first['pad']}: {misfit_text(first)}")
    planes = [z for z in pads.pcb["zones"] if {pads.names.get(z.net_id)} & {
        n for n, _ in seats.vias}]
    if seats.vias and not planes:
        warnings.append("the board has no ground pour, so the ground vias lead nowhere yet")
    rows = [_segment(net, a, b, w, _net_field(text, net)) for net, a, b, w in seats.stubs]
    for net, at in seats.vias:
        uid = uuid.uuid5(_NS, f"via:{net}:{at}")
        rows.append(f'\t(via (at {at[0]} {at[1]}) (size {rule[0]:g}) (drill {rule[1]:g}) '
                    f'(layers "F.Cu" "B.Cu") (locked yes) {_net_field(text, net)} '
                    f'(uuid "{uid}"))')
    return rows, len(seats.vias), warnings, seats.refused


def _segment(net: str, a, b, w: float, field: str) -> str:
    uid = uuid.uuid5(_NS, f"{net}:{a}:{b}:{w}")
    return (f"\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {w}) "
            f'(locked yes) (layer "{_LAYER}") {field} (uuid "{uid}"))')


def _route(pcb_path: Path, plan: dict, width_mm: float | None, out: Path, *,
           ground_vias: bool) -> dict:
    lines = _lines_of(plan)
    solved = plan.get("line") or {}
    width = width_mm if width_mm is not None else solved.get("width_mm")
    own = (solved.get("widths_mm") or {}) if width_mm is None else {}
    if not all(_number(w) and 0 < w < 10 for w in (width, *own.values())):
        return _error(f"width_mm must be a width in mm, got {width!r}; the plan solved none")
    pads = _Pads(pcb_path)
    _check_points(pads, lines)
    routed = sorted({ln["net"] for ln in lines} & pads.routed)
    if routed:
        return _error(f"{routed} already have tracks; remove them before drawing the line")
    text = pcb_path.read_text(encoding="utf-8")
    pin_net = (plan.get("chain") or {}).get("nets", [None])[0]
    runs, widths, length, worst = [], {}, 0.0, (math.inf, "")
    for ln in lines:
        net, pts = ln["net"], ln["points"]
        w = float(own.get(net, width))
        if net == pin_net:
            w = _pin_width(pads, ln, w)
        widths[net] = w
        for a, b in pairwise(pts):
            worst = min(worst, pads.nearest_other(net, _segment_rect(a, b, w)))
            hit = pads.crossed(net, a, b, w)
            if hit:
                return _error(f"the {net!r} line would touch {hit}; draw it before autoroute")
            length += math.dist(a, b)
            runs.append((net, tuple(a), tuple(b), w))
    if worst[0] <= 0.0:
        return _error(f"a {w:g} mm line would touch pad {worst[1]} of another net")
    ground, vias, warnings, refused = (_ground_rows(pcb_path, pads, plan, runs, text)
                                       if ground_vias else ([], 0, [], []))
    rows = [*(_segment(*run, _net_field(text, run[0])) for run in runs), *ground]
    head, _, _tail = text.rstrip().rpartition(")")
    out.write_text(head.rstrip("\n") + "\n" + "\n".join(rows) + "\n)\n", encoding="utf-8")
    return {"ok": True, "pcb": str(out), "tracks": len(runs), "nets": sorted(widths),
            "length_mm": round(length, 2), "widths_mm": widths,
            "min_clearance_mm": round(worst[0], 3), "nearest_pad": worst[1],
            "ground_vias": vias, "warnings": warnings,
            **({"refused_for_hole_room": refused} if refused else {})}
