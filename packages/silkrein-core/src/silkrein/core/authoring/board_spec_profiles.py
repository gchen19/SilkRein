"""Capability models: ``FabProfile`` and the electrical-test (DFT) ``TestProfile`` table.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .board_spec_model import (
    StackupLayer,
)
from .fab_capabilities import FabCapabilities

# --- fab capability profiles ----------------------------------------------


@dataclass
class FabProfile:
    """A manufacturer's capability set: floors + default stackups.

    The built-in ones are read from ``fab_data/*.toml`` (:mod:`.fab_profile_data`).

    ``default_stackups`` is keyed by layer count; values are the physical
    stack to emit when the BoardSpec doesn't supply its own.
    """
    key: str
    display_name: str
    supported_layers: tuple[int, ...]
    min_track_width_mm: float
    min_clearance_mm: float
    min_via_diameter_mm: float
    min_via_drill_mm: float
    min_annular_ring_mm: float
    min_hole_mm: float
    copper_weight_oz: float
    controlled_impedance: bool
    # Emitted Default-class geometry (>= the floors above).
    default_track_width_mm: float
    default_clearance_mm: float
    default_via_diameter_mm: float
    default_via_drill_mm: float
    # HDI / laser-microvia capability (None ⇒ the process does NOT support microvias,
    # so the via-in-pad escape must stay a standard via). A microvia is a single
    # adjacent-layer-pair laser via whose drill is below the mechanical minimum.
    min_microvia_diameter_mm: Optional[float] = None
    min_microvia_drill_mm: Optional[float] = None
    # Silkscreen legibility floors (issue SR-67 — the post-route silk ladder).
    # The ladder may shrink silk text toward these but NEVER below: text height
    # (KiCad font size), stroke (font thickness), and the silk-to-silk clearance
    # its candidate-acceptance test enforces. 0.8 mm height / 0.15 mm stroke is
    # the default for a fab with no figure of its own. JLCPCB's is 1.0 mm (#832):
    # it calls shorter characters unidentifiable.
    # SR-1255: drill-to-drill floor (edge to edge). KiCad's built-in default is
    # 0.25 mm; JLCPCB lists 0.5 mm via-to-via / hole-to-hole. A stamped via
    # field that ignores it drills holes 0.118 mm apart and DRC, without the
    # rule in the project file, only warns.
    min_hole_to_hole_mm: float = 0.25
    # #832: the drill-to-drill rule of a via, where the profile builds vias closer
    # than the holes of component pads. ``None`` = the figure above is for every hole.
    via_hole_to_hole_rule_mm: float | None = None
    # SR-1455: copper-to-HOLE-edge clearance (KiCad Board Setup "hole clearance",
    # ``rules.min_hole_clearance``). KiCad enforces 0.25 mm whether or not the
    # project writes the key; KRT ≤ 0.22 only honours it when the project
    # DECLARES it and otherwise falls back to a 0.20 mm fab floor — so an
    # undeclared board routes into a 0.05 mm band KiCad then flags
    # (tps61235 ×3, adp5052 ×16, tps65263 ×4 under ``--escalation board``).
    # Declaring KiCad's own default changes nothing for KiCad and everything
    # for the router.
    min_hole_clearance_mm: float = 0.25
    # SR-2550: the copper-to-hole distance the FAB publishes, as opposed to the
    # rule above that the build emits (KiCad's 0.25 mm default on every
    # profile). ``None`` = no published number recorded. SR-2956: a build writes
    # it as a via-only ``hole_clearance`` rule in the routing ``.kicad_dru``
    # (authoring/via_hole_rule.py); the board-wide rule stays. A spec sets
    # every hole's rule itself with ``board.design_rules.min_hole_clearance_mm``.
    min_hole_clearance_floor_mm: float | None = None
    # #548: the smallest plated hole in a FOOTPRINT'S PAD the fab drills at its
    # standard price, where that is under ``min_hole_mm`` (which also sizes the
    # router's vias). ``None`` = no separate figure recorded. A build writes it
    # as a pad-only ``hole_size`` rule (authoring/pad_hole_rule.py).
    min_pad_hole_mm: float | None = None
    # #689: the smallest via ring the FAB publishes, as opposed to
    # ``min_annular_ring_mm``, which is the DRC rule a build emits. ``None`` = no
    # separate figure recorded. Read by the scan of a written board only
    # (authoring/routed_copper_scan.py); what a build emits does not follow it.
    min_via_annular_ring_floor_mm: float | None = None
    # #832: the smallest copper ring round a COMPONENT hole, where the fab asks more
    # for it than for a via. ``None`` = no separate figure recorded. A build writes it
    # as a pad-only ``annular_width`` rule (authoring/component_hole_rule.py).
    min_pth_annular_ring_mm: float | None = None
    # #832: a component hole's edge to a track, likewise, as a pad-only
    # ``hole_clearance`` rule; ``min_hole_clearance_mm`` stays the rule for the rest.
    min_pth_hole_to_track_mm: float | None = None
    min_silk_text_height_mm: float = 0.8
    # #971: a build draws its silkscreen text at this or more only where the fab file
    # states it (authoring/silk_stroke.py); this default is nobody's figure.
    min_silk_stroke_mm: float = 0.15
    min_silk_clearance_mm: float = 0.15
    # SR-92 session 5 — per-fab surface-finish rules. KiCad ``copper_finish``
    # strings the process actually offers; empty tuple = unrestricted (the
    # generic profile, or a profile written before this field existed).
    # ``"None"`` (the legacy default emit) is ALWAYS accepted — it states no
    # finish requirement, so validation can't fail a spec that never asked.
    supported_finishes: tuple[str, ...] = ()
    # --- HDI / advanced-technology capability (issue SR-371) ------------------
    # ``supports_via_in_pad`` — the process can plate/fill a via landed inside a
    # component pad (resin-filled + capped, or a filled microvia). Standard-tier
    # FR4 cannot; HDI can. ``min_component_size_metric`` — the SMALLEST imperial
    # passive package the fab's ASSEMBLY line can place (distinct from the copper
    # floors: it is an assembler capability, not a laminate one). ``None`` ⇒ the
    # profile makes no assembly claim (bare board fab, or written before this
    # field). Consumed by the min-passive assembly check tracked in SR-352 so a
    # board using 01005 (0.10 mm inter-pad gap) can find a profile that both
    # etches the gap AND places the part.
    supports_via_in_pad: bool = False
    min_component_size_metric: Optional[str] = None
    # --- laminate thickness floor (issue SR-493) ------------------------------
    # The thinnest FINISHED board the process laminates. Rigid FR4 is not made
    # arbitrarily thin: 0.4 mm is the thinnest 2-layer commonly offered
    # (JLCPCB's thinnest), and 0.6 mm is the practical floor most fabs
    # recommend for a board that has to survive depanelling and assembly.
    # This matters because ``controlled_impedance`` back-solves the DIELECTRIC
    # HEIGHTS to hit each target Z0 — nothing else bounds the result, so a
    # plausible request (50 Ω at 0.4 mm width on 2 layers) is satisfied by
    # deleting the board down to 0.31 mm. Re-verify per fab like the copper and
    # silk floors above.
    min_board_thickness_mm: float = 0.4
    # --- assembly registration: fiducials (issue SR-760, epic SR-758) -----------
    # What the assembler's vision system needs to find the board. These are
    # assembly-line capabilities, not laminate ones, and they are the first
    # fields here that a *placement* consults rather than only a validator.
    #   ``min_global_fiducials`` — three is the universal floor (two fix
    #       translation + rotation but leave scale/skew unresolved).
    #   ``fiducial_copper_dia_mm`` / ``fiducial_mask_dia_mm`` — the IPC-7351
    #       "Level A" 1 mm dot in a 2 mm opening. The mask must clear the
    #       copper on every side or the camera loses contrast.
    #   ``fiducial_edge_clearance_mm`` — dot centre to board edge. Below ~3 mm
    #       the conveyor's edge rails and the router's break-out tolerance eat
    #       the target. A panel's fiducials sit at the published distance too.
    #   ``fiducial_copper_clearance_mm`` — clear copper/silk annulus OUTSIDE
    #       the mask opening; other copper inside it destroys the contrast the
    #       whole feature exists to provide.
    #   ``local_fiducial_pitch_mm`` — pad pitch at or below which a part wants
    #       its own local fiducial (0.5 mm ⇒ the 0.4/0.5 mm QFN/QFP class).
    #   ``local_fiducial_radius_mm`` — how near a local fiducial must sit to
    #       count as serving that part.
    min_global_fiducials: int = 3
    fiducial_copper_dia_mm: float = 1.0
    fiducial_mask_dia_mm: float = 2.0
    fiducial_edge_clearance_mm: float = 3.0
    fiducial_copper_clearance_mm: float = 0.5
    local_fiducial_pitch_mm: float = 0.5
    local_fiducial_radius_mm: float = 15.0
    # --- stencil / paste + tombstoning (issue SR-763, epic SR-758) --------------
    # These are ASSEMBLY-house knobs, not laminate ones — they hang here for
    # the same reason the silk floors and the component-size floor do: the
    # numbers are per-vendor and ``validate_against_fab`` is the gate. Consumed
    # by :mod:`kicad_mcp.analysis.stencil`.
    #
    # ``stencil_thickness_mm`` — the laser-cut foil the assembler runs by
    # default. 0.12 mm (~5 mil) is the near-universal default for mixed
    # 0402/QFN boards; every ratio below scales with it.
    # ``min_stencil_area_ratio`` / ``min_stencil_aspect_ratio`` — IPC-7525B
    # paste-release floors: area ratio (opening area / aperture-wall area)
    # >= 0.66 and aspect ratio (narrow dimension / foil thickness) >= 1.5.
    # Below those the brick's adhesion to the aperture wall beats its adhesion
    # to the pad and the print starves.
    # ``max_paste_expansion_mm`` / ``min_paste_reduction_ratio`` — the IPC-7525
    # aperture band: 1:1 down to about -10 %, never positive (positive prints
    # paste past the land onto mask/laminate). Same band the footprint-library
    # check enforces in ``footprints.validate.find_mask_paste_issues``.
    # ``window_pane_*`` — a single aperture over a big exposed/thermal pad
    # deposits far more paste than the joint needs; IPC-7525B breaks it into a
    # grid targeting 50-80 % coverage. 4 mm2 (a 2x2 mm EP) is the trigger and
    # 1.5 mm the largest single window.
    # ``tombstone_*`` — the small-passive reflow-lift model: which packages are
    # light enough to be pulled upright (0402 and below), what counts as a
    # "thin" trace on the light end, and how much paste-volume skew across the
    # two lands is tolerable.
    stencil_thickness_mm: float = 0.12
    min_stencil_area_ratio: float = 0.66
    min_stencil_aspect_ratio: float = 1.5
    max_paste_expansion_mm: float = 0.0
    min_paste_reduction_ratio: float = -0.10
    window_pane_min_area_mm2: float = 4.0
    window_pane_max_aperture_mm: float = 1.5
    window_pane_coverage: float = 0.65
    tombstone_max_package: str = "0402"
    tombstone_thin_copper_mm: float = 0.3
    tombstone_max_paste_skew: float = 0.20
    # --- electrical test capability (issue SR-761) -----------------------------
    # Which entries of :data:`TEST_PROFILES` this fab's test house actually
    # offers, and which one it runs when the caller doesn't say. An EMPTY
    # ``test_methods`` means "makes no claim" — every method resolves, which is
    # what every profile written before this field does. The *geometry* of a
    # method (probe diameter, pitch floor, single-sided fixture) lives on the
    # TestProfile, not here: two fabs offering bed-of-nails have the same
    # probe physics, they differ in whether they offer it at all.
    test_methods: tuple[str, ...] = ()
    default_test_method: str = "flying_probe"
    # --- panelization minimums (issue SR-759) ---------------------------------
    # An assembly panel is a fab-side artifact, so every number that bounds one
    # is a FAB capability, not a board choice — which is why they hang here and
    # not in a global config. Defaults below are the conservative generic-FR4
    # ones; the JLC/PCBWay floor dicts override them with published values.
    #   ``min_panel_rail_mm``      — narrowest solid rail the line's conveyor
    #       clamps / the depanel router can hold. Below it the panel flexes and
    #       parts shake off, so a sub-minimum rail is REFUSED at panel-spec
    #       parse rather than discovered at fab.
    #   ``min_panel_gap_mm``       — narrowest routed street between boards
    #       (the depanel router bit's diameter plus its tolerance).
    #   ``min_panel_tab_mm``       — shortest break tab that survives handling.
    #   ``min_panel_edge_clearance_mm`` — copper / component keep-out from any
    #       panel or board edge.
    #   ``vscore_min_board_thickness_mm`` / ``vscore_max_board_thickness_mm``
    #       — the finished-thickness window a V-score blade can cut. Outside it
    #       the method must be mouse-bites.
    #   ``mouse_bite_hole_mm`` / ``mouse_bite_pitch_mm`` — default perforation
    #       geometry (overridable per panel spec).
    #   ``panel_tooling_hole_mm``  — the rail tooling/locating hole the
    #       assembly line's fixture pins expect (1/8" is the de-facto standard).
    #   ``max_panel_size_mm``      — largest panel the process accepts;
    #       ``None`` ⇒ the profile makes no claim.
    min_panel_rail_mm: float = 3.0
    min_panel_gap_mm: float = 1.6
    min_panel_tab_mm: float = 3.0
    min_panel_edge_clearance_mm: float = 0.3
    vscore_min_board_thickness_mm: float = 0.6
    vscore_max_board_thickness_mm: float = 3.2
    mouse_bite_hole_mm: float = 0.5
    mouse_bite_pitch_mm: float = 1.0
    # 1/8" (3.175 mm) is the de-facto locating-pin size, but it does not fit
    # the generic profile's 3 mm minimum rail with clearance either side, so the
    # unconstrained default is the largest hole a minimum rail can hold. Fabs
    # with a 5 mm minimum rail override it back to 3.175 in their floor dict.
    panel_tooling_hole_mm: float = 2.0
    max_panel_size_mm: tuple[float, float] | None = None
    default_stackups: dict[int, list[StackupLayer]] = field(default_factory=dict)
    # --- the fab's PUBLISHED stackups (SR-2553) --------------------------------
    # Names into ``analysis/data/fab_stackups.json`` (loader:
    # :mod:`fab_stackup_catalog`), keyed by copper layer count.
    # ``offered_stackups`` is what ``validate_against_fab`` compares a board
    # with and what ``list_fab_profiles`` prints; ``default_stackup_names``
    # names the entry ``default_stackups[n]`` was built from. A count with no
    # name here still resolves — to the generic table — and the build result
    # then says ``source: "generic"`` instead of naming a fab stackup.
    offered_stackups: dict[int, tuple[str, ...]] = field(default_factory=dict)
    default_stackup_names: dict[int, str] = field(default_factory=dict)
    # SR-2556: does this profile claim to be a real fab? A fab-named profile
    # with no published stackup for a layer count still emits the generic
    # table, and ``validate_against_fab`` warns about it; the generic profile
    # names no fab, so there is no published table for it to have missed.
    names_a_fab: bool = True
    @property
    def board_hole_to_hole_mm(self) -> float:
        """KiCad's one board-wide ``min_hole_to_hole``. A larger distance between pad
        holes is then a pad-only rule (authoring/component_hole_rule.py)."""
        return self.via_hole_to_hole_rule_mm or self.min_hole_to_hole_mm

    # Every figure with its published value, design default, page and date
    # (:mod:`.fab_capabilities`). The attributes above are what a build emits,
    # but for the ``_floor`` ones and ``min_via_drill_mm``, which are published.
    # ``None`` for a profile made in code.
    capabilities: FabCapabilities | None = field(default=None, compare=False, repr=False)


# --- electrical-test (DFT) profiles ----------------------------------------


@dataclass(frozen=True)
class TestProfile:
    """What one electrical-test process can physically reach on a board.

    Every field is a probe-access capability, and every DFT verdict is derived
    from these numbers — swap the numbers and the verdict changes, which is the
    point (issue SR-761: "profile-driven, not one hardcoded rule").

    ``probe_diameter_mm`` — the probe tip (flying) or receptacle body
        (bed-of-nails) diameter. Sets how much bare space a probe needs.
    ``min_test_point_diameter_mm`` — the smallest pad the process will reliably
        land on. A test pad narrower than this is flagged.
    ``min_test_point_pitch_mm`` — centre-to-centre floor between two probed
        points. Below it the fixture (or the two flying heads) cannot be built.
    ``probe_keepout_mm`` — bare clearance the probe body needs around the
        landing point, used for the tall-neighbour shadow check.
    ``max_neighbour_height_mm`` — the tallest component the probe can stand
        beside within ``probe_keepout_mm``. A taller neighbour shadows the
        point: the ICT pressure plate rests on it, or the flying head fouls it.
    ``can_probe_via`` — an exposed (untented) via counts as a probe target.
        True for flying probe (it routinely lands on vias and lead fillets);
        false for bed-of-nails, which wants a dedicated pad under the nail.
    ``can_probe_component_pad`` — likewise for an exposed component pad.
    ``single_side_fixture`` — the fixture probes ONE side only, so test points
        split across both sides are a defect (a double-sided ICT needs a
        clamshell fixture, which is a different, costlier process).
    ``preferred_side`` — the copper side test points should be gathered on when
        ``single_side_fixture``; advisory otherwise.
    """
    __test__ = False   # not a pytest test class despite the Test* name

    key: str
    display_name: str
    probe_diameter_mm: float
    min_test_point_diameter_mm: float
    min_test_point_pitch_mm: float
    probe_keepout_mm: float
    max_neighbour_height_mm: float
    can_probe_via: bool
    can_probe_component_pad: bool
    single_side_fixture: bool
    preferred_side: str = "B.Cu"

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "display_name": self.display_name,
            "probe_diameter_mm": self.probe_diameter_mm,
            "min_test_point_diameter_mm": self.min_test_point_diameter_mm,
            "min_test_point_pitch_mm": self.min_test_point_pitch_mm,
            "probe_keepout_mm": self.probe_keepout_mm,
            "max_neighbour_height_mm": self.max_neighbour_height_mm,
            "can_probe_via": self.can_probe_via,
            "can_probe_component_pad": self.can_probe_component_pad,
            "single_side_fixture": self.single_side_fixture,
            "preferred_side": self.preferred_side,
        }


#: Named electrical-test processes. Numbers are the widely-published capability
#: envelopes of the two processes a prototype/low-volume PCBA house offers; like
#: the copper floors above they are conservative catalog values, NOT a
#: live-verified quote — re-verify against the test house before trusting the
#: tightest geometry.
#:
#: * ``flying_probe`` — moving-head testers (Takaya APT / SPEA 4060 class). No
#:   fixture, so both board sides are reachable and the heads land on vias and
#:   exposed pads, not just dedicated test pads. Tip geometry is what bounds it:
#:   ~0.1 mm tips, a ~0.4 mm landing target, and a ~0.5 mm floor on how close
#:   two simultaneously-down heads can sit.
#: * ``bed_of_nails`` — a drilled ICT fixture of spring probes. The standard
#:   receptacle is 100 mil (2.54 mm) with 75 mil / 50 mil (1.905 / 1.27 mm)
#:   available, so 1.27 mm is the practical centre floor; the receptacle body is
#:   ~0.9 mm, which is also the recommended minimum landing pad (~35 mil).
#:   Vias are usually tented and are not a supported target. One drilled plate
#:   probes ONE side — double-sided access means a clamshell fixture, a
#:   different process — so points split across sides are a defect here.
TEST_PROFILES: dict[str, TestProfile] = {
    "flying_probe": TestProfile(
        key="flying_probe",
        display_name="Flying probe (moving-head, fixtureless, dual-sided)",
        probe_diameter_mm=0.10,
        min_test_point_diameter_mm=0.40,
        min_test_point_pitch_mm=0.50,
        probe_keepout_mm=0.60,
        max_neighbour_height_mm=8.0,
        can_probe_via=True,
        can_probe_component_pad=True,
        single_side_fixture=False,
        preferred_side="F.Cu",
    ),
    "bed_of_nails": TestProfile(
        key="bed_of_nails",
        display_name="Bed-of-nails ICT fixture (spring probes, single-sided)",
        probe_diameter_mm=0.90,
        min_test_point_diameter_mm=0.90,
        min_test_point_pitch_mm=1.27,
        probe_keepout_mm=1.27,
        max_neighbour_height_mm=3.0,
        can_probe_via=False,
        can_probe_component_pad=False,
        single_side_fixture=True,
        preferred_side="B.Cu",
    ),
}

_DEFAULT_TEST_METHOD = "flying_probe"


def list_test_profiles() -> list[dict]:
    """JSON-friendly catalog of electrical-test profiles for the MCP surface."""
    return [p.to_dict() for p in TEST_PROFILES.values()]


def get_test_profile(key: str | None) -> TestProfile:
    """Resolve a test-method key; ``None`` → flying probe. Unknown → error."""
    if key is None:
        return TEST_PROFILES[_DEFAULT_TEST_METHOD]
    if key not in TEST_PROFILES:
        msg = (f"test_method {key!r} not known "
               f"(accepted: {sorted(TEST_PROFILES)})")
        raise ValueError(msg)
    return TEST_PROFILES[key]


def resolve_test_profile(fab: FabProfile | None,
                         test_method: str | None) -> TestProfile:
    """Pick the test profile for a board: explicit method, else the fab's
    default. An explicit method a fab has declared it does NOT offer raises —
    a profile with an empty ``test_methods`` makes no claim and accepts any.
    """
    if test_method is None:
        test_method = fab.default_test_method if fab is not None else None
    profile = get_test_profile(test_method)
    if fab is not None and fab.test_methods and profile.key not in fab.test_methods:
        msg = (f"fab profile {fab.key!r} does not offer test method "
               f"{profile.key!r} (offers {list(fab.test_methods)})")
        raise ValueError(msg)
    return profile
