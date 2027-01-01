"""Copper balance report — per-layer copper density and stackup symmetry (SR-2594).

A fab looks at two things before it laminates a multilayer board: how much of each
layer is copper, and whether the layers that mirror each other across the stackup's
mid-plane (L1↔Ln, L2↔Ln-1) carry about the same amount. A large difference between a
mirrored pair is what bows and twists the board in reflow; a sparse region on an outer
layer plates and etches unevenly.

:func:`copper_balance_report` measures both. It reads the board's own geometry
(tracks, pads, vias, zone fills, copper graphics — :mod:`kicad_mcp.copper_geometry`),
takes the union on a bitmap clipped to the board outline
(:mod:`kicad_mcp.copper_raster`), and reports

* per layer: copper area, percentage of the board area, and what it is made of;
* per mirrored pair: the difference in percentage points, board-wide and in the worst
  grid cell;
* a coarse grid map per layer naming the sparsest cells.

**The gerber is what is manufactured (SR-3326).** A zero-length track or line, a
zero-size rectangle and a zero-area polygon are copper to KiCad's DRC and board
statistics, but its gerber plot draws nothing for them. They are left out of every
figure here and listed, one record each, in ``not_plotted``. Which items those are
depends on the KiCad that plots (#132): the report reads the board with the
``PLOT_RULES`` row of the installed kicad-cli (``method.plot_rules``) — on 10.0.4 and
later a zero-length stroke is plotted, as its pen's dot, and so it is counted.

**Zone fills.** A zone with no stored fill is NOT copper on a film until something
fills it, and a stored fill can be stale. By default the report refills a temporary
copy under the board's own design rules — the same ``drc --refill-zones`` the routing
verdict uses — and says whether the stored fill differed (``fills.current``). The
board passed in is never written.

**Cross-check.** The number is computed here from parsed geometry, so it is checked
against a route that shares none of that parsing: kicad-cli plots the same board to
gerbers, and the plot's own primitives are rasterised on the same grid
(``cross_check.gerber``); KiCad's ``pcb export stats`` gives the outer layers'
copper area independently of both (``cross_check.kicad_stats``).

**Thresholds are a fab's, not ours.** The report flags against stated defaults that
the caller overrides; a flag is a prompt to ask the fab, never a failure.
"""
from __future__ import annotations

import json
import math
import shutil
import tempfile
import warnings as _warnings
from pathlib import Path
from typing import Any

import numpy as np
from silkrein.core.copper_geometry import (
    ARC_ON_ONE_LINE,
    KINDS,
    NOT_PLOTTED_KINDS,
    BoardCopper,
    PlotRules,
    plot_rules_for,
    read_board_copper,
)
from silkrein.core.copper_raster import Raster, cell_sums, shoelace
from silkrein.core.drc import DRC_COULD_NOT_RUN
from silkrein.core.gerber_text import open_gerber
from silkrein.core.unrun_check import TOOL_FAILURES, check_error_warnings, unrun

#: What a flag is raised against. Neither is a fab rule: IPC gives no number and fabs
#: publish different ones, so both are stated in the result and overridable.
DEFAULT_THRESHOLDS = {
    # Difference, in percentage points of board area, between two layers that mirror
    # each other across the stackup above which the pair is flagged.
    "pair_delta_pct_points": 15.0,
    # A grid cell whose copper is below this percentage of its board area is "sparse".
    "sparse_cell_pct": 10.0,
}

#: Default bitmap resolution and the pixel budget that coarsens it on a large board.
DEFAULT_RESOLUTION_MM = 0.02
MAX_PIXELS = 40_000_000

#: Agreement expected between the geometry route and the gerber route, percentage
#: points of board area per layer (measured on solar_charger: ≤ 0.02).
CROSS_CHECK_TOL_PCT_POINTS = 0.5

#: Chord error of the polygons KiCad's ``pcb export stats`` measures (mm). Inferred
#: from KiCad 10.0.0's figures, not read from its source: a disc of radius 1 mm is a
#: 16-gon there, 1.5 and 2 mm a 24-gon, 3 mm a 32-gon — the fewest sides, in eights,
#: that stay within 0.02 mm, inscribed. Over discs of radius 0.05-40 mm, rings, arcs,
#: track ends and round-rect pads the shortfall was 0.10-0.64 of this × the curved
#: edge length (an inscribed polygon's is ⅔ of it at most) (SR-3327).
KICAD_STATS_CHORD_ERR_MM = 0.02

