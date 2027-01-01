"""The exit code of tools the general reading gets wrong (#875): ``command/tool_rules.py``.

Every result here is cut from the shape the tool's own code returns.
"""
import re

import pytest
from silkrein.server.command import catalogue
from silkrein.server.command.tool_rules import RULES, matches
from silkrein.server.command.verdict import judge

from tests.util.product_tree import product_files

T, F, N = True, False, None
CLEAN_DRC = {"violations": [], "unconnected_items": []}
EDIT = {"ok": T, "drc_before": CLEAN_DRC, "drc_after": CLEAN_DRC}
ROUTE = {"ok": T, "drc_clean": T}
PACK = {"ok": T, "errors": [], "drc": {"checked": T, "verdict": "pass"}}
NO_GATE = {"ok": F, "antennas": [{"status": "missing"}]}
MODEL = {"target_ohm": 90, "source": "krt"}
PATCHED = {"ok": T, "clean": F, "open": 0, "new_errors": 0, "reason": "x"}
STOPPED = {"ok": F, "pcb_out": "b.kicad_pcb", "reason": "x", "not_clean_reasons": ["x"]}
OFF = "impedance: the 90 ohm target is not met as analyze_impedance reads it"
PIN_DELAY_OFF = ("pin_delay_ps applies to time_matching=True; "
                 "length-only matching ignores package delay")

