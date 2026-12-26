"""Tune a planar antenna on the file that ships, where it ships.

:func:`tune_planar_antenna` starts from the closed-form length, emits the board,
solves that file (:func:`~.quick_solve.solve_case`) and moves ONE number — the
copper length — by the measured ``f_dip / f0``. A straight half-wave part
follows that ratio one to one; a folded one follows it more slowly, so from the
second solve on the exponent is the one just measured.

``environment`` is what the antenna is mounted on or in. A flex antenna is a
sticker: its frequency on the housing wall is the one that counts, so the search
runs with the wall in place and the finished board is solved once more without
it, to say what the wall does.

The result is always a length that WAS solved, never the last step's prediction.
"""
from __future__ import annotations

import math
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from .bodies import parse_bodies
from .planar_antenna import (
    antenna_layout,
    emit_planar_antenna_board,
    expand_environment,
    gap_port_from_board,
    resolve_substrate,
    solver_substrate,
    wall_contrast_mm,
)

__all__ = ["next_length_mm", "tune_planar_antenna"]

#: Bounds on ``p`` in ``f ~ 1 / length**p``.
_EXPONENT = (0.35, 1.6)
#: A step never changes the length by more than this fraction.
_MAX_STEP = 0.35
#: A dip this close to f0 is centred: more length steps chase the mesh.
_CENTRED = 0.005
_FIGURES = ("f_dip_hz", "s11_min_db", "s11_at_f0_db", "z_at_f0_ohm", "worst_in_band_db",
            "covered_frac", "healthy", "cell_mm", "wall_s")
_FARFIELD = ("radiation_efficiency", "total_efficiency", "directivity_dbi",
             "realized_gain_dbi")


def next_length_mm(history: list[dict], f0_hz: float, root_mm: float) -> tuple[float, float]:
    """``(length, exponent)`` for the next solve. ``root_mm`` is the part of the
    electrical length that the tuned copper does not include (the feed's half).

    Once one solve read above f0 and another below, the answer lies between
    their lengths and the step is a log interpolation of the two. A monopole on
    a small ground plane has two dips a slope alone would jump between."""
    a = history[-1]
    total = a["length_mm"] + root_mm
    lo, hi = _bracket(history, f0_hz)
    p = 1.0
    if len(history) > 1:
        b = history[-2]
        dl = math.log(total / (b["length_mm"] + root_mm))
        df = math.log(b["f_dip_hz"] / a["f_dip_hz"])
        if abs(dl) > 2e-3:
            p = min(max(df / dl, _EXPONENT[0]), _EXPONENT[1])
    if lo is not None and hi is not None:
        l0, l1 = lo["length_mm"] + root_mm, hi["length_mm"] + root_mm
        frac = math.log(lo["f_dip_hz"] / f0_hz) / math.log(lo["f_dip_hz"] / hi["f_dip_hz"])
        return l0 * (l1 / l0) ** min(max(frac, 0.15), 0.85) - root_mm, round(p, 3)
    scale = (a["f_dip_hz"] / f0_hz) ** (1.0 / p)
    scale = min(max(scale, 1 - _MAX_STEP), 1 + _MAX_STEP)
    return total * scale - root_mm, round(p, 3)


def _bracket(history: list[dict], f0_hz: float) -> tuple[dict | None, dict | None]:
    """The longest length that read high and the shortest that read low, if the
    first is the shorter of the two."""
    high = [r for r in history if r["f_dip_hz"] > f0_hz]
    low = [r for r in history if r["f_dip_hz"] <= f0_hz]
    if not high or not low:
        return None, None
    lo, hi = max(high, key=_length), min(low, key=_length)
    return (lo, hi) if _length(lo) < _length(hi) else (None, None)


def _length(row: dict) -> float:
    return row["length_mm"]


def _rank(row: dict, f0_hz: float) -> tuple:
    """Lower is better: a dead run last, then coverage, then the worst point of
    the band (without a band, the distance from f0)."""
    cov = row["covered_frac"] if row["covered_frac"] is not None else 0.0
    off = abs(row["f_dip_hz"] / f0_hz - 1)
    worst = row["worst_in_band_db"]
    return (not row["healthy"], -round(cov, 3), off if worst is None else worst, off)


def _solve(layout: dict, sub: dict, environment: list | None, solve: Callable, work: Path,
           tag: str, **knobs: Any) -> dict:
    """One solve of ``layout``: the row the history keeps, or ``{"error"}``."""
    bodies = expand_environment(environment, layout["outline"])
    slab, placed, film = solver_substrate(sub, bodies, layout["outline"], layout["f0_hz"])
    pcb = work / f"{tag}.kicad_pcb"
    emit_planar_antenna_board(layout, slab, pcb)
    out = solve(pcb, [gap_port_from_board(pcb)], f0_hz=layout["f0_hz"],
                bodies=placed or None, **knobs)
    if not out.get("ok"):
        return {"error": out.get("error") or "the solve failed"}
    ff = (out.get("farfield") or [{}])[0]
    zf = (out.get("sim") or {}).get("z_in_freq_ohm")
    at_dip = [round(float(np.interp(out["f_dip_hz"], zf["freq_hz"], zf[k])), 1)
              for k in ("re", "im")] if zf else out["z_at_f0_ohm"]
    return {"length_mm": layout["length_mm"], "feed_frac": layout.get("feed_frac"),
            "z_at_dip_ohm": at_dip,
            **{k: out.get(k) for k in _FIGURES}, "health": out.get("health"),
            **({"health_reasons": out["health_reasons"]} if out.get("health_reasons") else {}),
            **{k: ff.get(k) for k in _FARFIELD}, "film": film["how"],
            **({"dropped": out["dropped"]} if out.get("dropped") else {}),
            "at_sweep_edge": bool(out.get("dip_at_sweep_edge"))}


