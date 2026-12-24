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
* ``partly_assessed`` — it found nothing, but some of its sub-checks could not
  run; ``assessed`` / ``not_assessed`` name them and ``reason`` counts them.
  Never a pass either;
* ``failed`` — it raised; ``error`` says what. One check never hides another.

The table stays small (#165): counts and the worst rows, never a full report.
``tool`` names the tool with the full result. The verdict of each row is the
called check's own — nothing here re-grades it — and ``verdict`` is ``findings``
when any row has one, ``incomplete`` when none does but a row did not run or ran
only in part, and ``pass`` only when every row ran clean.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.run_report import require_report
from silkrein.server import verify_summary as vs

PASS, FINDINGS, NOT_ASSESSED, FAILED = "pass", "findings", "not_assessed", "failed"
PARTLY = vs.PARTLY
WORST_ROWS = vs.WORST_ROWS
_TEXT = 160


@dataclass
class Review:
    """What the checks read: the resolved files and the caller's inputs."""

    sch: Path | None
    pcb: Path | None
    fab_profile: str | None = None
    fab_dir: Path | None = None
    spec: dict | None = None
    impedance_targets: dict | None = None
    cli: object = None
    describe: Callable[[Path], dict] | None = None
    _routed: bool | None = field(default=None, repr=False)

    def routed(self) -> bool:
        if self._routed is None:
            text = self.pcb.read_text(errors="replace") if self.pcb else ""
            self._routed = "(segment" in text or "\n\t(arc" in text
        return self._routed


def _na(reason: str) -> dict:
    return {"status": NOT_ASSESSED, "reason": reason}


def _row(findings: int, worst: list[dict] | None = None, **extra) -> dict:
    out = {"status": FINDINGS if findings else PASS, "findings": findings, **extra}
    if findings and worst:
        out["worst"] = worst[:WORST_ROWS]
    return out


def _short(text) -> str:
    return str(text or "")[:_TEXT]


def _by_type(violations: list[dict]) -> list[dict]:
    """One row per violation type, most frequent first, with one example."""
    seen: dict[str, dict] = {}
    for v in violations:
        row = seen.setdefault(str(v.get("type")), {"type": v.get("type"), "count": 0,
                                                   "example": _short(v.get("description"))})
        row["count"] += 1
    return sorted(seen.values(), key=lambda r: -r["count"])


def _no_pcb(r: Review) -> dict | None:
    return None if r.pcb else _na("no PCB found")


def _need_routed(r: Review) -> dict | None:
    if not r.pcb:
        return _na("no PCB found")
    return None if r.routed() else _na("the board has no routed track")


# --- ERC / DRC and verify's own summaries ------------------------------------------

def _erc(r: Review) -> dict:
    from silkrein.core.erc_severity import erc_completeness
    if not r.sch:
        return _na("no schematic found")
    report = require_report(r.cli.erc(r.sch), "ERC")   # raises: the row is ``failed``
    comp = erc_completeness(report)
    errors = [v for s in report.get("sheets") or () for v in s.get("violations") or ()
              if v.get("severity") == "error"]
    merges = [m for m in comp["net_merge_items"] if m.get("kicad_severity") != "error"]
    return _row(comp["errors"], _by_type(errors + merges), net_merges=comp["net_merges"])


def _drc(r: Review) -> dict:
    from silkrein.core.drc import DetachedBoardError
    if not r.pcb:
        return _na("no PCB found")
    try:
        res = r.cli.drc(r.pcb, rules_from=r.pcb)
    except DetachedBoardError:
        return _na("no .kicad_pro beside the board, so no rules to grade it by "
                   "(ensure_project_file writes one)")
    rep = require_report(res)
    errors = [v for v in rep.get("violations") or () if v.get("severity") == "error"]
    unconnected = len(rep.get("unconnected_items") or ())
    # --schematic-parity errors: the board is not its schematic
    parity = [v for v in rep.get("schematic_parity") or () if v.get("severity") == "error"]
    rows = _by_type(errors + parity)
    if unconnected:
        rows.insert(0, {"type": "unconnected_items", "count": unconnected})
    return _row(len(errors) + len(parity) + unconnected, rows, errors=len(errors),
                unconnected=unconnected, parity=len(parity))


def _bring_up(r: Review) -> dict:
    if not r.sch:
        return _na("no schematic found")
    got = vs.bring_up(r.sch, r.describe)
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
           "reason": f"{len(short)} of {len(checks)} sub-checks not fully assessed: "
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
               lethal=got["lethal"], hard=got["hard"])
    if got.get("not_scored"):
        out["not_scored"] = len(got["not_scored"])
    return out


