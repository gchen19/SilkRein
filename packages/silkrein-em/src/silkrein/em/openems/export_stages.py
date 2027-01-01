"""The stages of :func:`~.export.export_to_csxcad` (SR-1671).

Stage 1 parses and settles the inputs (:func:`_export_inputs`, :func:`_resolve_loss`);
stages 2-9 draw into a :class:`_CsxBuilder` — substrate, tracks, pads, pours, keepouts,
graphics, vias, crop-edge stitching — each returning the counts it produced; stages
10-11 turn the counts into the warnings and the summary. Bodies are the original
blocks, verbatim; ``export.py`` keeps the entry point and re-exports the constants.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import pairwise
from typing import Any, Optional

from silkrein.analysis.analysis.pdn import _parse_pcb, zone_copper_polygons
from silkrein.core.analysis.board_stackup import safe_resolve_board_stackup
from silkrein.core.board_outline import board_outline_bbox
from silkrein.core.netclass_patterns import holds_net
from silkrein.core.pad_outline import copper_polygons

from .clearance_cuts import Cut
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
    _build_z_stack,
    _clip_pcb_to_region,
    _covering_copper,
    _crop_stitch_points,
    _disc_inside_polygon,
    _net_class_clearances,
    _netclass_clearance_mm,
    _rect_inside_polygon,
    _resolve_loss_tangent,
    _resolve_pour_geometry,
    _sanitize,
    _SharedEdges,
    _snap_to_edges,
    _trace_corners,
    _via_antipads,
    _via_barrel_radius_mm,
    _via_radius_mm,
    netted_pours,
)
from .health import SLIVER_PREFIX
from .mask_coat import board_masks
from .omitted_copper import scan_and_warn
from .polygon_clip import holds
from .primitive_cover import Prim, disc
from .tht_pads import ThtPlan

# Grid unit: KiCad coordinates are mm.
_UNIT_M = 1e-3
# Priorities: metal wins over substrate; a via's anti-pad carves the plane
# metal around it; the via's own barrel/pad metal wins inside the anti-pad.
_PRIO_SUBSTRATE = 0
_PRIO_METAL = 10
# A copper-pour keepout rule area (issue SR-662) sits between pour metal and the
# anti-pad carves: it erases the pour it bars, but real copper deliberately
# drawn inside it (an antenna radiator, its feed) is lifted above and survives.
_PRIO_KEEPOUT = 15
_PRIO_ANTIPAD = 20
_PRIO_VIA = 30
#: Chord error of a track arc (mm): well under any mesh cell.
ARC_CHORD_ERR_MM = 0.01
# Test-only regression knob (issue SR-301): False reconstructs the SR-288
# iteration-3 model — track carves that STOP at segment endpoints, which
# under-carve every bend wedge and rasterization-short the trace to the
# coplanar pour (166 measured PEC bridge edges). The pre-solve connectivity
# gate's positive known-answer control monkeypatches this; production code
# must never set it.
_CARVE_END_CAP_EXTENSION = True


def _shared(values, edges, *, force: bool) -> list:
    """``values`` snapped one by one onto ``edges``; with ``force`` each is
    added as it goes, so two of ONE primitive's own coordinates agree too."""
    if not force:
        return _snap_to_edges(values, edges)
    out = []
    for v in values:
        (drawn,) = _snap_to_edges((v,), edges)
        edges.add(drawn)
        out.append(drawn)
    return out


