"""Where ``mcp_app`` finds each engine name it re-exports, loaded on first use (#875).

``mcp_app`` used to import all of these at the top, so every process that wanted one
tool paid for scipy, networkx and the whole board writer. A tool module still says
``from silkrein.server.mcp_app import _autoroute``; only that engine is then loaded.
The MCP server imports every tool module, so it still loads all of them at start.

``{module: {name in mcp_app: name in the module}}``. A name equal to the module's last
part, where the module has no such attribute, is the submodule itself.
"""
from __future__ import annotations

from importlib import import_module

ENGINES: dict[str, dict[str, str]] = {
    "silkrein.analysis": {
        "simulation": "simulation",
    },
    "silkrein.analysis.analysis": {
        "NetGraph": "NetGraph",
        "analyze_ac_pdn": "analyze_ac_pdn",
        "analyze_all_power_rails": "analyze_all_power_rails",
        "analyze_impedance": "analyze_impedance",
        "analyze_length_match": "analyze_length_match",
        "analyze_pdn": "analyze_pdn",
        "annotate": "annotate",
        "apply_layout_rules_to_pro": "apply_layout_rules_to_pro",
        "build_enable_tree": "build_enable_tree",
        "build_power_tree": "build_power_tree",
        "check_ampacity": "check_ampacity",
        "check_floating_control_pins": "check_floating_control_pins",
        "check_power_cycles": "check_power_cycles",
        "check_strap_conflicts": "check_strap_conflicts",
        "check_support_pins": "check_support_pins",
        "check_via_ampacity": "check_via_ampacity",
        "check_voltage_mismatch": "check_voltage_mismatch",
        "derive_boot_sequence": "derive_boot_sequence",
        "derive_layout_rules": "derive_layout_rules",
        "render_enable_tree": "render_enable_tree",
        "render_power_tree": "render_power_tree",
        "render_rules_report": "render_rules_report",
        "render_sequence_mermaid": "render_sequence_mermaid",
        "segment_currents": "segment_currents",
        "verify_boot_sequence": "verify_boot_sequence",
    },
    "silkrein.analysis.analysis.pdn": {
        "analyze_reference_plane_continuity": "analyze_reference_plane_continuity",
        "find_reference_plane_crossings": "find_reference_plane_crossings",
    },
    "silkrein.analysis.analysis.pin_voltage": {
        "build_pin_voltage_overlay": "build_pin_voltage_overlay",
        "check_pin_voltage_tolerance": "check_pin_voltage_tolerance",
    },
    "silkrein.analysis.analysis.rf_rules": {
        "RF_ALL_RULES": "ALL_RULES",
        "check_rf_structure_layout": "check_rf_structure_layout",
    },
    "silkrein.analysis.authoring.matching_network": {
        "_synthesize_matching_network": "synthesize_matching_network",
    },
    "silkrein.authoring.authoring": {
        "_build_pcb": "build_pcb",
        "_build_project": "build_project",
        "_describe_circuit": "describe_circuit",
    },
    "silkrein.authoring.authoring.antenna_keepout": {
        "_generate_antenna_keepout": "generate_antenna_keepout",
    },
    "silkrein.authoring.authoring.design_architect": {
        "_decide_architecture": "decide_architecture",
    },
    "silkrein.authoring.authoring.design_orchestrator": {
        "_synthesize_design": "synthesize_design",
    },
    "silkrein.authoring.authoring.digital_path": {
        "_size_digital_filter_path": "size_digital_filter_path",
    },
    "silkrein.authoring.authoring.distributed_elements": {
        "_synthesize_distributed_element": "synthesize_distributed_element",
    },
    "silkrein.authoring.authoring.filter_synthesis": {
        "_synthesize_filter": "synthesize_filter",
    },
    "silkrein.authoring.authoring.power_synthesis": {
        "_synthesize_power_tree": "synthesize_power_tree",
    },
    "silkrein.authoring.authoring.rf_fence": {
        "_generate_rf_fence": "generate_rf_fence",
    },
    "silkrein.authoring.authoring.templates": {
        "_list_templates": "list_templates",
        "_synthesize_from_template": "synthesize_from_template",
    },
    "silkrein.core": {
        "ipc": "ipc",
        "queries": "queries",
        "rendering": "rendering",
    },
    "silkrein.core.authoring.board_spec": {
        "_list_fab_profiles": "list_fab_profiles",
        "_list_test_profiles": "list_test_profiles",
        "_parse_board_spec": "parse_board_spec",
    },
    "silkrein.core.authoring.board_spec_stackup_check": {
        "_validate_pcb_against_fab": "validate_pcb_against_fab",
    },
    "silkrein.core.erc_severity": {
        "_erc_completeness": "erc_completeness",
    },
    "silkrein.core.schematic": {
        "describe_project": "describe_project",
    },
    "silkrein.fab": {
        "gerber_inspect": "gerber_inspect",
        "manufacturing": "manufacturing",
    },
    "silkrein.fab.enclosure": {
        "_check_enclosure_fit": "check_enclosure_fit",
        "_enclosure_to_board_outline": "enclosure_to_board_outline",
    },
    "silkrein.fab.enclosure_3d": {
        "_enclosure_to_solid_spec": "enclosure_to_solid_spec",
    },
    "silkrein.layout.authoring.pcb.assembly_review": {
        "_validate_against_fab": "validate_against_fab",
    },
    "silkrein.layout.authoring.pcb.dft": {
        "_dft_coverage": "dft_coverage",
        "_insert_test_points": "insert_test_points",
        "_plan_test_points": "plan_test_points",
    },
    "silkrein.parts": {
        "datasheets": "datasheets",
    },
    "silkrein.parts.footprints": {
        "_bga": "bga",
        "_check_mount_agreement": "check_mount_agreement",
        "_dip": "dip",
        "_fetch_footprint": "fetch_footprint",
        "_qfn": "qfn",
        "_registered_backends": "registered_backends",
        "_soic": "soic",
        "_twopad": "twopad",
        "save_to_pretty": "save_to_pretty",
    },
    "silkrein.parts.footprints.supply": {
        "_annotate_lcsc_part_numbers": "annotate_lcsc_part_numbers",
        "_find_parts_all": "find_parts_all",
        "_resolve_supply": "resolve_supply",
    },
    "silkrein.parts.threed.heights": {
        "_height_report": "height_report",
    },
    "silkrein.route.autorouter": {
        "FreeroutingJarBackend": "FreeroutingJarBackend",
        "KiCadRoutingToolsBackend": "KiCadRoutingToolsBackend",
        "_add_teardrops": "add_teardrops",
        "_autoroute": "autoroute",
        "_cooperative_route": "cooperative_route",
        "_delete_tracks": "delete_tracks",
        "_diagnose_routability": "diagnose_routability",
        "_list_router_backends": "list_backends",
        "_list_unrouted_nets": "list_unrouted_nets",
        "_repair_planes": "repair_planes",
        "_route_diff_pairs": "route_diff_pairs",
        "_route_length_matched": "route_length_matched",
        "_route_planes": "route_planes",
        "_stitch_planes": "stitch_planes",
        "_strip_tracks_and_vias": "strip_tracks_and_vias",
    },
    "silkrein.schematic": {
        "schematic_inspect": "schematic_inspect",
        "schematic_refine": "schematic_refine",
    },
}

MODULE_OF = {name: module for module, names in ENGINES.items() for name in names}


def load(name: str):
    """The object ``mcp_app.<name>`` stands for. ``AttributeError`` if it names none."""
    module = MODULE_OF.get(name)
    if module is None:
        msg = f"module 'silkrein.server.mcp_app' has no attribute {name!r}"
        raise AttributeError(msg)
    attr = ENGINES[module][name]
    found = import_module(module)
    if hasattr(found, attr):
        return getattr(found, attr)
    return import_module(f"{module}.{attr}")