CASES = [
    # --- the result says that something is wrong
    ("generate_antenna_keepout", {**EDIT, "rules_after": {"ok": T, "counts": {"rules_fail": 1}}},
     1),
    ("generate_antenna_keepout", {**EDIT, "rules_after": {"ok": T, "counts": {"rules_fail": 0}}},
     0),
    ("openems_antenna_gate", {"ok": T, "passed": T, "corners": {"passed": F, "cases": [
        {"name": "er+", "passed": F}]}, "warnings": ["tolerance corner er+ FAILED: x"]}, 0),
    ("openems_antenna_gate", {"ok": T, "passed": F, "corners": {"passed": F}}, 1),
    ("antenna_cross_check", {"ok": T, "is_verdict": F, "gate_passed": F, "cross_check": {
        "agree": T, "not_compared": ["delta_band_pct"]}}, 0),
    ("antenna_cross_check", {"ok": T, "is_verdict": F, "gate_passed": T, "cross_check": {
        "agree": F, "why": ["x"]}}, 1),
    ("antenna_cross_check", {"ok": T, "is_verdict": F, "gate_passed": T, "cross_check": {
        "agree": N, "why": ["x"]}}, 3),
    ("antenna_cross_check", {"ok": F, "error": "no recorded sweep"}, 2),
    ("openems_antenna_gate", {"ok": T, "passed": T, "corners": {"passed": N}}, 3),
    ("openems_antenna_gate", {"ok": T, "passed": T, "corners": N}, 0),
    ("openems_antenna_gate", {"ok": T, "passed": F, "refused_on": "rig", "reasons": ["x"]}, 3),
    ("openems_antenna_gate", {"ok": T, "passed": F, "refused_on": "antenna"}, 1),
    ("openems_antenna_gate", {"ok": T, "passed": N, "stage": "rules", "rule_findings": [{}]}, 1),
    ("schematic_to_spec", {"ok": T, "netlist_check": {"checked": T, "exact": F}}, 1),
    ("schematic_to_spec", {"ok": T, "netlist_check": {"checked": T, "exact": T}}, 0),
    ("describe_circuit", {"ok": T, "conflicting_pads": [{"ref": "U1", "pad": "1"}]}, 1),
    ("synthesize_power_tree", {"ok": T, "warnings": [
        "source current budget 3.000 A exceeds the declared source capability 2.000 A"]}, 1),
    ("decide_architecture", {"ok": T, "decision": {"architecture": "infeasible"}}, 1),
    ("estimate_process_cost_delta", {"ok": T, "changes": [{"name": "HDI", "feasible": F}]}, 1),
    ("build_project", {"ok": T, "lethal_visual_short": {"total": 1}}, 1),
    ("build_project", {"ok": T, "lethal_wire_on_body": {"total": 1}}, 1),
    ("build_project", {"ok": T, "lethal_visual_short": {"total": 0}}, 0),
    ("build_project", {"ok": T, "spec_check": {"checked": T, "counts": {
        "by_severity": {"error": 1, "warning": 0}}}}, 1),
    ("build_project", {"ok": T, "spec_check": {"checked": T, "counts": {
        "by_severity": {"error": 0, "warning": 2}}}}, 0),
    ("place_to_match_datasheet", {"ok": T, "spec_check": {"checked": T, "counts": {
        "by_severity": {"error": 1}}}}, 1),
    ("build_project", {"ok": T, "antenna": {"rules_ok": F}}, 1),
    ("place_to_match_datasheet", {"ok": T, "schematic_erc": {"checked": T, "errors": 2}}, 1),
    ("move_symbol", {"ok": T, "erc_delta": {"errors_before": 0, "errors_after": 2}}, 1),
    ("move_symbol", {"ok": T, "erc_delta": {"errors_before": 2, "errors_after": 2}}, 0),
    ("mirror_symbol", {"ok": T, "lex_delta": {"regressed": T}}, 1),
    ("sync_board_to_schematic", {**EDIT, "net_names": {"renamed": [{}]}}, 1),
    ("sync_board_to_schematic",
     {**EDIT, "drc_after": {**CLEAN_DRC, "schematic_parity": [{"type": "net_conflict"}]}}, 1),
    ("sync_board_to_schematic", {**EDIT, "drc_after": {**CLEAN_DRC, "parity_skipped": "x"}}, 3),
    ("sync_board_to_schematic", EDIT, 0),
    ("panelize_board", {"ok": T, "tab_pad_conflicts": [{"pad": "1"}]}, 1),
    ("panelize_board", {"ok": T, "warnings": ["panel substrate falls into 2 disconnected pieces"]},
     1),
    ("export_pin_map", {"ok": T, "mcus": [{"ref": "U1", "dtc_check": {"ran": T, "ok": F}}]}, 1),
    ("export_pin_map", {"ok": T, "mcus": [{"ref": "U1"}], "compile_check": {
        "ran": F, "reason": "no C compiler"}}, 3),
    ("export_pin_map", {"ok": T, "mcus": [{"ref": "U1"}], "compile_check": {
        "ran": T, "ok": F}}, 1),
    ("place_board", {"ok": T, "report": {"pcb_pose_overridden": ["U1"]}}, 3),
    ("export_pin_map", {"ok": T, "mcus": [{"ref": "U1", "dtc_check": {"ran": T, "ok": T}}]}, 0),
    ("export_pin_map", {"ok": T, "mcus": [{}], "unsupported": [{"ref": "U2"}]}, 3),
    ("export_fab_package", {**PACK, "bom_reports": {"jlcpcb": {"part_check": {
        "checked": T, "counts": {"differs": 1}}}}}, 1),
    ("export_fab_package", {**PACK, "drawings": {"fab_drawing": {"below_fab_floor": ["x"]}}}, 1),
    ("export_fab_package", {**PACK, "warnings": ["unknown pos_variants ['x']; supported: []"]}, 3),
    ("export_fab_package", {**PACK, "antenna_gate": NO_GATE}, 3),
    ("export_fab_package", {**PACK, "antenna_gate": {"ok": F, "antennas": [
        {"status": "refused"}]}}, 1),
    ("export_fab_package", PACK, 0),
    ("export", {"fab_drawing": {"ok": T, "below_fab_floor": ["track 0.1 < 0.127"]}}, 1),
    ("export", {"assembly_drawing": {"ok": T, "dnp": {"disagree": ["R1"]}}}, 1),
    ("route_diff_pairs", {**ROUTE, "diff_pairs": {"routed": [], "failed": ["USB"]}}, 1),
    ("route_diff_pairs", {**ROUTE, "erc_delta": {"before_count": 0, "after_count": 2}}, 1),
    ("route_diff_pairs", {**ROUTE, "impedance_model": MODEL, "warnings": [OFF]}, 1),
    ("route_diff_pairs", {**ROUTE, "impedance_model": {**MODEL, "source": "none"}}, 3),
    ("route_diff_pairs", {**ROUTE, "diff_pairs": {"routed": ["USB"], "failed": []}}, 0),
    ("route_length_matched", {**ROUTE, "match_report": {"all_matched": True},
                              "warnings": [PIN_DELAY_OFF]}, 3),
    ("route_length_matched", {**ROUTE, "match_report": {"all_matched": True},
                              "warnings": []}, 0),
    ("route_in_corridor", {**ROUTE, "corridor_check": {"status": "findings"}}, 1),
    ("route_in_corridor", {**ROUTE, "corridor_check": {"status": "not_checked"}}, 3),
    ("route_in_corridor", {**ROUTE, "corridor_check": {"status": "pass"}}, 0),
    ("route_guide", {**ROUTE, "corridor_check": {"status": "findings"}}, 1),
    ("route_guide", ROUTE, 0),
    ("route_through_waypoints", {**ROUTE, "waypoints": [{"net": "A", "steered": F}]}, 1),
    ("route_through_waypoints", {**ROUTE, "regressed": T}, 1),
    ("route_through_waypoints", {**ROUTE, "waypoints": [{"steered": T}], "skipped": [["B", "x"]]},
     3),
    ("autoroute", {**ROUTE, "netclass_floor_check": {"checked": T, "below_floor": [{}]}}, 1),
    ("autoroute", {**ROUTE, "route_nets_absent": ["X"]}, 3),
    ("design_nfc_coil", {"ok": T, "notes": ["OVER: the coil resonates below the target"]}, 1),
    ("fanout", {"ok": T, "drc_errors_added_by_type": {"clearance": 3}, "drc_delta": {
        "by_kind": {}, "totals": {}}}, 1),
    ("fanout", {"ok": T, "parts": [{"ref": "U1", "ok": F}]}, 1),
    ("fanout", {"ok": T, "parts": [{"ref": "U1", "ok": T}], "drc_errors_added_by_type": {}}, 0),
    ("fanout", {"ok": T, "parts": [], "drc_unrun": "not graded: no report"}, 3),
    ("patch_route", {**PATCHED, "stage": "isolation_gate", "drc_clean": F}, 1),
    ("patch_route", {**PATCHED, "stage": "isolation_unchecked", "drc_clean": N}, 3),
    ("patch_route", {**PATCHED, "stage": "isolation_unchecked", "open": 2}, 1),
    ("patch_route", {**PATCHED, "clean": T, "drc_clean": F}, 0),  # an error it had before
    ("autoroute", {**STOPPED, "stage": "isolation_gate", "drc_clean": F}, 1),
    ("autoroute", {**STOPPED, "stage": "isolation_unchecked", "drc_clean": N}, 3),
    ("autoroute", {**STOPPED, "stage": "isolation_unchecked", "drc_clean": N,
                   "drc_after": CLEAN_DRC}, 3),
    ("autoroute", {**STOPPED, "stage": "isolation_unchecked", "drc_clean": F}, 1),
    ("explain_route", {"ok": T, "clean": F, "open": 0, "new_errors": 0,
                       "notes": ["the route was refused: x"]}, 1),
    ("explain_route", {"ok": T, "clean": T, "open": 0, "new_errors": 0}, 0),
    ("cooperative_route", {"ok": T, "drc_clean": T, "classification": {"diagnosis": {"ok": F}}}, 0),
    ("cooperative_route", {**STOPPED, "stage": "fr_route_failed", "drc_clean": F}, 2),
    # --- something was not checked, or an input was not used
    ("generate_antenna_keepout", {**EDIT, "zone_refill": {
        "refilled": F, "reason": "kicad-cli refill exited 3: x"}}, 3),
    ("generate_antenna_keepout", {**EDIT, "zone_refill": {
        "refilled": F, "reason": "no copper pour on the board"}}, 0),
    ("find_parts_all", {"ok": T, "count": 0, "sources": {
        "digikey": {"searched": F, "skipped": "no key"},
        "lcsc": {"searched": T, "error": "timeout"}}}, 2),
    ("find_parts_all", {"ok": T, "count": 3, "sources": {
        "digikey": {"searched": T}, "lcsc": {"searched": T, "error": "timeout"}}}, 3),
    ("resolve_supply", {"ok": T, "best": {}, "sources": {
        "digikey": {"skipped": "no key"}, "lcsc": {"searched": T}}}, 0),
    ("annotate_lcsc_part_numbers", {"ok": T, "report": {"unresolved": [{"ref": "U1"}]}}, 1),
    ("annotate_lcsc_part_numbers", {"ok": T, "report": {"jlc_catalog": {"error": "x"}}}, 3),
    ("lookup_parts_mouser", {"ok": T, "skipped": ["LM"], "errors": [], "listings": [{}]}, 3),
    ("estimate_pcba_cost", {"ok": T, "components": {"missing": ["C1"]}}, 3),
    ("check_enclosure_fit", {"fits": T, "unverifiable_count": 1, "unverified_refs": []}, 3),
    ("check_placement_plan", {"ok": T, "errors": 0, "applied": {"not_in_spec": ["R9"]}}, 3),
    ("openems_antenna_in_product", {"ok": T, "cases": [{"name": "c", "healthy": F}]}, 3),
    ("openems_antenna_isolation", {"ok": T, "antennas": [{"healthy": F}]}, 3),
    ("openems_chip_antenna_check", {"ok": T, "passed": T, "counts": {"unverified": 2}}, 3),
    ("openems_simulate_diff_pair", {"ok": T, "validation": {"passive": F}}, 3),
    ("openems_simulate_microstrip", {"ok": T, "agreement": {"run_health": ["non-passive"]}}, 3),
    ("openems_simulate", {"ok": T, "engine_health": {
        "verdict": "decayed", "conductor_fallback": {"fell_back": T}}}, 3),
    ("openems_simulate", {"ok": T, "engine_health": {
        "verdict": "decayed", "healthy": T, "conductor_fallback": {"fell_back": F}}}, 0),
    ("segment_currents_tool", {"ok": T, "excluded_sinks": ["sink U1.1 unrouted"]}, 3),
    ("analyze_ac_pdn_tool", {"ok": T, "within_target": T, "load": {"applied": F}}, 3),
    ("analyze_ac_pdn_tool", {"ok": T, "within_target": T, "load": N}, 0),
    ("synthesize_filter", {"ok": T, "meets_spec": T, "opamp_check": {"unknown_keys": ["gbw"]}}, 3),
    ("spice_compare_candidates", {"ok": T, "complete": F, "rows": [{"status": "model_failed"}]},
     3),
    ("spice_simulate", {"ok": T, "measured_failed": ["tset"]}, 3),
    ("triage_parts", {"ok": T, "selection_ok": T, "datasheet": {"problems": ["x"]}}, 3),
    ("compare_parts", {"ok": T, "selection_ok": T, "warnings": ["nothing was written: x"]}, 3),
    ("connect_pins", {"ok": T, "erc_delta": {"error": "kicad-cli erc failed"}}, 3),
    ("enclosure_to_board_outline", {"mounting_holes": [{"name": "M1", "in_bounds": F}]}, 3),
    ("render_part", {"ok": T, "warnings": ["symbol render failed: x"]}, 3),
    ("compare_fab_quotes", {"ok": T, "quotes": [{}], "failures": [{}]}, 3),
    ("openems_synthesize_antenna", {"ok": T, "met": T, "bare": {"error": "x"}}, 3),
    ("analyze_pdn_tool", {"ok": T, "within_budget": T, "png_error": "x"}, 3),
    ("analyze_thermal_tool", {"parts": [{"ref": "U1", "status": "not_assessed"}],
                              "convection": {"converged": T}}, 3),
    ("design_review", {"ok": T, "verdict": "pass", "rail_voltages": {"unmatched": ["VBTA"]}}, 3),
    ("dft_coverage", {"ok": F, "checked": F, "error": "nothing_checked",
                      "reason": "b.kicad_pcb has 0 nets"}, 3),
    ("validate_against_fab", {"ok": T, "violations": [], "warnings": [
        {"rule": "stencil review", "message": "no routed_pcb was given"}]}, 3),
    ("dft_coverage", {"ok": T, "violations": [], "warnings": [
        {"rule": "must_cover_net_absent", "net": "VBTA"}]}, 3),
    ("check_voltage_mismatch_tool", {"violations": [], "parts_compared": 2, "datasheet_pins": [],
                                     "datasheet_warnings": ["no part matches"]}, 3),
    ("check_voltage_mismatch_tool", {"violations": [], "parts_compared": 2, "datasheet_pins": [{}],
                                     "datasheet_warnings": ["no part matches"]}, 0),
    ("verify_boot_sequence_tool", {"ok": T, "violations": [], "warnings": [
        {"undecided": [{"ref": "U1"}]}]}, 3),
    ("derive_isolation_rules_tool", {"ok": T, "skipped": [{"reason": "domain_owns_no_nets"}]}, 3),
    ("copper_balance_report", {"ok": T, "flags": [], "fills": {"refilled": F, "reason": "x"}}, 3),
    ("copper_balance_report", {"ok": T, "flags": [], "fills": {
        "refilled": F, "reason": "zone_fill='stored'"}}, 0),
    ("describe_schematic_region", {"ok": T, "violations_error": "x"}, 3),
    ("build_project", {"ok": T, "fiducials": {"count": 0, "pattern": {"shape": "insufficient"}}},
     3),
    ("build_project", {"ok": T, "schematic_sync": {"synced": F, "reason": "x"}}, 3),
    ("build_project", {"ok": T, "draw": {"entries": [{"decision": "declined"}]}}, 3),
    ("build_project", {"ok": T, "draw": {"entries": [{"decision": "posed"}]}}, 0),
    ("build_pcb", {"ok": T, "placement": {"legal": T, "pcb_pose_overridden": ["J1"]}}, 3),
    ("build_project", {"ok": T, "warnings": ["spec: parts[0].valeu is a key nothing reads"]}, 3),
    ("place_to_match_datasheet", {"ok": T, "warnings": [
        "datasheet_ref 'x' did NOT drive placement (mode=side_hint)"]}, 3),
    ("extract_electrical_characteristics", {"ok": T, "status": "needs_table"}, 3),
    ("extract_characteristic_curves", {"ok": T, "status": "extracted", "not_read": [{}]}, 3),
    ("extract_chip_thermal_data_tool", {"ok": T, "composable": {"value_k_w": N}}, 3),
    ("extract_datasheet_layout", {"ok": T, "verification": {"matched": 0}}, 3),
    ("find_match_network", {"ok": T, "topology": N}, 3),
    ("plan_rf_frontend", {"ok": T, "plan": {"line": {"width_mm": N}}}, 3),
    ("route_rf_chain", {"ok": T, "warnings": ["U1: no ground via was seated"]}, 3),
    ("describe_placement_context", {"ok": T, "unresolved": [{"ref": "U1"}]}, 3),
    ("route_feedback", {"ok": T, "stopped_because": "round_cap", "drc_unchecked": 2}, 3),
    ("list_fab_profiles", {"ok": T, "refused_files": [{}]}, 3),
    ("plan_test_points", {"ok": T, "skipped": [{"reason": "net not present on the board"}]}, 3),
    # --- a good result
    ("plan_test_points", {"ok": T, "skipped": [], "coverage_before": {
        "ok": F, "must_cover_uncovered": ["VBUS"]}}, 0),
    ("generate_antenna_keepout", {**EDIT, "chip_clearance_before": {"status": "fail"},
                                  "chip_clearance_after": {"status": "pass"}}, 0),
    ("openems_synthesize_ifa", {"ok": T, "converged": T, "scaling_law": {"ok": F},
                                "antenna_depth": {"max_mm": N, "fits": N}}, 0),
    ("openems_synthesize_ifa", {"ok": T, "converged": T, "antenna_depth": {
        "max_mm": 5.0, "fits": F}}, 1),
    ("check_spec", {"ok": T, "counts": {"by_severity": {"error": 0, "warning": 1}},
                    "findings": [{"severity": "warning"}]}, 0),
    ("check_spec", {"ok": F, "counts": {"by_severity": {"error": 1}},
                    "findings": [{"severity": "error"}]}, 1),
    ("select_isolation_barrier", {"ok": T, "best": {}, "counts": {"failed": 1},
                                  "qualified": [{}], "failed": [{}], "reason": "x"}, 0),
    ("select_isolation_barrier", {"ok": F, "failed": [{}], "counts": {"failed": 1},
                                  "reason": "NO candidate qualifies"}, 1),
    ("analyze_ibis_link_tool", {"ok": T, "edges": {"rising": {"verdict": "ok"}}, "validation": {
        "ok": T, "passed": F, "validated": F}}, 3),
    ("spice_monte_carlo", {"ok": T, "limits": {"max": 1}, "pass_rate": 1.0}, 0),
    ("spice_monte_carlo", {"ok": T, "limits": {"max": 1}, "pass_rate": 0.4}, 1),
    ("spice_worst_case", {"ok": T, "limits": N, "pass": N}, 0),
    ("spice_worst_case", {"ok": T, "limits": {"max": 1}, "pass": N}, 3),
    ("autoroute", {**ROUTE, "engine_chosen": "freerouting", "engines": {
        "freerouting": {"ok": T, "drc_clean": T}, "krt": {"ok": T, "drc_clean": F},
        "trouting": {"ok": F, "error": "not installed"}}}, 0),
    ("autorouter_diagnostics", {"backend": "freerouting", "available": T, "reason": ""}, 0),
    ("validate_against_fab", {"ok": T, "violations": [], "not_checked": [{"rule": "x"}]}, 0),
    ("diff_boards", {"ok": T, "changed_sections": [], "not_compared": ["x"]}, 0),
    ("check_rf_coexistence", {"ok": T, "coexistence_ok": T, "findings": [],
                              "not_checked": ["x"]}, 0),
    ("check_rf_coexistence", {"ok": T, "coexistence_ok": N, "findings": [
        {"severity": "warning"}]}, 3),
    ("check_rf_coexistence", {"ok": T, "coexistence_ok": F, "findings": [
        {"severity": "error"}]}, 1),
    ("check_pin_voltage_tolerance_tool", {"violations": [], "compared": 5, "not_compared": 3,
                                          "not_assessed": []}, 0),
    ("check_isolation_topology_tool", {"checked": T, "ok": T, "violations": [], "crossings": [
        {"part": "U1", "ok": T}], "counts": {"errors": 0, "crossings": 1}}, 0),
    ("check_floating_pins", {"violations": [], "waits_for_driver": [{"confirmed": T}]}, 0),
    ("check_floating_pins", {"violations": [], "waits_for_driver": [{"confirmed": F}]}, 3),
    ("describe_schematic_region", {"ok": T, "violations": [{"tier": "cosmetic"}]}, 0),
    ("build_project", {"ok": T, "work_bound": {"ran": F, "reason": "the rule layout drew it"}},
     0),
    # --- the tool could not finish
    ("spice_simulate", {"ok": F, "errors": ["singular matrix"]}, 2),
    ("spice_monte_carlo", {"ok": F, "errors": ["nominal run failed: x"]}, 2),
    ("spice_sweep_parameter", {"ok": F, "points": [], "failures": [{"error": "x"}]}, 2),
    ("synthesize_design", {"ok": F, "status": "sim_failed", "why": "ngspice"}, 2),
    ("export_pcb_3d", {"ok": F, "returncode": 1, "stderr": "Failed to load board"}, 2),
    ("annotate_lcsc_part_numbers", {"ok": F, "report": {"error": "lcsc backend unavailable"}}, 2),
    ("price_bom_mouser", {"ok": F, "total_cost": N, "errors": ["lookup failed: timeout"]}, 2),
    ("lookup_parts_mouser", {"ok": T, "errors": ["HTTP 500"], "listings": []}, 2),
    ("compare_fab_quotes", {"ok": F, "quotes": [], "failures": [{}]}, 2),
    ("generate_part_from_mouser", {"ok": F, "generate_part": {"ok": F, "error": "x"}}, 2),
    ("openems_synthesize_ifa", {"ok": T, "converged": T, "board": {"error": "disk full"}}, 2),
    ("export_board_layers_pdf", {"ok": F, "path": N, "stderr": "x"}, 2),
    ("inspect_gerbers", {"ok": F, "layers": [], "errors": ["not a directory: x"]}, 2),
    ("diff_gerbers_vs_pcb", {"ok": F, "checks": [], "errors": ["no such pcb: x"]}, 2),
    ("diff_gerbers_vs_pcb", {"ok": F, "checks": [{"ok": F}], "errors": ["size differs"]}, 1),
    ("render_gerbers", {"ok": F, "composite": N, "errors": ["x"]}, 2),
    ("audit_assembly_marks", {"ok": F, "findings": [{"ref": "?", "status": "unreadable"}]}, 2),
    # --- the measurement does not count
    ("openems_synthesize_antenna", {"ok": T, "met": F, "stop_reason": "not solved: max_solves=0"},
     3),
    ("frame_antenna_states", {"ok": T, "all_bands_covered": F, "quality": {"trusted": F}}, 3),
    ("compare_parts", {"ok": T, "selection_ok": F, "verdict": {"state": "unchecked"}}, 3),
    ("compare_parts", {"ok": T, "selection_ok": F, "verdict": {"state": "fails"}}, 1),
    ("check_part_selections", {"ok": F, "changed": [], "parts": [{"status": "unknown"}]}, 3),
    ("check_part_selections", {"ok": F, "changed": ["U1"], "parts": [{"status": "unknown"}]}, 1),
    ("check_placement", {"ok": T, "legal": F, "errors": 0, "unchecked": ["drc: run_drc=False"]},
     3),
    ("rf_link_budget", {"ok": T, "link_closed": T, "findings": [{"severity": "warning"}]}, 3),
    ("rf_link_budget", {"ok": T, "link_closed": T, "findings": [{"severity": "info"}]}, 0),
    # --- the work was done and graded: a finding, not a refusal
    ("autoroute", {"ok": F, "drc_clean": F, "pcb_out": "b", "reason": "it ADDED DRC errors"}, 1),
    ("autoroute", {"ok": F, "reason": "no router"}, 2),
    ("add_teardrops", {**EDIT, "ok": F, "reason": "the board got worse"}, 1),
    ("build_pcb", {"ok": F, "reason": "x", "outline_fit": {"checked": T, "ok": F}}, 1),
    ("derive_boot_sequence_tool", {"ok": F, "reason": "No boot order", "blocked_by": [{}]}, 1),
    ("ipc_add_via", {"ok": F, "error": "via_net_changed", "reason": "x"}, 1),
]


