"""MSL (microstrip) port setup + microstrip boundary conditions.

Wraps openEMS's ``AddMSLPort`` for the two-port through-line case: a driven port
at one trace end and a passive port at the other, both referencing the ground
plane. An MSL port integrates the field across the dielectric (voltage) and
around the trace (current), so after the run it yields the line's characteristic
impedance (``port.Z_ref``) and incident/reflected waves for S-parameters — the
validation observables.
"""
from __future__ import annotations

from typing import Any

# Microstrip box: x±/y±/z±. Propagation along x → PML absorbs the line ends;
# y open via MUR; z-min PEC is the ground plane; z-max open via MUR.
MICROSTRIP_BC = ["PML_8", "PML_8", "MUR", "MUR", "PEC", "MUR"]

# Stripline box (issue SR-609): same, but the strip is buried between TWO planes,
# so both z faces are PEC. There is no air region and no radiating face.
#
# ⚠ Two PEC faces make the model a parallel-plate waveguide, which supports
# plane-pair cavity modes that MUR on the y faces absorbs only imperfectly.
# Energy that would radiate away in the microstrip case can instead rattle
# between the planes, so ALWAYS read `engine_health.verdict` ("rising" /
# "ringing") before trusting a stripline result — the SR-477 arc measured small
# boards going non-passive by +35 dB at 5 GHz with no other symptom.
STRIPLINE_BC = ["PML_8", "PML_8", "MUR", "MUR", "PEC", "PEC"]


def set_microstrip_boundaries(fdtd) -> None:
    fdtd.SetBoundaryCond(MICROSTRIP_BC)


def set_stripline_boundaries(fdtd) -> None:
    fdtd.SetBoundaryCond(STRIPLINE_BC)


def add_msl_port_pair(
    fdtd,
    metal,
    *,
    x_ends: tuple[float, float],
    y_center: float,
    width_mm: float,
    z_trace: float,
    z_gnd: float,
    resolution_mm: float,
    feed_shift_cells: float = 10.0,
) -> list[Any]:
    """Add a driven MSL port at the lower-x trace end and a passive one at the
    upper-x end. Each port box spans the trace end → line centre in x, the trace
    width in y, and trace→ground in z (``exc_dir='z'``, ``prop_dir='x'``).

    The measurement (de-embedding) plane is set 1/3 of the half-line in from each
    end; the driven port's feed is shifted ``feed_shift_cells`` cells inward.
    Returns ``[driven_port, passive_port]``.
    """
    x0, x1 = sorted(x_ends)
    xc = 0.5 * (x0 + x1)
    half_len = 0.5 * (x1 - x0)
    hw = 0.5 * width_mm
    meas_shift = half_len / 3.0

    p0 = fdtd.AddMSLPort(
        1, metal,
        [x0, y_center - hw, z_trace], [xc, y_center + hw, z_gnd],
        "x", "z", excite=-1,
        FeedShift=feed_shift_cells * resolution_mm,
        MeasPlaneShift=meas_shift, priority=10,
    )
    p1 = fdtd.AddMSLPort(
        2, metal,
        [x1, y_center - hw, z_trace], [xc, y_center + hw, z_gnd],
        "x", "z",
        MeasPlaneShift=meas_shift, priority=10,
    )
    return [p0, p1]


# --- general (lumped) ports + open-boundary air box ------------------------

# All-around absorbing boundaries for a board floating in an air box. PML_8 is
# the better absorber (8-cell perfectly-matched layer) and the right default
# once the structure radiates / has no symmetry plane to exploit; MUR is the
# cheaper 1st-order ABC. The exporter draws the reference plane as real copper
# (not a PEC boundary), so unlike the microstrip recipe none of the six sides is
# PEC — the board sits in air and every face absorbs.
OPEN_BC_PML = ["PML_8"] * 6
OPEN_BC_MUR = ["MUR"] * 6
CLOSED_BC_PEC = ["PEC"] * 6


def set_open_boundaries(fdtd, kind: str = "PML_8") -> None:
    """Absorbing boundaries on all six faces (board-in-air-box).

    ``"PEC"`` closes the box instead (#242): a lossless metal box, for a
    quasi-static extraction (a plane pair's inductance well below its first
    cavity mode) where MUR diverged after the pulse and nothing has to
    radiate. Not for anything whose answer depends on radiation."""
    k = kind.upper()
    if k == "PEC":
        fdtd.SetBoundaryCond(CLOSED_BC_PEC)
        return
    fdtd.SetBoundaryCond(OPEN_BC_PML if k.startswith("PML") else OPEN_BC_MUR)


