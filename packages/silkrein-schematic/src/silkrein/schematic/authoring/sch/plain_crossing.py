"""#966 — a plain crossing of two wires on a rule-drawn sheet is SOFT to a reader, not LETHAL.

The rule layout (:mod:`..rule_layout`) wires a net where the search engine names it, and accepts
a crossing for that on purpose. The owner decided (2026-12-27) that such a crossing is no fatal
finding. LETHAL is for what misleads a reader, so everything that is not *plain* keeps it.

**Plain** (:func:`is_plain`): the ``inter_net_wire_crossing`` of two straight wires with nothing
else drawn within :data:`CLEAR_MM` of the crossing point: no pin, pin line or pin text, no
junction dot, no label, power symbol, caption, no-connect or symbol body, no third wire, and no
box of a sub-sheet with its pins (#1220). The
frame of a subsystem is no obstacle: it lies around everything in it. On KiCad's 1.27 mm grid
that reads "one grid step away from everything else".

**Scope.** Only a *reader* of a finished sheet asks for this, with
``score_schematic(plain_crossing_soft=True)`` and only when :func:`drawn_by_rule` says that the
rule layout drew the sheet: the MCP reports (:mod:`...schematic_inspect`), ``verify``, the build
result's ``lethal_*`` fields and the eval grader. It is OFF by default, and no call of the search
engine turns it on: there the LETHAL price of a crossing is what makes the search avoid it, so
re-tiering it there would change drawings.
"""
from __future__ import annotations

import dataclasses
import math
from pathlib import Path

from .boundary_score_model import Tier, ViolationKind
from .obstacle_pool import Kind

#: Nothing but the two wires may be drawn nearer to a plain crossing than this. Below half a
#: grid step, so that a pin one step (1.27 mm) away leaves room for the padding of its boxes.
CLEAR_MM = 0.5


def drawn_by_rule(sch_path: Path | str) -> bool:
    """Whether the rule layout drew this sheet: by its header, which names ``compose_sheets``
    (#1164: it draws each block by the rule layout and writes no lock), else by the mark on its
    lock. The header goes first (#1220): ``build_project`` writes its own, so a lock beside a
    composed page tells of the sheet that was there before. A sheet with neither counts as not: a
    copy without its lock, a hand-drawn sheet, a composed page that KiCad has saved again."""
    from .rule_bridge import is_composed, read_mark
    return is_composed(sch_path) or (read_mark(sch_path) or {}).get("drawn_by") == "rule"


def _gap(point, bbox) -> float:
    """The distance from a point to a box, 0 inside it."""
    (x, y), (x0, y0, x1, y1) = point, bbox
    return math.hypot(max(x0 - x, x - x1, 0.0), max(y0 - y, y - y1, 0.0))


def is_plain(violation, pool) -> bool:
    """Whether a violation is a plain crossing (see the module docstring)."""
    if violation.kind != ViolationKind.INTER_NET_WIRE_CROSSING:
        return False
    at = violation.location
    if pool.has_junction_at(at, tol=CLEAR_MM):
        return False
    if any(_gap(at, box) < CLEAR_MM for box in pool.sheet_boxes):
        return False
    # A label's text stands beside its anchor, and it is the anchor that joins the wire.
    return not any(min(_gap(at, ob.bbox), math.dist(at, ob.anchor)) < CLEAR_MM
                   for ob in pool.iter_obstacles()
                   if ob.kind != Kind.SUBSYSTEM_REGION and ob.uuid not in violation.items)


def soften_plain_crossings(score, pool) -> int:
    """Move every plain crossing of ``score`` from LETHAL to SOFT, in place; how many moved."""
    plain = [v for v in score.lethal if is_plain(v, pool)]
    if plain:
        score.lethal[:] = [v for v in score.lethal if not any(v is p for p in plain)]
        score.soft.extend(dataclasses.replace(v, tier=Tier.SOFT, description=(
            f"wires cross at {v.location} (different nets, no junction: not connected; a plain "
            "crossing on a sheet drawn by the drafting rules)")) for v in plain)
    return len(plain)


def plain_points(sch_path: Path | str) -> list[tuple[float, float]]:
    """Where the plain crossings of a sheet are; none on a sheet the rule layout did not draw."""
    if not drawn_by_rule(sch_path):
        return []
    from .boundary_score_api import score_schematic
    return [v.location for v in score_schematic(Path(sch_path), plain_crossing_soft=True).soft
            if v.kind == ViolationKind.INTER_NET_WIRE_CROSSING]


def set_plain_aside(out: Path, *reports: tuple[dict, str]) -> None:
    """Take the plain crossings out of a build's ``lethal_*`` fields, in place. ``out`` holds the
    sheets, each of ``reports`` is ``(field, key of its crossing count)``; a field that loses some
    says how many under ``plain_crossings``."""
    crossed = {i["sheet"] for report, _key in reports for i in report["items"]
               if i["violation"] == ViolationKind.INTER_NET_WIRE_CROSSING.value}
    plain = {(name, tuple(at)) for name in crossed for at in plain_points(out / name)}
    for report, key in reports if plain else ():
        kept = [i for i in report["items"]
                if i["violation"] != ViolationKind.INTER_NET_WIRE_CROSSING.value
                or (i["sheet"], tuple(i["location"])) not in plain]
        if n := len(report["items"]) - len(kept):
            report["items"] = kept
            report[key] -= n
            report["total"] -= n
            report["plain_crossings"] = n
