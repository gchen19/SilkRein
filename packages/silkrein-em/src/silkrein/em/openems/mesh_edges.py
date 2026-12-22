"""Metal edges in the mesher's merge stage (SR-3414): an edge keeps its line.

openEMS makes a mesh edge PEC when it lies inside the copper, so a strip is
solved as wide as the outermost mesh lines inside it. ``build_general_mesh``
forces a line on every metal edge plus two thirds-rule helpers beside it, and
then merges lines that sit too close. Until SR-3414 that merge replaced a
cluster by its MEAN and treated an edge line like any helper, so an edge with
another edge's helper beside it lost its line: on the edge-coupled bandpass
fixture a 0.444 mm gap was solved 0.50-0.65 mm wide, at every resolution
tried, and nothing said so.

The rule here, for one in-plane axis and one merge pass with threshold ``T``.
There are two passes: the sliver merge (``T`` = ``resolution / 20``) always,
then the CFL floor (``T`` = ``min_gap_mm``) when the caller set one.

1. **A helper gives way.** Every line that is not a metal edge or a caller's
   keep line, and sits within ``T`` of one, is dropped. The remaining helpers
   merge among themselves as before.
2. **Two metal edges** (or a metal edge and a keep line) closer than ``T`` are
   BOTH kept when the cell between them is at least the pass's MINIMUM CELL:

   * under a floor, ``min_gap_mm`` itself. The floor is the caller's stated
     minimum cell and its guarantee is unchanged — no in-plane gap below it
     except between two keep lines — so it costs no timestep;
   * with no floor, half the sliver tolerance (``resolution / 40``,
     :data:`SLIVER_MIN_CELL_FRACTION`). The sliver merge's own target was no
     cell under ``resolution / 20``; the CFL timestep is at worst proportional to
     the smallest cell, so this costs at most a factor 2 in ``dt`` (less when
     the z cells set it, the usual case: the copper foil is a 35 um cell).
3. **Closer than the minimum cell is a conflict, and is reported.** An edge
   that close to a keep line is absorbed into it (the caller's line never
   moves). A run of edges chained by gaps ``<= T`` is thinned to lines that
   are each ON one of its edges: both ends of the run, and between them each
   edge at least ``T`` from the last line taken (the last of those gives way
   when it is under the minimum cell from the far end). A run narrower than
   the minimum cell has no such pair and collapses to its mean, as before.
   Every edge left without a line is listed by :func:`edges_off_line_report`
   with its distance and the reason.
4. **Under the floor, a collapsed run hands its neighbourhood back to the old
   merge.** A run that collapses to its mean has a line on NONE of its edges,
   so there the rule above buys nothing, and it can cost a primitive: the old
   floor spread a whole chain of close lines at the floor pitch, extremes
   included, and this merge leaves fewer lines in the same place. Measured on
   an emitted 915 MHz IFA (0.6 mm cell, 0.2 mm floor): the short via's 0.6 mm
   landing square, its inscribed pad disc and the barrel inside that had the
   lines 1.0 / 1.2 / 1.4 / 1.6 from the old floor and 1.0625 / 1.275 / 1.5375
   from this one (the square's edge and the barrel's tangent, 0.125 mm apart,
   averaged on both sides); every mesh edge left inside the square lay under
   the pad disc, and openEMS dropped the square as an unused primitive. So in
   the floor pass each chain of RAW lines (every line the pass was given, gaps
   ``<= floor``) that contains a collapsed run takes the old merge's lines for
   its whole span (:func:`splice_legacy_clusters`). Lines of two different
   chains are more than the floor apart in either merge, so the splice keeps
   the floor's guarantee. The chain is the smallest unit the old floor can be
   reproduced on: it is unbounded, and on a densely routed board one chain
   can be most of an axis. Edges in such a span that end off a line read
   ``legacy_fallback``. The sliver pass (no floor) is not treated this way.

Nothing here knows about CSXCAD; the functions take and return arrays.
"""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

#: A metal edge is "on" a mesh line when the nearest line is this close (mm).
#: The exporter shares edge coordinates at 1e-7 mm (SR-3335) and the smoother
#: drifts a line by ~3e-15 mm, so 1e-6 is above both and three orders below
#: any copper feature.
EDGE_ON_LINE_TOL_MM: float = 1e-6

