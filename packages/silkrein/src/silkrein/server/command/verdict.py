"""One line and one exit code for a tool's result, and a result short enough to read (#875).

The line says only what the result says. A result with no field this module can read as pass or
fail is ``UNJUDGED``, with the exit code of a gap: an answer nobody read is not a pass. Only a
tool named in ``JUDGES_NOTHING`` ends as ``DONE``, exit code 0, in that case.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.core.check_waivers import WAIVED
from silkrein.core.ignored_checks import PASS_WITH_WAIVERS, WEAKENED
from silkrein.server.command import tool_rules

CLEAN, FINDINGS, REFUSED, GAP = 0, 1, 2, 3
EXIT_CODES = {
    CLEAN: "ran, and reports nothing wrong",
    FINDINGS: "ran, and found something",
    REFUSED: "did not run, or could not finish",
    GAP: "ran, but something it should judge was not assessed",
}

Verdict = tuple[str, str, int]

#: The block the server adds from this module's reading (:mod:`silkrein.server.assessment`):
#: not read again here, and left out of the short result, whose first line says the same.
ASSESSMENT = "assessment"

_GOOD = {"pass", "passed", "clean", "ok", "no_findings", "agree", "clear", "clear pass",
         "match_meets_bar", "bypass_meets_bar"}
_BAD = {"fail", "failed", "findings", "violation", "violations", "blocked", "over", "clear fail",
        "infeasible", "match_short_of_bar", "tune_the_antenna", "mismatch", "refused",
        "mount_mismatch", "package_mismatch", "too_close", "unprotected", "not_met", "stale",
        "violated"}
_OPEN = {"incomplete", "not_assessed", "partly_assessed", "unchecked", "unknown", "undetermined",
         "unverified", "skipped", "no_rated_parts", "unconfirmed", "undecided",
         "unreadable", "aborted", "no_samples", "under_integrated", "coverage_unknown",
         "undersampled", "rising",
         "error", "unmeasured", "not_enforced", "not_compared", "outside_model_range"}
#: What a result calls the things it found wrong; the names in one row mean the same, and
#: the first one present is counted.
_WRONG = (("violations", "violation_count"), ("findings", "finding_count"),
          ("errors", "error_count"), ("mismatches", "mismatch_count"), ("conflicts",),
          ("blockers",), ("unprotected",), ("crossings",), ("critical",),
          ("failed",))
#: Names that are findings in a check, and may be plain facts in a tool that only describes.
_WRONG_IN_A_CHECK = (("contention",), ("held_inactive",), ("floating",), ("problems",),
                     ("drift",), ("stale",), ("blocked_parts",), ("flags",))
#: A row of such a list that says the thing is in order, or was not judged, is no finding.
_NO_FINDING = {"ok", "info", "pass", "unassessed", "unverifiable"}
_LEFT_OUT = (("not_assessed",), ("not_checked", "unchecked"), ("undetermined",),
             ("not_compared",), ("uninspected",), ("unknown", "unknown_count"),
             ("unverified_refs", "unverifiable_count"), ("ratings_unchecked",),
             ("undecided", "undecided_count"), ("waits_for_driver",),
             ("unassessed", "unassessed_count"), ("rules_unverified",), ("rules_skipped",),
             ("skipped_parts",), ("scans_unchecked",))
#: How much a check looked at: none is no pass, whatever else it says.
_LOOKED_AT = ("checked", "assessed", "checked_count", "compared", "checked_nets", "external_count",
              "declared", "straps", "control_pins", "dependencies", "parts_compared",
              "area_arrays", "bus_pins")
#: A block that shows how things were, or could be, not how they are.
_NOT_THE_RESULT = {"before", "baseline", "bare", "bypass", "ideal", "input"}
#: Beside ``traceability.verdicts.VERDICT_FIELDS``, the list the design trace reads: false is a
#: finding, null is "could not be judged".
_MORE_VERDICT_FIELDS = ("all_ok", "in_sync", "coexistence_ok", "link_closed", "beats_baseline",
                        "all_pass", "met")
#: The tools whose ``ok`` is their verdict, not only a word that they ran.
_OK_IS_VERDICT = {"check_design_records", "check_isolation_topology_tool", "check_mount_agreement",
                  "check_part_selections", "derive_boot_sequence_tool", "diff_gerbers_vs_pcb",
                  "openems_antenna_setup_check", "report_requirements_trace",
                  "validate_footprint", "verify_boot_sequence_tool"}
#: The tools that do, describe, compare or compute something and pass no verdict on the design.
#: A tool that is not here and whose result cannot be read ends as ``UNJUDGED``, so a new one
#: fails closed. Leave out every tool that finds faults, whatever its name.
JUDGES_NOTHING = re.compile(
    r"^(add|annotate|apply|attach|calculate|compare|connect|construct|delete|derive|describe"
    r"|design_nfc|download|enclosure_to|ensure|estimate|export|extract|fetch|find|generate|import|install"
    r"|ipc|list|lookup|mirror|move|openems_(emit|export|fit|plan|simulate|synthesize)|place|plan"
    r"|price|quote|record|register|remove|rename|render|resolve|rotate|save|search|select|size"
    r"|start|stop|strip|suggest|synthesize)_"
    r"|^(analyze_reflection_tool|antenna_to_touchstone|autorouter_diagnostics|board_summary"
    r"|bom_variants_supported|build_pcb|build_project|build_status|component_heights"
    r"|decide_architecture|diff_boards|diff_schematics|fanout|fmea_skeleton|frame_antenna_states"
    r"|inspect_checkpoint|kicad_version|openems_antenna_in_product|openems_antenna_isolation"
    r"|openems_measure_crosstalk|openems_rf_net_sparams|openems_simulate|openems_status"
    r"|panelize_board"
    r"|rank_thermal_via_arrays_tool|recommend_stackup|refine_region|repair_planes"
    r"|report_board_craft|report_placement_channels|routability_diagnostics|route_rf_chain"
    r"|router_backends|schematic_to_spec|segment_currents_tool|server_info"
    r"|spice_backend_diagnostics|spice_compare_candidates|spice_simulate|spice_sweep_parameter"
    r"|stitch_planes|sync_board_to_schematic|trace_requirements)$")


def only_does(name: str) -> bool:
    return bool(JUDGES_NOTHING.match(name)) and name not in _OK_IS_VERDICT


def count(value: Any) -> int:
    """How many things a count, a list or a dict of lists holds. A bool is no count."""
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        return sum(map(count, value.values()))
    return len(value) if isinstance(value, list | tuple | str) else 0


def _texts(value: Any) -> list[str]:
    """What a list of warnings says. Some tools return only how many there are
    (``check_placement``: ``"warnings": 1``), which says nothing to read (#1012)."""
    return [str(v) for v in value] if isinstance(value, list | tuple) else []


#: The tools that route nets. ``route_feedback`` moves parts and ``route_rf_chain`` draws one line.
_ROUTES = re.compile(r"^(autoroute$|route_(?!feedback|rf_chain)|cooperative_route)")
_LABELS = ("net", "ref", "name", "check", "what")


def _names(value: Any, limit: int = 6) -> str:
    items = [str(next((v[k] for k in _LABELS if v.get(k)), None)
                 or next((x for x in v.values() if isinstance(x, str)), "?"))[:80]
             if isinstance(v, dict) else str(v)[:80] for v in value]
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


#: An ``ok: false`` with a reason that is a judgement, not a refusal: the work was done.
_GRADED = ("drc_clean=false & pcb_out>0", "stage=isolation_unchecked & pcb_out>0",
           "drc_after.violations=0", "drc_after.violations>0",
           "outline_fit.ok=false", "blocked_by>0", "error=via_net_changed", "reason~^NO candidate")


def _refused(r: dict) -> Verdict | None:
    if r.get("ok") is not False:
        return None
    if r.get("returncode") and not (r.get("error") or r.get("reason") or r.get("report")):
        return "FAILED", str(r.get("stderr") or f"exit code {r['returncode']}").strip(), REFUSED
    if not (r.get("error") or r.get("reason")) or tool_rules.said(_GRADED, r):
        return None
    why = str(r.get("reason") or r["error"])
    if r.get("error") == "nothing_checked":     # #844: it ran, and there was nothing to judge
        return "INCOMPLETE", why, GAP
    near = r.get("did_you_mean")
    if near:
        # ``triage_parts`` gives one name for each field, an undeclared argument a list
        names = [n for v in near.values() for n in ([v] if isinstance(v, str) else v)]
        why += f" Closest: {', '.join(dict.fromkeys(names))}."
    return ("REFUSED" if r.get("error_type") == "input" else "FAILED"), why, REFUSED


def _drc_line(report: dict, *, parity_ran: bool, wrong: int | None = None) -> tuple[str, bool]:
    """A KiCad DRC report in one line, and whether it holds anything to fix. KiCad writes an
    empty parity list also when it compared nothing, so the caller says if it did. ``wrong``:
    how many differences from the schematic are findings (``core.parity_grade``); all of
    them when the result does not say."""
    counts = report.get("counts") or {}

    def of(key: str) -> tuple[int, int]:
        if key in counts:
            block = counts[key]
            return block.get("total", 0), block.get("by_severity", {}).get("error", 0)
        rows = report.get(key) or []
        return len(rows), sum(v.get("severity") == "error" for v in rows)

    (total, errors), (unrouted, _), (parity, _) = map(
        of, ("violations", "unconnected_items", "schematic_parity"))
    graded = parity if wrong is None else wrong
    harmless = f" ({graded} to correct)" if graded != parity else ""
    line = (f"DRC {errors} errors, {total - errors} warnings, {unrouted} unconnected, "
            + (f"{parity} differences from the schematic{harmless}" if parity_ran
               else "not compared with the schematic"))
    return line, bool(errors or unrouted or graded)


def _unjudged(block: dict) -> list[str]:
    """What a block of ``verify`` had before it and did not judge: a check that crashed or left
    a pin or net open, a sheet that was not scored. A check in ``not_assessed`` is not one: it
    found nothing on this board to look at."""
    checks = block.get("checks") or {}
    out = [f"{name} ({row.get('error') or row.get('reason') or 'left open'})"
           for name, row in checks.items() if row.get("status") in ("failed", "partly_assessed")]
    return out + [f"legibility of {sheet} ({why})"
                  for sheet, why in (block.get("not_scored") or {}).items()]


WITH_WAIVERS = "PASS WITH WAIVERS"


def _accepted(block: dict) -> str:
    """The weakened checks of ``block`` a named person accepted, and who."""
    return ", ".join(f"{w['check']} ({w['by']})" for w in block.get(WAIVED) or ())


def _verify(r: dict) -> Verdict:
    said, gaps, bad = [], [], False
    erc, drc = r.get("erc_completeness") or {}, r.get("drc") or {}
    if erc.get("errors") is None:
        gaps.append(f"ERC ({erc.get('reason') or 'no schematic'})")
    else:
        said.append(f"ERC {erc['errors']} errors")
        bad = erc["errors"] > 0
    if drc.get("report"):
        line, wrong = _drc_line(drc["report"], parity_ran=not drc.get("parity_skipped"),
                                wrong=drc.get("parity_findings"))
        if why_not := drc.get("parity_skipped") or drc.get("parity_unjudged"):
            gaps.append(f"schematic against board ({why_not})")
        said.append(line)
        bad |= wrong
    else:
        gaps.append(f"DRC ({drc.get('reason') or (drc.get('stderr') or 'no board').strip()})")
    gaps += [f"part of {name} ({block.get('reason')})"
             for name, block in (("ERC", erc), ("DRC", drc))
             if any(key in block for key in WEAKENED)]
    gaps += [f"{name.replace('_', ' ')} ({row.get('reason') or 'did not run'})"
             for name, row in drc.items() if isinstance(row, dict) and row.get("checked") is False]
    accepted = [f"{name} {_accepted(block)}" for name, block in (("ERC", erc), ("DRC", drc))
                if block.get(WAIVED)]
    idle: list[str] = []
    for name in ("bring_up", "legibility"):
        block = r.get(name) or {}
        status = block.get("status")
        if status == "findings":
            what = block.get("with_findings") or block.get("kinds") or ["findings"]
            said.append(f"{name}: {_names(what)}")
            bad = True
        elif status not in _GOOD and not block.get("checks") and status != "partly_assessed":
            gaps.append(f"{name} ({block.get('reason') or block.get('error') or 'did not run'})")
        gaps += _unjudged(block)
        idle += block.get("not_assessed") or []
    partial = f"; start-up checks with nothing to judge: {_names(idle)}" if idle else ""
    said += [f"WAIVED by a person: {', '.join(accepted)}"] if accepted else []
    why = "; ".join(said) + (f"; NOT ASSESSED: {'; '.join(gaps)}" if gaps else "") + partial
    if bad:
        return "FINDINGS", why, FINDINGS
    if gaps:
        return "INCOMPLETE", why.lstrip("; "), GAP
    return WITH_WAIVERS if accepted else "CLEAN", why, CLEAN


def _review(r: dict) -> Verdict:
    found = r.get("with_findings")
    said = [f"findings in {_names(found, 12)}" if found else "no findings",
            f"{len(r.get('passed') or [])} checks passed"]
    if r.get("failed"):
        said.append(f"COULD NOT RUN: {_names(r['failed'], 12)}")
    waiting = len(r.get("not_assessed") or {}) + len(r.get("partly_assessed") or {})
    if waiting:
        said.append(f"{waiting} not or partly assessed (each says what it needs under unlock)")
    if r.get("waived"):
        said.append("WAIVED by a person, not checked: "
                    + _names([f"{row} ({_accepted({WAIVED: said_of})})"
                              if isinstance(said_of, list) else row
                              for row, said_of in r["waived"].items()], 12))
    if r.get("waived_items"):
        n = sum(row["count"] for rows in r["waived_items"].values() for row in rows)
        said.append(f"{n} single items waived in {_names(r['waived_items'], 12)}")
    word = str(r.get("verdict") or "incomplete")
    return word.upper().replace("_", " "), "; ".join(said), {
        "pass": CLEAN, "pass_with_waivers": CLEAN, "findings": FINDINGS}.get(word, GAP)


def _score(r: dict) -> Verdict:
    s = r.get("summary") or {}
    bad = s.get("lethal", 0) + s.get("hard", 0)
    why = ", ".join(f"{s.get(k, 0)} {k}" for k in ("lethal", "hard", "soft", "cosmetic"))
    return ("FINDINGS", why, FINDINGS) if bad else ("CLEAN", why, CLEAN)


def _unrouted(r: dict) -> Verdict:
    n = r.get("net_count")
    if n is None:
        return "UNJUDGED", "the result gives no net count", GAP
    return ("FINDINGS", f"{n} nets not fully routed", FINDINGS) if n else (
        "CLEAN", "every net is routed", CLEAN)


def _export(r: dict) -> Verdict:
    """One row per kind asked for, and no word about the whole."""
    rows = {k: v for k, v in r.items() if isinstance(v, dict)}
    failed = [k for k, v in rows.items() if v.get("ok") is False]
    skipped = [f"{k} ({v['skipped']})" for k, v in rows.items() if v.get("skipped")]
    done = [k for k in rows if k not in failed and not rows[k].get("skipped")]
    why = "; ".join(f"{said}: {_names(what, 12)}" for said, what in (
        ("failed", failed), ("not written", skipped), ("written", done)) if what)
    if failed or not done:
        return "FAILED", why or "nothing was written", REFUSED
    return ("INCOMPLETE", why, GAP) if skipped else ("DONE", why, CLEAN)


def _patched(r: dict) -> Verdict:
    """``patch_route``: its ``ok`` says that a board came back, not that it is clean."""
    if r.get("ok") is False:
        return "FAILED", "no board came back", REFUSED
    left, new = r.get("open"), r.get("new_errors")
    if left is None or new is None:
        return "INCOMPLETE", str(r.get("drc_unrun") or "the new board was not graded"), GAP
    why = f"{left} open connections, {new} new DRC errors"
    if left or new:
        return "FINDINGS", why, FINDINGS
    # ``clean`` also says what the isolation check found. ``drc_clean`` alone does not count:
    # it stays false for an error that the board had before it was routed.
    if r.get("clean") is False or r.get("stage"):
        why = "; ".join([why, *map(str, r.get("not_clean_reasons") or [r.get("reason")])])
        return ("INCOMPLETE", why, GAP) if _no_isolation_verdict(r) else (
            "FINDINGS", why, FINDINGS)
    return "CLEAN", why, CLEAN


def _no_isolation_verdict(r: dict) -> bool:
    """The routed board is there, and KiCad could not check its isolation spacing."""
    return r.get("stage") == "isolation_unchecked" and r.get("drc_clean") is None


def _packed(r: dict) -> Verdict:
    """``export_fab_package``: an unfinished board leaves ``ok`` true and ``errors`` empty; its
    DRC verdict is in ``drc``."""
    drc, errors = r.get("drc") or {}, r.get("errors") or []
    said = [f"{len(errors)} errors"] if errors else []
    if drc.get("checked"):
        said.append(f"DRC {drc.get('error_count', 0)} errors, "
                    f"{drc.get('unconnected_count', 0)} unconnected")
        if wrong := drc.get("parity_finding_count"):
            said.append(f"{wrong} differences from the schematic to correct")
    else:
        said.append(f"NOT ASSESSED: DRC ({drc.get('reason') or 'no DRC in the result'})")
    skipped = drc.get("parity_skipped") or drc.get("parity_unjudged")
    if skipped:
        said.append(f"NOT ASSESSED: board against schematic ({skipped})")
    if drc.get(WAIVED):
        said.append(f"WAIVED by a person: {_accepted(drc)}")
    said.append(f"{count(r.get('warnings'))} warnings")
    why = "; ".join(said)
    if errors or r.get("ok") is False or drc.get("verdict") == "fail":
        return "FINDINGS", why, FINDINGS
    word = {"pass": "CLEAN", PASS_WITH_WAIVERS: WITH_WAIVERS}.get(drc.get("verdict"))
    return (word, why, CLEAN) if word and not skipped else ("INCOMPLETE", why, GAP)


def _adjusted(r: dict) -> Verdict:
    """``route_feedback`` moves parts; it says why it stopped, not that a board is good."""
    if r.get("available") is False:
        return "FAILED", str(r.get("reason") or "the router is not available"), REFUSED
    why = str(r.get("stopped_because") or "")
    return ("INCOMPLETE", why, GAP) if why == "drc_unchecked" else ("DONE", why, CLEAN)


def _matched(r: dict) -> Verdict:
    """``route_length_matched``: the length match is the point, DRC cannot see it."""
    word, why, code = _routed(r)
    report = r.get("match_report") or {}
    if code == FINDINGS or report.get("all_matched") is False:
        said = "" if code == FINDINGS else "a group is not length matched"
        return "FINDINGS", "; ".join(filter(None, (said, why))), FINDINGS
    left = report.get("not_checked") or [w for w in _texts(report.get("warnings"))
                                         if "not independently verified" in w]
    if left or report.get("all_matched") is None:
        what = _names(left) if isinstance(left, list | tuple | dict) and left else "no report"
        return "INCOMPLETE", f"{why}; NOT ASSESSED: the length match ({what})", GAP
    return word, why, code


def _report_after(r: dict) -> dict | None:
    after = r.get("drc_after")
    return after if isinstance(after, dict) and {"counts", "violations"} & set(after) else None


def _routed(r: dict) -> Verdict:
    """A router is judged by the DRC of the board it made: the report when the result carries it,
    else ``drc_clean`` and its reasons. With neither, nobody looked."""
    clean, after = r.get("drc_clean"), _report_after(r)
    reasons = "; ".join(map(str, r.get("not_clean_reasons") or [])) or (
        str(r.get("reason") or "") if r.get("ok") is False else "")
    line, wrong = _drc_line(after, parity_ran=False) if after else ("", False)
    why = "; ".join(filter(None, (line, reasons)))
    if not wrong and _no_isolation_verdict(r):
        return "INCOMPLETE", f"NOT ASSESSED: {why}", GAP
    if wrong or clean is False or r.get("ok") is False:
        return "FINDINGS", why or "the board is not clean", FINDINGS
    if clean is None and ("drc_clean" in r or not after):
        return "INCOMPLETE", why or "no DRC of the new board", GAP
    return "CLEAN", why, CLEAN


def _edges(r: dict) -> Verdict:
    """``analyze_ibis_link_tool`` has one verdict per edge: ``ok`` or what is wrong with it."""
    said = {name: str(row.get("verdict") or "no verdict")
            for name, row in (r.get("edges") or {}).items()}
    bad = [f"{name}: {why}" for name, why in said.items() if why != "ok"]
    if bad or not said:
        return ("FINDINGS", "; ".join(bad), FINDINGS) if bad else (
            "INCOMPLETE", "no edge was judged", GAP)
    return "CLEAN", f"{_names(list(said))}: ok", CLEAN


def _probed(r: dict) -> Verdict:
    """``diagnose_routability``: what the probe could not route is in ``summary``."""
    left = (r.get("summary") or {}).get("nets_failed")
    if left is None:
        return "INCOMPLETE", "the probe gives no count of failed nets", GAP
    return ("FINDINGS", f"{left} nets the probe could not route", FINDINGS) if left else (
        "CLEAN", "the probe routed every net", CLEAN)


def _built(r: dict) -> Verdict:
    """``build_project`` can ship a schematic whose nets are not the spec's, as a report."""
    nets = r.get("netlist_partition") or {}
    if nets.get("ok") is False:
        kinds = [f"{count(v)} {k}" for k, v in nets.items() if isinstance(v, list) and v]
        return "FINDINGS", f"the nets are not the spec's: {', '.join(kinds)}", FINDINGS
    erc = (r.get("schematic_erc") or {}).get("errors")
    if erc:
        return "FINDINGS", f"ERC finds {erc} errors in the schematic", FINDINGS
    said = _general("build_project", r)
    why = str(nets.get("reason") or "")
    if said[2] == CLEAN and nets.get("checked") is False and not why.startswith("schematic=False"):
        return "INCOMPLETE", f"NOT ASSESSED: the nets against the spec ({why})", GAP
    return said


def _spec_read(r: dict) -> Verdict:
    """``check_spec``: what the spec leaves open on purpose is waived, and is no plain pass
    (#1301)."""
    if r.get("verdict") != PASS_WITH_WAIVERS:
        return _general("check_spec", {k: v for k, v in r.items() if k != "verdict"})
    rows = [w["ref"] + (f".{w['pin']}" if w["pin"] else "")
            + f" ({w['reason'] or 'no reason given'})" for w in r["waivers"]]
    return WITH_WAIVERS, f"WAIVED in the spec: {_names(rows)}", CLEAN


def _designed(r: dict) -> Verdict:
    """``synthesize_design``: ``ok`` says that a design came out; ``mask_check`` simulated it."""
    word, why, code = _general("synthesize_design", r)
    met = (r.get("mask_check") or {}).get("ok")
    if code == FINDINGS or met is True:
        return word, why, code
    if met is False:
        return "FINDINGS", "the simulated design misses its mask", FINDINGS
    return "INCOMPLETE", "; ".join(filter(None, ("NOT ASSESSED: nothing was simulated", why))), GAP


def _drc_errors(report: dict) -> int:
    total = (report.get("counts") or {}).get("violations")
    if total is not None:
        return total.get("by_severity", {}).get("error", 0)
    return sum(v.get("severity") == "error" for v in report.get("violations") or [])


def _changed_board(r: dict, *, parity_ran: bool = False) -> Verdict:
    """An edit that ran DRC did what it was asked; the line says what DRC finds now, and more
    errors than before it are a finding. An open connection is none: ``delete_tracks`` makes
    them. Only ``sync_board_to_schematic`` runs it with the schematic beside the board."""
    after = _report_after(r)
    if not after and _off(r.get("drc_delta") or {}):
        return "DONE", "no DRC of the new board", CLEAN
    if not after:
        given = r.get("drc_after")
        why = (given.get("error") if isinstance(given, dict) else None) or "it gave no report"
        return "INCOMPLETE", f"NOT ASSESSED: DRC of the new board ({why})", GAP
    why = f"now {_drc_line(after, parity_ran=parity_ran)[0]}"
    before = r.get("drc_before")
    new = _drc_errors(after) - _drc_errors(before) if isinstance(before, dict) else 0
    if r.get("ok") is False:
        return "FINDINGS", f"{r.get('reason') or 'the tool reports ok: false'}; {why}", FINDINGS
    if new > 0:
        return "FINDINGS", f"{new} more DRC errors than before the edit; {why}", FINDINGS
    return "DONE", why, CLEAN


def _spaced(r: dict) -> Verdict:
    """``safety_spacing_report``: a pair no rule on the board covers was not measured, and is not
    in ``errors``. One further apart than the probe reaches is compliant; ``functional``
    insulation needs no rule."""
    word, why, code = _general("safety_spacing_report", r)
    open_ = []
    for pair in r.get("pairs") or []:
        said = " to ".join(map(str, pair.get("domains") or ["?"]))
        if pair.get("enforced") is False:
            if (pair.get("inputs") or {}).get("insulation") != "functional":
                open_.append(f"{said} (no rule on the board)")
            continue
        rows = pair.get("measurements") or []
        bare = [str(m.get("constraint")) for m in rows if m.get("required_mm") is None]
        if bare or not rows:
            open_.append(f"{said} (no {' or '.join(bare) or 'spacing'} rule on the board)")
    if not open_:
        return word, why, code
    why = f"{why}; NOT ASSESSED: {_names(open_)}"
    return ("INCOMPLETE", why, GAP) if code == CLEAN else (word, why, code)


_OWN: dict[str, Callable[[dict], Verdict]] = {
    "verify": _verify,
    "design_review": _review,
    "score_schematic": _score,
    "list_unrouted_nets": _unrouted,
    "export": _export,
    "patch_route": _patched,
    "export_fab_package": _packed,
    "route_feedback": _adjusted,
    "route_length_matched": _matched,
    "analyze_ibis_link_tool": _edges,
    "diagnose_routability": _probed,
    "build_project": _built,
    "check_spec": _spec_read,
    "synthesize_design": _designed,
    "safety_spacing_report": _spaced,
}


def _present(r: dict, rows: tuple[tuple[str, ...], ...]) -> dict[str, Any]:
    """For each row of synonyms, the first name the result has, with its value."""
    keys = (next((k for k in row if isinstance(r.get(k), int | list | tuple | dict)), None)
            for row in rows)
    return {k: r[k] for k in keys if k}


#: These read every block of their result themselves.
_BLOCKS_READ = {"verify", "design_review", "export"}


def _faults(value: Any) -> int:
    """How many rows of a list of findings are findings; else :func:`count`."""
    if not isinstance(value, list | tuple):
        return count(value)
    return sum(not (isinstance(v, dict) and (
        v.get("severity") in _NO_FINDING or v.get("tier") in ("soft", "cosmetic")))
        for v in value)


class _Read:
    """What one block of a result says: ``bad``, ``gaps``, and whether it judges at all."""

    def __init__(self, r: dict, *, check: bool = True) -> None:
        from silkrein.analysis.traceability.verdicts import VERDICT_FIELDS
        if isinstance(r.get("counts"), dict):
            r = {**r["counts"], **r}
        word = next((r[k].lower() for k in ("verdict", "status", "decision")
                     if isinstance(r.get(k), str)), "")
        word = "undetermined" if word.startswith("too close to call") else word
        wrong = _present(r, _WRONG + (_WRONG_IN_A_CHECK if check else ()))
        fields = [k for k in (*VERDICT_FIELDS, *_MORE_VERDICT_FIELDS) if k in r]
        self.word = word
        self.bad = [f"{_faults(v)} {k.replace('_count', 's')}" for k, v in wrong.items()
                    if _faults(v)]
        self.bad += [f"{k.replace('_', ' ')}: no" for k in fields if r[k] is False]
        if word in _BAD and not self.bad:
            self.bad.append(f"the tool says {word}")
        self.gaps = [
            f"{k.replace('_', ' ')}: {_names(v) if isinstance(v, list | tuple | dict) else v}"
            for row in _LEFT_OUT for k, v in self._open(r, row)]
        self.gaps += [f"{k.replace('_', ' ')}: not judged" for k in fields if r[k] is None]
        self.gaps += [f"{k.replace('_', ' ')}: none, so nothing was looked at" for k in _LOOKED_AT
                      if check and k in r and r[k] is not None and r[k] is not True and not r[k]]
        if r.get("degraded"):
            self.gaps.append("degraded: part of the check did not run")
        if word in _OPEN and not self.gaps:
            self.gaps.append(f"the tool says {word}")
        self.judges = bool(wrong or word in _GOOD | _BAD | _OPEN
                           or any(isinstance(r[k], bool) for k in fields))


    @staticmethod
    def _open(r: dict, row: tuple[str, ...]) -> list[tuple[str, Any]]:
        """The first of the synonyms in ``row`` that holds something. A pin whose driver is
        confirmed does not wait."""
        for k in row:
            v = r.get(k)
            if isinstance(v, list | tuple):
                v = [x for x in v if not (isinstance(x, dict) and x.get("confirmed") is True)]
            if isinstance(v, int | list | tuple | dict) and count(v):
                return [(k, v)]
        return []


def _inside(r: dict, depth: int = 2) -> list[tuple[str, _Read]]:
    """The blocks of a result that judge something, for a result with no verdict of its own."""
    out = []
    for name, block in r.items():
        if isinstance(block, dict) and not block.get("none_found"):
            read = _Read(block)
            if read.judges:
                out.append((name, read))
            elif depth > 1:
                out += _inside(block, depth - 1)
    return out


def _earlier(name: str) -> bool:
    """How things were before the work, or the boards a router lost with."""
    return name in ("before", "engines") or name.endswith("_before")


def _beside(r: dict, depth: int = 2) -> tuple[list[str], list[str]]:
    """What the checks a tool ran beside its work say, for a tool that routes, places or builds:
    the ones that failed, and the ones that came to no answer."""
    from silkrein.analysis.traceability.verdicts import VERDICT_FIELDS
    bad, gaps = [], []
    for name, block in r.items():
        if not isinstance(block, dict) or _earlier(name) or name in _NOT_THE_RESULT:
            continue
        if block.get("checked") is False:       # :func:`_unrun` reads these
            continue
        said = name.replace("_", " ")
        bad += [f"{said}: {'not ok' if k == 'ok' else k.replace('_', ' ') + ': no'}"
                for k in ("ok", *VERDICT_FIELDS) if block.get(k) is False]
        words = {str(block.get(k)).lower() for k in ("status", "verdict")}
        bad += [f"{said}: {w}" for w in sorted(words & _BAD)]
        gaps += [f"{said}: {w}" for w in sorted(words & (_OPEN - {"skipped"}))]
        gaps += [f"{said}: {k.replace('_', ' ')} was not judged" for k in VERDICT_FIELDS
                 if k in block and block[k] is None]
        if depth > 1:
            more = _beside(block, depth - 1)
            bad, gaps = bad + more[0], gaps + more[1]
    return bad, gaps


def _with_beside(verdict: Verdict, r: dict) -> Verdict:
    """``verdict`` with what :func:`_beside` found; a refusal stays as it is."""
    _word, why, code = verdict
    bad, gaps = _beside(r)
    if code == REFUSED or not (bad or gaps):
        return verdict
    why = "; ".join(filter(None, (*bad, why, *(f"NOT ASSESSED: {g}" for g in gaps))))
    if bad or code == FINDINGS:
        return "FINDINGS", why, FINDINGS
    return "INCOMPLETE", why, GAP


def _general(name: str, r: dict) -> Verdict:
    does = only_does(name)
    own = _Read(r, check=not does)
    bad, gaps, judged = own.bad, own.gaps, own.judges
    if not judged and not does:
        for block, read in _inside(r):
            bad = bad + [f"{block}: {why}" for why in read.bad]
            gaps = gaps + [f"{block}: {why}" for why in read.gaps]
            judged = True
    if r.get("pad_short"):
        bad = [*bad, "pads of two nets short"]
    if r.get("ok") is False and not bad:
        bad = [str(r.get("reason") or "the tool reports ok: false")]
    gaps = gaps + [f"{k}: the solve is not to be trusted" for k, v in r.items()
                   if isinstance(v, dict) and v.get("trusted") is False]
    judged = judged or (name in _OK_IS_VERDICT and r.get("ok") is True)
    noted = [f"{count(r['warnings'])} warnings"] if count(r.get("warnings")) else []
    # as in ``verify``: a check for a part this board does not have is named, and is no gap
    if idle := [k for k, v in r.items() if isinstance(v, dict) and v.get("none_found")]:
        noted.append(f"nothing to judge: {_names(idle)}")
    if bad:
        return "FINDINGS", "; ".join(bad + gaps + noted), FINDINGS
    if gaps:
        return "INCOMPLETE", "; ".join(gaps + noted), GAP
    if judged:
        return "CLEAN", "; ".join(["nothing wrong reported", *noted]), CLEAN
    if does:
        return "DONE", "; ".join(noted), CLEAN
    said = f" ({own.word})" if own.word else ""
    return "UNJUDGED", f"read the result{said}: it has no plain pass or fail", GAP


def whole_result(r: dict) -> tuple[dict, bool]:
    """The complete result behind a summary (``--max_rows``), which leaves out blocks that hold
    a verdict, and whether this is it."""
    full = r.get("full_report")
    if not r.get("omitted") or not isinstance(full, dict):
        return r, True
    if "result" not in full:
        return r, "not_written" not in full
    try:
        whole = json.loads(Path(full["result"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return r, False
    return (whole, True) if isinstance(whole, dict) else (r, False)


#: The lists in which a tool names what the caller gave and it could not use, or a part or net
#: it could not read.
_NOT_USED = ("unmatched", "unmatched_rail_voltages", "datasheet_problems", "datasheet_skipped",
             "table_problems", "file_problems", "unknown_nets", "unknown_refs",
             "unknown_to_graph", "unknown_layers", "nets_unreadable", "intent_ignored",
             "spec_refs_not_on_board", "missing_sheet_files", "must_cover_uncovered")
#: What ``checked: false`` gives as its reason when the caller switched the check off.
_SWITCHED_OFF = re.compile(r"\w+=(False|None)\b|=True was not passed|not asked for")


def _off(block: dict) -> bool:
    """A check that is off, or had nothing to look at (``ok`` beside ``checked: false``)."""
    why = str(block.get("reason") or block.get("why") or "")
    return bool(block.get("skipped") or block.get("ok") is True or _SWITCHED_OFF.search(why))


def _no_answer(name: str, block: dict, *, crashed_only: bool) -> str | None:
    """Why one block of a result holds no answer, or None."""
    why = str(block.get("reason") or block.get("why") or block.get("error") or "did not run")
    if block.get("check_error"):
        return why
    if crashed_only:
        return None
    idle = name.endswith("_check") and block.get("ran") is False
    if (block.get("checked") is False or idle) and not _off(block):
        return why
    if block.get("checked") is True and block.get("agrees") is False:
        return "two ways of measuring it do not agree"
    if block.get("healthy") is False:
        return "the run is not usable"
    return None


def _unrun(value: Any, name: str = "", depth: int = 4, *, crashed_only: bool = False
           ) -> list[tuple[str, str]]:
    """Every check anywhere in a result that did not run, with the reason: ``checked: false``
    unless it was switched off, a defect of its own (``core.unrun_check``), an error in place of
    an answer, or two ways of measuring one thing that do not agree. How things were before,
    and the boards a router lost with, are not read."""
    if isinstance(value, list | tuple):
        return [x for v in value for x in _unrun(v, name, depth, crashed_only=crashed_only)]
    if not isinstance(value, dict):
        return []
    said = str(value.get("name") or name or "the check").replace("_", " ")
    why = _no_answer(name, value, crashed_only=crashed_only)
    if why is not None:
        return [(said, why)]
    if crashed_only:
        out = []
    else:
        out = [(k.replace("_", " "), _names(value[k])) for k in _NOT_USED
               if isinstance(value.get(k), list | tuple) and value[k]]
        out += [(k.replace("_", " "), v) for k, v in value.items()
                if isinstance(v, str) and v and (k.endswith("_error") or k == "drc_unrun")]
        out += [(k.replace("_", " "), v["error"]) for k, v in value.items()
                if isinstance(v, dict) and isinstance(v.get("error"), str) and v["error"]
                and not _earlier(k) and k != "check_error"]
        if value.get("fell_back") is True:
            out.append((said, "a simpler model was used than the one asked for"))
    if not depth:
        return out
    return out + [x for k, v in value.items()
                  if k != "check_error" and not _earlier(k)
                  for x in _unrun(v, k, depth - 1, crashed_only=crashed_only)]


def _erc_grew(r: dict) -> list[str]:
    """An edit that ran ERC before and after it, and has more errors now."""
    delta = r.get("erc_delta")
    if not isinstance(delta, dict):
        return []
    for old, new in (("errors_before", "errors_after"), ("before_count", "after_count")):
        if (delta.get(new) or 0) > (delta.get(old) or 0):
            return [f"ERC finds {delta[new]}, {delta.get(old) or 0} before the edit"]
    return []


def judge(name: str, result: Any) -> Verdict:
    """``(word, why, exit code)`` for what the tool ``name`` returned."""
    if not isinstance(result, dict):
        return "DONE", "", CLEAN
    result = {k: v for k, v in result.items() if k != ASSESSMENT}
    refused = _refused(result)
    if refused:
        return refused
    whole, complete = whole_result(result)
    rule = tool_rules.RULES.get(name, tool_rules.NOTHING)
    stopped = tool_rules.said(rule.stop, whole) or (
        _no_source(whole) if name in ("find_parts_all", "resolve_supply") else [])
    if stopped:
        return "FAILED", _why_stopped(whole) or "; ".join(stopped), REFUSED
    word, why, code = _judge(name, tool_rules.without_ignored(rule, whole))
    if code == REFUSED:
        return word, why, code
    wrong = tool_rules.said(rule.wrong, whole) + _erc_grew(whole)
    if word == "UNJUDGED" and (wrong or tool_rules.said(rule.good, whole)):
        word, why, code = "CLEAN", "", CLEAN
    if code == FINDINGS and not wrong and tool_rules.said(rule.void, whole):
        word, code, why = "INCOMPLETE", GAP, f"NOT ASSESSED: {why}"
    why = "; ".join(filter(None, (why, *tool_rules.said(rule.note, whole))))
    gaps = tool_rules.said(rule.open, whole)
    gaps += [f"{check} ({reason})" for check, reason in dict.fromkeys(
        _unrun(whole, crashed_only=name in _BLOCKS_READ)) if check not in why]
    # ``delete_tracks`` says it in a warning only, when kicad-cli is missing
    gaps += [w for w in _texts(whole.get("warnings")) if w.startswith("verify skipped")]
    if not complete:
        gaps.append(f"what --max_rows left out: {_names(result['omitted'])}")
    return _with(word, why, code, wrong, gaps)


def _with(word: str, why: str, code: int, wrong: list[str], gaps: list[str]) -> Verdict:
    """A verdict with what else was found wrong and what else was not assessed."""
    more = [f"and {len(gaps) - 8} more"] if len(gaps) > 8 else []
    left = "NOT ASSESSED: " + ", ".join(gaps[:8] + more) if gaps else ""
    why = "; ".join(filter(None, (*wrong, why, left)))
    if wrong:
        return "FINDINGS", why, FINDINGS
    return ("INCOMPLETE", why, GAP) if gaps and code == CLEAN else (word, why, code)


def _no_source(r: dict) -> list[str]:
    """A parts search in which no catalogue answered."""
    rows = r.get("sources")
    if not isinstance(rows, dict) or not rows:
        return []
    if any(not (isinstance(v, dict) and (v.get("error") or v.get("skipped")))
           for v in rows.values()):
        return []
    return ["no source answered: " + ", ".join(
        f"{k} ({v.get('error') or v.get('skipped')})" for k, v in rows.items())]


def _why_stopped(r: dict) -> str:
    said = r.get("why") or r.get("errors") or r.get("stderr")
    return "; ".join(map(str, said[:3])) if isinstance(said, list) else str(said or "")


def _judge(name: str, result: dict) -> Verdict:
    if name in _OWN:
        said = _OWN[name](result)
    elif _ROUTES.match(name):
        said = _routed(result)
    elif "drc_after" in result:
        said = _changed_board(result, parity_ran=name == "sync_board_to_schematic")
    else:
        said = _general(name, result)
        if not only_does(name):
            return said
    return said if name in _BLOCKS_READ else _with_beside(said, result)


_NOISE = {"$schema", ASSESSMENT, "command", "stdout", "stderr", "returncode", "elapsed_s",
          "coordinate_units",
          "date", "ignored_checks", "included_severities", "kicad_version", "uuid", "uuid_path",
          "sheet_path", "omitted", "truncated", "full_report", "duplicate_violations"}


def _shrink(value: Any, rows: int, text: int) -> Any:
    if isinstance(value, dict):
        kept = {k: _shrink(v, rows, text) for k, v in value.items() if k not in _NOISE}
        return {k: v for k, v in kept.items() if v is not None and v not in ([], {}, "")}
    if isinstance(value, list | tuple):
        cut = [_shrink(v, rows, text) for v in value[:rows]]
        return [*cut, f"... {len(value) - rows} more"] if len(value) > rows else cut
    if isinstance(value, float):
        return float(f"{value:.6g}")
    if isinstance(value, str) and len(value) > text:
        return value[:text] + "..."
    return value


def _open_rows(r: dict) -> dict:
    """``design_review`` with the rows that need the reader: a passed one is named in
    ``passed``, and what each other one waits for is in its row."""
    rows = {k: v for k, v in (r.get("checks") or {}).items() if v.get("status") != "pass"}
    return {**{k: v for k, v in r.items() if k not in ("not_assessed", "partly_assessed")},
            "checks": rows}


def short(name: str, result: Any, size: Callable[[Any], int], limit: int = 4000) -> Any:
    """The result without noise, its lists cut until it fits ``limit`` characters. What
    was cut is named where it was."""
    if name == "design_review" and isinstance(result, dict):
        result = _open_rows(result)
    out = result
    for rows, text in ((40, 600), (12, 400), (5, 300), (3, 200), (1, 120)):
        out = _shrink(result, rows, text)
        if size(out) <= limit:
            break
    return out
