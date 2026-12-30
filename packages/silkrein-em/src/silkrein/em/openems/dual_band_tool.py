"""The MCP tool for one trace antenna on two bands (#924): 2.4 and 5 GHz Wi-Fi.

From a board size to a tuned ``.kicad_pcb``: the copper is :mod:`.dual_band_board`, the
search :mod:`.dual_band_tune`, the solver EMerge on the very file that is written
(:func:`solve_shape`). openEMS then grades that file with ``openems_antenna_gate``.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .dual_band_board import Board, Shape, layout_of, write_board
from .dual_band_tune import (
    SHIFT,
    Band,
    dip_rooms,
    read_band,
    solve_points,
    start_shape,
    tune_dual_band,
)
from .planar_antenna_tool import RESULT_SUFFIX, _keep_replaced

__all__ = ["solve_shape", "synthesize_dual_band_antenna"]

#: The bands this structure has been drawn for. Elsewhere the side-arm may not resonate
#: where the start shape puts it, and the solves would be spent on finding that out.
_LOW_HZ, _RATIO = (2.0e9, 3.0e9), (1.9, 2.5)
_DEPTH_MM, _LAMINATE_MM = (6.0, 15.0), (0.4, 2.0)
_MEASURED_WIDTH_MM = 30.0
#: A margin the quick solver's own error can eat, dB: its worst on a trace board.
_SOLVER_DB = 1.8


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pair(v: object) -> bool:
    return (isinstance(v, (list, tuple)) and len(v) == 2 and all(map(_is_number, v)))


def _check(out_pcb: str, board_mm: list, depth: float, low: list, high: list,
           bars: tuple, max_solves: int) -> str | None:
    """What is wrong with the request, before a solve is spent on it."""
    out = Path(str(out_pcb))
    low_ok = _pair(low) and _LOW_HZ[0] <= low[0] < low[1] <= _LOW_HZ[1]
    ratio = sum(high) / sum(low) if low_ok and _pair(high) else 0.0
    depth_ok = _is_number(depth) and _DEPTH_MM[0] <= depth <= _DEPTH_MM[1]
    checks = (
        (out.name.endswith(".kicad_pcb"), f"out_pcb must end in .kicad_pcb, got {out_pcb!r}"),
        (out.parent.is_dir(), f"out_pcb: no such directory {str(out.parent)!r}"),
        (depth_ok, (f"antenna_depth_mm must be {_DEPTH_MM[0]:g} to {_DEPTH_MM[1]:g}, "
                    f"got {depth!r}")),
        (_pair(board_mm) and depth_ok and 10 <= board_mm[0] <= 200
         and 20 <= board_mm[1] - depth <= 200,
         (f"board_mm must be [width, length] in mm, up to 200, with 20 mm of ground or more "
          f"behind the antenna strip; got {board_mm!r}")),
        (low_ok, (f"low_band_hz must be [low, high] in hertz within {_LOW_HZ[0] / 1e9:g}-"
                  f"{_LOW_HZ[1] / 1e9:g} GHz, got {low!r}")),
        (_pair(high) and high[0] < high[1] and _RATIO[0] <= ratio <= _RATIO[1],
         (f"high_band_hz must be [low, high] in hertz, its middle {_RATIO[0]:g} to "
          f"{_RATIO[1]:g} times the low band's; got {high!r}")),
        (all(_is_number(b) and -30 <= b < 0 for b in bars),
         f"low_max_db and high_max_db must be negative dB down to -30, got {list(bars)!r}"),
        (isinstance(max_solves, int) and not isinstance(max_solves, bool)
         and 0 <= max_solves <= 20, f"max_solves must be 0 to 20, got {max_solves!r}"),
    )
    if bad := next((text for fine, text in checks if not fine), None):
        return bad
    from . import gate_bands
    if bad := gate_bands.problem([{"band_hz": list(high)}], list(low)):
        return f"high_band_hz: {bad}"
    if gate_bands.window([list(low), list(high)]) is None:
        return "low_band_hz and high_band_hz are too far apart for one solve of the gate"
    return None


def solve_shape(shape: Shape, board: Board, bands: list[Band], pcb: Path,
                *, mesh: str = "fast") -> dict:
    """``shape`` written to ``pcb`` and that file solved by EMerge over both bands."""
    from .antenna_estimate import board_model, emerge_solve
    f0 = bands[0].mid_hz
    port = write_board(shape, board, f0, pcb)["port"]
    points = solve_points(bands)
    top = min(points, key=lambda f: abs(f - bands[1].mid_hz))
    model = board_model(pcb, port, f0_hz=f0)
    r = emerge_solve(model, f0_hz=f0, mesh=mesh,
                     points_hz=points, also_hz=[top])
    if not r.get("ok"):
        return r
    z, z0 = np.array(r["re"]) + 1j * np.array(r["im"]), float(port.get("z0", 50.0))
    return {"ok": True, "freq_hz": np.array(r["freq_hz"]), "s11": (z - z0) / (z + z0),
            "efficiency": [r["efficiency"], *r["efficiency_also"]], "size": r["size"],
            "engine": r["engine_version"], "warnings": model["warnings"]}


def synthesize_dual_band_antenna(
    out_pcb: str, board_mm: list, antenna_depth_mm: float = 8.0,
    low_band_hz: list | None = None, high_band_hz: list | None = None,
    low_max_db: float = -10.0, high_max_db: float = -6.0,
    substrate: str | dict = "fr4", max_solves: int = 12,
) -> dict:
    """Synthesize one printed antenna for 2.4 and 5 GHz Wi-Fi: board size in, tuned board out.

    An inverted-F for the low band with a grounded side-arm beside its feed for the high
    one. Writes a ``.kicad_pcb`` (footprint ``AE1``, 50 ohm feed, port, keepout, ground)
    and tunes five lengths on that file with EMerge: 3-5 min a solve, ``max_solves`` at
    most, often fewer. ``max_solves=0`` writes the start shape in a second, untuned.

    ``board_mm`` ``[width, length]``: the antenna takes a strip ``antenna_depth_mm`` deep
    along the whole width at the far end; the rest is ground. The arm fits from about
    22 mm of width; 30 x 50 mm is what was measured. Depth is bandwidth, up to 10.5 mm.
    ``low_band_hz`` / ``high_band_hz`` default to 2.400-2.4835 and 5.150-5.850 GHz,
    ``low_max_db`` / ``high_max_db`` are the |S11| each must stay under. ``substrate``:
    ``"fr4"`` (1.6 mm board) or ``{"base": "fr4", "thickness_mm": 1.0, ...}``.

    Returns ``{ok, met, bands, if_shifted, board, shape, history, notes, next}``.
    ``met``: both bands are under their figure in the quick solve. ``bands``: worst |S11|,
    where, margin, efficiency. ``if_shifted``: the same with the antenna 2 % low and high
    in frequency, what a housing or another laminate batch does. ``history``: every shape
    solved. A board already at ``out_pcb`` is kept (``replaced``).

    NOT a verdict: run ``next``, the openEMS gate on both bands, before ordering. Not
    covered: Wi-Fi 6E, a housing, matching parts, a folded arm. Needs EMerge
    (.github/provision_emerge.py).
    """
    low = low_band_hz if low_band_hz is not None else [2.4e9, 2.4835e9]
    high = high_band_hz if high_band_hz is not None else [5.15e9, 5.85e9]
    if bad := _check(out_pcb, board_mm, antenna_depth_mm, low, high,
                     (low_max_db, high_max_db), max_solves):
        return {"ok": False, "error": bad}
    from .antenna_estimate import emerge_status
    if max_solves and not (status := emerge_status())["available"]:
        return {"ok": False, "error": f"{status['why']}; max_solves=0 writes the start shape "
                                      "without the solver"}
    bands = [Band(*map(float, low), float(low_max_db)),
             Band(*map(float, high), float(high_max_db))]
    try:
        board, material = _board(board_mm, float(antenna_depth_mm), substrate)
        tuned = _tune(board, bands, max_solves)
        kept = _keep_replaced(Path(out_pcb))
        made = write_board(tuned["shape"], board, bands[0].mid_hz, out_pcb, material=material,
                           tuned=tuned["best"] is not None)
        out = _result(tuned, made, bands)
        out["result_file"] = _save(Path(made["path"]), out)
    except (ValueError, RuntimeError, OSError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    return {**out, **({"replaced": kept} if kept else {})}


def _board(board_mm: list, depth: float, substrate: str | dict) -> tuple[Board, str]:
    from .planar_antenna import resolve_substrate
    sub = resolve_substrate(substrate)
    if not _LAMINATE_MM[0] <= sub["thickness_mm"] <= _LAMINATE_MM[1]:
        msg = (f"substrate: this antenna is for a rigid board {_LAMINATE_MM[0]:g} to "
               f"{_LAMINATE_MM[1]:g} mm thick, got {sub['thickness_mm']:g}")
        raise ValueError(msg)
    if abs(sub["copper_mm"] - 0.035) > 1e-9:
        msg = "substrate: the board is written with 0.035 mm copper; leave copper_mm out"
        raise ValueError(msg)
    return Board(width_mm=float(board_mm[0]), ground_mm=round(float(board_mm[1]) - depth, 6),
                 depth_mm=depth, h_mm=sub["thickness_mm"], eps_r=sub["eps_r"],
                 loss_tangent=sub["loss_tangent"], solder_mask=sub["coverlay"],
                 edge_mm=sub["edge_mm"]), sub["material"]


def _tune(board: Board, bands: list[Band], max_solves: int) -> dict:
    """``{shape, best, history, stop_reason}``; ``best`` is None when nothing was solved."""
    shape = start_shape(board, bands)
    if (need := shape.arm + 2 * board.edge_mm + shape.width) > board.width_mm:
        msg = (f"the {shape.arm:.1f} mm long arm needs {need:.1f} mm of board width, "
               f"board_mm[0] is {board.width_mm:g}: a wider board, or a deeper antenna_depth_mm "
               "for a shorter arm")
        raise ValueError(msg)
    layout_of(shape, board, bands[0].mid_hz)     # before anything is solved or put aside
    if not max_solves:
        return {"shape": shape, "best": None, "history": [],
                "stop_reason": "not solved: max_solves=0"}
    with tempfile.TemporaryDirectory(prefix="dual_band_") as tmp:
        t = tune_dual_band(board, bands, max_solves=max_solves, solve=lambda s: solve_shape(
            s, board, bands, Path(tmp) / "shape.kicad_pcb"))
    return {"shape": t["best"]["shape"], **t}


def why_not(board_mm: list, depth: float, bands: list[Band], substrate: str | dict) -> str | None:
    """What :func:`synthesize_dual_band_antenna` would refuse this board for."""
    spans = [[b.lo_hz, b.hi_hz] for b in bands]
    if bad := _check("a.kicad_pcb", board_mm, depth, *spans, tuple(b.bar_db for b in bands), 0):
        return bad
    try:
        _tune(_board(board_mm, depth, substrate)[0], bands, 0)
    except (ValueError, TypeError) as exc:
        return str(exc)
    return None


def _view(row: dict) -> dict:
    return {"changed": row["why"], **row["shape"].as_dict(),
            "worst_db": [b["worst_db"] for b in row["bands"]],
            "dip_hz": [round(b["dip_hz"]) for b in row["bands"]],
            "met": row["met"], "over_goal_db": round(row["over_goal_db"], 2)}


def _result(tuned: dict, made: dict, bands: list[Band]) -> dict:
    best, shape = tuned["best"], tuned["shape"]
    pcb = made["path"]
    call = (f"openems_antenna_gate(pcb_path={pcb!r}, antenna_ref={made['antenna_ref']!r}, "
            f"f0_hz={bands[0].mid_hz:.0f}, band_hz={[bands[0].lo_hz, bands[0].hi_hz]}, "
            f"s11_max_db={bands[0].bar_db:g}, also_bands=[{{'band_hz': "
            f"{[bands[1].lo_hz, bands[1].hi_hz]}, 's11_max_db': {bands[1].bar_db:g}}}])")
    out: dict[str, Any] = {
        "ok": True, "met": False, "is_verdict": False, "stop_reason": tuned["stop_reason"],
        "board": made, "shape": shape.as_dict(),
        "history": [_view(r) for r in tuned["history"]],
        "notes": [("the feed is a 50 ohm line to a port over the ground; a housing, a hand or "
                   "parts in the keepout move both bands")],
        "next": [call, "ensure_project_file(pcb_path, fab_profile=...) before run_drc"]}
    if not made["solder_mask"]:
        out["notes"].append("no solder mask is declared, so these are figures for bare copper: a "
                            "coat lowers both bands by 1 to 2 %; declare the fab's as substrate"
                            "={'coverlay': {'thickness_mm': ..., 'epsilon_r': ...}}")
    if made["board_l_mm"] < _MEASURED_WIDTH_MM:
        out["notes"].append(f"the board is narrower than the {_MEASURED_WIDTH_MM:g} mm one this "
                            "antenna was measured on; the ground is half of it")
    if best is None:
        out["notes"].insert(0, "NOT SOLVED: this is the start shape; tune it before ordering")
        return out
    out["bands"] = [
        {**{k: b[k] for k in ("band_hz", "dip_hz", "worst_db", "worst_at_hz", "bar_db", "met",
                              "covered_frac")},
         "margin_db": round(b["bar_db"] - b["worst_db"], 2),
         **{k: round(e[k], 3) for k in ("radiation_efficiency", "total_efficiency")}}
        for b, e in zip(best["bands"], best["solve"]["efficiency"], strict=True)]
    out["met"] = all(b["met"] for b in out["bands"])
    out["if_shifted"] = {
        f"{100 * d:+.0f} %": [
            {k: r[k] for k in ("worst_db", "met")}
            for r in (read_band(best["freq_hz"], best["s11"], b, d) for b in bands)]
        for d in (-SHIFT, SHIFT)}
    out["engine"] = best["solve"]["engine"]
    out["notes"][:0] = _warnings(out)
    out["notes"] += best["solve"].get("warnings", [])
    if out["stop_reason"].startswith("a solve failed"):
        out["notes"].insert(0, out["stop_reason"] + "; the shapes solved before it stand")
    return out


def _warnings(out: dict) -> list[str]:
    said = [f"{b['band_hz'][0] / 1e9:g}-{b['band_hz'][1] / 1e9:g} GHz: worst "
            f"{b['worst_db']:g} dB" for b in out["bands"]]
    notes = [f"NOT MET: {text}, against {b['bar_db']:g} dB; the board is the best shape solved "
             f"({out['stop_reason']})"
             for b, text in zip(out["bands"], said, strict=True) if not b["met"]]
    notes += [f"{text} is under {b['bar_db']:g} dB by only {b['margin_db']:.1f} dB, less than "
              f"the quick solver's own error of up to {_SOLVER_DB:g} dB"
              for b, text in zip(out["bands"], said, strict=True)
              if b["met"] and b["margin_db"] < _SOLVER_DB]
    rooms = dip_rooms([Band(*b["band_hz"], b["bar_db"]) for b in out["bands"]])
    for b, room, which in zip(out["bands"], rooms, ("lower", "upper"), strict=True):
        off = 2 * b["dip_hz"] / sum(b["band_hz"]) - 1
        if abs(off) > room:
            notes.append(f"the {which} resonance is {100 * off:+.1f} % off its band's middle: "
                         "the gate may refuse it for that")
    for way, rows in out["if_shifted"].items():
        notes += [f"{way} in frequency and {b['band_hz'][0] / 1e9:g}-{b['band_hz'][1] / 1e9:g} "
                  f"GHz reads {r['worst_db']:g} dB, over its {b['bar_db']:g} dB"
                  for b, r in zip(out["bands"], rows, strict=True) if b["met"] and not r["met"]]
    return notes


def _save(pcb: Path, out: dict) -> str:
    side = pcb.with_name(pcb.stem + RESULT_SUFFIX)
    side.write_text(json.dumps({
        "schema": "silkrein.dual_band_antenna_result/1",
        "pcb_sha256": hashlib.sha256(pcb.read_bytes()).hexdigest(),
        "recorded_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "result": out}, indent=1, default=str))
    return str(side)
