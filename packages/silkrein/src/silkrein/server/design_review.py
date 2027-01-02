"""``design_review`` (#468): one sign-off table over every check that applies.

``verify`` answers "do ERC and DRC pass". Before a board goes out there are a
dozen more checks — fab-profile floors, test access, orientation marks, return
paths, impedance, derating, thermal, PDN, SPICE, and whether the fab package
holds what the board needs — each its own tool. This module runs the ones the
project's files (and the optional inputs) let it run, and names the rest.

Each row is ``{status, findings?, reason?, worst?, tool}``:

* ``pass`` — the check ran and found nothing;
* ``findings`` — it ran and found ``findings`` things; ``worst`` has up to 3;
* ``not_assessed`` — it could not run here; ``reason`` says what it needs.
  **Never a pass**: a row that did not run is listed, not left out;
* ``partly_assessed`` — it found nothing, but some of what it looks at could not
  be judged; ``reason`` counts that, and ``unassessed_reasons`` (or
  ``not_assessed``, for sub-checks) lists it. ERC and DRC are this when the project
  set a check to ignore, lowered one from error to warning, or has a custom rule that does
  either (``core.ignored_checks`` has the three lists); DRC is it too when the board was
  compared with no schematic (``parity`` is then null, never 0). Never a pass either.
  ``core.parity_grade`` says which differences from the schematic are findings: a net that
  is only named otherwise is counted (``parity_renamed``) and is none. ``dru_warnings`` of
  DRC names a custom rule that matches nothing on the board; it changes no status;
* ``waived`` — one of the two above, and a named person accepted that; for ERC and DRC,
  accepted each weakened check by its name, on record until it is weakened another way
  (``design_review_table``); the top-level ``waived`` says who and why;
* ``failed`` — it raised; ``error`` says what. One check never hides another.

The table stays small (#165): counts and the worst rows, never a full report.
``tool`` names the tool with the full result. The verdict of each row is the
called check's own — nothing here re-grades it — and ``verdict`` is ``findings``
when any row has one, ``incomplete`` when none does but a row did not run or ran
only in part, ``pass_with_waivers`` when every row ran clean or is waived and at
least one row (``waived`` says who and why) or one item inside a row
(``waived_items``: which, why, and where that was written) is waived, and ``pass``
only when every row ran clean with nothing waived.

The rows here read the project's files. Those that need a number from the designer
(dissipation, load currents, a testbench, a skew budget) or the spec are in
``design_review_rows``.
"""
from __future__ import annotations

from collections.abc import Callable

from silkrein.core.check_waivers import WaiverRefusedError
from silkrein.core.kicad_files import nothing_placed
from silkrein.core.parity_grade import Parity, grade, not_compared, said
from silkrein.core.report_folder import report_path
from silkrein.core.run_report import require_report
from silkrein.server import design_review_rows as rows_
from silkrein.server import verify_summary as vs
from silkrein.server.design_review_ampacity import ampacity
from silkrein.server.design_review_table import (
    FAILED,
    FINDINGS,
    ITEMS,
    NOT_ASSESSED,
    NOT_WAIVABLE,
    PARTLY,
    PASS,
    WAIVED,
    WORST_ROWS,
    Review,
    check_waivers,
    not_checked,
    overall,
    refusal,
    waive,
    with_gaps,
    with_ignored,
)
from silkrein.server.design_review_table import na as _na
from silkrein.server.design_review_table import row as _row
from silkrein.server.design_review_table import short as _short

__all__ = ["CHECKS", "WORST_ROWS", "Review", "refusal", "run"]


def _by_type(violations: list[dict], text=lambda v: v.get("description")) -> list[dict]:
    """One row per violation type, most frequent first, with one example."""
    seen: dict[str, dict] = {}
    for v in violations:
        row = seen.setdefault(str(v.get("type")), {"type": v.get("type"), "count": 0,
                                                   "example": _short(text(v))})
        row["count"] += 1
    return sorted(seen.values(), key=lambda r: -r["count"])


