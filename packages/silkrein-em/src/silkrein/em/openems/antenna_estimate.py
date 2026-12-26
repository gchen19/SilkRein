"""A ballpark before the full solve: seconds to a minute, with its measured error.

``openems_antenna_gate`` is the verdict, and on most boards it is many minutes.
Before spending them a designer wants to know whether the board is near the band
at all. :func:`antenna_estimate` answers that on the board file, from one of
three engines (:data:`ENGINES`):

* ``emerge`` — a finite-element solve with EMerge, in a python of its own.
  EMerge is GPL-2.0 and optional: ``.github/provision_emerge.py`` installs it at
  :data:`EMERGE_HOME`, and :data:`EMERGE_ENV` names another python that has it.
  It runs as a separate process (:mod:`.emerge_worker`), never imported.
* ``openems_quick`` — the coarse openEMS solve of :mod:`.quick_solve`.
* ``closed_form`` — a quarter or half wave along the drawn copper. Resonance
  only: it knows nothing of the match.

**An estimate carries its error.** :data:`BENCH` is the committed measurement of
each engine against the fine openEMS solve, by class of structure
(``design/antenna_estimate_bench_2026-12-22.md``; ``scripts/
antenna_estimate_bench.py`` re-measures it). :func:`decide` moves the solved
sweep by that error both ways: only a band that holds, or fails, under every
shift is called. A class with no measured board is never called: a routed board,
a flex film, a slot, a hand, a housing with a battery in it, a trace antenna outside the
benched frequencies (:func:`structure_class`).

**One geometry.** The EMerge model is not a second reading of the board: the
openEMS exporter's own drawing stages run against a recorder
(:class:`_Recorder`), so a pour, a keepout, an anti-pad or a body reaches both
engines from the same code. Copper is a perfect conductor there, and a declared
solder mask is left out and named.

Nothing here writes a verdict beside the board.
"""
from __future__ import annotations

import contextlib
import heapq
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from silkrein.core import inflight

from .bodies import add_bodies

__all__ = [
    "BENCH", "EMERGE_ENV", "EMERGE_HOME", "ENGINES", "EstimateRefused", "antenna_estimate",
    "board_model", "closed_form_resonance", "decide", "emerge_solve",
    "emerge_status", "split_keyholes", "structure_class", "thin_model",
]

#: Names a python that has EMerge installed; else the one at ``EMERGE_HOME`` is
#: used, where ``.github/provision_emerge.py`` puts it.
EMERGE_ENV = "SILKREIN_EMERGE_PYTHON"
EMERGE_HOME = Path.home() / ".local/opt/emerge"
_C_MM = 299_792_458e3
GATE = "openems_antenna_gate"
CLEAR_PASS, CLEAR_FAIL = "clear pass", "clear fail"
TOO_CLOSE = f"too close to call, run {GATE}"
#: The bench is a handful of boards, so the worst error it saw is widened by
#: this before a decision leans on it.
GUARD = 1.5
#: Under this share of a free-space wavelength the drawn copper is not the
#: radiator: a chip antenna's pads, or a radiator missing from the file.
MIN_RADIATOR_LAMBDA = 1.0 / 16.0
#: The benched trace antennas are at 0.915, 1.94, 2.44 and 5.5 GHz; the edges of
#: what each of them is taken to stand for.
CLASS_EDGES_HZ = ((0.6e9, "_below_600mhz"), (1.2e9, "_sub_ghz"), (7.2e9, ""),
                  (math.inf, "_above_7ghz"))
#: Relative permittivity from which a body is flesh and water, not a plastic.
TISSUE_EPS_R = 10.0
#: Pads and tracks from which a board counts as routed: a bare antenna and its
#: match have a dozen. No routed board has a fine record to measure against.
ROUTED_PIECES = 40

#: Under this a laminate is a film, whose coverlay (not in the EMerge model) weighs as
#: much as it does: 2 % on a 2.4 GHz flex dipole.
FILM_MM = 0.3

#: EMerge mesh levels: elements per wavelength as a fraction, and the element on
#: a copper edge as a share of the free-space wavelength at f0, capped in mm: a
#: folded sub-GHz arm has a millimetre between its legs at any wavelength.
EMERGE_MESH = {"fast": {"resolution": 0.25, "copper_lambda": 1 / 175, "copper_max_mm": 0.7},
               "fine": {"resolution": 0.15, "copper_lambda": 1 / 300, "copper_max_mm": 0.4}}
EMERGE_MAX_TETS = 120_000
#: Peak memory of the direct solver, GB per tetrahedron (3.6 GB at 22,943 and
#: 9.3 GB at 67,484): what a mesh has to fit before the solve is started.
GB_PER_TET = 1.6e-4
#: Air to EMerge's absorber, in wavelengths at f0. At a quarter the 60 mm dipole in air
#: reads 2.1 % low and radiates 0.95 of what it accepts; at a half, 0.8 % and 0.99.
EMERGE_AIR = 0.5
#: Edge cell of the ground pours, in the radiator's.
GROUND_EDGE = 4.0
#: The sweep both field engines cover, as shares of f0, and EMerge's points in it
#: (odd, so that f0 itself is solved: the efficiency is read there).
SWEEP = (0.6, 1.4)
EMERGE_POINTS = 13
DEFAULT_TIMEOUT_S = 900.0