#: Same tolerance :mod:`kicad_mcp.zone_refill` uses for "the refill changed nothing".
_FILL_TOL_MM2 = 0.05
_FILL_TOL_REL = 1e-4


def _draw(raster: Raster, mask: np.ndarray, shapes) -> None:
    for sh in shapes:
        if sh.op == "circle":
            raster.circle(mask, *sh.args)
        elif sh.op == "capsule":
            raster.capsule(mask, *sh.args)
        elif sh.op == "rrect":
            raster.round_rect(mask, *sh.args)
        elif sh.op == "poly":
            raster.polygon(mask, sh.args[0])


def _frame(bc: BoardCopper, resolution_mm: float | None) -> tuple[Raster, bool]:
    x0, y0, x1, y1 = bc.outline_bbox  # type: ignore[misc]
    w, h = x1 - x0, y1 - y0
    px = resolution_mm or DEFAULT_RESOLUTION_MM
    coarsened = False
    if (w / px) * (h / px) > MAX_PIXELS:
        px = math.sqrt(w * h / MAX_PIXELS)
        coarsened = True
    return Raster(x0, y0, w, h, px), coarsened


def _board_mask(bc: BoardCopper, raster: Raster) -> tuple[np.ndarray, float | None]:
    """The board as a bitmap, and its analytic area when the outline closes."""
    mask = raster.new()
    if bc.outline_closed:
        raster.polygons_even_odd(mask, bc.outline_loops)
        # Even-odd area: a loop nested inside an odd number of others is a hole.
        loops = bc.outline_loops
        area = 0.0
        for k, lp in enumerate(loops):
            depth = sum(1 for m, other in enumerate(loops)
                        if m != k and _inside(lp[0], other))
            area += shoelace(lp) * (-1.0 if depth % 2 else 1.0)
        return mask, area
    mask[:, :] = True
    return mask, None


def _inside(p, loop) -> bool:
    x, y = p
    hit = False
    for (xa, ya), (xb, yb) in zip(loop, loop[1:] + loop[:1], strict=True):
        if (ya > y) != (yb > y) and x < xa + (y - ya) * (xb - xa) / (yb - ya):
            hit = not hit
    return hit


def _grid(copper: np.ndarray, board_cells: np.ndarray, raster: Raster, cell_px: int,
          sparse_pct: float, sparsest: int) -> dict:
    cu = cell_sums(copper, cell_px)
    full = float(cell_px * cell_px)
    with np.errstate(divide="ignore", invalid="ignore"):
        pct = np.where(board_cells > 0, 100.0 * cu / board_cells, np.nan)
    cell_mm = cell_px * raster.px
    cells = []
    for j in range(pct.shape[0]):
        for i in range(pct.shape[1]):
            # A sliver of board in an edge cell says nothing about plating there.
            if board_cells[j, i] < 0.5 * full:
                continue
            cells.append((float(pct[j, i]), j, i))
    cells.sort()

    def where(j: int, i: int) -> dict:
        return {"row": j, "col": i,
                "x_mm": [round(raster.x0 + i * cell_mm, 3),
                         round(min(raster.x0 + (i + 1) * cell_mm,
                                   raster.x0 + raster.w * raster.px), 3)],
                "y_mm": [round(raster.y0 + j * cell_mm, 3),
                         round(min(raster.y0 + (j + 1) * cell_mm,
                                   raster.y0 + raster.h * raster.px), 3)]}

    return {
        "pct": [[None if math.isnan(v) else round(float(v), 1) for v in row] for row in pct],
        "cells_ranked": len(cells),
        "cells_below_sparse_threshold": sum(1 for v, _, _ in cells if v < sparse_pct),
        "sparsest": [{"copper_pct": round(v, 1), **where(j, i)} for v, j, i in cells[:sparsest]],
        "_pct": pct, "_where": where, "_rankable": board_cells >= 0.5 * full,
    }


def _refilled_copy(pcb: Path, work: Path, cli, warns: list[str]) -> tuple[Path | None, dict]:
    """Refill a COPY of ``pcb`` under its own rules. ``(path or None, record)``."""
    from silkrein.core.drc import run_refill_zones

    copy = work / "refilled" / pcb.name
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(pcb, copy)
    try:
        with _warnings.catch_warnings(record=True) as caught:
            _warnings.simplefilter("always")
            res = run_refill_zones(copy, cli=cli, rules_from=pcb)
        warns.extend(str(w.message) for w in caught)
    except Exception as exc:  # no project beside the board, kicad-cli missing, …
        rec = unrun(exc, expected=DRC_COULD_NOT_RUN, key="refilled", limit=400,
                    what="copper-balance refill")
        warns.extend(check_error_warnings(rec, "zone refill"))
        return None, rec
    if not res.ok:
        return None, {"refilled": False,
                      "reason": f"kicad-cli refill failed: {(res.stderr or res.stdout)[-300:]}"}
    return copy, {"refilled": True, "design_rules": res.design_rules}