def _no_pcb(r: Review) -> dict | None:
    return None if r.pcb else _na("no PCB found")


#: the ``error`` of a tool that found nothing to judge; its row did not run
_NOTHING = "nothing_checked"


def _need_routed(r: Review) -> dict | None:
    if not r.pcb:
        return _na("no PCB found")
    return None if r.routed() else _na("the board has no routed track")


# --- ERC / DRC and verify's own summaries ------------------------------------------

def _full_report(res) -> dict:
    """Where the kicad-cli JSON with every row is, as ``verify`` names it."""
    files = getattr(res, "artifacts", None)
    return {"full_report": str(files[0])} if files else {}


def _rules_warnings(res) -> dict:
    """What ``verify`` says of the custom rules in ``drc.design_rules.dru_warnings`` (#1316): a
    rule for a net or class the board does not have, or a file KiCad may not have loaded."""
    said = (getattr(res, "design_rules", None) or {}).get("dru_warnings")
    return {"dru_warnings": said} if said else {}


def _erc(r: Review) -> dict:
    from silkrein.core.drc import UnreadableProjectError
    from silkrein.core.erc_severity import erc_completeness
    if not r.sch:
        return _na("no schematic found")
    try:
        res = r.cli.erc(r.sch, report_path=report_path(r.sch, "erc"))
        report = require_report(res, "ERC")   # raises: the row is ``failed``
    except UnreadableProjectError as exc:     # #1061
        return _na(_short(str(exc)))
    comp = erc_completeness(report, r.sch)
    errors = [v for s in report.get("sheets") or () for v in s.get("violations") or ()
              if v.get("severity") == "error"]
    merges = [m for m in comp["net_merge_items"] if m.get("kicad_severity") != "error"]
    return with_ignored(_row(comp["errors"], _by_type(errors + merges),
                             net_merges=comp["net_merges"], **_full_report(res)), report, r.sch,
                        check_waivers(r.waivers, "erc"))


def _drc(r: Review) -> dict:
    from silkrein.core.drc import DetachedBoardError, UnreadableProjectError
    from silkrein.core.schematic import parity_schematic
    if not r.pcb:
        return _na("no PCB found")
    report = report_path(r.pcb, "drc")      # first: a sheet of its own name hides its origin
    try:
        # a routed board has no sheet of its own name, the only one kicad-cli reads (#194)
        with parity_schematic(r.pcb) as cannot:
            res = r.cli.drc(r.pcb, report_path=report, rules_from=r.pcb)
    except UnreadableProjectError as exc:
        return _na(_short(str(exc)))
    except DetachedBoardError:
        return _na("no .kicad_pro beside the board, so no rules to grade it by "
                   "(ensure_project_file writes one)")
    rep = require_report(res)
    errors = [v for v in rep.get("violations") or () if v.get("severity") == "error"]
    unconnected = len(rep.get("unconnected_items") or ())
    parity = grade(rep, r.pcb, r.sch, gap=not_compared(res, r.sch, cannot, r.pcb))
    rows = sorted(_by_type(errors) + _by_type(parity.findings, said), key=lambda v: -v["count"])
    if unconnected:
        rows.insert(0, {"type": "unconnected_items", "count": unconnected})
    if not (errors or unconnected) and nothing_placed(r.pcb):   # every part is missing
        return _na("the board has no footprint, track, via or zone")
    out = with_ignored(_row(len(errors) + len(parity.findings) + unconnected, rows,
                            errors=len(errors), unconnected=unconnected,
                            **parity.fields(), **_rules_warnings(res),
                            **_full_report(res)), rep, r.pcb,
                       check_waivers(r.waivers, "drc"))
    return _with_parity(out, parity)


