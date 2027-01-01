"""What the general reading of a result (:mod:`.verdict`) cannot know about one tool (#875).

One entry per tool, and only where the general rules get the tool wrong. A condition is one or
more terms joined with `` & ``; a term is a path in the result, an operator and a value:

* ``a.b=false`` (also ``true``, ``null`` and a word, or words split by ``|``);
* ``a.b=0`` / ``a.b>0`` count a number, a list or a dict of lists;
* ``a.b<1`` compares a number; ``a.b~text`` searches a text with a regular expression;
* ``a[]`` is every item of a list or every value of a dict. A path the result does not have
  never matches.

The key names are the tools' own: ``test_command_line_tool_rules_875.py`` fails when one of them
is no longer written anywhere in the packages.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

_TERM = re.compile(r"^([\w.\[\]]*)([=<>~])(.*)$", re.DOTALL)
_WORDS = {"false": False, "true": True, "null": None}


@dataclass(frozen=True)
class Rule:
    """The conditions of one tool."""

    #: something is wrong: code 1
    wrong: tuple[str, ...] = ()
    #: something was not assessed, or an input was not used: code 3
    open: tuple[str, ...] = ()
    #: the tool could not finish: code 2
    stop: tuple[str, ...] = ()
    #: a "no" in this result is no verdict, for the measurement did not count: 3 in place of 1
    void: tuple[str, ...] = ()
    #: the tool says that all is well, in words the general rules do not read
    good: tuple[str, ...] = ()
    #: worth a word on the verdict line, and no change of the code
    note: tuple[str, ...] = ()
    #: keys that are no verdict; ``key if CONDITION`` only then
    ignore: tuple[str, ...] = ()


def size(value: Any) -> int | None:
    """How many things a value holds; None for a value that counts nothing."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, dict):
        return sum(size(v) or 0 for v in value.values())
    if isinstance(value, int | float):
        return int(value) if value == int(value) else 1
    return len(value) if isinstance(value, list | tuple | str) else None


def values(result: Any, path: str) -> Iterator[Any]:
    """Every value at ``path``."""
    head, _, rest = path.partition(".")
    key, each = head.removesuffix("[]"), head.endswith("[]")
    if key:
        if not isinstance(result, dict) or key not in result:
            return
        result = result[key]
    items = [result]
    if each:
        items = list(result.values()) if isinstance(result, dict) else (
            result if isinstance(result, list | tuple) else [])
    for item in items:
        if rest:
            yield from values(item, rest)
        else:
            yield item


def _holds(value: Any, op: str, want: str) -> bool:
    if op == "~":
        texts = value if isinstance(value, list | tuple) else [value]
        return any(re.search(want, str(t)) for t in texts if t is not None)
    if op == "<":
        return isinstance(value, int | float) and not isinstance(value, bool) and (
            value < float(want))
    if op == ">":
        return (size(value) or 0) > int(want)
    if want in _WORDS:
        return value is _WORDS[want]
    if want.isdigit():
        return size(value) == int(want)
    return isinstance(value, str) and value.lower() in want.split("|")


def _said(path: str, op: str, found: Any) -> str:
    what = path.replace("[]", "").replace("_", " ").replace(".", " ").strip()
    if op == "~":
        texts = found if isinstance(found, list | tuple) else [found]
        return "; ".join(str(t)[:200] for t in texts[:3])
    word = {False: "no", True: "yes", None: "none"}.get(found) if (
        found is None or isinstance(found, bool)) else None
    if word is None:
        word = str(found)[:80] if isinstance(found, str | int | float) else str(size(found))
    return f"{what}: {word}"


def matches(condition: str, result: dict) -> str | None:
    """What to say when ``condition`` holds for ``result``, from its last term; else None."""
    said = None
    for term in condition.split(" & "):
        path, op, want = _TERM.match(term).groups()
        found = [v for v in values(result, path) if _holds(v, op, want)]
        if not found:
            return None
        shown = found[0]
        if op == "~" and isinstance(shown, list | tuple):
            shown = [t for t in shown if re.search(want, str(t))]
        said = _said(path, op, shown)
    return said


def matching(term: str, result: dict) -> int:
    """How many of the values at the path of one term hold."""
    path, op, want = _TERM.match(term).groups()
    return sum(_holds(v, op, want) for v in values(result, path))


def said(conditions: tuple[str, ...], result: dict) -> list[str]:
    """What every condition that holds says."""
    found = (matches(c, result) for c in conditions)
    return list(dict.fromkeys(s for s in found if s is not None))


