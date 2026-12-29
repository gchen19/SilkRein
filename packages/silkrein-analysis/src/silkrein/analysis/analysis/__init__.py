"""Enhanced ERC — power tree, enable tree, chicken-and-egg detection.

See design/phase_13_enhanced_erc.md for the full design.

Two-graph model:
  - ``NetGraph``: bipartite components ↔ nets + per-net/per-pin tag overlays.
  - ``CausalityGraph``: directed "who depends on whom to be alive."

Rule-based annotation is the default source. LLM/user overlays plug in at
the same ``tags`` surface when later phases add them.
"""
from silkrein.analysis.analysis.ac_pdn import (
    CAP_ESL_BY_PACKAGE,
    CAP_ESR_BY_PACKAGE,
    analyze_ac_pdn,
    analyze_pdn_impedance,
    cap_impedance,
    default_cap_model,
    parse_capacitance,
    plane_capacitance,
    self_resonant_freq,
)
from silkrein.analysis.analysis.annotate import (
    annotate,
    classify_net,
    classify_pin_function,
    infer_rail_voltage,
)
from silkrein.analysis.analysis.bus_lines import check_bus_lines
from silkrein.analysis.analysis.checks import (
    check_floating_control_pins,
    check_strap_conflicts,
    check_voltage_mismatch,
)
from silkrein.analysis.analysis.enable_tree import build_enable_tree
from silkrein.analysis.analysis.graph import CausalityGraph, NetGraph, NetTags, PinTags
from silkrein.analysis.analysis.impedance import (
    DEFAULT_TARGET_Z0_OHM,
    DEFAULT_TOLERANCE_PCT,
    analyze_impedance,
    analyze_length_match,
    microstrip_z0,
    parse_stackup,
    solve_height_for_z0,
    solve_width_for_z0,
    stripline_z0,
)
from silkrein.analysis.analysis.layout_rules import (
    DIFF_PAIR_CLASS,
    DIFF_PAIR_USB_CLASS,
    GROUND_CLASS,
    HIGH_CURRENT_POWER_CLASS,
    POWER_CLASS,
    LayoutRulesPatch,
    NetClassAssignment,
    NetClassDefinition,
    SwitcherKeepout,
    apply_layout_rules_to_pro,
    default_class_template,
    derive_layout_rules,
    derive_layout_rules_with_keepouts,
    derive_switcher_keepouts,
    render_rules_report,
)
from silkrein.analysis.analysis.mermaid import render_enable_tree, render_power_tree
from silkrein.analysis.analysis.open_supply_pins import check_open_supply_pins
from silkrein.analysis.analysis.part_wiring import check_part_wiring
from silkrein.analysis.analysis.pdn import (
    COPPER_RHO_OHM_M,
    DEFAULT_ALLOWED_TEMP_RISE_C,
    DEFAULT_COPPER_THICKNESS_M,
    DEFAULT_VIA_PLATING_UM,
    DEFAULT_VIA_RESISTANCE_OHM,
    PDNLoad,
    PDNSink,
    analyze_all_power_rails,
    analyze_pdn,
    check_ampacity,
    check_via_ampacity,
    copper_rho_at,
    segment_currents,
)
from silkrein.analysis.analysis.pdn_sinks import (
    LOAD_PIN_FUNCTIONS,
    LOAD_REF_PREFIXES,
    SOURCE_REF_PREFIXES,
    discover_rail_sinks,
)
from silkrein.analysis.analysis.pin_voltage import (
    PinVoltageEntry,
    build_pin_voltage_overlay,
    check_pin_voltage_tolerance,
)
from silkrein.analysis.analysis.power_cycles import check_power_cycles
from silkrein.analysis.analysis.power_tree import build_power_tree, identify_regulators
from silkrein.analysis.analysis.rail_voltages import rail_voltage_report
from silkrein.analysis.analysis.rf_rules import check_rf_structure_layout, lambda_g_mm
from silkrein.analysis.analysis.sequence import (
    derive_boot_sequence,
    render_sequence_mermaid,
    verify_boot_sequence,
)
from silkrein.analysis.analysis.support_pins import check_support_pins

__all__ = [
    "NetGraph", "CausalityGraph", "NetTags", "PinTags",
    "annotate", "classify_net", "classify_pin_function", "infer_rail_voltage",
    "rail_voltage_report",
    "identify_regulators", "build_power_tree",
    "build_enable_tree",
    "check_floating_control_pins", "check_power_cycles", "check_strap_conflicts",
    "check_open_supply_pins", "check_support_pins", "check_voltage_mismatch",
    "check_bus_lines", "check_part_wiring",
    "PinVoltageEntry", "build_pin_voltage_overlay", "check_pin_voltage_tolerance",
    "derive_boot_sequence", "verify_boot_sequence", "render_sequence_mermaid",
    "render_power_tree", "render_enable_tree",
    "NetClassDefinition", "NetClassAssignment", "LayoutRulesPatch",
    "POWER_CLASS", "HIGH_CURRENT_POWER_CLASS", "GROUND_CLASS",
    "DIFF_PAIR_CLASS", "DIFF_PAIR_USB_CLASS", "default_class_template",
    "derive_layout_rules", "apply_layout_rules_to_pro", "render_rules_report",
    "SwitcherKeepout", "derive_switcher_keepouts",
    "derive_layout_rules_with_keepouts",
    "analyze_pdn", "analyze_all_power_rails", "check_ampacity", "check_via_ampacity",
    "segment_currents", "copper_rho_at",
    "discover_rail_sinks", "LOAD_PIN_FUNCTIONS", "LOAD_REF_PREFIXES",
    "SOURCE_REF_PREFIXES",
    "PDNLoad", "PDNSink",
    "COPPER_RHO_OHM_M", "DEFAULT_COPPER_THICKNESS_M", "DEFAULT_VIA_RESISTANCE_OHM",
    "DEFAULT_VIA_PLATING_UM", "DEFAULT_ALLOWED_TEMP_RISE_C",
    "analyze_impedance", "analyze_length_match", "parse_stackup",
    "microstrip_z0", "stripline_z0", "solve_width_for_z0", "solve_height_for_z0",
    "DEFAULT_TARGET_Z0_OHM", "DEFAULT_TOLERANCE_PCT",
    "check_rf_structure_layout", "lambda_g_mm",
    "analyze_ac_pdn", "analyze_pdn_impedance", "cap_impedance",
    "plane_capacitance", "self_resonant_freq", "parse_capacitance",
    "default_cap_model", "CAP_ESL_BY_PACKAGE", "CAP_ESR_BY_PACKAGE",
]