def _fills_record(stored: BoardCopper, measured: BoardCopper, refilled: bool) -> dict:
    per_layer: dict[str, Any] = {}
    current: bool | None = True if refilled else None
    for layer in stored.copper_layers:
        a = stored.zone_fill_area.get(layer, 0.0)
        rec: dict[str, Any] = {"stored_fill_mm2": a,
                               "zones_without_stored_fill": stored.zones_unfilled.get(layer, [])}
        if refilled:
            b = measured.zone_fill_area.get(layer, 0.0)
            tol = max(_FILL_TOL_MM2, _FILL_TOL_REL * max(a, b))
            rec["refilled_fill_mm2"] = b
            rec["delta_mm2"] = round(b - a, 4)
            rec["current"] = abs(b - a) <= tol
            if not rec["current"]:
                current = False
        per_layer[layer] = rec
    return {"zones": stored.zones, "zones_with_stored_fill": stored.zones_filled,
            "keepout_zones": stored.keepout_zones, "current": current, "layers": per_layer}


# --- the independent route: KiCad's own plot --------------------------------------
def _gerber_arc(raster: Raster, layer: np.ndarray, prim) -> None:
    """Rasterise one stroked gerber arc as the stroke it is: the round aperture swept
    along the arc (:meth:`Raster.arc_stroke`).

    Not ``prim.to_arc_poly()`` (SR-3307). The polygon gerbonara 1.6.3 builds for an arc
    has an inner edge of radius ``r − width/2``: ``approximate_arc`` divides by it when
    it is zero, and it lies on the far side of the centre when it is negative, which
    loses area without an error. KiCad plots a filled circle of diameter ``d`` as
    exactly the zero case — two half-turns of radius ``d/4`` under an aperture of
    ``d/2``.
    """
    tau = 2.0 * math.pi
    r = math.hypot(prim.x1 - prim.cx, prim.y1 - prim.cy)
    # gerber y is board −y, so an angle changes sign and clockwise becomes positive
    a0 = math.atan2(-(prim.y1 - prim.cy), prim.x1 - prim.cx)
    a1 = math.atan2(-(prim.y2 - prim.cy), prim.x2 - prim.cx)
    sweep = (a1 - a0) % tau if prim.clockwise else -((a0 - a1) % tau)
    if math.hypot(prim.x1 - prim.x2, prim.y1 - prim.y2) <= 1e-6:
        sweep = tau                             # start == end is the whole circle
    raster.arc_stroke(layer, prim.cx, -prim.cy, r, a0, sweep, prim.width)


def _gerber_primitive(raster: Raster, layer: np.ndarray, prim, gp, err: float) -> None:
    if isinstance(prim, gp.Circle):
        raster.circle(layer, prim.x, -prim.y, prim.r)
    elif isinstance(prim, gp.Line):
        raster.capsule(layer, (prim.x1, -prim.y1), (prim.x2, -prim.y2), prim.width)
    elif isinstance(prim, gp.Arc):
        _gerber_arc(raster, layer, prim)
    elif isinstance(prim, gp.Rectangle):
        c, s = math.cos(prim.rotation), math.sin(prim.rotation)
        pts = [(prim.x + u * c - v * s, -(prim.y + u * s + v * c))
               for u, v in ((-prim.w / 2, -prim.h / 2), (prim.w / 2, -prim.h / 2),
                            (prim.w / 2, prim.h / 2), (-prim.w / 2, prim.h / 2))]
        raster.polygon(layer, pts)
    else:
        poly = prim if isinstance(prim, gp.ArcPoly) else prim.to_arc_poly()
        if any(poly.arc_centers or []):
            poly = poly.approximate_arcs(max_error=err)
        raster.polygon(layer, [(x, -y) for x, y in poly.outline])


#: A plotted gerber that legitimately cannot be read: missing, or not a gerber
#: (gerbonara raises ``SyntaxError`` on a malformed file). Anything else is SR-3328.
GERBER_UNREADABLE = (OSError, SyntaxError)