@dataclass
class _CsxBuilder:
    """What the drawing stages share (SR-1671): the CSXCAD structure, the resolved z-stack and
    tables, the metal-edge sets the mesher reads, the material handles created so far, and
    the fill-mode carve-hint counter. The five closures ``export_to_csxcad`` used to define
    are its methods, bodies unchanged."""
    csx: Any
    np: Any
    layer_z: dict
    net_names: dict
    zones: list
    fill_mode: bool
    region_mm: Optional[tuple]
    metal_prio: int
    lossy_copper: bool
    copper_conductivity_s_per_m: Optional[float]
    layer_t_mm: dict
    net_fallback_clearance_mm: Callable[[Any], float]
    edges_x: _SharedEdges = field(default_factory=_SharedEdges)
    edges_y: _SharedEdges = field(default_factory=_SharedEdges)
    diel_props: list = field(default_factory=list)      # (z_bot, z_top, prop)
    diel_twins: dict = field(default_factory=dict)      # gap: its material again, or its maker
    net_metals: dict = field(default_factory=dict)      # net name → CSXCAD material name
    prop_by_net: dict = field(default_factory=dict)     # net_id → property handle
    n_carve_hints: int = 0        # fill mode: clearance edges forced, not drawn
    n_pads_covered: int = 0       # SR-2624: pads inside other copper, edges kept, not drawn
    n_via_pads_covered: int = 0   # SR-3029: the same for a via's annular pad
    smd_pads: list = field(default_factory=list)  # drawn: (layer, net_id, (xs, ys))
    # SR-1613: lossy copper is drawn as zero-thickness sheets at these planes
    # (layer → z mm, from `_copper_sheet_planes`); empty = PEC, drawn 3-D.
    sheet_z: dict = field(default_factory=dict)
    via_prop_by_net: dict = field(default_factory=dict)  # net_id → PEC via metal
    # SR-3305: the declared solder mask's painter per outer copper layer.
    coats: dict = field(default_factory=dict)
    # #659: the through-hole pads, settled before the first track is drawn.
    tht: ThtPlan = field(default_factory=ThtPlan)
    # #666: the clearances to draw once all copper is; see `clearance_cuts.draw_cuts`.
    cuts: list = field(default_factory=list)

    def prio_on(self, layer: str, xs, ys) -> int:
        """``metal_prio``, or above every carve for copper that a through-hole pad's
        clearance would cut (#659)."""
        if self.metal_prio < _PRIO_VIA and self.tht.lifts(layer, xs, ys):
            return _PRIO_VIA
        return self.metal_prio

    def cut(self, corners, z_bot: float, z_top: float, disc_=None) -> None:
        """A clearance to take out of the pours: ``(xs, ys)`` corners, or ``(x, y, r)``."""
        ring = disc(disc_[:2], disc_[2]) if disc_ else list(zip(*corners, strict=True))
        self.cuts.append(Cut(Prim(_PRIO_ANTIPAD, z_bot, z_top, ring), disc_))

    def coat(self, layer: str, pts) -> None:
        """The solder-mask coat over one copper outline on ``layer`` (SR-3305)."""
        painter = self.coats.get(layer)
        if painter is not None:
            painter.copper(pts)

    def share(self, xs, ys) -> tuple[list, list]:
        """``(xs, ys)`` as they are to be DRAWN, and their coordinates forced as
        mesh lines (SR-3335): each one within 1e-7 mm of a coordinate already
        drawn becomes that coordinate. Every stage passes every primitive's
        corners, and every carve / via hint, through here, so an edge two
        primitives share has ONE value however each arrived at it (``y0 + w/2``
        for a track, ``cy - h/2`` for a pad, a decimal for a polygon). Without
        that the two can differ in the last bit; the mesher keeps one line for
        the pair, and the primitive whose edge is not that line loses its row
        of PEC edges there."""
        return _shared(xs, self.edges_x, force=True), _shared(ys, self.edges_y, force=True)

    def on_shared(self, xs, ys) -> tuple[list, list]:
        """:meth:`share` without forcing a line — for a pour fill's vertices,
        which are deliberately not mesh lines (SR-712)."""
        return _shared(xs, self.edges_x, force=False), _shared(ys, self.edges_y, force=False)

    def adjacent_gap_prop(self, z_bot: float, z_top: float):
        diel_props = self.diel_props
        """Dielectric property of the gap touching a copper layer's z-range —
        the material that fills an anti-pad hole in that layer. Prefers the gap
        directly below, then the one above, then any (fallback)."""
        for gb, gt, prop in diel_props:
            if abs(gt - z_bot) < 1e-6:
                return prop
        for gb, gt, prop in diel_props:
            if abs(gb - z_top) < 1e-6:
                return prop
        return diel_props[0][2] if diel_props else None

    def sliver_prop(self, z_bot: float, z_top: float):
        """:meth:`adjacent_gap_prop`'s material under a name of its own, for a clearance that
        others cover but for a hair: the engine finding no cell for it says nothing (#659)."""
        prop = self.adjacent_gap_prop(z_bot, z_top)
        for i, (_b, _t, p) in enumerate(self.diel_props):
            if p is prop:
                twin = self.diel_twins.get(i, prop)
                if callable(twin):
                    twin = self.diel_twins[i] = twin(f"{SLIVER_PREFIX}{i}")
                return twin
        return None

    def make_copper(self, mat_name: str, layer: Optional[str] = None):
        lossy_copper = self.lossy_copper
        layer_t_mm = self.layer_t_mm
        csx = self.csx
        copper_conductivity_s_per_m = self.copper_conductivity_s_per_m
        # NOTE: AddConductingSheet thickness is METRES (SI), not grid units —
        # CSXCAD bypasses the grid unit for this parameter.
        if lossy_copper:
            t_mm = layer_t_mm.get(layer or "", _FALLBACK_COPPER_MM)
            return csx.AddConductingSheet(
                mat_name, conductivity=copper_conductivity_s_per_m,
                thickness=t_mm * 1e-3,
            )
        return csx.AddMetal(mat_name)

    def copper_extent(self, layer: str, z_bot: float, z_top: float) -> tuple:
        """``(elevation, height)`` of a copper polygon on ``layer`` (SR-1613).

        PEC copper is the slab it always was. Lossy copper is a **2-D** sheet
        at the layer's plane — openEMS's conducting-sheet extension is a
        surface-impedance model that only accepts 2-D primitives (a 3-D one
        is graded as PEC, silently but for the log); the physical thickness
        rides on the material (``make_copper``)."""
        if self.sheet_z:
            return self.sheet_z[layer], 0.0
        return z_bot, z_top - z_bot

    def via_prop_for(self, net_id: int):
        """The property a via barrel / pad / stitch barrel of ``net_id`` is
        drawn on (SR-1613 via policy).

        PEC copper: the net's own metal, as always. Lossy copper: a separate
        per-net **PEC** metal, ``metal_<net>_via``. A via is irreducibly 3-D
        and the sheet extension cannot apply to it — drawn on the sheet
        property it fell back to PEC anyway, noisily. Drawing it PEC on
        purpose gives the same fields, keeps the engine log's fallback count
        a real defect signal, and lets the loss model say ``vias: PEC``."""
        if not self.lossy_copper:
            return self.prop_for(net_id, None)
        if net_id in self.via_prop_by_net:
            return self.via_prop_by_net[net_id]
        name = self.net_names.get(net_id, "")
        if not name:
            return None
        p = self.csx.AddMetal(f"metal_{_sanitize(name)}_via")
        self.via_prop_by_net[net_id] = p
        return p

    def prop_for(self, net_id: int, layer: Optional[str] = None):
        prop_by_net = self.prop_by_net
        net_names = self.net_names
        net_metals = self.net_metals
        if net_id in prop_by_net:
            return prop_by_net[net_id]
        name = net_names.get(net_id, "")
        if not name:
            return None
        mat_name = f"metal_{_sanitize(name)}"
        net_metals[name] = mat_name
        p = self.make_copper(mat_name, layer)
        prop_by_net[net_id] = p
        return p

        # Same-layer track-vs-foreign-pour honesty (issue SR-91 B1): pour outlines
        # are drawn as SOLID copper, so a routed track inside a foreign pour's
        # outline (every outer-layer net on a board with whole-board GND pours)
        # would be a dead short in the model — measured as a superluminal fake
        # "S21 delay" on solar_charger. Mirror the via anti-pad convention: carve
        # an anti-track clearance strip through the pour (priority above plane
        # metal) and draw the track above the carve. In reality KiCad's filler
        # keeps this clearance; we reconstruct it from the zone's clearance the
        # same way via anti-pads do. Boards without same-layer track/pour overlap
        # (all committed fixtures) take the plain-metal path unchanged.
    def carve_clearance(self, samples, layer, net_id):
        zones = self.zones
        _net_fallback_clearance_mm = self.net_fallback_clearance_mm
        """Largest same-layer foreign-pour clearance copper at ``samples``
        needs, or ``None`` when no such pour contains any sample point.
        Containment is point-sampled — pours are large relative to tracks/
        pads; copper clipping a pour corner between samples stays un-carved
        (v1 honesty bound, mirrors the via test's centre-point sampling)."""
        best: Optional[float] = None
        used_default = False
        for z in zones:
            if (z.net_id == net_id or layer not in z.layers
                    or len(z.outline) < 3):
                continue
            if not any(holds(z.outline, px, py) for px, py in samples):
                continue
            clearance = getattr(z, "clearance_mm", 0.0)
            if not clearance or clearance <= 0:
                clearance = _net_fallback_clearance_mm(net_id)
                used_default = True
            best = clearance if best is None else max(best, clearance)
        return best, used_default

    def track_carve_clearance(self, t):
        mid = ((t.start[0] + t.end[0]) / 2.0, (t.start[1] + t.end[1]) / 2.0)
        return self.carve_clearance((t.start, t.end, mid), t.layer, t.net_id)



@dataclass(frozen=True)
class _ClearanceResolver:
    """The per-net pour-clearance fallback: the track's net class's clearance when it has one,
    else the project's Default netclass, else the 0.5 mm UI default (issue SR-288 suspect 4)."""
    net_names: dict
    cls_clear: dict
    cls_assign: dict
    cls_patterns: list
    fallback_clearance_mm: float

    def __call__(self, net_id) -> float:
        net_names, fallback_clearance_mm = self.net_names, self.fallback_clearance_mm
        _cls_clear, _cls_assign, _cls_patterns = self.cls_clear, self.cls_assign, self.cls_patterns
        name = net_names.get(net_id, "")
        cls = _cls_assign.get(name)
        if cls is None:
            for pat, pcls in _cls_patterns:
                if holds_net(pat, name):
                    cls = pcls
                    break
        c = _cls_clear.get(cls) if cls else None
        return c if c else fallback_clearance_mm


@dataclass(frozen=True)
class _ExportInputs:
    """Stage 1's product: the parsed (and cropped) board, the pour-geometry decision, the
    stackup and z-stack, the clearance fallbacks and the substrate bbox."""
    pcb: dict
    fill_mode: bool
    pour_census: dict
    stackup: Any
    fallback_clearance_mm: float
    fallback_clearance_src: str
    net_fallback_clearance_mm: _ClearanceResolver
    layer_z: dict
    dielectrics: list
    total_h: float
    bbox: tuple
    #: SR-2206 — where the substrate bbox came from: ``"edge_cuts"`` (the board
    #: outline, union-ed with the copper), ``"copper"`` (no outline in the file)
    #: or ``"region"`` (a crop fixture). The gate on an emitted IFA board read
    #: +3 % / +5 % above the tuner because the substrate stopped at the copper.
    bbox_source: str = "copper"
    #: SR-2554 — ``"board"`` or ``"assumed_default"`` (the emitter's default
    #: stack, read when the board declares no stackup).
    stackup_source: str = "board"
    #: SR-3305 — the solder mask each outer copper layer's stackup entry declares.
    masks: dict = field(default_factory=dict)
    #: #636 — the copper no stage draws (:mod:`.omitted_copper`).
    omitted: list = field(default_factory=list)


