"""How much a grader had in front of it, for the layers that gate on "no violations" (#799).

A count of zero findings has two causes: a sound design, and a check that found
nothing to look at. An empty project has zero ERC errors, zero DRC violations,
zero legibility defects, zero strap conflicts and zero over-voltage pins. The
functions here count what a check judged, so that ``grade.py`` can fail the
second case and say which it was. They return no verdict on the design.
"""
from __future__ import annotations

from pathlib import Path

#: ``system`` rubric key -> the bring-up check (``silkrein.server.verify_summary``)
#: that says whether the board gave that gate anything to judge.
SYSTEM_GATES = {
    "max_strap_conflicts": "strap_conflicts",
    "max_voltage_mismatches": "voltage_mismatches",
    "max_floating_pins": "floating_control_pins",
    "max_critical_power_cycles": "power_cycles",
    "boot_sequence_valid": "boot_sequence",
}


def _properties(node) -> dict[str, str]:
    from kicad_mcp import sexpr

    return {str(p[1]): str(p[2]) for p in sexpr.find_all(node, "property") if len(p) >= 3}


def _sheet_symbols(sch: Path) -> tuple[int, list[Path]]:
    """``(parts placed on this one sheet, its sub-sheet files)``; power and flag
    symbols (``#PWR``) are not parts."""
    from kicad_mcp import sexpr

    parts, below = 0, []
    for node in sexpr.load(sch):
        tag = sexpr.tag_of(node) if isinstance(node, list) else None
        if tag == "symbol":
            ref = _properties(node).get("Reference", "")
            parts += bool(ref) and not ref.startswith("#")
        elif tag == "sheet":
            props = _properties(node)
            name = props.get("Sheetfile") or props.get("Sheet file")
            if name:
                below.append(sch.parent / name)
    return parts, below


def parts_on_sheet(sch: Path) -> int:
    """Parts placed on ``sch`` itself: what a one-sheet check can look at."""
    return _sheet_symbols(sch)[0]


def parts_in_schematic(sch: Path) -> int:
    """Parts placed on ``sch`` and every sheet file below it, each file once."""
    seen: set[Path] = set()
    todo, total = [sch], 0
    while todo:
        sheet = todo.pop().resolve()
        if sheet in seen or not sheet.is_file():
            continue
        seen.add(sheet)
        parts, below = _sheet_symbols(sheet)
        total += parts
        todo += below
    return total


def board_subjects(pcb: Path) -> dict[str, int]:
    """``footprints`` on the board, and ``nets_to_route``: nets with two pads or
    more, the only ones DRC can call unconnected."""
    from kicad_mcp import sexpr

    pads: dict[str, int] = {}
    footprints = sexpr.find_all(sexpr.load(pcb), "footprint")
    for fp in footprints:
        for pad in sexpr.find_all(fp, "pad"):
            net = sexpr.first(pad, "net")
            # (net "VCC") or (net 3 "VCC"); net 0 has an empty name
            if net is not None and len(net) >= 2 and str(net[-1]) not in ("", "0"):
                pads[str(net[-1])] = pads.get(str(net[-1]), 0) + 1
    return {"footprints": len(footprints),
            "nets_to_route": sum(n >= 2 for n in pads.values())}


def electrical_gaps(sch: Path, pcb: Path, *, routed: bool,
                    board_only: bool = False) -> tuple[dict, list[str]]:
    """``(counts, what was missing)`` for ERC and DRC. ``routed`` also asks for a
    net that needed routing: zero unconnected items says nothing without one.
    ``board_only`` is a scenario stating that its seed has a blank schematic: a
    clean ERC then proves nothing and is not asked to."""
    counts = {"schematic_parts": parts_in_schematic(sch), **board_subjects(pcb)}
    gaps = []
    if not counts["schematic_parts"] and not board_only:
        gaps.append("the schematic places no part, so ERC judged nothing")
    if not counts["footprints"]:
        gaps.append("the board has no footprint, so DRC judged nothing")
    if routed and not counts["nets_to_route"]:
        gaps.append("no net joins two pads, so there was nothing to route")
    return counts, gaps


def system_coverage(sch: Path, described: dict) -> dict[str, dict]:
    """Per bring-up check, the ``status`` ``verify`` reports for it: ``findings``,
    ``no_findings``, ``partly_assessed``, ``not_assessed`` or ``failed``, with the
    ``reason``. ``described`` is ``describe_project``'s result."""
    import kicad_mcp  # noqa: F401 — puts packages/*/src on sys.path (SR-3087)
    from silkrein.server.verify_summary import bring_up

    block = bring_up(sch, lambda _sch: described)
    checks = block.get("checks") or {}
    return {name: {k: checks[name][k] for k in ("status", "reason", "error")
                   if k in checks[name]} if name in checks
            else {k: block[k] for k in ("status", "reason", "error") if k in block}
            for name in SYSTEM_GATES.values()}


def was_judged(coverage: dict) -> bool:
    """True when the check looked at something. ``partly_assessed`` counts: it
    judged what it could, and what it could not stays in ``reason``."""
    return coverage.get("status") in ("findings", "no_findings", "partly_assessed")


def grade_pin_voltage(graph, rubric: dict, check, out: dict) -> None:
    """The ``max_pin_voltage_violations`` gate of the ``system`` layer.

    The check compares few pins on a real board: most have no known rating, or
    sit on a net of unknown voltage. So the gate also needs ``min_pins_compared``
    pins compared with an upper limit (default 1; a lower figure counts as 1).
    A pass says that so many pins are below their limit, and nothing about the
    pins in ``pins_not_compared``.
    """
    from kicad_mcp.analysis.pin_voltage import (
        build_pin_voltage_overlay,
        check_pin_voltage_tolerance,
    )

    overlay = build_pin_voltage_overlay(graph)
    rep = check_pin_voltage_tolerance(graph, overlay)
    found, compared = rep["violation_count"], rep["compared"]
    reasons = {r: row["count"] for r, row in rep["not_compared_by_reason"].items()}
    out["counts"].update(
        pin_voltage_violations=found, pin_voltage_overlay=len(overlay or {}),
        pins_compared=compared, pins_not_compared=rep["not_compared"],
        pins_undecided_output=len(rep["undecided_outputs"]))
    out["details"]["pin_voltage_violations"] = rep["violations"]
    out["details"]["pins_not_compared_by_reason"] = reasons
    if rubric.get("require_pin_overlay") and not overlay:
        check("pin_voltage_overlay", False, 0,
              "a non-empty pin-voltage overlay to check against")
    floor = max(1, int(rubric.get("min_pins_compared", 1)))
    check("pin voltages compared", compared >= floor,
          {"compared": compared, "not_compared": reasons},
          f"at least {floor} pin(s) compared with an upper limit")
    cap = rubric["max_pin_voltage_violations"]
    check("pin voltage tolerance", found <= cap, found, f"<= {cap}")
