"""Issue SR-91 B1 — budget-guarded FDTD extraction of a *real-board* region.

The tractable FDTD unit on a real board is a **region**, not the board:
cropping (:func:`~.export.export_to_csxcad` ``region_mm``) cuts the cell
count (solar_charger at 5 GHz: 621k cells whole → 201k for an 11×7 mm net
region — measured) and with it the solve wall-clock, keeps the cell budget
honest as f_max / board size grow, and isolates a region whose boundary
conditions are known (open crop edges) — which is what makes a known-answer
gate possible at all. This module finds mesh knobs that fit by walking a
coarsening ladder instead of guessing.

Two pieces:

* :func:`region_of_net` — a crop rectangle from a net's routed copper
  (+ margin), the common way to pick a region.
* :func:`plan_region_mesh` — export the region and drive
  :func:`~.mesh.build_general_mesh` through a ``MeshBudgetError``-driven
  ladder (finer→coarser ``lambda_frac``, then coarser background fill),
  returning the first knob set that fits plus the full attempt log. **No
  solver run** — this is the planning half; hand the winning knobs to
  :func:`~.run.simulate_ports` / :func:`~.run.simulate_net` (same
  ``region_mm``) for the FDTD leg.

Solver-config honesty (the measured cheat-sheet, kickoff §1): the ladder
only sizes the *mesh*. MUR stability is config+board coupled — plane-cavity
regions want f_max ≤ 4 GHz, thin-trace microstrip wants the resolution to
stay at or under the trace width (λ/50 at 10 GHz ≈ 0.28 mm on FR4). The
plan reports ``finest_trace_mm`` next to the chosen resolution so the caller
can see when the mesh no longer resolves the copper it kept.
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path
from typing import Optional

from silkroute.analysis.analysis.pdn import _parse_pcb
from silkroute.core.analysis.pdn_parse import pad_rect_of

from .export import _clip_pcb_to_region, export_to_csxcad
from .mesh import MeshBudgetError, build_general_mesh, lambda_resolution_mm
from .mesh_edges import edges_off_line_warning

DEFAULT_LAMBDA_LADDER = (50, 40, 33, 25, 20)
DEFAULT_BG_MULT_LADDER = (5.0, 8.0, 12.0)

#: CFL-floor rungs, as a fraction of the chosen resolution (SR-794). ``None``
#: means "impose no floor" and is always tried first.
#:
#: This exists because the λ ladder above can be completely inert. With
#: ``resolve_traces=True`` the resolution is clamped to the finest trace in the
#: region, so every λ rung computes the SAME resolution and every rung
#: estimates the same cell count — measured on solar_charger's PGOOD region:
#: all 15 (λ, bg) rungs land within 10 % of each other (22 968 036 →
#: 20 738 368) against a 12 M budget, and the plan simply fails. The floor is
#: the lever that actually moves the count, because it is what decides how many
#: of the forced edge lines survive as distinct grid lines:
#:
#:     min_gap    cells (solar PGOOD, resolve_traces + draw_pads)
#:     none       22 968 036   (no rung fits)
#:     res/6      3 462 102
#:     res/4      1 822 176
#:     res/2        632 772
#:
#: It is also the *principled* lever: the floor is the CFL/timestep bound
#: documented on :func:`~.mesh.build_general_mesh`, trading local edge fidelity
#: for a timestep bounded by the z-stack rather than by an accidental sliver.
#: Coarsening λ instead would trade the thing ``resolve_traces`` exists to
#: protect — a mesh coarser than the trace staircases thin copper into
#: disconnected islands.
DEFAULT_MIN_GAP_FRAC_LADDER = (None, 1.0 / 6.0, 1.0 / 4.0, 1.0 / 2.0)


def region_of_net(
    pcb_path: Path | str,
    signal_net: str,
    *,
    margin_mm: float = 2.0,
) -> tuple[float, float, float, float]:
    """Crop rectangle ``(xmin, ymin, xmax, ymax)`` around a net's routed
    copper (tracks + vias) plus ``margin_mm`` of context on every side.

    The margin keeps the launch environment (reference pour, neighbouring
    return vias) inside the crop — a zero-margin crop puts the region's open
    edge right at the trace, which distorts the local field. Raises
    ``ValueError`` for an unknown or unrouted net.
    """
    pcb = _parse_pcb(pcb_path)
    name_to_id = {n: i for i, n in pcb["net_names"].items()}
    sig_id = name_to_id.get(signal_net)
    if sig_id is None:
        raise ValueError(f"net {signal_net!r} not found in board")
    xs: list[float] = []
    ys: list[float] = []
    for t in pcb["tracks"]:
        if t.net_id == sig_id:
            xs += [t.start[0], t.end[0]]
            ys += [t.start[1], t.end[1]]
    for v in pcb["vias"]:
        if v.net_id == sig_id:
            xs.append(v.at[0])
            ys.append(v.at[1])
    if not xs:
        raise ValueError(f"net {signal_net!r} has no routed copper")
    return (min(xs) - margin_mm, min(ys) - margin_mm,
            max(xs) + margin_mm, max(ys) + margin_mm)


def _regrid_lines(lines: list[float], step: float) -> list[float]:
    """Consolidate a union of lattice bands into clean uniform runs.

    Overlapping per-segment bands (adjacent trace segments at offset
    positions) union into an irregular comb with arbitrarily small internal
    gaps — measured on the solar corridor as 49/51 keep lines chain-merged
    *by their own dedupe* the moment a coarser tolerance was applied. Group
    lines whose gaps are ≤ ``step`` and re-emit each group as a uniform
    lattice with pitch ``span/ceil(span/step)`` ∈ (``step/2``, ``step``]
    (group endpoints preserved); a group narrower than ``step/2`` becomes
    its midpoint. The result has no gap below ``step/2`` by construction.
    """
    if not lines:
        return []
    vals = sorted(lines)
    out: list[float] = []
    start = 0
    for i in range(1, len(vals) + 1):
        if i == len(vals) or vals[i] - vals[i - 1] > step:
            lo, hi = vals[start], vals[i - 1]
            span = hi - lo
            if span < step / 2.0:
                out.append((lo + hi) / 2.0)
            else:
                n = max(1, int(math.ceil(span / step)))
                out += [lo + k * span / n for k in range(n + 1)]
            start = i
    return sorted(set(round(v, 4) for v in out))


def _corridor_refine_lines(
    tracks,
    res_mm: float,
    *,
    cells_across: int = 3,
    halo_mm: Optional[float] = None,
    pads=(),
) -> dict:
    """A ``width/cells_across`` mesh lattice along a net's whole routed
    corridor (``{"x": […], "y": […]}``) — issue SR-288 suspect 1.

    The measured residue behind this: at exactly one cell across a 0.2 mm
    carved-coplanar strip, the launch mis-models Z0/propagation (S11 −2 dB,
    S21 peak −6.5 dB — energy flows but the through-line never converges).
    Refining the whole region to width/3 costs ~6× the cells (22M vs 3M,
    measured); this lattice is *local to the corridor*: transverse lines
    across each thin segment's strip (axis-aligned segments get them on the
    transverse axis only — the along-track pitch is already held at
    ``res_mm`` by the fine smoothing pass), a 2-D lattice over diagonal
    segments (their staircase needs both axes).

    ``halo_mm`` extends the lattice past the copper edges (default: one trace
    width) so the *carved coplanar gap* — where the coplanar return fields
    concentrate, solar_charger's is 0.16 mm vs the 0.2 mm trace — is resolved
    at the same pitch, not just the strip itself. Segments already ≥
    ``cells_across`` cells wide at ``res_mm`` are skipped. Per-segment bands
    are consolidated by :func:`_regrid_lines` so the union carries no gap
    below half the lattice step (overlapping offset bands otherwise
    interleave into near-slivers that a downstream merge chain-collapses —
    measured).

    ``pads`` (the corridor net's SMD pads, issue SR-288 iteration 4) get a
    2-D lattice over pad + halo at the same step: the pad launch ring —
    pad copper, carve gap, surrounding pour — otherwise sits in ~res-sized
    cells and the rasterized pour bridges the sub-cell clearance gap onto
    the pad (measured: PEC bridge edges at both launch pads, trace
    galvanically shorted to the grounded coplanar pour).
    """
    lines: dict[str, list[float]] = {"x": [], "y": []}
    min_step: Optional[float] = None
    for t in tracks:
        w = t.width_mm
        if w <= 0 or w >= cells_across * res_mm:
            continue
        step = w / cells_across
        min_step = step if min_step is None else min(min_step, step)
        halo = halo_mm if halo_mm is not None else w
        hw = w / 2.0
        dx = abs(t.end[0] - t.start[0])
        dy = abs(t.end[1] - t.start[1])
        diagonal = dx > 1e-6 and dy > 1e-6
        if diagonal or dy > 1e-6:            # spans y: lattice across x
            x0, x1 = sorted((t.start[0], t.end[0]))
            lo, hi = x0 - hw - halo, x1 + hw + halo
            n = int(math.ceil((hi - lo) / step))
            lines["x"] += [lo + i * step for i in range(n + 1)]
        if diagonal or dx > 1e-6:            # spans x: lattice across y
            y0, y1 = sorted((t.start[1], t.end[1]))
            lo, hi = y0 - hw - halo, y1 + hw + halo
            n = int(math.ceil((hi - lo) / step))
            lines["y"] += [lo + i * step for i in range(n + 1)]
    pad_min_step: float | None = None
    for pad in pads:
        w, h = pad.size_mm
        if w <= 0 or h <= 0:
            continue
        step = min_step if min_step else min(w, h) / cells_across
        # the lattice spans the pad as it lies on the board: exchanged at a
        # quarter turn, the turned rectangle's bounding box at any other angle
        # (SR-3460 — that one was taken as unrotated)
        rect = pad_rect_of(pad)       # its copper: centre and size together (#310)
        hx, hy = rect.aabb_half()
        pad_min_step = step if pad_min_step is None else min(pad_min_step,
                                                             step)
        # same default halo as the track bands: one trace width (covers the
        # carve gap — solar's is 0.16 mm)
        halo = halo_mm if halo_mm is not None else step * cells_across
        cx, cy = rect.cx, rect.cy
        for ax, c, half in (("x", cx, hx), ("y", cy, hy)):
            lo, hi = c - half - halo, c + half + halo
            n = int(math.ceil((hi - lo) / step))
            lines[ax] += [lo + i * step for i in range(n + 1)]
    # SR-585: when every track was skipped (already ≥ cells_across cells at
    # res) min_step is None, but the PAD lattices still exist — and two pads
    # with different sizes lay grids at different pitches from different
    # origins. Un-regridded, those interleave into near-coincident lines
    # (measured 0.0025 mm on the SR-378 coupon) and SR-723's guard rejects the
    # plan: the shipped cap was dead on arrival on its own validation
    # coupon. Regrid against the finest lattice actually laid.
    regrid_step = min_step if min_step is not None else pad_min_step
    for ax in ("x", "y"):
        lines[ax] = (_regrid_lines(lines[ax], regrid_step)
                     if regrid_step else
                     sorted(set(round(v, 4) for v in lines[ax])))
    return lines


def _corridor_edge_straddles(corridor_tracks, edge_res_mm: float,
                             keep_lines: dict, *, res_mm: float) -> dict:
    """Thirds-rule straddles at ``edge_res_mm`` on every corridor copper edge
    (issue SR-585) — the measured mechanism behind ``min_core_cells``.

    The global-res form of the cap converged the SR-378 coupon by SIDE EFFECT:
    lowering ``res`` tightens :func:`mesh.add_edge`'s thirds straddles on the
    trace edges, and THAT is the whole effect — measured 2026-08-24 on
    eps_th018 (default 4.004): core-z ×2 −0.5 %, uniform transverse bands −3 %,
    x-refinement 0 %, pad launch bands −3 %, while straddles at
    ``core_gap/2`` on the trace's two edges alone read **3.374** — July's
    full mcc=2 answer to the fourth digit, at default cell count. The edge
    field singularity is what εeff convergence needs, not bulk mesh.

    Emits 5 keep lines per edge (the edge, ±⅓ and ±⅔ of ``edge_res_mm`` —
    both orientations, since a strip edge needs the straddle on both sides),
    and REMOVES pre-existing keep lines inside each straddle's span first:
    interleaved keep families at different pitches are mutually destructive
    in the mesher's merge (measured: a 0.097 mm band unioned with the
    0.1296 mm corridor lattice kept 6 of 46 requested lines).

    Diagonal segments are skipped and counted — their edges are not
    axis-aligned planes; the diagonal 2-D lattice remains their treatment.

    Raises ``ValueError`` when ``edge_res_mm/3`` sits at or below the
    sliver-merge tolerance (``res_mm/20``) — the straddles would be merged
    away, not honoured (the SR-723 contract).
    """
    third = edge_res_mm / 3.0
    if third <= res_mm / 20.0:
        msg = (
            f"min_core_cells asks for edge straddles pitched {third:.4g} mm, "
            f"at or below the sliver-merge tolerance (resolution/20 = "
            f"{res_mm / 20.0:.4g} mm) — they would be silently merged away, "
            f"not honoured. Lower resolution_mm (or min_core_cells) "
            f"so the mesh can carry the core.")
        raise ValueError(msg)
    offs = (0.0, third, -third, 2.0 * third, -2.0 * third)
    span = 2.0 * third + res_mm / 20.0
    n = 0
    diag = 0
    edges: dict[str, set] = {"x": set(), "y": set()}
    for t in corridor_tracks:
        w = t.width_mm
        if w <= 0:
            continue
        dx = abs(t.end[0] - t.start[0])
        dy = abs(t.end[1] - t.start[1])
        if dx > 1e-6 and dy > 1e-6:
            diag += 1
            continue
        ax, c = ("y", t.start[1]) if dx > 1e-6 else ("x", t.start[0])
        edges[ax] |= {c - w / 2.0, c + w / 2.0}
    for ax, evals in edges.items():
        if not evals:
            continue
        vals = list(keep_lines.get(ax, []))
        for e in sorted(evals):
            vals = [v for v in vals if not (e - span <= v <= e + span)]
            vals += [round(e + o, 6) for o in offs]
            n += len(offs)
        keep_lines[ax] = sorted(set(vals))
    return {"n_lines": n, "n_edges": sum(len(v) for v in edges.values()),
            "n_diagonal_skipped": diag}


def _reject_unsurvivable_corridor(keep_lines: dict, corridor_tracks,
                                  corridor_cells: int, res: float) -> None:
    """SR-723: refuse a corridor lattice the sliver merge cannot carry.

    The keep channel protects the lattice from NON-keep merging, but the
    mesher still dedupes the keep set against itself at the sliver tolerance
    (``res/20``) so coincident forced sources can't sliver. A lattice pitched
    at or below that tolerance is therefore chain-merged AWAY — measured:
    cc=24 on a 0.2 mm trace requested 147 x-lines and the built grid kept
    fewer cells than the cc=3 baseline, with no warning. A density the merge
    cannot carry is a plan error, not a mesh outcome — reject it before
    anything is built (the SR-583 pattern: bound the knob against the physics
    at plan time).
    """
    sliver_tol = res / 20.0
    for ax in ("x", "y"):
        vals = sorted(keep_lines.get(ax, []))
        pitch = min((b - a for a, b in itertools.pairwise(vals)),
                    default=None)
        if pitch is None or pitch > sliver_tol:
            continue
        thin = [t.width_mm for t in corridor_tracks
                if 0 < t.width_mm < corridor_cells * res]
        hint = ""
        if thin:
            # survival needs the regridded worst-case pitch
            # (step/2 = w/(2·cc)) to clear res/20 ⇒ cc < 10·w/res
            cc_max = max(1, math.ceil(10.0 * min(thin) / res) - 1)
            hint = (f" At resolution {res:g} mm the densest corridor this "
                    f"trace ({min(thin):g} mm) can carry is "
                    f"corridor_cells={cc_max}.")
        msg = (f"corridor_cells={corridor_cells} lays a keep lattice "
               f"pitched {pitch:.4g} mm on axis {ax!r}, at or below the "
               f"mesher's sliver-merge tolerance (resolution/20 = "
               f"{sliver_tol:.4g} mm) — the lattice would be silently "
               f"merged away, not honoured.{hint}")
        raise ValueError(msg)


def _corridor_core_gap_mm(model, corridor_tracks, ref_layer: Optional[str]):
    """Vertical dielectric gap the corridor net's field spans (mm), or ``None``.

    The εeff-relevant "core" (issue SR-302/SR-378 lane A) is the dielectric between
    the *signal* conductor and its *reference* plane — a mesh coarser than this
    gap under-resolves the vertical field and inflates the extracted εeff/delay.
    The right gap to resolve is **this net's own** signal→reference span, not the
    board's globally-thinnest dielectric (which on a multilayer stack may be a
    prepreg the signal never crosses — refining to it blows the cell budget).

    Computes the facing-surface distance between each copper layer the corridor
    net actually routes on (``corridor_tracks[*].layer``) and ``ref_layer``,
    using ``model.layer_z_mm`` (copper layer → ``(z_bottom, z_top)``), and
    returns the **smallest** such gap — the tightest core the field concentrates
    in, the one most prone to under-resolution. Returns ``None`` when there is no
    corridor, no ``ref_layer``, the reference is unknown, or the signal shares
    the reference layer (nothing to span).
    """
    if not corridor_tracks or not ref_layer:
        return None
    layer_z = getattr(model, "layer_z_mm", None) or {}
    ref_z = layer_z.get(ref_layer)
    if ref_z is None:
        return None
    ref_zb, ref_zt = ref_z
    gaps: list[float] = []
    for sig_layer in {t.layer for t in corridor_tracks}:
        if sig_layer == ref_layer:
            continue
        sig_z = layer_z.get(sig_layer)
        if sig_z is None:
            continue
        sig_zb, sig_zt = sig_z
        if sig_zb >= ref_zt:            # signal above reference
            gap = sig_zb - ref_zt
        elif ref_zb >= sig_zt:          # reference above signal
            gap = ref_zb - sig_zt
        else:                           # layers overlap / interleave
            continue
        if gap > 0:
            gaps.append(gap)
    return min(gaps) if gaps else None


def _diagonal_refine_lines(tracks, res_mm: float) -> dict:
    """Fine mesh lines across DIAGONAL thin segments (``{"x": […], "y": […]}``).

    An axis-aligned segment is held by the thirds-rule lines on its long
    edges, but a diagonal segment staircases: at one cell across its width
    the staircase cells touch only at corners — no conduction path — and a
    fully-connected trace measures as a series capacitor (the solar_charger
    finding). Refining the WHOLE region to fix three sub-half-millimetre 45°
    jogs costs ~6× the cells (22M vs 3.5M measured); instead, lay a local
    ``width/2`` lattice over each diagonal segment's bbox so its staircase is
    ≥2 cells wide and edge-connected. Only segments narrower than 2·``res_mm``
    need it — wider ones already span ≥2 cells.
    """
    lines: dict[str, list[float]] = {"x": [], "y": []}
    for t in tracks:
        dx = abs(t.end[0] - t.start[0])
        dy = abs(t.end[1] - t.start[1])
        if t.width_mm <= 0 or t.width_mm >= 2.0 * res_mm:
            continue
        if dx < 1e-6 or dy < 1e-6:
            continue                     # axis-aligned: edge lines suffice
        hw = t.width_mm / 2.0
        step = t.width_mm / 2.0
        x0, x1 = sorted((t.start[0], t.end[0]))
        y0, y1 = sorted((t.start[1], t.end[1]))
        n_x = max(2, int(math.ceil((x1 - x0 + 2 * hw) / step)))
        n_y = max(2, int(math.ceil((y1 - y0 + 2 * hw) / step)))
        lines["x"] += [x0 - hw + i * step for i in range(n_x + 1)]
        lines["y"] += [y0 - hw + i * step for i in range(n_y + 1)]
    lines["x"] = sorted(set(round(v, 4) for v in lines["x"]))
    lines["y"] = sorted(set(round(v, 4) for v in lines["y"]))
    return lines


def plan_region_mesh(
    pcb_path: Path | str,
    region_mm: tuple,
    *,
    f_max_hz: float,
    max_cells: int = 12_000_000,
    lambda_ladder: tuple = DEFAULT_LAMBDA_LADDER,
    bg_mult_ladder: tuple = DEFAULT_BG_MULT_LADDER,
    min_gap_frac_ladder: tuple = DEFAULT_MIN_GAP_FRAC_LADDER,
    air_margin_mm: float = 5.0,
    extra_lines: Optional[dict] = None,
    resolve_traces: bool = False,
    draw_pads: bool = False,
    corridor_net: Optional[str] = None,
    corridor_cells: int = 3,
    corridor_halo_mm: Optional[float] = None,
    min_gap_mm: Optional[float] = None,
    ref_layer: Optional[str] = None,
    min_core_cells: Optional[float] = None,
) -> dict:
    """Find mesh knobs that fit a region under the cell budget.

    Exports ``region_mm`` of the board and walks the coarsening ladder —
    every ``lambda_frac`` in ``lambda_ladder`` (λ/50 first: finest, the
    validated fixture default) crossed with every background-fill multiplier
    in ``bg_mult_ladder`` — building the general mesh with
    ``raise_on_budget=True`` and catching :class:`MeshBudgetError` until a
    combination fits. Region *shrinking* is deliberately NOT a rung: it
    changes the physics being asked about, so that trade stays with the
    caller (pick a smaller ``region_mm``).

    The ladder has a **third dimension**, walked outermost: the CFL floor
    (``min_gap_frac_ladder``, issue SR-794). Every (λ, bg) combination is tried
    with no floor imposed first; only when the whole grid fails does the
    planner start trading local edge fidelity for a floor of
    ``frac × resolution``. It has to, because under ``resolve_traces`` the λ
    ladder is **inert** — the resolution clamps to the finest trace on every
    rung, so all 15 (λ, bg) rungs estimate the same cell count to within 10 %
    (measured on solar_charger's PGOOD region: 22 968 036 → 20 738 368 against
    a 12 M budget). The floor is what actually moves it (res/6 → 3.46 M,
    res/4 → 1.82 M, res/2 → 0.63 M). An escalated floor is reported in
    ``warnings`` and echoed per-rung in ``attempts``; passing ``min_gap_mm``
    explicitly pins the floor to the caller's number and disables the walk.

    Each rung's floor is **capped at the board's thinnest dielectric** — the
    CFL cell the floor exists to bound. Without that cap the ladder becomes a
    budget knob rather than a physics one and re-creates SR-794's own defect from
    the other side: measured at a deliberately absurd 1 000-cell budget, a
    res/2 floor of 0.1884 mm reported a **576-cell** fit for a whole board
    region. With it the ladder runs out of honest rungs and the plan says
    "crop a smaller region", which is the true answer.

    Rungs that compute identical knobs are meshed once and their verdict
    reused (``same_mesh_as_rung`` in the attempt row) — the λ-ladder
    degeneracy above otherwise re-exports and re-meshes the same plan five
    times over.

    ``resolve_traces=True`` caps the resolution at the finest trace width the
    region keeps: a mesh coarser than the trace staircases thin (especially
    diagonal) copper into disconnected islands — measured on solar_charger as
    a fake series-capacitor S21 through a fully-connected 0.2 mm net at the
    λ/50 = 0.57 mm default. This is the general-board face of the cheat
    sheet's "thin-trace microstrip" MUR/mesh rule. Hand the returned
    ``resolution_mm`` to :func:`~.run.simulate_ports` / ``simulate_net``
    (same knob name) so the solver meshes what the plan planned.

    ``corridor_net`` (issue SR-288) lays a :func:`_corridor_refine_lines`
    lattice — ``corridor_cells`` cells across the strip plus a
    ``corridor_halo_mm`` skirt over the carved coplanar gap — along that
    net's routed corridor, *local* refinement where one cell across the
    trace mis-models the launch (the measured SR-91 residue). The corridor
    net's segments are excluded from the coarser ``resolve_traces`` diagonal
    lattice so the two never interleave into near-sliver cells. Raises
    ``ValueError`` when the net is unknown or keeps no copper in the region —
    or when ``corridor_cells`` pitches the lattice at or below the mesher's
    sliver-merge tolerance (``resolution/20``), where the keep set would
    chain-merge against itself and the refinement would be silently thrown
    away (issue SR-723: cc=24 on a 0.2 mm trace produced FEWER cells than the
    un-refined baseline and a nan solve; the error names the densest
    ``corridor_cells`` the trace can carry).

    ``min_gap_mm`` forwards the mesher's CFL floor
    (:func:`~.mesh.build_general_mesh`); a corridor plan defaults it to
    ``resolution/6`` — the measured alternative is a tol-floor 0.01 mm gap
    collapsing dt 5× so the excitation eats the whole timestep budget
    (the first SR-288 run). Pass the returned value to ``simulate_ports`` /
    ``simulate_net`` (same knob) so the solver's mesh matches the plan's.

    ``min_core_cells`` (issue SR-302/SR-378 lane A, re-keyed by SR-585; opt-in,
    default ``None`` = off → byte-identical) lays thirds-rule **edge
    straddles** pitched ``core_gap / min_core_cells`` on the corridor's
    copper edges (:func:`_corridor_edge_straddles`), where ``core_gap`` is
    the corridor net's own signal-to-``ref_layer`` dielectric span
    (:func:`_corridor_core_gap_mm`), and lowers the CFL floor to carry
    them. Global ``resolution_mm`` is untouched — the old global-res form
    converged the coupon only through this straddle side effect while
    blowing real-board budgets 12 → 32 M cells (measured, SR-585).
    The trace-width cap alone misses a core *thinner* than the trace, which
    under-resolves the vertical field and inflates the extracted εeff/delay.
    **Measured (issue SR-378 core-resolved sweep, 2026-07-24):** the excess is
    entirely a mesh artifact and converges at **≥2 cells across the core gap**
    — ``min_core_cells=1`` is *not* enough (a coupon geometrically similar to a
    converged one still read εeff 3.996 vs 3.33 at 1 vs 2 cells/gap). Use
    ``min_core_cells=2`` (3 for margin); ``=1`` only bounds the grossest
    under-resolution. Falls back to the board's
    *thinnest dielectric* only when there is no corridor/``ref_layer`` to key
    off (documented in ``core_gap_basis``) — that global fallback can
    over-refine a multilayer prepreg the signal never spans, so prefer passing
    ``ref_layer`` with a ``corridor_net``. The chosen cap is echoed as
    ``core_gap_cap_mm`` (+ per-rung in ``attempts``).

    Returns ``{ok, region_mm, lambda_frac, resolution_mm, res_bg_mm,
    mesh: <build_general_mesh summary>, mesh_lines, mesh_keep, corridor,
    finest_trace_mm, resolution_covers_traces, attempts: [...],
    export_summary, warnings}``
    with one ``attempts`` row per ladder rung tried (full list — this is a
    diagnosis surface). ``{ok: False, error, attempts}`` when the CSXCAD
    bindings are missing, the region has no copper, or nothing on the ladder
    fits (the honest signal to crop smaller).

    Each rung re-exports the region: CSXCAD grids accumulate mesh lines, so a
    fresh ``ContinuousStructure`` per attempt keeps every rung independent.
    """
    attempts: list[dict] = []
    export_summary: dict = {}
    warnings: list[str] = []

    parsed = _parse_pcb(pcb_path)
    cropped = _clip_pcb_to_region(parsed, region_mm, [])
    widths = [t.width_mm for t in cropped["tracks"] if t.width_mm > 0]
    finest_trace: Optional[float] = min(widths) if widths else None

    corridor_tracks: list = []
    corridor_pads: list = []
    if corridor_net is not None:
        name_to_id = {n: i for i, n in parsed["net_names"].items()}
        cid = name_to_id.get(corridor_net)
        if cid is None:
            raise ValueError(f"corridor net {corridor_net!r} not found in board")
        corridor_tracks = [t for t in cropped["tracks"] if t.net_id == cid]
        if not corridor_tracks:
            raise ValueError(
                f"corridor net {corridor_net!r} keeps no routed copper inside "
                f"region {tuple(region_mm)}")
        rx0, ry0, rx1, ry1 = region_mm
        corridor_pads = [
            p for p in parsed["pads"].values()
            if p.net_id == cid
            and min(rx0, rx1) <= p.world_at[0] <= max(rx0, rx1)
            and min(ry0, ry1) <= p.world_at[1] <= max(ry0, ry1)]

    # The CFL-floor ladder is the OUTERMOST loop: try the whole λ × bg grid
    # with no floor imposed before trading any edge fidelity for one. When the
    # caller named a floor themselves, that is the only rung — their number,
    # not ours.
    floor_ladder = ((None,) if min_gap_mm is not None
                    else tuple(min_gap_frac_ladder))
    # Under `resolve_traces` every λ rung clamps to the same resolution, so the
    # grid degenerates to the same knobs over and over (measured: 15 rungs, 5
    # distinct meshes' worth of work, 3 distinct results). Remember what has
    # actually been built and reuse the verdict instead of re-exporting and
    # re-meshing an identical plan. Every rung still gets an `attempts` row —
    # that list is the diagnosis surface and skipping rows would hide the walk.
    seen: dict[tuple, dict] = {}

    for gap_frac, lam, bg_mult in itertools.product(
            floor_ladder, lambda_ladder, bg_mult_ladder):
        try:
            model = export_to_csxcad(pcb_path, region_mm=region_mm,
                                     draw_pads=draw_pads)
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc), "attempts": attempts}
        export_summary = model.summary
        warnings = list(model.warnings)

        eps_max = max((e for e, _zb, _zt in model.dielectrics), default=4.4)
        res = float(lambda_resolution_mm(f_max_hz, eps_max, n=lam))
        if resolve_traces and finest_trace and res > finest_trace:
            res = finest_trace
        # Thin-core εeff cap (issue SR-302/SR-378 lane A): a mesh coarser than
        # the signal→reference dielectric gap under-resolves the vertical
        # field and INFLATES the extracted εeff/delay (measured: εeff 3.933
        # at res 0.2 over a 0.1 mm core = 0.5 cell/gap, converging to ~3.26
        # once res ≤ core height). The trace-width cap above misses this —
        # a thin trace can sit over an even thinner core. Bound res at
        # core_gap/min_core_cells, keyed off THIS net's own signal→ref span
        # (falling back to the board's thinnest dielectric only when there
        # is no corridor/ref to key off). Opt-in: default None = no cap.
        core_gap_cap = None
        core_gap_basis = None
        core_straddles = None
        if min_core_cells:
            core_gap = _corridor_core_gap_mm(model, corridor_tracks,
                                             ref_layer)
            if core_gap is not None:
                core_gap_basis = "corridor"
            elif model.dielectrics:
                core_gap = min(zt - zb for _e, zb, zt in model.dielectrics)
                core_gap_basis = "thinnest_dielectric"
            if core_gap:
                # SR-585: the cap no longer lowers GLOBAL res (that blew the
                # solar budget 12→32 M and was the wrong mechanism anyway —
                # see _corridor_edge_straddles). It becomes the pitch of
                # edge straddles on the corridor copper, applied below once
                # the corridor keep lattice exists.
                core_gap_cap = core_gap / float(min_core_cells)
        plan_lines: dict = {}
        keep_lines: dict = {}
        merged_extra = dict(extra_lines or {})
        if resolve_traces:
            corridor_ids = {id(t) for t in corridor_tracks}
            plan_lines = _diagonal_refine_lines(
                [t for t in cropped["tracks"]
                 if id(t) not in corridor_ids], res)
        min_gap = min_gap_mm
        if corridor_tracks:
            # the corridor lattice is load-bearing → the mesher's keep
            # channel (protected from cluster-merging); the foreign-net
            # diagonal refinement stays best-effort extra_lines.
            keep_lines = _corridor_refine_lines(
                corridor_tracks, res, cells_across=corridor_cells,
                halo_mm=corridor_halo_mm, pads=corridor_pads)
            _reject_unsurvivable_corridor(
                keep_lines, corridor_tracks, corridor_cells, res)
            if core_gap_cap is not None and core_gap_cap < res:
                core_straddles = _corridor_edge_straddles(
                    corridor_tracks, core_gap_cap, keep_lines, res_mm=res)
            if min_gap is None:
                # the CFL floor (docstring above): strictly below the
                # regridded lattice's worst-case pitch (step/2) so the
                # floor can never chain-merge the lattice itself, and
                # ≈ the z-stack's finest cell so dt stays z-bounded.
                min_gap = 0.9 * (res / corridor_cells) / 2.0
        if gap_frac is not None:
            # This rung's floor (SR-794). `max` so escalating never walks BACK
            # from a corridor's own lattice-derived floor — the ladder only
            # ever coarsens.
            #
            # CAPPED BY PHYSICS, not by the budget. The floor is a CFL bound —
            # its own docstring says "pick ≈ the z-stack's finest cell; finer
            # in-plane gaps buy nothing once z dominates" — so there is no
            # honest reason to push it past that cell. Uncapped, this ladder
            # re-creates the exact defect SR-794 exists to remove: measured on
            # solar's PGOOD region at a deliberately absurd 1 000-cell budget,
            # a res/2 floor of 0.1884 mm reached **576 cells** for a whole
            # board region — fast, plausible, entirely wrong, and reported as
            # a fit. With the cap the ladder runs out of honest rungs instead
            # and the plan says "crop a smaller region", which is the answer.
            floor_cap = min((zt - zb for _e, zb, zt in model.dielectrics),
                            default=None)
            want = gap_frac * res
            if floor_cap is not None:
                want = min(want, floor_cap)
            min_gap = max(min_gap or 0.0, want)
        if core_straddles:
            # The straddles' ±⅓ offsets sit below the corridor-derived CFL
            # floor — MEASURED: at the default floor the coupon stalls at
            # εeff 3.66 (half the straddle eaten); at 0.9·pitch/3 it reads
            # the converged 3.374. The floor exists to bound dt, and the
            # z-stack usually still bounds it; the extra timesteps are the
            # honest price of resolving the core (SR-585).
            edge_floor = 0.9 * core_gap_cap / 3.0
            if min_gap_mm is not None and min_gap_mm > edge_floor:
                warnings.append(
                    f"min_gap_mm={min_gap_mm:g} would merge away the "
                    f"min_core_cells edge straddles (pitch "
                    f"{core_gap_cap / 3.0:g} mm); lowering the floor to "
                    f"{edge_floor:g} mm for this plan")
            min_gap = (edge_floor if min_gap is None
                       else min(min_gap, edge_floor))
        if plan_lines:
            for ax in ("x", "y"):
                merged_extra[ax] = (list(merged_extra.get(ax, []))
                                    + plan_lines.get(ax, []))
        row = {"lambda_frac": lam, "bg_mult": bg_mult,
               "resolution_mm": round(res, 4),
               "min_gap_mm": (round(min_gap, 4)
                              if min_gap is not None else None),
               "core_gap_cap_mm": (round(core_gap_cap, 4)
                                   if core_gap_cap is not None else None)}
        # Identical knobs => identical mesh. Reuse the verdict rather than
        # re-export and re-mesh (see `seen` above); the row still records the
        # rung so the attempt log shows the whole walk.
        knobs = (round(res, 9), float(bg_mult),
                 None if min_gap is None else round(min_gap, 9))
        prior = seen.get(knobs)
        if prior is not None and not prior["fits"]:
            row.update(fits=False, estimated_cells=prior["estimated_cells"],
                       same_mesh_as_rung=prior["index"])
            attempts.append(row)
            continue
        try:
            summary = build_general_mesh(
                model.csx.GetGrid(), model,
                resolution_mm=res,
                res_bg_mm=res * bg_mult,
                air_margin_mm=air_margin_mm,
                extra_lines=merged_extra,
                keep_lines=keep_lines or None,
                min_gap_mm=min_gap,
                max_cells=max_cells,
                raise_on_budget=True,
            )
        except MeshBudgetError as exc:
            row.update(fits=False, estimated_cells=exc.estimated_cells)
            seen[knobs] = {"fits": False, "index": len(attempts),
                           "estimated_cells": exc.estimated_cells}
            attempts.append(row)
            continue
        row.update(fits=True, estimated_cells=summary["estimated_cells"])
        attempts.append(row)
        if gap_frac is not None:
            # An imposed floor is a fidelity trade, not a free win — say so on
            # the plan, not only in the attempt log.
            warnings.append(
                f"CFL floor escalated to {min_gap:g} mm (resolution/"
                f"{1.0 / gap_frac:g}) to fit the {max_cells:,}-cell budget: "
                f"no rung of the λ ladder fits without one. In-plane gaps "
                f"below that floor are merged away — local edge fidelity "
                f"traded for a tractable mesh.")
        warnings += summary.get("merge_collapse_warnings", [])
        off_line = edges_off_line_warning(summary["edges_off_line"])
        if off_line:
            warnings.append(off_line)
        return {
            "ok": True,
            "region_mm": [float(c) for c in region_mm],
            "lambda_frac": lam,
            "resolution_mm": round(res, 4),
            "res_bg_mm": round(res * bg_mult, 4),
            "max_cells": max_cells,
            # refinement lines: hand ``mesh_lines`` to simulate_ports /
            # simulate_net as ``mesh_override`` (best-effort) and
            # ``mesh_keep`` as ``mesh_keep`` (protected — the corridor
            # lattice) so the solver meshes what the plan planned (it
            # re-meshes from scratch).
            "mesh_lines": plan_lines,
            "mesh_keep": keep_lines,
            "min_gap_mm": (round(min_gap, 4)
                           if min_gap is not None else None),
            "corridor": ({
                "net": corridor_net,
                "cells_across": corridor_cells,
                "halo_mm": corridor_halo_mm,
                "n_segments": len(corridor_tracks),
                "n_pads": len(corridor_pads),
            } if corridor_tracks else None),
            "mesh": summary,
            "finest_trace_mm": finest_trace,
            "resolution_covers_traces": (
                finest_trace is None or res <= finest_trace),
            # thin-core εeff cap (issue SR-302/SR-378): what bounded res, if
            # anything — None basis means min_core_cells was off or found
            # no gap to key off (res untouched by the cap).
            "core_gap_cap_mm": (round(core_gap_cap, 4)
                                if core_gap_cap is not None else None),
            "core_gap_basis": core_gap_basis,
            "core_gap_mechanism": ("edge_straddles" if core_straddles
                                   else None),
            "core_edge_straddles": core_straddles,
            "attempts": attempts,
            "export_summary": export_summary,
            "warnings": warnings,
        }

    return {
        "ok": False,
        "error": (
            f"no ladder rung fits {max_cells:,} cells for region "
            f"{tuple(region_mm)} at f_max {f_max_hz / 1e9:.2g} GHz — "
            f"crop a smaller region"),
        "region_mm": [float(c) for c in region_mm],
        "attempts": attempts,
        "export_summary": export_summary,
        "warnings": warnings,
    }
