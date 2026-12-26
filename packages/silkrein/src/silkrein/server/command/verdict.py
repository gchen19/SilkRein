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
          ("blockers",), ("unprotected",), ("crossings",), ("critical",))
_LEFT_OUT = (("not_assessed",), ("not_checked", "unchecked"), ("undetermined",),
             ("not_compared",), ("uninspected",), ("unknown", "unknown_count"),
             ("unverified_refs", "unverifiable_count"), ("ratings_unchecked",),
             ("undecided", "undecided_count"), ("waits_for_driver",))
#: Beside ``traceability.verdicts.VERDICT_FIELDS``, the list the design trace reads: false is a
#: finding, null is "could not be judged".
_MORE_VERDICT_FIELDS = ("all_ok", "in_sync", "coexistence_ok")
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


#: The tools that route nets. ``route_feedback`` moves parts and ``route_rf_chain`` draws one line.
_ROUTES = re.compile(r"^(autoroute|route_(?!feedback|rf_chain)|cooperative_route)")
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


def _drc_line(report: dict, *, parity_ran: bool) -> tuple[str, bool]:
    """A KiCad DRC report in one line, and whether it holds anything to fix. KiCad writes an
    empty parity list also when it compared nothing, so the caller says if it did."""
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
            + (f"{parity} differences from the schematic" if parity_ran
               else "not compared with the schematic"))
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
        line, wrong = _drc_line(drc["report"], parity_ran=not drc.get("parity_skipped"))
        if drc.get("parity_skipped"):
            gaps.append(f"schematic against board ({drc['parity_skipped']})")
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


def _packed(r: dict) -> Verdict:
    """``export_fab_package``: an unfinished board leaves ``ok`` true and ``errors`` empty; its
    DRC verdict is in ``drc``."""
    drc, errors = r.get("drc") or {}, r.get("errors") or []
    said = [f"{len(errors)} errors"] if errors else []
    if drc.get("checked"):
        said.append(f"DRC {drc.get('error_count', 0)} errors, "
                    f"{drc.get('unconnected_count', 0)} unconnected")
    else:
        said.append(f"NOT ASSESSED: DRC ({drc.get('reason') or 'no DRC in the result'})")
    said.append(f"{count(r.get('warnings'))} warnings")
    why = "; ".join(said)
    if errors or r.get("ok") is False or drc.get("verdict") == "fail":
        return "FINDINGS", why, FINDINGS
    return ("CLEAN", why, CLEAN) if drc.get("verdict") == "pass" else ("INCOMPLETE", why, GAP)


def _adjusted(r: dict) -> Verdict:
    """``route_feedback`` moves parts; it says why it stopped, not that a board is good."""
    if r.get("available") is False:
        return "FAILED", str(r.get("reason") or "the router is not available"), REFUSED
    why = str(r.get("stopped_because") or "")
    return ("INCOMPLETE", why, GAP) if why == "drc_unchecked" else ("DONE", why, CLEAN)


def _report_after(r: dict) -> dict | None:
    after = r.get("drc_after")
    return after if isinstance(after, dict) and {"counts", "violations"} & set(after) else None


def _routed(r: dict) -> Verdict:
    """A router is judged by the DRC of the board it made: the report when the result carries it,
    else ``drc_clean`` and its reasons. With neither, nobody looked."""
    clean, after = r.get("drc_clean"), _report_after(r)
    reasons = "; ".join(map(str, r.get("not_clean_reasons") or []))
    line, wrong = _drc_line(after, parity_ran=False) if after else ("", False)
    why = "; ".join(filter(None, (line, reasons)))
    if wrong or clean is False or r.get("ok") is False:
        return "FINDINGS", why or "the board is not clean", FINDINGS
    if clean is None and ("drc_clean" in r or not after):
        return "INCOMPLETE", why or "no DRC of the new board", GAP
    return "CLEAN", why, CLEAN


def _changed_board(r: dict, *, parity_ran: bool = False) -> Verdict:
    """An edit that ran DRC did what it was asked; the line says what DRC finds now. Only
    ``sync_board_to_schematic`` runs it with the schematic beside the board."""
    after = _report_after(r)
    if not after:
        return "DONE", "no DRC of the new board", CLEAN
    return "DONE", f"now {_drc_line(after, parity_ran=parity_ran)[0]}", CLEAN


_OWN: dict[str, Callable[[dict], Verdict]] = {
    "verify": _verify,
    "design_review": _review,
    "score_schematic": _score,
    "list_unrouted_nets": _unrouted,
    "export": _export,
    "patch_route": _patched,
    "export_fab_package": _packed,
    "route_feedback": _adjusted,
}


def _present(r: dict, rows: tuple[tuple[str, ...], ...]) -> dict[str, Any]:
    """For each row of synonyms, the first name the result has, with its value."""
    keys = (next((k for k in row if isinstance(r.get(k), int | list | tuple | dict)), None)
            for row in rows)
    return {k: r[k] for k in keys if k}


def _general(name: str, r: dict) -> Verdict:
    word = str(r.get("verdict") or r.get("status") or "").lower()
    wrong = _present(r, _WRONG)
    from silkrein.analysis.traceability.verdicts import VERDICT_FIELDS
    fields = [k for k in (*VERDICT_FIELDS, *_MORE_VERDICT_FIELDS) if k in r]
    flags = [k for k in fields if isinstance(r[k], bool)]
    bad = [f"{count(v)} {k.replace('_count', 's')}" for k, v in wrong.items() if count(v)]
    bad += [f"{k.replace('_', ' ')}: no" for k in flags if not r[k]]
    if word in _BAD and not bad:
        bad.append(f"the tool says {word}")
    if r.get("ok") is False and not bad:
        bad.append("the tool reports ok: false")
    gaps = [f"{k.replace('_', ' ')}: {_names(v) if isinstance(v, list | tuple | dict) else v}"
            for k, v in _present(r, _LEFT_OUT).items() if count(v)]
    gaps += [f"{k.replace('_', ' ')}: not judged" for k in fields if r[k] is None]
    if r.get("degraded"):
        gaps.append("degraded: part of the check did not run")
    if word in _OPEN and not gaps:
        gaps.append(f"the tool says {word}")
    noted = [f"{count(r['warnings'])} warnings"] if count(r.get("warnings")) else []
    if bad:
        return "FINDINGS", "; ".join(bad + gaps + noted), FINDINGS
    checks = bool(_CHECKS.match(name))
    if gaps and (checks or wrong or fields or word):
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
    if _ROUTES.match(name):
        return _routed(result)
    return (_changed_board(result, parity_ran=name == "sync_board_to_schematic")
            if "drc_after" in result else _general(name, result))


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