#: ``engine -> class -> {n, f_pct, s11_db, eff_pp}``: the worst absolute error
#: against the reference on ``n`` boards. ``f_pct`` is the resonance, ``s11_db``
#: the worst in-band |S11|, ``eff_pp`` the radiation efficiency in points (None: no
#: reference has one). No trace class claims less than ``trace``, which has three boards:
#: the 915 MHz board alone reads 0.7 % and 0.1 dB.
BENCH: dict[str, dict[str, dict[str, Any]]] = {
    "emerge": {
        "trace": {"n": 3, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": 3.5},
        "trace_sub_ghz": {"n": 1, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": None},
        "gap_fed": {"n": 1, "f_pct": 0.8, "s11_db": 1.1, "eff_pp": 0.7},
        "trace+dielectric": {"n": 1, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": 4.4},
        "trace+metal": {"n": 1, "f_pct": 1.2, "s11_db": 1.8, "eff_pp": 4.7},
        "trace+dielectric+metal": {"n": 1, "f_pct": 1.4, "s11_db": 2.0, "eff_pp": 3.5},
    },
    "openems_quick": {
        "trace": {"n": 3, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.0},
        "trace_sub_ghz": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": None},
        "gap_fed": {"n": 1, "f_pct": 0.8, "s11_db": 0.9, "eff_pp": 0.5},
        "trace+dielectric": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.3},
        "trace+metal": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.0},
        "trace+dielectric+metal": {"n": 1, "f_pct": 0.7, "s11_db": 2.0, "eff_pp": 1.0},
    },
    "closed_form": {
        "trace": {"n": 3, "f_pct": 24.1, "s11_db": None, "eff_pp": None},
        "trace_sub_ghz": {"n": 1, "f_pct": 24.1, "s11_db": None, "eff_pp": None},
        "gap_fed": {"n": 1, "f_pct": 7.1, "s11_db": None, "eff_pp": None},
    },
}


class EstimateRefused(ValueError):
    """The board or the request cannot be estimated; the message says why."""


class NoOpenArm(EstimateRefused):
    """The closed form finds no arm to measure; a field engine may still solve it."""


# --- the board as neutral geometry -------------------------------------------


class _Prop:
    """A CSXCAD property's drawing calls, recorded."""

    def __init__(self, prims: list, **base: Any) -> None:
        self._prims, self._base = prims, base

    def _add(self, shape: str, priority: int, **geo: Any) -> None:
        self._prims.append({**self._base, "shape": shape, "priority": priority, **geo})

    def AddBox(self, start: Any, stop: Any, priority: int = 0) -> None:
        self._add("box", priority, spans=[tuple(sorted((float(a), float(b))))
                                          for a, b in zip(start, stop, strict=True)])

    def AddCylinder(self, start: Any, stop: Any, radius: float, priority: int = 0) -> None:
        self._add("cylinder", priority, at=(float(start[0]), float(start[1])),
                  z=(float(start[2]), float(stop[2])), r=float(radius))

    def AddLinPoly(self, pts: Any, _norm: str, z: float, height: float,
                   priority: int = 0) -> None:
        xs, ys = np.asarray(pts, float)
        self._add("poly", priority, z=(float(z), float(z) + float(height)),
                  pts=list(zip(xs.tolist(), ys.tolist(), strict=True)))


class _Recorder:
    """What the exporter's stages need of a CSXCAD structure, with no CSXCAD."""

    def __init__(self) -> None:
        self.prims: list[dict] = []

    def AddMetal(self, name: str) -> _Prop:
        return _Prop(self.prims, metal=True, name=name)

    def AddMaterial(self, name: str, epsilon: float = 1.0, kappa: float = 0.0) -> _Prop:
        return _Prop(self.prims, metal=False, name=name, eps_r=float(epsilon),
                     sigma=float(kappa))


def split_keyholes(pts: list) -> list[dict]:
    """A KiCad fill island as ``{"outer", "holes"}`` polygons.

    KiCad writes an island with holes as one outline that runs to each hole and
    back along the same line. FDTD's inside test does not mind; a solid modeller
    refuses a face that touches itself. Each segment walked both ways is
    dropped, and what is left are the outer ring and the holes."""
    ring = _clean(pts)
    if len(ring) < 3:
        return []
    edges = Counter(zip(ring, [*ring[1:], ring[0]], strict=True))
    for a, b in list(edges):
        pairs = min(edges[(a, b)], edges[(b, a)])
        edges[(a, b)] -= pairs
        edges[(b, a)] -= pairs
    onward: dict[tuple, list] = {}
    for (a, b), n in edges.items():
        onward.setdefault(a, []).extend([b] * n)
    loops = []
    for start in list(onward):
        while onward[start]:
            loop, here = [start], onward[start].pop()
            while here != start and onward.get(here):
                loop.append(here)
                here = onward[here].pop()
            loops.append(_simplify(loop))
    loops = sorted((lp for lp in loops if len(lp) >= 3 and abs(_area(lp)) > 1e-6),
                   key=lambda lp: -abs(_area(lp)))
    out: list[dict] = []
    for loop in loops:
        home = next((p for p in out if _area(p["outer"]) * _area(loop) < 0
                     and _inside(loop[0], p["outer"])), None)
        if home is None:
            out.append({"outer": loop, "holes": []})
        else:
            home["holes"].append(loop)
    return out


def _clean(pts: list) -> list[tuple[float, float]]:
    """Vertices on a 0.1 um grid, without repeats."""
    out: list[tuple[float, float]] = []
    for x, y in pts:
        p = (round(float(x), 4) + 0.0, round(float(y), 4) + 0.0)
        if not out or p != out[-1]:
            out.append(p)
    while len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def _simplify(ring: list, tol_mm: float = 0.01) -> list:
    """The ring with every vertex within ``tol_mm`` of the outline that is left
    dropped (Douglas-Peucker), so that an arc's facets are not a mesh's corners."""
    if len(ring) <= 4:
        return ring
    far = max(range(len(ring)), key=lambda k: math.dist(ring[0], ring[k]))
    closed, keep, spans = [*ring, ring[0]], {0, far}, [(0, far), (far, len(ring))]
    while spans:
        a, b = spans.pop()
        gap, k = max(((_point_segment(closed[m], closed[a], closed[b]), m)
                      for m in range(a + 1, b)), default=(0.0, a))
        if gap > tol_mm:
            keep.add(k)
            spans += [(a, k), (k, b)]
    out = [ring[k] for k in sorted(keep)]
    return out if len(out) >= 3 else ring


def _area(ring: list) -> float:
    x, y = np.array(ring).T
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _point_segment(p: tuple, a: tuple, b: tuple) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _inside(p: tuple, ring: list) -> bool:
    hit = False
    for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]], strict=True):
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < (x1 - x0) * (p[1] - y0) / (y1 - y0) + x0:
            hit = not hit
    return hit


def _touches(p: tuple, poly: dict, tol_mm: float = 0.05) -> bool:
    """Is ``p`` on this polygon's copper, or within ``tol_mm`` of its edge?"""
    for ring in (poly["outer"], *poly["holes"]):
        if any(_point_segment(p, a, b) <= tol_mm
               for a, b in zip(ring, [*ring[1:], ring[0]], strict=True)):
            return True
    return _inside(p, poly["outer"]) and not any(_inside(p, h) for h in poly["holes"])


def _record_board(pcb_path: Path, f0_hz: float, warnings: list) -> tuple:
    """The exporter's drawing stages, run into a recorder, as the antenna gate
    asks for them: keepouts honoured, pads drawn, the stackup's own loss."""
    from .clearance_cuts import draw_cuts
    from .export_stages import (
        _PRIO_VIA,
        _add_substrate,
        _carve_keepouts,
        _CsxBuilder,
        _draw_graphics,
        _draw_pads,
        _draw_pours,
        _draw_tracks,
        _draw_vias,
        _export_inputs,
        _resolve_loss,
    )
    from .tht_pads import draw_tht_pads, plan_tht_pads
    inputs = _export_inputs(pcb_path, region_mm=None, margin_mm=0.0,
                            pour_geometry="auto", warnings=warnings)
    loss = _resolve_loss(copper_conductivity_s_per_m=None, loss_tangent="stackup",
                         stackup=inputs.stackup, dielectric_model="constant_kappa",
                         f_eval_hz=f0_hz, df_band_hz=None, n_poles=8)
    pcb, csx = inputs.pcb, _Recorder()
    b = _CsxBuilder(
        csx=csx, np=np, layer_z=inputs.layer_z, net_names=pcb["net_names"],
        zones=pcb["zones"], fill_mode=inputs.fill_mode, region_mm=None,
        metal_prio=_PRIO_VIA, lossy_copper=False, copper_conductivity_s_per_m=None,
        layer_t_mm=loss.layer_t_mm,
        net_fallback_clearance_mm=inputs.net_fallback_clearance_mm)
    _add_substrate(b, inputs.dielectrics, loss, inputs.bbox, f_eval_hz=f0_hz, n_poles=8)
    b.tht = plan_tht_pads(b, pcb, True)
    _draw_tracks(b, pcb["tracks"])
    _draw_pads(b, pcb, True)
    _draw_pours(b)
    _carve_keepouts(b, [k for k in pcb.get("keepouts", []) if k.blocks_copperpour], True,
                    warnings)
    _draw_graphics(b, pcb.get("graphic_polys", []), warnings)
    _draw_vias(b, pcb, inputs.fallback_clearance_mm)
    draw_cuts(b)
    draw_tht_pads(b)
    if inputs.masks:
        warnings.append("the declared solder mask is not in the EMerge or closed-form "
                        "model; it lowers a trace antenna by about 1 %, and by 2 % on a flex film")
    return inputs, loss, csx.prims, b.tht.sites


def _slabs(inputs: Any, loss: Any, planes: dict) -> list[dict]:
    """The laminate, each face moved onto the copper sheet it touches so that no
    air gap is left where a copper layer's thickness was."""
    x0, y0, x1, y1 = inputs.bbox

    def snap(z: float) -> float:
        for name, (zb, zt) in inputs.layer_z.items():
            if abs(z - zb) < 1e-6 or abs(z - zt) < 1e-6:
                return planes[name]
        return z

    return [{"shape": "box", "x_mm": [x0, x1], "y_mm": [y0, y1],
             "z_mm": [snap(zb), snap(zt)], "eps_r": float(eps),
             "tan_delta": float(loss.loss_tangent or 0.0)}
            for eps, zb, zt in inputs.dielectrics if snap(zt) - snap(zb) > 1e-6]


def _neutral_bodies(bodies: list | None, inputs: Any, f0_hz: float) -> tuple[list, list]:
    """``(solids for the model, what was drawn)`` through :func:`.bodies.add_bodies`,
    so an unknown key or a battery through the board is refused in the same words."""
    if not bodies:
        return [], []
    rec = _Recorder()
    report = add_bodies(rec, bodies, board_bbox_mm=inputs.bbox,
                        z_board_mm=(0.0, inputs.total_h), f_hz=f0_hz)
    return [_neutral_solid(row) for row in report.summary], report.summary


