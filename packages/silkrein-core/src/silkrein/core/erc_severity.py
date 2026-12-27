"""ERC severity promotion for net-merging violations (SR-543).

KiCad classifies ``multiple_net_names`` as a **warning**. Its own message
says what actually happened:

    Both XL1 and XL2 are attached to the same items;
    XL1 will be used in the netlist

"XL1 will be used in the netlist" means the other declared net was silently
discarded. That is a netlist correctness failure wearing a warning's
clothes, and it is why two BLE asset-tag boards were reported "ERC-clean,
0 errors" and shipped through DRC, rendering and review with a shorted
32.768 kHz crystal in them (SR-542).

The project's working rule is *ERC + netlist_ok is the completeness gate*,
but the usual formulation of that check is "zero ERC **errors**". Anything
that merges two declared nets has to count as an error regardless of
KiCad's own severity choice — a severity allow-list is the wrong default
when the spec declared two nets and got one.

This module is deliberately data-only + pure so both the MCP ``verify``
tool and any authoring-side gate read the same list.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from silkrein.core.ignored_checks import ignored_fields, with_verdict


#: ERC violation types that mean two distinct declared nets became one.
#: Kept narrow on purpose — everything here must be a *merge*, not merely
#: suspicious wiring.
#:
#: * ``multiple_net_names``   — two net names on one connected component;
#:   KiCad keeps one and drops the other.
#: * ``label_multiple_wires`` — one label driving several wire components,
#:   which bonds whatever those components touch.
#: * ``different_unit_net``   — two units of one symbol on nets that KiCad
#:   then has to reconcile into a single node.
NET_MERGING_ERC_TYPES: frozenset[str] = frozenset({
    "multiple_net_names",
    "label_multiple_wires",
    "different_unit_net",
})


def net_merge_violations(report: Any) -> list[dict]:
    """Every net-merging violation in a ``kicad-cli sch erc --format json``
    report, regardless of the severity KiCad assigned it.

    Accepts the parsed report dict (or ``None`` / anything unparseable, in
    which case the result is empty — a malformed report must never crash a
    verification call). Each entry carries the sheet path alongside the
    violation so a multi-sheet design says *where*.
    """
    if not isinstance(report, dict):
        return []
    out: list[dict] = []
    for sheet in report.get("sheets") or ():
        if not isinstance(sheet, dict):
            continue
        path = sheet.get("path")
        for v in sheet.get("violations") or ():
            if not isinstance(v, dict):
                continue
            if v.get("type") in NET_MERGING_ERC_TYPES:
                out.append({
                    "sheet": path,
                    "type": v.get("type"),
                    "kicad_severity": v.get("severity"),
                    "description": v.get("description"),
                    "items": v.get("items"),
                })
    return out


def erc_completeness(report: Any, sch: Path | str | None = None,
                     waivers: list[dict] | None = None) -> dict:
    """Summarize an ERC report under the promoted-severity rule.

    Returns::

        {"errors": n,            # KiCad errors + promoted net merges
         "kicad_errors": n,      # what KiCad itself called an error
         "net_merges": n,        # promoted — see NET_MERGING_ERC_TYPES
         "net_merge_items": [...],
         "clean": bool}          # errors == 0 and no check weakened

    ``clean`` is the value an authoring gate should read. A schematic with a
    merged net is NOT clean even when ``kicad_errors`` is 0, and neither is one
    whose project set a check to ignore, or an error to warning:
    ``project_ignored_checks`` / ``project_lowered_checks`` and ``reason`` are then
    in the result (``core.ignored_checks``). The second is read from the project
    beside ``sch``, the graded sheet; without ``sch`` it is not looked for.
    A weakened check a named person accepted is in ``waived_checks`` instead. ``clean``
    stays False, and ``verdict: "pass_with_waivers"`` says that nothing else is open.
    ``waivers`` are those handed to a review now; the recorded ones are always read.

    Anything that is not a kicad-cli ERC report (``None`` from a run that failed,
    a dict with no ``sheets`` list) was not graded: ``clean`` is False, the counts
    are ``None`` and ``checked: False`` with a ``reason`` says so.
    """
    if not isinstance(report, dict) or not isinstance(report.get("sheets"), list):
        return {"errors": None, "kicad_errors": None, "net_merges": None,
                "net_merge_items": [], "clean": False, "checked": False,
                "reason": "kicad-cli gave no ERC report, so the schematic was not graded"}
    merges = net_merge_violations(report)
    kicad_errors = 0
    for sheet in report["sheets"]:
        if not isinstance(sheet, dict):
            continue
        for v in sheet.get("violations") or ():
            if isinstance(v, dict) and v.get("severity") == "error":
                kicad_errors += 1
    # A merge KiCad already called an error must not be counted twice.
    promoted = sum(1 for m in merges if m.get("kicad_severity") != "error")
    errors = kicad_errors + promoted
    ignored = with_verdict(ignored_fields(report, sch, waivers), failed=errors > 0)
    return {
        "errors": errors,
        "kicad_errors": kicad_errors,
        "net_merges": len(merges),
        "net_merge_items": merges,
        "clean": errors == 0 and not ignored,
        **ignored,
    }
