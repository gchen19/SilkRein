"""kicad_mcp MCP server — tool registration and entry point.

SR-604: this module used to hold all 139 tool bodies inline (5287 lines). The
bodies moved VERBATIM into ``silkrein/server/tools/<domain>.py`` (then
``kicad_mcp/tools/``); the FastMCP instance and its structured-error /
path-confinement / offload plumbing moved into ``mcp_app.py``.

This file now does three things, in order:
  1. re-export the plumbing (``mcp``, ``_OFFLOAD_ENABLED``, the helpers) so
     existing ``kicad_mcp.server.X`` references keep resolving;
  2. import every tool module — registration is an import side effect;
  3. re-export the tool functions that existed at the SR-604 split by name,
     because the test suite and direct Python callers import them off
     ``server`` and rely on getting the UNWRAPPED original (see
     ``_install_structured_errors``). Not every tool: of today's 258, the 35
     openEMS tools and 32 added since the split (``server_info``,
     ``recommend_stackup``, ``fanout``, ...) are imported from their own
     module (``silkrein.server.tools.<domain>``, ``silkrein.em.openems.server``).
"""
# Phase 7c — attach the openEMS full-wave SI tools (separate sub-package; gates
# on OpenEMSBackend.available() and degrades cleanly where the engine is absent,
# like the ngspice / Freerouting backends). Safe to call without the bindings —
# the heavy imports are deferred into the tool bodies.
from silkrein.em.openems.server import register as _register_openems
from silkrein.server.design_record_writers import keeps_openems_records as _keeps_openems_records
from silkrein.server.instructions import install as _install_instructions
from silkrein.server.mcp_app import *
from silkrein.server.mcp_app import (  # underscored, so NOT starred;
    _HOME,
    _INPUT_ERRORS,
    _MAX_WORKERS,
    _NAME_ARG_NAMES,
    _OFFLOAD_ENABLED,
    _PATH_ARG_NAMES,
    _WS_ENV,
    _annotate_lcsc_part_numbers,
    _autoroute,
    _bga,
    _bounded_offload_limiter,
    _build_pcb,
    _build_project,
    _call_log,
    _check_enclosure_fit,
    _check_mount_agreement,
    _cli,
    _confine,
    _cooperative_route,
    _datasheet_grade_dict,
    _decide_architecture,
    _describe_circuit,
    _diagnose_routability,
    _dip,
    _enclosure_to_board_outline,
    _enclosure_to_solid_spec,
    _erc_completeness,
    _fetch_footprint,
    _find_parts_all,
    _generate_antenna_keepout,
    _generate_rf_fence,
    _guard_path_kwargs,
    _height_report,
    _install_structured_errors,
    _list_fab_profiles,
    _list_router_backends,
    _list_templates,
    _list_unrouted_nets,
    _offload_max_workers,
    _parse_board_spec,
    _placer_config,
    _qfn,
    _registered_backends,
    _repair_planes,
    _resolve_recipe,
    _resolve_sch_pcb,
    _resolve_supply,
    _route_diff_pairs,
    _route_length_matched,
    _route_planes,
    _sanitize_message,
    _size_digital_filter_path,
    _soic,
    _stitch_planes,
    _strip_tracks_and_vias,
    _synthesize_design,
    _synthesize_distributed_element,
    _synthesize_filter,
    _synthesize_from_template,
    _synthesize_matching_network,
    _synthesize_power_tree,
    _tool_error_result,
    _twopad,
    _validate_against_fab,
    _workspace_root,
    mcp,  # tests and callers reach for these off `server`
)
from silkrein.server.tool_descriptions import dedent_registered as _dedent_descriptions
from silkrein.server.tool_descriptions import drop_schema_titles as _drop_schema_titles
from silkrein.server.tools.analysis import (
    analyze_enable_tree,
    analyze_power_tree,
    analyze_thermal_tool,
    check_floating_pins,
    check_pin_voltage_tolerance_tool,
    check_power_cycles_tool,
    check_strap_conflicts_tool,
    check_voltage_mismatch_tool,
    derive_boot_sequence_tool,
    enhanced_erc_report,
    extract_chip_thermal_data_tool,
    rank_thermal_via_arrays_tool,
    verify_boot_sequence_tool,
)
from silkrein.server.tools.antenna import (
    antenna_to_touchstone,
    apply_antenna_match,
    check_antenna_proximity,
    check_rf_coexistence,
    compare_antenna_match,
    find_match_network,
    plan_rf_frontend,
    rf_link_budget,
    route_rf_chain,
    tune_antenna_match,
)
from silkrein.server.tools.authoring import (
    build_pcb,
    build_project,
    build_status,
    describe_schematic_region,
    export_board_layers_pdf,
    mirror_symbol,
    move_symbol,
    refine_region,
    render_pcb,
    render_schematic,
    rotate_symbol,
    score_schematic,
)
from silkrein.server.tools.block_sheets import check_sheets, compose_sheets
from silkrein.server.tools.board_sync import sync_board_to_schematic
from silkrein.server.tools.build_control import stop_build
from silkrein.server.tools.characteristic_curves import extract_characteristic_curves
from silkrein.server.tools.connector_protection import check_connector_protection
from silkrein.server.tools.core import (
    describe_schematic,
    design_review,
    export,
    kicad_version,
    verify,
)
from silkrein.server.tools.design_records import (
    check_design_records,
    record_design_change,
)
from silkrein.server.tools.electrical_characteristics import (
    extract_electrical_characteristics,
    save_electrical_characteristics,
)
from silkrein.server.tools.fab import (
    bom_variants_supported,
    diff_boards,
    diff_gerbers_vs_pcb,
    export_fab_package,
    inspect_gerbers,
    list_fab_profiles,
    render_gerbers,
    safety_spacing_report,
    validate_against_fab,
)
from silkrein.server.tools.firmware import (
    check_pinmux,
    export_pin_map,
)
from silkrein.server.tools.footprints import (
    check_mount_agreement,
    fetch_footprint,
    generate_footprint_bga,
    generate_footprint_dip,
    generate_footprint_qfn,
    generate_footprint_soic,
    generate_footprint_twopad,
    list_footprint_backends,
    list_passive_packages,
    list_supply_backends,
)
from silkrein.server.tools.ipc import (
    ipc_add_track,
    ipc_add_via,
    ipc_batch_status,
    ipc_begin_batch,
    ipc_check,
    ipc_delete_track,
    ipc_delete_via,
    ipc_end_batch,
    ipc_flip_footprint,
    ipc_list_footprints,
    ipc_move_footprint,
    ipc_reroute_net,
    ipc_rollback_batch,
    ipc_rotate_footprint,
    ipc_set_footprint_layer,
)
from silkrein.server.tools.mech_3d import (
    attach_3d_model,
    check_enclosure_fit,
    component_heights,
    enclosure_to_board_outline,
    enclosure_to_solid_spec,
    export_pcb_3d,
    find_3d_model,
    import_board_outline,
    install_3d_library,
)
from silkrein.server.tools.package_lands import (
    calculate_land_pattern,
    generate_footprint,
    search_kicad_library,
    validate_footprint,
)
from silkrein.server.tools.part_selection import (
    check_part_selections,
    compare_parts,
    compare_solutions,
    record_part_selection,
)
from silkrein.server.tools.parts import (
    annotate_lcsc_part_numbers,
    describe_part,
    download_jlc_parts_snapshot,
    fetch_datasheet,
    find_alternates,
    find_antennas,
    find_parts,
    find_parts_all,
    find_parts_mouser,
    find_wireless_module,
    generate_connector,
    generate_part,
    generate_part_from_mouser,
    list_corpus_parts,
    lookup_parts_mouser,
    price_bom_mouser,
    render_part,
    resolve_circuit_footprints,
    resolve_circuit_mpns,
    resolve_supply,
    suggest_dev_kit,
    triage_parts,
)
from silkrein.server.tools.pin_swaps import suggest_pin_swaps
from silkrein.server.tools.placement import (
    extract_datasheet_layout,
    grade_datasheet_placement,
    grade_layout_considerations,
    grade_layout_recipe,
    grade_route_layout,
    place_board,
    place_by_rules,
    place_to_match_datasheet,
)
from silkrein.server.tools.placement_plan import check_placement_plan, plan_placement
from silkrein.server.tools.query import (
    board_summary,
    check_spec,
    describe_circuit,
    describe_net,
    describe_region,
    find_footprints,
    plan_spec,
)
from silkrein.server.tools.quoting import (
    compare_fab_quotes,
    estimate_pcba_cost,
    estimate_process_cost_delta,
    list_fab_quote_backends,
    quote_board,
)
from silkrein.server.tools.recipes import (
    extract_layout_recipe,
    register_layout_recipe,
)
from silkrein.server.tools.reliability import estimate_reliability, fmea_skeleton
from silkrein.server.tools.route_explain import explain_route, patch_route
from silkrein.server.tools.route_measure import compare_routes
from silkrein.server.tools.router_brief import export_router_brief
from silkrein.server.tools.routing import (
    add_teardrops,
    autoroute,
    autorouter_diagnostics,
    cooperative_route,
    diagnose_routability,
    list_unrouted_nets,
    repair_planes,
    routability_diagnostics,
    route_diff_pairs,
    route_length_matched,
    route_planes,
    route_through_waypoints,
    router_backends,
    stitch_planes,
    strip_tracks_and_vias,
)
from silkrein.server.tools.routing_guide import (
    route_guide,
    route_in_corridor,
)
from silkrein.server.tools.runtime import (
    inspect_checkpoint,
    start_library_server,
    stop_library_server,
)
from silkrein.server.tools.schematic_circuit import (
    add_part,
    connect_pins,
    remove_part,
)
from silkrein.server.tools.schematic_diff import diff_schematics
from silkrein.server.tools.schematic_import import schematic_to_spec
from silkrein.server.tools.signal_integrity import (
    analyze_ac_pdn_tool,
    analyze_all_power_rails_tool,
    analyze_ibis_eye_tool,
    analyze_ibis_link_tool,
    analyze_impedance_tool,
    analyze_length_match_tool,
    analyze_pdn_tool,
    analyze_reference_plane_continuity_tool,
    analyze_reflection_tool,
    apply_layout_rules_tool,
    check_ampacity_tool,
    check_rf_structure_layout_tool,
    check_via_ampacity_tool,
    derive_layout_rules_tool,
    describe_ibis_model,
    generate_antenna_keepout,
    generate_rf_fence,
    segment_currents_tool,
)
from silkrein.server.tools.spice import (
    spice_backend_diagnostics,
    spice_compare_candidates,
    spice_monte_carlo,
    spice_simulate,
    spice_sweep_parameter,
    spice_worst_case,
)
from silkrein.server.tools.synthesis import (
    decide_architecture,
    list_design_templates,
    size_digital_filter_path,
    synthesize_design,
    synthesize_distributed_element,
    synthesize_filter,
    synthesize_from_template,
    synthesize_matching_network,
    synthesize_power_tree,
)
from silkrein.server.tools.traceability import (
    record_trace_check,
    report_requirements_trace,
    trace_requirements,
)
from silkrein.server.wire_boundary import install as _install_wire_boundary

