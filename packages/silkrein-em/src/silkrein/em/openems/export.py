# ruff: noqa: F401  — a façade since SR-1671: the geometry helpers live in export_geometry
"""KiCad ``.kicad_pcb`` → CSXCAD geometry for openEMS FDTD.

Reuses the parsers the analytical tools already lean on — ``pdn._parse_pcb``
(tracks / vias / pads / zones / net table) and ``impedance.parse_stackup``
(per-layer thickness + εr) — and turns them into a CSXCAD
``ContinuousStructure``:

* **Substrate** — one dielectric box per inter-copper gap, εr from the stackup,
  spanning the board's copper extent, at the gap's z-range.
* **Copper** — one PEC material per net; each track segment becomes an extruded
  rectangle (width × length, copper-thickness tall) at its layer's z; each
  copper pour becomes its outline polygon extruded the same way.
* **Vias** — honest per-via geometry from the board's real ``(size …)`` /
  ``(drill …)``: a PEC **barrel** cylinder at the plated-hole outer radius
  (``drill/2`` + plating) spanning the layers the via touches, an **annular
  pad** disk (``size/2``) at each copper layer, and an **anti-pad** — a
  dielectric cylinder that carves the via's clearance hole through any
  *foreign-net* pour it pierces (radius = pad + the zone's clearance), so a
  signal via through a plane is isolated instead of shorted. The 0.15 mm
  default barrel radius survives only for boards that omit both size and drill
  (warned). Residual dishonesty (documented, not silent): the anti-pad uses the
  zone's own ``(connect_pads (clearance …))`` — net-class / via-local clearance
  overrides aren't in the parse — and same-net pours connect solidly (thermal
  reliefs are not modeled).
* **Graphic copper** (issue SR-651) — ``fp_poly`` / ``fp_line`` / ``gr_poly`` /
  ``gr_line`` on a copper layer, drawn as netless metal. This is how a library
  antenna footprint ships its radiator, and a model built from tracks/pads/pours
  alone silently contains no antenna at all. Netless by design: an IFA runs
  continuously from feed pad to shorting pad, so inferring a net from pad
  overlap would model it as a feed-to-ground short.
* **Copper-pour keepouts** (issue SR-662, opt-in ``honor_copper_keepouts``) — a
  rule area barring ``copperpour`` carves the pour it bars, via a dielectric box
  at ``_PRIO_KEEPOUT``. Off by default (every validated fixture stays
  byte-identical) but **mandatory for any antenna**: pours are drawn as their
  outline extruded solid, so without it the ground clearance that makes the
  antenna radiate is filled with plane. The default path warns when it skips
  one.

**Pours are exported from their FILL when the board carries one** (issue
SR-712, ``pour_geometry="auto"``). ``_Zone.fills`` is what KiCad's filler
produced — the copper that is actually there, with its clearance carve-outs,
keepout voids, anti-pads, thermal reliefs and islands — and every one of the
reconstructions above (the keepout carve, the track-carve clearance ladder,
the via anti-pads, the un-modeled reliefs) was an approximation of it. In
fill mode those reconstructions are **not drawn**; their edges are still
handed to the mesher as forced lines, which is the whole trick:

* **Geometry is exact and free.** A 12 695-vertex fill is one
  ``AddLinPoly``; CSXCAD rasterizes it onto whatever grid exists.
* **The forced-line set does not grow.** The thirds-rule mesher forces ~3
  lines per vertex per axis, so "a line per fill vertex" is tens of
  thousands of lines per axis on solar_charger — measured impossible, and
  decimation cannot get there either (``design/openems_712_decimation_2026-08-01.md``).
  The lines that matter are the clearance structures around the copper
  under test, and those are exactly the track/pad/via ± clearance edges
  the outline path already computed. The pour's *outline* vertices stay
  forced too (a handful, every one a real feature); the fill's own arcs,
  relief spokes and island edges rasterize on the grid they fall in.
* **The risk this trades is rasterization shorting or severing something
  sub-cell** — a relief spoke that vanishes, a gap that closes. That is what
  the pre-solve PEC-connectivity gate (``openems/diagnose.py``) exists to
  catch, and it grades the exact rasterization the solve would use.

A fill is only as good as the last refill and the format has no dirty
marker, so ``pdn.detect_stale_fills`` runs first: a fill containing
foreign-net copper is stale, the board drops to the outline path, and the
warning says so. Boards with no ``filled_polygon`` at all take the outline
path unchanged — which on every validated study fixture is the same polygon
anyway (``filled_polygon`` byte-identical to the outline on all 11
``examples/phase_7c_openems`` boards), so their meshes and S-parameters do
not move. ``pour_geometry="outline"`` forces the old path for A/B work;
``"fill"`` refuses a board that has none. ``summary["pour_geometry"]`` says
what happened.

The z-stack is built from the stackup bottom-up (B.Cu at z=0). Returns an
:class:`ExportedModel` carrying the CSX plus the geometry metadata (layer
z-ranges, net→material map, board bbox, dielectric gaps) the ports/mesh stage
needs. Geometry only — excitation, ports, mesh, and boundaries come next.
"""
from __future__ import annotations

