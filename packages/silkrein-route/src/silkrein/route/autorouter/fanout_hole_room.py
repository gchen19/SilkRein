"""#904 — a dogbone via the perimeter fanout placed, against the holes KiCad's DRC checks.

``qfp_dogbone_fanout.py`` knows one hole rule, hole to hole, and takes 5 % less than the figure
it is given. The board's figure is passed so that it looks for another site
(:func:`tool_hole_to_hole_mm`), and what it returns is judged here: against every pad's hole
and the copper round it, and against the holes of the other vias. A dogbone that does not fit
is left out, stub and via, and the router escapes that pad itself.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.core.authoring.pad_holes import BoardHoles, misfit, misfit_text, read_hole_floors

#: The share of a distance the tool lets go (its ``_MARGIN``).
_TOOL_SLACK = 0.05
_SAME_MM = 1e-3


def tool_hole_to_hole_mm(pcb: Path | str) -> float:
    """What to ask the tool for so that it keeps the board's hole-to-hole distance."""
    return round(read_hole_floors(pcb)["min_hole_to_hole"] / (1.0 - _TOOL_SLACK), 6)


def _at_end(seg: dict, at) -> bool:
    return any(math.dist(seg[end], at) <= _SAME_MM for end in ("start", "end"))


def _via_bad(v: dict, holes: BoardHoles, clearance: float, others: list[dict]) -> dict | None:
    at, size, drill = v["at"], v["size"], v["drill"]
    worst = holes.via(v["net"], at, size, drill)
    for p in holes.pads:
        if p.kind != "np_thru_hole" and not (p.net and p.net == v["net"]):
            worst = misfit(worst, "clearance", clearance, p.copper_gap(*at) - size / 2, p.name)
    for o in others:
        worst = misfit(worst, "min_hole_to_hole", holes.floors["min_hole_to_hole"],
                       math.dist(at, o["at"]) - (drill + o["drill"]) / 2,
                       f"the via at ({o['at'][0]:g}, {o['at'][1]:g})")
    return worst


def keep_with_room(pcb: Path | str, segs: list[dict], vias: list[dict], placed: list[dict], *,
                   clearance: float) -> tuple[list[dict], list[dict], list[dict]]:
    """``(segments, vias, refused)`` of the dogbones that fit. ``placed`` are the vias the
    board had before; ``refused`` has one ``{net, at_mm, rule, need_mm, actual_mm, against}``
    per dogbone left out."""
    if not vias:
        return segs, vias, []
    holes, kept, refused = BoardHoles(pcb), [], []
    gone: set[int] = set()
    for v in vias:
        stubs = [i for i, s in enumerate(segs) if s["net"] == v["net"] and _at_end(s, v["at"])]
        bad = _via_bad(v, holes, clearance, placed + kept) or next(
            (b for s in map(segs.__getitem__, stubs)
             if (b := holes.track(s["net"], s["start"], s["end"], s["width"]))), None)
        if bad is None:
            kept.append(v)
            continue
        gone.update(stubs)
        refused.append({"net": v["net"], "at_mm": [round(c, 4) for c in v["at"]], **bad})
    return [s for i, s in enumerate(segs) if i not in gone], kept, refused


def refused_warning(refused: list[dict] | None) -> list[str]:
    if not refused:
        return []
    first = refused[0]
    return [(f"{len(refused)} dogbone(s) of the perimeter fanout not stamped, too near a pad's "
            f"hole or another via's, the first on {first['net']}: {misfit_text(first)}; the "
            "router has to escape those pads")]
