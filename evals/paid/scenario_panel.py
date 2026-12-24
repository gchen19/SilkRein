#!/usr/bin/env python
"""Scenario panel (SR-3143): an agent drives the MCP tools to a real KiCad deliverable.

Runs a fixed panel of ``evals/scenarios/*.json`` through the existing headless
driver (``evals/run_scenario.py``: ``claude -p`` against the kicad_mcp server,
graded by ``evals/grade.py``), ``--trials`` times each, and pools the verdicts
into one report for ``evals/paid/paid_report.py``. Nothing here re-grades: a run
passes when its scorecard passes, and the scorecard's layers are deterministic
checks on the files the agent left (ERC/DRC JSON, netlist partition against a
golden, board constraints, the tool-call trace), not a model's opinion.

A run that exits 2 is a harness fault (a permission wall, Freerouting busy, no
server): it is counted as ``infra`` and left out of the rate, because it
measured the harness, not the agent. A panel with no graded run fails the gate
in ``paid_report.py``.

Billing: under ``ANTHROPIC_API_KEY`` each run bills the key. Each turn's
``total_cost_usd`` is Claude Code's own estimate, read from ``meta.json``; a
turn the driver killed reports none, so its transcript usage is priced instead
and the row says ``cost_estimated`` (#209).
``--max-usd`` is a hard cap (SR-3265), held three ways: runs go cheapest first,
so the cap cuts the expensive tail rather than the cheap scenarios; a run whose
estimate (``estimate_usd``: the most it has cost before) would not fit in what
is left is skipped and listed in the report; and what is left is passed to the
run as the agent session's own ``--max-budget-usd``, so a run that costs more
than its estimate is stopped by the CLI instead of carrying the panel past the
cap. The CLI checks between model calls, so the overshoot left is at most one
model call, not a whole run.

    kicad_mcp/.venv/bin/python evals/paid/scenario_panel.py --dry-run
    kicad_mcp/.venv/bin/python evals/paid/scenario_panel.py --model sonnet \
        --trials 1 --max-usd 15
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALS = HERE.parent
sys.path.insert(0, str(HERE))

from claude_models import resolve_model  # noqa: E402

# Four scenarios that need no vendor API keys and no openEMS, and between them
# cover spec -> bundle, requirement -> values -> bundle, seeded repair, and
# fab release. ~$0.8-2.3 each on record (evals/README.md); see PANEL_NOTES.
PANEL = ["ne555_pwm_tht", "rc_filter_masked", "rf_layout_rules", "fab_release_jlcpcb"]
PANEL_NOTES = {
    "ne555_pwm_tht": "spec in prose -> full THT project; netlist vs golden, ERC/DRC, legibility",
    "rc_filter_masked": "requirement -> component values -> project; filter response checked",
    "rf_layout_rules": "seeded board; find and fix the antenna layout; SI + repair delta",
    "fab_release_jlcpcb": "seeded routed board -> JLCPCB-ready fab package",
}
# SR-3209: every design scenario that needs no openEMS solve (the antenna_ifa_* set) and
# no metered datasheet extraction (part_from_datasheet). Per-scenario
# timeout_s sums to ~11.8 h for one trial, so the CI job allows 12 h.
WIDE = PANEL + ["ldo_breakout", "buck_5v_2a", "mcu_blink_swd", "repair_drc",
                "ne555_sourced", "oos_reroute", "connector_constrained",
                "connector_elicited", "soc_bringup_straps", "usb_hs_si",
                "enclosure_fit", "respin_change_request"]
# #598: choosing a part from a recorded search; nothing is built, no KiCad needed.
PART_CHOICE = ["part_choice_opamp_1v8", "part_choice_opamp_5v", "part_choice_ldo_heat",
               "part_choice_ldo_stock"]
NAMED_PANELS = {"panel": PANEL, "wide": WIDE, "part_choice": PART_CHOICE}
EST_USD_PER_RUN = {"claude-haiku-5-5": 0.5, "claude-sonnet-5-5": 2.5,
                   "claude-opus-5-5": 5.0, "claude-fable-5-2": 10.0}


def panel_key(scenarios: list[str], trials: int) -> str:
    """What a baseline compares against: a different panel is not comparable."""
    return f"trials={trials};" + ",".join(sorted(scenarios))


def resolve_scenarios(spec: str) -> list[str]:
    """``panel``, ``wide``, ``part_choice`` or a comma list of scenario ids (SR-3209)."""
    spec = spec.strip()
    if spec in NAMED_PANELS:
        return list(NAMED_PANELS[spec])
    return [s.strip() for s in spec.split(",") if s.strip()]


def layout_cells(section: dict | None) -> dict | None:
    """The printed layout columns of a scorecard's ``layout`` section, plus the
    rulers that raised; None when the run delivered no board."""
    if not section:
        return None
    sys.path.insert(0, str(EVALS))
    import layout_columns  # noqa: PLC0415

    return {**layout_columns.cells(section), "errors": sorted(section.get("errors") or {})}


def _file_estimate(scenario: str, model: str) -> float | None:
    """The scenario file's ``est_usd`` for ``model`` (a number means any model)."""
    path = EVALS / "scenarios" / f"{scenario}.json"
    if not path.exists():
        return None
    est = json.loads(path.read_text()).get("est_usd")
    if isinstance(est, dict):
        est = est.get(model)
    return float(est) if isinstance(est, (int, float)) else None