import fnmatch
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

from silkrein.analysis.analysis.impedance import parse_stackup
from silkrein.analysis.analysis.pdn import (
    _parse_pcb,
    detect_stale_fills,
    zone_copper_polygons,
)

from .clearance_cuts import draw_cuts
from .debye import (
    DIELECTRIC_MODELS,
    attach_debye_material,
    debye_params_from_dk_df,
    djordjevic_sarkar_params,
    resolve_df_band,
)
from .export_geometry import (  # the pure helpers moved out in SR-1671; re-exported
    _DEFAULT_ANTIPAD_CLEARANCE_MM,
    _DEFAULT_VIA_RADIUS_MM,
    _EPS0,
    _FALLBACK_COPPER_MM,
    _FALLBACK_DIELECTRIC_MM,
    _FALLBACK_EPS_R,
    _POUR_GEOMETRY_MODES,
    _VIA_PLATING_MM,
    _build_z_stack,
    _clip_pcb_to_region,
    _clip_segment_to_rect,
    _copper_sheet_planes,
    _crop_stitch_points,
    _dist_point_seg,
    _net_class_clearances,
    _netclass_clearance_mm,
    _point_in_polygon,
    _resolve_loss_tangent,
    _resolve_pour_geometry,
    _sanitize,
    _stale_fills_cached,
    _trace_corners,
    _via_antipads,
    _via_barrel_radius_mm,
    _via_radius_mm,
)
from .export_stages import (  # the stages (SR-1671); the constants are re-exported
    _CARVE_END_CAP_EXTENSION,
    _PRIO_ANTIPAD,
    _PRIO_KEEPOUT,
    _PRIO_METAL,
    _PRIO_SUBSTRATE,
    _PRIO_VIA,
    _UNIT_M,
    _add_substrate,
    _carve_keepouts,
    _CsxBuilder,
    _draw_crop_stitching,
    _draw_graphics,
    _draw_pads,
    _draw_pours,
    _draw_tracks,
    _draw_vias,
    _export_inputs,
    _export_summary,
    _export_warnings,
    _resolve_loss,
)
from .mask_coat import add_board_coats, draw_coats
from .omitted_copper import census as omitted_census
from .tht_pads import draw_tht_pads, plan_tht_pads

#: How the export draws copper (SR-1613 / SR-1822) — recorded in
#: ``summary["loss_model"]["copper_geometry"]`` and named in the gate caveat.
SHEET_GEOMETRY = "2-D sheets (thickness is the material parameter)"
SLAB_GEOMETRY = "3-D slabs (one z cell per copper layer)"