def _with_parity(out: dict, parity: Parity) -> dict:
    """The DRC row ``out`` with what the schematic says. A board that was not compared with
    one, or only in part, is never a pass."""
    wrong = ("the board does not match its schematic: sync_board_to_schematic lists and can "
             "correct most differences" if parity.findings else None)
    why = "; ".join(filter(None, (out.get("reason"), wrong, parity.open)))
    held = PARTLY if parity.open and out["status"] in (PASS, WAIVED) else out["status"]
    return {**out, "status": held, **({"reason": why} if why else {})}


def _bring_up(r: Review) -> dict:
    if not r.sch:
        return _na("no schematic found")
    got = vs.bring_up(r.sch, r.describe, rail_voltages=r.rail_voltages)
    if got["status"] == vs.NOT_ASSESSED and "reason" not in got:
        # every one of its checks had nothing to look at; say which, and why
        why = {k: c.get("reason") for k, c in got["checks"].items()}
        return {**_na("none of its checks recognised anything to check"), "checks": why}
    if got["status"] in (vs.NOT_ASSESSED, vs.FAILED):
        return {"status": got["status"], **{k: got[k] for k in ("reason", "error")
                                             if k in got}}
    checks = got["checks"]
    n = sum(c.get("findings", 0) for c in checks.values())
    worst = [{"check": k, "findings": c["findings"]} for k, c in checks.items()
             if c.get("findings")]
    out = _row(n, worst, assessed=got["assessed"])
    if got["not_assessed"]:
        out["not_assessed"] = got["not_assessed"]
    if not n:
        out.update(_partly(checks, got.get("failed", [])))
    return out


def _partly(checks: dict[str, dict], failed: list[str]) -> dict:
    """The ``partly_assessed`` fields of a bring-up row that found nothing but
    whose sub-checks did not all run in full; ``{}`` when every one did."""
    short = [k for k, c in checks.items() if c["status"] != vs.NO_FINDINGS]
    if not short:
        return {}
    out = {"status": PARTLY, "fully_assessed": len(checks) - len(short),
           "of": len(checks),
           "reason": f"{len(short)} of {len(checks)} not fully assessed: "
                     + ", ".join(short)}
    if failed:
        out["failed"] = failed
    return out


def _legibility(r: Review) -> dict:
    if not r.sch:
        return _na("no schematic found")
    got = vs.legibility(r.sch)
    if got["status"] in (vs.NOT_ASSESSED, vs.FAILED):
        return {"status": got["status"], **{k: got[k] for k in ("reason", "error")
                                             if k in got}}
    out = _row(got["lethal"] + got["hard"], got.get("worst"),
               lethal=got["lethal"], hard=got["hard"],
               **{k: got[k] for k in ("plain_crossings",) if k in got})
    return with_gaps(out, (got.get("not_scored") or {}).items(),
                     done=got["sheets_scored"], noun="sheets",
                     nothing="no sheet could be scored")


# --- board checks ------------------------------------------------------------------

def _fab_profile(r: Review) -> dict:
    from silkrein.server.tools.fab import validate_against_fab
    if not r.fab_profile:
        return _na("no fab profile given (fab_profile)")
    if not r.pcb:
        return _na("no PCB found")
    got = validate_against_fab(routed_pcb=str(r.pcb), fab_profile=r.fab_profile)
    if got.get("error") == _NOTHING:
        return _na(got["reason"])
    if got.get("error"):
        return {"status": FAILED, "error": _short(got.get("reason") or got["error"])}
    rows = [{"rule": v.get("rule"), "message": _short(v.get("message"))}
            for v in got["violations"]]
    return _row(len(got["violations"]), rows, warnings=len(got.get("warnings") or ()),
                profile=got.get("profile"))