def _straight_tracks(tracks: list) -> list:
    """Every track arc as the chords of its real path. The parser keeps an arc's
    two ends as a straight track, which is fair for a DC drop and wrong for a
    field solve: a curved radiator would be its own chord."""
    out = []
    for t in tracks:
        if getattr(t, "mid", None) is None:
            out.append(t)
            continue
        out.extend(replace(t, start=a, end=b, mid=None)
                   for a, b in pairwise(t.path(ARC_CHORD_ERR_MM)))
    return out


def _parsed_board(pcb_path) -> dict:
    """The parsed board with every curved track as chords, and with the pours the
    export draws: one with no net is not among them (#1106), so no stage cuts a
    clearance for it. :mod:`.omitted_copper` finds those in the file itself."""
    pcb = _parse_pcb(pcb_path)
    return {**pcb, "tracks": _straight_tracks(pcb["tracks"]), "zones": netted_pours(pcb)}


def _export_inputs(pcb_path, *, region_mm, margin_mm, pour_geometry,
                   warnings: list, draw_pads: bool = True) -> _ExportInputs:
    """Stage 1 — parse, decide fill vs outline on the WHOLE board, crop to the region, read the
    netclass clearances, build the z-stack, settle the substrate bbox and list the copper the
    drawing stages will leave out (#636; ``draw_pads`` says whether pads are asked for)."""
    pcb = _parsed_board(pcb_path)
    # Decide fill vs outline on the WHOLE board, before the crop: staleness
    # is a property of the file, and a crop that happened to exclude the
    # foreign copper inside a stale fill would otherwise launder it.
    fill_mode, pour_census = _resolve_pour_geometry(pcb, pour_geometry,
                                                    warnings, pcb_path)
    if region_mm is not None:
        pcb = _clip_pcb_to_region(pcb, region_mm, warnings)
    net_names = pcb["net_names"]
    tracks = pcb["tracks"]
    zones = pcb["zones"]
    graphic_polys = pcb.get("graphic_polys", [])
    copper_layers = pcb["copper_layers"]
    # SR-2554: one stackup accessor for every tool. A board with no (stackup)
    # reads the emitter's default stack (1.53 mm FR4 εr 4.5 on 2 layers),
    # marked assumed, instead of a 0.2 mm εr 4.4 guess only openEMS made.
    board_stack = safe_resolve_board_stackup(pcb_path)
    stackup = list(board_stack.layers)
    warnings.extend(board_stack.warnings)
    # Clearance fallback for pours that omit connect_pads clearance: the
    # project's Default netclass (what KiCad's filler actually uses) beats
    # the 0.5 mm UI default (issue SR-288 suspect 4).
    _nc = _netclass_clearance_mm(pcb_path)
    fallback_clearance_mm = _nc if _nc is not None else _DEFAULT_ANTIPAD_CLEARANCE_MM
    fallback_clearance_src = ("Default netclass" if _nc is not None
                              else "0.5 mm UI default")
    # Per-net class assignments (kickoff lane D): a track on an assigned
    # class falls back to ITS class clearance, not Default's.
    _cls_clear, _cls_assign, _cls_patterns = _net_class_clearances(pcb_path)
    net_fallback_clearance_mm = _ClearanceResolver(
        net_names, _cls_clear, _cls_assign, _cls_patterns, fallback_clearance_mm)
    layer_z, dielectrics, total_h = _build_z_stack(stackup, copper_layers, warnings)

    bbox_source = "region"
    if region_mm is not None:
        # The substrate spans the requested region even where the (cropped)
        # copper stops short of it — the crop rectangle is the fixture.
        rx0, ry0, rx1, ry1 = region_mm
        xmin, xmax = min(rx0, rx1) - margin_mm, max(rx0, rx1) + margin_mm
        ymin, ymax = min(ry0, ry1) - margin_mm, max(ry0, ry1) + margin_mm
        if not tracks and not zones:
            raise RuntimeError(
                f"region {tuple(region_mm)} contains no copper geometry")
    else:
        # Board copper extent: union of pour outlines + track endpoints.
        xs: list[float] = []
        ys: list[float] = []
        for z in zones:
            for px, py in z.outline:
                xs.append(px); ys.append(py)
        for t in tracks:
            xs += [t.start[0], t.end[0]]; ys += [t.start[1], t.end[1]]
        # Graphic copper counts toward the extent too (issue SR-651): a PCB
        # antenna routinely reaches past the last pour, and a bbox that stopped
        # at the pour would clip the radiator out of the mesh.
        for g in graphic_polys:
            for px, py in g.outline:
                xs.append(px)
                ys.append(py)
        if not xs:
            raise RuntimeError("no copper geometry (tracks or pours) found in board")
        # SR-2206: the substrate is the BOARD, not the copper. An emitted IFA
        # board carries its Edge.Cuts 1 mm (edge_gap) past the arm's outer
        # edge; sized from the copper, the laminate beyond the arm vanished
        # and the SR-767 gate read the resonance +3 % (2.44 GHz) / +5 %
        # (5.5 GHz) above the tuner, whose rig has that dielectric (ladder
        # in LIMITATIONS "openEMS antenna tuner vs gate", rows G/GE). The
        # outline is union-ed with the copper so copper drawn past the edge
        # (a defect, but a real one) is still modelled — and reported.
        outline = board_outline_bbox(pcb_path)
        if outline is not None:
            ox0, oy0, ox1, oy1 = outline
            cu = (min(xs), min(ys), max(xs), max(ys))
            if cu[0] < ox0 - 1e-6 or cu[1] < oy0 - 1e-6 or cu[2] > ox1 + 1e-6 or cu[3] > oy1 + 1e-6:
                warnings.append(
                    f"copper extent {tuple(round(v, 3) for v in cu)} reaches past "
                    f"the Edge.Cuts outline {tuple(round(v, 3) for v in outline)} — "
                    f"the substrate is sized to their union")
            xs += [ox0, ox1]
            ys += [oy0, oy1]
            bbox_source = "edge_cuts"
        else:
            bbox_source = "copper"
        xmin, xmax = min(xs) - margin_mm, max(xs) + margin_mm
        ymin, ymax = min(ys) - margin_mm, max(ys) + margin_mm
    return _ExportInputs(
        pcb=pcb, fill_mode=fill_mode, pour_census=pour_census,
        # loss tangent stays what the BOARD declares (SR-1182): an assumed
        # stack lends the z-stack its geometry, not a Df nobody chose.
        stackup=[] if board_stack.assumed else stackup,
        fallback_clearance_mm=fallback_clearance_mm, fallback_clearance_src=fallback_clearance_src,
        net_fallback_clearance_mm=net_fallback_clearance_mm, layer_z=layer_z,
        dielectrics=dielectrics, total_h=total_h, bbox=(xmin, ymin, xmax, ymax),
        bbox_source=bbox_source, stackup_source=board_stack.source,
        masks=board_masks(board_stack.layers),
        omitted=scan_and_warn(warnings, pcb_path, pcb, layers=layer_z, fill_mode=fill_mode,
                              draw_pads=draw_pads, region_mm=region_mm))


@dataclass(frozen=True)
class _LossModel:
    """The resolved loss parameters (Phase 7c D1): both opt-in, both lossless by default."""
    lossy_copper: bool
    loss_tangent: Any
    declared_tan_d: Any
    lossy_diel: bool
    use_debye: bool
    use_djordjevic: bool
    df_band: Any
    layer_t_mm: dict