def add_lumped_port(
    fdtd,
    port_nr: int,
    *,
    at: tuple[float, float],
    width_mm: float,
    axis: str,
    z_bottom: float,
    z_top: float,
    R: float = 50.0,
    excite: bool = False,
    priority: int = 5,
    snap_to: dict | None = None,
    gap_mm: float | None = None,
) -> Any:
    """A vertical lumped port at in-plane point ``at`` (x, y), bridging
    ``z_bottom`` (reference plane) → ``z_top`` (signal conductor) with a lumped
    resistor ``R``. The port box has zero extent along the propagation/current
    direction and spans ``width_mm`` along ``axis`` (``"x"`` or ``"y"``, the
    transverse direction perpendicular to current flow — typically the trace
    width). Excitation direction is ``z``.

    This is the *general* port: it works for any net the exporter drew as real
    metal, with no straight-axis requirement (unlike :func:`add_msl_port_pair`).
    Set ``excite=True`` on exactly the driven port. Returns the port object;
    after the run ``CalcPort`` yields its U/I → impedance + incident/reflected
    waves for the S-matrix.

    ``snap_to`` (SR-3348) is ``{"x": coords, "y": coords}``: the box's in-plane
    faces are drawn on any of those within 1e-7 mm (see
    :func:`lumped_port_box`).

    ``gap_mm`` makes it an in-plane port instead: the box spans that gap along
    the direction perpendicular to ``axis``, on the copper layer between
    ``z_bottom`` and ``z_top``, and the excitation points across the gap.
    """
    if gap_mm:
        x, y = at
        hx, hy = ((width_mm, gap_mm) if axis == "x" else (gap_mm, width_mm))
        xs, ys = [x - hx / 2, x + hx / 2], [y - hy / 2, y + hy / 2]
        if snap_to:                 # SR-3348: faces exactly on their mesh lines
            from .export_geometry import _snap_to_edges
            xs = _snap_to_edges(xs, sorted(map(float, snap_to.get("x", ()))))
            ys = _snap_to_edges(ys, sorted(map(float, snap_to.get("y", ()))))
        return fdtd.AddLumpedPort(
            port_nr, R, [xs[0], ys[0], z_bottom], [xs[1], ys[1], z_top],
            "y" if axis == "x" else "x",
            excite=(-1 if excite else 0), priority=priority)
    start, stop = lumped_port_box(at, width_mm, axis, z_bottom, z_top,
                                  snap_to=snap_to)
    return fdtd.AddLumpedPort(
        port_nr, R, start, stop, "z",
        excite=(-1 if excite else 0), priority=priority,
    )


def lumped_port_box(at, width_mm: float, axis: str, z_bottom: float, z_top: float,
                    *, snap_to: dict | None = None) -> tuple[list, list]:
    """``(start, stop)`` of :func:`add_lumped_port`'s box.

    ``snap_to`` (SR-3348): each in-plane face within 1e-7 mm of a coordinate in
    ``snap_to[axis]`` is drawn ON it. The engine applies the excitation to the
    E-field edges whose coordinates are inside the box, compared exactly, so
    a face computed as ``x - w / 2`` that lands one ulp off the trace edge it
    meets — and off that edge's mesh line — drops the excitation's column of
    edges there (measured on the 1575AT43 chip rig: 85.16295000000001 against
    the trace's 85.16295). Pass the coordinates the rig forces as lines.
    """
    from .export_geometry import _snap_to_edges

    x, y = at
    hw = 0.5 * width_mm
    if axis == "x":
        xs, ys = [x - hw, x + hw], [y, y]
    elif axis == "y":
        xs, ys = [x, x], [y - hw, y + hw]
    else:
        raise ValueError(f"axis must be 'x' or 'y', got {axis!r}")
    if snap_to:
        xs = _snap_to_edges(xs, sorted(map(float, snap_to.get("x", ()))))
        ys = _snap_to_edges(ys, sorted(map(float, snap_to.get("y", ()))))
    return [xs[0], ys[0], z_bottom], [xs[1], ys[1], z_top]
