"""How deep the absorbing boundary is against the air it is given (#103).

openEMS lays a ``PML_N`` absorber over the outermost ``N`` cells of each face of
the box. When the air between the board and a face is thinner than those
``N`` cells, the absorber runs through the board itself: on the stub-notch
fixture's old z box (2 mm of air above, 0.5 mm below) the bottom ``PML_8``
spanned the ground plane, the laminate and the trace, the run never decayed,
and the notch read 6.4 points away from the same board in 6 mm of air.

:func:`absorber_report` measures every face on a finished mesh;
:func:`absorber_refusal` turns a z face whose absorber is deeper than its air
into the structured refusal the solver entry points return. In x and y the
mesher widens the air instead (#185, :data:`XY_POLICY`): ``air_margin_mm`` is
a floor, raised to :func:`min_xy_air_mm` when the absorber would not fit. ``MUR`` is a
one-cell boundary condition on the wall, not an absorbing volume, so it has no
depth to compare.
"""
from __future__ import annotations

import re

#: Slack on the depth-vs-air comparison: mesh lines are floats, and an
#: absorber that ends exactly on the copper is not inside it.
_TOL_MM = 1e-6

#: The faces the refusal always grades: #103 ruled on the z box, where the
#: board's ground plane and laminate are within a few cells of the wall. x/y
#: follow :data:`XY_POLICY`.
REFUSED_AXES = ("z",)

#: What :func:`~.run_ports.simulate_ports` does about an x/y absorber deeper
#: than ``air_margin_mm`` (#185): ``"widen"`` (the default: the mesher widens
#: the x/y air to at least :func:`min_xy_air_mm`, so the absorber ends a whole
#: background cell outside the outline), ``"refuse"`` (refused as a z face is)
#: or ``"report"`` (before #185: reported in ``mesh.absorber`` and solved with
#: the absorber over the board's edge). Read at call time, so an A/B can set
#: it. On the stub-notch rig (PML_8, 5 mm asked) the 8 outermost cells were
#: 5.4-5.5 mm deep; widened to 12.86 mm the notch stayed in its bin.
XY_POLICY = "widen"
XY_POLICIES = ("report", "refuse", "widen")
_BAD_POLICY = f"XY_POLICY must be one of {XY_POLICIES}"

#: Clear air cells left between the absorber and the board edge when the x/y
#: air is widened (#185): the absorber's inner face then sits a whole
#: background cell outside the outline, not on it.
XY_STANDOFF_CELLS = 1


def xy_policy() -> str:
    """:data:`XY_POLICY`, checked."""
    if XY_POLICY not in XY_POLICIES:
        raise ValueError(_BAD_POLICY)
    return XY_POLICY


def min_xy_air_mm(cells: int, res_bg_mm: float) -> float:
    """The least x/y air that holds a ``cells``-deep absorber clear of the
    board (#185). The outermost cells are background cells, at most
    ``res_bg_mm`` wide, so ``cells`` of them are at most ``cells * res_bg_mm``
    deep; :data:`XY_STANDOFF_CELLS` more keep the absorber off the outline."""
    if cells <= 0:
        return 0.0
    return (cells + XY_STANDOFF_CELLS) * float(res_bg_mm)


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


def _where(face: str) -> str:
    if face.startswith("z"):
        return "below the board" if face.endswith("_lo") else "above the board"
    return f"{face} of the board"


def absorber_refusal(report: dict, axes: tuple | None = None) -> dict | None:
    """The structured refusal for an absorber deeper than the air it is
    given on one of ``axes`` (default :data:`REFUSED_AXES`, plus x and y
    under ``XY_POLICY = "refuse"``), else ``None``. The message states each
    offending face's absorber depth and air."""
    if axes is None:
        axes = REFUSED_AXES + (("x", "y") if xy_policy() == "refuse" else ())
    bad = {face: f for face, f in report["faces"].items()
           if f["inside_board"] and face.split("_")[0] in axes}
    if not bad:
        return None
    where = "; ".join(
        f"{_where(face)}: "
        f"{report['cells']}-cell absorber {f['depth_mm']:g} mm deep in "
        f"{f['air_mm']:g} mm of air" for face, f in sorted(bad.items()))
    # #103: on the stub-notch fixture the old 2 / 0.5 mm box put the PML over
    # the laminate, and the run was still ringing at -27 dB after 30k steps.
    knobs = ("z_air_above_mm / z_air_below_mm" if all(
        f.startswith("z") for f in bad) else
        "air_margin_mm (x/y) or z_air_above_mm / z_air_below_mm (z)")
    return {
        "ok": False,
        "refused": "absorber_exceeds_air",
        "error": (
            f"the {report['boundary']} absorber is deeper than the air it is "
            f"given ({where}), so it lies over the board's own copper and "
            "laminate and absorbs the guided field it is meant to leave alone "
            "(on a stub-notch test board such a run never decayed). Give it "
            f"more air: {knobs} at least the depth shown"),
        "absorber": report,
    }