# --- board checks ------------------------------------------------------------------

def _fab_profile(r: Review) -> dict:
    from silkrein.server.tools.fab import validate_against_fab
    if not r.fab_profile:
        return _na("no fab profile given (fab_profile; list_fab_profiles names them)")
    if not r.pcb:
        return _na("no PCB found")
    got = validate_against_fab(routed_pcb=str(r.pcb), fab_profile=r.fab_profile)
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
    if got.get("error"):
        return {"status": FAILED, "error": _short(got.get("reason") or got["error"])}
    dark = got.get("must_cover_uncovered") or []
    errs = [v for v in got.get("violations") or () if v.get("severity") == "error"]
    rows = ([{"net": n if isinstance(n, str) else n.get("net"), "rule": "must_cover_dark"}
             for n in dark]
            + [{"rule": v.get("rule"), "net": v.get("net"), "ref": v.get("ref")}
               for v in errs])
    c = got.get("counts") or {}
    return _row(len(dark) + len(errs), rows, test_method=got.get("test_method"),
                nets=c.get("nets"), covered=c.get("covered"))


def _marks(r: Review) -> dict:
    from silkrein.layout.authoring.pcb.orientation_audit import audit_orientation_marks
    if (miss := _no_pcb(r)) is not None:
        return miss
    got = audit_orientation_marks(r.pcb).to_dict()
    if not got["checked_count"]:
        return _na("no polarized or keyed part recognised")
    rows = [{"ref": f.get("ref"), "status": f.get("status")} for f in got["findings"]]
    return _row(got["finding_count"], rows, checked=got["checked_count"],
                by_status=got.get("by_status"))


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
    rows = [{k: x.get(k) for k in ("net", "layer", "offender_net", "severity")}
            for x in got["crossings"]]
    return _row(len(rows), rows, checked_nets=got.get("checked_nets"))


def _length_match(r: Review) -> dict:
    from silkrein.core.analysis.length_match import analyze_length_match
    if (miss := _need_routed(r)) is not None:
        return miss
    got = analyze_length_match(r.pcb, None)
    groups = got.get("groups") or []
    if not groups:
        unmeasured = [n["why"] for n in got["not_checked"] if n.get("group")]
        return _na(_short("; ".join(unmeasured)) if unmeasured
                   else "no differential pair recognised by name")
    worst = got.get("worst") or {}
    return {**_na(f"{len(groups)} pair(s) found but no skew budget to judge them by; "
                  "call the tool with tolerance_ps"),
            "pairs": len(groups), "worst_skew_ps": worst.get("skew_ps")}


def _impedance(r: Review) -> dict:
    from silkrein.analysis.analysis.impedance import analyze_impedance
    from silkrein.core.analysis.board_stackup import safe_resolve_board_stackup
    from silkrein.core.analysis.net_lookup import resolve_net
    if (miss := _need_routed(r)) is not None:
        return miss
    if safe_resolve_board_stackup(r.pcb).assumed:
        return _na("no stackup declared in the board")
    if not r.impedance_targets:
        return _na("no impedance targets given (impedance_targets: net -> ohm)")
    got = analyze_impedance(r.pcb, targets=r.impedance_targets)
    graded = {n["net"]: n for n in got.get("nets") or ()}
    found = {t: resolve_net(t, graded) for t in r.impedance_targets}
    # A target the tool matched to no graded net has no row of its own: a net of
    # a similar name was graded at the default target, not this one (#636).
    unused = {n["net"] for n in got["not_checked"]}      # a second key for one net
    lost = [t for t, net in found.items() if net is None or t in unused]
    why = "; ".join(n["why"] for n in got["not_checked"] if resolve_net(n["net"], lost))
    mine = [graded[net] for net in dict.fromkeys(found.values()) if net is not None]
    if not mine:
        return _na(_short(f"none of the targeted nets was graded: {why}"))
    bad = [n for n in mine if n.get("within_tolerance") is False]
    rows = [{k: n.get(k) for k in ("net", "z0_ohm", "target_ohm", "deviation_pct")}
            for n in sorted(bad, key=lambda n: -abs(n.get("deviation_pct") or 0))]
    out = _row(len(bad), rows, nets=len(mine))
    if lost:
        out["not_assessed"] = lost
        if not bad:
            out.update(status=PARTLY, reason=_short(
                f"{len(lost)} of {len(found)} targets not graded: {why}"))
    return out