@pytest.mark.parametrize(("name", "result", "code"), CASES,
                         ids=[f"{i}-{n}-{c}" for i, (n, _r, c) in enumerate(CASES)])
def test_the_exit_code(name, result, code):
    word, why, got = judge(name, result)
    assert got == code, f"{word}: {why}"
    assert why or code == 0


def test_a_warning_is_on_the_verdict_line():
    word, why, code = judge("openems_antenna_gate", {
        "ok": T, "passed": T, "corners": {"passed": F},
        "warnings": ["tolerance corner er+ FAILED, 1.2 dB over the |S11| limit"]})
    assert (word, code) == ("CLEAN", 0)
    assert "er+ FAILED" in why


def test_a_numeric_warning_count_does_not_crash_judge():
    """``check_placement`` returns ``warnings`` as a count, not a list (#1012)."""
    word, why, code = judge("check_placement", {
        "ok": T, "legal": T, "errors": 0, "warnings": 2, "counts": {}})
    assert (word, code) == ("CLEAN", 0)
    assert "2 warnings" in why
    assert judge("check_placement", {
        "ok": T, "legal": T, "errors": 0, "warnings": 0, "counts": {}})[2] == 0
    gap_word, gap_why, gap_code = judge("delete_tracks", {
        "ok": T, "warnings": ["verify skipped: no kicad-cli"]})
    assert (gap_word, gap_code) == ("INCOMPLETE", 3)
    assert "verify skipped: no kicad-cli" in gap_why