def _dft(r: Review) -> dict:
    from silkrein.server.tools.fab import dft_coverage
    if (miss := _no_pcb(r)) is not None:
        return miss
    got = dft_coverage(str(r.pcb), fab_profile=r.fab_profile)
    if got.get("error") == _NOTHING:
        return _na("the board has no net to give a test point")
    if got.get("error"):
        return {"status": FAILED, "error": _short(got.get("reason") or got["error"])}
    dark = got.get("must_cover_uncovered") or []
    errs = [v for v in got.get("violations") or () if v.get("severity") == "error"]
    rows = ([{"net": n if isinstance(n, str) else n.get("net"), "rule": "must_cover_dark"}
             for n in dark]
            + [{"rule": v.get("rule"), "net": v.get("net"), "ref": v.get("ref")}
               for v in errs])
    c = got.get("counts") or {}
    out = _row(len(dark) + len(errs), rows, test_method=got.get("test_method"),
               nets=c.get("nets"), covered=c.get("covered"))
    return with_gaps(out, (), done=c.get("nets") or 0, noun="nets",
                     nothing="the board has no net to give a test point")


def _marks(r: Review) -> dict:
    from silkrein.layout.authoring.pcb.orientation_audit import audit_orientation_marks
    if (miss := _no_pcb(r)) is not None:
        return miss
    got = audit_orientation_marks(r.pcb).to_dict()
    if not got["checked_count"]:
        return _na("no polarized or keyed part recognised")
    rows = [{"ref": f.get("ref"), "status": f.get("status")} for f in got["findings"]]
    gaps = {**got["mark_position_unclear"], **got["mark_position_not_judged"]}
    out = _row(got["finding_count"], rows, checked=got["checked_count"],
               by_status=got.get("by_status"))
    if rows:
        return {**out, "unassessed": len(gaps)}     # the tool lists them with the reasons
    return with_gaps(out, gaps.items(), done=got["checked_count"] - len(gaps), noun="marks")


def _crossings(r: Review) -> dict:
    from silkrein.analysis.analysis.pdn_reference_plane import (
        find_reference_plane_crossings,
    )
    if (miss := _need_routed(r)) is not None:
        return miss
    got = find_reference_plane_crossings(r.pcb)
    if not got.get("ok", True):
        return {"status": FAILED, "error": _short(got.get("error") or got.get("reason"))}
    if got["no_crossings"] is None:          # none found, but not all scanned (#636)
        out = _na(_short("; ".join(got["warnings"])))
        if got["checked_nets"]:
            out.update(status=PARTLY, checked_nets=got["checked_nets"])
        return out
    rows = [{k: x.get(k) for k in ("net", "layer", "kind", "offender_net", "at", "severity")}
            for x in got["crossings"]]
    return _row(len(rows), rows, checked_nets=got.get("checked_nets"))


def _off_target(net: dict, part: dict) -> dict:
    """A failed net's row, with the section that fails when it is not the main one."""
    row = {"net": net["net"], "z0_ohm": part.get("z0_ohm"),
           "target_ohm": net.get("target_ohm"), "deviation_pct": part.get("deviation_pct")}
    if part is not net:
        row.update({k: part[k] for k in ("layer", "width_mm", "length_mm", "start", "end")})
    return row