@dataclass
class ExportedModel:
    """Result of :func:`export_to_csxcad`."""
    csx: Any                                   # CSXCAD.ContinuousStructure
    unit_m: float                              # grid unit in metres
    layer_z_mm: dict[str, tuple[float, float]] # copper layer → (z_bottom, z_top)
    dielectrics: list[tuple[float, float, float]]  # (eps_r, z_bottom, z_top)
    net_metals: dict[str, str]                 # net name → CSXCAD material name
    board_bbox_mm: tuple[float, float, float, float]  # xmin, ymin, xmax, ymax
    total_height_mm: float
    # Metal-edge coordinates (mm) for the general mesher's thirds-rule lines:
    # every x / y where copper has an edge (trace sides + ends, pour vertices,
    # via barrel extents). Deduped + sorted.
    metal_edges_x: list[float] = field(default_factory=list)
    metal_edges_y: list[float] = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    # SR-1613: lossy copper's sheet plane per layer (z mm) — ports land on these;
    # empty for PEC copper, which is drawn as its 3-D slab.
    copper_sheet_z_mm: dict[str, float] = field(default_factory=dict)
    # SR-3305: the z mesh lines the solder-mask coat needs (one per coated side).
    mask_z_mm: list[float] = field(default_factory=list)
    # Bodies around the board (:mod:`.bodies`): what the air box must clear and
    # the lines the mesher adds for them. Empty = the board in free space.
    body_extent_mm: dict = field(default_factory=dict)
    body_lines_mm: dict = field(default_factory=dict)
    body_metal_faces_mm: dict = field(default_factory=dict)
    #: ``(x, y, radius)`` of every via barrel drawn, for the mesher's check that
    #: a line crosses each (:func:`~.mesh.pin_vias`).
    via_barrels_mm: list = field(default_factory=list)
    #: The board's own vias, no pads: ``(x, y, barrel radius, pad radius)``.
    vias_mm: list = field(default_factory=list)
    #: Where a through-hole pad's barrel stands (#659): no port can stand there too
    #: (:func:`.tht_pads.port_in_pad`).
    tht_sites: list = field(default_factory=list)