class GerberPrimitiveError(RuntimeError):
    """One primitive of a plotted gerber could not be rasterised; the message names it."""

    def __init__(self, index: int, file: str, prim, exc: BaseException):
        super().__init__(f"object {index} of {file}, {str(prim)[:160]}: "
                         f"{type(exc).__name__}: {exc}{_raised_at(exc)}")


def _gerber_layer_mask(path: Path, raster: Raster) -> np.ndarray:
    """Rasterise one KiCad copper gerber on ``raster`` (gerber y is board −y)."""
    from gerbonara import graphic_primitives as gp
    from gerbonara.utils import MM

    mask = raster.new()
    g = open_gerber(path)  # KiCad's fp_poly copper trips gerbonara's TD check (SR-3403)
    err = raster.px / 4.0
    for n, obj in enumerate(g.objects):
        for prim in obj.to_primitives(unit=MM):
            layer = mask if prim.polarity_dark else raster.new()
            try:
                _gerber_primitive(raster, layer, prim, gp, err)
            except Exception as exc:
                raise GerberPrimitiveError(n, path.name, prim, exc) from exc
            if not prim.polarity_dark:
                mask &= ~layer
    return mask


def _raised_at(exc: BaseException) -> str:
    """`` (raised in func, file.py:line)`` — an exception's class name alone says nothing
    a caller can act on (SR-3307: ``ZeroDivisionError: float division by zero``)."""
    tb = exc.__traceback__
    if tb is None:
        return ""
    while tb.tb_next is not None:
        tb = tb.tb_next
    code = tb.tb_frame.f_code
    return f" (raised in {code.co_name}, {Path(code.co_filename).name}:{tb.tb_lineno})"


def _gerber_cross_check(cli, measured: Path, work: Path, raster: Raster,
                        board: np.ndarray, layers: list[str],
                        pct: dict[str, float], tol: float) -> dict:
    try:
        import gerbonara  # noqa: F401
    except ImportError:
        return {"checked": False,
                "reason": "gerbonara is not installed (pip install gerbonara)"}
    from silkrein.core.zone_refill import copper_gerbers

    gdir = work / "gerbers"
    res = cli.export_gerbers(measured, gdir, check_zones=False)
    if not res.ok:
        return {"checked": False, "reason": f"gerber plot failed: {res.stderr[-300:]}"}
    files = copper_gerbers(gdir)
    by_index = {int(name.split(",")[0][1:]): path for name, path in files.items()}
    board_px = int(board.sum())
    out: dict[str, Any] = {}
    worst = 0.0
    for n, layer in enumerate(layers, start=1):
        path = by_index.get(n)
        if path is None:
            out[layer] = {"missing": True}
            worst = float("inf")
            continue
        try:
            g = _gerber_layer_mask(path, raster)
        except GerberPrimitiveError as exc:  # a bare exception class is no reason
            return unrun(exc.__cause__ or exc, what="gerber cross-check", limit=400,
                         layer=layer, file=path.name,
                         reason=f"could not rasterise the {layer} gerber — {exc}")
        except Exception as exc:
            return unrun(exc, expected=GERBER_UNREADABLE, what="gerber cross-check",
                         limit=400, layer=layer, file=path.name,
                         reason=(f"could not read the {layer} gerber {path.name} — "
                                 f"{type(exc).__name__}: {exc}{_raised_at(exc)}"))
        g_pct = 100.0 * int((g & board).sum()) / board_px
        d = g_pct - pct[layer]
        worst = max(worst, abs(d))
        out[layer] = {"gerber_copper_pct": round(g_pct, 3),
                      "report_copper_pct": round(pct[layer], 3),
                      "delta_pct_points": round(d, 3)}
    return {"checked": True, "route": "kicad-cli gerber plot of the measured board, "
            "its own primitives rasterised on the report's grid",
            "tolerance_pct_points": tol, "max_abs_delta_pct_points": round(worst, 3),
            "agrees": worst <= tol, "layers": out}