def _resolve_loss(*, copper_conductivity_s_per_m, loss_tangent, stackup, dielectric_model,
                  f_eval_hz, df_band_hz, n_poles) -> _LossModel:
    """Stage 1b — settle copper and dielectric loss from the knobs and the board's declared
    tan δ (SR-1182); refuses an unknown ``dielectric_model``."""
    # --- resolve loss parameters (Phase 7c D1; both opt-in) ----------------
    lossy_copper = (copper_conductivity_s_per_m is not None
                    and copper_conductivity_s_per_m > 0)
    # SR-1182: `"stackup"` takes tan δ from what the BOARD declares. KiCad writes
    # `(loss_tangent …)` beside `epsilon_r`, and honouring it is the difference
    # between simulating the board and simulating a board-shaped vacuum.
    # `None` stays lossless so no existing caller changes behaviour.
    loss_tangent, declared_tan_d = _resolve_loss_tangent(loss_tangent, stackup)
    lossy_diel = loss_tangent is not None and loss_tangent > 0
    if dielectric_model not in DIELECTRIC_MODELS:
        msg = (f"dielectric_model must be one of "
               f"{', '.join(repr(m) for m in DIELECTRIC_MODELS)}, "
               f"got {dielectric_model!r}")
        raise ValueError(msg)
    use_debye = lossy_diel and dielectric_model == "debye"
    use_djordjevic = lossy_diel and dielectric_model == "djordjevic"
    # Flat-tan δ band for the multi-pole fit — defaults to the decade centred on
    # f_eval_hz so the multi-pole model pins (Dk, tan δ) at the same frequency
    # the other two models do (issue SR-593).
    df_band = resolve_df_band(df_band_hz, f_eval_hz) if use_djordjevic else None
    layer_t_mm: dict[str, float] = {}
    if lossy_copper and stackup:
        for sl in stackup:
            if sl.kind == "copper" and sl.thickness_mm > 0:
                layer_t_mm[sl.name] = sl.thickness_mm
    return _LossModel(lossy_copper=lossy_copper, loss_tangent=loss_tangent,
                      declared_tan_d=declared_tan_d, lossy_diel=lossy_diel, use_debye=use_debye,
                      use_djordjevic=use_djordjevic, df_band=df_band, layer_t_mm=layer_t_mm)


def _add_substrate(b: _CsxBuilder, dielectrics, loss: _LossModel, bbox, *,
                   f_eval_hz: float, n_poles: int):
    """Stage 2 — one dielectric box per stackup gap, lossless / constant-κ / Debye /
    Djordjević–Sarkar per the resolved loss model; the property handles go on the builder
    (via anti-pads re-use the adjacent gap's material)."""
    csx, diel_props = b.csx, b.diel_props
    xmin, ymin, xmax, ymax = bbox
    use_debye, use_djordjevic, lossy_diel = loss.use_debye, loss.use_djordjevic, loss.lossy_diel
    loss_tangent, df_band = loss.loss_tangent, loss.df_band
    # --- substrate: one dielectric box per gap (lossless or lossy kappa) ---
    # Keep the property handles: via anti-pads re-use the adjacent gap's
    # material to fill the clearance hole they carve through a plane.
    def material(eps_r: float, name: str):
        if use_debye or use_djordjevic:
            if use_debye:
                params = debye_params_from_dk_df(eps_r, loss_tangent, f_eval_hz)
            else:
                params = djordjevic_sarkar_params(
                    eps_r, loss_tangent, df_band[0], df_band[1],
                    n_poles=n_poles)
            return attach_debye_material(csx, name, params)
        if lossy_diel:
            kappa = 2.0 * math.pi * f_eval_hz * _EPS0 * eps_r * loss_tangent
            return csx.AddMaterial(name, epsilon=eps_r, kappa=kappa)
        return csx.AddMaterial(name, epsilon=eps_r)

    n_sub = 0
    for i, (eps_r, z_bot, z_top) in enumerate(dielectrics):
        sub = material(eps_r, f"substrate_{i}")
        b.diel_twins[i] = partial(material, eps_r)
        sub.AddBox([xmin, ymin, z_bot], [xmax, ymax, z_top], priority=_PRIO_SUBSTRATE)
        diel_props.append((z_bot, z_top, sub))
        n_sub += 1
    return n_sub


def _draw_tracks(b: _CsxBuilder, tracks):
    """Stage 3 — every track as an extruded polygon on its net's metal, with the same-layer
    foreign-pour clearance carve (issue SR-91 B1 / SR-288 end caps) drawn or, in fill mode,
    forced as mesh lines. Returns ``(traces, track_carves, track_carves_at_default)``."""
    np = b.np
    layer_z = b.layer_z
    fill_mode = b.fill_mode
    prop_for, _adjacent_gap_prop = b.prop_for, b.adjacent_gap_prop
    _track_carve_clearance = b.track_carve_clearance
    n_traces = 0
    n_track_carves = 0
    n_track_carve_default = 0
    for t in tracks:
        if t.layer not in layer_z or t.width_mm <= 0:
            continue
        p = prop_for(t.net_id, t.layer)
        if p is None:
            continue
        corners = _trace_corners(t.start[0], t.start[1], t.end[0], t.end[1], t.width_mm)
        if corners is None:
            continue
        z_bot, z_top = layer_z[t.layer]
        clearance, used_default = _track_carve_clearance(t)
        prio = b.prio_on(t.layer, *corners)
        if clearance is None and b.tht.hides(t.layer, prio, *corners):
            b.share(*corners)           # #659: it would own no cell under the land
            continue
        if clearance is not None:
            # Extend the carve past both endpoints by the clearance: KiCad's
            # filler clears the trace's rounded END CAP, so the real gap
            # continues beyond the endpoint — a rect that stops at the
            # endpoint under-carves every bend wedge, and the rasterized
            # pour bridged onto the trace there (measured, issue SR-288: 166
            # PEC bridge edges clustered at the 45° jogs; with the pour
            # grounded the through-line total-reflected).
            ux, uy = t.end[0] - t.start[0], t.end[1] - t.start[1]
            n = math.hypot(ux, uy)
            ux, uy = (ux / n, uy / n) if n > 0 else (0.0, 0.0)
            cap = clearance if _CARVE_END_CAP_EXTENSION else 0.0
            carve = _trace_corners(t.start[0] - ux * cap,
                                   t.start[1] - uy * cap,
                                   t.end[0] + ux * cap,
                                   t.end[1] + uy * cap,
                                   t.width_mm + 2.0 * clearance)
            diel = _adjacent_gap_prop(z_bot, z_top)
            if carve is not None and diel is not None:
                carve = b.share(*carve)
                # Fill mode (SR-712): the fill already has this gap, so the
                # reconstruction is not drawn — but its edges are where the
                # fill's boundary runs along the trace, and they are the
                # mesh lines that keep that boundary on-grid.
                if b.tht.hides(t.layer, _PRIO_ANTIPAD, *carve):
                    pass                  # #659: under the land, it cuts nothing
                elif not fill_mode:
                    b.cut(carve, z_bot, z_top)
                    n_track_carves += 1
                    if used_default:
                        n_track_carve_default += 1
                else:
                    b.n_carve_hints += 1
                prio = _PRIO_VIA          # above the carve, like via barrels
        pts = np.array(b.share(*corners))
        p.AddLinPoly(pts, "z", *b.copper_extent(t.layer, z_bot, z_top), priority=prio)
        b.coat(t.layer, pts)
        n_traces += 1
    return n_traces, n_track_carves, n_track_carve_default


def _pad_is_covered(pcb: dict, layer: str, net_id, x0, y0, x1, y1) -> bool:
    """SR-2624: is this pad rectangle wholly inside a same-net track or a copper
    graphic on its layer (:func:`~.export_geometry._covering_copper`)?"""
    return any(_rect_inside_polygon(x0, y0, x1, y1, xs, ys)
               for xs, ys in _covering_copper(pcb, layer, net_id))