def _neutral_solid(row: dict) -> dict:
    mat, out = row["material"], {k: list(row[k]) for k in ("x_mm", "y_mm", "z_mm")}
    out["shape"] = row["shape"]
    if row["shape"] == "cylinder":
        out["center_mm"] = [sum(row["x_mm"]) / 2, sum(row["y_mm"]) / 2]
        out["diameter_mm"] = row["x_mm"][1] - row["x_mm"][0]
    if mat["kind"] == "pec":
        return {**out, "metal": True}
    return {**out, "eps_r": mat["eps_r"], "tan_delta": mat["tan_delta"]}


def _posts(prim: dict) -> list[tuple]:
    """``(centre, radius)`` of each round post that stands for a barrel: one for a drilled
    hole, one at each end of a slot (#659), whose recorded outline is a polygon."""
    if prim["shape"] == "cylinder":
        return [(prim["at"], prim["r"])]
    xs, ys = zip(*prim["pts"], strict=True)
    (cx, hw), (cy, hh) = (((min(v) + max(v)) / 2, (max(v) - min(v)) / 2) for v in (xs, ys))
    r = min(hw, hh)
    return [((cx + s * (hw - r), cy + s * (hh - r)), r) for s in (-1, 1)]


def _layers(prims: list, layer_z: dict, planes: dict) -> tuple[list, list]:
    """The recorded copper by layer, and the vias, on the sheet planes."""
    from .export_geometry import PRIO_THT_LAND
    layers = {n: {"name": n, "z_mm": planes[n], "base": [], "carve": [], "top": []}
              for n in layer_z}
    for ly in layers.values():
        ly["pads"] = []              # those of "top" that are through-hole lands (#659)

    def at(z: tuple) -> str | None:
        mid = 0.5 * (z[0] + z[1])
        return next((n for n, (zb, zt) in layer_z.items() if zb - 1e-6 <= mid <= zt + 1e-6), None)

    vias = []
    for p in prims:
        if p["shape"] == "box":
            continue                                  # the laminate: _slabs
        name = at(p["z"])
        one_layer = name is not None and p["z"][1] - p["z"][0] <= (
            layer_z[name][1] - layer_z[name][0]) + 1e-6
        if not one_layer:
            on = [planes[n] for n, (zb, zt) in layer_z.items()
                  if zb >= p["z"][0] - 1e-6 and zt <= p["z"][1] + 1e-6]
            vias += [{"at": list(at), "r_mm": r, "z_mm": [min(on), max(on)]}
                     for at, r in _posts(p)]
            continue
        polys = ([{"outer": _octagon(p["at"], p["r"]), "holes": []}]
                 if p["shape"] == "cylinder" else split_keyholes(p["pts"]))
        role = "carve" if not p["metal"] else "top" if p["priority"] >= PRIO_THT_LAND else "base"
        layers[name][role] += polys
        if p["metal"] and p["priority"] == PRIO_THT_LAND:
            layers[name]["pads"] += polys
    return list(layers.values()), vias


def _octagon(at: tuple, r: float) -> list:
    """Eight sides of the disc's area."""
    rr = r * math.sqrt(2 * math.pi / 8 / math.sin(2 * math.pi / 8))
    return _clean([(at[0] + rr * math.cos(math.pi * (k + 0.5) / 4),
                    at[1] + rr * math.sin(math.pi * (k + 0.5) / 4)) for k in range(8)])


_PORT_KEYS = {"at", "width_mm", "axis", "signal_layer", "ref_layer", "z0", "gap_mm",
              "direction", "z_mm"}


def _neutral_port(port: dict, inputs: Any, planes: dict, layers: list, sites: list) -> dict:
    """The port as a plate between two conductors, checked to land on them."""
    from .run_ports import _resolve_port
    from .tht_ports import refuse_ports_in_pads
    _check_port(port)
    shim = SimpleNamespace(layer_z_mm=inputs.layer_z, copper_sheet_z_mm=planes)
    try:
        r = _resolve_port(port, shim, "F.Cu", "B.Cu")
        # the pads' heights are the copper slabs', the port's the sheets in them (#659)
        refuse_ports_in_pads([r], sites)
    except (KeyError, TypeError, ValueError) as exc:
        msg = f"port: {exc}"
        raise EstimateRefused(msg) from exc
    (x, y), w, across_x = r["at"], r["width_mm"], r["axis"] == "x"
    u = [w, 0.0, 0.0] if across_x else [0.0, w, 0.0]
    out = {"z0_ohm": r["R"], "u_mm": u, "at": [x, y]}
    if r.get("gap_mm"):
        g, lo, hi = r["gap_mm"], r["z_bottom"], r["z_top"]
        z = next((p for p in planes.values() if lo - 1e-6 <= p <= hi + 1e-6), 0.5 * (lo + hi))
        half = (w / 2, g / 2) if across_x else (g / 2, w / 2)
        if port.get("z_mm") is None:
            _check_gap(port, layers, x, y, half, across_x)
        return {**out, "origin_mm": [x - half[0], y - half[1], z], "gap": True,
                "v_mm": [0.0, g, 0.0] if across_x else [g, 0.0, 0.0],
                "axis": "y" if across_x else "x",
                "signal_layer": port.get("signal_layer", "F.Cu")}
    sig, ref = port.get("signal_layer", "F.Cu"), port.get("ref_layer", "B.Cu")
    for name in (sig, ref):
        if not any(_touches((x, y), p) for p in _copper(layers, name)):
            msg = f"port: there is no copper on {name} at {[x, y]}"
            raise EstimateRefused(msg)
    _check_line(layers, (x, y), w, across_x, sig, ref)
    origin = [x - w / 2, y] if across_x else [x, y - w / 2]
    return {**out, "origin_mm": [*origin, r["z_bottom"]], "axis": "z", "gap": False,
            "v_mm": [0.0, 0.0, r["z_top"] - r["z_bottom"]], "signal_layer": sig}


def _check_line(layers: list, at: tuple, w: float, across_x: bool, sig: str, ref: str) -> None:
    """The port as wide as its line at most, and the ground on ``ref_layer``."""
    ends = [(at[0] + s * w, at[1]) if across_x else (at[0], at[1] + s * w) for s in (-0.4, 0.4)]
    if not all(any(_touches(e, p) for p in _copper(layers, sig)) for e in ends):
        msg = (f"port: width_mm {w:g} along {'x' if across_x else 'y'} is wider than the copper on "
               f"{sig} at {list(at)}: axis is the way the line's width runs")
        raise EstimateRefused(msg)
    size = [max(abs(_area(p["outer"])) for p in _copper(layers, n) if _touches(at, p))
            for n in (sig, ref)]
    if size[0] > size[1]:
        msg = (f"port: the copper on {sig} at {list(at)} is larger than that on {ref}: "
               "signal_layer and ref_layer look swapped")
        raise EstimateRefused(msg)


def _copper(layers: list, name: str) -> list:
    ly = next(v for v in layers if v["name"] == name)
    return ly["base"] + ly["top"]


def _check_gap(port: dict, layers: list, x: float, y: float, half: tuple,
               across_x: bool) -> None:
    layer = port.get("signal_layer", "F.Cu")
    step = (0.0, half[1]) if across_x else (half[0], 0.0)
    for sign in (-1, 1):
        face = (x + sign * step[0], y + sign * step[1])
        if not any(_touches(face, p) for p in _copper(layers, layer)):
            msg = (f"port: no copper on {layer} at {[round(v, 4) for v in face]}, one side of "
                   "the gap; 'at' is the gap's centre and gap_mm its full width")
            raise EstimateRefused(msg)


def board_model(pcb_path: Path | str, port: dict, *, f0_hz: float,
                bodies: list | None = None) -> dict:
    """The board, its surroundings and its port as plain numbers.

    ``{layers, vias, dielectrics, bodies, port, bbox_mm, warnings, drawn, omitted}``;
    :mod:`.emerge_worker` documents the shapes. Raises
    :class:`EstimateRefused` when the port is not on copper."""
    from .export_geometry import _copper_sheet_planes
    from .omitted_copper import census
    from .quick_solve import NETLESS_NOTE
    warnings: list[str] = []
    inputs, loss, prims, sites = _record_board(Path(pcb_path), f0_hz, warnings)
    # The exporter's note on net-named ports; this port is a place, not a net.
    warnings = [w for w in warnings if NETLESS_NOTE not in w]
    planes = _copper_sheet_planes(inputs.layer_z)
    layers, vias = _layers(prims, inputs.layer_z, planes)
    solids, drawn = _neutral_bodies(bodies, inputs, f0_hz)
    return {"layers": layers, "vias": vias, "dielectrics": _slabs(inputs, loss, planes),
            "bodies": solids, "port": _neutral_port(port, inputs, planes, layers, sites),
            "bbox_mm": list(inputs.bbox), "warnings": warnings, "drawn": drawn,
            "omitted": census(inputs.omitted)}