def _paths():
    for tool, rule in RULES.items():
        for conditions in (rule.wrong, rule.open, rule.stop, rule.void, rule.good, rule.note,
                           rule.ignore):
            for condition in conditions:
                head, _, tail = condition.partition(" if ")
                for term in (tail or head).split(" & ") + ([head] if tail else []):
                    yield tool, re.split(r"[=<>~]", term, maxsplit=1)[0]


def test_a_rule_names_a_tool_and_keys_that_exist():
    """A renamed tool or key would switch its rule off in silence."""
    assert [t for t in RULES if catalogue.module_of(t) is None] == []
    source = "\n".join(p.read_text(encoding="utf-8") for p in product_files().values()
                       if "server/command" not in p.as_posix())
    words = set(re.findall(r"""["'](\w+)["']|\b(\w+)(?::[^=\n]+)?=""", source))
    words = {w for pair in words for w in pair}
    gone = {(tool, key) for tool, path in _paths()
            for key in path.replace("[]", "").split(".") if key and key not in words}
    assert gone == set()


@pytest.mark.parametrize(("condition", "holds"), [
    ("a.b=false", True), ("a.b=true", False), ("a.c=null", True), ("a.x=null", False),
    ("rows[].n>0", True), ("rows[].n>5", False), ("rows=2", True), ("none=0", True),
    ("text~^two", True), ("text~^one", False), ("rate<1", True), ("a.b=false & rows=2", True),
    ("a.b=false & rows=3", False),
])
def test_a_condition(condition, holds):
    result = {"a": {"b": False, "c": None}, "rows": [{"n": 1}, {"n": 2}], "none": [],
              "text": "two words", "rate": 0.4}
    assert (matches(condition, result) is not None) is holds