#: Chord error of a custom pad's curves as drawn, mm: below any mesh cell, and
#: every vertex is a mesh line (``share``), so not finer than it needs to be.
_CUSTOM_PAD_MAX_ERR_MM = 0.005


def _draw_custom_pad(b: _CsxBuilder, pad, layer: str) -> tuple[int, int]:
    """One ``custom`` SMD pad (#311): each polygon of its copper
    (:func:`silkrein.core.pad_outline.copper_polygons` — the anchor and every
    primitive; their union is the pad) drawn on the net's metal, coated, and
    recorded in ``smd_pads``. Inside a foreign pour, the carve is the copper's
    outline grown by the clearance: a rectangle of half-width ``clearance``
    along each edge, run ``clearance`` past both ends — never the box, which
    would erase the pads in a comb's notches. Returns ``(1 or 0 drawn,
    carves)``."""
    np = b.np
    z_bot, z_top = b.layer_z[layer]
    cx, cy = pad.world_at
    if b.region_mm is not None:
        rx0, ry0, rx1, ry1 = b.region_mm
        if not (min(rx0, rx1) <= cx <= max(rx0, rx1) and min(ry0, ry1) <= cy <= max(ry0, ry1)):
            return 0, 0
    p = b.prop_for(pad.net_id, layer)
    polys = copper_polygons(pad.copper, _CUSTOM_PAD_MAX_ERR_MM)
    if p is None or not polys:
        return 0, 0
    clearance, _used_default = b.carve_clearance(
        [pt for poly in polys for pt in poly], layer, pad.net_id)
    prio, carves = max(b.prio_on(layer, *zip(*poly, strict=True)) for poly in polys), 0
    if clearance is not None:
        diel = b.adjacent_gap_prop(z_bot, z_top)
        for poly in polys:
            for (ax, ay), (ex, ey) in zip(poly, [*poly[1:], poly[0]], strict=True):
                length = math.hypot(ex - ax, ey - ay)
                if diel is None or length <= 0:
                    continue
                ux, uy = (ex - ax) / length, (ey - ay) / length
                carve = _trace_corners(ax - ux * clearance, ay - uy * clearance,
                                       ex + ux * clearance, ey + uy * clearance,
                                       2.0 * clearance)
                if carve is None:
                    continue
                carve = b.share(*carve)
                if b.tht.hides(layer, _PRIO_ANTIPAD, *carve):
                    continue
                if not b.fill_mode:
                    b.cut(carve, z_bot, z_top)
                    carves += 1
                else:
                    b.n_carve_hints += 1
        prio = _PRIO_VIA
    for poly in polys:
        corners = b.share([x for x, _ in poly], [y for _, y in poly])
        if b.tht.hides(layer, prio, *corners):
            continue
        p.AddLinPoly(np.array(corners), "z", *b.copper_extent(layer, z_bot, z_top),
                     priority=prio)
        b.coat(layer, corners)
        b.smd_pads.append((layer, pad.net_id, corners))
    return 1, carves


def _draw_pads(b: _CsxBuilder, pcb: dict, draw_pads: bool):
    """Stage 4 — with ``draw_pads``, SMD pads as axis-aligned copper rectangles (issue SR-91
    B1) and a ``custom`` pad as its copper polygons (#311, :func:`_draw_custom_pad`),
    else nothing; returns ``(pads_drawn, pad_carves)``."""
    np = b.np
    layer_z = b.layer_z
    fill_mode = b.fill_mode
    prop_for, _adjacent_gap_prop = b.prop_for, b.adjacent_gap_prop
    region_mm = b.region_mm
    _carve_clearance = b.carve_clearance
    n_pads_drawn = 0
    n_pad_carves = 0
    if draw_pads:
        for pad in pcb["pads"].values():
            if pad.net_id is None:
                continue
            cu = [ly for ly in pad.layers if ly.endswith(".Cu")]
            if "*.Cu" in pad.layers or len(cu) != 1 or cu[0] not in layer_z:
                continue                      # THT / multi-layer: not drawn (v1)
            if pad.copper is not None:
                # #311: a custom pad is drawn as its copper — anchor ∪ every
                # primitive — not its box (which would fill a comb's notches,
                # where other pads sit) nor its few-µm anchor
                drawn, carves = _draw_custom_pad(b, pad, cu[0])
                n_pads_drawn += drawn
                n_pad_carves += carves
                continue
            w, h = pad.size_mm
            if w <= 0 or h <= 0:
                continue
            rot = (pad.rot_deg or 0.0) % 180.0
            if abs(rot - 90.0) < 1e-6:
                w, h = h, w
            elif abs(rot) > 1e-6:
                continue
            cx, cy = pad.world_at
            layer = cu[0]
            z_bot, z_top = layer_z[layer]
            # region crop: keep by centre, matching the via convention
            if region_mm is not None:
                rx0, ry0, rx1, ry1 = region_mm
                if not (min(rx0, rx1) <= cx <= max(rx0, rx1)
                        and min(ry0, ry1) <= cy <= max(ry0, ry1)):
                    continue
            p = prop_for(pad.net_id, layer)
            if p is None:
                continue
            hw, hh = w / 2.0, h / 2.0
            corners = ([cx - hw, cx + hw, cx + hw, cx - hw],
                       [cy - hh, cy - hh, cy + hh, cy + hh])
            if _pad_is_covered(pcb, layer, pad.net_id, cx - hw, cy - hh, cx + hw, cy + hh):
                # SR-2624: openEMS hands every cell of a pad that lies wholly
                # inside other copper to that copper, then reports the pad as
                # an "unused primitive" — a warning that means nothing here and
                # masks the one that means a radiator went missing. Same model,
                # same mesh (the edges stay), no primitive to drop.
                b.share(*corners)
                b.n_pads_covered += 1
                continue
            clearance, _pad_used_default = _carve_clearance(
                [(cx, cy)], layer, pad.net_id)
            prio = b.prio_on(layer, *corners)
            if clearance is None and b.tht.hides(layer, prio, *corners):
                b.share(*corners)
                b.n_pads_covered += 1     # #659: as above, under a through-hole land
                continue
            if clearance is not None:
                cw, ch = hw + clearance, hh + clearance
                carve = ([cx - cw, cx + cw, cx + cw, cx - cw],
                         [cy - ch, cy - ch, cy + ch, cy + ch])
                diel = _adjacent_gap_prop(z_bot, z_top)
                if diel is not None:
                    carve = b.share(*carve)
                    if b.tht.hides(layer, _PRIO_ANTIPAD, *carve):
                        pass              # #659: under the land, it cuts nothing
                    elif not fill_mode:
                        b.cut(carve, z_bot, z_top)
                        n_pad_carves += 1
                    else:
                        b.n_carve_hints += 1
                    prio = _PRIO_VIA
            corners = b.share(*corners)
            p.AddLinPoly(np.array(corners), "z", *b.copper_extent(layer, z_bot, z_top),
                         priority=prio)
            b.coat(layer, corners)
            b.smd_pads.append((layer, pad.net_id, corners))
            n_pads_drawn += 1
    return n_pads_drawn, n_pad_carves


