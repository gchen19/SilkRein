#!/usr/bin/env python
"""Summarise and gate a paid eval run (SR-3143), after AnkusDrive's paid_eval_report.py.

``.github/workflows/paid-evals.yml`` copies each suite's report into one
directory under a fixed name (``SUITES``). This prints the pass rates and what
the run billed, and decides the run's colour. It fails (exit 1) for two reasons
only:

* a suite that was expected to run left no report (it crashed before grading),
  or left one with nothing graded; and
* a suite's pass rate fell below ``evals/paid/baseline.json`` by more than
  ``max(margin, 2 * SE)``, SE being the binomial standard error of the baseline
  rate at its sample size, so one flipped case out of a handful is not a red.

A suite with no baseline for the model that ran passes; the summary ends with a
baseline block from this run to commit once the numbers look right. A scenario
panel only compares with a baseline taken on the same panel and trial count.

Stdlib only, so it runs with no KiCad, no SDK and no key.

    python3 evals/paid/paid_report.py REPORT_DIR [--expect tool_selection,scenarios]
        [--baseline evals/paid/baseline.json] [--summary FILE] [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITES = {
    "tool_selection": ("tool_selection.json", "Tool selection, per-profile surface"),
    "tool_selection_full": ("tool_selection_full.json", "Tool selection, all tools flat"),
    "scenarios": ("scenarios.json", "Scenario panel: agent drives the tools"),
}
DEFAULT_MARGIN = 0.15


def extract(suite: str, rep: dict) -> dict:
    row = {"suite": suite, "model": rep.get("model"), "passed": rep.get("passed", 0),
           "n": rep.get("n", 0), "cost_usd": rep.get("billed_this_run_usd"),
           "partial": bool(rep.get("partial"))}
    row["rate"] = row["passed"] / row["n"] if row["n"] else 0.0
    if suite == "scenarios":
        row["panel"] = rep.get("panel")
        row["extra"] = f"{rep.get('infra', 0)} infra, " + ", ".join(
            f"{s} {v['pass']}/{v['graded']}" for s, v in rep.get("per_scenario", {}).items())
        row["layout"] = [(f"{r['scenario']} t{r.get('trial', 0)} {r['verdict']}", r["layout"])
                         for r in rep.get("results", []) if r.get("layout")]
    else:
        top = list(rep.get("confusions", {}).items())[:3]
        row["extra"] = "; ".join(f"{v}x {k}" for k, v in top) or "no misses"
    return row


def allowed_drop(base: dict, margin: float) -> float:
    p, n = base["rate"], base.get("n") or 0
    se = math.sqrt(p * (1 - p) / n) if n else 0.0
    return max(margin, 2 * se)


def compare(row: dict, baseline: dict) -> dict:
    """status: ok / regressed / no_baseline / panel_changed / empty."""
    if row["n"] == 0:
        return {**row, "status": "empty"}
    base = (baseline.get("suites", {}).get(row["suite"]) or {}).get(row["model"])
    if not base:
        return {**row, "status": "no_baseline"}
    if row["suite"] == "scenarios" and base.get("panel") != row.get("panel"):
        return {**row, "base": base, "status": "panel_changed"}
    margin = float(base.get("margin", baseline.get("margin", DEFAULT_MARGIN)))
    allowed = allowed_drop(base, margin)
    status = "regressed" if base["rate"] - row["rate"] > allowed + 1e-9 else "ok"
    return {**row, "base": base, "allowed": allowed, "status": status}


def baseline_candidate(rows: list[dict]) -> dict:
    out: dict = {}
    for r in rows:
        if r["n"] and not r["partial"]:
            entry = {"rate": round(r["rate"], 4), "n": r["n"]}
            if r.get("panel"):
                entry["panel"] = r["panel"]
            out.setdefault(r["suite"], {})[r["model"]] = entry
    return out


def _money(x) -> str:
    return "n/a" if x is None else f"${x:.2f}"


def render_layout(rows: list[dict]) -> list[str]:
    """SR-3257: the board placement / routing columns of the scenario runs that
    delivered a board. Recorded only: nothing here moves the run's colour."""
    runs = [x for r in rows for x in r.get("layout") or []]
    if not runs:
        return []
    heads = [h for h in runs[0][1] if h != "errors"]

    def cell(v) -> str:
        if v is None:
            return "-"
        return (f"{v:.2f}" if abs(v) < 10 else f"{v:.0f}") if isinstance(v, float) else str(v)

    lines = ["### Board layout columns (recorded, not gating; SR-3257)", "",
             "| run | " + " | ".join(heads) + " |", "|---|" + "---:|" * len(heads)]
    lines += [f"| {label} | " + " | ".join(cell(c.get(h)) for h in heads) + " |" for label, c in runs]
    errs = [f"{label}: {', '.join(c['errors'])}" for label, c in runs if c.get("errors")]
    if errs:
        lines += ["", "Rulers that raised (the cell reads `err`): " + "; ".join(errs)]
    return ["", *lines, "", "Columns: `evals/README.md`, \"Layout columns\". SR-2546 measured that no ruler "
            "tracks the blind panel: these describe a board, they do not rank two."]


