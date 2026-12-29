"""The rules of a KiCad project that can change what DRC says, whoever saved it last (#143).

KiCad fills every default into a project it saves, so the raw file changes when nobody edited
a rule. :func:`rules_view` fills them in first. The tables are what KiCad 10.0.9 writes into
an empty ``{}`` project.
"""
from __future__ import annotations

from silkrein.core.ignored_checks import KICAD_ERRORS, KICAD_IGNORES

_RULES = {
    "max_error": 0.005, "min_clearance": 0.0, "min_connection": 0.0,
    "min_copper_edge_clearance": 0.5, "min_groove_width": 0.0, "min_hole_clearance": 0.25,
    "min_hole_to_hole": 0.25, "min_microvia_diameter": 0.2, "min_microvia_drill": 0.1,
    "min_resolved_spokes": 2, "min_silk_clearance": 0.0, "min_text_height": 0.8,
    "min_text_thickness": 0.08, "min_through_hole_diameter": 0.3, "min_track_width": 0.2,
    "min_via_annular_width": 0.1, "min_via_diameter": 0.5, "solder_mask_to_copper_clearance":
    0.0, "use_height_for_length_calcs": True,
}
_WARNING = """
    connection_width copper_sliver duplicate_footprints extra_footprint
    footprint_symbol_field_mismatch footprint_symbol_mismatch hole_to_hole
    holes_co_located isolated_copper lib_footprint_issues lib_footprint_mismatch
    mirrored_text_on_front_layer missing_footprint missing_tuning_profile net_conflict
    nonmirrored_text_on_back_layer padstack silk_edge_clearance silk_over_copper
    silk_overlap text_height text_thickness track_dangling via_dangling
"""
_SEVERITIES = {k: level for level, names in
               (("error", KICAD_ERRORS["drc"]), ("warning", _WARNING.split()),
                ("ignore", KICAD_IGNORES["drc"]))
               for k in names}
#: What KiCad gives a net whose classes, Default too, leave a field out.
KICAD_CLASS = {"clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3}
_CLASS = {**KICAD_CLASS, "microvia_diameter": 0.3, "microvia_drill": 0.1, "diff_pair_width": 0.2,
          "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25, "priority": 2147483647}


#: What KiCad 10.0.9 accepts for a board minimum, and its default in place of any other
#: value. That is not always what it takes for one that is not there: ``_RULES``.
_RANGES = {
    **dict.fromkeys(("min_clearance", "min_groove_width", "min_text_thickness",
                     "min_through_hole_diameter", "min_track_width", "min_via_annular_width",
                     "min_via_diameter", "solder_mask_to_copper_clearance"), (0.0, 25.0)),
    **dict.fromkeys(("min_connection", "min_hole_clearance", "min_text_height"), (0.0, 100.0)),
    **dict.fromkeys(("min_hole_to_hole", "min_microvia_diameter", "min_microvia_drill"),
                    (0.0, 10.0)),
    "max_error": (0.0001, 1.0), "min_copper_edge_clearance": (-0.01, 25.0),
    "min_resolved_spokes": (0, 99), "min_silk_clearance": (-10.0, 100.0),
}
_OUT_OF_RANGE = {**_RULES, "min_via_annular_width": 0.5}
#: The version of ``net_settings`` from which KiCad no longer reads the nets of a class there.
_PATTERNS_ONLY = 3


def board_minimums(pro: dict) -> dict:
    """The board minimums of a project as KiCad takes them (#1069): its default in place of a
    number outside the range it accepts, or of what is no number. What the file leaves out
    is left out here."""
    rules = ((pro.get("board") or {}).get("design_settings") or {}).get("rules") or {}

    def taken(name: str, v):
        if name not in _RANGES:
            return v
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return _RULES[name]
        low, high = _RANGES[name]
        return v if low <= v <= high else _OUT_OF_RANGE[name]
    return {name: taken(name, v) for name, v in rules.items()}


def class_patterns(net_settings: dict) -> list[dict]:
    """``netclass_patterns`` with the nets that older projects list inside a class (#1069).
    KiCad adds them as patterns when it loads one, and only from a file that says its
    ``net_settings`` are older than version 3."""
    rows = list(net_settings.get("netclass_patterns") or [])
    version = (net_settings.get("meta") or {}).get("version")
    if isinstance(version, int) and version < _PATTERNS_ONLY:
        rows += [{"netclass": c["name"], "pattern": net}
                 for c in net_settings.get("classes") or [] if c.get("name")
                 for net in c.get("nets") or ()]
    return rows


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
        "rules": {k: _plain(v) for k, v in {**_RULES, **board_minimums(pro)}.items()},
        "severities": {**_SEVERITIES, **(design.get("rule_severities") or {})},
        "exclusions": sorted(map(str, design.get("drc_exclusions") or [])),
        "classes": {name: _class_view(c) for name, c in classes.items()},
        "assignments": {net: [c] if isinstance(c, str) else list(c or ()) for net, c in
                        (nets.get("netclass_assignments") or {}).items()},
        "patterns": class_patterns(nets),
        "component_classes": _component_classes(pro),
    }