#: The sliver merge's minimum cell as a fraction of its tolerance: two metal
#: edges closer than the tolerance are both kept down to this.
SLIVER_MIN_CELL_FRACTION: float = 0.5

#: The CFL floor's: the floor is itself the minimum cell.
FLOOR_MIN_CELL_FRACTION: float = 1.0

#: Slack on the minimum-cell comparisons (mm): two edges drawn exactly a floor
#: apart are ``0.09999999999999964`` apart in floating point, and are not a
#: conflict.
_CELL_EPS_MM: float = 1e-9

#: Most entries :func:`edges_off_line_report` lists (worst first). The count
#: and the per-axis totals are always complete.
EDGES_OFF_LINE_LIST_CAP: int = 200


def nearest_distance(values, sorted_ref) -> tuple[np.ndarray, np.ndarray]:
    """``(distance, nearest)`` from each of ``values`` to the closest member of
    ``sorted_ref`` (ascending, non-empty). A bisect, so a dense board's
    50 000 edges against 150 000 lines is not a 60 GB matrix."""
    v = np.asarray(values, dtype=float)
    ref = np.asarray(sorted_ref, dtype=float)
    hi = np.clip(np.searchsorted(ref, v), 0, ref.size - 1)
    lo = np.clip(hi - 1, 0, ref.size - 1)
    d_lo, d_hi = np.abs(v - ref[lo]), np.abs(ref[hi] - v)
    take_lo = d_lo <= d_hi
    return np.where(take_lo, d_lo, d_hi), np.where(take_lo, ref[lo], ref[hi])


def _thin_edge_run(run: np.ndarray, thr: float, min_cell: float) -> list[float]:
    """The lines one run of chained edges keeps (rule 3 of the module)."""
    lo, hi = float(run[0]), float(run[-1])
    if run.size == 1:
        return [lo]
    if hi - lo < min_cell - _CELL_EPS_MM:
        return [float(run.mean())]
    taken = [lo]
    for v in run[1:-1]:
        if v - taken[-1] >= thr - _CELL_EPS_MM:
            taken.append(float(v))
    # The far end is an edge too and always gets its line; the last interior
    # line gives way to it when the cell between them would be under the
    # minimum.
    if len(taken) > 1 and hi - taken[-1] < min_cell - _CELL_EPS_MM:
        taken.pop()
    taken.append(hi)
    return taken


def resolve_edge_lines(edges, thr: float, keep=None, *,
                       min_cell_fraction: float = SLIVER_MIN_CELL_FRACTION,
                       collapsed_out: list | None = None,
                       ) -> tuple[np.ndarray, dict[float, str]]:
    """The lines the metal ``edges`` of one axis keep at merge threshold
    ``thr`` (minimum cell ``min_cell_fraction * thr``), and why each edge that
    lost its line lost it.

    Returns ``(lines, displaced)``: ``lines`` sorted, ``displaced`` mapping an
    edge coordinate to ``"keep_line"`` (absorbed into a caller's keep line
    closer than the minimum cell) or ``"edge_conflict"`` (thinned out of a run
    of edges closer than the threshold). An edge that coincides with the line
    it was absorbed into is not displaced. ``collapsed_out`` receives the
    edges of every run that collapsed to its mean (rule 4)."""
    e = np.unique(np.asarray(edges if edges is not None else [], dtype=float))
    displaced: dict[float, str] = {}
    if e.size == 0:
        return e, displaced
    if thr <= 0:
        return e, displaced
    min_cell = float(thr) * float(min_cell_fraction)
    keep_arr = np.unique(np.asarray(keep if keep is not None else [], dtype=float))
    if keep_arr.size:
        dist, _near = nearest_distance(e, keep_arr)
        absorbed = dist < min_cell - _CELL_EPS_MM
        for v, d in zip(e[absorbed], dist[absorbed], strict=True):
            if d > 0.0:
                displaced[float(v)] = "keep_line"
        e = e[~absorbed]
    out: list[float] = []
    start = 0
    for i in range(1, e.size + 1):
        if i == e.size or e[i] - e[i - 1] > thr:
            run = e[start:i]
            lines = _thin_edge_run(run, float(thr), min_cell)
            out.extend(lines)
            if len(lines) != run.size:
                if len(lines) == 1 and collapsed_out is not None:
                    collapsed_out.extend(float(v) for v in run)
                kept = set(lines)
                displaced.update(
                    {float(v): "edge_conflict" for v in run if float(v) not in kept})
            start = i
    return np.asarray(out, dtype=float), displaced