def _stats_cross_check(cli, measured: Path, work: Path, unclipped: dict[str, float],
                       kind_sum: dict[str, float], curved_mm: dict[str, float]) -> dict:
    """KiCad's own outer-layer copper area, as an UPPER BOUND on the report's.

    ``pcb export stats`` adds each item's area without taking the union — on
    solar_charger F.Cu it reports 1719.6 mm², which is zones + tracks + pads + vias
    summed, against a 1554.1 mm² union that the gerber route confirms. So it cannot
    confirm the number; it can only catch a report that exceeds it.

    Each of those areas is a polygon's, inscribed in the round shape it stands for, so
    the sum is short of the true one by up to ``KICAD_STATS_CHORD_ERR_MM`` × the curved
    edge length (SR-3327). Where nothing overlaps that made the bound fail on a correct
    report — a lone ⌀4 pad is 12.566 mm² and KiCad says 12.423 — so the bound is
    KiCad's figure plus that allowance.
    """
    out = work / "stats.json"
    res = cli._run("pcb", "export", "stats", str(measured), "-o", str(out), "--format", "json")
    try:
        board = json.loads(out.read_text())["board"] if res.ok else {}
    except (OSError, ValueError, KeyError):
        board = {}
    rec: dict[str, Any] = {}
    for key, layer in (("front_copper_area", "F.Cu"), ("back_copper_area", "B.Cu")):
        try:
            area = float(str(board[key]).split()[0])
        except (KeyError, ValueError, IndexError):
            continue
        if layer in unclipped:
            allow = KICAD_STATS_CHORD_ERR_MM * curved_mm.get(layer, 0.0)
            rec[layer] = {"kicad_stats_mm2": area,
                          "polygonisation_allowance_mm2": round(allow, 3),
                          "report_union_mm2": round(unclipped[layer], 2),
                          "report_sum_of_kinds_mm2": round(kind_sum[layer], 2),
                          "within_bound": unclipped[layer] <= area * 1.001 + 0.01 + allow}
    if not rec:
        return {"checked": False, "reason": "kicad-cli pcb export stats gave no copper area"}
    return {"checked": True,
            "route": "kicad-cli pcb export stats, outer layers only. KiCad ADDS item areas "
                     "without a union, so its figure is an upper bound on the report's "
                     "(compare report_sum_of_kinds_mm2), not a second measurement. Its "
                     "areas are of polygonised shapes, short of a round one's: the bound "
                     "is kicad_stats_mm2 + polygonisation_allowance_mm2 "
                     f"({KICAD_STATS_CHORD_ERR_MM} mm x the layer's curved edge length)",
            "within_bound": all(v["within_bound"] for v in rec.values()), "layers": rec}


def _refusal(pcb: Path, zone_fill: str, thresholds: dict | None, cell_mm: float) -> dict | None:
    err: dict | None = None
    unknown = sorted(set(thresholds or {}) - set(DEFAULT_THRESHOLDS))
    if not pcb.is_file():
        err = {"error": "pcb_not_found", "pcb": str(pcb)}
    elif zone_fill not in ("refill", "stored"):
        err = {"error": "bad_zone_fill", "reason": "zone_fill must be 'refill' or 'stored'"}
    elif unknown:
        err = {"error": "unknown_threshold", "unknown": unknown,
               "known": sorted(DEFAULT_THRESHOLDS)}
    elif cell_mm <= 0:
        err = {"error": "bad_cell_mm", "reason": "cell_mm must be > 0"}
    return {"ok": False, **err} if err else None


def _plot_rules(kicad_version: str | None, cli) -> tuple[PlotRules, str | None]:
    """The plot rules for ``kicad_version``, else for the installed kicad-cli (#132).
    Returns them with the version they were picked for (``None``: not known)."""
    if kicad_version is None:
        try:
            if cli is None:
                from silkrein.core.cli import KiCadCli
                cli = KiCadCli()
            kicad_version = cli.version() or None
        except TOOL_FAILURES:       # no kicad-cli: the default row, and the report says so
            kicad_version = None
    return plot_rules_for(kicad_version), kicad_version


