"""The DRC half of ``verify``: the run, and the block that reports it."""
from __future__ import annotations

from pathlib import Path

from silkrein.core.drc import DesignRulesError, detached_board_result
from silkrein.core.ignored_checks import unclean_fields
from silkrein.core.netclass_patterns import unmatched_patterns
from silkrein.core.parity_grade import Parity, grade, not_compared
from silkrein.core.report_folder import report_path
from silkrein.core.run_report import read_report
from silkrein.core.schematic import parity_schematic


def run(cli, pcb: Path | None, sch: Path | None, *, allow_builtin_rules: bool
        ) -> tuple[object | None, dict, Parity | None]:
    """``(the run, verify's "drc" block, how the board compares with the schematic)``; no run
    when there is no board or its rules cannot be used.

    The board is graded where it lives (SR-1202), under the ``.kicad_pro`` / ``.kicad_dru``
    beside it; with none it is refused (SR-2410). A routed board is shown the schematic it
    was routed from (#194, #847)."""
    if not pcb:
        return None, {"skipped": "no PCB found"}, None
    path = report_path(pcb, "drc")      # first: a sheet of its own name hides its origin
    try:
        with parity_schematic(pcb) as cannot:
            res = cli.drc(pcb, report_path=path, rules_from=pcb,
                          allow_builtin_rules=allow_builtin_rules)
    except DesignRulesError as exc:
        return None, detached_board_result(pcb, exc), None
    block = res.to_dict()
    block["design_rules"] = {**(res.design_rules or {}), **unmatched_patterns(pcb)}   # #1244
    report = read_report(res)
    if report is None:
        return res, block, None
    parity = grade(report, pcb, sch, gap=not_compared(res, sch, cannot, pcb))
    if parity.gap:
        block["parity_skipped"] = parity.gap
    return res, {**block, **parity.fields(),
                 **unclean_fields(report, pcb, parity=parity)}, parity
