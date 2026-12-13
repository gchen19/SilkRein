"""SR-2674 — the evidence side of a requirements trace as JUnit XML.

For a CI server (Jenkins, GitLab, GitHub test reporters) that already shows
JUnit results: each requirement becomes a test, each current check a test
case. The shape follows the Jenkins / Ant ``junit-10.xsd`` (the schema
Jenkins' xUnit plugin validates against), so it is the common subset every
JUnit reader takes:

* ``<testsuites>`` — the trace; ``tests`` / ``failures`` / ``errors`` over
  all suites (the schema has no ``skipped`` there; each suite carries its own);
* one ``<testsuite name="<requirement id>">`` per ACTIVE requirement (a
  retired one is not a test), in file order, then one suite named
  :data:`ORPHAN_SUITE` for current checks tied to no requirement;
* one ``<testcase name="<check id> <tool>" classname="<requirement id>">``
  per current check of that requirement, judged for THAT requirement
  (a revision of another requirement it also covers does not stale it here):

  ========================  ===============================================
  evidence state            element
  ========================  ===============================================
  ``verified``              none (a pass)
  ``failed``                ``<failure type="failed">`` — the verdict
  ``stale``                 ``<failure type="stale">`` — evidence that no
                            longer holds is not evidence
  ``inconclusive``          ``<skipped type="inconclusive">``
  ========================  ===============================================

* an active requirement with no check of its own and no children gets one
  ``<testcase name="no check recorded">`` with ``<skipped type="uncovered">``.
  One verified only through its children gets no test case of its own (the
  children's suites carry them; counting them twice would double a failure).

The schema allows ``<properties>`` on a SUITE only, not on a test case, so
the evidence rows go there keyed by check id — ``CHK-0001.result_sha256``,
``CHK-0001.artifact.1.path`` / ``.sha256``, ``CHK-0001.design.1.path`` … —
beside the requirement's own (``requirement.text_sha256``, ``.revision`` …).
Each test case's ``<system-out>`` says the same in words. ``time`` is 0: the
trace records when a check ran, not how long it took.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from silkroute.analysis.traceability.exports import _compact, _problem_text, _version_text
from silkroute.analysis.traceability.report import _state

__all__ = ["ORPHAN_SUITE", "to_junit"]

ORPHAN_SUITE = "(no requirement)"
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_ELEMENT = {"failed": ("failure", "failed"), "stale": ("failure", "stale"),
            "inconclusive": ("skipped", "inconclusive")}


def _state_for(check: dict, state: dict, rid: str | None) -> tuple[str, list[dict]]:
    """This check's state as evidence for ONE requirement (``None`` = unlinked)."""
    problems = [p for p in state["problems"]
                if p["reason"] != "requirement_changed" or p.get("requirement") == rid]
    return _state(state["outcome"], problems), problems


def _props(parent: ET.Element, rows: list[tuple[str, object]]) -> None:
    if not rows:
        return
    box = ET.SubElement(parent, "properties")
    for name, value in rows:
        ET.SubElement(box, "property", name=name,
                      value=value if isinstance(value, str) else _compact(value))


def _check_props(check: dict, state: str) -> list[tuple[str, object]]:
    cid, ev = check["id"], check["evidence"]
    rows: list[tuple[str, object]] = [
        (f"{cid}.tool", check["tool"]), (f"{cid}.evidence_state", state),
        (f"{cid}.outcome", ev["verdict"]["outcome"]),
        (f"{cid}.verdict_field", ev["verdict"]["field"]),
        (f"{cid}.result_sha256", ev["result_sha256"]),
        (f"{cid}.recorded_at", ev["recorded_at"]),
        (f"{cid}.tool_version", _version_text(ev["tool_version"]))]
    for i, art in enumerate(ev["artifacts"], start=1):
        rows += [(f"{cid}.artifact.{i}.path", art["path"]),
                 (f"{cid}.artifact.{i}.sha256", art["sha256"])]
    for i, row in enumerate((ev.get("design_inputs") or {}).get("files", []), start=1):
        rows += [(f"{cid}.design.{i}.path", row["path"]),
                 (f"{cid}.design.{i}.sha256", row["sha256"])]
    return rows