def _resolve_fills(pcb: Path, stored: BoardCopper, zone_fill: str, work: Path, cli,
                   warns: list[str], rules: PlotRules) -> tuple[Path, BoardCopper, dict]:
    """Pick the board that is measured — a refilled copy, or ``pcb`` as stored."""
    measured_path, measured = pcb, stored
    refill_rec: dict[str, Any] = {"refilled": False, "reason": "zone_fill='stored'"}
    if zone_fill == "refill" and stored.zones:
        copy, refill_rec = _refilled_copy(pcb, work, cli, warns)
        if copy is not None:
            measured_path, measured = copy, read_board_copper(copy, plot_rules=rules)
        else:
            warns.append("zones could not be refilled "
                         f"({refill_rec.get('reason')}); the STORED fill is measured")
    elif zone_fill == "refill":
        refill_rec = {"refilled": False, "reason": "the board has no zones"}
    refilled = bool(refill_rec.get("refilled"))
    fills = {**_fills_record(stored, measured, refilled), **refill_rec,
             "measured": "refilled" if refilled else "stored"}
    if not refilled:
        empty = {layer: names for layer, names in stored.zones_unfilled.items() if names}
        if empty:
            n = sum(len(v) for v in empty.values())
            warns.append(
                f"{n} zone layer(s) carry NO stored fill and are counted as no copper "
                f"({', '.join(f'{k}: {len(v)}' for k, v in sorted(empty.items()))}); "
                "the percentages understate what a refilled plot would ship")
    elif fills["current"] is False:
        stale = [k for k, v in fills["layers"].items() if v.get("current") is False]
        warns.append("the stored zone fill was NOT current on "
                     f"{', '.join(stale)}; the report measures the refilled copper")
    return measured_path, measured, fills


def _measure_layers(measured: BoardCopper, raster: Raster, board: np.ndarray, cell_px: int,
                    limits: dict, sparsest: int) -> dict:
    """Rasterise every layer. Returns the per-layer records and the working numbers."""
    board_px = int(board.sum())
    pa = raster.pixel_area
    board_cells = cell_sums(board, cell_px)
    out: dict[str, Any] = {"layers": {}, "pct": {}, "unclipped": {}, "kind_sum": {}, "grids": {}}
    for layer in measured.copper_layers:
        total = raster.new()
        by_kind: dict[str, float] = {}
        ksum = 0.0
        for kind in KINDS:
            shapes = measured.shapes[layer][kind]
            if not shapes:
                by_kind[kind] = 0.0
                continue
            km = raster.new()
            _draw(raster, km, shapes)
            ksum += int(km.sum()) * pa
            by_kind[kind] = round(int((km & board).sum()) * pa, 3)
            total |= km
        unclipped = int(total.sum()) * pa
        total &= board
        cu_px = int(total.sum())
        grid = _grid(total, board_cells, raster, cell_px, limits["sparse_cell_pct"], sparsest)
        out["unclipped"][layer] = unclipped
        out["kind_sum"][layer] = ksum
        out["pct"][layer] = 100.0 * cu_px / board_px
        out["grids"][layer] = grid
        out["layers"][layer] = {
            "copper_mm2": round(cu_px * pa, 3),
            "copper_pct": round(100.0 * cu_px / board_px, 2),
            "copper_fraction": round(cu_px / board_px, 5),
            "outside_outline_mm2": round(unclipped - cu_px * pa, 3),
            # Each kind's own union; they overlap, so they do not sum to the total.
            "by_kind_mm2": by_kind,
            "grid": {k: v for k, v in grid.items() if not k.startswith("_")},
        }
    return out