def _recorded_cost(scenario: str, model: str, runs_dir: Path) -> float | None:
    """The cost of the last run of ``scenario`` on ``model`` under ``runs_dir``."""
    for meta_path in sorted(runs_dir.glob(f"*/{scenario}.t*/*/*/meta.json"),
                            reverse=True):
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        cost = (meta.get("turn_totals") or {}).get("total_cost_usd")
        if meta.get("model") == model and cost is not None:
            return float(cost)
    return None


def estimate_usd(scenario: str, model: str, runs_dir: Path) -> tuple[float, str]:
    """What one run of ``scenario`` is expected to cost, and where that came from.

    The larger of the scenario file's ``est_usd`` and the last recorded run
    (SR-3265): run-to-run cost moves by half again (usb_hs_si on Opus, $8.68 then
    $11.55), so the estimate leans high. With neither, the per-model default.
    """
    found = {k: v for k, v in (("scenario file", _file_estimate(scenario, model)),
                               ("last run", _recorded_cost(scenario, model, runs_dir)))
             if v is not None}
    if not found:
        return EST_USD_PER_RUN.get(model, 5.0), "model default"
    source = max(found, key=found.get)
    return found[source], source


def plan_runs(scenarios: list[str], trials: int,
              estimates: dict[str, float]) -> list[tuple[int, str]]:
    """``(trial, scenario)`` in run order: cheapest first within each trial (SR-3265)."""
    order = sorted(scenarios, key=lambda s: (estimates[s], scenarios.index(s)))
    return [(trial, s) for trial in range(trials) for s in order]


def read_run(run_root: Path) -> dict:
    """The one run directory ``run_scenario.py`` left under ``run_root``."""
    metas = sorted(run_root.glob("*/*/meta.json"))
    if not metas:
        return {"verdict": "infra", "cost_usd": None, "why": "no run directory"}
    meta = json.loads(metas[-1].read_text())
    card_path = metas[-1].with_name("scorecard.json")
    card = json.loads(card_path.read_text()) if card_path.exists() else {}
    layers = {k: bool(v.get("pass")) if isinstance(v, dict) else bool(v)
              for k, v in (card.get("layers") or {}).items()}
    harness_ok = (meta.get("harness") or {}).get("pass", True)
    verdict = "infra" if not harness_ok else ("pass" if card.get("pass") else "fail")
    # SR-3265: a run the panel's dollar cap stopped measured the cap, not the
    # agent, so it is left out of the rate like any other harness fault.
    budget_hit = bool((meta.get("budget") or {}).get("hit"))
    if budget_hit:
        verdict = "infra"
    return {"verdict": verdict, "layers": layers, "run_dir": str(metas[-1].parent),
            # #518: what the CLI ran; the panel's own `model` may be an alias.
            "model_reported": (meta.get("model_reported") or {}).get("session"),
            # SR-3257: the board-quality columns, recorded; no verdict reads them.
            "layout": layout_cells(card.get("layout")),
            "budget_hit": budget_hit,
            "cost_usd": (meta.get("turn_totals") or {}).get("total_cost_usd"),
            # #209: a timed-out run's cost is priced from its transcript.
            "cost_estimated": bool((meta.get("turn_totals") or {}).get("cost_estimated")),
            "num_turns": (meta.get("turn_totals") or {}).get("num_turns"),
            "wall_s": meta.get("wall_s")}


def run_one(scenario: str, model: str, run_root: Path,
            max_budget_usd: float | None = None) -> dict:
    run_root.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(EVALS / "run_scenario.py"),
           str(EVALS / "scenarios" / f"{scenario}.json"),
           "--model", model, "--runs-dir", str(run_root)]
    if max_budget_usd is not None:
        cmd += ["--max-budget-usd", f"{max_budget_usd:.4f}"]
    rc = subprocess.run(cmd, check=False).returncode
    row = read_run(run_root)
    if rc == 2:
        row["verdict"] = "infra"
    return {"scenario": scenario, "exit": rc, **row}


