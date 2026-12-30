"""The MCP tool that builds an antenna the caller draws (#1085).

From a spec (:mod:`.antenna_kit_geometry`), or a starter for a board and a band, to a tuned
``.kicad_pcb``: EMerge solves the very file that is written, the tuner turns the parameters
the spec leaves free, and the answer says what each of them does. openEMS then grades the
file with ``openems_antenna_gate``.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import math
import tempfile
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from .antenna_kit_board import write_kit_board
from .antenna_kit_geometry import Drawing, draw, tunable
from .antenna_kit_starters import STARTERS, starter
from .antenna_kit_tune import GOALS, solve_points, tune
from .antenna_match_reading import match_reading, matching_rig, q_and_limit
from .dual_band_tune import SHIFT, Band, read_band
from .planar_antenna_tool import RESULT_SUFFIX, SWEEP_SUFFIX, _keep_replaced

__all__ = ["check_strip", "construct_antenna", "read_bands", "solve_drawing"]

_F_HZ = (0.3e9, 8e9)
_GATE_SPAN = 3.0                # openems_antenna_gate solves bands this far apart in one run


def read_bands(bands: Any) -> list[Band]:
    """``[{"band_hz": [lo, hi], "s11_max_db": -10}, ...]``, or a bare ``[lo, hi]`` a band,
    lowest first."""
    if not isinstance(bands, (list, tuple)) or not bands or len(bands) > 4:
        msg = f"bands must be a list of 1 to 4 {{'band_hz': [low, high]}}, got {bands!r}"
        raise ValueError(msg)
    out = []
    for i, b in enumerate(bands):
        row = b if isinstance(b, dict) else {"band_hz": b}
        pair, bar = row.get("band_hz"), row.get("s11_max_db", -10.0)
        if extra := set(row) - {"band_hz", "s11_max_db"}:
            msg = f"bands[{i}]: unknown {sorted(extra)}; known: band_hz, s11_max_db"
            raise ValueError(msg)
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or not all(_number(v) for v in pair) or not _F_HZ[0] <= pair[0] < pair[1]
                or pair[1] > _F_HZ[1] or sum(pair) / 2 * 0.5 < pair[1] - pair[0]):
            msg = (f"bands[{i}]: band_hz must be [low, high] in hertz, {_F_HZ[0] / 1e9:g} to "
                   f"{_F_HZ[1] / 1e9:g} GHz and at most half its middle wide; got {pair!r}")
            raise ValueError(msg)
        if not _number(bar) or not -30 <= bar < 0:
            msg = f"bands[{i}]: s11_max_db must be a negative dB down to -30, got {bar!r}"
            raise ValueError(msg)
        out.append(Band(float(pair[0]), float(pair[1]), float(bar)))
    out.sort(key=lambda b: b.lo_hz)
    if any(a.hi_hz >= b.lo_hz for a, b in pairwise(out)):
        msg = "bands overlap: give one band that spans both"
        raise ValueError(msg)
    return out


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def solve_drawing(d: Drawing, bands: list[Band], pcb: Path, *, mesh: str = "fast",
                  wide: bool = True) -> dict:
    """``d`` written to ``pcb`` and that file solved by EMerge over ``bands``."""
    from .antenna_estimate import board_model, emerge_solve
    f0 = bands[0].mid_hz
    port = write_kit_board(d, f0, pcb)["port"]
    points = solve_points(bands, wide=wide)
    mids = [min(points, key=lambda f, b=b: abs(f - b.mid_hz)) for b in bands]
    also = sorted(set(mids) - {mids[0]})
    model = board_model(pcb, port, f0_hz=f0)
    r = emerge_solve(model, f0_hz=mids[0], mesh=mesh, points_hz=points, also_hz=also)
    if not r.get("ok"):
        return r
    z = np.array(r["re"]) + 1j * np.array(r["im"])
    at = dict(zip([mids[0], *also], [r["efficiency"], *r.get("efficiency_also", [])],
                  strict=True))
    return {"ok": True, "freq_hz": np.array(r["freq_hz"]), "s11": (z - 50) / (z + 50),
            "efficiency": [at[f] for f in mids], "size": r["size"],
            "engine": r["engine_version"], "model": model,
            "warnings": [*model["warnings"], *_not_solved(model, r)]}


def _not_solved(model: dict, r: dict) -> list[str]:
    """The copper of the board that the figures leave out."""
    out = [f"{r['left_out']}: the figures are of the rest"] if r.get("left_out") else []
    if gone := model["omitted"]["counts"]:
        out.append(f"copper on the board that is not in the model: {gone}")
    return out


def check_strip(length: float, depth: float) -> None:
    """What every starter needs of a ``length`` mm long board."""
    if not 3 <= depth <= length - 10:
        msg = (f"antenna_depth_mm must be 3 or more and leave 10 mm of ground on a {length:g} mm "
               f"long board, got {depth:g}")
        raise ValueError(msg)


def _spec(spec: Any, start: str | None, board_mm: Any, depth: Any, substrate: Any,
          f0_hz: float) -> dict:
    if isinstance(spec, str):
        path = Path(spec)
        if not path.is_file():
            msg = f"drawing: no file at {spec!r}"
            raise ValueError(msg)
        spec = json.loads(path.read_text())
        spec = spec.get("drawing", spec) if isinstance(spec, dict) else spec
    if (spec is None) == (start is None):
        msg = f"give either drawing or starter (one of {sorted(STARTERS)})"
        raise ValueError(msg)
    if spec is not None:
        if board_mm is not None or depth is not None or substrate is not None:
            msg = ("board_mm, antenna_depth_mm and substrate go with a starter: a drawing has its "
                   "own")
            raise ValueError(msg)
        return spec
    if (not isinstance(board_mm, (list, tuple)) or len(board_mm) != 2
            or not all(map(_number, board_mm)) or not _number(depth)):
        msg = "a starter needs board_mm [width, length] and antenna_depth_mm"
        raise ValueError(msg)
    check_strip(float(board_mm[1]), float(depth))
    return starter(start, list(board_mm), float(depth), f0_hz, substrate or "fr4")


def _limits(spec: dict, names: Any) -> dict[str, dict]:
    free = tunable(spec)
    if names is None:
        return free
    if not isinstance(names, (list, tuple)) or (bad := [n for n in names if n not in free]):
        what = bad if isinstance(names, (list, tuple)) else names
        msg = f"tune: {what!r} has no min and max in params; tunable: {list(free)}"
        raise ValueError(msg)
    return {n: free[n] for n in names}


def _in_grid(limits: dict[str, dict]) -> dict[str, dict]:
    """The limits at the 0.1 um a drawing's lengths are kept to, never wider."""
    return {k: {**p, "min": math.ceil(1e4 * p["min"] - 1e-6) / 1e4,
                "max": math.floor(1e4 * p["max"] + 1e-6) / 1e4} for k, p in limits.items()}