def _pairs_and_flags(names: list[str], pct: dict[str, float], grids: dict[str, dict],
                     limits: dict) -> tuple[list[dict], list[dict]]:
    """The mirrored pairs (L1/Ln, L2/Ln-1, …) and every flag the limits raise."""
    pairs: list[dict] = []
    flags: list[dict] = []
    for k in range(len(names) // 2):
        a, b = names[k], names[-1 - k]
        d = pct[a] - pct[b]
        ga, gb = grids[a], grids[b]
        diff = np.where(ga["_rankable"], np.abs(ga["_pct"] - gb["_pct"]), np.nan)
        worst_cell = None
        if np.isfinite(diff).any():
            j, i = np.unravel_index(int(np.nanargmax(diff)), diff.shape)
            worst_cell = {
                "delta_pct_points": round(float(ga["_pct"][j, i] - gb["_pct"][j, i]), 1),
                **ga["_where"](int(j), int(i))}
        flagged = abs(d) > limits["pair_delta_pct_points"]
        hi = max(pct[a], pct[b])
        pair = {"layers": [a, b], "position": f"L{k + 1}/L{len(names) - k}",
                "copper_pct": [round(pct[a], 2), round(pct[b], 2)],
                "delta_pct_points": round(d, 2),
                "heavier": a if d > 0 else b if d < 0 else None,
                "copper_ratio": round(min(pct[a], pct[b]) / hi, 3) if hi > 0 else None,
                "worst_cell": worst_cell, "flagged": flagged}
        pairs.append(pair)
        if flagged:
            flags.append({"kind": "pair_imbalance", "layers": [a, b],
                          "delta_pct_points": pair["delta_pct_points"],
                          "threshold_pct_points": limits["pair_delta_pct_points"]})
    for layer in names:
        n = grids[layer]["cells_below_sparse_threshold"]
        if n:
            flags.append({"kind": "sparse_cells", "layer": layer, "cells": n,
                          "threshold_pct": limits["sparse_cell_pct"],
                          "sparsest": grids[layer]["sparsest"][:1]})
    return pairs, flags


def _cross_checks(cli, measured_path: Path, work: Path, raster: Raster, board: np.ndarray,
                  names: list[str], m: dict, warns: list[str]) -> dict:
    check: dict[str, Any] = {}
    try:
        check["gerber"] = _gerber_cross_check(
            cli, measured_path, work, raster, board, names, m["pct"],
            CROSS_CHECK_TOL_PCT_POINTS)
    except Exception as exc:  # the check must never take the report down
        check["gerber"] = unrun(exc, expected=TOOL_FAILURES, what="gerber cross-check",
                                reason=f"{type(exc).__name__}: {exc}{_raised_at(exc)}")
    try:
        check["kicad_stats"] = _stats_cross_check(
            cli, measured_path, work, m["unclipped"], m["kind_sum"], m["curved"])
    except Exception as exc:
        check["kicad_stats"] = unrun(exc, expected=TOOL_FAILURES, what="KiCad stats bound",
                                     reason=f"{type(exc).__name__}: {exc}{_raised_at(exc)}")
    for name, what in (("gerber", "gerber cross-check"), ("kicad_stats", "KiCad stats bound")):
        warns.extend(check_error_warnings(check[name], what))
    if not check["gerber"].get("checked"):
        warns.append(
            "the gerber cross-check did NOT run, so the copper figures are the geometry "
            f"route's alone: {check['gerber'].get('reason', 'no reason given')}")
    elif not check["gerber"]["agrees"]:
        warns.append(
            "the geometry route and the gerber route DISAGREE by "
            f"{check['gerber']['max_abs_delta_pct_points']} percentage points "
            f"(tolerance {CROSS_CHECK_TOL_PCT_POINTS}); trust neither number until "
            "the cause is known — see cross_check.gerber.layers and not_counted")
    return check


def _not_counted_warnings(measured: BoardCopper) -> list[str]:
    """One warning for what the reader could not draw exactly, one for what it left
    out because the gerber plot carries no copper there (SR-3326), and one that places
    each arc whose plot has no defined copper (#124)."""
    inexact = {k: v for k, v in measured.not_counted.items()
               if k not in NOT_PLOTTED_KINDS and k != ARC_ON_ONE_LINE}
    gone = {k: v for k, v in measured.not_counted.items() if k in NOT_PLOTTED_KINDS}
    warns: list[str] = []
    if inexact:
        warns.append("not every copper item is drawn exactly — see not_counted: "
                     + ", ".join(f"{k} x{v}" for k, v in sorted(inexact.items())))
    if gone:
        warns.append(
            f"{sum(gone.values())} copper item(s) are left out because KiCad's gerber "
            "plot draws no copper for them ("
            + ", ".join(f"{k} x{v}" for k, v in sorted(gone.items()))
            + "); KiCad's DRC, SVG plot and board statistics do count them — see "
            "not_plotted for where each one is")
    if measured.plot_undefined:
        where = ", ".join(
            f"{r['item']}{' of ' + r['reference'] if r.get('reference') else ''} at "
            f"({r['at_mm'][0]}, {r['at_mm'][1]}) on {'/'.join(r['layers'])}"
            for r in measured.plot_undefined)
        warns.append(
            f"{len(measured.plot_undefined)} copper arc(s) are left out because their three "
            "points are on one line: KiCad before 10.0.9 (measured on 10.0.0 and 10.0.4) "
            "plots such an arc about a centre that is cut off, so the copper on the film is "
            "not defined. Draw a straight line instead, or plot with 10.0.9. "
            f"Each one: {where}")
    return warns


def copper_balance_report(
    pcb: Path | str,
    *,
    zone_fill: str = "refill",
    cell_mm: float = 5.0,
    resolution_mm: float | None = None,
    thresholds: dict | None = None,
    cross_check: bool = True,
    sparsest: int = 5,
    cli=None,
    kicad_version: str | None = None,
) -> dict:
    """Per-layer copper density, mirrored-pair imbalance and a sparse-region map.

    ``zone_fill``: ``"refill"`` (default) measures a refilled temporary copy;
    ``"stored"`` measures the fill stored in the file and counts an unfilled zone as
    no copper (and says so). ``thresholds`` overrides :data:`DEFAULT_THRESHOLDS`.
    ``kicad_version``: whose gerber plot to read the board as (#132); ``None`` asks
    the installed kicad-cli. Read-only: ``pcb`` is never written.
    """
    pcb = Path(pcb)
    refusal = _refusal(pcb, zone_fill, thresholds, cell_mm)
    if refusal:
        return refusal
    limits = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    warns: list[str] = []
    rules, plot_for = _plot_rules(kicad_version, cli)
    stored = read_board_copper(pcb, plot_rules=rules)
    if not stored.copper_layers:
        return {"ok": False, "error": "no_copper_layers", "pcb": str(pcb)}
    if stored.outline_bbox is None:
        return {"ok": False, "error": "no_board_outline", "pcb": str(pcb),
                "reason": "nothing is drawn on Edge.Cuts, so there is no board area to "
                          "take a percentage of"}
    if cli is None and (cross_check or (zone_fill == "refill" and stored.zones)):
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()

    with tempfile.TemporaryDirectory(prefix="copper_balance_") as tmp:
        work = Path(tmp)
        measured_path, measured, fills = _resolve_fills(pcb, stored, zone_fill, work, cli,
                                                        warns, rules)
        raster, coarsened = _frame(measured, resolution_mm)
        if coarsened:
            warns.append(f"board too large for {resolution_mm or DEFAULT_RESOLUTION_MM} mm "
                         f"pixels within {MAX_PIXELS:,} px; measured at {raster.px:.4f} mm")
        board, analytic_area = _board_mask(measured, raster)
        if not measured.outline_closed:
            warns.append("Edge.Cuts does not close into loops "
                         f"({'; '.join(measured.notes) or 'no closed shape'}); the outline's "
                         "BOUNDING BOX is used as the board area")
        if not board.any():
            return {"ok": False, "error": "empty_board_outline", "pcb": str(pcb)}
        cell_px = max(1, round(cell_mm / raster.px))
        m = _measure_layers(measured, raster, board, cell_px, limits, sparsest)
        m["curved"] = measured.curved_edge_mm
        names = measured.copper_layers
        pairs, flags = _pairs_and_flags(names, m["pct"], m["grids"], limits)
        off = {"checked": False, "reason": "cross_check=False"}
        check = (_cross_checks(cli, measured_path, work, raster, board, names, m, warns)
                 if cross_check else {"gerber": off, "kicad_stats": dict(off)})

    warns.extend(_not_counted_warnings(measured))
    bbox = measured.outline_bbox or stored.outline_bbox
    return {
        "ok": True,
        "pcb": str(pcb),
        "copper_layers": names,
        "board": {
            "area_mm2": round(int(board.sum()) * raster.pixel_area, 3),
            "outline_area_mm2": round(analytic_area, 3) if analytic_area is not None else None,
            "outline": "edge_cuts" if measured.outline_closed else "bounding_box",
            "bbox_mm": [round(v, 4) for v in bbox],
        },
        "method": {
            "what_is_copper": "tracks, arcs, vias, pads, zone fills and copper graphics; "
                              "drill holes are not subtracted. An item KiCad's gerber "
                              "plot draws no copper for (a zero-length stroke) is left "
                              "out and listed in not_plotted",
            "resolution_mm": round(raster.px, 5),
            "cell_mm": round(cell_px * raster.px, 4),
            "denominator": "board area inside Edge.Cuts (cut-outs excluded)",
            "plot_rules": {"kicad": plot_for, "rules_measured_on": rules.kicad},
        },
        "fills": fills,
        "layers": m["layers"],
        "symmetric_pairs": pairs,
        "unpaired_layers": [names[len(names) // 2]] if len(names) % 2 else [],
        "thresholds": {**limits, "source": "kicad_mcp defaults, not a fab rule — fabs "
                       "publish different limits; pass thresholds= with your fab's"},
        "flags": flags,
        "not_counted": measured.not_counted,
        "not_plotted": measured.not_plotted,
        "cross_check": check,
        "warnings": warns,
    }


__all__ = ["CROSS_CHECK_TOL_PCT_POINTS", "DEFAULT_RESOLUTION_MM", "DEFAULT_THRESHOLDS",
           "copper_balance_report"]