def summarize(rows: list[dict], model: str, scenarios: list[str], trials: int,
              partial: bool = False, skipped: list[dict] | None = None,
              max_usd: float | None = None) -> dict:
    graded = [r for r in rows if r["verdict"] != "infra"]
    passed = sum(r["verdict"] == "pass" for r in graded)
    billed = sum(r["cost_usd"] or 0.0 for r in rows)
    estimated = sum(r["cost_usd"] or 0.0 for r in rows if r.get("cost_estimated"))
    per = {s: {"pass": sum(r["verdict"] == "pass" for r in rows if r["scenario"] == s),
               "graded": sum(r["verdict"] != "infra" for r in rows if r["scenario"] == s),
               "infra": sum(r["verdict"] == "infra" for r in rows if r["scenario"] == s)}
           for s in scenarios}
    return {"suite": "scenarios", "model": model, "trials": trials,
            "panel": panel_key(scenarios, trials), "n": len(graded), "passed": passed,
            "rate": passed / len(graded) if graded else 0.0,
            "infra": len(rows) - len(graded), "partial": partial,
            "per_scenario": per, "billed_this_run_usd": round(billed, 4),
            "billed_estimated_usd": round(estimated, 4),
            "max_usd": max_usd, "skipped": list(skipped or []),
            "results": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--scenarios", default="panel",
                    help="panel, wide, part_choice, or a comma list of scenario ids")
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--runs-dir", type=Path, default=EVALS / "runs" / "paid_panel")
    ap.add_argument("--max-usd", type=float, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", type=Path, default=HERE / ".cache" / "report.scenarios.json")
    a = ap.parse_args(argv)

    model = resolve_model(a.model)
    scenarios = resolve_scenarios(a.scenarios)
    missing = [s for s in scenarios if not (EVALS / "scenarios" / f"{s}.json").exists()]
    if missing:
        print(f"no such scenario: {missing}")
        return 2
    estimates, sources = {}, {}
    for s in scenarios:
        estimates[s], sources[s] = estimate_usd(s, model, a.runs_dir)
    plan = plan_runs(scenarios, a.trials, estimates)
    est = sum(estimates[s] for _, s in plan)
    print(f"{len(plan)} runs of {model}; estimate ${est:.2f} "
          f"(Claude Code's own cost figures are read back after each run)")
    if a.dry_run:
        left = a.max_usd
        for trial, s in plan:
            fits = left is None or estimates[s] <= left
            if fits and left is not None:
                left -= estimates[s]
            print(f"  t{trial} {s}: ~${estimates[s]:.2f} ({sources[s]})"
                  + ("" if fits else " — would be skipped by --max-usd"))
        return 0
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set; nothing billed")
        return 2
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    rows, skipped, billed = [], [], 0.0
    for trial, s in plan:
        left = None if a.max_usd is None else a.max_usd - billed
        if left is not None and (left < 0.01 or estimates[s] > left):
            # SR-3265: skip, don't stop: a later (cheaper next-trial) run may fit.
            skipped.append({"scenario": s, "trial": trial,
                            "est_usd": estimates[s], "est_source": sources[s],
                            "left_usd": round(left, 4)})
            print(f"{s} t{trial}: skipped (~${estimates[s]:.2f} > "
                  f"${max(left, 0):.2f} left of --max-usd)", flush=True)
            continue
        row = run_one(s, model, a.runs_dir / stamp / f"{s}.t{trial}",
                      max_budget_usd=left)
        rows.append({**row, "trial": trial})
        billed += row["cost_usd"] or 0.0
        print(f"{s} t{trial}: {row['verdict']} (${row['cost_usd'] or 0:.2f}"
              f"{', estimated' if row.get('cost_estimated') else ''})", flush=True)
        # Written after every run (SR-3209): a job killed at its timeout still
        # leaves a report of what it billed and graded, marked partial.
        _write(a.out, summarize(rows, model, scenarios, a.trials, partial=True,
                                skipped=skipped, max_usd=a.max_usd))
    rep = summarize(rows, model, scenarios, a.trials, partial=bool(skipped),
                    skipped=skipped, max_usd=a.max_usd)
    _write(a.out, rep)
    print(f"{rep['passed']}/{rep['n']} pass, {rep['infra']} infra, "
          f"{len(skipped)} skipped by the cap, "
          f"billed ~${rep['billed_this_run_usd']:.2f}; report: {a.out}")
    return 0


def _write(path: Path, rep: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(rep, indent=2))
    tmp.replace(path)


if __name__ == "__main__":
    sys.exit(main())
