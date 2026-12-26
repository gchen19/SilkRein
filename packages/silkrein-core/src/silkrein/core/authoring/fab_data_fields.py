"""The figures a manufacturer file may state, and how ``FabProfile`` takes them.

``FIELDS`` lists every figure with its unit. One with ``attribute`` is a
``FabProfile`` attribute of the same name, which takes ``design_default`` when the
file has one and ``published`` otherwise. ``DERIVED`` lists the attributes that
take a side of a differently named figure, or the published side first. The
figures under ``_PUBLISHED_ONLY`` are what manufacturers state and the board model
has no attribute for: they are listed by ``list_fab_profiles`` and, but for those
in ``CHECKED``, no check reads them.
"""
from __future__ import annotations

from dataclasses import dataclass

#: Passive package names, largest first (``board_spec_fabs._PASSIVE_SIZE_ORDER``).
PACKAGES = ("1206", "0805", "0603", "0402", "0201", "01005", "008004")


@dataclass(frozen=True)
class FigureSpec:
    unit: str | None = "mm"
    kind: str = "number"      # number | numbers | count | bool | names | size | word
    attribute: bool = True    # is it a FabProfile attribute of the same name?
    design_side: bool = True  # does a build use its design_default?
    signed: bool = False      # may it be zero or negative?


_MM = FigureSpec()
_RATIO = FigureSpec(unit=None)
_WORD = FigureSpec(unit=None, kind="word")

_ATTRIBUTES: dict[str, FigureSpec] = {
    **dict.fromkeys((
        "min_track_width_mm", "min_clearance_mm", "min_via_diameter_mm", "min_via_drill_mm",
        "min_annular_ring_mm", "min_pth_annular_ring_mm", "min_pth_hole_to_track_mm",
        "default_track_width_mm", "default_clearance_mm", "default_via_diameter_mm",
        "default_via_drill_mm", "min_microvia_diameter_mm", "min_microvia_drill_mm",
        "min_hole_to_hole_mm", "min_hole_clearance_mm", "min_silk_text_height_mm",
        "min_silk_stroke_mm", "min_silk_clearance_mm", "min_board_thickness_mm",
        "fiducial_copper_dia_mm", "fiducial_mask_dia_mm", "fiducial_edge_clearance_mm",
        "fiducial_copper_clearance_mm", "local_fiducial_pitch_mm", "local_fiducial_radius_mm",
        "stencil_thickness_mm", "window_pane_max_aperture_mm", "tombstone_thin_copper_mm",
        "min_panel_rail_mm", "min_panel_gap_mm", "min_panel_tab_mm",
        "min_panel_edge_clearance_mm", "vscore_min_board_thickness_mm",
        "vscore_max_board_thickness_mm", "mouse_bite_hole_mm", "mouse_bite_pitch_mm",
        "panel_tooling_hole_mm"), _MM),
    "min_pad_hole_mm": FigureSpec(design_side=False),
    "copper_weight_oz": FigureSpec(unit="oz"),
    "max_paste_expansion_mm": FigureSpec(signed=True),
    "min_paste_reduction_ratio": FigureSpec(unit=None, signed=True),
    **dict.fromkeys(("min_stencil_area_ratio", "min_stencil_aspect_ratio",
                     "window_pane_coverage", "tombstone_max_paste_skew"), _RATIO),
    "window_pane_min_area_mm2": FigureSpec(unit="mm2"),
    "tombstone_max_package": _WORD,
    "min_component_size_metric": _WORD,
    "default_test_method": _WORD,
    "min_global_fiducials": FigureSpec(unit=None, kind="count"),
    "supports_via_in_pad": FigureSpec(unit=None, kind="bool"),
    "supported_finishes": FigureSpec(unit=None, kind="names", design_side=False),
    "test_methods": FigureSpec(unit=None, kind="names", design_side=False),
    "max_panel_size_mm": FigureSpec(kind="size"),
}

_LISTED = FigureSpec(attribute=False, design_side=False)

_PUBLISHED_ONLY: dict[str, FigureSpec] = {
    **dict.fromkeys((
        # holes and slots
        "min_npth_hole_mm", "max_drill_mm", "min_plated_slot_mm", "min_npth_slot_mm",
        "min_castellated_hole_mm", "min_castellated_edge_mm", "min_castellated_spacing_mm",
        "max_plugged_via_mm", "min_filled_via_mm",
        "max_filled_via_mm",
        # copper
        "min_npth_hole_to_track_mm",
        "min_inner_pth_hole_clearance_mm", "min_copper_edge_clearance_mm",
        "min_vcut_edge_clearance_mm", "min_same_net_spacing_mm", "min_smd_pad_gap_mm",
        "min_bga_pad_mm",
        # mask
        "min_mask_bridge_mm", "min_mask_to_track_mm",
        # board
        "max_board_thickness_mm", "outline_tolerance_mm",
        "board_thickness_tolerance_under_1mm_mm"), _LISTED),
    # a build reads its design_default only: the published one frees nothing by itself
    "min_via_hole_to_hole_mm": FigureSpec(attribute=False),
    # of the finished board, copper and mask included
    "standard_thicknesses_mm": FigureSpec(kind="numbers", attribute=False, design_side=False),
    "board_thickness_tolerance_pct": FigureSpec(unit="%", attribute=False, design_side=False),
    "max_copper_layers": FigureSpec(unit=None, kind="count", attribute=False, design_side=False),
    "impedance_tolerance_pct": FigureSpec(unit="%", attribute=False, design_side=False),
    "track_width_tolerance_pct": FigureSpec(unit="%", attribute=False, design_side=False),
    "min_board_size_mm": FigureSpec(kind="size", attribute=False, design_side=False),
    "max_board_size_mm": FigureSpec(kind="size", attribute=False, design_side=False),
}

#: Published-only figures that ``validate_against_fab`` does hold a board to.
CHECKED = frozenset({"min_npth_hole_mm"})

FIELDS: dict[str, FigureSpec] = {**_ATTRIBUTES, **_PUBLISHED_ONLY}

_PUB_FIRST = ("published", "design_default")
_OWN_FIRST = ("design_default", "published")

#: ``FabProfile`` attribute -> (figure, the sides it takes, first one stated wins).
#: KiCad has one rule for every hole, ``min_through_hole_diameter``, and the router
#: sizes its vias by it: that is ``min_hole_mm``, the via drill's design default.
DERIVED: dict[str, tuple[str, tuple[str, ...]]] = {
    "min_via_drill_mm": ("min_via_drill_mm", _PUB_FIRST),
    "min_hole_mm": ("min_via_drill_mm", _OWN_FIRST),
    "min_via_annular_ring_floor_mm": ("min_annular_ring_mm", ("published",)),
    "min_hole_clearance_floor_mm": ("min_hole_clearance_mm", ("published",)),
    "via_hole_to_hole_rule_mm": ("min_via_hole_to_hole_mm", ("design_default",)),
}

#: What every profile has to state.
REQUIRED = frozenset({
    "min_track_width_mm", "min_clearance_mm", "min_via_diameter_mm", "min_via_drill_mm",
    "min_annular_ring_mm", "copper_weight_oz", "default_track_width_mm",
    "default_clearance_mm", "default_via_diameter_mm", "default_via_drill_mm"})