def _draw_pours(b: _CsxBuilder):
    """Stage 5 — every zone on every copper layer, from its fill islands (SR-712) or its outline;
    returns ``(pour_polys, fill_islands, fill_vertices, zones_drawn)``."""
    np = b.np
    layer_z, net_names, zones = b.layer_z, b.net_names, b.zones
    fill_mode = b.fill_mode
    prop_for = b.prop_for
    fill_xs: set = set()      # SR-3335: drawn, never forced — snap targets only
    fill_ys: set = set()
    n_pours = 0
    n_fill_islands = 0
    n_fill_vertices = 0
    pour_census_zones: list[dict] = []
    for z in zones:
        first_layer = next((ly for ly in z.layers if ly in layer_z), None)
        p = prop_for(z.net_id, first_layer)
        if p is None or len(z.outline) < 3:
            continue
        # The OUTLINE vertices are the forced lines in both modes (SR-712): a
        # handful, every one a real feature. Fill vertices are deliberately
        # NOT forced — see the module docstring for the measured reason.
        outline_pts = np.array(b.share([px for px, _ in z.outline],
                                       [py for _, py in z.outline]))
        for layer in z.layers:
            if layer not in layer_z:
                continue
            z_bot, z_top = layer_z[layer]
            if fill_mode:
                polys, source = zone_copper_polygons(z, layer)
            else:
                polys, source = [list(z.outline)], "outline"
            for poly in polys:
                if len(poly) < 3:
                    continue
                if source == "outline":
                    pts = outline_pts
                else:
                    xs, ys = b.on_shared([px for px, _ in poly], [py for _, py in poly])
                    fill_xs.update(xs)
                    fill_ys.update(ys)
                    pts = np.array([xs, ys])
                if b.tht.hides(layer, _PRIO_METAL, *pts):
                    continue              # #659: an island under a through-hole land
                p.AddLinPoly(pts, "z", *b.copper_extent(layer, z_bot, z_top),
                             priority=_PRIO_METAL)
                b.coat(layer, pts)
                n_pours += 1
                if source == "fill":
                    n_fill_islands += 1
                    n_fill_vertices += len(poly)
            pour_census_zones.append({
                "net": net_names.get(z.net_id, ""), "layer": layer,
                "source": source, "islands": len(polys),
                "vertices": sum(len(q) for q in polys)})
    if fill_xs:
        b.edges_x.note(fill_xs)
        b.edges_y.note(fill_ys)
    return n_pours, n_fill_islands, n_fill_vertices, pour_census_zones


def _carve_keepouts(b: _CsxBuilder, keepouts, honor_copper_keepouts: bool, warnings: list):
    """Stage 6 — copper-pour keepout rule areas (issue SR-662): carved through the outline-solid
    pours when honoured, forced as edges only when the fills already stop there, or a loud
    warning; returns ``(keepout_carves, keepout_census)``."""
    np = b.np
    layer_z, zones = b.layer_z, b.zones
    fill_mode = b.fill_mode
    _adjacent_gap_prop = b.adjacent_gap_prop
    # --- copper-pour keepouts (issue SR-662) ---------------------------------
    # Pours are drawn as their OUTLINE extruded solid, and a rule area that
    # bars `copperpour` does not change that outline — only the filled_polygon
    # records where the copper actually stopped. So a board whose ground plane
    # is cleared away from a PCB antenna exports with ground plane right under
    # and around the radiator: the antenna is shorted out in the model while
    # the real board radiates.
    #
    # Carve it the way via anti-pads and track carves already do — a dielectric
    # box at a priority above the pour metal — rather than a polygon boolean
    # (no clipping library in this venv, and this composes with the existing
    # priority scheme). Real copper is at `metal_prio` above the carve, so the
    # radiator, its feed and the vias inside a keepout all survive.
    n_keepout_carves = 0
    keepout_census: list[dict] = []
    # Fill mode (SR-712): the fill already stops at every rule area, so there is
    # nothing to carve and nothing to warn about — unless some barred zone is
    # an outline fallback, in which case the old machinery still applies to
    # it. (The antenna board's keepout is itself a zone with no fill, which
    # the fallback census names.)
    fills_cover_keepouts = fill_mode and not any(
        not z.fills and len(z.outline) >= 3 and
        any(ly in k.layers for ly in z.layers)
        for z in zones for k in keepouts)
    if fills_cover_keepouts:
        for k in keepouts:
            layers = [ly for ly in k.layers if ly in layer_z]
            if not layers or len(k.outline) < 3:
                continue
            xs = [px for px, _ in k.outline]
            ys = [py for _, py in k.outline]
            # Its edges are still real features of the copper boundary.
            xs, ys = b.share(xs, ys)
            keepout_census.append({
                "name": k.name, "layers": layers, "source": "fill",
                "bbox_mm": [round(min(xs), 4), round(min(ys), 4),
                            round(max(xs), 4), round(max(ys), 4)]})
    elif honor_copper_keepouts:
        for k in keepouts:
            layers = [ly for ly in k.layers if ly in layer_z]
            if not layers or len(k.outline) < 3:
                continue
            xs = [px for px, _ in k.outline]
            ys = [py for _, py in k.outline]
            xs, ys = b.share(xs, ys)
            pts = np.array([xs, ys])
            for layer in layers:
                z_bot, z_top = layer_z[layer]
                diel = _adjacent_gap_prop(z_bot, z_top)
                if diel is None or b.tht.hides(layer, _PRIO_KEEPOUT, *pts):
                    continue
                diel.AddLinPoly(pts, "z", z_bot, z_top - z_bot,
                                priority=_PRIO_KEEPOUT)
                n_keepout_carves += 1
            keepout_census.append({
                "name": k.name, "layers": layers,
                "bbox_mm": [round(min(xs), 4), round(min(ys), 4),
                            round(max(xs), 4), round(max(ys), 4)]})
    elif keepouts:
        warnings.append(
            f"{len(keepouts)} copper-pour keepout rule area(s) "
            f"({', '.join(sorted(k.name or '<unnamed>' for k in keepouts))}) "
            f"are IGNORED — pours are drawn as their outline extruded solid, "
            f"so modeled copper fills them. Pass honor_copper_keepouts=True "
            f"(mandatory for any antenna: its ground clearance is what makes "
            f"it radiate)")
    return n_keepout_carves, keepout_census


def _draw_graphics(b: _CsxBuilder, graphic_polys, warnings: list):
    """Stage 7 — copper drawn as graphics (issue SR-651), each its own netless metal;
    returns ``(graphic_polys, graphic_census)``."""
    np = b.np
    layer_z = b.layer_z
    _make_copper = b.make_copper
    # --- copper drawn as graphics (issue SR-651) -----------------------------
    # ``fp_poly`` / ``gr_poly`` / ``*_line`` on a copper layer. This is how a
    # library antenna footprint ships its radiator: KiCad's
    # ``RF_Antenna:Texas_SWRA117D_2.4GHz_Left`` (TI's 2.4 GHz IFA) is ONE
    # 53-point ``fp_poly`` plus a 0.5 mm feed pad, so before this the exporter
    # built a model of the feed line and nothing else — and said nothing.
    #
    # These carry NO net in the file format, and we do not invent one. An IFA's
    # radiator is deliberately continuous from the feed pad to the shorting pad;
    # attributing it by pad overlap would model the antenna as a feed-to-ground
    # short. Each gets its own metal region instead, and the counts + bboxes go
    # into the summary so what was drawn is auditable.
    n_graphics = 0
    graphic_census: list[dict] = []
    for gi, g in enumerate(graphic_polys):
        layers = [ly for ly in g.layers if ly in layer_z]
        if not layers or len(g.outline) < 2:
            continue
        if g.width_mm > 0 and len(g.outline) == 2:
            # A stroked segment is a track by another name.
            (sx, sy), (ex, ey) = g.outline[0], g.outline[1]
            corners = _trace_corners(sx, sy, ex, ey, g.width_mm)
            if corners is None:
                continue
            xs, ys = list(corners[0]), list(corners[1])
        elif len(g.outline) >= 3:
            xs = [px for px, _ in g.outline]
            ys = [py for _, py in g.outline]
        else:
            continue
        # SR-3315 / SR-3335: a graphic's edge that is also an edge of copper already
        # drawn (a rectangle squaring a track's end, a footprint's radiator
        # against its feed pad) is drawn ON it.
        xs, ys = b.share(xs, ys)
        mat = _make_copper(f"metal_graphic_{gi}", layers[0])
        pts = np.array([xs, ys])
        for layer in layers:
            prio = b.prio_on(layer, xs, ys)
            if b.tht.hides(layer, prio, xs, ys):
                continue
            mat.AddLinPoly(pts, "z", *b.copper_extent(layer, *layer_z[layer]), priority=prio)
            b.coat(layer, pts)
        n_graphics += 1
        graphic_census.append({
            "index": gi, "source": g.source, "owner": g.owner,
            "layers": layers, "points": len(g.outline),
            "width_mm": g.width_mm,
            "bbox_mm": [round(min(xs), 4), round(min(ys), 4),
                        round(max(xs), 4), round(max(ys), 4)],
        })
    if n_graphics:
        owners = sorted({c["owner"] or "<board>" for c in graphic_census})
        warnings.append(
            f"{n_graphics} copper-layer graphic item(s) drawn as netless metal "
            f"(owners: {', '.join(owners)}) — these carry no net, so they are "
            f"NOT reachable by a net-named port and do not appear in "
            f"connectivity checks; see summary['graphic_census']")
    return n_graphics, graphic_census


