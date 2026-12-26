"""One line and one exit code for a tool's result, and a result short enough to read (#875).

The line says only what the result says. A result with no field that means pass or fail
is ``DONE``; for a tool whose name says it checks something that is ``UNJUDGED``, with
the exit code of a gap: a check whose answer this module cannot read is not a pass.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

CLEAN, FINDINGS, REFUSED, GAP = 0, 1, 2, 3
EXIT_CODES = {
    CLEAN: "ran, and reports nothing wrong",
    FINDINGS: "ran, and found something",
    REFUSED: "did not run, or could not finish",
    GAP: "ran, but something it should judge was not assessed",
}

Verdict = tuple[str, str, int]

_GOOD = {"pass", "passed", "clean", "ok", "no_findings", "agree"}
_BAD = {"fail", "failed", "findings", "violation", "violations", "blocked", "over"}
_OPEN = {"incomplete", "not_assessed", "partly_assessed", "unchecked", "unknown", "undetermined",
         "unverified", "skipped"}
#: What a result calls the things it found wrong; the names in one row mean the same, and
#: the first one present is counted.
_WRONG = (("violations", "violation_count"), ("findings", "finding_count"),
          ("errors", "error_count"), ("mismatches", "mismatch_count"), ("conflicts",),
          ("blockers",), ("unprotected",), ("crossings",))
_LEFT_OUT = (("not_assessed",), ("not_checked", "unchecked"), ("undetermined",),
             ("not_compared",), ("uninspected",), ("unknown", "unknown_count"),
             ("unverified_refs", "unverifiable_count"), ("ratings_unchecked",),
             ("undecided", "undecided_count"), ("waits_for_driver",))
_BAD_WHEN_FALSE = ("legal", "passed", "clean", "fits", "all_within_tolerance",
                   "all_within_budget", "all_matched", "all_continuous", "all_ok", "in_sync")
_CHECKS = re.compile(r"^(check|verify|validate|audit|grade|enhanced_erc)_")


def count(value: Any) -> int:
    """How many things a count, a list or a dict of lists holds. A bool is no count."""
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        return sum(map(count, value.values()))
    return len(value) if isinstance(value, list | tuple | str) else 0


_ROUTES = re.compile(r"^(autoroute|route_|cooperative_route)")
_LABELS = ("net", "ref", "name", "check", "what")


def _names(value: Any, limit: int = 6) -> str:
    items = [str(next((v[k] for k in _LABELS if v.get(k)), None)
                 or next((x for x in v.values() if isinstance(x, str)), "?"))[:80]
             if isinstance(v, dict) else str(v)[:80] for v in value]
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


def _refused(r: dict) -> Verdict | None:
    if r.get("ok") is not False or not (r.get("error") or r.get("reason")):
        return None
    why = str(r.get("reason") or r["error"])
    near = r.get("did_you_mean")
    if near:
        why += f" Closest: {', '.join(n for names in near.values() for n in names)}."
    return ("REFUSED" if r.get("error_type") == "input" else "FAILED"), why, REFUSED


def _drc_line(report: dict) -> tuple[str, bool]:
    """A KiCad DRC report in one line, and whether it holds anything to fix."""
    counts = report.get("counts") or {}

    def of(key: str) -> tuple[int, int]:
        if key in counts:
            block = counts[key]
            return block.get("total", 0), block.get("by_severity", {}).get("error", 0)
        rows = report.get(key) or []
        return len(rows), sum(v.get("severity") == "error" for v in rows)

    (total, errors), (unrouted, _), (parity, _) = map(
        of, ("violations", "unconnected_items", "schematic_parity"))
    line = (f"DRC {errors} errors, {total - errors} warnings, {unrouted} unconnected, "
            f"{parity} differences from the schematic")
    return line, bool(errors or unrouted or parity)


def _unjudged(block: dict) -> list[str]:
    """What a block of ``verify`` had before it and did not judge: a check that crashed or left
    a pin or net open, a sheet that was not scored. A check in ``not_assessed`` is not one: it
    found nothing on this board to look at."""
    checks = block.get("checks") or {}
    out = [f"{name} ({row.get('error') or row.get('reason') or 'left open'})"
           for name, row in checks.items() if row.get("status") in ("failed", "partly_assessed")]
    return out + [f"legibility of {sheet} ({why})"
                  for sheet, why in (block.get("not_scored") or {}).items()]


def _verify(r: dict) -> Verdict:
    said, gaps, bad = [], [], False
    erc, drc = r.get("erc_completeness") or {}, r.get("drc") or {}
    if erc.get("errors") is None:
        gaps.append(f"ERC ({erc.get('reason') or 'no schematic'})")
    else:
        said.append(f"ERC {erc['errors']} errors")
        bad = erc["errors"] > 0
    if drc.get("report"):
        line, wrong = _drc_line(drc["report"])
        said.append(line)
        bad |= wrong
    else:
        gaps.append(f"DRC ({drc.get('reason') or (drc.get('stderr') or 'no board').strip()})")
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
    why = "; ".join(said) + (f"; NOT ASSESSED: {'; '.join(gaps)}" if gaps else "") + partial
    if bad:
        return "FINDINGS", why, FINDINGS
    return ("INCOMPLETE", why.lstrip("; "), GAP) if gaps else ("CLEAN", why, CLEAN)


def _review(r: dict) -> Verdict:
    found = r.get("with_findings")
    said = [f"findings in {_names(found, 12)}" if found else "no findings",
            f"{len(r.get('passed') or [])} checks passed"]
    if r.get("failed"):
        said.append(f"COULD NOT RUN: {_names(r['failed'], 12)}")
    waiting = len(r.get("not_assessed") or {}) + len(r.get("partly_assessed") or {})
    if waiting:
        said.append(f"{waiting} not or partly assessed (each says what it needs under unlock)")
    word = str(r.get("verdict") or "incomplete")
    return word.upper(), "; ".join(said), {"pass": CLEAN, "findings": FINDINGS}.get(word, GAP)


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
    return ("FINDINGS", why, FINDINGS) if left or new else ("CLEAN", why, CLEAN)


def _changed_board(name: str, r: dict) -> Verdict:
    """A tool that changed a board and ran DRC on it. A router is judged by that DRC; any
    other edit did what it was asked, and the line says what DRC finds now."""
    routes = bool(_ROUTES.match(name))
    after = r.get("drc_after")
    if not isinstance(after, dict) or not ({"counts", "violations"} & set(after)):
        return ("INCOMPLETE", "no DRC of the new board", GAP) if routes else (
            "DONE", "no DRC of the new board", CLEAN)
    line, wrong = _drc_line(after)
    if not routes:
        return "DONE", f"now {line}", CLEAN
    return ("FINDINGS", line, FINDINGS) if wrong or r.get("ok") is False else ("CLEAN", line, CLEAN)


_OWN: dict[str, Callable[[dict], Verdict]] = {
    "verify": _verify,
    "design_review": _review,
    "score_schematic": _score,
    "list_unrouted_nets": _unrouted,
    "export": _export,
    "patch_route": _patched,
}


def _present(r: dict, rows: tuple[tuple[str, ...], ...]) -> dict[str, Any]:
    """For each row of synonyms, the first name the result has, with its value."""
    keys = (next((k for k in row if isinstance(r.get(k), int | list | tuple | dict)), None)
            for row in rows)
    return {k: r[k] for k in keys if k}


def _general(name: str, r: dict) -> Verdict:
    word = str(r.get("verdict") or r.get("status") or "").lower()
    wrong = _present(r, _WRONG)
    flags = [k for k in _BAD_WHEN_FALSE if isinstance(r.get(k), bool)]
    bad = [f"{count(v)} {k.replace('_count', 's')}" for k, v in wrong.items() if count(v)]
    bad += [f"{k.replace('_', ' ')}: no" for k in flags if not r[k]]
    if word in _BAD and not bad:
        bad.append(f"the tool says {word}")
    if r.get("ok") is False and not bad:
        bad.append("the tool reports ok: false")
    gaps = [f"{k.replace('_', ' ')}: {_names(v) if isinstance(v, list | tuple | dict) else v}"
            for k, v in _present(r, _LEFT_OUT).items() if count(v)]
    if r.get("degraded"):
        gaps.append("degraded: part of the check did not run")
    if word in _OPEN and not gaps:
        gaps.append(f"the tool says {word}")
    noted = [f"{count(r['warnings'])} warnings"] if count(r.get("warnings")) else []
    if bad:
        return "FINDINGS", "; ".join(bad + gaps + noted), FINDINGS
    checks = bool(_CHECKS.match(name))
    if gaps and (checks or wrong or flags or word):
        return "INCOMPLETE", "; ".join(gaps + noted), GAP
    if word in _GOOD or wrong or flags:
        return "CLEAN", "; ".join(["nothing wrong reported", *noted]), CLEAN
    if checks:
        said = f" ({word})" if word else ""
        return "UNJUDGED", f"read the result{said}: it has no plain pass or fail", GAP
    return "DONE", "; ".join(noted), CLEAN


def judge(name: str, result: Any) -> Verdict:
    """``(word, why, exit code)`` for what the tool ``name`` returned."""
    if not isinstance(result, dict):
        return "DONE", "", CLEAN
    refused = _refused(result)
    if refused:
        return refused
    if name in _OWN:
        return _OWN[name](result)
    return (_changed_board if "drc_after" in result else _general)(name, result)


_NOISE = {"$schema", "command", "stdout", "stderr", "returncode", "elapsed_s", "coordinate_units",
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