_register_openems(mcp, wrap=_keeps_openems_records)
# #500: every Python sends the same dedented description, the one the docstring
# ratchet measures (3.12 would otherwise send each docstring's indentation too).
_dedent_descriptions(mcp)
_drop_schema_titles(mcp)        # #874: each says only the argument's name again
# #402: the text a client gets at ``initialize``; last, so it names only tools that
# are registered under this process's tool profile.
_install_instructions(mcp)
# #871: what a client sees of every call (refusals as errors, hints, our version).
_install_wire_boundary(mcp)


def main() -> None:
    import sys
    if sys.argv[1:] not in ([], ["serve"]):
        # #856: a console script made before #875 still starts here. Words after the
        # name are a command, never a reason to serve in silence and exit 0.
        from silkrein.server.command import main as command
        return command()
    # SR-1795: say which code this server is running before serving anything —
    # stderr, so the stdio protocol on stdout is untouched.
    from silkrein.server import server_provenance
    p = server_provenance.provenance()
    if p["git_sha"]:
        print(f"silkrein: {p['package_dir']} @ {p['git_sha'][:8]} "
              f"({p['branch'] or 'detached'}{', dirty' if p['dirty'] else ''}); "
              f"behind origin/main: {p['behind_main']}", file=sys.stderr)
    else:
        from silkrein.server import release_manifest
        print(f"silkrein: {release_manifest.manifest()['release']}, installed in "
              f"{p['package_dir']}", file=sys.stderr)
    warn = server_provenance.staleness_warning()
    if warn:
        print(f"silkrein: WARNING {warn}", file=sys.stderr)
    # SR-2584: which tool surface this process registered.
    from silkrein.server import tool_profiles
    tp = tool_profiles.report(mcp)
    print(f"silkrein: tool profile {tp['name']!r}: {tp['tool_count']} tools "
          f"({tp['withheld']} withheld; {tool_profiles.ENV} selects)", file=sys.stderr)
    # Which coding agent launched this process, when its markers say so.
    from silkrein.core.agent_env import from_environ, selected_model
    host = from_environ()
    if host["name"]:
        picked = selected_model(host["name"])
        print(f"silkrein: agent {host['name']} ({host['source']}); "
              f"model {picked['model'] or 'unknown to the server'}", file=sys.stderr)
    # SR-2257: serve on a private duplicate of fd 1, so an engine that redirects
    # stdout into its log (openEMS, for the length of a solve) cannot swallow
    # the heartbeat and the replies with it.
    from silkrein.server import stdio_guard
    stdio_guard.run(mcp)


if __name__ == "__main__":
    main()
