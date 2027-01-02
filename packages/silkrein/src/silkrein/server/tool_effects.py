"""What each tool may do to the user's files, sent to a client as MCP annotations (#871).

A client shows or gates a call by two hints: ``readOnlyHint`` and ``destructiveHint``.
Every registered tool is in exactly one of four sets, by the most it can do with *any*
arguments. A tool that writes only when it is given ``out_png`` is therefore no reader.

* ``READS``: leaves every project file and every path it was given as it was. Temporary
  files, the user's cache folder and kicad-cli's own ``.kicad_prl`` (window settings) do
  not count. A paid or rate-limited lookup may still be behind it.
* ``WRITES``: adds or replaces files of its own (a report, a render, an export, a record,
  a run folder), or starts or stops something SilkRein runs. No design file changes.
  ``verify`` and ``design_review`` are here: they leave no report beside the board (#872),
  but each writes its entry in the project's design record.
* ``DESIGN``: can write a board, schematic, project, rules or library file, new or in
  place of one that was there.
* ``LIVE``: changes the board that is open in KiCad, or the batch about to be put on it.

A new tool needs a line here; ``test_mcp_boundary_871`` fails without one. When in doubt take the
later set: a hint that says too little costs a question, one that says too much a file.
"""
from __future__ import annotations

from mcp.types import ToolAnnotations


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


READS = _names("""
    analyze_enable_tree analyze_ibis_eye_tool analyze_ibis_link_tool analyze_impedance_tool
    analyze_length_match_tool analyze_power_tree analyze_reference_plane_continuity_tool
    analyze_reference_plane_crossings_tool analyze_reflection_tool analyze_thermal_tool
    annotate_lcsc_part_numbers antenna_cross_check antenna_estimate audit_assembly_marks
    autorouter_diagnostics board_summary bom_variants_supported build_status
    calculate_land_pattern check_ampacity_tool check_antenna_proximity check_connector_protection
    check_derating_tool check_design_records check_enclosure_fit check_floating_pins
    check_isolation_topology_tool check_mount_agreement check_part_selections
    check_pin_voltage_tolerance_tool check_placement check_power_cycles_tool
    check_rf_coexistence check_rf_structure_layout_tool check_sheets check_spec
    check_strap_conflicts_tool
    check_via_ampacity_tool check_voltage_mismatch_tool compare_antenna_match
    compare_ceramic_antennas compare_fab_quotes component_heights copper_balance_report
    decide_architecture derive_boot_sequence_tool
    derive_isolation_rules_tool derive_layout_rules_tool describe_circuit describe_ibis_model
    describe_net describe_part describe_placement_context describe_region describe_schematic
    describe_schematic_region dft_coverage diagnose_routability diff_boards diff_gerbers_vs_pcb
    diff_schematics enclosure_to_board_outline enclosure_to_solid_spec enhanced_erc_report
    estimate_pcba_cost estimate_process_cost_delta explain_route extract_chip_thermal_data_tool
    extract_isolation_ratings extract_layout_recipe find_3d_model find_alternates find_antennas
    find_footprints find_match_network find_parts find_parts_all find_parts_mouser
    find_wireless_module frame_antenna_states grade_datasheet_placement
    grade_layout_considerations grade_layout_recipe grade_route_layout import_board_outline
    inspect_checkpoint inspect_gerbers ipc_batch_status ipc_check ipc_list_footprints
    kicad_version list_corpus_parts list_design_templates list_fab_profiles
    list_fab_quote_backends list_footprint_backends list_passive_packages list_supply_backends
    list_test_profiles list_unrouted_nets lookup_parts_mouser openems_antenna_in_product
    openems_antenna_isolation openems_antenna_setup_check openems_export_summary
    openems_fit_crosstalk_model openems_plan_region_mesh openems_status plan_antenna
    plan_rf_frontend plan_spec price_bom_mouser quote_board rank_thermal_via_arrays_tool
    recommend_stackup report_bga_escape report_board_craft report_placement_channels
    resolve_circuit_mpns resolve_supply rf_link_budget routability_diagnostics router_backends
    score_schematic search_kicad_library segment_currents_tool select_isolation_barrier server_info
    size_digital_filter_path spice_backend_diagnostics suggest_dev_kit suggest_pin_swaps
    synthesize_distributed_element synthesize_filter synthesize_from_template
    synthesize_matching_network synthesize_power_tree triage_parts validate_against_fab
    validate_footprint verify_boot_sequence_tool
""")