def _over(outline: list, pours: list, near_mm: float) -> bool:
    """Does all of this outline lie on or within ``near_mm`` of poured copper,
    whatever the layer? A track in its own clearance slot does; an antenna does not."""
    return bool(pours) and all(any(_touches(v, q, near_mm) for q in pours) for v in outline)


def _meet(a: dict, b: dict) -> bool:
    return (any(_touches(v, b) for v in a["outer"]) or any(_touches(v, a) for v in b["outer"]))


def _is_routed(model: dict) -> bool:
    return sum(len(ly["top"]) - len(ly.get("pads", ())) for ly in model["layers"]) >= ROUTED_PIECES


def _is_film(model: dict) -> bool:
    return 0 < sum(d["z_mm"][1] - d["z_mm"][0] for d in model["dielectrics"]) < FILM_MM


def thin_model(model: dict, f0_hz: float) -> tuple[dict, str | None]:
    """The model without the detail an antenna does not see, and what went.

    A routed board has hundreds of pads and tracks over its ground plane; each
    is corners for a tetrahedral mesh and none moves the resonance. Kept: the
    copper off the ground, every piece joined to it or to the port, the pours,
    and the ground vias down to one per 1/60 wavelength (all of them beside kept
    copper). Dropped: the rest, the slots it leaves in a pour, and outline
    detail under 0.05 mm. A board that is not routed is left alone."""
    if not _is_routed(model):
        return model, None
    layers, dropped, kept_all, near = [], 0, [], _C_MM / f0_hz / 200.0
    port = (model["port"]["at"][0], model["port"]["at"][1])
    pours = [q for ly in model["layers"] for q in ly["base"]]
    for ly in model["layers"]:
        flags = [(p, _over(p["outer"], pours, near)) for p in ly["top"]]
        left, kept = [p for p, on in flags if on], [p for p, on in flags if not on]
        front = [p for p in left if _touches(port, p) or any(_meet(p, q) for q in kept)]
        while front:
            left = [p for p in left if not any(p is q for q in front)]
            kept += front
            front = [p for p in left if any(_meet(p, q) for q in front)]
        dropped += len(left)
        kept_all += kept
        layers.append((ly, kept, [q for o in model["layers"] if o is not ly for q in o["base"]]))
    apart, vias = _C_MM / f0_hz / 60.0, []
    for v in sorted(model["vias"], key=lambda v: not any(
            _touches(tuple(v["at"]), p) for p in kept_all)):
        if any(_touches(tuple(v["at"]), p) for p in kept_all) or all(
                math.dist(v["at"], w["at"]) >= apart for w in vias):
            vias.append(v)
    out = []
    for ly, kept, others in layers:
        base = [{"outer": _simplify(q["outer"], 0.05), "holes": [
            _simplify(h, 0.05) for h in q["holes"]
            if not _over(h, others, near) or any(_inside(p["outer"][0], h) for p in kept)]}
            for q in ly["base"]]
        out.append({**ly, "base": base, "top": kept})
    gone = len(model["vias"]) - len(vias)
    note = (f"{dropped} pads and tracks over the ground plane and {gone} of "
            f"{len(model['vias'])} vias were left out of the finite-element model"
            if dropped or gone else None)
    return {**model, "layers": out, "vias": vias}, note


# --- the closed form -----------------------------------------------------------


def _raster(polys: list, x0: float, y0: float, cell: float, shape: tuple) -> np.ndarray:
    """Which cell centres lie on ``polys`` (holes excluded), by scan lines."""
    out = np.zeros(shape, bool)
    xs = x0 + (np.arange(shape[1]) + 0.5) * cell
    for poly in polys:
        rings = [np.array(r) for r in (poly["outer"], *poly["holes"])]
        a = np.vstack(rings)
        b = np.vstack([np.roll(r, -1, axis=0) for r in rings])
        lo, hi = a[:, 1].min(), a[:, 1].max()
        rows = range(max(0, int((lo - y0) / cell) - 1), min(shape[0], int((hi - y0) / cell) + 2))
        for j in rows:
            y = y0 + (j + 0.5) * cell
            cut = (a[:, 1] > y) != (b[:, 1] > y)
            if cut.any():
                p, q = a[cut], b[cut]
                at = np.sort(p[:, 0] + (y - p[:, 1]) * (q[:, 0] - p[:, 0]) / (q[:, 1] - p[:, 1]))
                out[j] |= np.searchsorted(at, xs) % 2 == 1
    return out


def _walk(mask: np.ndarray, seeds: list, cell: float) -> dict:
    """Shortest distance along the copper from ``seeds`` to every cell, mm."""
    dist = dict.fromkeys(seeds, 0.0)
    heap = [(0.0, s) for s in seeds]
    diag = math.sqrt(2.0)
    steps = [(dj, di, cell * (diag if dj and di else 1.0))
             for dj in (-1, 0, 1) for di in (-1, 0, 1) if dj or di]
    rows, cols = mask.shape
    while heap:
        d, (j, i) = heapq.heappop(heap)
        if d > dist[(j, i)]:
            continue
        for dj, di, w in steps:
            n = (j + dj, i + di)
            if (0 <= n[0] < rows and 0 <= n[1] < cols and mask[n]
                    and d + w < dist.get(n, math.inf)):
                dist[n] = d + w
                heapq.heappush(heap, (d + w, n))
    return dist


def _grow(mask: np.ndarray) -> np.ndarray:
    pad = np.pad(mask, 1)
    out = np.zeros_like(mask)
    for dj in (0, 1, 2):
        for di in (0, 1, 2):
            out |= pad[dj:dj + mask.shape[0], di:di + mask.shape[1]]
    return out


def closed_form_resonance(model: dict, f0_hz: float) -> dict:
    """Where the drawn copper is a quarter wave (fed against a ground) or a half
    wave (fed across a gap): ``{f_res_hz, length_mm, kind, eps_eff}``.

    The length is walked along the copper on a raster, from where it leaves the
    ground, so a fold or a meander counts at full length. ``eps_eff`` is
    ``sqrt((eps_r + 1) / 2)``, the geometric mean of air and a half-space of
    laminate, as :mod:`.ifa_geometry` starts its search. Coupling between folds,
    the tap, bodies and the ground's size are not in it."""
    port, (x0, y0, x1, y1) = model["port"], model["bbox_mm"]
    cell = max(0.1, math.sqrt((x1 - x0) * (y1 - y0) / 3e5))
    shape = (math.ceil((y1 - y0) / cell) + 1, math.ceil((x1 - x0) / cell) + 1)

    def ras(polys: list) -> np.ndarray:
        return _raster(polys, x0, y0, cell, shape)

    def layer(ly: dict) -> np.ndarray:
        return (ras(ly["base"]) & ~ras(ly["carve"])) | ras(ly["top"])

    def others(ly: dict) -> dict:
        """Without the far lands of through-hole pads (#659): one on the antenna is not
        ground under it."""
        return {**ly, "top": [p for p in ly["top"] if not any(p is q for q in ly.get("pads", ()))]}

    signal = next(ly for ly in model["layers"] if ly["name"] == port["signal_layer"])
    copper = layer(signal)
    if port["gap"]:
        length, share, kind = _gap_length(port, copper, layer({**signal, "top": []}),
                                          (x0, y0, cell))
    else:
        length, share, kind = _off_ground_length(
            copper, [layer(others(ly)) for ly in model["layers"] if ly is not signal], cell)
    if length < MIN_RADIATOR_LAMBDA * _C_MM / f0_hz:
        msg = (f"the copper off the ground is only {length:.1f} mm long at "
               f"{f0_hz / 1e6:.0f} MHz: a chip antenna, whose body is not in the board file "
               "(use openems_chip_antenna_check), or a radiator that is missing")
        raise EstimateRefused(msg)
    eps = max((s["eps_r"] for s in model["dielectrics"]), default=1.0)
    eff = math.sqrt((eps + 1.0) / 2.0)
    return {"f_res_hz": _C_MM * share / (length * math.sqrt(eff)), "kind": kind,
            "length_mm": round(length, 2), "eps_eff": round(eff, 3)}


