"""FDTD mesh helpers — the thirds rule + a λ/N resolution target.

Meshing is the research-grade part of FDTD: cell size must resolve the smallest
feature and the shortest wavelength, and metal edges want a line at +2/3 / −1/3
of a cell straddling them (the "thirds rule") so the field singularity at the
edge is captured. These are the reusable primitives; the per-topology mesh is
assembled in :mod:`run`.
"""
from __future__ import annotations

import numpy as np

from .absorber import min_xy_air_mm
from .mesh_edges import (
    FLOOR_MIN_CELL_FRACTION,
    edges_off_line_report,
    in_spans,
    legacy_fallback_summary,
    merge_lines_edges_first,
    splice_legacy_clusters,
)

#: Conservative default cell-count budget. A desktop CPU handles a few M cells
#: in a few minutes; beyond ~10 M an FDTD run gets impractically slow.
DEFAULT_MAX_CELLS: int = 10_000_000

#: The least z air :func:`build_general_mesh` puts above and below the board
#: when the caller names none (#103). It was ``max(10 x dielectric, 2 mm)``
#: above and ``max(2 x dielectric, 0.5 mm)`` below: on a 0.2 mm laminate a
#: ``PML_8`` absorber then reached through the ground plane, the laminate and
#: the trace, and the stub-notch fixture's notch read -0.4 % there against
#: -6.8 % in 6 mm of air, where the run decayed (6, 12 and 20 mm read the
#: same notch to 0.5 MHz). The thicker-laminate terms still win where larger.
DEFAULT_Z_AIR_MIN_MM: float = 6.0


def default_z_air_mm(diel_max_mm: float) -> tuple[float, float]:
    """``(above, below)`` z air for a board whose thickest dielectric is
    ``diel_max_mm`` when the caller names none (#103)."""
    return (max(10.0 * diel_max_mm, DEFAULT_Z_AIR_MIN_MM),
            max(2.0 * diel_max_mm, DEFAULT_Z_AIR_MIN_MM))

#: Floor guard for the sliver merge (SR-794). A merge that keeps ``<= _RATIO`` of
#: a line set of at least ``_MIN_LINES`` is reported in the mesh summary.
#: Sized off the failure it exists to catch — 107 943 forced fill lines
#: collapsing to 23 (0.02 %) — with enough headroom that an ordinary dense
#: straddle set (measured worst case on the solar corridor: ~2 000 of ~3 800
#: lines merged away, i.e. 47 % kept) never trips it.
_COLLAPSE_MIN_LINES: int = 500
_COLLAPSE_RATIO: float = 0.05


class MeshBudgetError(ValueError):
    """Raised when :func:`build_general_mesh` estimates more cells than budget.

    Carries ``estimated_cells`` / ``max_cells`` / per-axis line counts so the
    caller can decide to coarsen rather than launch an intractable run."""

    def __init__(self, estimated_cells: int, max_cells: int,
                 nx: int, ny: int, nz: int):
        self.estimated_cells = estimated_cells
        self.max_cells = max_cells
        self.nx, self.ny, self.nz = nx, ny, nz
        super().__init__(
            f"estimated cell count {estimated_cells:,} exceeds budget "
            f"{max_cells:,} (nx={nx}, ny={ny}, nz={nz}); raise max_cells, lower "
            "lambda_frac, or coarsen res_bg_mm"
        )


def lambda_resolution_mm(f_max: float, eps_r: float, *, n: int = 50) -> float:
    """Target cell size (mm) = λ/``n`` at ``f_max`` inside an ``eps_r``
    dielectric. λ/50 is a solid default for impedance accuracy."""
    from openEMS.physical_constants import C0
    return C0 / (f_max * np.sqrt(eps_r)) / 1e-3 / n


def thirds_offsets(resolution_mm: float) -> np.ndarray:
    """The two thirds-rule offsets (mm) to straddle a metal edge: a line 2/3 of
    a cell to one side and 1/3 to the other."""
    return np.array([2.0 * resolution_mm / 3.0, -resolution_mm / 3.0])


def add_edge(mesh, axis: str, edge_mm: float, resolution_mm: float) -> None:
    """Add a mesh line on a metal edge plus its thirds-rule straddle lines."""
    mesh.AddLine(axis, edge_mm)
    for off in thirds_offsets(resolution_mm):
        mesh.AddLine(axis, edge_mm + off)


#: Largest line displacement treated as floating-point noise rather than
#: geometry, in mm. 1 pm is ~10⁶× the double-rounding error `SmoothMeshLines`
#: actually introduces (measured 2.9e-15 mm) and ~10⁶× *below* any feature a
#: board can have, so :func:`snap_lines_to` cannot silently move real geometry.
SNAP_TOL_MM: float = 1e-9


class UnmeshedCoordinateError(ValueError):
    """Raised by :func:`snap_lines_to` when a coordinate has no mesh line at all.

    Distinct from the drift this function exists to correct: drift is a line in
    the wrong place, this is no line. Fatal for a zero-thickness sheet, so it
    raises rather than warning."""