def _case(suite: ET.Element, check: dict, rid: str | None, state: dict) -> str:
    ev = check["evidence"]
    verdict = ev["verdict"]
    st, problems = _state_for(check, state, rid)
    case = ET.SubElement(suite, "testcase", name=f"{check['id']} {check['tool']}",
                         classname=rid or ORPHAN_SUITE, time="0")
    said = f"{verdict['field']} = {_compact(verdict['value'])}"
    if "pass_when" in verdict:
        said += f" (pass when {_compact(verdict['pass_when'])})"
    if st in _ELEMENT:
        tag, kind = _ELEMENT[st]
        if st == "stale":
            message = "; ".join(_problem_text(p) for p in problems)
        elif st == "inconclusive":
            message = f"{said}: no criterion decides it"
        else:
            message = said
        ET.SubElement(case, tag, type=kind, message=message)
    lines = [f"tool: {check['tool']} {_compact(check['parameters'])}",
             f"verdict: {said} -> {verdict['outcome']}", f"evidence state: {st}",
             f"result sha256: {ev['result_sha256']}",
             *(f"artifact: {a['path']} sha256:{a['sha256']}" for a in ev["artifacts"]),
             *(f"problem: {_problem_text(p)}" for p in problems),
             f"recorded: {ev['recorded_at']} by {_version_text(ev['tool_version'])}"]
    if check.get("note"):
        lines.append(f"note: {check['note']}")
    ET.SubElement(case, "system-out").text = "\n".join(lines)
    return st


def _count(suite: ET.Element, states: list[str]) -> dict[str, int]:
    counts = {"tests": len(states),
              "failures": sum(s in ("failed", "stale") for s in states), "errors": 0,
              "skipped": sum(s in ("inconclusive", "uncovered") for s in states)}
    for key, value in counts.items():
        suite.set(key, str(value))
    suite.set("time", "0")
    return counts


def to_junit(trace: dict, evaluation: dict) -> str:
    """The JUnit XML document (see the module docstring)."""
    checks = {c["id"]: c for c in trace["checks"]}
    reqs = {r["id"]: r for r in trace["requirements"]}
    cstates = evaluation["check_states"]
    root = ET.Element("testsuites", name=trace["title"])
    totals = dict.fromkeys(("tests", "failures", "errors", "skipped"), 0)
    for row in evaluation["requirements"]:
        if row["status"] == "retired":
            continue
        req = reqs[row["id"]]
        suite = ET.SubElement(root, "testsuite", name=row["id"], package="requirements")
        props: list[tuple[str, object]] = [
            ("requirement.text", req["text"]),
            ("requirement.verification_method", req["verification_method"]),
            ("requirement.revision", str(req["revision"])),
            ("requirement.text_sha256", req["text_sha256"]),
            ("requirement.status", row["status"]), ("requirement.basis", row["basis"])]
        props += [(f"requirement.{k}", req[k]) for k in ("parent", "kind", "source")
                  if req.get(k)]
        if row.get("children"):
            props.append(("requirement.children", ", ".join(row["children"])))
        for cid in row["checks"]:
            props += _check_props(checks[cid],
                                  _state_for(checks[cid], cstates[cid], row["id"])[0])
        _props(suite, props)
        states = [_case(suite, checks[cid], row["id"], cstates[cid]) for cid in row["checks"]]
        if not row["checks"] and row["basis"] != "children":
            case = ET.SubElement(suite, "testcase", name="no check recorded",
                                 classname=row["id"], time="0")
            ET.SubElement(case, "skipped", type="uncovered",
                          message=f"{row['verification_method']}: no check recorded")
            states.append("uncovered")
        for key, value in _count(suite, states).items():
            totals[key] += value
    if evaluation["orphan_checks"]:
        suite = ET.SubElement(root, "testsuite", name=ORPHAN_SUITE, package="requirements")
        orphans = [checks[o["check"]] for o in evaluation["orphan_checks"]]
        props = []
        for c in orphans:
            props += _check_props(c, _state_for(c, cstates[c["id"]], None)[0])
        _props(suite, props)
        states = [_case(suite, c, None, cstates[c["id"]]) for c in orphans]
        for key, value in _count(suite, states).items():
            totals[key] += value
    for key, value in totals.items():
        if key != "skipped":         # junit-10.xsd: no ``skipped`` on <testsuites>
            root.set(key, str(value))
    root.set("time", "0")
    for el in root.iter():           # XML 1.0 cannot carry most C0 controls
        for key, value in el.attrib.items():
            el.set(key, _BAD_XML.sub("\ufffd", value))
        if el.text:
            el.text = _BAD_XML.sub("\ufffd", el.text)
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        root, encoding="unicode") + "\n"