def merge_lines_edges_first(lines, thr: float, *, keep, edges,
                            merge_helpers: Callable[[np.ndarray, float], np.ndarray],
                            min_cell_fraction: float = SLIVER_MIN_CELL_FRACTION,
                            collapsed_out: list | None = None,
                            ) -> tuple[np.ndarray, dict[float, str]]:
    """One merge pass over one axis in which protected lines never move.

    ``keep`` (already sliver-deduped by the caller) is emitted verbatim;
    ``edges`` keep the lines :func:`resolve_edge_lines` gives them; every other
    line within ``thr`` of either is dropped, and the rest go through
    ``merge_helpers(lines, thr)`` — the sliver merge or the CFL floor — with
    any line it emits within ``thr`` of a protected one dropped rather than
    left as a sliver. With no ``edges`` this is exactly what
    ``merge_close_lines`` / ``apply_min_gap_floor`` did with ``keep=``.

    Returns ``(merged lines, displaced edges)``."""
    arr = np.unique(np.asarray(lines, dtype=float))
    keep_arr = np.unique(np.asarray(keep if keep is not None else [], dtype=float))
    edge_lines, displaced = resolve_edge_lines(
        edges, thr, keep_arr, min_cell_fraction=min_cell_fraction,
        collapsed_out=collapsed_out)
    protected = np.union1d(keep_arr, edge_lines)
    if arr.size <= 1 or thr <= 0:
        return np.union1d(arr, protected), displaced
    if protected.size:
        dist, _near = nearest_distance(arr, protected)
        arr = arr[dist > thr]
    out = np.asarray(merge_helpers(arr, thr), dtype=float)
    if protected.size and out.size:
        dist, _near = nearest_distance(out, protected)
        out = out[dist > thr]
    return np.union1d(out, protected), displaced