def _off_ground_length(copper: np.ndarray, others: list, cell: float) -> tuple:
    ground = np.zeros_like(copper)
    for g in others:
        ground |= g
    free = copper & ~ground
    seeds = [tuple(s) for s in np.argwhere(free & _grow(copper & ground))]
    if not seeds:
        msg = ("no copper on the signal layer leaves the ground plane: there is no "
               "radiator here for a closed form")
        raise NoOpenArm(msg)
    out = _walk(free, seeds, cell)
    tip = max(out, key=out.get)
    back = _walk(free, [tip], cell)
    legs = [min((back[s] for s in leg if s in back), default=0.0) for leg in _pieces(seeds)]
    return max(legs) + cell, 0.25, "quarter wave"


def _pieces(cells: list) -> list[list]:
    """``cells`` split into touching groups: an inverted-F leaves its ground
    twice, at the feed and at the short, and the short is the end that counts."""
    left, out = set(cells), []
    while left:
        group, stack = [], [left.pop()]
        while stack:
            j, i = stack.pop()
            group.append((j, i))
            near = {(j + dj, i + di) for dj in (-1, 0, 1) for di in (-1, 0, 1)} & left
            left -= near
            stack.extend(near)
        out.append(group)
    return out


def _gap_length(port: dict, copper: np.ndarray, pour: np.ndarray, frame: tuple) -> tuple:
    x0, y0, cell = frame
    ax = 1 if port["axis"] == "y" else 0
    gap, sides = port["v_mm"][ax], []
    for sign in (-1, 1):
        p = [port["at"][0], port["at"][1]]
        p[ax] += sign * (gap / 2 + cell)
        ji = (int((p[1] - y0) / cell), int((p[0] - x0) / cell))
        near = [tuple(n) for n in np.argwhere(copper) if max(abs(n - ji)) <= 1]
        if not near:
            msg = "the closed form found no copper on one side of the port's gap"
            raise EstimateRefused(msg)
        sides.append(_walk(copper, near, cell))
    if set(sides[0]) & set(sides[1]):
        msg = ("the two sides of the gap are one piece of copper (a loop or a slot); the "
               "closed form covers open arms only")
        raise NoOpenArm(msg)
    arms = [s for s in sides if not any(pour[n] for n in s)]
    if not arms:
        msg = "both sides of the gap are poured planes; the closed form needs an open arm"
        raise NoOpenArm(msg)
    if len(arms) == 1:
        return max(arms[0].values()) + cell, 0.25, "quarter wave"
    return sum(max(a.values()) + cell for a in arms) + gap, 0.5, "half wave"


# --- the engines ---------------------------------------------------------------


def _emerge_python() -> str | None:
    """The python :data:`EMERGE_ENV` names, else the provisioned one, else None."""
    if exe := os.environ.get(EMERGE_ENV):
        return exe
    exe = EMERGE_HOME / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    return str(exe) if exe.is_file() else None


def emerge_status() -> dict:
    """``{available, why}`` for the EMerge engine; starts no solve."""
    exe = _emerge_python()
    if exe is None:
        return {"available": False, "why": (
            f"EMerge is not installed: run .github/provision_emerge.py, or set {EMERGE_ENV} "
            "to a python that has it")}
    who = EMERGE_ENV if os.environ.get(EMERGE_ENV) else "the provisioned EMerge"
    if not Path(exe).is_file():
        return {"available": False, "why": f"{who} names no file"}
    probe = "import importlib.util as u, sys; sys.exit(0 if u.find_spec('emerge') else 3)"
    try:
        r = subprocess.run([exe, "-I", "-c", probe], capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "why": f"{who} did not run: {type(exc).__name__}"}
    if r.returncode:
        return {"available": False, "why": f"the python of {who} has no EMerge"}
    return {"available": True, "why": None}


