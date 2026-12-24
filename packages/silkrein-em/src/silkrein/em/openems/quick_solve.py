"""The quick FDTD tier: one coarse solve, read into the figures a designer asks for.

The verdict recipe (:mod:`.antenna_gate`) spends its time on a 0.3 mm cell and
a 1e-5 ring-down. For choosing between variants — which enclosure gap, which
antenna corner, which arm length — a cell ``QUICK_CELL_MM`` wide with a 1e-3
ring-down answers in a minute or two. ``design/antenna_product_tools_2026-12-22.md``
has the measured error of each cell against the fine one.

**The finest gap is not scaled with the cell.** ``min_gap_mm`` merges mesh lines
closer than itself, and a radiator's short leg or feed pad is a few tenths of a
millimetre from its neighbours. Scaling it with the cell, on a mesh that did not
pin the short's via (``pin_via_lines``), moved the 2.44 GHz fixture's dip to 3 GHz.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np

from .absorber import absorber_cells, min_xy_air_mm
from .antenna_gate import recipe_for
from .ifa_coverage import band_coverage
from .run_health import ONE_PORT_PASSIVITY_MAX_DB, engine_misses, passivity_misses

__all__ = ["NETLESS_NOTE", "QUICK_CELL_MM", "quick_recipe", "read_sweep", "solve_case"]

#: At 2.45 GHz; scales with the wavelength below it.
QUICK_CELL_MM = 0.8
_QUICK_LAMBDA_FRAC = 153            # λ0 / 0.8 mm at 2.45 GHz
#: Background air cell over the fine cell, ``build_general_mesh``'s default.
_BG_RATIO = 5.0
#: In the exporter's census of copper it drew: a note about net-named ports, not about
#: the run (#636).
NETLESS_NOTE = "drawn as netless metal"


def quick_cell_mm(f0_hz: float) -> float:
    """The tier's own cell at ``f0_hz``."""
    return round(max(QUICK_CELL_MM, 299792458e3 / float(f0_hz) / _QUICK_LAMBDA_FRAC), 3)


def quick_recipe(f0_hz: float, **overrides: Any) -> dict:
    """``simulate_ports`` knobs for a quick solve at ``f0_hz``. Any override
    wins, ``resolution_mm`` and ``end_criteria`` included."""
    knobs = {"resolution_mm": quick_cell_mm(f0_hz), "end_criteria": 1e-3,
             "f_min_hz": 0.55 * f0_hz, "f_max_hz": 1.45 * f0_hz}
    knobs.update({k: v for k, v in overrides.items() if v is not None})
    out = recipe_for(f0_hz, **knobs)
    if out["resolution_mm"] > quick_cell_mm(f0_hz) + 1e-9:
        # The absorber is a count of background cells: a coarser cell than the tier's
        # own makes it deeper than a quarter wave of air (refused, #103).
        room = min_xy_air_mm(absorber_cells(out["boundary"]),
                             _BG_RATIO * out["resolution_mm"])
        for key in ("z_air_above_mm", "z_air_below_mm"):
            out[key] = max(out[key], room)
    return out


def read_sweep(freq_hz, re, im, *, f0_hz: float, band_hz=None, bar_db: float = -10.0,
               z0: float = 50.0) -> dict:
    """The dip, the band coverage at ``bar_db`` and Z at ``f0_hz`` of one sweep."""
    f = np.asarray(freq_hz, float)
    z = np.asarray(re, float) + 1j * np.asarray(im, float)
    s = 20 * np.log10(np.maximum(np.abs((z - z0) / (z + z0)), 1e-6))
    i = int(np.argmin(s))
    zf = np.interp(f0_hz, f, z.real) + 1j * np.interp(f0_hz, f, z.imag)
    cov = band_coverage(f, s, bar_db=bar_db, band_hz=band_hz, f0_hz=f0_hz)
    return {"f_dip_hz": float(f[i]), "s11_min_db": round(float(s[i]), 2),
            "dip_at_sweep_edge": i in (0, len(f) - 1),
            "s11_at_f0_db": round(float(np.interp(f0_hz, f, s)), 2),
            "z_at_f0_ohm": [round(float(zf.real), 1), round(float(zf.imag), 1)],
            "worst_in_band_db": cov.get("worst_db"),
            "covered_frac": cov.get("covered_frac")}


