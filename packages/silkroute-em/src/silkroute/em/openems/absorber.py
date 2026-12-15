"""How deep the absorbing boundary is against the air it is given (#103).

openEMS lays a ``PML_N`` absorber over the outermost ``N`` cells of each face of
the box. When the air between the board and a face is thinner than those
``N`` cells, the absorber runs through the board itself: on the stub-notch
fixture's old z box (2 mm of air above, 0.5 mm below) the bottom ``PML_8``
spanned the ground plane, the laminate and the trace, the run never decayed,
and the notch read 6.4 points away from the same board in 6 mm of air.

:func:`absorber_report` measures every face on a finished mesh;
:func:`absorber_refusal` turns a z face whose absorber is deeper than its air
into the structured refusal the solver entry points return. ``MUR`` is a
one-cell boundary condition on the wall, not an absorbing volume, so it has no
depth to compare.
"""
from __future__ import annotations

import re

#: Slack on the depth-vs-air comparison: mesh lines are floats, and an
#: absorber that ends exactly on the copper is not inside it.
_TOL_MM = 1e-6

#: The faces the refusal grades. x/y are reported, not refused: #103 ruled on
#: the z box, where the board's ground plane and laminate are within a few
#: cells of the wall.
REFUSED_AXES = ("z",)


def absorber_cells(boundary: str) -> int:
    """Cells of absorber on each face for an open ``boundary`` (``"PML_8"`` ->
    8, ``"MUR"`` -> 0)."""
    m = re.fullmatch(r"PML_(\d+)", str(boundary).strip().upper())
    if m:
        return int(m.group(1))
    if str(boundary).strip().upper().startswith("PML"):
        return 8                     # set_open_boundaries' PML is PML_8
    return 0


def absorber_report(lines: dict, extent: dict, boundary: str) -> dict:
    """Per face: the absorber's depth in mm (the outermost ``N`` cells), the air
    between the wall and the board's outermost geometry, and whether the
    absorber reaches into the board.

    ``lines`` is ``{axis: sorted mesh lines}`` and ``extent`` is
    ``{axis: (lo, hi)}`` of the geometry (copper, coat, substrate) the air is
    measured from. Pure, so it is testable without an engine.
    """
    n = absorber_cells(boundary)
    faces: dict[str, dict] = {}
    for ax in ("x", "y", "z"):
        ln = sorted(float(v) for v in lines.get(ax, ()))
        if ax not in extent or len(ln) < 2:
            continue
        lo, hi = (float(v) for v in extent[ax])
        k = min(n, len(ln) - 1)
        for side, depth, air in (
                ("lo", (ln[k] - ln[0]) if n else 0.0, lo - ln[0]),
                ("hi", (ln[-1] - ln[-1 - k]) if n else 0.0, ln[-1] - hi)):
            faces[f"{ax}_{side}"] = {
                "depth_mm": round(depth, 4), "air_mm": round(air, 4),
                "inside_board": bool(n and depth > air + _TOL_MM)}
    return {"boundary": str(boundary), "cells": n, "faces": faces}


def absorber_refusal(report: dict) -> dict | None:
    """The structured refusal for an absorber deeper than the z air it is
    given, else ``None``. The message states each offending face's absorber
    depth and air."""
    bad = {face: f for face, f in report["faces"].items()
           if f["inside_board"] and face.split("_")[0] in REFUSED_AXES}
    if not bad:
        return None
    where = "; ".join(
        f"{'below' if face.endswith('_lo') else 'above'} the board: "
        f"{report['cells']}-cell absorber {f['depth_mm']:g} mm deep in "
        f"{f['air_mm']:g} mm of air" for face, f in sorted(bad.items()))
    # #103: on the stub-notch fixture the old 2 / 0.5 mm box put the PML over
    # the laminate, and the run was still ringing at -27 dB after 30k steps.
    return {
        "ok": False,
        "refused": "absorber_exceeds_air",
        "error": (
            f"the {report['boundary']} absorber is deeper than the air it is "
            f"given ({where}), so it lies over the board's own copper and "
            "laminate and absorbs the guided field it is meant to leave alone "
            "(on a stub-notch test board such a run never decayed). Give it "
            "more air: z_air_above_mm / z_air_below_mm at least the depth "
            "shown"),
        "absorber": report,
    }