# --- spec / model checks --------------------------------------------------------------

def _derating(r: Review) -> dict:
    from silkrein.server.tools.analysis import check_derating_tool
    if not r.spec:
        return _na("needs the circuit spec with part ratings (spec)")
    got = check_derating_tool(r.spec)
    if got.get("ok") is False:
        return {"status": FAILED, "error": _short(got.get("error"))}
    if not got.get("assessed"):
        return _na(f"no part declares a usable rating ({got.get('unassessed_count', 0)} "
                   "unassessed)")
    rows = [{k: f.get(k) for k in ("ref", "check", "margin", "severity")}
            for f in got.get("findings") or () if f.get("severity") == "error"]
    return _row(got.get("error_count", 0), rows, assessed=got["assessed"],
                unassessed=got.get("unassessed_count", 0),
                warnings=got.get("warning_count", 0))


def _needs(reason: str) -> Callable[[Review], dict]:
    return lambda _r: _na(reason)


# --- the fab package ------------------------------------------------------------------

def _fab_package(r: Review) -> dict:
    from silkrein.fab.fab_completeness import check_fab_package
    if not r.fab_dir:
        return _na("no fab package given (fab_dir; export_fab_package writes one)")
    if (miss := _no_pcb(r)) is not None:
        return miss
    got = check_fab_package(r.pcb, r.fab_dir)
    if got["errors"]:
        return {"status": FAILED, "error": _short("; ".join(got["errors"]))}
    bad = [c for c in got["checks"] if not c["ok"]]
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
        elif c["name"].startswith("pnp_"):
            row.update({k: c[k] for k in ("reason", "problem", "mismatched_count") if k in c})
            row["refs"] = [m if isinstance(m, str) else m["ref"] for m in c.get("mismatched", ())]
        rows.append(row)
    return _row(len(bad), rows, checks=len(got["checks"]))


#: row -> (the tool with the full result, the check)
CHECKS: dict[str, tuple[str, Callable[[Review], dict]]] = {
    "erc": ("verify", _erc),
    "drc": ("verify", _drc),
    "bring_up": ("verify", _bring_up),
    "legibility": ("score_schematic", _legibility),
    "fab_profile": ("validate_against_fab", _fab_profile),
    "test_access": ("dft_coverage", _dft),
    "orientation_marks": ("audit_assembly_marks", _marks),
    "reference_plane_crossings": ("analyze_reference_plane_crossings_tool", _crossings),
    "length_match": ("analyze_length_match_tool", _length_match),
    "impedance": ("analyze_impedance_tool", _impedance),
    "derating": ("check_derating_tool", _derating),
    "thermal": ("analyze_thermal_tool",
                _needs("needs each hot part's dissipation in watts")),
    "pdn_drop": ("analyze_all_power_rails_tool",
                 _needs("needs each rail's load current")),
    "spice": ("spice_simulate", _needs("needs a SPICE testbench and models for the parts")),
    "fab_package": ("export_fab_package", _fab_package),
}


def run(review: Review) -> dict:
    """The sign-off table for ``review``."""
    checks: dict[str, dict] = {}
    for name, (tool, check) in CHECKS.items():
        try:
            got = check(review)
        except Exception as exc:  # one check must not hide the others
            got = {"status": FAILED, "error": vs._error(exc)}
        checks[name] = {**got, **vs._tool(tool)}
    by = {s: [n for n, c in checks.items() if c["status"] == s]
          for s in (FINDINGS, PASS, PARTLY, NOT_ASSESSED, FAILED)}
    verdict = (FINDINGS if by[FINDINGS]
               else "incomplete" if by[NOT_ASSESSED] or by[FAILED] or by[PARTLY]
               else PASS)
    out = {"ok": True, "verdict": verdict, "with_findings": by[FINDINGS],
           "passed": by[PASS],
           "not_assessed": {n: checks[n].get("reason") for n in by[NOT_ASSESSED]}}
    if by[PARTLY]:
        out["partly_assessed"] = {n: checks[n].get("reason") for n in by[PARTLY]}
    if by[FAILED]:
        out["failed"] = by[FAILED]
    return {**out, "checks": checks}
