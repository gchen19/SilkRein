"""One published name for each kind of path argument; the older names still work (#874).

A board was ``pcb_path`` in 69 tools and ``pcb``, ``pcb_in`` or ``routed_pcb`` in 20 more.
A tool's schema now shows the common name only. :data:`RENAMED` says, tool by tool, which
argument was published under another name before; that name is accepted without a word, in a
call and on the command line, and no date is set for its end.

The Python functions keep their parameters, so the schema's name is translated at one place,
:mod:`.undeclared_args`, before anything looks at a value. The path guard, the file check,
the call log and the design records therefore see the names they always saw.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

_BOARD = {"pcb": "pcb_path"}
_GERBERS = {"directory": "gerber_dir"}
_BOARD_WRITTEN = {"out_path": "out_pcb"}
_COPPER = {"pcb_in": "pcb_path", "pcb_out": "out_pcb"}

#: tool -> {the function's parameter, published until #874: the name in the schema}
RENAMED: dict[str, dict[str, str]] = {
    **dict.fromkeys((
        "add_copper_thieving", "audit_assembly_marks", "check_enclosure_fit",
        "compare_fab_quotes", "component_heights", "copper_balance_report", "dft_coverage",
        "enclosure_to_solid_spec", "estimate_pcba_cost", "estimate_process_cost_delta",
        "generate_impedance_coupons", "panelize_board", "plan_test_points", "quote_board",
        "safety_spacing_report"), _BOARD),
    "diff_gerbers_vs_pcb": _BOARD | _GERBERS,
    **dict.fromkeys(("inspect_gerbers", "render_gerbers"), _GERBERS),
    **dict.fromkeys(("delete_tracks", "strip_tracks_and_vias"), _COPPER),
    "validate_against_fab": {"routed_pcb": "pcb_path"},
    "grade_route_layout": {"routed_pcb": "pcb_path",
                           "baseline_routed_pcb": "baseline_pcb_path"},
    **dict.fromkeys(("build_pcb", "openems_emit_coupled_pair", "openems_emit_coupled_stripline",
                     "place_board", "route_rf_chain"), _BOARD_WRITTEN),
    "export_fab_package": {"project": "project_path"},
}


def of(tool: str) -> dict[str, str]:
    """``{older name: published name}`` of one tool; empty for most."""
    return RENAMED.get(tool, {})


def publish(schema: dict[str, Any], names: dict[str, str]) -> None:
    """Show the published names in a tool's input schema, each in its old place."""
    if not names:
        return
    props = schema.get("properties", {})
    schema["properties"] = {names.get(k, k): v for k, v in props.items()}
    if "required" in schema:
        schema["required"] = [names.get(k, k) for k in schema["required"]]


def said_twice(passed: dict[str, Any], names: dict[str, str]) -> dict[str, str]:
    """``{older: published}`` for each argument given under both names with two values."""
    return {old: new for old, new in names.items()
            if old in passed and new in passed and passed[old] != passed[new]}


def to_parameters(passed: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    """The call's arguments under the names the function takes."""
    back = {new: old for old, new in names.items()}
    return {back.get(k, k): v for k, v in passed.items()}


def as_called(passed: Iterable[str], names: dict[str, str]) -> dict[str, str]:
    """``{parameter: the name to use to this caller}`` where it is not the parameter's own:
    the published name, unless the call itself used the older one."""
    given = set(passed)
    return {old: new for old, new in names.items() if old not in given}
