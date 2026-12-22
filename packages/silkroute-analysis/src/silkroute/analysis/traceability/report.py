"""Coverage of a requirements trace, both ways, with the evidence re-hashed (SR-2591).

:func:`evaluate` reads a trace and the files it points at and answers:

* which requirements have no verification (``uncovered``) — with a SUGGESTED
  check per requirement where the kind table has one;
* which checks are tied to no requirement (``orphan_checks``);
* which evidence failed (``failed``), decided nothing (``inconclusive``), or
  is stale (``stale``): an artifact whose SHA-256 on disk no longer matches,
  an artifact that is gone, a file listed in a recorded fab ``manifest.json``
  that changed, a requirement revised after the check was recorded, or
  (SR-2644) a design file recorded with the check that changed since
  (``design_changed``, :mod:`.design_inputs`).

It never changes the trace and never runs a tool.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from silkroute.analysis.traceability import model
from silkroute.analysis.traceability.design_inputs import design_problems
from silkroute.analysis.traceability.suggest import suggest_checks
from silkroute.analysis.traceability.verdicts import judged_outcome, read_instead

# Worst first. A requirement takes the worst status among its current checks.
_ORDER = ("failed", "stale", "inconclusive", "unverified", "verified")


def artifact_problems(check: dict, trace_dir: Path) -> list[dict]:
    """Every way this check's files differ from what was recorded."""
    problems: list[dict] = []
    for art in check["evidence"]["artifacts"]:
        path = model.resolve_path(art["path"], trace_dir)
        if not path.is_file():
            problems.append({"reason": "missing", "artifact": art["path"],
                             "expected_sha256": art["sha256"]})
            continue
        actual = model.sha256_file(path)
        if actual != art["sha256"]:
            problems.append({"reason": "modified", "artifact": art["path"],
                             "expected_sha256": art["sha256"], "actual_sha256": actual})
            continue
        if art["category"] != "fab_manifest":
            continue
        # The manifest is intact, so its own file list is the recorded truth.
        for row in model.manifest_files(path) or []:
            member = path.parent / row["path"]
            shown = model.stored_path(member, trace_dir)
            if not member.is_file():
                problems.append({"reason": "missing", "artifact": shown,
                                 "listed_in": art["path"],
                                 "expected_sha256": row["sha256"]})
                continue
            got = model.sha256_file(member)
            if got != row["sha256"]:
                problems.append({"reason": "modified", "artifact": shown,
                                 "listed_in": art["path"],
                                 "expected_sha256": row["sha256"], "actual_sha256": got})
    return problems


def _state(outcome: str, problems: list) -> str:
    if outcome == "fail":
        return "failed"
    if problems:
        return "stale"
    return "inconclusive" if outcome == "inconclusive" else "verified"


def _superseded(checks: list[dict]) -> dict[str, dict[str, str]]:
    """check id -> {requirement id (``""`` for an unlinked check): the id of
    the later check that replaced it}. A later run of the same tool with the
    same parameters replaces the earlier one, per requirement."""
    out: dict[str, dict[str, str]] = {c["id"]: {} for c in checks}
    latest: dict[tuple, str] = {}
    for check in checks:
        params = model.canonical_json(check["parameters"])
        for owner in check["requirement_ids"] or [""]:
            key = (owner, check["tool"], params)
            if key in latest:
                out[latest[key]][owner] = check["id"]
            latest[key] = check["id"]
    return out


def _revision_problem(check: dict, rid: str, reqs: dict[str, dict]) -> list[dict]:
    recorded, current = check["requirement_revisions"][rid], reqs[rid]["revision"]
    if recorded == current:
        return []
    return [{"reason": "requirement_changed", "requirement": rid,
             "recorded_revision": recorded, "current_revision": current}]


def _check_states(trace: dict, trace_dir: Path, reqs: dict[str, dict],
                  superseded: dict[str, dict[str, str]]) -> dict[str, dict]:
    """Per check: its files re-hashed, plus a ``requirement_changed`` problem
    for each requirement it is still the current evidence for."""
    states: dict[str, dict] = {}
    for check in trace["checks"]:
        cid = check["id"]
        files = artifact_problems(check, trace_dir) + design_problems(check, trace_dir)
        live = [r for r in check["requirement_ids"] if r not in superseded[cid]]
        problems = list(files)
        for rid in live:
            problems += _revision_problem(check, rid, reqs)
        outcome = judged_outcome(check)
        current = bool(live) if check["requirement_ids"] else "" not in superseded[cid]
        states[cid] = {"state": _state(outcome, problems), "outcome": outcome,
                       "problems": problems, "file_problems": files,
                       "retained": bool(check["evidence"]["artifacts"]),
                       "current": current,
                       "superseded_by": sorted(set(superseded[cid].values()))}
    return states


