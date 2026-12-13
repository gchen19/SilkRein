"""NEC-2 wire model of the openEMS IFA layout (SR-3395) — a research script.

Not product code. It rebuilds the copper that ``ifa_geometry._ifa_layout``
describes (the same ``layout`` dict every ``*.ifa_result.json`` records under
``best.layout``) as a planar NEC-2 wire model and solves it with PyNEC
(``pip install PyNEC``, GPL-3.0 — which is why this stays a script).

The model, and what it leaves out:

* the counterpoise is a wire grid at z = 0 (pitch ``pitch_mm``, wire radius
  ``pitch / (2 pi)`` — the equal-area rule), with grid lines forced through the
  short's and the feed tap's x so both join the ground edge at a node;
* the short, the arm (straight or the ``meander_arm_mm`` serpentine) and the
  feed tap are wires of radius ``w / 4`` (the strip-to-wire equivalence) in the
  same plane — the 0.8–1.6 mm substrate offset is ignored;
* the source is a delta gap on the tap's first segment, at the ground edge;
* openEMS's port is half-way down a 50 ohm microstrip
  (``feed_ms``), so the NEC impedance at the ground edge is moved to that port
  through an ideal line of the strip's Hammerstad Z0 / eps_eff
  (``deembed=True``);
* there is **no dielectric**. NEC-2 has none. ``f_scale`` multiplies the
  frequency axis afterwards (``f_true = f_nec * f_scale``) — the
  eps_eff correction the experiment fits.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

C0 = 299_792_458.0


@dataclass
class NecResult:
    f_hz: np.ndarray
    z_ohm: np.ndarray            # at openEMS's port (de-embedded) or the edge
    n_segments: int
    wall_s: float
    cpu_s: float = 0.0


def microstrip_z0_eeff(w_mm: float, h_mm: float, eps_r: float) -> tuple[float, float]:
    """Hammerstad-Jensen Z0 and eps_eff of a zero-thickness microstrip."""
    u = w_mm / h_mm
    a = 1 + (1 / 49) * math.log((u**4 + (u / 52) ** 2) / (u**4 + 0.432)) \
        + (1 / 18.7) * math.log(1 + (u / 18.1) ** 3)
    b = 0.564 * ((eps_r - 0.9) / (eps_r + 3)) ** 0.053
    eeff = (eps_r + 1) / 2 + (eps_r - 1) / 2 * (1 + 10 / u) ** (-a * b)
    f = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    z01 = 60 * math.log(f / u + math.sqrt(1 + (2 / u) ** 2))
    return z01 / math.sqrt(eeff), eeff


def line_transform(z_load: np.ndarray, f_hz: np.ndarray, z0: float, eeff: float,
                   length_mm: float) -> np.ndarray:
    """Impedance seen through ``length_mm`` of lossless line terminated in z_load."""
    beta_l = 2 * math.pi * f_hz * math.sqrt(eeff) / C0 * length_mm * 1e-3
    t = np.tan(beta_l)
    return z0 * (z_load + 1j * z0 * t) / (z0 + 1j * z_load * t)


def s11_db(z: np.ndarray, z0: float = 50.0) -> np.ndarray:
    return 20 * np.log10(np.abs((z - z0) / (z + z0)))


def arm_polyline(layout: dict) -> list[tuple[float, float]]:
    """Centreline of the arm, from the short end, in board mm."""
    x0, y0 = layout["x_short_mm"], layout["y_arm_mm"]
    m = layout.get("meander")
    if not m:
        return [(x0, y0), (x0 + layout["arm_span_mm"], y0)]
    n, amp, pitch = int(m["n_limbs"]), float(m["amplitude_mm"]), float(m["pitch_mm"])
    pts = [(x0, y0)]
    x = x0 + pitch / 2
    pts.append((x, y0))
    up = True
    for i in range(n):
        y_run = y0 + amp if up else y0
        pts.append((x, y_run))
        run = pitch if i < n - 1 else pitch / 2
        x += run
        pts.append((x, y_run))
        up = not up
    return pts


def point_at_arc(pts: list[tuple[float, float]], arc_mm: float) -> tuple[float, float]:
    """The point ``arc_mm`` along the polyline; it must be on a baseline run."""
    acc = 0.0
    for (xa, ya), (xb, yb) in zip(pts[:-1], pts[1:], strict=True):
        seg = math.dist((xa, ya), (xb, yb))
        if acc + seg >= arc_mm - 1e-6:
            t = (arc_mm - acc) / seg
            p = (xa + t * (xb - xa), ya + t * (yb - ya))
            if abs(p[1] - pts[0][1]) > 1e-3:
                msg = "tap arc lands off the baseline"
                raise ValueError(msg)
            return p
        acc += seg
    msg = "tap arc beyond the arm"
    raise ValueError(msg)


def _insert_node(pts: list[tuple[float, float]], p: tuple[float, float]) -> int:
    """Split the polyline at p (which lies on a horizontal piece); return its index."""
    for i in range(len(pts) - 1):
        (xa, ya), (xb, yb) = pts[i], pts[i + 1]
        if abs(ya - p[1]) < 1e-6 and abs(yb - p[1]) < 1e-6 \
                and min(xa, xb) - 1e-6 <= p[0] <= max(xa, xb) + 1e-6:
            if abs(xa - p[0]) < 1e-6:
                return i
            if abs(xb - p[0]) < 1e-6:
                return i + 1
            pts.insert(i + 1, p)
            return i + 1
    msg = "feed tap does not land on a baseline run of the arm"
    raise ValueError(msg)


def _grid_axis(lo: float, hi: float, pitch: float, forced: list[float]) -> list[float]:
    n = max(2, round((hi - lo) / pitch))
    xs = list(np.linspace(lo, hi, n + 1))
    for f in forced:
        xs = [x for x in xs if abs(x - f) > 0.35 * pitch or x in (lo, hi)]
        xs.append(f)
    return sorted(set(round(x, 6) for x in xs))


def solve_planar(ground: tuple, conductors: list[list[tuple[float, float]]],
                 feed: tuple[float, float, float], f_hz: np.ndarray, *,
                 trace_width_mm: float, pitch_mm: float, seg_mm: float,
                 ground_nodes_x: list[float] = (), grid_radius_mm: float | None = None,
                 f_scale: float = 1.0, extended_kernel: bool = True) -> NecResult:
    """Free-space NEC-2 solve of planar copper (all at z = 0, board mm).

    ``ground`` is the counterpoise rectangle (x0, y0, x1, y1), meshed as a wire
    grid; ``conductors`` are centreline polylines of trace copper (radius
    ``w / 4``); ``feed`` = (x, y_ground_edge, y_top) is a straight wire carrying
    the delta-gap source on its first segment. Every point where a conductor
    meets the ground edge must be listed in ``ground_nodes_x`` (and the feed's
    x is added), so the grid has a node there. Polylines that join must share
    vertices exactly — NEC connects wires only at coincident segment ends.
    ``f_hz`` are true frequencies; NEC runs at ``f / f_scale``.
    """
    import time

    from PyNEC import nec_context

    t0 = time.perf_counter()
    c0 = time.process_time()
    mm = 1e-3
    wires: list[tuple] = []
    a_strip = trace_width_mm / 4 * mm
    # equal-area rule, capped at 1 mm: PyNEC raises "Unknown exception" in
    # geometry_complete for a 1.35 mm grid radius on the 836 boards (8.5 mm pitch)
    a_grid = (grid_radius_mm if grid_radius_mm is not None
              else min(pitch_mm / (2 * math.pi), 1.0)) * mm
    gx0, gy0, gx1, gy1 = ground
    xgrid = _grid_axis(gx0, gx1, pitch_mm, [*ground_nodes_x, feed[0]])
    ygrid = _grid_axis(gy0, gy1, pitch_mm, [])
    tag = 0
    nseg_total = 0

    def wire(p, q, rad, nseg=None):
        nonlocal tag, nseg_total
        length = math.dist(p, q)
        if length < 1e-9:
            return None
        n = nseg or max(1, round(length / seg_mm))
        # NEC refuses a segment much shorter than its radius; a forced grid
        # line 1.3 mm from the board edge is one, so clamp to a quarter of it.
        rad = min(rad, 0.25 * length * mm / n)
        tag += 1
        nseg_total += n
        wires.append((tag, n, p[0] * mm, p[1] * mm, 0.0, q[0] * mm, q[1] * mm, 0.0,
                      rad, 1.0, 1.0))
        return tag

    # ground grid: one wire per cell edge, so NEC sees a junction at every node
    for y in ygrid:
        for xa, xb in zip(xgrid[:-1], xgrid[1:], strict=True):
            wire((xa, y), (xb, y), a_grid, 1)
    for x in xgrid:
        for ya_, yb_ in zip(ygrid[:-1], ygrid[1:], strict=True):
            wire((x, ya_), (x, yb_), a_grid, 1)
    for pts in conductors:
        for p, q in zip(pts[:-1], pts[1:], strict=True):
            wire(p, q, a_strip)
    xf, y_lo, y_hi = feed
    n_feed = max(3, round((y_hi - y_lo) / seg_mm))
    feed_tag = wire((xf, y_lo), (xf, y_hi), a_strip, n_feed)
    f_nec = np.asarray(f_hz, float) / f_scale
    z = np.empty(len(f_nec), complex)
    for i, f in enumerate(f_nec):
        # A fresh context per frequency: PyNEC accumulates results in one
        # context and its cost grows with every XQ (40 points: 3.4 s vs 0.4 s
        # for 20 on 169 segments).
        ctx = nec_context()
        geo = ctx.get_geometry()
        for wr in wires:
            geo.wire(*wr)
        ctx.set_extended_thin_wire_kernel(extended_kernel)
        ctx.geometry_complete(0)
        ctx.gn_card(-1, 0, 0, 0, 0, 0, 0, 0)          # free space
        ctx.ex_card(0, feed_tag, 1, 0, 1.0, 0, 0, 0, 0, 0)
        ctx.fr_card(0, 1, f / 1e6, 0)
        ctx.xq_card(0)
        z[i] = complex(ctx.get_input_parameters(0).get_impedance()[0])
    return NecResult(np.asarray(f_hz, float), z, nseg_total,
                     time.perf_counter() - t0, time.process_time() - c0)


def build_and_solve(layout: dict, f_hz: np.ndarray, *, trace_width_mm: float,
                    h_mm: float, eps_r: float, pitch_mm: float = 2.5,
                    seg_mm: float = 1.0, grid_radius_mm: float | None = None,
                    deembed: bool = True, f_scale: float = 1.0,
                    extended_kernel: bool = True) -> NecResult:
    """Solve an ``_ifa_layout``-shaped layout over ``f_hz``."""
    xs, xf = layout["x_short_mm"], layout["x_feed_mm"]
    yg, ya = layout["y_gnd_mm"], layout["y_arm_mm"]
    pts = arm_polyline(layout)
    _insert_node(pts, (xf, ya))
    # the arm is split at the tap so the tap wire meets a segment end
    k = pts.index((xf, ya)) if (xf, ya) in pts else None
    arm_parts = [pts] if k is None else [pts[:k + 1], pts[k:]]
    r = solve_planar(layout["ground"], [[(xs, yg), (xs, ya)], *arm_parts],
                     (xf, yg, ya), f_hz, trace_width_mm=trace_width_mm,
                     pitch_mm=pitch_mm, seg_mm=seg_mm, ground_nodes_x=[xs],
                     grid_radius_mm=grid_radius_mm, f_scale=f_scale,
                     extended_kernel=extended_kernel)
    if deembed:
        fx0, fy0, fx1, fy1 = layout["feed_ms"]
        z0, eeff = microstrip_z0_eeff(fx1 - fx0, h_mm, eps_r)
        r.z_ohm = line_transform(r.z_ohm, r.f_hz, z0, eeff, fy1 - fy0)
    return r


def resonances(f: np.ndarray, z: np.ndarray, z0: float = 50.0) -> dict:
    """The two features the openEMS tuner reads: |S11| minimum and Im Z = 0
    crossings with dX/df > 0 (series resonance), interpolated."""
    s = s11_db(z, z0)
    i = int(np.argmin(s))
    x = z.imag
    xc = []
    for k in range(len(f) - 1):
        if x[k] < 0 <= x[k + 1]:
            fk = f[k] + (f[k + 1] - f[k]) * (-x[k]) / (x[k + 1] - x[k])
            rk = z.real[k] + (z.real[k + 1] - z.real[k]) * (fk - f[k]) / (f[k + 1] - f[k])
            xc.append((float(fk), float(rk)))
    return {"f_s11_min_hz": float(f[i]), "s11_min_db": float(s[i]),
            "z_at_min": [float(z.real[i]), float(z.imag[i])],
            "series_crossings": xc}


def straight_ifa_layout(*, arm_mm: float, height_mm: float, trace_width_mm: float,
                        gnd_len_mm: float, gnd_width_mm: float, feed_arc_mm: float,
                        feed_width_mm: float, edge_gap_mm: float = 1.0,
                        meander: dict | None = None) -> dict:
    """The subset of ``ifa_geometry._ifa_layout`` this model reads, for a
    straight arm or a fold given as {n_limbs, amplitude_mm, pitch_mm}."""
    w = trace_width_mm
    x0 = max(edge_gap_mm + w / 2, 1.0)
    span = arm_mm
    if meander:
        span = arm_mm - meander["n_limbs"] * meander["amplitude_mm"]
        meander = {**meander, "pitch_mm": span / meander["n_limbs"]}
    lay = {"x_short_mm": x0, "y_arm_mm": gnd_len_mm + height_mm,
           "arm_span_mm": span, "meander": meander}
    x_feed = point_at_arc(arm_polyline(lay), feed_arc_mm)[0]
    return {"ground": (0.0, 0.0, gnd_width_mm, gnd_len_mm),
            "x_short_mm": x0, "x_feed_mm": x_feed,
            "y_gnd_mm": gnd_len_mm, "y_arm_mm": gnd_len_mm + height_mm,
            "arm_span_mm": span, "meander": meander,
            "feed_ms": (x_feed - feed_width_mm / 2, gnd_len_mm / 2,
                        x_feed + feed_width_mm / 2, gnd_len_mm)}
