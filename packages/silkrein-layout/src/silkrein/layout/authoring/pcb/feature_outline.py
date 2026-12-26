"""Is everything a build puts on a board of its own accord ON the board? (#901)

KiCad's DRC does not report a footprint outside ``Edge.Cuts``: a fiducial out there
leaves the assembly house with two targets where three were asked for, and nothing says
so. This reads the board file and tests each such feature against the outline and the
cutouts as they are drawn:

* fiducials (``build_pcb(fiducials=True)``, ``board.fiducials``, a panel's);
* mounting holes (``board.mounting_holes``) and a panel's tooling holes;
* test points (``insert_test_points``);
* a panel's mouse bites.

They are found by footprint name, so one placed by hand from KiCad's own ``Fiducial``,
``MountingHole`` or ``TestPoint`` library is tested too.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.authoring.outline_shape import (
    CHORD_ERROR_MM,
    distance_to_polygon,
    point_in_polygon,
)
from silkrein.core.unrun_check import check_error_warnings, unrun

from .board_shape import closed_outline

#: what the footprint's own name starts with, lower case -> the kind reported (a D-sub's
#: name may HOLD "MountingHoles", and it hangs over the edge)
_KINDS = {"fiducial": "fiducial", "mountinghole": "mounting_hole",
          "testpoint": "test_point", "mousebite": "mouse_bite"}
#: An arc is read as straight sides, so a feature may seem this much nearer the edge.
_SLOP_MM = CHORD_ERROR_MM + 1e-3
_NAMED = 6


def features_on_board(pcb: Path | str) -> dict:
    """``{ok, checked, counts: {kind: n}, off_board: [{ref, kind, at_mm, finding}]}``.

    ``finding`` is ``off_board`` for a pad or hole whose centre is off the laminate, and
    ``over_edge`` for one that crosses the edge. A board with such features and no
    outline that can be read is ``checked: False`` with a ``reason``, never ``ok``; so is
    a file that cannot be read. Never raises."""
    try:
        return _grade(sexpr.load(Path(pcb)))
    except Exception as exc:  # reported, never swallowed: a build or an export goes on
        return unrun(exc, expected=(OSError, ValueError), what="features on the board",
                     ok=False, counts={}, off_board=[])


def _grade(root: list) -> dict:
    features = [(kind, fp) for fp in root if isinstance(fp, list)
                and sexpr.tag_of(fp) == "footprint" and (kind := _kind(fp))]
    counts: dict[str, int] = {}
    for kind, _fp in features:
        counts[kind] = counts.get(kind, 0) + 1
    out = {"ok": True, "checked": True, "counts": counts, "off_board": []}
    if not features:
        return out
    shape = closed_outline([n for n in root if isinstance(n, list)
                            and (sexpr.tag_of(n) or "").startswith("gr_")
                            and str(sexpr.value_of(n, "layer", "")) == "Edge.Cuts"])
    if shape is None:
        return {**out, "ok": False, "checked": False,
                "reason": ("Edge.Cuts is not one closed outline, so nothing says what is "
                           "on the board")}
    for kind, fp in features:
        at, _rot = _at(fp)
        found = {f for disc in _discs(fp) if (f := _finding(*disc, *shape))}
        if found:
            out["off_board"].append({
                "ref": _ref(fp), "kind": kind, "at_mm": [round(v, 4) for v in at],
                "finding": "off_board" if "off_board" in found else "over_edge"})
    out["ok"] = not out["off_board"]
    return out


def feature_warnings(report: dict) -> list[str]:
    """What ``report`` has to say in a ``warnings`` list; ``[]`` when all is well."""
    if not report["checked"]:
        return [("fiducials, holes and test points not checked against the board outline: "
                 f"{report['reason']}"),
                *check_error_warnings(report, "features on the board")]
    rows = report["off_board"]
    if not rows:
        return []
    named = ", ".join(f"{r['ref']} ({r['kind'].replace('_', ' ')}) at "
                      f"({r['at_mm'][0]:g}, {r['at_mm'][1]:g})"
                      + ("" if r["finding"] == "off_board" else " crosses the edge")
                      for r in rows[:_NAMED])
    more = f", and {len(rows) - _NAMED} more" if len(rows) > _NAMED else ""
    text = (f"{len(rows)} feature(s) not wholly on the board, which KiCad's DRC does not "
            f"report: {named}{more}")
    return [text]


def report_features(result: dict, pcb: Path | str, warnings: list[str]) -> None:
    """Put the report of ``pcb`` in ``result["features_on_board"]``, for a board with any
    such feature, and what is wrong in ``warnings``."""
    report = features_on_board(pcb)
    if report["counts"] or not report["checked"]:
        result["features_on_board"] = report
        warnings += feature_warnings(report)


# --- reading a footprint -------------------------------------------------------------

def _kind(fp: list) -> str | None:
    name = str(fp[1]).rsplit(":", 1)[-1].lower() if len(fp) > 1 else ""
    return next((kind for word, kind in _KINDS.items() if name.startswith(word)), None)


def _ref(fp: list) -> str:
    return next((str(p[2]) for p in fp if isinstance(p, list) and sexpr.tag_of(p) == "property"
                 and len(p) > 2 and str(p[1]) == "Reference"), "?")


def _at(node: list) -> tuple[tuple[float, float], float]:
    at = sexpr.first(node, "at") or [None, 0.0, 0.0]
    return (float(at[1]), float(at[2])), float(at[3]) if len(at) > 3 else 0.0


def _discs(fp: list) -> list[tuple[tuple[float, float], float]]:
    """``(centre, radius)`` of each pad on the board, its solder-mask opening included."""
    (fx, fy), rot = _at(fp)
    turn = math.radians(-rot)                    # y points down
    c, s = math.cos(turn), math.sin(turn)
    out = []
    for pad in fp:
        if not isinstance(pad, list) or sexpr.tag_of(pad) != "pad":
            continue
        (px, py), _ = _at(pad)
        size = sexpr.first(pad, "size") or [None, 0.0, 0.0]
        margin = sexpr.value_of(pad, "solder_mask_margin", 0.0)
        out.append(((fx + px * c - py * s, fy + px * s + py * c),
                    min(float(size[1]), float(size[2])) / 2.0 + max(0.0, float(margin))))
    return out or [((fx, fy), 0.0)]


def _finding(at, radius: float, outline, cutouts) -> str | None:
    if not point_in_polygon(at, outline) or any(point_in_polygon(at, c) for c in cutouts):
        return "off_board"
    near = min(distance_to_polygon(at, p) for p in (outline, *cutouts))
    return "over_edge" if near < radius - _SLOP_MM else None