def _unusable(sim: dict, z0: float) -> list[str]:
    """Why the figures of ``sim`` are not ones to use: the antenna gate's own run
    rule (:mod:`.run_health`), and any geometry the mesh dropped (#636)."""
    health, zf = sim.get("engine_health") or {}, sim["z_in_freq_ohm"]
    z = np.asarray(zf["re"], float) + 1j * np.asarray(zf["im"], float)
    with np.errstate(divide="ignore", invalid="ignore"):
        s11 = 20 * np.log10(np.maximum(np.abs((z - z0) / (z + z0)), 1e-12))
    return [*engine_misses(health, refuse_no_evidence=True),
            *passivity_misses({"s11": s11.tolist()}, passivity_max_db=ONE_PORT_PASSIVITY_MAX_DB),
            *(f"the mesh dropped {d}" for d in health.get("dropped_primitives") or [])]


def solve_case(pcb_path: Path | str, ports: list[dict], *, f0_hz: float,
               band_hz=None, bar_db: float = -10.0, signal_layer: str = "F.Cu",
               ref_layer: str = "B.Cu", driven_port: int = 0, bodies: list | None = None,
               farfield: bool | list = True, sim_dir: str | None = None,
               **recipe: Any) -> dict:
    """One quick solve of a board, with whatever surrounds it, read into
    :func:`read_sweep`'s figures plus efficiency and gain at ``f0_hz`` (or at the
    frequencies ``farfield`` lists).

    Returns ``{ok, ...figures, efficiency, health, warnings, caveats, cells, wall_s,
    sim}``; ``sim`` is the raw :func:`~.run_ports.simulate_ports` result, ``warnings``
    what it says of this run, ``caveats`` what holds for every run with this loss
    model (#662; the antenna gate lists it there too).
    ``ok: False`` carries ``error`` instead. ``healthy: False`` marks a run the antenna
    gate would refuse as a bad rig, for ``health_reasons`` (``dropped`` names geometry
    the mesh did not hold): do not use its figures."""
    from .run_ports import simulate_ports
    t0 = time.monotonic()
    sim = simulate_ports(
        pcb_path, ports, signal_layer=signal_layer, ref_layer=ref_layer,
        driven_port=driven_port, bodies=bodies, sim_dir=sim_dir,
        farfield_hz=[f0_hz] if farfield is True else farfield or None,
        **quick_recipe(f0_hz, **recipe))
    if not sim.get("ok"):
        return {"ok": False, "error": sim.get("error"), "sim": sim}
    zf, health = sim["z_in_freq_ohm"], sim.get("engine_health") or {}
    z0 = float(ports[driven_port].get("z0", 50.0))
    out = {"ok": True, **read_sweep(
        zf["freq_hz"], zf["re"], zf["im"], f0_hz=f0_hz, band_hz=band_hz, bar_db=bar_db, z0=z0)}
    if sim.get("farfield"):
        out["farfield"] = sim["farfield"]
    dropped = health.get("dropped_primitives") or []
    if dropped:
        out["dropped"] = dropped               # geometry the mesh did not hold
    reasons = _unusable(sim, z0)
    loss_note = (sim.get("loss_model") or {}).get("caveat")
    return {**out, "healthy": not reasons, "health": health.get("verdict"),
            "health_reasons": reasons, "warnings": [
                w for w in sim.get("warnings") or [] if NETLESS_NOTE not in w and w != loss_note],
            "caveats": [loss_note] if loss_note else [],
            "cells": sim["mesh"].get("estimated_cells"),
            "cell_mm": sim["mesh"].get("resolution_mm"),
            "wall_s": round(time.monotonic() - t0, 1), "sim": sim}
