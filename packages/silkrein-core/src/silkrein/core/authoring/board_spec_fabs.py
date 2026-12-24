"""Per-fab capability floors (JLC / JLC-advanced / PCBWay-HDI, panel minimums), ``FAB_PROFILES``
and its lookups.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from .board_spec_model import StackupLayer
from .board_spec_profiles import (
    FabProfile,
)
from .board_spec_stackup import (
    _stackup_2layer,
    _stackup_4layer,
    _stackup_6layer,
)
from .fab_stackup_catalog import get_stackup


def _published(offered: dict[int, tuple[str, ...]]) -> dict:
    """``FabProfile`` kwargs for a profile that builds the fab's PUBLISHED
    stackups (SR-2553): the first name offered for each layer count is the
    default, and ``default_stackups`` is built from the catalog rows."""
    names = {n: entries[0] for n, entries in offered.items()}
    return {
        "offered_stackups": dict(offered),
        "default_stackup_names": names,
        "default_stackups": {n: get_stackup(name).to_layers()
                             for n, name in names.items()},
    }


# OSH Park's published service floors (SR-2553), from the same pages the stackup
# catalog cites (docs.oshpark.com/services/{two,four,six}-layer, retrieved
# 2026-11-09): 2-layer 6/6 mil track/space with a 5 mil annular ring; 4- and
# 6-layer 5/5 mil with 4 mil; minimum drill 10 mil (8 mil on 6-layer); ENIG
# only; 1 oz outer copper, 0.5 oz inner. The via-diameter floor is drill +
# two annular rings. No electrical-test or panel claim is made (empty
# ``test_methods``; OSH Park panelises the order itself).
def _oshpark_floors(*, track: float, annular: float, drill: float) -> dict:
    return {
        "min_track_width_mm": track,
        "min_clearance_mm": track,
        "min_via_diameter_mm": round(drill + 2.0 * annular, 4),
        "min_via_drill_mm": drill,
        "min_annular_ring_mm": annular,
        "min_hole_mm": drill,
        "copper_weight_oz": 1.0,
        "default_track_width_mm": 0.20,
        "default_clearance_mm": 0.16,
        "default_via_diameter_mm": 0.60,
        "default_via_drill_mm": 0.30,
        "supported_finishes": ("ENIG",),
    }

# JLCPCB standard-process floors (see module docstring). 2- and 4-layer share
# the same geometric floors on JLCPCB's standard tier; they differ in layer
# support and controlled-impedance availability.
_JLC_FLOORS = dict(
    min_track_width_mm=0.127,
    min_clearance_mm=0.127,
    min_via_diameter_mm=0.45,
    # SR-2577: was 0.30, which JLCPCB does not publish as a via-hole minimum for
    # any 2+-layer board. https://jlcpcb.com/capabilities/pcb-capabilities
    # (Drilling, "Min. Via hole size/diameter", read 2026-11-16): 2-layer and
    # multilayer "0.15 mm hole size / 0.25 mm via diameter"; "Preferred Min.
    # Via hole size: 0.2mm"; "0.1mm or 0.15mm hole size with any size via
    # diameter, and 0.2mm or 0.25mm hole size with via diameter less than
    # 0.45mm, will cost more". So 0.20 mm in a >= 0.45 mm via (the diameter
    # floor above) is the smallest via hole at the standard price, and that is
    # the floor of these "standard process" profiles. ``min_hole_mm`` stays
    # 0.30: it feeds the emitted ``min_through_hole_diameter`` and the netclass
    # via drill (``max(min_via_drill_mm, min_hole_mm)``), so what the emitter
    # WRITES is unchanged; only ``validate_against_fab``'s "routed via drill"
    # scan and the quote's sub-standard-drill tag move.
    min_via_drill_mm=0.20,
    min_annular_ring_mm=0.13,
    min_hole_mm=0.30,
    # #548: the 0.30 above is this repo's via size, not JLCPCB's drill minimum.
    # https://jlcpcb.com/capabilities/pcb-capabilities (read 2026-12-24),
    # "Drill Diameter": "2-layer: 0.15 - 6.3 mm", "Multilayer: 0.15 - 6.3 mm";
    # and 0.2 mm costs more only with a diameter under 0.45 mm. So a thermal
    # hole of 0.2 mm in a footprint's pad (the ESP32 modules, KiCad's
    # ``_ThermalVias`` packages) is standard work on 2 layers.
    min_pad_hole_mm=0.20,
    min_hole_to_hole_mm=0.50,   # JLCPCB capabilities: hole-to-hole ≥ 0.5 mm
    # SR-2550: "Via hole to Track 0.2mm" and "Inner layer via hole to copper
    # clearance 0.2mm" on https://jlcpcb.com/capabilities/pcb-capabilities
    # (read 2026-11-09; the page does not split these rows by layer count).
    # Re-read 2026-11-25: unchanged, and the same table gives "PTH to Track
    # 0.28mm" (0.35 recommended). KiCad's one ``min_hole_clearance`` rule
    # covers via AND plated-pad holes, so emitting 0.20 by default would pass
    # a PTH 0.20 from a track that JLC wants 0.28 from — why the board rule
    # stays 0.25. SR-2956: the build writes the 0.20 as a via-only .kicad_dru
    # rule instead (authoring/via_hole_rule.py).
    min_hole_clearance_floor_mm=0.20,
    # #689: https://jlcpcb.com/capabilities/pcb-capabilities (read 2026-12-24),
    # note to "Min. Via hole size/diameter": "Via diameter should be 0.1mm(0.15mm
    # preferred) larger than Via hole size", a 0.05 mm ring.
    min_via_annular_ring_floor_mm=0.05,
    copper_weight_oz=1.0,
    # Emitted defaults: comfortably above the floors, matching the repo's
    # existing default_class_template (track 0.20, clearance 0.15, via 0.6/0.3).
    default_track_width_mm=0.20,
    default_clearance_mm=0.15,
    default_via_diameter_mm=0.60,
    default_via_drill_mm=0.30,
    # SR-92 session 5: the JLCPCB finish menu, as KiCad ``copper_finish``
    # strings (their order pages list HASL w/ lead, lead-free HASL, ENIG,
    # and OSP across the standard tiers; exotic finishes are quote-only).
    supported_finishes=("HAL SnPb", "HAL lead-free", "ENIG", "OSP"),
    # SR-371: JLCPCB's standard SMT assembly line places down to 0201 imperial
    # (their "SMT Assembly" capabilities page; 01005 is an advanced-tier / quote
    # option, so the standard profiles stop at 0201). Re-verify against
    # https://jlcpcb.com/capabilities/pcb-assembly-capabilities.
    min_component_size_metric="0201",
    # SR-761: JLCPCB's electrical test on the standard tiers is FLYING PROBE
    # ("E-test" on their order form); a drilled bed-of-nails fixture is not on
    # the menu at prototype volumes. Declaring it makes a bed-of-nails DFT
    # request against a JLC board fail with the reason instead of silently
    # measuring a process the board will never see.
    test_methods=("flying_probe",),
    default_test_method="flying_probe",
)


# --- advanced-technology / HDI floors (issue SR-371) --------------------------
# Sub-0.127 mm processes for fine-pitch / HDI work. Numbers are the published
# "advanced" tiers of real fabs; like the standard floors above they are the
# conservative catalog values, NOT a live-verified quote — a reviewer should
# re-verify against each vendor's capability page before trusting the tightest
# geometry. Cited per profile in ``display_name`` + comments.

# JLCPCB advanced tier: min trace/space 3.5 mil = 0.0889 mm, laser microvia
# 0.10 mm drill / 0.20 mm pad, min mechanical hole 0.15 mm, min annular
# 0.075 mm, resin-filled via-in-pad available; SMT assembly places 01005.
# https://jlcpcb.com/capabilities/pcb-capabilities (advanced/HDI options).
_JLC_ADVANCED_FLOORS = dict(
    min_track_width_mm=0.0889,
    min_clearance_mm=0.0889,
    min_via_diameter_mm=0.25,
    min_via_drill_mm=0.15,
    min_annular_ring_mm=0.075,
    min_hole_mm=0.15,
    copper_weight_oz=1.0,
    default_track_width_mm=0.10,
    default_clearance_mm=0.10,
    default_via_diameter_mm=0.30,
    default_via_drill_mm=0.15,
    min_microvia_diameter_mm=0.20,
    min_microvia_drill_mm=0.10,
    supported_finishes=("ENIG", "HAL lead-free", "OSP"),
    supports_via_in_pad=True,
    min_component_size_metric="01005",
    # SR-2550: the same published row as the standard tiers (see _JLC_FLOORS).
    # PCBWay's number has not been read, so that profile keeps None.
    min_hole_clearance_floor_mm=0.20,
    min_via_annular_ring_floor_mm=0.05,       # #689: likewise
)

# PCBWay HDI / advanced: min trace/space 3 mil = 0.075 mm, laser microvia
# 0.10 mm drill / 0.20 mm pad, min mechanical hole 0.15 mm, min annular
# 0.075 mm, via-in-pad + stacked/staggered microvias (any-layer HDI); SMT line
# places 01005. https://www.pcbway.com/pcb-manufacturing.html (HDI capability).
_PCBWAY_HDI_FLOORS = dict(
    min_track_width_mm=0.075,
    min_clearance_mm=0.075,
    min_via_diameter_mm=0.20,
    min_via_drill_mm=0.15,
    min_annular_ring_mm=0.075,
    min_hole_mm=0.15,
    copper_weight_oz=1.0,
    default_track_width_mm=0.09,
    default_clearance_mm=0.09,
    # Default mechanical via clears the profile's own 0.075 mm annular floor:
    # (0.30 − 0.15)/2 = 0.075. The tighter 0.20 mm min_via_diameter_mm is the
    # microvia/quote floor, enforced independently like the standard profiles.
    default_via_diameter_mm=0.30,
    default_via_drill_mm=0.15,
    min_microvia_diameter_mm=0.20,
    min_microvia_drill_mm=0.10,
    supported_finishes=("ENIG", "ENEPIG", "OSP"),
    supports_via_in_pad=True,
    min_component_size_metric="01005",
)


# --- flexible circuits ---------------------------------------------------------
# https://jlcpcb.com/capabilities/flex-pcb-capabilities (read 2026-12-22), the
# 18 um (0.5 oz) copper rows, but for track/space: 4 mil is their 35 um figure,
# kept here for both (3.5 mil at 18 um); regular via 0.30 mm hole in 0.55 mm;
# 25 um polyimide core, er 3.3; ENIG only. Copper stays 0.3 mm off the
# outline, coverlay webs under 0.5 mm are removed, and the finished thickness
# they list (0.12 mm here) includes a 27.5 um coverlay per side, which this
# stack leaves out: the thickness check sums copper and core alone, so its floor
# is their thinnest 2-layer build without coverlay, 12 + 25 + 12 um.
# A single-sided flex is a 2-layer board with nothing on B.Cu: the board model
# and KiCad both start at two copper layers. Say "1-layer" on the order.
def _stackup_flex(core_mm: float = 0.025, copper_mm: float = 0.018) -> list[StackupLayer]:
    return [
        StackupLayer(name="F.Cu", kind="copper", thickness_mm=copper_mm),
        StackupLayer(name="dielectric 1", kind="dielectric", thickness_mm=core_mm,
                     material="Polyimide"),
        StackupLayer(name="B.Cu", kind="copper", thickness_mm=copper_mm),
    ]


# --- panelization minimums per fab (issue SR-759) -----------------------------
# Spliced onto the floor dicts above rather than repeated per profile: the
# panel rules are a property of the *line*, so every JLC tier shares them.
# JLCPCB's panel/assembly pages: 5 mm minimum rail ("edge rail"), 2 mm routed
# slot between boards, V-cut offered for 0.6-3.0 mm finished thickness, and a
# 400 x 500 mm maximum panel. Re-verify against
# https://jlcpcb.com/capabilities/pcb-assembly-capabilities like the copper
# floors above.
_JLC_PANEL = {
    "min_panel_rail_mm": 5.0,
    "min_panel_gap_mm": 2.0,
    "min_panel_tab_mm": 3.0,
    "min_panel_edge_clearance_mm": 0.5,
    "vscore_min_board_thickness_mm": 0.6,
    "vscore_max_board_thickness_mm": 3.0,
    "mouse_bite_hole_mm": 0.5,
    "mouse_bite_pitch_mm": 1.0,
    "panel_tooling_hole_mm": 3.175,
    "max_panel_size_mm": (400.0, 500.0),
}
_JLC_FLOORS.update(_JLC_PANEL)
_JLC_ADVANCED_FLOORS.update(_JLC_PANEL)
# PCBWay quote their panel rules per order; these are the published defaults
# (5 mm rail, 2 mm routing slot, V-cut 0.6-3.2 mm, 500 x 500 mm panel).
_PCBWAY_HDI_FLOORS.update(
    min_panel_rail_mm=5.0,
    min_panel_gap_mm=2.0,
    min_panel_edge_clearance_mm=0.5,
    vscore_max_board_thickness_mm=3.2,
    max_panel_size_mm=(500.0, 500.0),
)


FAB_PROFILES: dict[str, FabProfile] = {
    "jlcpcb_2layer": FabProfile(
        key="jlcpcb_2layer",
        display_name="JLCPCB 2-layer (standard FR4, 1 oz)",
        supported_layers=(2,),
        controlled_impedance=False,
        **_published({2: ("JLC-2L-1.6",)}),
        **_JLC_FLOORS,
    ),
    "jlcpcb_4layer": FabProfile(
        key="jlcpcb_4layer",
        display_name=("JLCPCB 4-layer (JLC04161H-3313 by default, "
                      "1 oz outer / 0.5 oz inner; -7628 is JLC's "
                      "no-requirement build)"),
        supported_layers=(4,),
        controlled_impedance=True,
        # SR-2553: this profile was NAMED "JLC04161H-7628" and emitted a generic
        # table (prepreg 0.1 / core 1.24 / prepreg 0.1, er 4.5, 1 oz inner)
        # that is no JLC stackup at all. Its outer prepreg is 0.6 % off the
        # published JLC04161H-3313 (0.0994 mm) and 52 % off the -7628
        # (0.2104 mm), so the default is the -3313: every board already sized
        # on the old table keeps its widths and its plane depth, on a laminate
        # JLCPCB lists. The -7628 — what JLCPCB builds when the order names no
        # stackup — is one ``fab_stackup`` away; making it the default moves
        # the calibrated hot-loop gates (plane depth 0.1 -> 0.21 mm) and is
        # SR-2567's decision, not a re-baseline.
        **_published({4: ("JLC04161H-3313", "JLC04161H-7628",
                          "JLC04161H-2116", "JLC04161H-1080")}),
        # HDI-capable (JLC laser microvia add-on): min 0.2 mm Ø / 0.1 mm laser drill.
        min_microvia_diameter_mm=0.20,
        min_microvia_drill_mm=0.10,
        supports_via_in_pad=True,
        **_JLC_FLOORS,
    ),
    "jlcpcb_6layer": FabProfile(
        key="jlcpcb_6layer",
        display_name=("JLCPCB 6-layer (JLC06161H-3313 by default, "
                      "1 oz outer / 0.5 oz inner)"),
        supported_layers=(6,),
        controlled_impedance=True,
        # SR-2553: was named "JLC06161H-1080" over the generic 0.1 mm table.
        # JLC06161H-3313 is the published entry nearest that table AND the
        # named stackup whose outer layers are what JLCPCB builds for "No
        # requirement" (that build differs only in the centre prepreg, and is
        # offered under its own name).
        **_published({6: ("JLC06161H-3313", "JLC-6L-1.6-no-requirement",
                          "JLC06161H-7628", "JLC06161H-1080",
                          "JLC06161H-2116")}),
        min_microvia_diameter_mm=0.20,
        min_microvia_drill_mm=0.10,
        supports_via_in_pad=True,
        **_JLC_FLOORS,
    ),
    "jlcpcb_multilayer": FabProfile(
        key="jlcpcb_multilayer",
        display_name=("JLCPCB multilayer 8-20 (standard FR4, 1 oz, conservative "
                      "floors; NO published stackup in the catalog - emits "
                      "the generic table)"),
        # JLCPCB's multilayer process runs to 20 copper layers. Floors here
        # are the standard-tier ones (their advanced multilayer tier allows
        # finer geometry — tighten only against a verified capability sheet).
        supported_layers=(8, 10, 12, 14, 16, 18, 20),
        controlled_impedance=True,
        default_stackups={},  # resolved via the generic N-layer builder
        **_JLC_FLOORS,
    ),
    "generic_2layer": FabProfile(
        key="generic_2layer",
        display_name="Generic N-layer FR4 (loose floors, even 2-32)",
        names_a_fab=False,
        supported_layers=tuple(range(2, 33, 2)),
        min_track_width_mm=0.15,
        min_clearance_mm=0.15,
        min_via_diameter_mm=0.60,
        min_via_drill_mm=0.30,
        min_annular_ring_mm=0.13,
        min_hole_mm=0.30,
        copper_weight_oz=1.0,
        controlled_impedance=False,
        default_track_width_mm=0.20,
        default_clearance_mm=0.15,
        default_via_diameter_mm=0.60,
        default_via_drill_mm=0.30,
        # SR-761: a generic house makes no claim about which test process runs,
        # so both resolve; flying probe is the prototype-volume default.
        test_methods=("flying_probe", "bed_of_nails"),
        default_stackups={2: _stackup_2layer(), 4: _stackup_4layer(),
                          6: _stackup_6layer()},
    ),
    # --- OSH Park (SR-2553) ----------------------------------------------------
    # Had a quote backend and no profile, so nothing could build or validate
    # against its 0.5 oz inner copper / FR408-HR stack.
    "oshpark_2layer": FabProfile(
        key="oshpark_2layer",
        display_name="OSH Park 2-layer (FR4 175Tg, 1 oz, ENIG)",
        supported_layers=(2,),
        controlled_impedance=False,
        **_published({2: ("OSHPark-2L",)}),
        **_oshpark_floors(track=0.1524, annular=0.127, drill=0.254),
    ),
    "oshpark_4layer": FabProfile(
        key="oshpark_4layer",
        display_name="OSH Park 4-layer (FR408-HR, 1 oz outer / 0.5 oz inner, ENIG)",
        supported_layers=(4,),
        # OSH Park publishes the stackup and an impedance table but does not
        # test or guarantee impedance — the quote backend says the same.
        controlled_impedance=False,
        **_published({4: ("OSHPark-4L-FR408HR",)}),
        **_oshpark_floors(track=0.127, annular=0.1016, drill=0.254),
    ),
    "oshpark_6layer": FabProfile(
        key="oshpark_6layer",
        display_name="OSH Park 6-layer (FR408-HR, 1 oz outer / 0.5 oz inner, ENIG)",
        supported_layers=(6,),
        controlled_impedance=False,
        **_published({6: ("OSHPark-6L-FR408HR",)}),
        **_oshpark_floors(track=0.127, annular=0.1016, drill=0.2032),
    ),
    # --- advanced-technology / HDI profiles (issue SR-371) --------------------
    # These carry sub-0.127 mm clearance floors, so fine-pitch parts finally
    # have a manufacturable target — in particular 01005 passives, whose
    # inherent 0.10 mm inter-pad copper gap is below EVERY standard profile's
    # clearance floor but clears both HDI floors below.
    "jlcpcb_hdi_6layer": FabProfile(
        key="jlcpcb_hdi_6layer",
        display_name=("JLCPCB 6-layer advanced/HDI (3.5 mil, laser microvia, "
                      "1 oz; NO published stackup in the catalog - emits the "
                      "generic table)"),
        supported_layers=(4, 6),
        controlled_impedance=True,
        default_stackups={4: _stackup_4layer(), 6: _stackup_6layer()},
        **_JLC_ADVANCED_FLOORS,
    ),
    "pcbway_hdi_multilayer": FabProfile(
        key="pcbway_hdi_multilayer",
        display_name=("PCBWay HDI multilayer (3 mil, any-layer laser microvia, "
                      "1 oz; NO published HDI stackup in the catalog - emits "
                      "the generic table)"),
        # PCBWay's HDI process runs 4-layer through high-count any-layer stacks.
        supported_layers=(4, 6, 8, 10, 12),
        controlled_impedance=True,
        default_stackups={4: _stackup_4layer(), 6: _stackup_6layer()},
        **_PCBWAY_HDI_FLOORS,
    ),
    # --- flexible circuits ------------------------------------------------------
    # A process, not a vendor's rigid tier: ``names_a_fab=False`` keeps the
    # vendor name "jlcpcb" on 2 layers resolving to its FR4 profile.
    "flex_2layer": FabProfile(
        key="flex_2layer",
        display_name=("Flex, 1 or 2 layers (25 um polyimide, 0.5 oz, ENIG; "
                      "JLCPCB's published flex floors; 1-layer = B.Cu left empty)"),
        names_a_fab=False,
        supported_layers=(2,),
        min_track_width_mm=0.1016,
        min_clearance_mm=0.1016,
        min_via_diameter_mm=0.55,
        min_via_drill_mm=0.30,
        min_annular_ring_mm=0.125,
        min_hole_mm=0.30,
        copper_weight_oz=0.5,
        controlled_impedance=False,
        default_track_width_mm=0.20,
        default_clearance_mm=0.15,
        default_via_diameter_mm=0.60,
        default_via_drill_mm=0.30,
        supported_finishes=("ENIG",),
        test_methods=("flying_probe",),
        min_board_thickness_mm=0.049,
        default_stackups={2: _stackup_flex()},
    ),
}

_DEFAULT_PROFILE_KEY = "generic_2layer"

# Imperial passive package sizes, LARGEST → SMALLEST — the axis the assembly
# capability (``FabProfile.min_component_size_metric``) is ordered on (SR-371).
# The min-passive assembly check tracked in SR-352 keys on this ordering.
_PASSIVE_SIZE_ORDER: tuple[str, ...] = (
    "1206", "0805", "0603", "0402", "0201", "01005", "008004",
)


def can_assemble_package(profile: FabProfile, package: str) -> Optional[bool]:
    """Can ``profile``'s assembly line place an imperial passive ``package``?

    Returns ``True``/``False`` by comparing against
    ``profile.min_component_size_metric`` on :data:`_PASSIVE_SIZE_ORDER`
    (a fab can place any package no smaller than its floor). ``None`` when the
    profile makes no assembly claim (``min_component_size_metric is None``) or
    ``package`` is not a recognized imperial size — the caller decides how to
    treat an unknown (the SR-352 min-passive check surfaces it rather than
    silently passing). Assembly capability is deliberately distinct from the
    copper-clearance floor: a fab may etch an 01005 land yet not place the part.
    """
    floor = profile.min_component_size_metric
    if floor is None or package not in _PASSIVE_SIZE_ORDER \
            or floor not in _PASSIVE_SIZE_ORDER:
        return None
    return _PASSIVE_SIZE_ORDER.index(package) <= _PASSIVE_SIZE_ORDER.index(floor)


def list_fab_profiles(profile: str | None = None, *,
                      stackup_rows: bool = True) -> list[dict]:
    """JSON-friendly catalog of fab profiles for the MCP surface.

    ``profile`` narrows the listing to one key (unknown raises, like
    :func:`get_fab_profile`). ``stackup_rows=False`` keeps each offered
    stackup's name, thickness, copper weights and source but drops its
    per-layer rows (SR-2553)."""
    out: list[dict] = []
    for p in ([get_fab_profile(profile)] if profile is not None
              else FAB_PROFILES.values()):
        out.append({
            "key": p.key,
            "display_name": p.display_name,
            "supported_layers": list(p.supported_layers),
            "min_track_width_mm": p.min_track_width_mm,
            "min_clearance_mm": p.min_clearance_mm,
            "min_via_diameter_mm": p.min_via_diameter_mm,
            "min_via_drill_mm": p.min_via_drill_mm,
            "min_annular_ring_mm": p.min_annular_ring_mm,
            "min_via_annular_ring_floor_mm": p.min_via_annular_ring_floor_mm,
            "min_hole_mm": p.min_hole_mm,
            "min_pad_hole_mm": p.min_pad_hole_mm,
            "copper_weight_oz": p.copper_weight_oz,
            "controlled_impedance": p.controlled_impedance,
            "min_silk_text_height_mm": p.min_silk_text_height_mm,
            "min_silk_stroke_mm": p.min_silk_stroke_mm,
            "min_silk_clearance_mm": p.min_silk_clearance_mm,
            # HDI / advanced-technology + assembly axes (SR-371).
            "min_microvia_diameter_mm": p.min_microvia_diameter_mm,
            "min_microvia_drill_mm": p.min_microvia_drill_mm,
            "supports_via_in_pad": p.supports_via_in_pad,
            "min_hole_clearance_mm": p.min_hole_clearance_mm,
            "min_hole_clearance_floor_mm": p.min_hole_clearance_floor_mm,
            "min_component_size_metric": p.min_component_size_metric,
            # Electrical-test axis (SR-761). Empty ``test_methods`` = no claim.
            "test_methods": list(p.test_methods),
            "default_test_method": p.default_test_method,
            # Panelization minimums (SR-759) — what a PanelSpec is checked against.
            "min_panel_rail_mm": p.min_panel_rail_mm,
            "min_panel_gap_mm": p.min_panel_gap_mm,
            "min_panel_tab_mm": p.min_panel_tab_mm,
            "min_panel_edge_clearance_mm": p.min_panel_edge_clearance_mm,
            "vscore_min_board_thickness_mm": p.vscore_min_board_thickness_mm,
            "vscore_max_board_thickness_mm": p.vscore_max_board_thickness_mm,
            "mouse_bite_hole_mm": p.mouse_bite_hole_mm,
            "mouse_bite_pitch_mm": p.mouse_bite_pitch_mm,
            "panel_tooling_hole_mm": p.panel_tooling_hole_mm,
            "max_panel_size_mm": (list(p.max_panel_size_mm)
                                  if p.max_panel_size_mm else None),
            **_stackup_listing(p, rows=stackup_rows),
        })
    return out


def _stackup_listing(p: FabProfile, *, rows: bool = True) -> dict:
    """The stackup half of a ``list_fab_profiles`` row (SR-2553): the default
    per layer count (and whether it is a published fab stackup or the generic
    table), plus every offered catalog entry with its per-layer rows and its
    source."""
    offered: dict[str, list[dict]] = {}
    for n, names in sorted(p.offered_stackups.items()):
        offered[str(n)] = [
            get_stackup(name).to_dict() if rows else get_stackup(name).summary()
            for name in names]
    defaults: dict[str, dict] = {}
    for n in p.supported_layers:
        name = p.default_stackup_names.get(n)
        defaults[str(n)] = {"source": "fab_catalog" if name else "generic",
                            "entry": name, "published_stackup": bool(name)}
    # SR-2556: a fab-named profile that emits the generic table for a count
    # says so here, not only in its display_name.
    unpublished = [n for n in p.supported_layers
                   if n not in p.default_stackup_names]
    return {"default_stackups": defaults, "offered_stackups": offered,
            "published_stackup": not unpublished,
            "unpublished_layer_counts": unpublished,
            "names_a_fab": p.names_a_fab}


def get_fab_profile(key: Optional[str], *, layers: int | None = None) -> FabProfile:
    """Resolve a profile key; ``None`` → the generic default. Unknown → error.

    A fab's own name (``"jlcpcb"``) resolves to its profile for ``layers``
    (:mod:`.fab_profile_name`, the one resolver every tool shares).
    """
    from .fab_profile_name import resolve_fab_profile_name
    return FAB_PROFILES[resolve_fab_profile_name(key, layers).key]