def _requirement_rows(trace: dict, reqs: dict[str, dict], states: dict[str, dict],
                      superseded: dict[str, dict[str, str]]) -> list[dict]:
    children: dict[str, list[str]] = {}
    for r in trace["requirements"]:
        if r.get("parent") and r["status"] == "active":
            children.setdefault(r["parent"], []).append(r["id"])
    status: dict[str, dict] = {}

    def state_for(check: dict, rid: str) -> str:
        # This check as evidence for ONE requirement: a revision of another
        # requirement it also covers does not stale it here.
        st = states[check["id"]]
        return _state(st["outcome"],
                      st["file_problems"] + _revision_problem(check, rid, reqs))

    def status_of(rid: str) -> dict:
        if rid in status:
            return status[rid]
        own = [c for c in trace["checks"]
               if rid in c["requirement_ids"] and rid not in superseded[c["id"]]]
        if reqs[rid]["status"] == "retired":
            out = {"status": "retired", "basis": "retired", "checks": []}
        elif own:
            out = {"status": min((state_for(c, rid) for c in own), key=_ORDER.index),
                   "basis": "own_checks", "checks": [c["id"] for c in own]}
        elif children.get(rid):
            kids = [status_of(k)["status"] for k in children[rid]]
            out = {"status": min(kids, key=_ORDER.index), "basis": "children",
                   "checks": [], "children": list(children[rid])}
        else:
            out = {"status": "unverified", "basis": "no_checks", "checks": []}
        status[rid] = out
        return out

    rows = []
    for r in trace["requirements"]:
        row = {"id": r["id"], "text": r["text"],
               "verification_method": r["verification_method"], **status_of(r["id"])}
        for key in ("parent", "kind"):
            if r.get(key):
                row[key] = r[key]
        rows.append(row)
    return rows


def _brief(check: dict, **extra) -> dict:
    ev = check["evidence"]
    return {"check": check["id"], "requirement_ids": check["requirement_ids"],
            "tool": check["tool"], "verdict_field": ev["verdict"]["field"],
            "verdict_value": ev["verdict"]["value"],
            "recorded_at": ev["recorded_at"], **extra}


def _why_inconclusive(check: dict) -> str:
    instead = read_instead(check["tool"], check["evidence"]["verdict"]["field"])
    if instead:
        return (f"'ok' says only that {check['tool']} ran; "
                f"record it again with verdict_field {instead}")
    if "pass_when" not in check["evidence"]["verdict"]:
        return "the verdict field is not a boolean and no pass_when criterion was recorded"
    return "pass_when compares numbers and the field held none"


def _design_of(state: dict) -> list[dict]:
    return [p for p in state["problems"] if p["reason"] == "design_changed"]


def _design_lists(cur: list[dict], states: dict[str, dict]) -> dict:
    """``design_changed``: current checks whose design moved on since they
    were recorded (SR-2644); ``design_not_recorded``: current checks that carry
    no design snapshot, so a design change cannot stale them;
    ``design_rules_not_recorded``: those whose snapshot predates #256, so a rule
    or sub-sheet edit does not stale them until the check is recorded again."""
    return {
        "design_changed": [_brief(c, files=[{k: v for k, v in p.items() if k != "reason"}
                                            for p in _design_of(states[c["id"]])])
                           for c in cur if _design_of(states[c["id"]])],
        "design_not_recorded": [c["id"] for c in cur
                                if not c["evidence"].get("design_inputs")],
        "design_rules_not_recorded": [
            c["id"] for c in cur if c["evidence"].get("design_inputs")
            and not c["evidence"]["design_inputs"].get("covers")],
    }


def evaluate(trace: dict, trace_path: Path | str,
             registered_tools: Iterable[str] | None = None) -> dict:
    """The coverage report as plain data (see the module docstring).

    ``registered_tools`` — the MCP tool names of the reporting server; limits
    suggestions to tools that exist and flags checks recorded under a name that
    is not a tool. ``None`` skips both.
    """
    trace_dir = Path(trace_path).resolve().parent
    known = None if registered_tools is None else set(registered_tools)
    reqs = {r["id"]: r for r in trace["requirements"]}
    superseded = _superseded(trace["checks"])
    states = _check_states(trace, trace_dir, reqs, superseded)
    rows = _requirement_rows(trace, reqs, states, superseded)

    active = [r for r in rows if r["status"] != "retired"]
    uncovered = []
    for r in active:
        if r["status"] != "unverified" or r["basis"] == "children":
            continue
        entry = {"id": r["id"], "text": r["text"],
                 "verification_method": r["verification_method"]}
        hint = suggest_checks(reqs[r["id"]], known)
        if hint:
            entry["suggested_checks"] = hint
        uncovered.append(entry)

    cur = [c for c in trace["checks"] if states[c["id"]]["current"]]
    orphans = [_brief(c, state=states[c["id"]]["state"])
               for c in cur if not c["requirement_ids"]]
    counts = {s: sum(1 for r in active if r["status"] == s) for s in _ORDER}
    return {
        "ok": bool(active) and counts["verified"] == len(active),
        "summary": {"requirements": len(active), **counts,
                    "retired": len(rows) - len(active),
                    "checks": len(trace["checks"]), "current_checks": len(cur),
                    "orphan_checks": len(orphans),
                    "design_changed": sum(1 for c in cur if _design_of(states[c["id"]]))},
        "requirements": rows,
        "uncovered": uncovered,
        "failed": [_brief(c, pass_when=c["evidence"]["verdict"].get("pass_when"))
                   for c in cur if states[c["id"]]["outcome"] == "fail"],
        "stale": [_brief(c, problems=states[c["id"]]["problems"])
                  for c in cur if states[c["id"]]["problems"]],
        "inconclusive": [_brief(c, why=_why_inconclusive(c))
                         for c in cur if states[c["id"]]["outcome"] == "inconclusive"],
        "orphan_checks": orphans,
        **_design_lists(cur, states),
        "evidence_not_retained": [c["id"] for c in cur if not states[c["id"]]["retained"]],
        "unknown_tools": sorted({c["tool"] for c in trace["checks"]
                                 if known is not None and c["tool"] not in known}),
        "check_states": {cid: {k: v for k, v in st.items() if k != "file_problems"}
                         for cid, st in states.items()},
    }
