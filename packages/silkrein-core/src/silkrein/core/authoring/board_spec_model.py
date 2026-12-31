"""Spec dataclasses: keep-outs, mounting holes, fiducials, dielectric materials, stackup layers,
design rules, ``BoardSpec``.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from . import silk_references as _silk_references
from .outline_shape import Cutout, OutlineEdge

# --- spec dataclasses ------------------------------------------------------


@dataclass
class Keepout:
    """A declared region where copper must not go (issue SR-496).

    The only keep-out the emitter had was the switcher rule area, which
    deliberately keeps ``copperpour allowed`` — it bars victim *routing* from a
    switch node without deleting the ground return plane underneath. A PCB
    antenna needs the opposite: a meandered monopole only radiates if the
    ground plane STOPS before it, so flooding copper up to it kills the
    antenna. That single geometric constraint could not be stated at all.

    Defaults are the antenna case — everything barred except pads and
    footprints — because that is what declaring a keep-out in a spec means.
    ``allow_nets`` is what makes it usable: the antenna feed has to enter the
    region, everything else must not. Name the area anything but ``A`` or ``B``, which
    KiCad's rule language reads as the item under test.
    """
    name: str
    rect_mm: tuple[float, float, float, float]   # (x0, y0, x1, y1)
    layers: str = "all_copper"                   # or "F.Cu" / "F.Cu,B.Cu"; a spec may list them
    tracks: str = "not_allowed"
    vias: str = "not_allowed"
    pads: str = "allowed"
    copperpour: str = "not_allowed"
    footprints: str = "allowed"
    allow_nets: list[str] = field(default_factory=list)


@dataclass
class MountingHole:
    """A mechanical hole. NPTH (drilled, no copper) by default.

    ``pad_diameter_mm`` set + ``plated=True`` makes it a plated through-hole
    with an annular pad (e.g. a grounded standoff). NPTH holes land in the
    drill file but carry no net.

    ``keepout_diameter_mm`` is the circle round the hole that a screw head, a
    washer or a standoff covers: no other part, track, via or pour may be in it, on
    either side of the board. ``None`` (and a value equal to the hole) keeps
    nothing off beyond the hole itself.
    """
    at_mm: tuple[float, float]
    diameter_mm: float
    ref: Optional[str] = None  # silk ref; None → auto "MH<i>"
    plated: bool = False
    pad_diameter_mm: Optional[float] = None
    keepout_diameter_mm: float | None = None

    @property
    def copper_diameter_mm(self) -> float:
        """The hole itself: its drill, or the annular pad of a plated one."""
        return max(self.diameter_mm, (self.pad_diameter_mm or 0.0) if self.plated else 0.0)

    @property
    def has_keepout(self) -> bool:
        """Does the keep-out reach past the hole itself?"""
        return (self.keepout_diameter_mm or 0.0) > self.copper_diameter_mm

    @property
    def blocked_diameter_mm(self) -> float:
        """What nothing else may enter: the hole itself, or its keep-out."""
        return max(self.copper_diameter_mm, self.keepout_diameter_mm or 0.0)


@dataclass
class Fiducial:
    """An optical registration target for the pick-and-place line (SR-760).

    A bare copper dot with an oversized solder-mask opening and no net. The
    mask opening must clear the copper on every side so the camera sees a
    high-contrast disc against the mask, which is why it is expressed as a
    diameter here and emitted as a ``solder_mask_margin`` — 1 mm copper in a
    2 mm opening is the IPC-7351 "Level A" pairing KiCad's own
    ``Fiducial_1mm_Mask2mm`` uses.

    ``kind`` is ``"global"`` (board-level registration, three of them) or
    ``"local"`` (one beside a fine-pitch part, correcting for local stretch);
    ``owner`` names the part a local one serves.
    """
    at_mm: tuple[float, float]
    ref: str | None = None  # silk ref; None → auto "FID<i>"
    copper_dia_mm: float = 1.0
    mask_dia_mm: float = 2.0
    kind: str = "global"
    owner: str | None = None


# --- SR-92 session 4: dielectric material presets (Dk / Df / fit frequency) ---
#
# Named laminates the agent can request by ``material=`` instead of typing the
# Dk/Df pair. Values are the manufacturer-published nominals:
#   * FR4          — the generic epoxy-glass value the whole repo (and
#                    solar_charger) already uses: εr 4.5, tan δ 0.02 @ 1 GHz.
#   * Rogers4350B  — RO4350B laminate: process εr 3.48, tan δ 0.0037 @ 10 GHz.
#   * Megtron6     — Panasonic R-5775 low-loss: εr 3.4, tan δ 0.002 @ 10 GHz.
# ``f0_hz`` is the datasheet characterization frequency (used as the default
# fit point for the Debye single-pole surfacing helper). Explicit
# ``epsilon_r`` / ``loss_tangent`` on a StackupLayer always win over the preset.
_MATERIALS: dict[str, dict] = {
    "FR4":         {"epsilon_r": 4.5,  "loss_tangent": 0.02,   "f0_hz": 1.0e9},
    "Rogers4350B": {"epsilon_r": 3.48, "loss_tangent": 0.0037, "f0_hz": 1.0e10},
    "Megtron6":    {"epsilon_r": 3.4,  "loss_tangent": 0.002,  "f0_hz": 1.0e10},
    # SR-92 session 5 — broader library, manufacturer-published nominals:
    #   * RO4003C   — Rogers hydrocarbon-ceramic: process εr 3.38,
    #                 tan δ 0.0027 @ 10 GHz (the RO4350B's non-UL sibling).
    #   * RT5880    — Rogers RT/duroid 5880 PTFE-glass: εr 2.20,
    #                 tan δ 0.0009 @ 10 GHz (the classic microwave laminate).
    #   * Isola370HR— high-Tg FR4 replacement: εr 4.04, tan δ 0.021 @ 1 GHz
    #                 (drop-in FR4-class process; better thermal reliability).
    "RO4003C":     {"epsilon_r": 3.38, "loss_tangent": 0.0027, "f0_hz": 1.0e10},
    "RT5880":      {"epsilon_r": 2.20, "loss_tangent": 0.0009, "f0_hz": 1.0e10},
    "Isola370HR":  {"epsilon_r": 4.04, "loss_tangent": 0.021,  "f0_hz": 1.0e9},
    #   * Polyimide — flex core (adhesiveless PI). εr 3.3: JLCPCB's figure for
    #                 its PI core (jlcpcb.com/capabilities/flex-pcb-capabilities),
    #                 between the 3.4 @ 1 MHz and 3.2 @ 10 GHz DuPont publishes
    #                 for Pyralux AP; tan δ 0.003 is AP's 10 GHz figure (0.002
    #                 at 1 MHz). Adhesive-based laminates are lossier: pass the
    #                 fab's own pair when it gives one.
    "Polyimide":   {"epsilon_r": 3.3,  "loss_tangent": 0.003,  "f0_hz": 1.0e10},
}


def resolve_material(material: Optional[str]) -> Optional[dict]:
    """Look up a named laminate's ``{epsilon_r, loss_tangent, f0_hz}`` preset;
    ``None`` for an unknown / unset material name."""
    if material is None:
        return None
    return _MATERIALS.get(material)


@dataclass
class StackupLayer:
    """One physical layer in the board stackup, top-to-bottom.

    Mirrors :class:`kicad_mcp.analysis.impedance.StackLayer` so an emitted
    ``(stackup …)`` block round-trips through ``parse_stackup``. Dielectric
    layers MUST carry ``epsilon_r`` (that's how ``parse_stackup`` classifies
    them) — either explicitly or resolved from a named ``material`` preset in
    :data:`_MATERIALS` (``material="Rogers4350B"`` fills εr/tan δ at
    construction; an explicit ``epsilon_r``/``loss_tangent`` always wins).

    ``copper_weight_oz`` (SR-92 session 3, copper layers only): when set, the
    layer's emitted thickness is derived from the weight
    (``0.035 mm × oz`` — 1 oz ⇒ 0.035, 2 oz ⇒ 0.07, 0.5 oz ⇒ 0.0175) at
    resolve time, overriding ``thickness_mm``. ``None`` keeps the explicit
    thickness (back-compat: every existing spec resolves unchanged).
    """
    name: str            # "F.Cu" | "In1.Cu" | "dielectric 1" | "B.Cu" ...
    kind: str            # "copper" | "dielectric"
    thickness_mm: float
    material: Optional[str] = None       # "FR4" for dielectrics
    epsilon_r: Optional[float] = None    # dielectric only — REQUIRED for dielectrics
    loss_tangent: Optional[float] = None
    dielectric_type: str = "core"        # "core" | "prepreg" (dielectric only)
    copper_weight_oz: Optional[float] = None  # copper only; None ⇒ thickness_mm

    def __post_init__(self) -> None:
        # Surface a named dielectric material's Dk/Df onto empty fields. Only
        # fills ``None`` fields, so every existing spec (which carries its own
        # εr/tan δ) is byte-identical; copper layers carry no material preset.
        if self.kind == "dielectric":
            preset = _MATERIALS.get(self.material) if self.material else None
            if preset is not None:
                if self.epsilon_r is None:
                    self.epsilon_r = preset["epsilon_r"]
                if self.loss_tangent is None:
                    self.loss_tangent = preset["loss_tangent"]


@dataclass
class DesignRules:
    """Design-rule geometry. ``min_*`` are the manufacturability floors;
    ``default_*`` are the geometry actually emitted into the Default net class
    (what the autorouter routes with). All ``None`` ⇒ inherit the fab profile.
    """
    min_track_width_mm: Optional[float] = None
    min_clearance_mm: Optional[float] = None
    min_via_diameter_mm: Optional[float] = None
    min_via_drill_mm: Optional[float] = None
    min_annular_ring_mm: Optional[float] = None
    min_hole_mm: Optional[float] = None
    min_hole_to_hole_mm: float | None = None   # SR-1255
    min_hole_clearance_mm: float | None = None  # SR-1455 copper → hole edge
    default_track_width_mm: Optional[float] = None
    default_clearance_mm: Optional[float] = None
    default_via_diameter_mm: Optional[float] = None
    default_via_drill_mm: Optional[float] = None


@dataclass
class BoardSpec:
    """Board-level configuration attached to a ``CircuitSpec``.

    ``layers`` — copper layer count (even, 2-32; per-fab ceilings enforced by
        the profile).
    ``size_mm`` — explicit (w, h) rectangular outline; ``None`` keeps the
        existing bounding-box-around-parts behavior.
    ``outline_polygon`` — explicit list of ``(x, y)`` vertices for a
        non-rectangular Edge.Cuts outline; wins over ``size_mm`` when set.
        In a spec an item may also be an arc, and ``corner_radius_mm`` rounds
        every corner (of ``size_mm`` too); this field then holds the shape as
        straight sides and ``outline_edges`` the exact lines and arcs that are
        drawn (:mod:`.outline_shape`). ``None`` there: straight sides as given.
    ``cutouts`` — holes milled through the board: no part, copper or via there.
    ``origin_mm`` — top-left of the explicit rect.
    ``mounting_holes`` — mechanical holes.
    ``fiducials`` — optical registration targets for the pick-and-place line
    (SR-760). Usually left empty and auto-placed by ``build_project(
    fiducials=True)``; declare them here to pin exact coordinates.
    ``keepouts`` — declared copper keep-out regions (SR-496); needed for an
    on-board PCB antenna, where the ground plane must STOP before the
    radiator.
    ``stackup`` — explicit layer stack; ``None`` ⇒ derive from fab profile.
    ``fab_stackup`` — (SR-2553) the NAME of one of the fab profile's published
        stackups (``list_fab_profiles`` → ``offered_stackups``), e.g.
        ``"JLC04161H-7628"``. Builds that entry instead of the profile's
        default. ``None`` ⇒ the default; an explicit ``stackup`` list wins.
    ``design_rules`` — ``None`` ⇒ inherit fab profile floors + defaults.
    ``fab_profile`` — key into :data:`FAB_PROFILES`; ``None`` ⇒ ``generic_2layer``.
        A fab's name (``"jlcpcb"``) is resolved at parse to its profile for
        ``layers`` (:mod:`.fab_profile_name`); ``fab_profile_requested`` keeps it.
    ``impedance_targets`` — per-net controlled-impedance intent. Each entry is
        ``{"net", "z0", "width_mm"?, "layer"?, "pad_width_mm"?,
        "taper_len_mm"?}``. ``impedance_solve`` says what is solved to hit
        each ``z0``; SR-544 additionally carries
        the width into the emitted net class (so Freerouting routes it) and
        into a ``.kicad_dru`` ``track_width`` constraint (so KiCad's DRC
        enforces it). Before SR-544 the width was consumed here and dropped —
        a declared 50 Ω net came back routed at the 0.25 mm default.

        ``pad_width_mm`` / ``taper_len_mm`` (SR-546) declare the neck-down at a
        fine-pitch pad escape: an impedance width on a thin 2-layer stackup is
        routinely wider than the pad pitch of the part it connects to (0.90 mm
        against a 0.65 mm pitch), so the correct geometry is narrow at the pad
        and widening once clear. The neck becomes the ``min`` of the DRU width
        constraint so a legal escape isn't flagged. Omit ``pad_width_mm`` and
        it is derived from the connected pad's own size where the footprint
        has known geometry.

        ``impedance_solve: "width"`` (SR-2555; the default since #831) keeps the
        stackup as published and solves each single-ended target's WIDTH, no
        narrower than the fab's track floor; ``width_mm`` is then not used (the
        build says so) and a target that cannot be met is reported, not clamped
        (:mod:`.impedance_width`). ``"height"`` holds ``width_mm`` and back-solves
        the dielectric heights, which leaves a custom stackup (#704).

        A DIFFERENTIAL entry is ``{"netclass" | "pair": [P, N], "zdiff",
        "gap_mm"?, "width_mm"?, "solve"?: "width" | "gap", "layer"?}`` (SR-2641).
        With ``impedance_solve: "width"`` it is solved on the held stackup by
        :mod:`.diff_pair_held` (SR-2555): the gap is held at ``gap_mm``, else at
        the fab's minimum clearance rounded up to 0.025 mm, and the width
        solved; a width under the track floor widens a gap the caller did not
        give and is otherwise refused. ``width_mm`` without ``gap_mm`` (or
        ``solve: "gap"``) holds the width and solves the gap, no tighter than
        the clearance floor. A refused target leaves the class its template
        geometry and writes no rule. With ``"height"`` the pair's width is
        solved at the class gap on the back-solved stackup, as before.
        ``max_uncoupled_mm`` / ``max_skew_mm`` in the entry replace the limits
        the pair's DRC rules carry (:mod:`.diff_pair_coupling`, #687).

    ``ground_pour`` — (#163) ``None`` ⇒ ``build_project``'s default: a 2-layer
        board gets its ground net poured on ``B.Cu``, a board with more layers
        gets no pour. ``false`` opts out; ``true`` asks for the ground plane(s)
        on any layer count (what ``generate_pours=True`` does). The keyword
        wins over this field.

    SR-92 sessions 2-3 knobs (all ``None`` ⇒ byte-identical legacy behavior):

    ``target_thickness_mm`` — re-derive the dielectric heights of the resolved
        stackup (explicit or profile default) so the finished-board total hits
        this target: proportional, symmetry-preserving scaling with a
        0.05 mm per-dielectric floor. Infeasible targets raise at parse time
        with the feasible minimum in the message.
    ``copper_weight_oz`` / ``inner_copper_weight_oz`` — board-level copper
        weights (the two knobs fabs actually quote: outer + inner). They
        resolve onto each copper ``StackupLayer`` that doesn't carry its own
        ``copper_weight_oz``; ``inner_copper_weight_oz`` falls back to
        ``copper_weight_oz``, and both fall back to the layer's explicit
        thickness (0.035 mm = 1 oz in every default stack).
    """
    layers: int = 2
    size_mm: Optional[tuple[float, float]] = None
    outline_polygon: Optional[list[tuple[float, float]]] = None
    outline_edges: list[OutlineEdge] | None = None
    cutouts: list[Cutout] = field(default_factory=list)
    origin_mm: tuple[float, float] = (0.0, 0.0)
    mounting_holes: list[MountingHole] = field(default_factory=list)
    fiducials: list[Fiducial] = field(default_factory=list)
    keepouts: list[Keepout] = field(default_factory=list)
    stackup: Optional[list[StackupLayer]] = None
    fab_stackup: str | None = None
    design_rules: Optional[DesignRules] = None
    fab_profile: Optional[str] = None
    controlled_impedance: bool = False
    impedance_targets: list[dict] = field(default_factory=list)
    target_thickness_mm: Optional[float] = None
    copper_weight_oz: Optional[float] = None
    inner_copper_weight_oz: Optional[float] = None

    # SR-92 session 4: fab-finish knobs (defaults reproduce the legacy emit —
    # ``copper_finish "None"`` + 0.01 mm solder mask — so board-carrying specs
    # stay byte-identical until the agent asks for a finish/thickness).
    #   ``surface_finish`` — KiCad copper-finish string ("ENIG", "HASL",
    #       "OSP", "None", …); emitted verbatim as ``(copper_finish "<v>")``.
    #   ``mask_thickness_mm`` — F/B solder-mask thickness emitted into the
    #       stackup mask layers.
    surface_finish: str = "None"
    mask_thickness_mm: float = 0.01
    # SR-3120: the solder mask's dielectric constant. Setting it DECLARES the
    # mask (thickness ``mask_thickness_mm`` over the copper,
    # ``mask_over_laminate_mm`` over the bare laminate when that differs): it is
    # written into the stackup's mask layers, and every outer-layer impedance
    # is then read and solved under it. ``None`` on a board whose stackup is a
    # fab-catalog entry takes the mask that fab publishes; ``None`` anywhere
    # else leaves the mask undeclared and the outer layers read as bare copper
    # (:mod:`.board_spec_mask`).
    mask_epsilon_r: float | None = None
    mask_over_laminate_mm: float | None = None

    # SR-352: board density / technology class. One of
    # :data:`PASSIVE_DENSITY_LEVELS` ("A" | "B" | "C", the IPC-2222
    # producibility levels: A = general/most-producible, B = moderate — the
    # repo's historical defaults, C = high density). Drives the default
    # passive package sizes the authoring layer picks
    # (:data:`PASSIVE_DENSITY_POLICY`) and is validated against the fab
    # profile's assembly + clearance floors in :func:`validate_against_fab`.
    # ``None`` ⇒ no density policy: the legacy per-class defaults, and every
    # existing spec emits byte-identically.
    density: Optional[str] = None

    # SR-2564: put each decoupler whose ``decouples`` names a ball of an
    # area-array part on B.Cu under that ball (``authoring.pcb.decap_underside``).
    # A single cap can ask the same with its own ``"layer": "B.Cu"``.
    backside_decouplers: bool = False
    # SR-2947: "ref_order" | "pitch_first" — see ``BoardPlacerConfig``.
    backside_decoupler_plan: str = "ref_order"
    # #163: the ground pour ``build_project`` adds. ``None`` = the default (a
    # 2-layer board gets its ground net poured on B.Cu; more layers: no pour
    # unless asked), ``False`` = no pour, ``True`` = ``generate_pours=True``.
    # An explicit ``generate_pours`` keyword wins over it.
    ground_pour: bool | None = None
    # SR-2555: "width" (default, #831) | "height" — see ``impedance_targets``.
    impedance_solve: str = "width"
    # SR-3112: did the spec write ``layers``, and did ``recommend_stackup`` pick
    # ``fab_stackup`` (``"recommended"``)? Read by ``stackup_decision``; neither
    # changes a layer of the board.
    layers_declared: bool = True
    stackup_source: str | None = None
    # #499: what the spec wrote as ``fab_profile`` when it was a fab's name
    # (``"jlcpcb"``) that resolved to the ``fab_profile`` key above.
    fab_profile_requested: str | None = None
    # #968: a tolerance corner of the antenna gate that fails, or was not run, refuses the
    # board. Recorded in the project file (``antenna_corners``); no byte of the board.
    enforce_antenna_corners: bool = False

    # #1153: where the references are printed (:mod:`.silk_references`).
    silk_references: str = _silk_references.DEFAULT