def _run_child(argv: list, spec: dict, timeout_s: float, *, who: str, instead: str) -> dict:
    """``argv in.json out.json`` in its own process group, killed whole at
    ``timeout_s`` or when the client cancels the call. A field solver cannot be
    stopped from inside its process."""
    token = inflight.current()
    with tempfile.TemporaryDirectory(prefix="silkrein_estimate_") as tmp:
        src, dst, log = (Path(tmp) / n for n in ("in.json", "out.json", "log.txt"))
        src.write_text(json.dumps(spec))
        with log.open("w") as fh:
            proc = subprocess.Popen(
                [*argv, str(src), str(dst)], cwd=tmp, stdout=fh,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
            if token is not None:
                token.on_cancel(lambda: _kill_group(proc))
            try:
                proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                return {"ok": False, "refused": "timeout", "error": (
                    f"{who} did not finish in {timeout_s:g} s and was stopped; raise "
                    f"timeout_s, or use engine={instead!r}")}
            finally:
                _kill_group(proc)
        if token is not None and token.cancelled:
            return {"ok": False, "refused": "cancelled",
                    "error": f"{who} was stopped: the client cancelled the call"}
        try:
            return json.loads(dst.read_text())
        except (OSError, ValueError):
            tail = log.read_text(errors="replace").strip().splitlines()[-3:]
            return {"ok": False, "refused": "crashed", "error": (
                f"{who} ended with exit code {proc.returncode} and no result: "
                + " | ".join(tail)[-400:])}


def _kill_group(proc: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGKILL)
        else:                                          # Windows has no process groups
            proc.kill()
    proc.wait()


def _tet_limit() -> int:
    """The largest mesh this machine's free memory takes, up to ``EMERGE_MAX_TETS``."""
    try:
        text = Path("/proc/meminfo").read_text()
        free_gb = int(re.search(r"MemAvailable:\s+(\d+)", text).group(1)) / 1e6
    except (OSError, AttributeError):
        return EMERGE_MAX_TETS
    return min(EMERGE_MAX_TETS, int(0.9 * free_gb / GB_PER_TET))


def _edge_cells(model: dict, fine_mm: float) -> list:
    """The layers with an edge cell on each part. The current that sets the
    resonance runs at the radiator's edges, so a ground pour is meshed coarser:
    the copper under the port, and any pour four vias or more stitch."""
    at, z_ref = tuple(model["port"]["at"][:2]), model["port"]["origin_mm"][2]
    gap = model["port"]["gap"]

    def ground(ly: dict, q: dict) -> bool:
        if not gap and abs(ly["z_mm"] - z_ref) < 1e-6 and _touches(at, q):
            return True
        return sum(_touches(tuple(v["at"]), q) for v in model["vias"]) >= 4

    out = []
    for ly in model["layers"]:
        is_ground = [ground(ly, q) for q in ly["base"]]
        out.append({
            "z_mm": ly["z_mm"], "carve": ly["carve"],
            "ground": [q for q, g in zip(ly["base"], is_ground, strict=True) if g],
            "pour": [q for q, g in zip(ly["base"], is_ground, strict=True) if not g],
            "top": ly["top"], "ground_mm": GROUND_EDGE * fine_mm, "edge_mm": fine_mm})
    return out


def emerge_solve(model: dict, *, f0_hz: float, mesh: str = "fast",
                 timeout_s: float = DEFAULT_TIMEOUT_S, threads: int | None = None,
                 points_hz: list | None = None, also_hz: list | None = None) -> dict:
    """``board_model``'s output solved by EMerge: the sweep as Z(f), efficiency
    at f0, tetrahedra. ``ok: False`` on a missing package, a crash or a timeout.

    ``points_hz`` are the frequencies solved in place of the even sweep round ``f0_hz``:
    an antenna with two bands needs them in the bands (#924). Air and edge cells still
    follow ``f0_hz``, so give the lower band's. ``also_hz``, some of those points, adds
    the efficiency there as ``efficiency_also``."""
    status = emerge_status()
    if not status["available"]:
        return {"ok": False, "refused": "engine_unavailable", "error": status["why"]}
    level, lam = EMERGE_MESH[mesh], _C_MM / f0_hz
    model, thinned = thin_model(model, f0_hz)
    p = model["port"]
    side = min(max(map(abs, p["u_mm"])), max(map(abs, p["v_mm"])))
    fine = min(level["copper_max_mm"], max(0.25, level["copper_lambda"] * lam))
    spec = {
        **{k: model[k] for k in ("vias", "dielectrics", "bodies")},
        "layers": _edge_cells(model, fine),
        "port": {k: p[k] for k in ("origin_mm", "u_mm", "v_mm", "axis", "z0_ohm")},
        "sweep": {"f_min_hz": SWEEP[0] * f0_hz, "f_max_hz": SWEEP[1] * f0_hz,
                  "n": EMERGE_POINTS, "f0_hz": f0_hz,
                  **({"f_min_hz": min(points_hz), "f_max_hz": max(points_hz),
                      "points_hz": list(points_hz), "also_hz": list(also_hz or ())}
                     if points_hz else {})},
        "mesh": {"resolution": level["resolution"], "max_tets": _tet_limit(),
                 "port_mm": max(0.1, min(0.5, side))},
        "air_mm": EMERGE_AIR * lam, "threads": threads or min(4, os.cpu_count() or 1)}
    worker = Path(__file__).with_name("emerge_worker.py")
    r = _run_child([_emerge_python(), "-I", str(worker)], spec, timeout_s,
                   who="EMerge", instead="openems_quick")
    if not r.get("ok"):
        return r
    s = np.array(r["s11_re"]) + 1j * np.array(r["s11_im"])
    z = p["z0_ohm"] * (1 + s) / (1 - s)
    return {"ok": True, "freq_hz": r["freq_hz"], "re": z.real.tolist(), "im": z.imag.tolist(),
            "efficiency": {k: r["farfield"][k] for k in
                           ("radiation_efficiency", "total_efficiency")},
            **({"efficiency_also": r["farfield_also"]} if r.get("farfield_also") else {}),
            "size": {"tets": r["tets"], "points": r["points"], "peak_memory_gb": r["rss_gb"]},
            "copper": "perfect conductor", "engine_version": r["engine"], "mesh": mesh,
            "left_out": thinned}


def _emerge(ctx: dict) -> dict:
    return emerge_solve(ctx["model"], f0_hz=ctx["f0_hz"], timeout_s=ctx["timeout_s"])


def _openems_status() -> dict:
    from .backend import OpenEMSBackend
    state = OpenEMSBackend().available()
    return {"available": state["available"], "why": state.get("reason")}


def _openems_quick(ctx: dict) -> dict:
    spec = {k: ctx[k] for k in ("port", "f0_hz", "bodies", "band_hz", "bar_db", "quick")}
    # ``kicad_mcp`` puts the packages on this process's path, and a plain pip
    # install has them nowhere else, so the child is told where they are.
    import silkrein
    roots = [str(Path(p).resolve().parent) for p in silkrein.__path__]
    code = (f"import sys; sys.path.extend({roots!r}); "
            "from silkrein.em.openems.antenna_estimate import _quick_child; "
            "_quick_child(sys.argv)")
    return _run_child([sys.executable, "-c", code], {**spec, "pcb": str(ctx["pcb"].resolve())},
                      ctx["timeout_s"], who="the quick openEMS solve", instead="closed_form")


def _quick_child(argv: list) -> None:
    """:func:`~.quick_solve.solve_case` on ``argv[1]``'s case, its sweep to ``argv[2]``."""
    from .quick_solve import solve_case
    ctx = json.loads(Path(argv[1]).read_text())
    r = solve_case(ctx["pcb"], [ctx["port"]], f0_hz=ctx["f0_hz"], bodies=ctx["bodies"],
                   band_hz=ctx["band_hz"], bar_db=ctx["bar_db"], **ctx["quick"])
    Path(argv[2]).write_text(json.dumps(_quick_sweep(r), default=float))


def _quick_sweep(r: dict) -> dict:
    """A quick solve's result as the sweep every engine returns, or why not."""
    if not r["ok"]:
        return {"ok": False, "error": r["error"]}
    if not r["healthy"]:
        why = (f"dropped {r['dropped']} from its mesh" if r.get("dropped") else
               "is not one to grade: " + "; ".join(r["health_reasons"])
               if r.get("health_reasons") else f"did not decay ({r['health']})")
        return {"ok": False, "refused": "unhealthy_run",
                "error": f"the quick openEMS run {why}; run {GATE}"}
    z, far = r["sim"]["z_in_freq_ohm"], (r.get("farfield") or [{}])[0]
    return {"ok": True, "freq_hz": z["freq_hz"], "re": z["re"], "im": z["im"],
            "efficiency": {k: far.get(k) for k in
                           ("radiation_efficiency", "total_efficiency")},
            "size": {"cells": r["cells"], "cell_mm": r["cell_mm"]},
            "copper": "5.8e7 S/m sheet", "warnings": r.get("warnings") or [],
            "caveats": r.get("caveats") or []}


#: name -> ``(status, solve)``; ``solve`` takes the request and returns a sweep.
ENGINES: dict[str, tuple[Callable[[], dict], Callable[[dict], dict] | None]] = {
    "emerge": (emerge_status, _emerge),
    "openems_quick": (_openems_status, _openems_quick),
    "closed_form": (lambda: {"available": True, "why": None}, None),
}


def _pick_engine(engine: str, bodies: list | None = None) -> tuple[str, dict]:
    """The engine to run and why the ones before it were not."""
    if engine != "auto" and engine not in list(ENGINES):
        msg = f"engine must be 'auto' or one of {sorted(ENGINES)}, got {engine!r}"
        raise EstimateRefused(msg)
    passed_over = {}
    for name in (ENGINES if engine == "auto" else (engine,)):
        status = ENGINES[name][0]()
        if status["available"] and not (name == "closed_form" and bodies):
            return name, passed_over
        if status["available"]:
            status = {"why": "it cannot see bodies around the board"}
        passed_over[name] = status["why"]
    msg = "no engine can take this: " + "; ".join(f"{k}: {v}" for k, v in passed_over.items())
    raise EstimateRefused(msg)


# --- the reading ---------------------------------------------------------------


def structure_class(f0_hz: float, port: dict, drawn: list | None = None, *,
                    routed: bool = False, open_arm: bool = True, film: bool = False) -> str:
    """The bench's classes: how the antenna is fed, which frequencies it stands for,
    whether the board is routed, and what is around it. A name the bench has no
    board for has no measured error. ``open_arm=False`` is an antenna the closed form
    finds no arm on: a loop or a slot, or a patch over its ground. ``film`` is a
    laminate under ``FILM_MM``: the bench boards are 0.8 to 1.6 mm."""
    gap = port.get("gap") or port.get("gap_mm")
    base = (("gap_fed" if gap else "trace") if open_arm else
            "loop_or_slot" if gap else "over_ground")
    base += next(name for top, name in CLASS_EDGES_HZ if f0_hz < top)
    kinds = {"metal" if b["material"]["kind"] == "pec" else
             "tissue" if b["material"]["eps_r"] >= TISSUE_EPS_R else "dielectric"
             for b in drawn or []}
    return "+".join([base, *(["routed"] if routed else []), *(["film"] if film else []),
                     *sorted(kinds)])


def _with_band_points(f: np.ndarray, z: np.ndarray, req: dict) -> tuple:
    """The sweep with f0, the band's edges and points across the band interpolated in:
    a band narrower than the sweep's step (GNSS L1 is 2 MHz) has no point of its own."""
    own = np.append(np.linspace(*req["band_hz"], 41), req["f0_hz"])
    grid = np.unique(np.concatenate([f, own[(own >= f[0]) & (own <= f[-1])]]))
    return grid, np.interp(grid, f, z.real) + 1j * np.interp(grid, f, z.imag)


def _sweep_grade(f: np.ndarray, z: np.ndarray, elements: list, req: dict) -> dict:
    from .ifa_lumped_match import grade_network_on_sweep
    f, z = _with_band_points(f, z, req)
    return grade_network_on_sweep(f, z, elements, f0_hz=req["f0_hz"], band_hz=req["band_hz"],
                                  bar_db=req["bar_db"], z0=req["z0"])


def decide(f: np.ndarray, z: np.ndarray, elements: list, req: dict,
           error: dict | None) -> dict:
    """``{decision, worst_in_band_db_range, why}``: does the band hold, or fail,
    wherever the measured error can put the true sweep?

    The antenna's Z(f) is moved in frequency by up to the error, the match is
    cascaded on the moved one (its parts do not move), and the worst in-band
    |S11| is widened by the error in dB."""
    if not error or not error.get("n"):
        return {"decision": TOO_CLOSE, "worst_in_band_db_range": None,
                "why": "no bench board of this class: this engine's error here is not known"}
    shift, slack = GUARD * error["f_pct"] / 100.0, GUARD * error["s11_db"]
    worst = []
    for k in np.linspace(-shift, shift, 13):
        g = _sweep_grade(f * (1 + k), z, elements, req)
        if g["worst_db"] is None or g["coverage"]["band_clipped_by_sweep"]:
            return {"decision": TOO_CLOSE, "worst_in_band_db_range": None,
                    "why": "the sweep does not span the band once moved by the engine's error"}
        worst.append(float(g["worst_db"]))
    lo, hi = min(worst) - slack, max(worst) + slack
    verdict = (CLEAR_PASS if hi <= req["bar_db"] else
               CLEAR_FAIL if lo > req["bar_db"] else TOO_CLOSE)
    return {"decision": verdict, "worst_in_band_db_range": [round(lo, 1), round(min(hi, 0.0), 1)],
            "why": (f"worst in-band |S11| with the resonance moved by +/-{100 * shift:.1f} % and "
                    f"the level by +/-{slack:.1f} dB, against the {req['bar_db']:g} dB bar")}


def _reading(sweep: dict, elements: list, req: dict, error: dict | None) -> dict:
    """The figures of one sweep, graded as the gate grades one."""
    from .antenna_gate import antenna_verdict
    f = np.asarray(sweep["freq_hz"], float)
    z = np.asarray(sweep["re"], float) + 1j * np.asarray(sweep["im"], float)
    f, z = _with_band_points(f, z, req)
    bare = antenna_verdict(f, z.real, z.imag, f0_hz=req["f0_hz"], band_hz=req["band_hz"],
                           z_ref_ohm=req["z0"], s11_max_db=req["bar_db"])
    if not bare["s11"]["passive_ok"]:
        msg = f"the sweep is not passive (|S11| up to {bare['s11']['max_db']} dB); run {GATE}"
        raise EstimateRefused(msg)
    g = _sweep_grade(f, z, elements, req)
    # As the gate has it: the figures are of the antenna with its match, and the
    # antenna's own are under ``bare``.
    zm = g["z_in_ohm"]
    fed = bare if not elements else antenna_verdict(
        f, zm.real, zm.imag, f0_hz=req["f0_hz"], band_hz=req["band_hz"],
        z_ref_ohm=req["z0"], s11_max_db=req["bar_db"])
    res, near = fed["resonance"] or {}, fed["nearest_feature"] or {}
    own, eff = bare["resonance"] or {}, dict(sweep["efficiency"])
    if elements and eff.get("radiation_efficiency") is not None:
        eff["total_efficiency"] = eff["radiation_efficiency"] * (
            1 - 10 ** (g["s11_at_f0_db"] / 10))
    return {
        "f_dip_hz": res.get("f_hz"), "resonance_kind": res.get("kind"),
        "detuning_pct": res.get("detuning_pct"),
        **({"nearest_feature": {k: near[k] for k in ("f_hz", "kind", "detuning_pct")}}
           if near and near["f_hz"] != res.get("f_hz") else {}),
        "s11_at_f0_db": g["s11_at_f0_db"], "s11_min_db": round(float(np.min(g["s11_db"])), 2),
        "worst_in_band_db": g["worst_db"], "covered_frac": g["covered_frac"],
        "z_at_f0_ohm": g["z_at_f0_ohm"],
        "efficiency": {k: None if v is None else round(float(v), 3) for k, v in eff.items()},
        **({"bare": {"f_dip_hz": own.get("f_hz"), "resonance_kind": own.get("kind"),
                     "s11_at_f0_db": bare["s11"]["at_f0_db"],
                     "worst_in_band_db": bare["s11"]["in_band_max_db"]}} if elements else {}),
        **_decide(f, z, elements, req, error)}


def _decide(f: np.ndarray, z: np.ndarray, elements: list, req: dict,
            error: dict | None) -> dict:
    """:func:`decide`, unless the figures are not of this board (#636): it carries a match
    that cannot be graded, or the model left out copper of the antenna. Then neither
    call is clear."""
    why = [*req.get("left_out_of_antenna", [])]
    if req.get("match_problems"):
        why.append("the figures are without the board's match, which cannot be graded: "
                   + "; ".join(req["match_problems"]))
    if not why:
        return decide(f, z, elements, req, error)
    return {"decision": TOO_CLOSE, "worst_in_band_db_range": None, "why": "; ".join(why)}


def _left_out_of_antenna(model: dict, req: dict, antenna_ref: str) -> list[str]:
    """The antenna gate's reasons for copper of the antenna the model has not (#636)."""
    if not model["omitted"]["counts"]:
        return []
    from silkrein.analysis.analysis.antenna_rules import antenna_keepout_report

    from .omitted_copper import gate_view
    rules = antenna_keepout_report(req["pcb"], antenna_ref=antenna_ref)
    view = gate_view(model["omitted"], req["pcb"], antenna_ref,
                     port={"signal_layer": "F.Cu", **req["port"]},
                     radiator_bbox=(rules.get("geometry") or {}).get("radiator_bbox"))
    return [r.removeprefix("rig failure: ") for r in view["reasons"]]


def _figure(name: str, value: Any) -> float:
    """``value`` as a finite number, or a refusal naming the argument."""
    try:
        v = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        v = math.nan
    if not math.isfinite(v):
        msg = f"{name} must be a finite number, got {value!r}"
        raise EstimateRefused(msg)
    return v


def _band(band_hz: Any, f0: float) -> list[float]:
    if band_hz is None:
        return [0.98 * f0, 1.02 * f0]
    pair = list(band_hz) if isinstance(band_hz, (list, tuple)) else []
    band = [_figure("band_hz", b) for b in pair]
    if len(band) != 2 or not SWEEP[0] * f0 < band[0] < band[1] < SWEEP[1] * f0:
        msg = (f"band_hz must be [low, high] in Hz inside {SWEEP[0]:g} to {SWEEP[1]:g} x f0_hz, "
               f"got {band_hz!r}")
        raise EstimateRefused(msg)
    return band


def _board_file(pcb_path: Any) -> Path:
    pcb = Path(pcb_path) if isinstance(pcb_path, (str, Path)) else Path()
    if pcb.suffix != ".kicad_pcb" or not pcb.is_file():
        msg = f"no board at {str(pcb_path)!r}: pcb_path must name a .kicad_pcb file"
        raise EstimateRefused(msg)
    return pcb


def _refuse_chip(pcb: Path, antenna_ref: str) -> None:
    """A chip antenna is refused by its catalog name: its land and feed line can be
    long enough to pass for a short trace antenna."""
    from silkrein.core import sexpr

    from .chip_antenna import resolve_entry
    from .chip_antenna_static import _property
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        if _property(fp, "Reference") != antenna_ref:
            continue
        names = [_property(fp, k) for k in ("Value", "MPN", "MANUFACTURER_PART_NUMBER")]
        for name in filter(None, names):
            entry = None
            with contextlib.suppress(ValueError):
                entry = resolve_entry(name)
            if entry is not None:
                msg = (f"{antenna_ref} is {entry.mpn}, a catalog antenna whose body is not in the "
                       "board file: use openems_chip_antenna_check")
                raise EstimateRefused(msg)


def _match_of_another(pcb: Path, antenna_ref: str) -> list[str]:
    """The antennas the board's match parts name, when none names ``antenna_ref``."""
    from .ifa_lumped_match import MATCH_PROPERTY
    named = set(re.findall(rf'"{MATCH_PROPERTY}"\s+"([^"]*)"', pcb.read_text(errors="replace")))
    return [] if antenna_ref in named else sorted(named)


def _request(pcb_path: Any, antenna_ref: str, f0_hz: float, band_hz: Any, bar_db: float,
             port: dict | None, timeout_s: float) -> dict:
    """Every input checked and settled, or refused."""
    from .ifa_lumped_match import board_match_findings
    from .ifa_result_view import port_from_board
    pcb, f0, bar = _board_file(pcb_path), _figure("f0_hz", f0_hz), _figure("s11_max_db", bar_db)
    if not 1e8 <= f0 <= 1e11:
        msg = f"f0_hz must be in Hz, 1e8 to 1e11; got {f0_hz}"
        raise EstimateRefused(msg)
    if not bar < 0:
        msg = f"s11_max_db must be negative, got {bar_db}"
        raise EstimateRefused(msg)
    limit = _figure("timeout_s", timeout_s)
    if not limit > 0:
        msg = "timeout_s must be > 0"
        raise EstimateRefused(msg)
    if not isinstance(antenna_ref, str) or not antenna_ref:
        msg = f"antenna_ref must be a reference like 'AE1', got {antenna_ref!r}"
        raise EstimateRefused(msg)
    band, source = _band(band_hz, f0), "caller"
    _refuse_chip(pcb, antenna_ref)
    if port is None:
        found = port_from_board(pcb, antenna_ref) or {}
        port, source = found.get("port"), found.get("source")
        if port is None:
            msg = (f"the board carries no port for {antenna_ref!r}"
                   + (f" ({found['note']})" if found.get("note") else "")
                   + "; pass port={'at': [x, y], 'width_mm': w, 'axis': 'x'|'y'} on the feed "
                   "line over ground, or {'at', 'gap_mm', 'width_mm', 'direction'} across a gap")
            raise EstimateRefused(msg)
    _check_port(port)
    match = board_match_findings(pcb, antenna_ref)
    warnings = [*match["warnings"], *(f"the board's match is not in these figures: {p}"
                                      for p in match["problems"])]
    if others := _match_of_another(pcb, antenna_ref):
        warnings.append(f"the board's match parts belong to {others}, not to {antenna_ref!r}: "
                        "this estimate is without them")
    return {"pcb": pcb, "f0_hz": f0, "band_hz": band, "band_declared": band_hz is not None,
            "bar_db": bar, "port": port, "port_source": source,
            "z0": float(port.get("z0", 50.0)), "timeout_s": limit, "warnings": warnings,
            "elements": (match["network"] or {}).get("elements") or [],
            "match_problems": match["problems"], "quick": {}}


def _check_port(port: Any) -> None:
    """The port's keys and numbers; :func:`_neutral_port` checks it against the copper."""
    if not isinstance(port, dict):
        msg = f"port must be a dict with {sorted(_PORT_KEYS)}, got {port!r}"
        raise EstimateRefused(msg)
    if unknown := set(port) - _PORT_KEYS:
        msg = f"port: unknown {sorted(unknown)}; known: {sorted(_PORT_KEYS)}"
        raise EstimateRefused(msg)
    if missing := {"at", "width_mm"} - set(port):
        msg = f"port: missing {sorted(missing)}"
        raise EstimateRefused(msg)
    at = port["at"]
    if not isinstance(at, (list, tuple)) or len(at) != 2:
        msg = f"port: at must be [x, y] in mm, got {at!r}"
        raise EstimateRefused(msg)
    for v in at:
        _figure("port: at", v)
    for key in ("width_mm", "z0"):
        if key in port and not _figure(f"port: {key}", port[key]) > 0:
            msg = f"port: {key} must be > 0, got {port[key]!r}"
            raise EstimateRefused(msg)
    if port.get("axis", "y") not in ("x", "y"):
        msg = f"port: axis must be 'x' or 'y', the way width_mm runs; got {port['axis']!r}"
        raise EstimateRefused(msg)


def _closed_form(req: dict, form: dict) -> dict:
    return {"f_dip_hz": form["f_res_hz"], "resonance_kind": form["kind"],
            "copper_length_mm": form["length_mm"], "eps_eff": form["eps_eff"],
            "s11_at_f0_db": None, "worst_in_band_db": None, "covered_frac": None,
            "z_at_f0_ohm": None, "efficiency": None, "decision": TOO_CLOSE,
            "detuning_pct": round(100 * (form["f_res_hz"] / req["f0_hz"] - 1), 1),
            "why": "a closed form gives the resonance only; it cannot grade a match"}


def antenna_estimate(
    pcb_path: str, f0_hz: float, antenna_ref: str = "AE1", band_hz: list | None = None,
    s11_max_db: float = -10.0, engine: str = "auto", bodies: list | None = None,
    port: dict | None = None, timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict:
    """Ballpark of a board's antenna in minutes, not an hour: is it near the band,
    and is the full solve worth running?

    Returns ``f_dip_hz``, ``s11_at_f0_db``, ``worst_in_band_db``,
    ``covered_frac``, ``z_at_f0_ohm``, ``efficiency`` (radiation and total),
    ``wall_s``, ``expected_error`` (this engine's worst error on ``n`` bench
    boards of this ``structure_class``) and ``decision``: "clear pass", "clear
    fail" or "too close to call, run openems_antenna_gate". A clear call holds
    with the result moved 1.5x that error either way. It is NOT a verdict: only
    openems_antenna_gate grades a board for fab, and nothing is written here.

    ``engine``: "auto" takes the first available of "emerge" (finite elements,
    1-2 min; .github/provision_emerge.py installs it), "openems_quick" (coarse
    openEMS, 1-12 min) and "closed_form" (instant, resonance only, never a call).
    ``engines_passed_over`` says why one was skipped.

    ``band_hz`` [low, high]; default f0 +/-2 %. ``s11_max_db`` is the bar (the
    gate's own default is -6). ``port``: read off the board when it carries one,
    else {"at": [x, y], "width_mm", "axis"} on the feed over ground, or {"at",
    "gap_mm", "width_mm", "direction"} across a gap in one layer. A match the
    board carries is applied as ideal parts; ``bare`` is without it. ``bodies``:
    housing, battery, hand, e.g. {"shape": "housing", "material": "abs",
    "wall_mm": 1.5}.

    Refused: chip antennas (use openems_chip_antenna_check). No bench board, so
    figures but never a clear call: a routed board, a flex film, a slot, loop or
    patch, a hand, a trace antenna under 0.6 or over 7.2 GHz. Refusals come back as
    {"ok": False, "error"}.
    """
    t0 = time.monotonic()
    try:
        req = _request(pcb_path, antenna_ref, f0_hz, band_hz, s11_max_db, port, timeout_s)
        name, passed_over = _pick_engine(engine, bodies)
        model = board_model(req["pcb"], req["port"], f0_hz=req["f0_hz"], bodies=bodies)
        req["left_out_of_antenna"] = _left_out_of_antenna(model, req, antenna_ref)
        try:
            form = closed_form_resonance(model, req["f0_hz"])
        except NoOpenArm:                    # a loop, a slot, a patch: the solvers take it
            if name == "closed_form":
                raise
            form = None
        kind = structure_class(req["f0_hz"], model["port"], model["drawn"],
                               routed=_is_routed(model), open_arm=form is not None,
                               film=_is_film(model))
        error = BENCH[name].get(kind)
        sweep: dict = {}
        if name == "closed_form":
            figures = _closed_form(req, form)
        else:
            sweep = ENGINES[name][1]({**req, "model": model, "bodies": bodies})
            if not sweep.get("ok"):
                return {"ok": False, "engine": name, **sweep,
                        "wall_s": round(time.monotonic() - t0, 1)}
            figures = _reading(sweep, req["elements"], req, error)
    except (ValueError, RuntimeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True, "engine": name, "engines_passed_over": passed_over, **figures,
        "structure_class": kind,
        "expected_error": {**(error or {"n": 0}), "source": "BENCH, worst seen"},
        "wall_s": round(time.monotonic() - t0, 1),
        **{k: sweep[k] for k in ("size", "copper", "engine_version", "left_out", "caveats")
           if k in sweep},
        "f0_hz": req["f0_hz"], "band_hz": req["band_hz"],
        "band_declared": req["band_declared"], "s11_max_db": req["bar_db"],
        "match": "board" if req["elements"] else "none",
        "port": req["port"], "port_source": req["port_source"],
        "bodies": model["drawn"], "warnings": list(dict.fromkeys(
            [*req["warnings"], *model["warnings"], *sweep.get("warnings", [])])),
        "is_verdict": False, "next": GATE}