def snap_lines_to(mesh, axis: str, values, *,
                  tol_mm: float = SNAP_TOL_MM) -> dict:
    """Force mesh lines back onto the **exact** coordinates of ``values``.

    ``SmoothMeshLines`` rebuilds an axis by accumulating cell widths, so a line
    it was given at ``z = 1.575`` can come back as ``1.5750000000000028``. Three
    femtometres is irrelevant to any field — and fatal to a **zero-thickness**
    primitive, because CSXCAD's ``CSPrimBox::IsInside`` is an exact comparison.
    A sheet at ``z = h`` is "inside" only for coordinates that *are* ``h``, so a
    drifted line means the sheet catches no E-field edge at all: openEMS then
    prints ``Unused primitive (type: Box) detected in property: patch!`` and
    simulates the structure without it.

    MEASURED, issue SR-583: this dropped the patch conductor from the far-field
    control. ``|S11|`` read 0.00 dB flat from 1.5 to 3.5 GHz (an open circuit,
    not a mistuned antenna), ``Prad`` came back **negative**, directivity was
    ``-inf`` — and the pattern still looked plausible, with a believable 15-17 dB
    front-to-back. Snapping the single z line restored the patch: 17,694 →
    18,796 PEC edges. Four other hypotheses (thirds-rule 2-D edge treatment,
    air margin, the substrate, port geometry) were excluded first; none of them
    was it.

    **Three-dimensional metal does not need this.** A box with real thickness
    owns interior coordinates, so a boundary line that drifts by a femtometre
    changes nothing — which is why the board exporter's PEC copper (extruded
    over ``layer.thickness_mm``) has never shown this and why
    :func:`build_general_mesh` does not call this. Lossy board copper is 2-D
    since SR-1613, so ``run._prepare_sim`` snaps its sheet planes after meshing
    (MEASURED: without it the 915 MHz IFA's whole radiator — twelve graphic
    polygons at ``z = 0.835``, the line drifted to ``0.8350000000000045`` —
    was dropped and |S11| read −0.01 dB flat).

    Raises :class:`UnmeshedCoordinateError` if some value has no line within
    ``tol_mm``: that is not drift but a missing line, and for a 2-D sheet it is
    equally fatal. Returns ``{"snapped": n, "max_drift_mm": d}``.
    """
    lines = np.asarray(mesh.GetLines(axis), dtype=float)
    if lines.size == 0:
        msg = f"axis {axis!r} has no mesh lines"
        raise UnmeshedCoordinateError(msg)
    snapped, max_drift, missing = 0, 0.0, []
    for value in np.atleast_1d(np.asarray(values, dtype=float)):
        k = int(np.argmin(np.abs(lines - value)))
        drift = lines[k] - value
        if abs(drift) > tol_mm:
            missing.append((float(value), float(drift)))
            continue
        max_drift = max(max_drift, abs(float(drift)))
        if drift != 0.0:
            lines[k] = value
            snapped += 1
    if missing:
        detail = ", ".join(f"{v:g} (nearest line is {d:+.3g} mm away)"
                           for v, d in missing)
        msg = (f"axis {axis!r}: no mesh line within {tol_mm:g} mm of {detail} "
               f"— add the line before smoothing; a zero-thickness primitive "
               f"there would be dropped silently")
        raise UnmeshedCoordinateError(msg)
    if snapped:
        mesh.SetLines(axis, lines)
    return {"snapped": snapped, "max_drift_mm": max_drift}


#: A line this close to a drawn coordinate IS that coordinate, mm — the
#: exporter's tie tolerance (``export_geometry._SAME_EDGE_TOL_MM``, SR-3335).
RELAND_TOL_MM: float = 1e-7


def reland_lines(mesh, axis: str, targets, *,
                 tol_mm: float = RELAND_TOL_MM) -> int:
    """Put every mesh line within ``tol_mm`` of a coordinate in ``targets`` back
    ON it; returns how many moved (SR-3348).

    The mesher can hand an edge's line back a last bit off the edge two ways:
    the sliver / CFL merge replaces a cluster with its mean, and the mean of a
    cluster around an edge need not be the edge (measured on the solar
    corridor rig: the y = 110.0 edge of a pour became 110.00000000000001), and
    ``SmoothMeshLines`` re-accumulates the lines it keeps (the via-transition
    stack's z = 1.07 came back 1.0699999999999998). The engine counts an edge
    as metal only where the primitive's boundary EQUALS the line, so the
    primitive loses its row of PEC edges on that side — the SR-3335 tie,
    recreated by the mesher after the exporter had removed it. Unlike
    :func:`snap_lines_to` it never raises and never adds a line: a target with
    no line near it is simply not a line.
    """
    vals = sorted({float(v) for v in targets})
    if not vals:
        return 0
    lines = np.asarray(mesh.GetLines(axis), dtype=float)
    if lines.size == 0:
        return 0
    tgt = np.asarray(vals)
    k = np.searchsorted(tgt, lines)
    lo = tgt[np.clip(k - 1, 0, len(tgt) - 1)]
    hi = tgt[np.clip(k, 0, len(tgt) - 1)]
    nearest = np.where(np.abs(lines - lo) <= np.abs(hi - lines), lo, hi)
    move = (np.abs(nearest - lines) <= tol_mm) & (nearest != lines)
    if not move.any():
        return 0
    lines[move] = nearest[move]
    mesh.SetLines(axis, np.unique(lines))
    return int(move.sum())


def add_outer_lines(mesh, model, floor_mm: float, axes: str = "xy") -> dict:
    """The lines of the bodies around the board (:mod:`.bodies`), added AFTER
    the fine pass so a wall 10 mm out does not drag the fine cell to it. A line
    within ``floor_mm`` (the CFL floor) of one that is there is left out, so a
    body never sets the timestep. It is the floor and not the cell: a 1.5 mm
    wall under a 0.8 mm cell needs both its faces, or it solves as another
    thickness. A metal face left without a line gets one just inside it
    (:func:`_line_inside_face`). Returns ``{axis: (lo, hi)}`` of what the air box
    has to clear: the bodies' extent, or the geometry's own without any."""
    extent = getattr(model, "body_extent_mm", None) or {}
    wanted = getattr(model, "body_lines_mm", None) or {}
    faces = getattr(model, "body_metal_faces_mm", None) or {}
    x0, y0, x1, y1 = model.board_bbox_mm
    own = {"x": (x0, x1), "y": (y0, y1)}
    out = {}
    for ax in axes:
        have = np.asarray(mesh.GetLines(ax), dtype=float)
        lo, hi = own.get(ax) or (float(have.min()), float(have.max()))
        for v in wanted.get(ax, ()):
            if have.size and float(np.min(np.abs(have - v))) < floor_mm:
                continue
            mesh.AddLine(ax, v)
            have = np.append(have, v)
        for face, far in faces.get(ax, ()):
            v = _line_inside_face(have, face, far, floor_mm)
            if v is not None:
                mesh.AddLine(ax, v)
                have = np.append(have, v)
        blo, bhi = extent.get(ax, (lo, hi))
        out[ax] = (min(lo, blo), max(hi, bhi))
    return out