def _impedance(r: Review) -> dict:
    from silkrein.analysis.analysis.impedance import analyze_impedance
    from silkrein.analysis.analysis.line_sections import furthest_off
    from silkrein.core.analysis.board_stackup import safe_resolve_board_stackup
    from silkrein.core.analysis.net_lookup import resolve_net
    if (miss := _need_routed(r)) is not None:
        return miss
    if safe_resolve_board_stackup(r.pcb).assumed:
        return _na("no stackup declared in the board")
    if not r.impedance_targets:
        return _na("no impedance targets given (impedance_targets)")
    got = analyze_impedance(r.pcb, targets=r.impedance_targets)
    graded = {n["net"]: n for n in got.get("nets") or ()}
    found = {t: resolve_net(t, graded) for t in r.impedance_targets}
    # A target the tool matched to no graded net has no row of its own: a net of
    # a similar name was graded at the default target, not this one (#636).
    unused = {n["net"] for n in got["not_checked"]}      # a second key for one net
    # ... and one with no plane under it was read, not graded (#861).
    lost = [t for t, net in found.items() if net is None or t in unused
            or graded[net]["within_tolerance"] is None]
    why = "; ".join(n["why"] for n in got["not_checked"] if resolve_net(n["net"], lost))
    mine = [graded[net] for net in dict.fromkeys(found.values())
            if net is not None and graded[net]["within_tolerance"] is not None]
    if not mine:
        return _na(_short(f"none of the targeted nets was graded: {why}"))
    bad = [n for n in mine if n.get("within_tolerance") is False]
    rows = [_off_target(n, furthest_off(n)) for n in
            sorted(bad, key=lambda n: -abs(furthest_off(n).get("deviation_pct") or 0))]
    out = _row(len(bad), rows, nets=len(mine))
    if lost:
        out["not_assessed"] = lost
        if not bad:
            out.update(status=PARTLY, reason=_short(
                f"{len(lost)} of {len(found)} targets not graded: {why}"))
    return out


# --- the fab package ------------------------------------------------------------------

def _fab_package(r: Review) -> dict:
    from silkrein.fab.fab_completeness import check_fab_package
    if not r.fab_dir:
        return _na("no fab package given (fab_dir)")
    if (miss := _no_pcb(r)) is not None:
        return miss
    got = check_fab_package(r.pcb, r.fab_dir, r.sch)
    if got["errors"]:
        return {"status": FAILED, "error": _short("; ".join(got["errors"]))}
    # what was found goes before what could not be checked
    bad = sorted((c for c in got["checks"] if not c["ok"]),
                 key=lambda c: c.get("checked") is False)
    rows = []
    for c in bad:
        row = {"check": c["name"]}
        if c["name"] == "layers":
            row["missing"] = [{"layer": m["layer"], "declared": m["declared"]}
                              for m in c["missing"]][:6]
        elif c["name"] == "pnp_vs_bom":
            row.update({k: v for k, v in c.items()
                        if k in ("reason", "placed_dnp", "placed_not_in_bom",
                                 "in_bom_not_placed") or k.endswith("_count")})
        elif c["name"] in ("placement_complete", "bom_vs_schematic"):
            row.update({k: c[k] for k in ("reason", "findings_count") if k in c})
            row["parts"] = [" ".join(filter(None, (f.get("file"), f"{f['ref']}: {f['problem']}")))
                            for f in c.get("findings", ())]
        elif c["name"] == "manifest_sha256":
            row["files"] = [*c["detail"].get("mismatched", ()), *c["detail"].get("missing", ())][:6]
        elif c["name"] == "layer_content":
            row.update(_layer_rows(c["detail"]))
        elif c["name"].startswith("pnp_"):
            row.update({k: c[k] for k in ("reason", "problem", "mismatched_count") if k in c})
            row["refs"] = [m if isinstance(m, str) else m["ref"] for m in c.get("mismatched", ())]
        elif c["name"] == "features_on_board":
            row.update({"reason": c["reason"]} if "reason" in c else {
                "refs": [f["ref"] for f in c["off_board"]][:6], "count": len(c["off_board"])})
        rows.append(row)
    out = _row(len(bad), rows, checks=len(got["checks"]), not_compared=got["not_compared"])
    left = next((c["detail"].get("not_compared") for c in got["checks"]
                 if c["name"] == "layer_content"), None)
    if left and not bad:
        out.update(status=PARTLY, reason=_short(
            "; ".join(f"{g['what']} not compared: {g['why']}" for g in left)))
    return out


