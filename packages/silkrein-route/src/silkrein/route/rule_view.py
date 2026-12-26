"""The rules of a KiCad project that can change what DRC says, whoever saved it last (#143).

KiCad fills every default into a project it saves, so the raw file changes when nobody edited
a rule. :func:`rules_view` fills them in first. The tables are what KiCad 10.0.9 writes into
an empty ``{}`` project.
"""
from __future__ import annotations

_RULES = {
    "max_error": 0.005, "min_clearance": 0.0, "min_connection": 0.0,
    "min_copper_edge_clearance": 0.5, "min_groove_width": 0.0, "min_hole_clearance": 0.25,
    "min_hole_to_hole": 0.25, "min_microvia_diameter": 0.2, "min_microvia_drill": 0.1,
    "min_resolved_spokes": 2, "min_silk_clearance": 0.0, "min_text_height": 0.8,
    "min_text_thickness": 0.08, "min_through_hole_diameter": 0.3, "min_track_width": 0.2,
    "min_via_annular_width": 0.1, "min_via_diameter": 0.5, "solder_mask_to_copper_clearance":
    0.0, "use_height_for_length_calcs": True,
}
_ERROR = """
    annular_width clearance copper_edge_clearance courtyards_overlap creepage
    diff_pair_gap_out_of_range diff_pair_uncoupled_length_too_long drill_out_of_range
    footprint hole_clearance invalid_outline item_on_disabled_layer items_not_allowed
    length_out_of_range malformed_courtyard microvia_drill_out_of_range
    npth_inside_courtyard pth_inside_courtyard shorting_items skew_out_of_range
    solder_mask_bridge starved_thermal text_on_edge_cuts through_hole_pad_without_hole
    too_many_vias track_angle track_on_post_machined_layer track_segment_length
    track_width tracks_crossing unconnected_items unresolved_variable zones_intersect
"""
_WARNING = """
    connection_width copper_sliver duplicate_footprints extra_footprint
    footprint_symbol_field_mismatch footprint_symbol_mismatch hole_to_hole
    holes_co_located isolated_copper lib_footprint_issues lib_footprint_mismatch
    mirrored_text_on_front_layer missing_footprint missing_tuning_profile net_conflict
    nonmirrored_text_on_back_layer padstack silk_edge_clearance silk_over_copper
    silk_overlap text_height text_thickness track_dangling via_dangling
"""
_IGNORE = """
    footprint_filters_mismatch footprint_type_mismatch missing_courtyard
    track_not_centered_on_via tuning_profile_track_geometries
"""
_SEVERITIES = {k: level for level, names in
               (("error", _ERROR), ("warning", _WARNING), ("ignore", _IGNORE))
               for k in names.split()}
#: What KiCad gives a net whose classes, Default too, leave a field out.
KICAD_CLASS = {"clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3}
_CLASS = {**KICAD_CLASS, "microvia_diameter": 0.3, "microvia_drill": 0.1, "diff_pair_width": 0.2,
          "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25, "priority": 2147483647}


def _plain(v):
    """Numbers as KiCad may respell them: ``0`` and ``0.0`` are one value."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    return round(float(v), 6)


def _class_view(c: dict) -> dict:
    base = _CLASS if c.get("name") == "Default" else dict.fromkeys(_CLASS)
    return {k: _plain(c[k] if c.get(k) is not None else v) for k, v in base.items()}


def _component_classes(pro: dict) -> dict:
    """What custom rules match with ``hasComponentClass``; empty for KiCad's own defaults."""
    block = pro.get("component_class_settings") or {}
    sheets = block.get("sheet_component_classes") or {}
    return {**({"assignments": block["assignments"]} if block.get("assignments") else {}),
            **({"sheets": sheets} if sheets.get("enabled") else {})}


def rules_view(pro: dict) -> dict:
    """The part of a ``.kicad_pro`` DRC grades by, with KiCad's defaults filled in."""
    design = (pro.get("board") or {}).get("design_settings") or {}
    nets = pro.get("net_settings") or {}
    classes = {"Default": {"name": "Default"},
               **{c["name"]: c for c in nets.get("classes") or [] if c.get("name")}}
    return {
        "rules": {k: _plain(v) for k, v in {**_RULES, **(design.get("rules") or {})}.items()},
        "severities": {**_SEVERITIES, **(design.get("rule_severities") or {})},
        "exclusions": sorted(map(str, design.get("drc_exclusions") or [])),
        "classes": {name: _class_view(c) for name, c in classes.items()},
        "assignments": {net: [c] if isinstance(c, str) else list(c or ()) for net, c in
                        (nets.get("netclass_assignments") or {}).items()},
        "patterns": nets.get("netclass_patterns") or [],
        "component_classes": _component_classes(pro),
    }