def _line_inside_face(have, face: float, far: float, floor_mm: float) -> float | None:
    """The line a metal body's ``face`` still needs, ``None`` when it has one within
    ``floor_mm`` inside it. Metal starts at the first line inside its face, so a face
    whose own line gave way to one just OUTSIDE it is solved a cell further in: a
    battery drawn 0.5 mm off an antenna, 1.2 mm off it."""
    inward = 1.0 if far > face else -1.0
    depth = (have - face) * inward
    if np.any((depth >= -SNAP_TOL_MM) & (depth < floor_mm)):
        return None
    out = depth[(depth < 0) & (depth > -floor_mm)]
    if not out.size:
        return None
    into = float(out.max()) + floor_mm
    if into > abs(far - face) or np.min(np.abs(depth - into)) < floor_mm * (1 - 1e-9):
        return None
    return face + inward * into


def pin_vias(mesh, barrels: list, *, pin: bool) -> dict:
    """Which via barrels no mesh line crosses, and (``pin``) a line through each.

    The engine keeps a cylinder only where a z-directed mesh edge lies inside
    it. A 0.3 mm drill between two lines 0.35 mm apart has none, so the via is
    not in the solve and the copper it joins is open: the 2.44 GHz IFA fixture
    lost its short that way at a 1.2 mm cell and read 2.99 GHz, where the 0.8
    and 1.6 mm cells either side of it read 2.48. A row is ``(x, y, r)``, or a slot's
    ``(x, y, r, half length in x, in y)`` (#659). Returns ``{off_mesh, pinned}``."""
    def missed() -> list:
        x, y = (np.asarray(mesh.GetLines(a), dtype=float) for a in "xy")
        return [(vx, vy, r) for vx, vy, r, *slot in barrels
                if sum(max(np.min(np.abs(g - v)) - a, 0.0) ** 2 for g, v, a in zip(
                    (x, y), (vx, vy), slot or (0.0, 0.0), strict=True)) >= r * r]
    off = missed()
    if not (pin and off):
        return {"off_mesh": len(off), "pinned": 0}
    for vx, vy, r in off:
        for ax, v in (("x", vx), ("y", vy)):
            if np.min(np.abs(np.asarray(mesh.GetLines(ax), dtype=float) - v)) > 0.5 * r:
                mesh.AddLine(ax, v)
    left = len(missed())
    return {"off_mesh": left, "pinned": len(off) - left}


#: How much larger than it is a barrel is drawn for the solve: enough that the mesh lines on
#: its faces are inside it wherever its axis line is (#945).
BARREL_GROWTH = 1.1
#: Pad over barrel radius below which a via keeps its size: a larger barrel would leave its
#: pad no cell of its own, and the engine drops what owns none.
_PAD_OVER_BARREL = 1.25


def widen_vias(csx, mesh, vias: list) -> list:
    """Draw each board via that is one mesh line wide so that the lines on its faces count
    too, and return ``[x, y]`` of those one line wide all the same. A row is ``(x, y, barrel
    radius, pad radius)``.

    The mesher puts lines on a barrel's faces, and the engine keeps the z-edges INSIDE the
    cylinder: the one on its axis alone, which has the inductance of a wire a quarter as
    thick. A 5 GHz strip grounded by two vias read 7 to 8 % low that way (#945). The mesh is
    left as it is, and so is a barrel wide enough to hold several lines, or a through-hole
    pad's: larger, those reach the clearance hole of a plane they pass."""
    x, y = (np.asarray(mesh.GetLines(a), dtype=float) for a in "xy")

    def thin(vx: float, vy: float, r: float) -> bool:
        inside = (x[:, None] - vx) ** 2 + (y[None, :] - vy) ** 2 < (r * (1 - 1e-6)) ** 2
        return np.count_nonzero(inside) == 1

    narrow = [v for v in vias if thin(*v[:3])]
    grow = {tuple(round(c, 6) for c in v[:3]) for v in narrow if v[3] >= _PAD_OVER_BARREL * v[2]}
    for p in csx.GetAllPrimitives() if grow else ():
        if type(p).__name__ == "CSPrimCylinder" and tuple(
                round(float(c), 6) for c in (*p.GetStart()[:2], p.GetRadius())) in grow:
            p.SetRadius(p.GetRadius() * BARREL_GROWTH)
    return [[round(float(c), 4) for c in v[:2]] for v in narrow
            if tuple(round(c, 6) for c in v[:3]) not in grow
            or thin(*v[:2], v[2] * BARREL_GROWTH)]


def _reland_drawn_edges(mesh, model, extra_lines: dict, keep_lines: dict) -> dict:
    """:func:`reland_lines` on every axis of :func:`build_general_mesh`'s mesh:
    in-plane onto the board's metal edges and the forced lines, z onto the
    copper slabs' faces (SR-3348: a 3-D slab's face drifts too — z = 1.07 came
    back 1.0699999999999998 on the via-transition stack, leaving the slab's
    bottom row of edges unmetalled). Lossy copper is drawn as sheets
    (SR-1613): its layer faces carry no primitive and its sheet planes are
    snapped by the caller, so z is left alone there. A body's lines go back to
    its faces first, so the board wins a tie. Returns the counts."""
    for ax, vals in (getattr(model, "body_lines_mm", None) or {}).items():
        reland_lines(mesh, ax, vals, tol_mm=SNAP_TOL_MM)
    out = {ax: reland_lines(mesh, ax, [*getattr(model, f"metal_edges_{ax}"),
                                       *extra_lines.get(ax, []),
                                       *keep_lines.get(ax, [])])
           for ax in ("x", "y")}
    faces = ([] if getattr(model, "copper_sheet_z_mm", None)
             else [z for pair in model.layer_z_mm.values() for z in pair])
    out["z"] = reland_lines(mesh, "z", faces)
    return out