def _layer_rows(detail: dict) -> dict:
    """``layer_content`` in a few words: each layer that is not the board's, or why
    nobody could tell."""
    out = {"layers": [f"{d['layer']}: {d['problem']}" for d in detail.get("differs", ())]}
    if detail.get("checked") is False:
        out["reason"] = detail.get("reason") or "; ".join(
            f"{g['what']}: {g['why']}" for g in detail.get("not_compared", ()))
    if detail.get("board_changed_since_export"):
        out["board_changed_since_export"] = True
    return out


#: row -> (the tool with the full result, the check)
CHECKS: dict[str, tuple[str, Callable[[Review], dict]]] = {
    "erc": ("verify", _erc),
    "drc": ("verify", _drc),
    "bring_up": ("verify", _bring_up),
    "legibility": ("score_schematic", _legibility),
    "fab_profile": ("validate_against_fab", _fab_profile),
    "test_access": ("dft_coverage", _dft),
    "orientation_marks": ("audit_assembly_marks", _marks),
    "solder_openings": ("validate_against_fab", rows_.solder_openings),
    "reference_plane_crossings": ("analyze_reference_plane_crossings_tool", _crossings),
    "length_match": ("analyze_length_match_tool", rows_.length_match),
    "impedance": ("analyze_impedance_tool", _impedance),
    "derating": ("check_derating_tool", rows_.derating),
    "thermal": ("analyze_thermal_tool", rows_.thermal),
    "pdn_drop": ("analyze_all_power_rails_tool", rows_.pdn_drop),
    "ampacity": ("check_ampacity_tool", ampacity),
    "spice": ("spice_simulate", rows_.spice),
    "pin_voltage": ("check_pin_voltage_tolerance_tool", rows_.pin_voltage),
    "connector_protection": ("check_connector_protection", rows_.connector_protection),
    "isolation_topology": ("check_isolation_topology_tool", rows_.isolation_topology),
    "isolation_spacing": ("safety_spacing_report", rows_.isolation_spacing),
    "netlist_partition": ("build_project", rows_.netlist_partition),
    "fab_package": ("export_fab_package", _fab_package),
}


def run(review: Review) -> dict:
    """The sign-off table for ``review``."""
    if why := refusal(CHECKS, review.inputs, review.waivers, review.rail_voltages):
        return {"ok": False, "reason": why}
    checks: dict[str, dict] = {}
    unused: dict[str, str] = {}
    for name, (tool, check) in CHECKS.items():
        given = check_waivers(review.waivers, name)
        try:
            got = check(review)
        except WaiverRefusedError as exc:
            return {"ok": False, "reason": str(exc)}
        except Exception as exc:  # one check must not hide the others
            got = {"status": FAILED, "error": vs._error(exc)}
        if why := not_checked(name, got, given):
            return {"ok": False, "reason": why}
        got, not_used = waive(got, None if name in NOT_WAIVABLE
                              else (review.waivers or {}).get(name))
        if not_used:
            unused[name] = not_used
        checks[name] = {**got, **vs._tool(tool)}
    items = {n: c.pop(ITEMS) for n, c in checks.items() if ITEMS in c}
    by = {s: [n for n, c in checks.items() if c["status"] == s]
          for s in (FINDINGS, PASS, PARTLY, NOT_ASSESSED, FAILED, WAIVED)}
    out = {"ok": True, "verdict": overall((c["status"] for c in checks.values()),
                                          items_waived=bool(items)),
           "with_findings": by[FINDINGS], "passed": by[PASS],
           "not_assessed": {n: checks[n].get("reason") for n in by[NOT_ASSESSED]}}
    if by[PARTLY]:
        out["partly_assessed"] = {n: checks[n].get("reason") for n in by[PARTLY]}
    if by[FAILED]:
        out["failed"] = by[FAILED]
    if by[WAIVED]:
        out["waived"] = {n: checks[n].pop("waiver") for n in by[WAIVED]}
    if items:
        out[ITEMS] = items
    if unused:
        out["unused_waivers"] = unused
    return {**out, **review.voltage_report(), "checks": checks}