def without_ignored(rule: Rule, result: dict) -> dict:
    """``result`` without the keys that are no verdict."""
    drop = set()
    for entry in rule.ignore:
        key, _, condition = entry.partition(" if ")
        if not condition or matches(condition, result) is not None:
            drop.add(key)
    return {k: v for k, v in result.items() if k not in drop}


_ROUTE = Rule(wrong=("netclass_floor_check.below_floor>0",), open=("route_nets_absent>0",))
_CORRIDOR = Rule(wrong=(*_ROUTE.wrong, "corridor_check.status=findings"),
                 open=(*_ROUTE.open, "corridor_check.status=not_checked"))
_BOARD = ("placement.pcb_pose_overridden>0", "fiducials.pattern.shape=insufficient",
          "warnings~^spec: ")
_BUILD = (*_BOARD, "schematic_sync.synced=false", "draw.entries[].decision=declined")
#: an error of ``check_spec`` that did not stop the build
_SPEC = "spec_check.counts.by_severity.error>0"
_SYMBOL = Rule(wrong=("lex_delta.regressed=true",))
_NO_RUN = Rule(open=("measured_failed>0",), stop=("ok=false & errors>0",))
_COMPARE = Rule(void=("verdict.state=unchecked",),
                open=("warnings~not a table|nothing was written",))
_TABLES = "datasheet_pins=0 & datasheet_warnings>0"
_SOURCES = ("sources[].error>0", "sources[].skipped~unknown supply source")