def _via_pad_is_covered(b: _CsxBuilder, pcb: dict, layer: str, via, r_pad: float) -> bool:
    """SR-3029: would this annular pad be drawn wholly inside a same-net track or
    SMD pad, or a copper graphic, that **ties** it?

    At equal priority openEMS gives each cell to one of the two, in an order that
    moves with the primitive count (its sort is not stable), and a pad that gets
    none is reported as an "unused primitive". That is SR-2624's benign drop: an
    emitted IFA's short via, whose F.Cu pad sits in the short stub's square, and
    a match's GND via inside the shunt part's pad. Two cases still need the pad
    and keep it: copper drawn *below* the pad's priority (no keepouts honoured),
    where a carve may erase the cover and the pad does own its cells; and lossy
    copper, where the cover is a 2-D sheet and the pad a 3-D PEC slab. The barrel
    is never skipped."""
    if b.lossy_copper or b.metal_prio < _PRIO_VIA:
        return False
    covers = _covering_copper(pcb, layer, via.net_id)
    covers += [c for ly, net, c in b.smd_pads if ly == layer and net == via.net_id]
    return any(_disc_inside_polygon(via.at[0], via.at[1], r_pad, xs, ys) for xs, ys in covers)


def _draw_via_pads(b: _CsxBuilder, pcb: dict, prop, via, r_pad: float) -> int:
    """One annular-pad disc per copper layer the via touches, less the covered
    ones (:func:`_via_pad_is_covered`); returns how many were drawn."""
    n = 0
    for ly in via.layers:
        if ly not in b.layer_z:
            continue
        if _via_pad_is_covered(b, pcb, ly, via, r_pad):
            b.n_via_pads_covered += 1     # not drawn; the caller keeps its edges
            continue
        zb, zt = b.layer_z[ly]
        prop.AddCylinder([via.at[0], via.at[1], zb], [via.at[0], via.at[1], zt],
                         r_pad, priority=_PRIO_VIA)
        n += 1
    return n


def _share_disc(b: _CsxBuilder, at, radius: float) -> None:
    """Force a disc's four tangent lines. A cylinder has no straight edge to
    lose, but its line must not sit a last bit off a polygon's edge (SR-3335):
    the mesher would keep one line for the two, and maybe not the polygon's."""
    b.share((at[0] - radius, at[0] + radius), (at[1] - radius, at[1] + radius))


def _draw_vias(b: _CsxBuilder, pcb: dict, fallback_clearance_mm: float):
    """Stage 8 — via barrels, annular pads and the anti-pad carves through foreign pours;
    returns the via counts and radii the summary reports."""
    layer_z, zones = b.layer_z, b.zones
    fill_mode = b.fill_mode
    _adjacent_gap_prop = b.adjacent_gap_prop
    n_vias = 0
    via_radii: list[float] = []          # pad (outer copper) radii
    barrel_radii: list[float] = []       # plated-barrel radii
    n_via_pads = 0
    n_antipads = 0
    n_default_radius = 0
    n_default_clearance = 0
    barrels: list[tuple] = []
    rows: list[tuple] = []               # the same with the pad radius
    for v in pcb["vias"]:
        p = b.via_prop_for(v.net_id)   # PEC by policy when copper is lossy (SR-1613)
        if p is None:
            continue
        z_vals = [layer_z[ly] for ly in v.layers if ly in layer_z]
        if not z_vals:
            continue
        z_low = min(zb for zb, _ in z_vals)
        z_high = max(zt for _, zt in z_vals)
        r_pad = _via_radius_mm(v)
        r_barrel = _via_barrel_radius_mm(v)
        if not ((getattr(v, "size_mm", 0.0) > 0) or (getattr(v, "drill_mm", 0.0) > 0)):
            n_default_radius += 1
        via_radii.append(round(r_pad, 4))
        barrel_radii.append(round(r_barrel, 4))
        barrels.append((v.at[0], v.at[1], r_barrel))
        rows.append((*barrels[-1], r_pad))

        # Anti-pads first (priority order does the real work: substrate <
        # plane metal < anti-pad dielectric < via metal): carve the clearance
        # hole through every foreign-net pour this via pierces.
        for ap in _via_antipads(v, zones, layer_z, fallback_clearance_mm):
            diel = _adjacent_gap_prop(ap["z_bot"], ap["z_top"])
            if diel is None:
                continue
            # Fill mode (SR-712): the fill has the real anti-pad hole (and the
            # real thermal relief on same-net pours, which the outline path
            # never modeled); the cylinder is only drawn on the outline path.
            if b.tht.hides_disc(ap["layer"], _PRIO_ANTIPAD, v.at, ap["radius_mm"]):
                pass                      # #659: under the land, it cuts nothing
            elif not fill_mode:
                b.cut(None, ap["z_bot"], ap["z_top"], disc_=(*v.at, ap["radius_mm"]))
                n_antipads += 1
                if ap["default_clearance"]:
                    n_default_clearance += 1
            else:
                b.n_carve_hints += 1
            _share_disc(b, v.at, ap["radius_mm"])

        # Barrel: plated-hole outer radius over the via's full z-span.
        p.AddCylinder([v.at[0], v.at[1], z_low], [v.at[0], v.at[1], z_high],
                      r_barrel, priority=_PRIO_VIA)
        _share_disc(b, v.at, r_barrel)
        # Annular pads: one disk per copper layer the via touches (KiCad keeps
        # the ring on every layer unless "remove unused pads" is set — which
        # isn't in the parse; modeling the ring is the conservative default).
        if r_pad > r_barrel + 1e-9:
            n_via_pads += _draw_via_pads(b, pcb, p, v, r_pad)
            _share_disc(b, v.at, r_pad)
        n_vias += 1
    return {"vias": n_vias, "barrels": barrels, "rows": rows, "via_radii": via_radii,
            "barrel_radii": barrel_radii,
            "via_pads": n_via_pads, "antipads": n_antipads,
            "default_radius": n_default_radius, "default_clearance": n_default_clearance}