def merge_close_lines(lines, tol_mm: float, keep=None,
                      max_span_mm: float | None = None) -> np.ndarray:
    """Collapse mesh lines closer than ``tol_mm`` into their cluster mean —
    except ``keep`` lines, which are load-bearing and never move.

    Forced lines come from independent sources (metal edges, thirds-rule
    straddles, port centres) that can land arbitrarily close to each other.
    A via is *concentric* edges (barrel r = drill/2 + plating, pad r = size/2),
    so whenever ``2·res/3 ≈ r_barrel + r_pad`` a barrel straddle lands on the
    pad edge: at λ/50 / 4 GHz that is 0.4764 mm vs 0.475 mm for a 0.6/0.3 via
    — a 1.4 µm sliver cell.  ``SmoothMeshLines`` never merges existing lines,
    and one sliver anywhere collapses the global CFL timestep by orders of
    magnitude (the sliver spans all z, so it always coincides with the fine
    dielectric z-cells).  Clustering is transitive (consecutive gaps ≤
    ``tol_mm`` chain) — fine for structureless straddle chains, but on dense
    copper the chains span *hundreds* of µm and collapse to their mean,
    silently destroying any refinement structure a caller forced (measured
    on the issue SR-288 solar_charger corridor: 1916/1826 merged lines per
    axis, a width/3 launch lattice reduced back to ~one cell across the
    strip).  ``keep`` marks caller-forced lines (ports, corridor lattices,
    ``mesh_override``): they are emitted verbatim, non-keep lines within
    ``tol_mm`` of one are absorbed into it (the sliver guard still holds),
    and the remaining lines cluster-merge as before — with any resulting
    mean that lands within ``tol_mm`` of a keep line dropped rather than
    emitted as a sliver.  Returns the sorted, deduplicated, merged array.

    ``max_span_mm`` bounds that transitive chain. **It defaults to ``tol_mm``
    (issue SR-794): no line ever moves further than the tolerance it was merged
    at.** That is the promise this function's own introducing commit
    (``729325da``) made in its message and never implemented.

    Unbounded — ``max_span_mm=float("inf")``, which is now an explicit
    opt-*in* — a run of lines each within ``tol_mm`` of the next collapses to
    a single mean no matter how far the run reaches. Measured on
    solar_charger's ``filled_polygon`` geometry: one cluster absorbed
    **52 153 lines spanning 25.7 mm of a 27.3 mm board** and emitted one line
    at their mean, so the mesh silently became 146×23×15 instead of millions
    of cells — a fast, plausible, entirely wrong model, with no budget error
    and no warning. With the bound the same set yields 1 780 y-lines at a
    measured worst-case displacement of 10.34 µm against a 14.29 µm tolerance.

    What flipping the default cost, for the record (SR-794): all nine validated
    fixture meshes are bit-identical — their forced-line sets are sparse
    enough that no chain ever exceeded the tolerance, so only dense input was
    ever affected. solar_charger's *region plans* did move, because they had
    been fitting their cell budget partly **by** this collapse; the honest
    mesh needs the CFL floor (``min_gap_mm``) as a real coarsening lever, and
    :func:`~kicad_mcp.openems.region.plan_region_mesh` now walks one.

    The per-run escape hatch for the same trap is
    :func:`kicad_mcp.openems.cavity.run_cavity_point`'s ``lambda_frac=`` (pick
    a λ/N whose straddles clear the via geometry) — the via-fence study's
    documented lesson (``design/openems_via_fence_2026-07-13.md``); this guard
    removes the class at any resolution.
    """
    arr = np.unique(np.asarray(lines, dtype=float))
    if arr.size <= 1 or tol_mm <= 0:
        return arr
    keep_arr = (np.unique(np.asarray(keep, dtype=float))
                if keep is not None else np.empty(0))
    if keep_arr.size:
        # keep lines must not sliver among themselves — the caller's pitch is
        # trusted, but coincident forced sources (port centre on a lattice
        # line) still dedupe transitively at the same tolerance.
        keep_arr = merge_close_lines(keep_arr, tol_mm)
        near_keep = np.min(
            np.abs(arr[:, None] - keep_arr[None, :]), axis=1) <= tol_mm
        arr = arr[~near_keep]                      # absorbed into keep lines
    # None => tol_mm (bounded). float("inf") is the explicit unbounded opt-in.
    span_cap = float(tol_mm) if max_span_mm is None else float(max_span_mm)
    out: list[float] = []
    start = 0
    for i in range(1, arr.size + 1):
        # Close the cluster on a real gap, or when extending it would move a
        # member further than the tolerance allows (the chain bound above).
        if (i == arr.size or arr[i] - arr[i - 1] > tol_mm
                or arr[i] - arr[start] > span_cap):
            out.append(float(arr[start:i].mean()))
            start = i
    if keep_arr.size:
        out = [v for v in out
               if np.min(np.abs(keep_arr - v)) > tol_mm]   # no new slivers
        out = sorted(set(out) | set(float(k) for k in keep_arr))
    return np.asarray(out)