def render(rows: list[dict], missing: list[str]) -> str:
    bad = [r for r in rows if r["status"] in ("regressed", "empty")]
    lines = ["## Paid evals (SR-3143)", ""]
    if missing or bad:
        lines.append("**Failed:** " + "; ".join(
            [f"{SUITES[s][1]} left no report" for s in missing]
            + [f"{SUITES[r['suite']][1]} graded nothing" for r in bad if r["status"] == "empty"]
            + [f"{SUITES[r['suite']][1]} fell from {r['base']['rate']:.0%} to {r['rate']:.0%} "
               f"(allowed drop {r['allowed']:.0%})" for r in bad if r["status"] == "regressed"]))
    else:
        lines.append("**Passed:** no suite missing, none below its baseline.")
    lines += ["", "| suite | model | pass | rate | baseline | status | billed | notes |",
              "|---|---|---:|---:|---:|---|---:|---|"]
    for r in rows:
        base = f"{r['base']['rate']:.0%}" if r.get("base") else "-"
        status = r["status"] + (" (partial)" if r["partial"] else "")
        lines.append(f"| {SUITES[r['suite']][1]} | `{r['model']}` | {r['passed']}/{r['n']} | "
                     f"{r['rate']:.0%} | {base} | {status} | {_money(r['cost_usd'])} | "
                     f"{r['extra']} |")
    total = sum(r["cost_usd"] or 0.0 for r in rows)
    lines += render_layout(rows)
    lines += ["", f"Billed this run: **{_money(total)}** at list price.", "",
              ("Baseline block from this run (commit to `evals/paid/baseline.json` "
               "once the numbers look right):"), "", "```json",
              json.dumps(baseline_candidate(rows), indent=2), "```", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("report_dir", type=Path)
    ap.add_argument("--baseline", type=Path, default=HERE / "baseline.json")
    ap.add_argument("--expect", default=",".join(SUITES))
    ap.add_argument("--summary", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    expect = [s.strip() for s in a.expect.split(",") if s.strip()]
    unknown = [s for s in expect if s not in SUITES]
    if unknown:
        print(f"unknown suite(s): {unknown}; known: {list(SUITES)}")
        return 2
    baseline = json.loads(a.baseline.read_text()) if a.baseline.exists() else {}
    rows, missing = [], []
    for s in expect:
        path = a.report_dir / SUITES[s][0]
        if not path.exists():
            missing.append(s)
            continue
        rows.append(compare(extract(s, json.loads(path.read_text())), baseline))
    text = render(rows, missing)
    print(text)
    if a.summary:
        with a.summary.open("a") as fh:
            fh.write(text)
    if a.out:
        a.out.write_text(json.dumps({"rows": rows, "missing": missing}, indent=2))
    failed = missing or any(r["status"] in ("regressed", "empty") for r in rows)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