def export_to_csxcad(
    pcb_path: Path | str,
    *,
    margin_mm: float = 0.0,
    region_mm: Optional[tuple] = None,
    draw_pads: bool = False,
    stitch_crop_nets: Optional[list] = None,
    stitch_pitch_mm: float = 2.5,
    copper_conductivity_s_per_m: Optional[float] = None,
    loss_tangent: float | str | None = None,
    f_eval_hz: float = 5e9,
    dielectric_model: str = "constant_kappa",
    df_band_hz: tuple | None = None,
    n_poles: int = 8,
    honor_copper_keepouts: bool = False,
    pour_geometry: str = "auto",
    solder_mask: str | None = "stackup",
) -> ExportedModel:
    """Build a CSXCAD ``ContinuousStructure`` from a routed ``.kicad_pcb``.

    ``pour_geometry`` (issue SR-712) — ``"auto"`` (default) draws every pour
    from its ``filled_polygon`` islands when the board carries fills and
    :func:`pdn.detect_stale_fills` finds none stale, else from its outline;
    ``"fill"`` insists (``ValueError`` on a board with no fills);
    ``"outline"`` forces the reconstruction path. In fill mode the track /
    pad clearance carves, via anti-pads and keepout boxes are NOT drawn (the
    fill already has those voids) — their edges are still forced mesh lines,
    so the mesh is the one the outline path would have built. See the module
    docstring for why that is the policy, and ``summary["pour_geometry"]``
    for what this export actually did.

    ``solder_mask`` (SR-3305) — ``"stackup"`` (default) draws the solder mask the
    board's stackup DECLARES (a thickness and an ``epsilon_r`` on ``F.Mask`` /
    ``B.Mask``, SR-3120) over each outer layer, as the effective-medium coat of
    :mod:`.mask_coat`, with the board's mask openings carved; a board that
    declares none is bare copper, as before. ``None`` leaves a declared mask
    out (the bare-copper control of an A/B). ``summary["solder_mask"]`` says
    what was drawn.

    ``margin_mm`` optionally pads the substrate bbox outward (fringe headroom);
    the air box + absorbing boundaries are added later at the port/mesh stage.
    Raises ``RuntimeError`` if the CSXCAD bindings aren't importable (check
    :meth:`OpenEMSBackend.available` first).

    ``draw_pads=True`` draws SMD component pads as copper rectangles (issue
    SR-91 B1): a pad-anchored port needs the pad's copper to launch into — a
    trace that reaches the pad centre through a short 45° jog contacts a
    pad-centred port sheet only at a staircased corner (measured: total
    reflection at the driven port). **Opt-in** so every validated fixture's
    geometry stays byte-identical; ``simulate_net(anchor="pads"|"both")``
    enables it automatically. v1 bounds: rectangle approximation for every SMD pad
    shape, axis-aligned only; pads inside a same-layer foreign pour get the same
    anti-copper clearance carve as tracks. A plated through-hole pad is drawn with its
    land on every layer and its barrel (#659, :mod:`.tht_pads`).

    Copper that is left out — pads at non-90° angles, an SMD pad whose
    number its part uses again, copper with no net, Bezier curves, text — is
    named in ``warnings`` by kind and listed in ``summary["omitted_copper"]`` (#636,
    :mod:`.omitted_copper`).

    ``region_mm`` = ``(xmin, ymin, xmax, ymax)`` optionally **crops** the board
    to a rectangular region before drawing (issue SR-91 — real boards routinely
    blow the cell budget whole): tracks are clipped, pour outlines are clipped,
    vias are kept by centre; the substrate/bbox becomes the region rect
    (± ``margin_mm``). Copper cut by the crop terminates open at the region
    edge (see :func:`_clip_pcb_to_region` for the boundary-condition honesty
    note); a census of kept/clipped/dropped geometry lands in ``warnings``.

    ``stitch_crop_nets`` (issue SR-288, needs ``region_mm``): draw model-only
    stitch vias along the crop perimeter connecting adjacent-layer pours of
    the named nets (usually ``["GND"]``) — the crop otherwise severs the
    return-path stitching that lives outside the region, and a routed net's
    S21 measures as a series capacitor (see :func:`_crop_stitch_points` for
    the measured case and the SR-269 electric-wall rationale).
    ``stitch_pitch_mm`` defaults to 2.5 mm ≈ λg/10 at 5 GHz on FR4. Opt-in:
    the open-edge convention stays the default (it is what makes the
    crop-cavity closed form exist).

    **Loss parameters (Phase 7c D1 — opt-in; both default to lossless):**

    ``copper_conductivity_s_per_m`` — finite copper conductivity (S/m; IACS
    copper is 5.8e7). When set, copper uses ``AddConductingSheet`` with the
    stackup's per-layer thickness; ``None`` → PEC (``AddMetal``). Lossy copper
    is drawn as **2-D sheets** at each layer's dielectric-facing plane
    (``_copper_sheet_planes``) — the sheet extension is a surface-impedance
    model and grades any 3-D primitive as PEC (SR-1613) — and vias stay 3-D PEC
    by policy (``_CsxBuilder.via_prop_for``); ``summary["loss_model"]`` says
    both, and ``simulate_ports`` corrects it from the engine log.
    ``loss_tangent`` — dielectric tan(δ). ``dielectric_model`` selects how it
    becomes a material:

    * ``"constant_kappa"`` (default) — substrate ``kappa = 2π·f_eval·ε₀·εr·tanδ``
      held constant (exact tan δ at ``f_eval_hz``, rolling as 1/f elsewhere —
      under-predicts loss at the top of the band).
    * ``"debye"`` — a native single-pole openEMS ``CSPropDebyeMaterial`` fit so
      ε_r(f) is dispersive and tan δ matches ``loss_tangent`` at ``f_eval_hz``
      across the band. See :mod:`kicad_mcp.openems.debye` for the derivation and
      the single-pole accuracy caveat: one pole rolls tan δ off on *both* sides
      of ``f_eval_hz``, so a flat-tan δ laminate wants ``"djordjevic"``.
    * ``"djordjevic"`` (issue SR-593) — the multi-pole Djordjević–Sarkar wideband
      Debye fit (:func:`~kicad_mcp.openems.debye.djordjevic_sarkar_params`):
      ``n_poles`` (default 8) equal-strength relaxations log-spaced across
      ``df_band_hz`` hold tan δ approximately **flat** ≈ ``loss_tangent`` over
      the band, which is how an FR4-class laminate is specified. ``df_band_hz``
      is a ``(f_low, f_high)`` pair; ``None`` (default) takes the decade
      geometrically centred on ``f_eval_hz``, so (Dk, tan δ) are still matched
      exactly at ``f_eval_hz`` — only the off-centre behaviour changes.
      ``n_poles`` has a measured floor (issue SR-1110): too few poles for the
      band is *refused*, not silently fitted, because convergence is
      non-monotonic (``n_poles=2`` over-predicts tan δ by 1.7×, worse than one
      pole and in the opposite direction). Floor 5 / optimum 6-8 for a
      1-decade band; see
      :func:`~kicad_mcp.openems.debye.min_poles_for_band`.
    """
    try:
        from CSXCAD import ContinuousStructure
    except Exception as exc:   # pragma: no cover - exercised only without bindings
        raise RuntimeError(
            "CSXCAD not importable — see OpenEMSBackend.available() / "
            "design/phase_7c_openems_scope.md for the install recipe"
        ) from exc
    import numpy as np

    warnings: list[str] = []
    inputs = _export_inputs(pcb_path, region_mm=region_mm, margin_mm=margin_mm,
                            pour_geometry=pour_geometry, warnings=warnings,
                            draw_pads=draw_pads)
    pcb, layer_z = inputs.pcb, inputs.layer_z
    loss = _resolve_loss(
        copper_conductivity_s_per_m=copper_conductivity_s_per_m, loss_tangent=loss_tangent,
        stackup=inputs.stackup, dielectric_model=dielectric_model, f_eval_hz=f_eval_hz,
        df_band_hz=df_band_hz, n_poles=n_poles)

    csx = ContinuousStructure()
    csx.GetGrid().SetDeltaUnit(_UNIT_M)
    # With keepouts honored (issue SR-662) the pour stays at _PRIO_METAL so the
    # keepout carve above it can erase it, and every other piece of real copper
    # is lifted clear of the carve — copper drawn *inside* a keepout is there on
    # purpose (an antenna radiator and its feed live in the ground clearance
    # that makes them radiate at all).
    b = _CsxBuilder(
        csx=csx, np=np, layer_z=layer_z, net_names=pcb["net_names"], zones=pcb["zones"],
        fill_mode=inputs.fill_mode, region_mm=region_mm,
        metal_prio=_PRIO_VIA if honor_copper_keepouts else _PRIO_METAL,
        lossy_copper=loss.lossy_copper, copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        layer_t_mm=loss.layer_t_mm, net_fallback_clearance_mm=inputs.net_fallback_clearance_mm,
        sheet_z=_copper_sheet_planes(layer_z) if loss.lossy_copper else {})

    n_sub = _add_substrate(b, inputs.dielectrics, loss, inputs.bbox,
                           f_eval_hz=f_eval_hz, n_poles=n_poles)
    if solder_mask not in ("stackup", None):
        msg = f"solder_mask must be 'stackup' or None, got {solder_mask!r}"
        raise ValueError(msg)
    b.coats, mask_summary, mask_z = add_board_coats(
        csx, np, inputs.masks if solder_mask else {}, layer_z, b.sheet_z,
        inputs.bbox, pcb_path, warnings)
    if inputs.masks and not solder_mask:
        mask_summary["reason"] = "solder_mask=None: the declared mask was left out"
    b.tht = plan_tht_pads(b, pcb, draw_pads)
    n_traces, n_track_carves, n_track_carve_default = _draw_tracks(b, pcb["tracks"])
    n_pads_drawn, n_pad_carves = _draw_pads(b, pcb, draw_pads)
    n_pours, n_fill_islands, n_fill_vertices, pour_census_zones = _draw_pours(b)
    keepouts = [k for k in pcb.get("keepouts", []) if k.blocks_copperpour]
    n_keepout_carves, keepout_census = _carve_keepouts(b, keepouts, honor_copper_keepouts, warnings)
    n_graphics, graphic_census = _draw_graphics(b, pcb.get("graphic_polys", []), warnings)
    via = _draw_vias(b, pcb, inputs.fallback_clearance_mm)
    n_stitch_vias, stitch_census = (
        _draw_crop_stitching(b, pcb, stitch_crop_nets, stitch_pitch_mm, warnings)
        if stitch_crop_nets and region_mm is not None else (0, {}))
    draw_cuts(b)
    tht = draw_tht_pads(b)                                  # #659: last, see there
    draw_coats(b.coats, mask_summary)                       # #717: no metal among them

    _export_warnings(
        warnings, n_track_carves=n_track_carves, n_track_carve_default=n_track_carve_default,
        fallback_clearance_mm=inputs.fallback_clearance_mm,
        fallback_clearance_src=inputs.fallback_clearance_src,
        n_default_radius=via["default_radius"], n_vias=via["vias"],
        n_default_clearance=via["default_clearance"], n_antipads=via["antipads"])
    summary = _export_summary(
        net_metals=b.net_metals, n_sub=n_sub, n_traces=n_traces, n_track_carves=n_track_carves,
        n_pads_drawn=n_pads_drawn, n_pad_carves=n_pad_carves, n_pours=n_pours,
        n_pads_covered=b.n_pads_covered, n_via_pads_covered=b.n_via_pads_covered,
        pour_census=inputs.pour_census, n_fill_islands=n_fill_islands,
        n_fill_vertices=n_fill_vertices, pour_census_zones=pour_census_zones,
        n_carve_hints=b.n_carve_hints, n_graphics=n_graphics, graphic_census=graphic_census,
        n_keepout_carves=n_keepout_carves, keepout_census=keepout_census, n_vias=via["vias"],
        n_stitch_vias=n_stitch_vias, stitch_census=stitch_census, stitch_crop_nets=stitch_crop_nets,
        region_mm=region_mm, stitch_pitch_mm=stitch_pitch_mm, via_radii=via["via_radii"],
        barrel_radii=via["barrel_radii"], n_via_pads=via["via_pads"], n_antipads=via["antipads"],
        layer_z=layer_z, lossy_copper=loss.lossy_copper, use_debye=loss.use_debye,
        use_djordjevic=loss.use_djordjevic, lossy_diel=loss.lossy_diel,
        dielectric_model=dielectric_model, copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        loss_tangent=loss.loss_tangent, declared_tan_d=loss.declared_tan_d, f_eval_hz=f_eval_hz,
        df_band=loss.df_band, n_poles=n_poles, bbox_mm=inputs.bbox, bbox_source=inputs.bbox_source)
    if loss.lossy_copper:          # SR-1613: say HOW the lossy copper was drawn
        summary["loss_model"].update(
            copper_geometry=SHEET_GEOMETRY,
            copper_sheet_z_mm=dict(b.sheet_z),
            vias="PEC (3-D barrels/pads/stitches; policy)")
    else:                          # SR-1822: …and say it for PEC copper too
        summary["loss_model"]["copper_geometry"] = SLAB_GEOMETRY
    summary["stackup_source"] = inputs.stackup_source      # SR-2554
    summary["solder_mask"] = mask_summary                  # SR-3305
    summary["omitted_copper"] = omitted_census(inputs.omitted)      # #636
    summary["tht_pads"] = {**tht, "barrels": len(tht["barrels"])}   # #659
    xmin, ymin, xmax, ymax = inputs.bbox
    return ExportedModel(
        csx=csx,
        unit_m=_UNIT_M,
        layer_z_mm=layer_z,
        dielectrics=inputs.dielectrics,
        net_metals=b.net_metals,
        board_bbox_mm=(xmin, ymin, xmax, ymax),
        total_height_mm=inputs.total_h,
        metal_edges_x=sorted(b.edges_x),
        metal_edges_y=sorted(b.edges_y),
        summary=summary,
        warnings=warnings,
        copper_sheet_z_mm=dict(b.sheet_z),
        mask_z_mm=mask_z,
        via_barrels_mm=via["barrels"] + tht["barrels"],
        vias_mm=via["rows"],
        tht_sites=b.tht.sites,
    )