def apply_min_gap_floor(lines, floor_mm: float, keep=None) -> np.ndarray:
    """Raise every surviving gap to ``floor_mm`` **without** collapsing a run
    to a single line — issue SR-872's replacement for the unbounded merge.

    The CFL floor and the sliver merge (:func:`merge_close_lines`) want
    opposite things, and SR-794 could only fix the sliver half.  The floor's
    contract is *no surviving gap is below the floor*, and a bounded chain
    cannot deliver it: the cluster closes at the cap, so the means it emits
    land closer together than the floor (measured: 0.0224 mm against a
    0.03 mm floor).  So the floor kept an **unbounded** chain, collapsing a
    whole run to one mean — displacement bounded only by the cluster span,
    and after SR-794 handed it a denser input it collapsed *harder* than
    before (solar's corridor plan: 145/139 in-plane lines against main's
    210/154).

    This pass keeps the unbounded clustering and changes only what each
    cluster **emits**: instead of one mean, ``floor(span / floor_mm)``
    equal intervals spanning ``[lo, hi]``, i.e. the most lines that still
    clear the floor.  A cluster narrower than the floor has no such
    subdivision and falls back to its mean — which is exactly today's
    behaviour, in exactly the case that matters (see property 3).

    That satisfies all three properties SR-872 requires jointly, where the
    thinning primitive it rejected satisfied two:

    1. **no surviving gap below the floor** — within a cluster the pitch is
       ``span / floor(span / floor_mm) >= floor_mm`` by construction;
       between clusters the emitted extremes are real members of each and
       consecutive clusters are more than ``floor_mm`` apart by definition.
    2. **bounded displacement** — every input line lies within ``pitch / 2``
       of an emitted line, and ``pitch < 2 · floor_mm``, so no line moves
       further than the floor.  The mean collapse bounds displacement only
       by the cluster span: on solar_charger's ``filled_polygon`` that was
       **12.8 mm**, against ``< 0.03 mm`` here.
    3. **a surviving line inside every metal feature** — the property that
       was never written down and that thinning broke, by keeping a run's
       FIRST member (0.0) where averaging keeps its MEAN (0.0145), putting
       the survivor outside a thin polygon so openEMS dropped the metal
       (``dropped_primitives`` + ``excitation_covered: False``).  This pass
       keeps averaging for every cluster narrower than the floor — the only
       clusters that can sit inside a sub-floor feature — and for wider ones
       emits *more* lines than the mean did, including both extremes.  It is
       a superset of the survivors the validated meshes were measured on.

    ``keep`` lines are emitted verbatim — ALL of them, at whatever mutual
    pitch the caller chose (SR-1159: the floor's gap guarantee explicitly
    excludes keep-keep gaps; deduping them here chain-collapsed dense keep
    families and silently under-resolved the solve). Non-keep lines within
    ``floor_mm`` of a keep are absorbed into it, and any emitted line
    landing within ``floor_mm`` of a keep line is dropped rather than
    re-slivering the grid. Callers own sliver-deduping the keep set first
    (:func:`_merge_axis_lines` hands in the tolerance-deduped survivors).
    """
    arr = np.unique(np.asarray(lines, dtype=float))
    if arr.size <= 1 or floor_mm <= 0:
        return arr
    keep_arr = (np.unique(np.asarray(keep, dtype=float))
                if keep is not None else np.empty(0))
    if keep_arr.size:
        # SR-1159: keep lines are FORCED and their mutual pitch is the
        # caller's (build_general_mesh's contract: "except between two
        # keep_lines, whose pitch the caller owns"). This pass used to
        # dedupe the keep set against itself AT THE FLOOR, chain-collapsing
        # any keep family pitched between the sliver tolerance and the
        # floor — measured: two interleaved keep lattices (0.097 +
        # 0.1296 mm) under a 0.0424 mm floor kept 6 of 46 requested lines,
        # and the resulting silently under-resolved solve read εeff 3.92
        # where the honoured lattice reads 3.37. Keeps pass through
        # verbatim; the caller hands in a sliver-deduped set
        # (:func:`_merge_axis_lines` does).
        near_keep = np.min(
            np.abs(arr[:, None] - keep_arr[None, :]), axis=1) <= floor_mm
        arr = arr[~near_keep]
    out: list[float] = []
    start = 0
    for i in range(1, arr.size + 1):
        if i == arr.size or arr[i] - arr[i - 1] > floor_mm:
            lo, hi = float(arr[start]), float(arr[i - 1])
            n_int = int((hi - lo) // floor_mm)
            # `//` can round up by one ulp on an exact multiple; back off
            # until the pitch genuinely clears the floor.
            while n_int > 0 and (hi - lo) / n_int < floor_mm:
                n_int -= 1
            if n_int <= 0:
                # narrower than the floor: no subdivision clears it, so keep
                # the mean — a representative in the MIDDLE of the feature.
                out.append(float(arr[start:i].mean()))
            else:
                out.extend(float(v) for v in np.linspace(lo, hi, n_int + 1))
            start = i
    if keep_arr.size:
        out = [v for v in out if np.min(np.abs(keep_arr - v)) > floor_mm]
        out = sorted(set(out) | {float(k) for k in keep_arr})
    return np.unique(np.asarray(out, dtype=float))


def _merge_axis_lines(ax, before, keep_vals, merge_tol, min_gap_mm,
                      keep_requested, keep_surviving,
                      collapse_warnings, *, edge_vals=None,
                      edge_displaced: dict | None = None,
                      fallback_spans: list | None = None) -> np.ndarray:
    """One in-plane axis of :func:`build_general_mesh`'s merge stage: the
    sliver merge, then the CFL floor, then SR-723's keep-survival accounting
    (mutating the three summary collections passed in). Returns the merged
    line array.

    The sliver merge and the CFL floor want opposite things, which is why the
    floor is a different primitive and not a second call to the same one
    (SR-794, SR-872):

    * the sliver merge promises "no line moves further than the tolerance" —
      bounding the chain is what makes that true, and is the whole point of
      SR-794;
    * the floor promises "no surviving gap is below the floor", and a BOUNDED
      merge cannot deliver it — the cluster closes at the cap, so the means
      it emits land closer together than the floor (measured with the bound
      applied here: the solar corridor's rebuilt grid carried a 0.0224 mm gap
      against a 0.03 mm floor).

    Until SR-872 the floor was therefore an UNBOUNDED ``merge_close_lines``,
    which bought the gap guarantee by collapsing a whole run to one mean —
    and after SR-794 handed it a denser input it collapsed HARDER than before
    (solar's corridor plan: 145/139 in-plane lines against main's 210/154).
    It was the last place the mesher traded resolution away silently.
    ``apply_min_gap_floor`` keeps the unbounded clustering — that part is
    load-bearing — and changes what each cluster emits: as many equal
    intervals across [lo, hi] as still clear the floor, and the mean only
    when the cluster is narrower than the floor. That is a superset of the
    old survivors, so displacement is bounded by the floor instead of the
    cluster span, without moving the representative of a sub-floor feature
    off its middle — the unwritten third property that killed the thinning
    primitive (it kept a run's FIRST member, 0.0 instead of 0.0145, putting
    the survivor outside a thin polygon so openEMS dropped the metal:
    ``dropped_primitives`` + ``excitation_covered: False``).

    **Keep-survival accounting (SR-723):** the keep channel shields keep lines
    from NON-keep merging, and (since SR-1159) the CFL floor emits keeps
    verbatim at whatever mutual pitch the caller chose — only the SLIVER
    merge still dedupes the keep set against itself (coincident forced
    sources must not sliver), so a keep lattice pitched at or below the
    sliver tolerance is still chain-merged away.
    ``plan_region_mesh`` rejects that density up front; the count here is the
    backstop for every other caller — a keep line that did not survive must
    never be silent.

    **Metal edges (SR-3414):** ``edge_vals`` are the axis' metal edges. In both
    passes an edge keeps its line and a helper within the threshold gives way
    (:mod:`.mesh_edges` states the rule for two edges closer than the
    threshold); ``edge_displaced`` receives ``{edge: reason}`` for each edge
    the last pass left without a line. With ``edge_vals=None`` both passes are
    what they were before SR-3414. Under the floor, a chain of lines holding a
    run of edges that collapsed to its mean is given the lines of that old
    merge instead (:func:`_floor_legacy_fallback`); ``fallback_spans``
    receives each such chain's ``(lo, hi)``.
    """
    # The keep set dedupes against itself at the sliver tolerance only
    # (coincident forced sources). SR-1159: the floor emits keeps verbatim, so
    # it receives this deduped set — the raw one would re-union sub-tolerance
    # keep pairs back into the grid.
    keep_dedup = None
    if keep_vals is not None:
        keep_dedup = merge_close_lines(
            np.unique(np.asarray(keep_vals, dtype=float)), merge_tol)
    after, displaced = merge_lines_edges_first(
        before, merge_tol, keep=keep_dedup, edges=edge_vals,
        merge_helpers=merge_close_lines)
    floored = bool(min_gap_mm and min_gap_mm > merge_tol)
    if floored:
        collapsed: list[float] = []
        after, displaced = merge_lines_edges_first(
            after, min_gap_mm, keep=keep_dedup, edges=edge_vals,
            merge_helpers=apply_min_gap_floor,
            min_cell_fraction=FLOOR_MIN_CELL_FRACTION, collapsed_out=collapsed)
        if collapsed:
            after, spans = _floor_legacy_fallback(
                before, after, keep_dedup, merge_tol, min_gap_mm, collapsed,
                edge_vals, displaced)
            if fallback_spans is not None:
                fallback_spans.extend(spans)
    if edge_displaced is not None:
        edge_displaced.update(displaced)
    req = np.unique(np.asarray(keep_vals if keep_vals is not None else [],
                               dtype=float))
    if req.size:
        grid = np.asarray(after, dtype=float)
        lost = int(np.sum(
            np.min(np.abs(grid[None, :] - req[:, None]), axis=1) > 1e-9))
        keep_requested[ax] = int(req.size)
        keep_surviving[ax] = int(req.size - lost)
        if lost:
            collapse_warnings.append(
                f"axis {ax!r}: only {req.size - lost:,} of {req.size:,} "
                f"keep lines survived the merge (tol {merge_tol:g} mm"
                + (f", floor {min_gap_mm:g} mm" if floored else "")
                + ") — the protected lattice was denser than the tolerance "
                "carries and has been partly merged away")
    return after


def _floor_legacy_fallback(before, after, keep_dedup, merge_tol, min_gap_mm,
                           collapsed, edge_vals, displaced: dict):
    """SR-3414 rule 4 on one axis: the pre-SR-3414 merge of ``before``, spliced
    into ``after`` over every chain that holds a collapsed edge run. Edges in
    those spans are re-labelled ``legacy_fallback`` in ``displaced`` (only the
    ones the finished mesh leaves off a line are ever reported). Returns
    ``(lines, spans)``."""
    legacy, _ = merge_lines_edges_first(
        before, merge_tol, keep=keep_dedup, edges=None,
        merge_helpers=merge_close_lines)
    legacy, _ = merge_lines_edges_first(
        legacy, min_gap_mm, keep=keep_dedup, edges=None,
        merge_helpers=apply_min_gap_floor)
    out, spans = splice_legacy_clusters(before, after, legacy, min_gap_mm, collapsed)
    edges = np.unique(np.asarray(edge_vals, dtype=float))
    displaced.update({float(v): "legacy_fallback" for v in edges[in_spans(edges, spans)]})
    return out, spans


def _merge_in_plane(mesh, keep_lines: dict, merge_tol: float, min_gap_mm,
                    axis_edges: dict, fallback: dict | None = None,
                    ) -> tuple[dict, dict, dict, list, dict]:
    """The merge stage of :func:`build_general_mesh` on both in-plane axes:
    :func:`_merge_axis_lines` per axis, the SR-794 collapse guard, and the
    merged lines written back to ``mesh``. ``axis_edges`` maps an axis to its
    metal edges (empty = the merge before SR-3414); ``fallback`` receives, per
    axis, the spans the floor took from the old merge. Returns ``(merged_lines,
    keep_requested, keep_surviving, collapse_warnings, displaced)``."""
    merged_lines: dict[str, int] = {}
    keep_requested: dict[str, int] = {}
    keep_surviving: dict[str, int] = {}
    collapse_warnings: list[str] = []
    displaced: dict[str, dict] = {"x": {}, "y": {}}
    for ax in ("x", "y"):
        before = mesh.GetLines(ax)
        after = _merge_axis_lines(
            ax, before, keep_lines.get(ax) or None, merge_tol, min_gap_mm,
            keep_requested, keep_surviving, collapse_warnings,
            edge_vals=axis_edges.get(ax), edge_displaced=displaced[ax],
            fallback_spans=None if fallback is None else fallback.setdefault(ax, []))
        merged_lines[ax] = int(len(before) - len(after))
        # Floor guard (SR-794 item 5): a simplification that removes almost the
        # whole line set is a defect report, not a compression win. The span
        # bound in merge_close_lines makes the pathological case (107 943 → 23)
        # unreachable, so this should never fire — which is exactly why it is
        # worth having. It reports; it does not veto, because the honest
        # response to "this mesh is wrong" is the caller's to choose.
        if len(before) >= _COLLAPSE_MIN_LINES and \
                len(after) <= len(before) * _COLLAPSE_RATIO:
            collapse_warnings.append(
                f"axis {ax!r}: merge collapsed {len(before):,} forced lines to "
                f"{len(after):,} ({len(after) / len(before):.2%}) at tol "
                f"{merge_tol:g} mm — the mesh may be silently under-resolved")
        if merged_lines[ax]:
            mesh.SetLines(ax, after)
    return merged_lines, keep_requested, keep_surviving, collapse_warnings, displaced


def _z_lines(model, extra_lines: dict, keep_lines: dict) -> set[float]:
    """The z planes of the board: copper faces, four through each dielectric, the
    mask coat's far face and the caller's own."""
    z_vals: set[float] = set()
    for zb, zt in model.layer_z_mm.values():
        z_vals.add(zb)
        z_vals.add(zt)
    for _eps, zb, zt in model.dielectrics:
        for zz in np.linspace(zb, zt, 4):
            z_vals.add(float(zz))
    # SR-3305: the far face of the solder-mask coat's outer cell — as thick as
    # the copper or the coat, so it is never the smallest z cell by much.
    for z in getattr(model, "mask_z_mm", ()):
        z_vals.add(float(z))
    for z in extra_lines.get("z", []):
        z_vals.add(z)
    for z in keep_lines.get("z", []):
        z_vals.add(z)                # z is exempt from merging anyway
    return z_vals


def build_general_mesh(
    mesh,
    model,
    *,
    resolution_mm: float,
    air_margin_mm: float,
    extra_lines: dict | None = None,
    keep_lines: dict | None = None,
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    res_bg_mm: float | None = None,
    ratio_fine: float = 1.3,
    ratio_bg: float = 1.5,
    merge_tol_mm: float | None = None,
    min_gap_mm: float | None = None,
    max_cells: int = DEFAULT_MAX_CELLS,
    raise_on_budget: bool = True,
    edge_priority: bool = True,
    edge_displaced_out: dict | None = None,
    xy_absorber_cells: int = 0,
) -> dict:
    """Mesh an arbitrary exported board: thirds-rule lines on every metal edge,
    a **graded** background fill, fine z through each dielectric, and an air box.

    ``model`` is the :class:`~kicad_mcp.openems.export.ExportedModel` (carries the
    metal-edge coords + z-stack + board bbox). ``extra_lines`` optionally forces
    extra mesh lines (``{"x": [...], "y": [...], "z": [...]}``) — e.g. at port
    locations or for a hand-tuned override (scope-doc decision #5).
    ``keep_lines`` (issue SR-288) are forced lines that are additionally
    **protected** from the sliver-cell merge below: on dense copper the
    transitive cluster-merge collapses hundreds-of-µm line chains to their
    mean, silently destroying forced refinement structure (measured: a
    width/3 launch lattice reduced to ~one cell across the strip). Put
    load-bearing structure (port centres, a corridor lattice) in
    ``keep_lines``; best-effort refinement stays in ``extra_lines``.

    **Graded meshing (D2):** two ``SmoothMeshLines`` passes per axis — a tight
    ``ratio_fine`` (default 1.3) pass at ``resolution_mm`` holding the metal
    edges, then a looser ``ratio_bg`` (1.5) pass at the coarser ``res_bg_mm``
    (default 5× ``resolution_mm``) filling the air volume. Metal stays at the
    fine pitch while air coarsens, cutting cell count vs a uniform fine mesh.

    **Cell-budget guard (D2):** estimates ``nx·ny·nz`` and, if it exceeds
    ``max_cells``, raises :class:`MeshBudgetError` (``raise_on_budget=True``) or
    returns a ``budget_exceeded`` warning — so the caller can coarsen instead of
    launching an intractable run. The estimate is in the returned summary.

    **Sliver-cell guard:** before smoothing, in-plane forced lines closer than
    ``merge_tol_mm`` (default ``resolution_mm / 20``) are merged
    (:func:`merge_close_lines`) — independent edge/straddle/port lines can
    otherwise land µm apart and collapse the CFL timestep by orders of
    magnitude.  z is exempt: real sub-tolerance z features exist (copper foil
    is 35 µm) and the z stack is built from explicit layer boundaries, not
    colliding straddles.  Merged line counts land in the summary
    (``merged_lines``).

    **CFL floor (``min_gap_mm``, issue SR-288):** the sliver merge only
    guarantees gaps > ``merge_tol_mm`` (res/20), and gaps *at* that floor set
    the global timestep — measured on the solar corridor run as dt 2.1e-14 s
    (0.01 mm cells), where the 1.15 ns Gaussian excitation alone consumed 54k
    of the 60k-timestep budget and the S-params were source tail. Passing
    ``min_gap_mm`` runs a second keep-aware merge at that coarser tolerance —
    **explicitly unbounded**, because a floor is a gap guarantee and only an
    unbounded chain delivers one (see the call site: this is the one place
    SR-794's bound is wrong) — so no in-plane gap
    (except between two ``keep_lines``, whose pitch the caller owns) is
    smaller — trading a little local edge fidelity for a
    CFL timestep bounded by physics (pick ≈ the z-stack's finest cell; finer
    in-plane gaps buy nothing once z dominates). Off by default: validated
    fixtures keep their exact meshes.

    **Metal edges keep their line (SR-3414):** openEMS makes a mesh edge PEC
    when it lies inside the copper, so an edge without a line is solved up to
    a cell away from where it is drawn. In both merges above a metal-edge line
    wins: a thirds-rule or ``extra_lines`` line within the threshold gives
    way, and two metal edges closer than the threshold are both kept down to
    the minimum cell — ``min_gap_mm`` under a floor (its gap guarantee is
    unchanged), half the sliver tolerance without one (so ``dt`` can shrink
    by at most 2x there); closer than that is a conflict. The summary's
    ``edges_off_line`` counts and lists every metal edge the finished mesh has
    no line on, with its distance and the reason
    (:func:`~.mesh_edges.edges_off_line_report`); ``edge_displaced_out``
    receives the per-axis reasons for a caller that moves lines afterwards and
    re-reports. ``edge_priority=False`` is the merge as it was before SR-3414
    (edges averaged like any helper) — for an A/B, not for a solve.

    **z air (#103):** ``z_air_above_mm`` / ``z_air_below_mm`` default to
    :func:`default_z_air_mm` — at least :data:`DEFAULT_Z_AIR_MIN_MM` (6 mm) on
    each side, so a ``PML_8`` absorber stays out of a thin board. The summary's
    ``z_air_mm`` says what the box was given and whether it was the default.

    **x/y air (#185):** ``xy_absorber_cells > 0`` widens the x/y air to at
    least :func:`~.absorber.min_xy_air_mm` of those cells at the background
    pitch, so an absorber that deep stays off the outline; the summary's
    ``xy_air_mm`` then says what was asked and what was given.
    :func:`~.run_ports.simulate_ports` passes its ``PML_N`` depth here; ``0``
    (this function's default, and MUR's) keeps ``air_margin_mm`` as given.

    Honest about its limits: graded thirds-rule + λ/N is a *reasonable default*,
    not a guarantee — dense / multi-GHz boards still need ``extra_lines``.
    """
    extra_lines = extra_lines or {}
    keep_lines = keep_lines or {}
    res_bg = res_bg_mm if res_bg_mm is not None else resolution_mm * 5.0
    xmin, ymin, xmax, ymax = model.board_bbox_mm

    # In-plane: thirds-rule straddle on every metal edge + forced lines, smoothed
    # at the FINE pitch first (ratio_fine), then air-box walls smoothed at the
    # COARSE background pitch (ratio_bg) so the air volume grades out.
    for ex in model.metal_edges_x:
        add_edge(mesh, "x", ex, resolution_mm)
    for ey in model.metal_edges_y:
        add_edge(mesh, "y", ey, resolution_mm)
    for ax in ("x", "y"):
        for v in extra_lines.get(ax, []):
            mesh.AddLine(ax, v)
        for v in keep_lines.get(ax, []):
            mesh.AddLine(ax, v)
    merge_tol = merge_tol_mm if merge_tol_mm is not None else resolution_mm / 20.0
    axis_edges = {"x": model.metal_edges_x, "y": model.metal_edges_y}
    fallback: dict[str, list] = {"x": [], "y": []}
    merged_lines, keep_requested, keep_surviving, collapse_warnings, displaced = (
        _merge_in_plane(mesh, keep_lines, merge_tol, min_gap_mm,
                        axis_edges if edge_priority else {}, fallback))
    mesh.SmoothMeshLines("x", resolution_mm, ratio_fine)
    mesh.SmoothMeshLines("y", resolution_mm, ratio_fine)
    outer_floor = max(merge_tol_mm or 0.0, min_gap_mm or resolution_mm / 20.0)
    outer = add_outer_lines(mesh, model, outer_floor)
    xmin, xmax = outer["x"]
    ymin, ymax = outer["y"]
    air_xy = max(air_margin_mm, min_xy_air_mm(xy_absorber_cells, res_bg))
    mesh.AddLine("x", [xmin - air_xy, xmax + air_xy])
    mesh.AddLine("y", [ymin - air_xy, ymax + air_xy])
    mesh.SmoothMeshLines("x", res_bg, ratio_bg)
    mesh.SmoothMeshLines("y", res_bg, ratio_bg)

    # z: copper-layer boundaries, several lines through each dielectric gap, and
    # an air gap above (and below) the outermost copper — fine then graded.
    z_vals = _z_lines(model, extra_lines, keep_lines)
    diel_max = max((zt - zb for _e, zb, zt in model.dielectrics), default=0.2)
    above_default, below_default = default_z_air_mm(diel_max)
    above = z_air_above_mm if z_air_above_mm is not None else above_default
    below = z_air_below_mm if z_air_below_mm is not None else below_default
    mesh.AddLine("z", sorted(z_vals))
    mesh.SmoothMeshLines("z", resolution_mm, ratio_fine)
    z_lo, z_hi = add_outer_lines(mesh, model, outer_floor, axes="z")["z"]
    mesh.AddLine("z", [z_hi + above, z_lo - below])
    mesh.SmoothMeshLines("z", res_bg, ratio_bg)
    relanded = _reland_drawn_edges(mesh, model, extra_lines, keep_lines)

    nx, ny, nz = (len(mesh.GetLines(ax)) for ax in ("x", "y", "z"))
    estimated_cells = nx * ny * nz
    budget_exceeded = estimated_cells > max_cells
    summary = {
        "resolution_mm": round(resolution_mm, 4),
        "res_bg_mm": round(res_bg, 4),
        "merge_tol_mm": round(merge_tol, 6),
        "merged_lines": merged_lines,
        # SR-723: requested-vs-surviving keep lines per in-plane axis (z is
        # exempt from merging). Surviving < requested always also emits a
        # merge_collapse_warnings entry — the discard must never be silent.
        "keep_lines_requested": keep_requested,
        "keep_lines_surviving": keep_surviving,
        "merge_collapse_warnings": collapse_warnings,
        # SR-3414: metal edges the finished mesh has no line on (count, worst
        # distance, the list). Non-empty means the solved copper is not the
        # drawn copper there.
        "edges_off_line": edges_off_line_report(
            {ax: mesh.GetLines(ax) for ax in ("x", "y")}, axis_edges,
            displaced),
        # SR-3414 rule 4: where the floor pass gave a chain of lines back to the
        # pre-SR-3414 merge (a run of edges there collapsed to its mean).
        "floor_legacy_fallback": legacy_fallback_summary(fallback, axis_edges),
        # SR-3348: lines the smoother left a last bit off a drawn edge, put back
        "relanded_lines": relanded,
        "lines": {"x": nx, "y": ny, "z": nz},
        "estimated_cells": estimated_cells,
        "budget_exceeded": budget_exceeded,
        "extent_mm": {
            "x": [xmin - air_xy, xmax + air_xy],
            "y": [ymin - air_xy, ymax + air_xy],
            "z": [round(z_lo - below, 4), round(z_hi + above, 4)],
        },
        # #103: the z air the box was given, and whether it was the default
        "z_air_mm": {"above": round(above, 4), "below": round(below, 4),
                     "default": {"above": z_air_above_mm is None,
                                 "below": z_air_below_mm is None}},
    }
    if xy_absorber_cells:            # #185: what x/y was asked and given
        summary["xy_air_mm"] = {"asked": round(air_margin_mm, 4),
                                "given": round(air_xy, 4),
                                "widened": air_xy > air_margin_mm}
    if edge_displaced_out is not None:
        edge_displaced_out.update(displaced)
    if budget_exceeded:
        if raise_on_budget:
            raise MeshBudgetError(estimated_cells, max_cells, nx, ny, nz)
        summary["warning"] = (
            f"estimated {estimated_cells:,} cells exceeds budget {max_cells:,}"
        )
    return summary