WRITES = _names("""
    analyze_ac_pdn_tool analyze_all_power_rails_tool analyze_pdn_tool antenna_to_touchstone
    check_pinmux check_placement_plan compare_parts compare_routes compare_solutions design_review
    download_jlc_parts_snapshot estimate_reliability export
    export_board_layers_pdf export_fab_package export_pcb_3d export_pin_map
    export_router_brief
    extract_characteristic_curves extract_datasheet_layout extract_electrical_characteristics
    fetch_datasheet fmea_skeleton install_3d_library openems_antenna_gate
    openems_antenna_selftest openems_check_connectivity openems_chip_antenna_check
    openems_frame_antenna openems_measure_crosstalk openems_rf_net_sparams openems_simulate
    openems_simulate_diff_pair openems_simulate_microstrip openems_simulate_net
    plan_isolation_layout plan_placement record_design_change record_part_selection
    record_trace_check render_gerbers render_part render_pcb render_schematic
    report_requirements_trace safety_spacing_report save_electrical_characteristics
    schematic_to_spec spice_compare_candidates spice_monte_carlo spice_simulate
    spice_sweep_parameter spice_worst_case start_library_server stop_build stop_library_server
    trace_requirements tune_antenna_match verify
""")

DESIGN = _names("""
    ensure_project_file
    add_copper_thieving add_part add_teardrops apply_antenna_match apply_layout_rules_tool
    attach_3d_model autoroute build_pcb build_project compose_sheets connect_pins
    cooperative_route
    construct_antenna
    delete_tracks design_nfc_coil fanout fetch_footprint generate_antenna_keepout
    generate_connector generate_footprint generate_footprint_bga generate_footprint_dip
    generate_footprint_qfn generate_footprint_soic generate_footprint_twopad
    generate_impedance_coupons generate_part generate_part_from_mouser generate_rf_fence
    mirror_symbol move_symbol openems_emit_chip_antenna_board openems_emit_coupled_pair
    openems_emit_coupled_stripline openems_synthesize_antenna openems_synthesize_ifa
    panelize_board patch_route place_board place_by_rules place_to_match_datasheet
    plan_test_points refine_region register_layout_recipe remove_part rename_net repair_planes
    resolve_circuit_footprints rotate_symbol route_diff_pairs route_feedback
    route_guide route_in_corridor route_length_matched route_planes route_rf_chain
    route_through_waypoints route_with_intent
    stitch_planes strip_tracks_and_vias sync_board_to_schematic synthesize_design
    synthesize_dual_band_antenna
""")

LIVE = _names("""
    ipc_add_track ipc_add_via ipc_begin_batch ipc_delete_track ipc_delete_via ipc_end_batch
    ipc_flip_footprint ipc_move_footprint ipc_reroute_net ipc_rollback_batch
    ipc_rotate_footprint ipc_set_footprint_layer
""")


def annotations(tool: str) -> ToolAnnotations | None:
    """The hints for ``tool``; ``None`` for one in no set, which a client must take as
    "may do anything" (the protocol's own default)."""
    if tool in READS:
        return ToolAnnotations(readOnlyHint=True, destructiveHint=False)
    if tool in WRITES:
        return ToolAnnotations(readOnlyHint=False, destructiveHint=False)
    if tool in DESIGN or tool in LIVE:
        return ToolAnnotations(readOnlyHint=False, destructiveHint=True)
    return None
