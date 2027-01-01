"""SR-2288 — the DRC / completeness record a fab bundle carries.

``export_fab_package`` used to hash every file it wrote and say nothing about
the board those files came from: a bundle exported from a board with open nets
came back ``ok: true`` with no warning, indistinguishable from a finished one.
This module runs KiCad's own DRC on the board being exported — the same
``kicad-cli pcb drc --schematic-parity --refill-zones`` an agent would run by
hand, under the board's own rules, zones refilled in memory (the gerber export
refills at plot time too, ``--check-zones``) and the board file never saved —
or, for an export that plots the stored fill, without the refill (#849) — and
turns the report into one record for the manifest and the result.

The verdict is KiCad's DRC, never a router's own summary.

``verdict`` is ``"pass"`` only when DRC ran and found zero error-severity
violations, zero unconnected items and no difference from the schematic that is a finding,
and no check was weakened. When it found none of those but the project set a
check to ``ignore``, lowered one from error to warning, or has a custom rule that does
either, the verdict is ``"incomplete"`` and ``project_ignored_checks``,
``project_lowered_checks`` or ``project_weakening_rules`` names it
(``core.ignored_checks``; what every emitted project carries does not count).
A weakened check a named person accepted in ``design_review`` is in ``waived_checks``
instead, and the verdict is ``"pass_with_waivers"`` when nothing else is open: a warning
that says who and why, also under ``strict``.
``core.parity_grade`` says which differences are findings (#847): a crossed net, a missing,
extra or wrong part. A net that only has another name on the board is counted
(``parity_renamed_count``) and fails nothing. A board that was not compared with a
schematic at all is ``"incomplete"`` too: KiCad's empty list is then no answer.

Default policy is to WARN (the bundle ships, ``ok`` unchanged); ``strict=True``
turns the same findings into errors, so ``ok`` is ``False`` — the same
warn-by-default / refuse-on-request split the antenna gate (SR-767) uses.
"""
from __future__ import annotations

import re
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from silkrein.core.cli import KiCadCli
from silkrein.core.ignored_checks import KEY, WAIVED, drc_failed, graded, ignored_fields
from silkrein.core.parity_grade import Parity, grade, not_compared, said
from silkrein.core.unrun_check import check_error_warnings, unrun

DRC_COMMAND = "kicad-cli pcb drc --severity-all --schematic-parity --refill-zones"

#: differences from the schematic named in the record and its message
_SHOWN = 6
_NET_RE = re.compile(r"\[([^\]]+)\]")


def _unconnected_nets(groups: list[dict]) -> list[str]:
    """The net names an ``unconnected_items`` list names — ``"Pad 1 [VOUT] of
    R2"`` → ``VOUT`` — sorted, de-duplicated. A group with no bracketed name
    contributes ``"<unnamed>"``."""
    nets: set[str] = set()
    for g in groups:
        name = None
        for item in g.get("items") or []:
            m = _NET_RE.search(str(item.get("description", "")))
            if m:
                name = m.group(1)
                break
        nets.add(name or "<unnamed>")
    return sorted(nets)


def summarize_drc_report(report: dict, pcb: Path | None = None,
                         parity: Parity | None = None) -> dict[str, Any]:
    """Counts + verdict from a ``kicad-cli pcb drc --format json`` report of ``pcb``, whose
    project and custom rules say what was weakened; without it only the report does.
    ``parity`` is :func:`~silkrein.core.parity_grade.grade` of the report; made here when not
    given, for a run that was asked for no comparison or is known to have made one."""
    violations = report.get("violations") or []
    unconnected = report.get("unconnected_items") or []
    rows = report.get("schematic_parity") or []
    parity = parity or grade(report, pcb)
    errors = [v for v in violations if v.get("severity") == "error"]
    parity_errors = [v for v in rows if v.get("severity") == "error"]
    rec = {
        "checked": True,
        "error_count": len(errors),
        "warning_count": sum(1 for v in violations
                             if v.get("severity") == "warning"),
        "errors_by_type": dict(sorted(Counter(
            str(v.get("type", "?")) for v in errors).items())),
        "unconnected_count": len(unconnected),
        "unconnected_nets": _unconnected_nets(unconnected),
        "parity_count": len(rows),
        "parity_error_count": len(parity_errors),
        "parity_by_type": dict(sorted(Counter(
            str(v.get("type", "?")) for v in rows).items())),
        "parity_finding_count": len(parity.findings),
        "parity_renamed_count": parity.renamed,
        **({"parity_findings": [said(v) for v in parity.findings[:_SHOWN]]}
           if parity.findings else {}),
        **({"parity_unjudged": parity.open} if parity.unjudged else {}),
    }
    ignored = ignored_fields(report, pcb)
    # None: nothing looked for open nets, so a count of 0 does not say there are none
    rec["complete"] = (None if not unconnected
                       and "unconnected_items" in _switched_off(ignored) else not unconnected)
    failed = drc_failed(report, parity)
    rec["verdict"] = "incomplete" if parity.open and not failed else graded(ignored, failed=failed)
    return {**rec, **ignored}