def _draw_crop_stitching(b: _CsxBuilder, pcb: dict, stitch_crop_nets, stitch_pitch_mm: float,
                         warnings: list):
    """Stage 9 (``stitch_crop_nets`` with a crop) — model-only stitch barrels along the crop
    perimeter (issue SR-288); returns ``(stitch_vias, stitch_census)``."""
    layer_z, net_names = b.layer_z, b.net_names
    region_mm = b.region_mm
    n_stitch_vias = 0
    stitch_census: dict[str, dict[str, int]] = {}
    if stitch_crop_nets and region_mm is not None:
        stitch_census = {net: {} for net in stitch_crop_nets}
        stitch_sites = _crop_stitch_points(
            pcb, region_mm, list(stitch_crop_nets), layer_z,
            pitch_mm=stitch_pitch_mm)
        for site in stitch_sites:
            name_to_id = {n: i for i, n in net_names.items()}
            p = b.via_prop_for(name_to_id.get(site["net"]))
            if p is None:
                continue
            sx, sy = site["at"]
            p.AddCylinder([sx, sy, site["z_lo"]], [sx, sy, site["z_hi"]],
                          _DEFAULT_VIA_RADIUS_MM, priority=_PRIO_VIA)
            _share_disc(b, (sx, sy), _DEFAULT_VIA_RADIUS_MM)
            pair = f"{site['layer_lo']}<->{site['layer_hi']}"
            per = stitch_census.setdefault(site["net"], {})
            per[pair] = per.get(pair, 0) + 1
            n_stitch_vias += 1
        warnings.append(
            f"crop-edge stitching: {n_stitch_vias} model-only via barrel(s) "
            f"drawn along the region perimeter connecting same-net pours of "
            f"{sorted(set(s['net'] for s in stitch_sites)) or stitch_crop_nets} "
            f"at {stitch_pitch_mm} mm pitch — representing the out-of-crop "
            f"plane stitching the crop severed ("
            f"electric-wall convention). These vias do not exist on the "
            f"board.")
        # Issue SR-301 scope 3: a silently-empty stitch request is the
        # measured series-capacitor failure waiting to happen — say it LOUD,
        # but only when stitching is *applicable* (the net pours on ≥2
        # copper layers; a single-plane fixture has nothing to stitch and
        # zero is correct there). Measured on solar: only 4 of 23 barrels
        # were the load-bearing B.Cu↔In2 pairs; a dense perimeter can veto
        # down to zero.
        name_to_id = {n: i for i, n in net_names.items()}
        for net in stitch_crop_nets:
            nid = name_to_id.get(net)
            net_layers = {ly for z in pcb["zones"]
                          if z.net_id == nid and len(z.outline) >= 3
                          for ly in z.layers if ly in layer_z}
            if len(net_layers) >= 2 and not stitch_census.get(net):
                warnings.append(
                    f"crop-edge stitching requested for net {net!r} but ZERO "
                    f"barrel sites survived (no adjacent-layer pour overlap "
                    f"on the perimeter, or foreign copper vetoed every "
                    f"site) — the crop-severed return path is NOT being "
                    f"represented; expect series-capacitor S21 through this "
                    f"region (measured failure). Widen the "
                    f"region or reconsider the reference-net choice.")
    return n_stitch_vias, stitch_census


def _export_warnings(warnings: list, *, n_track_carves, n_track_carve_default,
                     fallback_clearance_mm, fallback_clearance_src, n_default_radius, n_vias,
                     n_default_clearance, n_antipads) -> None:
    """Stage 10 — the export-level warnings the counts imply."""
    if n_track_carves:
        warnings.append(
            f"{n_track_carves} track segment(s) sit inside a same-layer "
            f"foreign pour outline — carved an anti-track clearance strip "
            f"through the (outline-as-solid) pour for each"
            + (f"; {n_track_carve_default} used the fallback "
               f"{fallback_clearance_mm} mm clearance from the "
               f"{fallback_clearance_src} (pour had no connect_pads "
               f"clearance)" if n_track_carve_default else ""))
    if n_default_radius:
        warnings.append(
            f"{n_default_radius} of {n_vias} via(s) had no size/drill in the "
            f"board — modeled at the default {_DEFAULT_VIA_RADIUS_MM} mm radius"
        )
    if n_default_clearance:
        warnings.append(
            f"{n_default_clearance} of {n_antipads} via anti-pad(s) came from "
            f"pours with no (connect_pads (clearance …)) — carved at the "
            f"fallback {fallback_clearance_mm} mm clearance from the "
            f"{fallback_clearance_src}"
        )
    if n_antipads:
        warnings.append(
            "via anti-pads use each pour's own zone clearance; net-class / "
            "via-local clearance overrides aren't in the parse, so holes may "
            "be undersized where a netclass sets a larger clearance. Same-net "
            "pours connect solidly (thermal reliefs not modeled)."
        )


def _export_summary(*, net_metals, n_sub, n_traces, n_track_carves, n_pads_drawn, n_pad_carves,
                    n_pads_covered=0, n_via_pads_covered=0,
                    n_pours, pour_census, n_fill_islands, n_fill_vertices, pour_census_zones,
                    n_carve_hints, n_graphics, graphic_census, n_keepout_carves, keepout_census,
                    n_vias, n_stitch_vias, stitch_census, stitch_crop_nets, region_mm,
                    stitch_pitch_mm, via_radii, barrel_radii, n_via_pads, n_antipads, layer_z,
                    lossy_copper, use_debye, use_djordjevic, lossy_diel, dielectric_model,
                    copper_conductivity_s_per_m, loss_tangent, declared_tan_d, f_eval_hz,
                    df_band, n_poles, bbox_mm=None, bbox_source=None) -> dict:
    """Stage 11 — ``ExportedModel.summary``, key for key as it always was."""
    summary = {
        "metals": len(net_metals),
        "substrate_boxes": n_sub,
        # SR-2206: what the substrate was sized from (see _ExportInputs.bbox_source).
        "substrate_bbox": {"mm": ([round(v, 4) for v in bbox_mm] if bbox_mm else None),
                           "source": bbox_source},
        "traces": n_traces,
        "track_carves": n_track_carves,
        "pads_drawn": n_pads_drawn,
        "pads_covered": n_pads_covered,
        "pad_carves": n_pad_carves,
        "pour_polys": n_pours,
        # SR-712: which copper the pours are — and, in fill mode, how many
        # reconstruction primitives became mesh hints instead of geometry.
        "pour_geometry": {**pour_census,
                          "drawn_fill_islands": n_fill_islands,
                          "drawn_fill_vertices": n_fill_vertices,
                          "zones_drawn": pour_census_zones,
                          "carve_hints": n_carve_hints},
        "graphic_polys": n_graphics,
        "graphic_census": graphic_census,
        "keepout_carves": n_keepout_carves,
        "keepout_census": keepout_census,
        "vias": n_vias,
        "crop_stitch_vias": n_stitch_vias,
        "crop_stitch_census": stitch_census,
        "crop_stitch_pitch_mm": (stitch_pitch_mm if stitch_crop_nets
                                 and region_mm is not None else None),
        "via_radii_mm": sorted(set(via_radii)),          # pad (outer copper)
        "via_barrel_radii_mm": sorted(set(barrel_radii)),
        "via_pads": n_via_pads,
        "via_pads_covered": n_via_pads_covered,
        "via_antipads": n_antipads,
        "copper_layers": list(layer_z.keys()),
        "loss_model": {
            "copper": "ConductingSheet" if lossy_copper else "PEC",
            "dielectric": ("lossy (debye dispersive)" if use_debye
                           else "lossy (djordjevic-sarkar wideband debye)"
                           if use_djordjevic
                           else "lossy (constant kappa)" if lossy_diel
                           else "lossless"),
            "dielectric_model": (dielectric_model if lossy_diel else None),
            "copper_conductivity_s_per_m": copper_conductivity_s_per_m,
            "loss_tangent": loss_tangent,
            # SR-1182: what the board itself declared, whether or not it was
            # used — so a lossless verdict on a laminate board is legible as a
            # CHOICE rather than as an absence.
            "declared_loss_tangent": declared_tan_d,
            "f_eval_hz": f_eval_hz if lossy_diel else None,
            **({"df_band_hz": [df_band[0], df_band[1]], "n_poles": n_poles}
               if use_djordjevic else {}),
        },
    }
    return summary