def _slot_frac(row: dict) -> float:
    """The slot's feed position for 50 ohm: R at the feed goes as ``sin^2(pi x)``,
    so the measured mismatch at the dip says where 50 is. Only |S11| survives at
    the dip; a feed near the end reads low, so an under-matched slot moves in."""
    r = row["z_at_dip_ohm"][0]
    s = math.sin(math.pi * row["feed_frac"]) * math.sqrt(50.0 / max(r, 5.0))
    return min(max(math.asin(min(s, 1.0)) / math.pi, 0.03), 0.4)


def tune_planar_antenna(
    structure: str, f0_hz: float, *, substrate: str | dict = "flex",
    band_hz: list | None = None, bar_db: float = -10.0, environment: list | None = None,
    max_solves: int = 4, tol_pct: float = 1.0, compare_bare: bool = True,
    solve: Callable | None = None, layout_knobs: dict | None = None,
    solve_knobs: dict | None = None,
) -> dict:
    """Search the copper length of one antenna until the band is covered at
    ``bar_db`` or, without a band, the dip is within ``tol_pct`` of ``f0_hz`` and
    under ``bar_db``.

    Returns ``{ok, met, layout, substrate, best, history, bare, stop_reason}``.
    ``best`` and ``bare`` are the figures of a solve; ``bare`` only with an
    ``environment``. ``solve`` replaces :func:`~.quick_solve.solve_case` (tests).
    ``max_solves=0`` returns the closed-form layout, unsolved."""
    if solve is None:
        from .quick_solve import solve_case as solve
    sub = resolve_substrate(substrate)
    knobs = dict(layout_knobs or {})
    layout = antenna_layout(structure, f0_hz, sub, **knobs)
    bodies = expand_environment(environment, layout["outline"])
    parse_bodies(bodies, board_bbox_mm=tuple(layout["outline"]), z_board_mm=(-0.1, 0.0),
                 f_hz=f0_hz)                        # refuse now, not after a solve
    if wall := wall_contrast_mm(bodies, tuple(layout["outline"]), f0_hz):
        layout = antenna_layout(structure, f0_hz, sub, **knobs, wall_mm=wall)
    run = {"band_hz": band_hz, "bar_db": bar_db, **(solve_knobs or {})}
    rows: list[dict] = []
    layouts: list[dict] = []
    stop = "max_solves"
    with tempfile.TemporaryDirectory(prefix="planar_antenna_") as tmp:
        work = Path(tmp)
        for i in range(max_solves):
            row = _solve(layout, sub, environment, solve, work, f"i{i}", **run)
            if "error" in row:
                return {"ok": False, "error": row["error"], "history": rows}
            rows.append(row)
            layouts.append(layout)
            if done := _done(row, f0_hz, band_hz, tol_pct, bar_db):
                stop = done
                break
            if i + 1 == max_solves:
                break
            if not row["healthy"]:
                stop = ("the solve is not healthy (see health, health_reasons): its figures "
                        "cannot tune")
                break
            if structure != "slot" and abs(row["f_dip_hz"] / f0_hz - 1) <= _CENTRED:
                stop = ("centred on f0 and the target is still not met: length cannot "
                        "help; a wider trace, more room, or a matching network can")
                break
            length, row["exponent"] = next_length_mm(rows, f0_hz, layout["root_mm"])
            if structure == "slot":
                knobs["feed_frac"] = _slot_frac(row)
            try:
                layout = antenna_layout(structure, f0_hz, sub, length_mm=length,
                                        **{**knobs, "fold": layout["fold"]})
            except ValueError as exc:
                stop = f"the next length does not fit: {exc}"
                break
        best = min(range(len(rows)), key=lambda k: _rank(rows[k], f0_hz)) if rows else None
        out = {"ok": True, "met": best is not None and bool(
                   _done(rows[best], f0_hz, band_hz, tol_pct, bar_db)),
               "layout": layout if best is None else layouts[best], "substrate": sub,
               "best": None if best is None else rows[best], "history": rows,
               "stop_reason": stop if rows else "not solved: max_solves=0", "bare": None,
               "bar_db": bar_db}
        if environment and compare_bare and rows:
            row = _solve(out["layout"], sub, None, solve, work, "bare", **run)
            out["bare"] = row
    return out


def _done(row: dict, f0_hz: float, band_hz: list | None, tol_pct: float,
          bar_db: float) -> str | None:
    if not row["healthy"] or row["at_sweep_edge"]:
        return None
    if band_hz is not None:
        if (row["covered_frac"] or 0) < 0.999:
            return None
        return f"band covered with {max(bar_db - row['worst_in_band_db'], 0.0):.1f} dB to spare"
    near = abs(row["f_dip_hz"] / f0_hz - 1) * 100 <= tol_pct and row["s11_min_db"] <= bar_db
    return f"dip within {tol_pct:g} %" if near else None
