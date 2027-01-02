"""What a check judged, beside what it found: the ``assessment`` block (#846).

``ok`` means "the call ran" in most tools and "the design passed" in some, and a result with
no findings looks the same whether forty nets were judged or none. Every checking tool's
result therefore carries one more key, and no other field changes::

    "assessment": {"verdict": "clean", "judged": 40, "not_judged": 0, "unit": "nets"}

``verdict`` is the reading the command line prints (:func:`.command.verdict.judge`), so the
two cannot drift apart, with one thing added: ``clean`` needs something that was judged.

* ``clean``: nothing wrong in what was judged. ``not_judged`` says what it does not cover.
* ``pass_with_waivers``: clean but for checks a named person accepted, or for parts and pins
  the spec leaves open on purpose (``check_spec``).
* ``findings``: something is wrong.
* ``incomplete``: nothing wrong was found, and this is no pass. ``why`` says what is open.
* ``not_assessed``: there was nothing to judge, or the tool could not.

``judged`` and ``not_judged`` count in ``unit``; ``judged`` is null when the result does not
say. A thing judged in part is in both. A refused call (``ok: false`` with a reason) has no
block, and neither has a tool that does or describes something and judges nothing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from silkrein.core.ignored_checks import PASS_WITH_WAIVERS
from silkrein.server.command import verdict
from silkrein.server.command.tool_rules import matching, values

KEY = verdict.ASSESSMENT
CLEAN, FINDINGS = "clean", "findings"
INCOMPLETE, NOT_ASSESSED = "incomplete", "not_assessed"
WHY_CHARS = 300


@dataclass(frozen=True)
class Counted:
    """Where one tool's result says how much it judged.

    A term is a path of :mod:`.command.tool_rules`: alone it counts what the value holds (a
    number is itself), ``path!`` counts the values that are not null, ``path=word`` those that
    match, and a leading ``-`` takes the count away. ``absent`` is what ``judged`` is when the
    result has none of its terms: null, or 0 for a tool that leaves out what did not run."""

    unit: str
    judged: tuple[str, ...]
    not_judged: tuple[str, ...] = ()
    absent: int | None = None


_ROUTED = Counted("routed boards", ("drc_clean!",), ("drc_clean=null",))
_CORRIDOR = Counted("routed boards", _ROUTED.judged,
                    (*_ROUTED.not_judged, "corridor_check.status=not_checked"))
_AMPACITY = Counted("nets", ("nets[].all_within_budget!",),
                    ("nets[].all_within_budget=null", "not_checked"))
_SPICE_LIMITS = ("limits=null",)

#: Every tool that judges a design or a file. One that is in neither this table nor
#: :data:`NOT_A_CHECK` fails ``test_assessment_846.py``.
COUNTED: dict[str, Counted] = {
    # everything at once
    "verify": Counted(
        "checks", ("erc_completeness.errors!", "drc.report!", "bring_up.assessed",
                   "legibility.sheets_scored"),
        ("erc_completeness.checked=false", "erc_completeness.skipped!", "drc.skipped!",
         "drc.parity_skipped!", "drc.parity_unjudged!", "bring_up.status=not_assessed",
         "legibility.status=not_assessed",
         "erc_completeness.project_ignored_checks", "drc.project_ignored_checks",
         "bring_up.not_assessed", "bring_up.partly_assessed", "bring_up.failed",
         "legibility.not_scored"),
        absent=0),
    "design_review": Counted("checks", ("passed", "with_findings", "partly_assessed"),
                             ("not_assessed", "partly_assessed", "failed", "waived")),
    # the schematic
    "enhanced_erc_report": Counted(
        "pins, power dependencies, bus lines, crystals, address pairs, LEDs, diodes, op-amps "
        "and supplies",
        ("enable_tree.control_pins", "cycles.dependencies", "support_pins.support_pins",
         "i2c_pullups.lines", "open_supply_pins.supply_pins",
         # a row that was left undecided was not judged
         "usb_c_cc.pins", "-usb_c_cc.not_assessed", "crystal_load.crystals",
         "-crystal_load.not_assessed", "i2c_addresses.pairs", "-i2c_addresses.not_assessed",
         "bus_lines.compared", "part_wiring.checked", "-part_wiring.not_assessed",
         "opamp_inputs.amplifiers", "-opamp_inputs.not_assessed",
         "decoupling_presence.supplies", "-decoupling_presence.not_assessed"),
        ("enable_tree.undecided", "enable_tree.waits_for_driver",
         "i2c_pullups.status=not_assessed|partly_assessed", "open_supply_pins.undecided",
         "usb_c_cc.not_assessed", "crystal_load.not_assessed", "i2c_addresses.not_assessed",
         "bus_lines.not_assessed", "part_wiring.not_assessed",
         "opamp_inputs.not_assessed", "decoupling_presence.not_assessed")),
    "analyze_enable_tree": Counted("control pins", ("control_pins",),
                                   ("undecided", "waits_for_driver")),
    "analyze_power_tree": Counted(
        "regulator limits",
        tuple(f"rail_budget.regulators[].{limit}.status=no_findings|findings"
              for limit in ("output_current", "dropout", "dissipation", "feedback")),
        ("rail_budget.not_assessed",)),
    "check_floating_pins": Counted("control pins", ("control_pins",),
                                   ("undecided_count", "waits_for_driver[].confirmed=false")),
    "check_strap_conflicts_tool": Counted("strap pins", ("straps",), ("undecided_count",)),
    "check_power_cycles_tool": Counted("power dependencies", ("dependencies",)),
    "derive_boot_sequence_tool": Counted("power dependencies", ("dependencies",),
                                         ("undecided", "waits_for_driver")),
    "verify_boot_sequence_tool": Counted(
        "power events", ("coverage.placed",),
        ("coverage.missing", "coverage.unknown", "coverage.unknown_to_graph",
         "coverage.pseudo")),
    "check_voltage_mismatch_tool": Counted("parts", ("parts_compared",),
                                           ("not_assessed", "undecided_count")),
    "check_pin_voltage_tolerance_tool": Counted(
        "driver and receiver pairs", ("compared",),
        ("not_compared", "not_assessed", "undecided_outputs")),
    "check_pinmux": Counted("pins", ("summary.pins_checked", "-mcus[].undetermined",
                                     "bus_lines.compared"),
                            # a pin whose net names no signal was read, not judged
                            ("summary.not_named", "mcus[].undetermined", "unchecked",
                             "bus_lines.not_assessed")),
    "check_connector_protection": Counted("external connectors", ("external_count",),
                                          ("ratings_unchecked", "unknown_refs")),
    "score_schematic": Counted("items on the sheet", ("items_scored",)),
    "check_spec": Counted("parts", ("parts",)),
    "check_sheets": Counted("parts", ("sheets[].blocks[].parts",)),
    "compose_sheets": Counted(
        "nets", ("netlist.spec_nets",),
        ("parts_not_drawn", "netlist.unverified_pins", "netlist.checked=false",
         "erc.checked=false"),
        absent=0),
    "check_derating_tool": Counted("ratings", ("assessed",), ("unassessed_count",)),
    "check_isolation_topology_tool": Counted("nets", ("net_domains",), ("unassigned_nets",)),
    # the board
    "check_placement": Counted("parts", ("parts",), ("unchecked",)),
    "check_placement_plan": Counted("parts", ("parts",), ("skipped_parts",)),
    "check_enclosure_fit": Counted("parts", ("part_count", "-unverified_refs"),
                                   ("unverified_refs",)),
    "check_mount_agreement": Counted("parts", ("checked_count",), ("unknown_count",)),
    "audit_assembly_marks": Counted("polarised parts", ("checked_count",),
                                    ("mark_position_not_judged", "mark_position_unclear")),
    "dft_coverage": Counted("nets", ("counts.nets",), ("counts.skipped",)),
    "copper_balance_report": Counted("copper layers", ("copper_layers",)),
    "safety_spacing_report": Counted("domain pairs", ("pairs[].enforced=true",),
                                     ("pairs[].enforced=false",)),
    "validate_against_fab": Counted("fab rules", ("rules_checked",), ("not_checked",)),
    "report_bga_escape": Counted("area arrays", ("counts.area_arrays",)),
    "grade_datasheet_placement": Counted("parts", ("grades[].matched",)),
    "grade_layout_considerations": Counted(
        "layout rules", ("grades[].checks[].applicable=true",),
        ("grades[].checks[].applicable=false",)),
    "grade_layout_recipe": Counted(
        "companion parts and pours",
        ("grades[].companions[].within_budget!", "grades[].pours[].present!"),
        ("grades[].companions[].within_budget=null",)),
    "grade_route_layout": Counted("nets and clearances",
                                  ("grades[].continuity", "grades[].clearances"),
                                  ("grades[].absent_nets",)),
    "inspect_gerbers": Counted("files", ("layers", "drills"), ("uninspected",)),
    "diff_gerbers_vs_pcb": Counted("comparisons", ("checks", "-checks[].detail.checked=false"),
                                   ("checks[].detail.checked=false", "not_compared")),
    # currents, heat and signals
    "check_ampacity_tool": _AMPACITY,
    "check_via_ampacity_tool": _AMPACITY,
    "analyze_pdn_tool": Counted("supply paths", ("paths[].within_budget!",),
                                ("paths[].within_budget=null", "not_checked")),
    "analyze_all_power_rails_tool": Counted("rails", ("rails[].all_within_budget!",),
                                            ("rails[].all_within_budget=null", "not_checked")),
    "analyze_ac_pdn_tool": Counted("frequencies", ("points", "-out_of_model_points"),
                                   ("out_of_model_points",)),
    "analyze_thermal_tool": Counted("parts", ("parts[].within_budget!",),
                                    ("parts[].within_budget=null",)),
    "analyze_impedance_tool": Counted(
        "nets and pairs", ("graded_nets", "diff_pairs[].within_tolerance!"), ("not_checked",)),
    "analyze_length_match_tool": Counted("groups", ("groups[].matched!",), ("not_checked",)),
    "analyze_reference_plane_continuity_tool": Counted("nets", ("nets[].coverage!",),
                                                       ("not_checked",)),
    "analyze_reference_plane_crossings_tool": Counted("nets", ("checked_nets",),
                                                      ("not_checked",)),
    "analyze_ibis_link_tool": Counted("edges", ("edges",)),
    "analyze_ibis_eye_tool": Counted("bits", ("bits", "-skipped_bits"), ("skipped_bits",)),
    "spice_monte_carlo": Counted("limits", ("limits!",), _SPICE_LIMITS),
    "spice_worst_case": Counted("limits", ("limits!",), _SPICE_LIMITS),
    # radio
    "rf_link_budget": Counted("link directions", ("links[].closed!",), ("links[].closed=null",)),
    "check_rf_coexistence": Counted("receivers", ("victims",), ("unresolved", "not_checked")),
    "check_rf_structure_layout_tool": Counted(
        "layout rules", ("counts.rules_pass", "counts.rules_fail"),
        ("counts.rules_skipped", "counts.rules_unverified")),
    "check_antenna_proximity": Counted("items near the antenna", ("checked",)),
    "antenna_cross_check": Counted("comparisons", ("cross_check.agree!",),
                                   ("cross_check.agree=null",)),
    "tune_antenna_match": Counted("networks", ("networks_tried",)),
    "openems_antenna_gate": Counted(
        "layout rules and solves", ("rules[].status=pass|fail", "passed!"), ("rules_skipped",)),
    "openems_antenna_selftest": Counted(
        "control antennas", ("control.passed!", "dipole.control.passed!",
                             "patch.control.passed!")),
    "openems_antenna_setup_check": Counted("solver settings", ("settings_checked",),
                                           ("margin_cells=null",)),
    "openems_check_connectivity": Counted("connections", ("ports_connected!", "ref_isolated[]!"),
                                          ("ref_isolated[]=null",)),
    "openems_chip_antenna_check": Counted(
        "layout rules", ("counts.pass", "counts.fail", "counts.warn"),
        ("counts.skipped", "counts.unverified")),
    "openems_frame_antenna": Counted("bands", ("chosen[].covered!",)),
    # routing: what is judged is KiCad's DRC of the board that came back
    "autoroute": _ROUTED,
    "cooperative_route": _ROUTED,
    "route_diff_pairs": _ROUTED,
    "route_guide": _CORRIDOR,
    "route_in_corridor": _CORRIDOR,
    "route_length_matched": _ROUTED,
    "route_planes": _ROUTED,
    "route_through_waypoints": _ROUTED,
    "route_with_intent": _ROUTED,
    "patch_route": Counted("routed boards", ("new_errors!",), ("new_errors=null",)),
    "explain_route": Counted("routed boards", ("new_errors!",), ("new_errors=null",)),
    "diagnose_routability": Counted("nets", ("summary.nets_routed", "summary.nets_failed"),
                                    ("undetermined",)),
    # records and parts
    "check_design_records": Counted("records", ("records",), ("problems", "no_result")),
    "check_part_selections": Counted("chosen parts", ("checked",), ("parts[].status=unknown",)),
    "report_requirements_trace": Counted(
        "requirements", ("summary.verified", "summary.failed"),
        ("summary.stale", "summary.inconclusive", "summary.unverified")),
    "triage_parts": Counted("candidates", ("counts.candidates",)),
    "validate_footprint": Counted("pads", ("pad_count",)),
}

#: Not in ``JUDGES_NOTHING`` of the command line, and no check either.
NOT_A_CHECK = {
    "antenna_estimate": "an estimate, which its own is_verdict: false says",
    "export": "writes files",
    "route_feedback": "moves parts and says why it stopped",
}


def _size(value: Any) -> int:
    """How many things a value holds. A dict of numbers is a tally, any other dict a list."""
    if isinstance(value, bool) or value is None:
        return int(value is True)
    if isinstance(value, dict):
        numbers = [v for v in value.values() if isinstance(v, int) and not isinstance(v, bool)]
        return sum(numbers) if len(numbers) == len(value) else len(value)
    if isinstance(value, int | float):
        return int(value)
    return len(value) if isinstance(value, list | tuple) else 1


def _term(term: str, result: dict) -> int | None:
    """What one term counts; None when the result has nothing at its path."""
    sign, path = (-1, term[1:]) if term.startswith("-") else (1, term)
    if "=" in path:
        return sign * matching(path, result)
    if path.endswith("!"):
        found = list(values(result, path[:-1]))
        return sign * sum(v is not None for v in found) if found or "[]" in path else None
    found = list(values(result, path))
    return sign * sum(map(_size, found)) if found or "[]" in path else None


def count(terms: tuple[str, ...], result: dict) -> int | None:
    """The sum of ``terms`` over ``result``; None when it holds none of them."""
    got = [n for n in (_term(t, result) for t in terms) if n is not None]
    return max(sum(got), 0) if got else None


def _word(code: int, word: str, judged: int | None) -> str:
    if code == verdict.FINDINGS:
        return FINDINGS
    if code == verdict.REFUSED or judged == 0:
        return NOT_ASSESSED
    if code != verdict.CLEAN or judged is None:
        return INCOMPLETE
    return PASS_WITH_WAIVERS if word == verdict.WITH_WAIVERS else CLEAN


def assess(tool: str, result: dict) -> dict | None:
    """The block for what ``tool`` returned; None for a refusal and for a tool that is no
    check."""
    where = COUNTED.get(tool)
    if where is None:
        return None
    word, why, code = verdict.judge(tool, result)
    if code == verdict.REFUSED and result.get("ok") is False:
        return None
    whole, _complete = verdict.whole_result(result)
    judged = count(where.judged, whole)
    judged = where.absent if judged is None else judged
    said = _word(code, word, judged)
    if code == verdict.CLEAN and said in (NOT_ASSESSED, INCOMPLETE):
        why = (f"no {where.unit} to judge" if judged == 0
               else "the result does not say how much was judged")
    out = {"verdict": said, "judged": judged,
           "not_judged": count(where.not_judged, whole) or 0, "unit": where.unit}
    if said != CLEAN and why:
        out["why"] = why if len(why) <= WHY_CHARS else why[:WHY_CHARS] + "..."
    return out


def attach(tool: str, result: Any) -> Any:
    """``result`` with its ``assessment``. Never in place, and an error in here costs the
    block's answer and not the tool's."""
    if tool not in COUNTED or not isinstance(result, dict) or KEY in result:
        return result
    try:
        block = assess(tool, result)
    except Exception as exc:
        block = {"verdict": NOT_ASSESSED, "judged": None, "not_judged": 0,
                 "unit": COUNTED[tool].unit,
                 "why": f"the result could not be read: {type(exc).__name__}"}
    return result if block is None else {**result, KEY: block}