def splice_legacy_clusters(raw, new_lines, legacy_lines, floor_mm: float,
                           collapsed) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Rule 4: ``new_lines`` with the old merge's ``legacy_lines`` spliced in
    over every chain of ``raw`` lines (gaps ``<= floor_mm``) that holds one of
    the ``collapsed`` edges.

    ``raw`` is what the merge stage was given for the axis; both merges only
    ever emit lines inside the span of the chain they came from, and two
    chains are more than ``floor_mm`` apart, so taking one chain from one
    merge and its neighbour from the other leaves no gap under the floor.

    Returns ``(lines, spans)``, ``spans`` the ``(lo, hi)`` of each chain taken
    from the old merge, ascending."""
    new_arr = np.unique(np.asarray(new_lines, dtype=float))
    arr = np.unique(np.asarray(raw, dtype=float))
    hit = np.unique(np.asarray(collapsed if collapsed is not None else [], dtype=float))
    if hit.size == 0 or arr.size == 0:
        return new_arr, []
    starts = np.concatenate(([0], np.flatnonzero(np.diff(arr) > floor_mm) + 1))
    ends = np.concatenate((starts[1:], [arr.size])) - 1
    lo, hi = arr[starts], arr[ends]
    k = np.clip(np.searchsorted(lo, hit + _CELL_EPS_MM) - 1, 0, lo.size - 1)
    k = np.unique(k[(hit >= lo[k] - _CELL_EPS_MM) & (hit <= hi[k] + _CELL_EPS_MM)])
    spans = [(float(lo[i]), float(hi[i])) for i in k]
    old_arr = np.unique(np.asarray(legacy_lines, dtype=float))
    return (np.union1d(new_arr[~in_spans(new_arr, spans)],
                       old_arr[in_spans(old_arr, spans)]), spans)


def in_spans(values, spans) -> np.ndarray:
    """Which of ``values`` lie inside one of the closed ``spans``."""
    v = np.asarray(values, dtype=float)
    inside = np.zeros(v.shape, dtype=bool)
    for lo, hi in spans:
        inside |= (v >= lo - _CELL_EPS_MM) & (v <= hi + _CELL_EPS_MM)
    return inside


def legacy_fallback_summary(axis_spans: dict, axis_edges: dict, *,
                            list_cap: int = EDGES_OFF_LINE_LIST_CAP) -> dict:
    """The mesh summary's ``floor_legacy_fallback`` block: how much of each
    in-plane axis the floor pass took from the pre-SR-3414 merge (rule 4).

    ``clusters`` and ``edges`` (the metal edges inside those spans, on a line
    or not) are complete, per axis in ``by_axis``; ``spans`` lists the widest
    ``list_cap``."""
    rows: list[dict] = []
    by_axis: dict[str, dict] = {}
    for ax in sorted(axis_spans):
        spans = axis_spans[ax]
        e = np.unique(np.asarray(axis_edges.get(ax, []), dtype=float))
        by_axis[ax] = {"clusters": len(spans),
                       "edges": int(in_spans(e, spans).sum()),
                       "span_mm": float(sum(hi - lo for lo, hi in spans))}
        rows.extend({"axis": ax, "lo_mm": lo, "hi_mm": hi} for lo, hi in spans)
    rows.sort(key=lambda r: r["lo_mm"] - r["hi_mm"])
    return {"clusters": sum(v["clusters"] for v in by_axis.values()),
            "edges": sum(v["edges"] for v in by_axis.values()),
            "by_axis": by_axis,
            "spans": rows[:list_cap],
            "truncated": len(rows) > list_cap}


def edges_off_line(lines, edges, *, tol_mm: float = EDGE_ON_LINE_TOL_MM,
                   ) -> list[tuple[float, float, float]]:
    """``(edge, nearest line, distance)`` for every edge further than
    ``tol_mm`` from every mesh line; ``tol_mm=-1`` lists every edge."""
    e = np.unique(np.asarray(edges, dtype=float))
    grid = np.unique(np.asarray(lines, dtype=float))
    if e.size == 0 or grid.size == 0:
        return []
    dist, near = nearest_distance(e, grid)
    off = dist > tol_mm
    return [(float(a), float(b), float(c))
            for a, b, c in zip(e[off], near[off], dist[off], strict=True)]


def edges_off_line_report(axis_lines: dict, axis_edges: dict,
                          displaced: dict | None = None, *,
                          tol_mm: float = EDGE_ON_LINE_TOL_MM,
                          list_cap: int = EDGES_OFF_LINE_LIST_CAP) -> dict:
    """The mesh summary's ``edges_off_line`` block: which metal edges the
    finished mesh has no line on.

    ``axis_lines`` / ``axis_edges`` map ``"x"`` / ``"y"`` to the final mesh
    lines and the model's metal edges; ``displaced`` maps an axis to
    :func:`resolve_edge_lines`' reasons (and ``"legacy_fallback"`` for an edge
    in a span the floor took from the old merge). ``count`` and ``by_axis`` are
    complete; ``edges`` lists the worst ``list_cap`` (``truncated`` says when
    that cut anything). An edge off its line for no recorded reason reads
    ``"moved_after_merge"`` — a line moved after the merge stage, e.g. onto a
    port."""
    rows: list[dict] = []
    by_axis: dict[str, int] = {}
    for ax in sorted(axis_edges):
        why = (displaced or {}).get(ax, {})
        found = edges_off_line(axis_lines[ax], axis_edges[ax], tol_mm=tol_mm)
        by_axis[ax] = len(found)
        rows.extend({"axis": ax, "edge_mm": edge, "line_mm": line,
                     "distance_mm": dist,
                     "reason": why.get(edge, "moved_after_merge")}
                    for edge, line, dist in found)
    rows.sort(key=lambda r: -r["distance_mm"])
    reasons: dict[str, int] = {}
    for r in rows:
        reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    return {
        "tol_mm": tol_mm,
        "count": len(rows),
        "by_axis": by_axis,
        "by_reason": reasons,
        "max_distance_mm": rows[0]["distance_mm"] if rows else 0.0,
        "edges": rows[:list_cap],
        "truncated": len(rows) > list_cap,
    }


def edges_off_line_warning(report: dict) -> str | None:
    """One sentence for a result's ``warnings`` when the mesh left a metal
    edge without a line, ``None`` when it did not."""
    if not report.get("count"):
        return None
    why = ", ".join(f"{n} {k}" for k, n in sorted(report["by_reason"].items()))
    return (f"mesh: {report['count']} metal edge(s) have no mesh line "
            f"(worst {report['max_distance_mm']:.4g} mm off; {why}) — the "
            "solved copper differs from the drawn copper there by up to that "
            "distance; see mesh.edges_off_line")