def construct_antenna(
    out_pcb: str, bands: list, drawing: dict | str | None = None, starter: str | None = None,
    board_mm: list | None = None, antenna_depth_mm: float | None = None,
    substrate: str | dict | None = None, tune: list | None = None, max_solves: int = 10,
    goal: str = "s11",
) -> dict:
    """Build an antenna of your own drawing: geometry with named lengths in, a tuned board and
    what each length does out.

    For a structure or a board shape no fixed synthesizer has. Ask ``plan_antenna`` first if the
    bands are in reach. ``bands``: ``[{"band_hz": [2.4e9, 2.4835e9], "s11_max_db": -10}, ...]``.

    ``starter`` draws a first shape on ``board_mm`` ``[width, length]``, in a strip
    ``antenna_depth_mm`` deep at the far end: "ifa" (inverted-F, folded if need be), "loop",
    "inverted_l", "element" (a plate that drives the ground; these two need matching parts).
    ``max_solves=0`` only writes it, at once, and returns its ``drawing`` to change.

    ``drawing``, a dict or a JSON file: ``{"board_mm": [30, 50], "substrate": "fr4", "params":
    {"g": 42, "arm": {"value": 18, "min": 10, "max": 26}, "tip": "5+arm"}, "copper": [{"role":
    "ground"|"feed"|"radiator"|"pad", "layer": "F.Cu"|"B.Cu", "rect": [x0, y0, x1, y1] | "path":
    [[x, y], ...], "width": "w" | "polygon": [[x, y], ...]}], "vias": [{"at": [x, y], "net":
    "ground"|"radiator"}], "port": {"at": [x, y], "width_mm": "w50", "axis": "x"}, "keepout":
    [x0, y0, x1, y1]}``. A coordinate is a number or arithmetic over the params and ``W L h edge
    w50 lam``, in mm. A radiator meets feed or ground only through a "pad" with that ``net``.

    Every param with min and max is tuned, or those in ``tune``; the first sets the frequency.
    1-3 min a solve. ``goal="matched"`` tunes for power through the best pi of real 0402
    parts instead of |S11|.

    Returns ``{ok, met, met_by_shape, bands, matched, sensitivities, drawing, board, history, notes,
    next}``: per band the worst |S11|, Z, Q and efficiency; what a pi network would make of it;
    per mm of each param the move of the resonance (%), R and X.

    NOT a verdict: run ``next``, the openEMS gate, before ordering. Not for a patch over ground,
    over two layers or a housing. Needs EMerge (.github/provision_emerge.py).
    """
    try:
        wanted = read_bands(bands)
        _check_call(out_pcb, max_solves, goal)
        f0 = wanted[0].mid_hz
        drawn = _spec(drawing, starter, board_mm, antenna_depth_mm, substrate, f0)
        first, limits = draw(drawn, f0), _in_grid(_limits(drawn, tune))
        found = _tune(drawn, first, limits, wanted, max_solves, goal)
        final = draw(drawn, f0, found["values"])
        read = _figures(final, found, wanted, goal)       # before the board there is replaced
    except (ValueError, TypeError, KeyError, RuntimeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    pcb, kept = Path(out_pcb), None
    try:
        kept = _keep_replaced(pcb)
        made = write_kit_board(final, f0, pcb, name=str(drawn.get("name") or "antenna"),
                               tuned=len(found["rows"]) > 1)
        out = _result(drawn, final, found, made, wanted, goal, read)
        _save(pcb, out, found["best"])
    except (ValueError, TypeError, KeyError, RuntimeError, OSError) as exc:
        out = {"ok": False, "error": str(exc)}
    return {**out, **({"replaced": kept} if kept else {})}


def _check_call(out_pcb: Any, max_solves: Any, goal: Any) -> None:
    out = Path(str(out_pcb))
    if not out.name.endswith(".kicad_pcb") or not out.parent.is_dir():
        msg = f"out_pcb must be a .kicad_pcb in a directory that exists, got {out_pcb!r}"
        raise ValueError(msg)
    if not isinstance(max_solves, int) or isinstance(max_solves, bool) or not (
            0 <= max_solves <= 30):
        msg = f"max_solves must be 0 to 30, got {max_solves!r}"
        raise ValueError(msg)
    if goal not in GOALS:
        msg = f"goal must be one of {list(GOALS)}, got {goal!r}"
        raise ValueError(msg)
    if max_solves:
        from .antenna_estimate import emerge_status
        status = emerge_status()
        if not status["available"]:
            msg = f"{status['why']}; max_solves=0 writes the drawing without the solver"
            raise ValueError(msg)


def _tune(spec: dict, first: Drawing, limits: dict, bands: list[Band], max_solves: int,
          goal: str) -> dict:
    """:func:`.antenna_kit_tune.tune` on ``spec``, with the values to draw it at."""
    start = {k: min(max(first.values[k], p["min"]), p["max"]) for k, p in limits.items()}
    if not max_solves:
        return {"values": start, "best": None, "rows": [], "sensitivities": {},
                "stop_reason": "not solved: max_solves=0"}
    f0, sub = bands[0].mid_hz, first.substrate
    rig, spans = matching_rig(sub["thickness_mm"], sub["eps_r"]), [[b.lo_hz, b.hi_hz]
                                                                  for b in bands]
    bars = [b.bar_db for b in bands]

    def matched(f: np.ndarray, s: np.ndarray) -> tuple[float, bool]:
        got = match_reading(f, 50 * (1 + s) / (1 - s), spans, rig, bars)
        return got["delivered_worst_db"], all(
            v <= bar for v, bar in zip(got["s11_by_band_db"], bars, strict=True))

    with tempfile.TemporaryDirectory(prefix="antenna_kit_") as tmp:
        t = tune(bands, limits, start, max_solves=max_solves,
                 check=lambda v: draw(spec, f0, v),
                 solve=lambda v: solve_drawing(draw(spec, f0, v), bands,
                                               Path(tmp) / "antenna.kicad_pcb"),
                 matched=matched if goal == "matched" else None)
    return {**t, "values": t["best"]["values"], "rig": rig, "spans": spans, "limits": limits}


def _tuned_spec(spec: dict, values: dict[str, float]) -> dict:
    params = {k: ({**p, "value": values[k]} if k in values else p)
              for k, p in (spec.get("params") or {}).items()}
    return {**spec, "params": params}


def _view(row: dict) -> dict:
    return {"changed": row["why"], "values": row["values"],
            "worst_db": [b["worst_db"] for b in row["bands"]],
            "dip_hz": [b["dip_hz"] and round(b["dip_hz"]) for b in row["bands"]],
            "z_mid_ohm": [b["z_mid_ohm"] for b in row["bands"]],
            **{k: row[k] for k in ("matched_db", "met_with_parts") if k in row},
            "met_by_shape": row["met"]}


def _figures(final: Drawing, found: dict, bands: list[Band], goal: str) -> dict:
    """What the best solve says: per band, behind matching parts, and off its frequency."""
    best = found["best"]
    if best is None:
        return {}
    f, s = best["freq_hz"], best["s11"]
    z = 50 * (1 + s) / (1 - s)
    matched = match_reading(f, z, found["spans"], found["rig"], [b.bar_db for b in bands],
                            shifts=(-SHIFT, SHIFT))
    behind = matched.pop("shifted_s11_by_band_db")
    rows = []
    for b, e, parts_db in zip(best["bands"], best["solve"]["efficiency"],
                              matched["s11_by_band_db"], strict=True):
        with_parts = parts_db <= b["bar_db"]
        rows.append({
            **{k: b[k] for k in ("band_hz", "bar_db")},
            "met": with_parts if goal == "matched" else b["met"],
            "met_by_shape": b["met"], "met_with_parts": with_parts,
            **{k: b[k] for k in ("worst_db", "worst_at_hz", "dip_hz", "z_mid_ohm",
                                 "covered_frac")},
            "margin_db": round(b["bar_db"] - (parts_db if goal == "matched" else b["worst_db"]),
                               2),
            **q_and_limit(f, z, b["band_hz"]),
            **{k: round(e[k], 3) for k in ("radiation_efficiency", "total_efficiency")},
            "expected_error": _error(best["solve"]["model"], sum(b["band_hz"]) / 2)})
    lim = found["limits"]
    turned = [k for k in lim if len({r["values"][k] for r in found["rows"]}) > 1]
    shifted = {}
    for d, parts_db in zip((-SHIFT, SHIFT), behind, strict=True):
        got = [read_band(f, s, b, d) for b in bands]
        shifted[f"{100 * d:+.0f} %"] = (
            [{"worst_db": v, "met": v <= b.bar_db} for v, b in zip(parts_db, bands, strict=True)]
            if goal == "matched" else [{k: r[k] for k in ("worst_db", "met")} for r in got])
    return {
        # the board as written has no matching parts on it
        "met": all(r["met"] for r in rows), "met_by_shape": all(r["met_by_shape"] for r in rows),
        "bands": rows, "matched": matched,
        "if_shifted": shifted, "never_moved": [k for k in lim if k not in turned],
        "at_limit": [k for k in turned if min(final.values[k] - lim[k]["min"],
                                              lim[k]["max"] - final.values[k]) < 0.02],
        "engine": best["solve"]["engine"], "size": best["solve"]["size"]}


def _result(spec: dict, final: Drawing, found: dict, made: dict, bands: list[Band],
            goal: str, read: dict) -> dict:
    out: dict[str, Any] = {
        "ok": True, "met": False, "is_verdict": False, "goal": goal,
        "stop_reason": found["stop_reason"], "board": made, "values": final.values,
        "history": [_view(r) for r in found["rows"]], "sensitivities": found["sensitivities"],
        "drawing": _tuned_spec(spec, found["values"]),
        "notes": [*filter(None, [spec.get("note")]), *final.notes],
        "next": [_gate_call(made, bands),
                 "ensure_project_file(pcb_path, fab_profile=...) before run_drc"], **read}
    if not read:
        out["notes"].insert(0, "NOT SOLVED: this is the drawing as given; call again with "
                               "drawing= and max_solves for figures")
        return out
    if goal == "matched":
        out["next"][0] = ("the parts of 'matched' go between the radio and the antenna: draw "
                          "their slots in the product's board, then gate that board, not this "
                          "bare one: " + out["next"][0])
    out["notes"] += [*_advice(out, final), *found["best"]["solve"]["warnings"]]
    if _failed(out):
        out["notes"].insert(0, out["stop_reason"] + "; the drawings solved before it stand")
    return out


def _failed(out: dict) -> bool:
    return out["stop_reason"].startswith("a solve failed")


def _error(model: dict, f0_hz: float) -> dict:
    """What EMerge missed the fine openEMS solve by on the bench boards of this class."""
    from .antenna_estimate import (
        BENCH,
        NoOpenArm,
        _is_film,
        _is_routed,
        closed_form_resonance,
        structure_class,
    )
    arm, refused = True, ""
    try:
        closed_form_resonance(model, f0_hz)
    except NoOpenArm:
        arm = False
    except (ValueError, RuntimeError):      # too short to be a trace antenna: none was benched
        refused = "+unmeasured_arm"
    kind = structure_class(f0_hz, model["port"], routed=_is_routed(model), open_arm=arm,
                           film=_is_film(model)) + refused
    return {"structure_class": kind, **(BENCH["emerge"].get(kind) or {"n": 0})}


def _advice(out: dict, final: Drawing) -> list[str]:
    """What the figures say to do next, where they say it plainly."""
    notes: list[str] = []
    for b in out["bands"]:
        name, err = f"{b['band_hz'][0] / 1e9:g}-{b['band_hz'][1] / 1e9:g} GHz", b["expected_error"]
        if not err["n"]:
            notes.append(f"{name}: no bench board of the class {err['structure_class']!r}: this "
                         "solver's error here is not known")
        slack = err.get("s11_db") or 0.0
        if b["met"] and b["margin_db"] < slack:
            notes.append(f"{name}: met by {b['margin_db']:.1f} dB, less than the solver's own "
                         f"error of up to {slack:g} dB")
        if not b["met"] and b["s11_limit_db"] is not None and b["s11_limit_db"] > b["bar_db"]:
            notes.append(f"{name}: with a Q of {b['q']:g} no matching network holds "
                         f"{b['bar_db']:g} dB over it (limit {b['s11_limit_db']:g} dB): it takes "
                         "a taller or wider radiator, more ground, or a lower bar")
        elif b["met_with_parts"] and not b["met_by_shape"]:
            notes.append(f"{name}: the shape alone misses the bar; the pi network in 'matched' "
                         "holds it")
    if out["at_limit"]:
        notes.append(f"{out['at_limit']} stopped at a limit of its own: widen it if the board "
                     "allows")
    if out["never_moved"] and len(out["history"]) > 1 and not out["met"] and not _failed(out):
        notes.append(f"{out['never_moved']} never moved: no solve was left, or no other value "
                     "within the limits can be built")
    if final.values["w50"] < 0.1:
        notes.append(f"the 50 ohm line of this substrate is {final.values['w50']:g} mm wide, "
                     "finer than etched here: a starter draws 0.1 mm")
    if final.substrate.get("coverlay") is None:
        notes.append("no solder mask is declared: a coat lowers every resonance by 1 to 2 %")
    return notes


def _gate_call(made: dict, bands: list[Band]) -> str:
    b, more = bands[0], bands[1:]
    also = "" if not more else ", also_bands=" + repr(
        [{"band_hz": [m.lo_hz, m.hi_hz], "s11_max_db": m.bar_db} for m in more])
    call = (f"openems_antenna_gate(pcb_path={made['path']!r}, antenna_ref={made['antenna_ref']!r}, "
            f"f0_hz={b.mid_hz:.0f}, band_hz={[b.lo_hz, b.hi_hz]}, s11_max_db={b.bar_db:g}{also})")
    if more and more[-1].hi_hz > _GATE_SPAN * b.lo_hz:
        call += "  # over 3 to 1 apart: one call a band"
    return call


def _save(pcb: Path, out: dict, best: dict | None) -> None:
    """The whole answer beside the board, and the solved sweep as an ``.s1p``."""
    sweep = pcb.with_name(pcb.stem + SWEEP_SUFFIX)
    sweep.unlink(missing_ok=True)                   # of the board that was here; kept aside
    if best is not None:
        from silkrein.analysis.authoring.touchstone import write_touchstone
        with contextlib.suppress(ValueError):
            write_touchstone(sweep, best["freq_hz"], best["s11"])
            out["sweep_file"] = str(sweep)
            if not all(b["met_by_shape"] for b in out["bands"]):
                spans = [b["band_hz"] for b in out["bands"]]
                bars = {b["bar_db"] for b in out["bands"]}
                one = "" if len(bars) == 1 else ", graded at the strictest of the bars"
                out["next"].insert(0, f"tune_antenna_match(antenna={str(sweep)!r}, "
                                      f"bands_hz={spans}, bar_db={min(bars):g}): parts for the "
                                      f"shape as it is{one}")
    side = pcb.with_name(pcb.stem + RESULT_SUFFIX)
    out["result_file"] = str(side)
    side.write_text(json.dumps({
        "schema": "silkrein.constructed_antenna/1",
        "pcb_sha256": hashlib.sha256(pcb.read_bytes()).hexdigest(),
        "recorded_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        **out}, indent=1, default=str))