RULES: dict[str, Rule] = {
    # routing
    "autoroute": _ROUTE,
    "route_with_intent": _ROUTE,
    "route_guide": _CORRIDOR,
    "route_in_corridor": _CORRIDOR,
    "cooperative_route": Rule(wrong=_ROUTE.wrong, open=_ROUTE.open, ignore=("classification",),
                              stop=("stage=fr_route_failed|fr_bulk_failed",)),
    "route_diff_pairs": Rule(
        wrong=("diff_pairs.failed>0", "warnings~^impedance: .* target is not met"),
        open=("impedance_model.source=none", "erc_delta=null & warnings~ERC")),
    "route_length_matched": Rule(wrong=("warnings~^impedance: .* target is not met",),
                                 open=("impedance_model.source=none",
                                       "warnings~pin_delay_ps")),
    "route_through_waypoints": Rule(wrong=("waypoints[].steered=false", "regressed=true"),
                                    open=("skipped>0",)),
    "fanout": Rule(wrong=("drc_errors_added_by_type>0", "parts[].ok=false")),
    "route_feedback": Rule(open=("drc_unchecked>0",)),
    "route_rf_chain": Rule(open=("warnings~no ground via was seated",)),
    # the build, and edits of a board or a sheet
    "build_project": Rule(
        wrong=("lethal_visual_short.total>0", "lethal_wire_on_body.total>0",
               "lethal_other.total>0", _SPEC, "antenna.rules_ok=false"),
        open=_BUILD, note=("spec_check.waivers>0",)),
    "compose_sheets": Rule(wrong=("erc.errors>0",),
                           open=("erc.checked=false", "sheets[].not_rendered~.")),
    "build_pcb": Rule(open=_BOARD),
    "place_board": Rule(open=("report.pcb_pose_overridden>0",)),
    "place_to_match_datasheet": Rule(
        wrong=("schematic_erc.errors>0", _SPEC),
        open=("warnings~did NOT drive placement",)),
    "move_symbol": _SYMBOL,
    "rotate_symbol": _SYMBOL,
    "mirror_symbol": _SYMBOL,
    "sync_board_to_schematic": Rule(
        wrong=("net_names.renamed>0", "drc_after.schematic_parity>0"),
        open=("drc_after.parity_skipped>0",)),
    "generate_antenna_keepout": Rule(
        wrong=("rules_after.counts.rules_fail>0",),
        open=("zone_refill.refilled=false & zone_refill.reason~^(?!no copper pour|refill=)",)),
    "plan_test_points": Rule(ignore=("coverage_before",), open=("skipped>0",)),
    "enclosure_to_board_outline": Rule(open=("mounting_holes[].in_bounds=false",)),
    "panelize_board": Rule(wrong=("tab_pad_conflicts>0", "warnings~disconnected pieces")),
    # fabrication
    "export": Rule(wrong=("fab_drawing.below_fab_floor>0", "assembly_drawing.dnp.disagree>0")),
    "export_fab_package": Rule(
        ignore=("antenna_gate",),
        wrong=("bom_reports[].part_check.counts.differs>0", "drawings[].below_fab_floor>0",
               "antenna_gate.antennas[].status=refused"),
        open=("warnings~^unknown ", "antenna_gate.antennas[].status=missing|stale|rules_only")),
    "copper_balance_report": Rule(
        open=("fills.refilled=false & fills.reason~^(?!zone_fill=)",)),
    "validate_against_fab": Rule(ignore=("not_checked",),
                                 void=("violations=0 & not_checked[].tool=validate_against_fab",),
                                 open=("warnings~no routed_pcb was given",
                                       "not_checked[].why~no routed_pcb was given")),
    "dft_coverage": Rule(open=("warnings[].rule=must_cover_net_absent",)),
    "inspect_gerbers": Rule(stop=("ok=false & layers=0 & errors>0",)),
    # its not_compared always names the PDFs; a check's own is what it could not judge
    "diff_gerbers_vs_pcb": Rule(stop=("ok=false & checks=0 & errors>0",),
                                ignore=("not_compared",),
                                open=("checks[].detail.not_compared>0",)),
    "render_gerbers": Rule(stop=("ok=false & errors>0",)),
    "audit_assembly_marks": Rule(stop=("findings[].status=unreadable",)),
    "export_board_layers_pdf": Rule(stop=("ok=false & stderr>0", "ok=false")),
    "estimate_process_cost_delta": Rule(wrong=("changes[].feasible=false",)),
    "estimate_pcba_cost": Rule(open=("components.missing>0", "components.short_stock>0")),
    "compare_ceramic_antennas": Rule(open=("solves_failed>0",)),
    "compare_fab_quotes": Rule(stop=("quotes=0 & failures>0",), open=("failures>0",)),
    "list_fab_profiles": Rule(open=("refused_files>0",)),
    # checks of a design
    "check_placement": Rule(void=("errors=0 & unchecked>0",)),
    "check_pinmux": Rule(wrong=("bus_lines.violations>0",), open=("bus_lines.not_assessed>0",)),
    "check_placement_plan": Rule(open=("applied.not_in_spec>0",)),
    "check_spec": Rule(ignore=("findings", "counts", "ok"), good=("ok=true",),
                       wrong=("counts.by_severity.error>0",)),
    "check_isolation_topology_tool": Rule(ignore=("crossings", "counts"),
                                          wrong=("crossings[].ok=false",)),
    "check_voltage_mismatch_tool": Rule(open=(_TABLES,)),
    "check_pin_voltage_tolerance_tool": Rule(ignore=("not_compared",),
                                             open=(_TABLES, "undecided_outputs>0")),
    "verify_boot_sequence_tool": Rule(open=("warnings[].undecided>0",)),
    "derive_isolation_rules_tool": Rule(open=("skipped[].reason=domain_owns_no_nets",)),
    "design_review": Rule(open=("rail_voltages.unmatched>0",)),
    "diff_boards": Rule(ignore=("not_compared",)),
    "analyze_thermal_tool": Rule(open=("parts[].status=not_assessed",
                                       "warnings~not found on the board")),
    "segment_currents_tool": Rule(open=("excluded_sinks>0",)),
    "analyze_ac_pdn_tool": Rule(open=("load.applied=false",)),
    "analyze_ibis_link_tool": Rule(ignore=("validation if validation.validated=false",),
                                   open=("validation.validated=false",)),
    "analyze_ibis_eye_tool": Rule(ignore=("validation if validation.validated=false",),
                                  open=("validation.validated=false",)),
    "describe_circuit": Rule(wrong=("conflicting_pads>0",)),
    "describe_placement_context": Rule(open=("unresolved>0",)),
    "schematic_to_spec": Rule(wrong=("netlist_check.exact=false",)),
    # parts
    "find_parts_all": Rule(open=_SOURCES),
    "resolve_supply": Rule(open=_SOURCES),
    "find_3d_model": Rule(open=("total_indexed=0",)),
    "annotate_lcsc_part_numbers": Rule(stop=("ok=false & report.error>0",),
                                       wrong=("report.unresolved>0",)),
    "lookup_parts_mouser": Rule(stop=("listings=0 & errors>0",), open=("skipped>0",)),
    "price_bom_mouser": Rule(stop=("ok=false & total_cost=null & errors>0",)),
    "generate_part_from_mouser": Rule(stop=("ok=false & generate_part.error>0",)),
    "extract_isolation_ratings": Rule(void=("ok=false & entries=0",)),
    "select_isolation_barrier": Rule(
        ignore=("failed", "unverified", "unrated", "counts"),
        wrong=("ok=false & reason~^NO ",), good=("ok=true & qualified>0",)),
    "triage_parts": Rule(open=("datasheet.problems>0",)),
    "compare_parts": _COMPARE,
    "compare_solutions": _COMPARE,
    "check_part_selections": Rule(void=("changed=0 & parts[].status=unknown",)),
    "record_part_selection": Rule(open=("design_records.recorded=false",)),
    "render_part": Rule(open=("warnings~render failed",)),
    "extract_electrical_characteristics": Rule(open=("status=needs_table",)),
    "extract_characteristic_curves": Rule(open=("not_read>0",)),
    "extract_chip_thermal_data_tool": Rule(open=("composable.value_k_w=null",)),
    "extract_datasheet_layout": Rule(open=("verification.matched=0",)),
    "export_pin_map": Rule(
        wrong=("mcus[].dtc_check.ok=false", "compile_check.ok=false"),
        open=("unsupported>0",)),
    # synthesis and simulation
    "synthesize_design": Rule(
        stop=("ok=false & status=build_failed|sim_failed|rf_handoff_only & why>0",)),
    "synthesize_power_tree": Rule(wrong=("warnings~exceeds the declared source capability",)),
    "synthesize_filter": Rule(open=("opamp_check.unknown_keys>0",)),
    "decide_architecture": Rule(wrong=("decision.architecture=infeasible",)),
    "design_nfc_coil": Rule(wrong=("notes~^OVER",)),
    "plan_rf_frontend": Rule(open=("plan.line.width_mm=null",)),
    "find_match_network": Rule(open=("topology=null",)),
    "rf_link_budget": Rule(ignore=("findings",), wrong=("findings[].severity=error",),
                           open=("findings[].severity=warning",)),
    "check_rf_coexistence": Rule(ignore=("findings", "not_checked"),
                                 wrong=("findings[].severity=error",)),
    "spice_simulate": _NO_RUN,
    "spice_worst_case": Rule(stop=_NO_RUN.stop, ignore=("pass if limits=null",),
                             good=("limits=null",)),
    "spice_monte_carlo": Rule(stop=_NO_RUN.stop, wrong=("pass_rate<1",),
                              good=("pass_rate=1", "limits=null")),
    "spice_sweep_parameter": Rule(stop=("points=0 & failures>0",), open=("failures>0",)),
    "spice_compare_candidates": Rule(open=("complete=false",)),
    # openEMS
    # ``passed`` is the nominal laminate's; a tolerance corner that failed is a warning (#893),
    # or, where the project requires them, a refusal, and one not run is no verdict (#968)
    "openems_antenna_gate": Rule(
        ignore=("corners",), note=("corners.passed=false & warnings~^tolerance corner",),
        wrong=("stage=rules & rule_findings>0",),
        open=("corners.passed=null",), void=("refused_on=rig|corners",)),
    # its word is ``agree``: the gate's own verdict is only quoted, ``not_compared`` is a remark
    "antenna_cross_check": Rule(
        ignore=("gate_passed", "gate_rig_reasons", "cross_check", "left_out"),
        good=("cross_check.agree=true",), wrong=("cross_check.agree=false",),
        open=("cross_check.agree=null",)),
    "openems_chip_antenna_check": Rule(open=("counts.unverified>0",)),
    "openems_simulate_microstrip": Rule(open=("agreement.run_health>0",)),
    "openems_simulate_diff_pair": Rule(
        open=("validation.passive=false", "validation.reciprocal_lt_1dB=false")),
    "openems_synthesize_antenna": Rule(void=("stop_reason~^not solved",)),
    "construct_antenna": Rule(void=("stop_reason~^not solved",),
                              open=("goal=matched & met=true & met_by_shape=false",)),
    "openems_synthesize_ifa": Rule(
        stop=("board.error>0",),
        ignore=("scaling_law", "height_law",
                "antenna_depth if antenna_depth.max_mm=null")),
    "openems_frame_antenna": Rule(void=("quality.trusted=false",)),
    "frame_antenna_states": Rule(void=("quality.trusted=false",)),
}
NOTHING = Rule()
