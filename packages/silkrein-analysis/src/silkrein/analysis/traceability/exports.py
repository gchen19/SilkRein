"""CSV and HTML matrices of a requirements trace (SR-2591).

Both are renderings of the JSON trace plus :func:`report.evaluate`'s reading of
it at export time. They are for people; nothing reads them back.

* CSV — one row per requirement × current check (a requirement with no check
  gets one row with the check columns empty; a check tied to no requirement
  gets one row with the requirement columns empty). Opens in any spreadsheet.
* HTML — one self-contained file: no script, no network, inline CSS only.
"""
from __future__ import annotations

import csv
import html
import io
import json

CSV_COLUMNS = (
    "requirement_id", "parent", "requirement", "kind", "verification_method",
    "requirement_status", "status_basis", "check_id", "tool", "parameters",
    "verdict_field", "verdict_value", "pass_when", "outcome", "evidence_state",
    "evidence_problems", "key_numbers", "artifacts", "result_sha256",
    "tool_version", "recorded_at",
)

_STATUS_LABEL = {"verified": "Verified", "failed": "Failed", "stale": "Stale",
                 "inconclusive": "Inconclusive", "unverified": "No verification",
                 "retired": "Retired"}


def _compact(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(", ", ": "))


def _version_text(v: dict) -> str:
    text = f"{v['package']} {v['version']}"
    if v.get("git_sha"):
        text += f" @{v['git_sha'][:10]}" + ("+dirty" if v.get("dirty") else "")
    if v.get("kicad_cli"):
        text += f" / kicad-cli {v['kicad_cli']}"
    return text


def _problem_text(p: dict) -> str:
    if p["reason"] == "requirement_changed":
        return (f"requirement {p['requirement']} revised (r{p['recorded_revision']} → "
                f"r{p['current_revision']}) after this check")
    if p["reason"] == "design_changed":
        return f"design file {p['design_file']} {p['change']} since this check"
    via = f" (listed in {p['listed_in']})" if p.get("listed_in") else ""
    return f"{p['artifact']}: {p['reason']}{via}"


def _pairs(trace: dict, evaluation: dict):
    """(requirement row | None, check | None) in matrix order: requirements in
    file order with their current checks, then the checks tied to nothing."""
    checks = {c["id"]: c for c in trace["checks"]}
    for row in evaluation["requirements"]:
        if not row["checks"]:
            yield row, None
        for cid in row["checks"]:
            yield row, checks[cid]
    for orphan in evaluation["orphan_checks"]:
        yield None, checks[orphan["check"]]


def matrix_rows(trace: dict, evaluation: dict) -> list[dict]:
    """The CSV matrix as ``[{column: text}]`` in :data:`CSV_COLUMNS` order —
    shared by :func:`to_csv` and the XLSX writer (SR-2674), so both say the same."""
    out = []
    for req, check in _pairs(trace, evaluation):
        line = dict.fromkeys(CSV_COLUMNS, "")
        if req is not None:
            line.update(requirement_id=req["id"], parent=req.get("parent", ""),
                        requirement=req["text"], kind=req.get("kind", ""),
                        verification_method=req["verification_method"],
                        requirement_status=req["status"], status_basis=req["basis"])
        if check is not None:
            ev, state = check["evidence"], evaluation["check_states"][check["id"]]
            verdict = ev["verdict"]
            line.update(
                check_id=check["id"], tool=check["tool"],
                parameters=_compact(check["parameters"]),
                verdict_field=verdict["field"], verdict_value=_compact(verdict["value"]),
                pass_when=_compact(verdict["pass_when"]) if "pass_when" in verdict else "",
                outcome=verdict["outcome"], evidence_state=state["state"],
                evidence_problems="; ".join(_problem_text(p) for p in state["problems"]),
                key_numbers=_compact(ev["key_numbers"]) if ev["key_numbers"] else "",
                artifacts="; ".join(f"{a['path']} sha256:{a['sha256']}"
                                    for a in ev["artifacts"]),
                result_sha256=ev["result_sha256"],
                tool_version=_version_text(ev["tool_version"]),
                recorded_at=ev["recorded_at"])
        out.append(line)
    return out


def to_csv(trace: dict, evaluation: dict) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(matrix_rows(trace, evaluation))
    return buf.getvalue()


# --- HTML -------------------------------------------------------------------

_CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2330;--mute:#5d6878;--line:#dfe3ea;
--ok:#1b6e3c;--okbg:#e3f3e8;--bad:#a3261c;--badbg:#fbe6e3;--warn:#7a5200;--warnbg:#fbf0d3;
--none:#44505f;--nonebg:#e9ecf1;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#12161c;--card:#1a2029;--ink:#e6eaf0;
--mute:#9aa6b6;--line:#2c3542;--ok:#7fd9a0;--okbg:#173524;--bad:#ff9d93;--badbg:#42201c;
--warn:#f0c869;--warnbg:#3b2f10;--none:#b9c3d0;--nonebg:#2a323e}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1640px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:16px;margin:32px 0 10px}
.meta{color:var(--mute);font-size:13px}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin:18px 0 6px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:10px 14px;min-width:118px}
.tile b{display:block;font-size:24px;line-height:1.1;font-variant-numeric:tabular-nums}
.tile span{color:var(--mute);font-size:12px}
.wrap{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;min-width:1480px}
td.num,td.ev{min-width:240px}
td.txt,td.chk{min-width:215px}
td.rec{min-width:170px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top;text-align:left}
th{font-size:12px;color:var(--mute);font-weight:600;white-space:nowrap;
background:var(--card);position:sticky;top:0}
tr:last-child>td{border-bottom:0}
td.req{border-right:1px solid var(--line)}
.id{font:600 13px var(--mono);white-space:nowrap}
.sub{color:var(--mute);font-size:12px;margin-top:3px}
code,.mono{font:12px var(--mono);overflow-wrap:anywhere}
.chip{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;
font-weight:600;white-space:nowrap}
.verified,.pass{color:var(--ok);background:var(--okbg)}
.failed,.fail{color:var(--bad);background:var(--badbg)}
.stale,.inconclusive{color:var(--warn);background:var(--warnbg)}
.unverified,.retired{color:var(--none);background:var(--nonebg)}
.none{color:var(--mute);font-style:italic}
ul{margin:4px 0 0;padding-left:18px}
.prob{color:var(--bad)}
footer{margin-top:28px;color:var(--mute);font-size:12px}
"""


def _e(value) -> str:
    return html.escape(str(value), quote=True)


def _chip(kind: str, label: str | None = None) -> str:
    return f'<span class="chip {_e(kind)}">{_e(label or _STATUS_LABEL.get(kind, kind))}</span>'


def _check_cells(check: dict, state: dict) -> str:
    ev = check["evidence"]
    verdict = ev["verdict"]
    params = (f'<div class="sub mono">{_e(_compact(check["parameters"]))}</div>'
              if check["parameters"] else "")
    note = f'<div class="sub">{_e(check["note"])}</div>' if check.get("note") else ""
    crit = ""
    if "pass_when" in verdict:
        pw = verdict["pass_when"]
        crit = f' <span class="sub">pass when {_e(pw["op"])}'
        crit += f' {_e(_compact(pw["value"]))}</span>' if "value" in pw else "</span>"
    numbers = "".join(f"<div><code>{_e(k)}</code> = {_e(_compact(v))}</div>"
                      for k, v in ev["key_numbers"].items()) or '<span class="none">—</span>'
    arts = "".join(
        f'<div><code>{_e(a["path"])}</code>'
        f'<div class="sub mono" title="{_e(a["sha256"])}">sha256 {_e(a["sha256"][:16])}… · '
        f'{a["size_bytes"]:,} B'
        + (f' · manifest of {a["manifest_files"]} files' if "manifest_files" in a else "")
        + "</div></div>" for a in ev["artifacts"]) or \
        '<span class="none">result not retained</span>'
    probs = ""
    if state["problems"]:
        probs = '<ul class="prob">' + "".join(
            f"<li>{_e(_problem_text(p))}</li>" for p in state["problems"]) + "</ul>"
    state_chip = "" if state["state"] in ("verified", "failed") else " " + _chip(state["state"])
    return (
        f'<td class="chk"><span class="id">{_e(check["id"])}</span> '
        f'<code>{_e(check["tool"])}</code>'
        f"{params}{note}</td>"
        f'<td>{_chip(verdict["outcome"], verdict["outcome"])}{state_chip}'
        f'<div class="sub"><code>{_e(verdict["field"])}</code> = '
        f'{_e(_compact(verdict["value"]))}{crit}</div>{probs}</td>'
        f'<td class="num">{numbers}</td><td class="ev">{arts}</td>'
        f'<td class="rec"><span class="mono">{_e(ev["recorded_at"])}</span>'
        f'<div class="sub">{_e(_version_text(ev["tool_version"]))}</div></td>')


def to_html(trace: dict, evaluation: dict, generated_at: str | None = None) -> str:
    checks = {c["id"]: c for c in trace["checks"]}
    states = evaluation["check_states"]
    summary = evaluation["summary"]
    reqs = {r["id"]: r for r in trace["requirements"]}
    suggestions = {u["id"]: u.get("suggested_checks") for u in evaluation["uncovered"]}

    tiles = "".join(
        f'<div class="tile"><b>{summary[key]}</b><span>{_e(label)}</span></div>'
        for key, label in (("requirements", "active requirements"), ("verified", "verified"),
                           ("failed", "failed"), ("stale", "stale evidence"),
                           ("inconclusive", "inconclusive"),
                           ("unverified", "no verification"),
                           ("orphan_checks", "checks tied to no requirement")))

    body = []
    for row in evaluation["requirements"]:
        req = reqs[row["id"]]
        span = max(1, len(row["checks"]))
        extra = ""
        for key, label in (("parent", "parent"), ("source", "source"),
                           ("rationale", "rationale")):
            if req.get(key):
                extra += f'<div class="sub">{label}: {_e(req[key])}</div>'
        basis = ""
        if row["basis"] == "children":
            basis = f'<div class="sub">from children: {_e(", ".join(row["children"]))}</div>'
        cell = (
            f'<td class="req" rowspan="{span}"><span class="id">{_e(row["id"])}</span>'
            f' <span class="sub">r{req["revision"]}</span>'
            + (f'<div class="sub">{_e(req["kind"])}</div>' if req.get("kind") else "")
            + "</td>"
            f'<td class="req txt" rowspan="{span}">{_e(req["text"])}{extra}</td>'
            f'<td class="req" rowspan="{span}">{_e(req["verification_method"])}</td>'
            f'<td class="req" rowspan="{span}">{_chip(row["status"])}{basis}</td>')
        if not row["checks"]:
            hint = suggestions.get(row["id"])
            if row["status"] == "retired" or row["basis"] == "children":
                filler = '<span class="none">—</span>'
            elif hint:
                tools = ", ".join(f"<code>{_e(t['tool'])}</code>" for t in hint["tools"])
                filler = (f'<span class="none">no check recorded.</span> Could be verified '
                          f"by {tools} <span class=\"sub\">(suggestion from "
                          f'{_e(hint["basis"])} kind “{_e(hint["kind"])}”; nothing was run)'
                          "</span>")
            else:
                filler = '<span class="none">no check recorded.</span>'
            body.append(f'<tr>{cell}<td colspan="5">{filler}</td></tr>')
            continue
        for i, cid in enumerate(row["checks"]):
            body.append(f"<tr>{cell if i == 0 else ''}"
                        f"{_check_cells(checks[cid], states[cid])}</tr>")

    orphan_html = ""
    if evaluation["orphan_checks"]:
        rows = "".join(f"<tr>{_check_cells(checks[o['check']], states[o['check']])}</tr>"
                       for o in evaluation["orphan_checks"])
        orphan_html = (
            "<h2>Checks tied to no requirement</h2>"
            '<div class="wrap"><table><thead><tr><th>Check</th><th>Verdict</th>'
            "<th>Key numbers</th><th>Evidence files</th><th>Recorded</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>")

    project = trace.get("project") or {}
    meta = " · ".join(_e(x) for x in (
        project.get("name") and f"project {project['name']}",
        f"trace updated {trace['updated_at']}",
        generated_at and f"evidence re-hashed {generated_at}") if x)
    verdict = ("every active requirement has passing, current evidence"
               if evaluation["ok"] else "not every requirement is verified")
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
        f"<title>{_e(trace['title'])} — requirements trace</title>"
        f"<style>{_CSS}</style></head><body><main>"
        f"<h1>{_e(trace['title'])}</h1>"
        f'<div class="meta">Requirements traceability matrix · {meta}</div>'
        f'<div class="meta">Result: {_e(verdict)}.</div>'
        f'<div class="tiles">{tiles}</div>'
        "<h2>Requirement → check → evidence</h2>"
        '<div class="wrap"><table><thead><tr><th>ID</th><th>Requirement</th>'
        "<th>Method</th><th>Status</th><th>Check</th><th>Verdict</th><th>Key numbers</th>"
        "<th>Evidence files</th><th>Recorded</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
        f"{orphan_html}"
        f"<footer>Rendered from the JSON trace ({_e(trace['schema'])} "
        f"{_e(trace['schema_version'])}), which is the source of truth; this page is "
        "not read back. A verdict is the named field of the tool's own result; "
        "“stale” means a recorded file no longer matches its SHA-256 or the "
        "requirement was revised afterwards.</footer>"
        "</main></body></html>\n")