def _switched_off(ignored: dict) -> set[str]:
    """Every check that did not run. One somebody accepted did not run either."""
    return {*ignored.get(KEY, ()), *(w["check"] for w in ignored.get(WAIVED, ())
                                     if w["severity"] == "ignore")}


def waiver_notes(rec: dict) -> list[str]:
    """What a reader of the bundle is told of each accepted check. Never an error."""
    return [f"DRC: {w['check']} ({w['severity']}) was not held to KiCad's severity; accepted "
            f"by {w['by']}: {w['reason']}" for w in rec.get(WAIVED, ())]


def findings(rec: dict) -> list[str]:
    """One message per reason the verdict is not a pass (:func:`waiver_notes` has the
    accepted checks, which are no such reason)."""
    if not rec.get("checked"):
        msg = (f"DRC: the board could not be checked ({rec.get('reason')}) — "
               "this bundle carries no completeness verdict")
        return [msg, *check_error_warnings(rec, "DRC")]
    out = []
    if rec["unconnected_count"]:
        nets = rec["unconnected_nets"]
        shown = ", ".join(nets[:12]) + (f", … (+{len(nets) - 12})"
                                        if len(nets) > 12 else "")
        out.append(
            f"DRC: board has {rec['unconnected_count']} unconnected item(s) on "
            f"{len(nets)} net(s) [{shown}] — this bundle is from an UNFINISHED "
            "board; finish routing (list_unrouted_nets) before ordering")
    if rec["error_count"]:
        out.append(f"DRC: {rec['error_count']} error(s) "
                   f"{rec['errors_by_type']} — see drc.json")
    if n := rec["parity_finding_count"]:
        more = f"; … (+{n - _SHOWN})" if n > _SHOWN else ""
        out.append(f"DRC: the board does not match its schematic, {n} difference(s) "
                   f"[{'; '.join(rec['parity_findings'])}{more}]: sync_board_to_schematic, or "
                   "correct the schematic — see drc.json")
    if why := rec.get("parity_unjudged"):
        out.append(f"DRC: {why}")
    if why := rec.get("parity_skipped"):
        out.append(f"DRC: the board was not compared with a schematic ({why})")
    if rec.get("reason"):
        out.append(f"DRC: {rec['reason']} — the error count leaves out what they would find")
    return out


def _drc_with_parity(cli: KiCadCli, pcb: Path, report_path: Path, parity: bool,
                     refill_zones: bool = True):
    """``run_drc`` for the bundle; with ``parity``, the board's schematic is
    staged where kicad-cli reads it (``parity_schematic``, #194): a routed board
    has no same-stem sheet, and kicad-cli then checks no parity at all, rc 0."""
    from silkrein.core.drc import run_drc
    from silkrein.core.schematic import parity_schematic
    with parity_schematic(pcb) if parity else nullcontext() as cannot:
        res = run_drc(pcb, cli=cli, report_path=report_path, severity="all",
                      schematic_parity=parity and cannot is None, rules_from=pcb,
                      refill_zones=refill_zones)
    if parity and cannot is not None:
        res.parity_skipped = cannot
    return res


def board_drc_record(cli: KiCadCli, pcb: Path, sch: Path | None,
                     report_path: Path, *, refill_zones: bool = True) -> dict[str, Any]:
    """Run DRC on ``pcb`` (writing the JSON report to ``report_path``) and
    summarize it. ``refill_zones`` is the export's own: DRC grades the copper that is
    plotted, refilled or as stored (#849). Never raises: a DRC that cannot run comes back
    ``{"checked": False, "verdict": "unchecked", "reason": …}``."""
    from silkrein.core.drc import DRC_COULD_NOT_RUN

    parity = bool(sch and Path(sch).is_file())
    command = DRC_COMMAND if refill_zones else DRC_COMMAND.replace(" --refill-zones", "")
    base = {"command": command if parity else command.replace(" --schematic-parity", ""),
            "parity_checked": parity}
    try:
        res = _drc_with_parity(cli, pcb, report_path, parity, refill_zones)
    except Exception as exc:  # reported in the record, never swallowed
        if code := getattr(exc, "code", None):     # DesignRulesError: which refusal (#848)
            base = {**base, "error": code}
        return unrun(exc, expected=DRC_COULD_NOT_RUN, what="fab-package DRC",
                     limit=None, **base, verdict="unchecked")
    report = getattr(res, "report", None)
    if not isinstance(report, dict):
        stderr = (getattr(res, "stderr", "") or "").strip()[:300]
        return {**base, "checked": False, "verdict": "unchecked",
                "reason": f"kicad-cli pcb drc rc={res.returncode}, no report"
                          + (f": {stderr}" if stderr else "")}
    gap = not_compared(res, Path(sch) if parity else None, pcb=Path(pcb))
    if gap:   # #194, SR-2296, #847: nothing was compared
        base = {**base, "parity_checked": False, "parity_skipped": gap}
        if getattr(res, "parity_skipped", None):        # and nobody asked kicad-cli to
            base["command"] = command.replace(" --schematic-parity", "")
    if said := (getattr(res, "design_rules", None) or {}).get("dru_warnings"):
        base = {**base, "rules_warnings": said}
    return {**base, **summarize_drc_report(report, pcb, grade(report, pcb, sch, gap=gap))}
