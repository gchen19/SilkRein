#!/usr/bin/env python
"""Offline reports over the eval run history (SR-527 coverage, SR-529 trend + ratchet).

Four views, none of which launch an agent or cost a cent:

* ``--coverage`` — **tool-surface coverage** (SR-527). Unions the tools named in
  scenario rubrics, the tools actually called in recorded transcripts, and the
  tools the server actually executed (an optional ``KICAD_MCP_CALL_LOG``
  JSONL), against the *live* ``tools/list`` of the server in this checkout, and
  prints the per-capability-group table. The headline number in SR-518 ("10 of
  148 tools graded") was hand-computed by grepping rubrics against a live
  handshake; this makes it a command.
* ``--trend`` — pass-rate / per-layer verdicts per scenario x model x git rev
  across every recorded run.
* ``--layout`` — the board placement / routing columns each scorecard records
  (SR-3257, ``layout_columns.py``). Recorded only; no exit code reads them.
* ``--ratchet`` — every run compared against the tracked never-regress floors
  in ``evals/floors.json``, with a **regression distinguished from a plain
  failure** and the sample count shown.

Usage::

    kicad_mcp/.venv/bin/python evals/report.py --coverage
    kicad_mcp/.venv/bin/python evals/report.py            # trend + ratchet
    kicad_mcp/.venv/bin/python evals/report.py --ratchet --propose-floors

Exit codes (``--ratchet``; the other views always exit 0 unless they can't
read their inputs):

===  ==========================================================================
 0   no run graded below its floor
 1   **confirmed** regression — two or more sub-floor runs for the same layer
 3   **unconfirmed** regression — exactly one sub-floor run. One agent run is
     one sample of a stochastic process, so a single sub-floor result is
     evidence, not proof; it gets its own exit code precisely so it is neither
     ignored nor mistaken for a settled fact. Confirm with another run.
 2   infra error (missing/unreadable inputs)
===  ==========================================================================

Why the coverage denominator is not 148
---------------------------------------
The ``interactive_ipc`` group needs a board open in KiCad's PCB Editor and the
eval driver runs ``claude -p`` headless, so those tools are not merely
uncovered — they are unrepresentable in the harness as designed (SR-528). They
are excluded from the denominator **by name**, and the report says so, loudly,
every time it runs. A coverage percentage that quietly drops 11% of the
surface is exactly the dishonesty that decision exists to prevent.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent
GROUPS_FILE = EVALS_DIR / "tool_groups.json"
FLOORS_FILE = EVALS_DIR / "floors.json"

# Verdict ordering for the ratchet. "absent" is a layer the scenario no longer
# grades at all — worse than a fail for ratchet purposes in the sense that the
# evidence disappeared, but a *different* fact, so it is reported separately.
_RANK = {"absent": 0, "fail": 1, "pass": 2}


# --- live tool surface -------------------------------------------------------
def live_tools(tools_json: Path | None = None) -> list[str]:
    """Every tool name the server in THIS checkout registers.

    In-process (``mcp.list_tools()``) rather than a stdio handshake: same
    answer, no subprocess, and it keeps the report runnable offline. The
    openEMS sub-surface registers through the same ``FastMCP`` instance, so
    both servers' tools are included.

    ``--tools-json`` overrides with a recorded list, for reporting against a
    surface other than the working tree's.
    """
    if tools_json is not None:
        data = json.loads(Path(tools_json).read_text())
        names = data.get("tools", data) if isinstance(data, dict) else data
        return sorted(n["name"] if isinstance(n, dict) else str(n) for n in names)

    import asyncio

    sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    from kicad_mcp.server import mcp  # noqa: PLC0415 — deliberately lazy/heavy

    return sorted(t.name for t in asyncio.run(mcp.list_tools()))


def load_groups() -> dict:
    return json.loads(GROUPS_FILE.read_text())


def partition_drift(tools: list[str] | None = None,
                    groups: dict | None = None) -> dict:
    """How ``tool_groups.json`` fails to partition the live tool surface.

    Returns ``{"unmapped": [...], "stale": [...], "duplicates": [...]}`` —
    empty lists everywhere means the map covers every live tool exactly once.

    * ``unmapped`` — live tools no group claims. These are the SR-719 case: a new
      tool nobody classified, which would otherwise land in ``(ungrouped)`` and
      quietly deflate every coverage percentage.
    * ``stale`` — mapped names that no longer exist (a rename left the old one).
    * ``duplicates`` — ``(tool, first_group, second_group)`` claimed twice,
      which inflates one group's denominator.

    Shared by the pytest drift guard and the always-run CI canary so the two
    can never disagree about what "in sync" means (SR-719, SR-703).
    """
    tools = live_tools() if tools is None else tools
    groups = load_groups() if groups is None else groups
    mapped: dict[str, str] = {}
    duplicates: list[tuple[str, str, str]] = []
    for key, g in groups["groups"].items():
        for t in g["tools"]:
            if t in mapped:
                duplicates.append((t, mapped[t], key))
            mapped[t] = key
    live = set(tools)
    return {
        "unmapped": sorted(live - set(mapped)),
        "stale": sorted(set(mapped) - live),
        "duplicates": sorted(duplicates),
    }


def format_partition_drift(drift: dict) -> str:
    """A paste-ready explanation of ``partition_drift`` output.

    SR-719's complaint was that fixing this is "90 % find out what's missing,
    10 % edit" — a bare list-equality assertion says only that two long sorted
    lists differ. This names each tool and prints the JSON fragment to paste
    into ``tool_groups.json``, so the fix is mechanical.
    """
    lines: list[str] = []
    if drift["unmapped"]:
        lines.append(
            f"{len(drift['unmapped'])} live tool(s) are in NO group — add each "
            f"to the group that describes it in evals/tool_groups.json:")
        snippet = ",\n".join(f'    "{t}"' for t in drift["unmapped"])
        lines.append(f'  "tools": [\n{snippet}\n  ]')
    if drift["stale"]:
        lines.append(
            f"{len(drift['stale'])} mapped name(s) no longer exist (renamed or "
            f"removed) — delete them: {', '.join(drift['stale'])}")
    for tool, first, second in drift["duplicates"]:
        lines.append(f"'{tool}' is claimed by BOTH '{first}' and '{second}'")
    return "\n".join(lines) or "tool_groups.json partitions the live surface."


# --- what the suite names, calls, and executes -------------------------------
def rubric_tools(scenarios_dir: Path, universe: set[str]) -> dict[str, set[str]]:
    """tool -> {scenario ids whose rubric names it}.

    Deliberately generic: every string anywhere in a scenario's ``rubric`` that
    is exactly a live tool name counts. That is the same thing SR-518 measured by
    grepping, and it keeps working when a future layer names tools under a key
    this function has never heard of (``must_call``, ``ordered_before``, an
    oracle list). The universe filter is what keeps it from matching prose.
    """
    hits: dict[str, set[str]] = {}

    def walk(node, sid: str) -> None:
        if isinstance(node, str):
            if node in universe:
                hits.setdefault(node, set()).add(sid)
        elif isinstance(node, dict):
            for v in node.values():
                walk(v, sid)
        elif isinstance(node, (list, tuple)):
            for v in node:
                walk(v, sid)

    for path in sorted(scenarios_dir.glob("*.json")):
        spec = json.loads(path.read_text())
        walk(spec.get("rubric", {}), spec.get("id", path.stem))
    return hits


def transcript_tools(run_dirs: list[Path]) -> dict[str, set[str]]:
    """tool -> {run labels in whose transcript the model called it}.

    The MCP prefix (``mcp__kicad__build_project``) is stripped so names match
    the way the server registers them.
    """
    hits: dict[str, set[str]] = {}
    for run in run_dirs:
        transcript = run / "transcript.jsonl"
        if not transcript.is_file():
            continue
        label = f"{run.parent.name}/{run.name}"
        for line in transcript.read_text(errors="replace").splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") != "assistant":
                continue
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    short = str(block.get("name", "")).rsplit("__", 1)[-1]
                    if short:
                        hits.setdefault(short, set()).add(label)
    return hits


def call_log_tools(paths: list[Path]) -> dict[str, set[str]]:
    """tool -> {call-log file names in which the SERVER executed it} (SR-527).

    The cross-check that makes the pair worth having: a transcript records what
    the model *intended* to call, this records what actually ran. A tool that
    appears here and not there was called outside the harness (an interactive
    session); one that appears there and not here never reached the server.
    """
    sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    from kicad_mcp.call_log import read_log  # noqa: PLC0415

    hits: dict[str, set[str]] = {}
    for path in paths:
        for rec in read_log(path):
            hits.setdefault(str(rec["tool"]), set()).add(path.name)
    return hits


# --- run history -------------------------------------------------------------
def find_runs(dirs: list[Path]) -> list[Path]:
    """Every run directory (anything holding a ``scorecard.json``), sorted by
    its UTC stamp — which is the directory name's leading field."""
    runs: list[Path] = []
    for root in dirs:
        if not root.is_dir():
            continue
        runs += [p.parent for p in root.glob("*/*/scorecard.json")]
    return sorted(runs, key=lambda p: (p.name, p.parent.name))


def load_run(run: Path) -> dict:
    def _read(name: str) -> dict:
        try:
            return json.loads((run / name).read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    card, meta = _read("scorecard.json"), _read("meta.json")
    layers = {k: ("pass" if v.get("pass") else "fail")
              for k, v in (card.get("layers") or {}).items()}
    result = meta.get("agent_result") or {}
    return {
        "run": run,
        "label": run.name,
        "scenario": card.get("scenario") or meta.get("scenario") or run.parent.name,
        "model": meta.get("model", "?"),
        "rev": meta.get("repo_rev", "?"),
        "started": meta.get("started_utc", run.name.split("_")[0]),
        "pass": bool(card.get("pass")),
        "layers": layers,
        "turns": result.get("num_turns"),
        "cost_usd": result.get("total_cost_usd"),
        "tracked": "examples" in run.parts,
        # SR-3257: the board-quality columns. Recorded only: not a layer, so the
        # verdicts above and the floors ratchet never read it.
        "layout": card.get("layout"),
        # #117: the box, not the model, may be what this run measured.
        "infra_suspect": ((card.get("harness") or {}).get("infra_suspect")
                          or {}).get("reasons") or [],
    }


# --- coverage ----------------------------------------------------------------
def coverage(tools: list[str], groups: dict, named: dict[str, set[str]],
             called: dict[str, set[str]], executed: dict[str, set[str]]) -> dict:
    by_tool = {t: key for key, g in groups["groups"].items() for t in g["tools"]}
    excluded_keys = [k for k, g in groups["groups"].items() if g.get("excluded")]

    ungrouped = sorted(t for t in tools if t not in by_tool)
    stale = sorted(t for t in by_tool if t not in tools)

    rows = []
    for key, g in groups["groups"].items():
        present = [t for t in g["tools"] if t in tools]
        rows.append({
            "group": key,
            "label": g["label"],
            "excluded": bool(g.get("excluded")),
            "exclusion_reason": g.get("exclusion_reason"),
            "tools": len(present),
            "named": sorted(t for t in present if t in named),
            "called": sorted(t for t in present if t in called),
            "executed": sorted(t for t in present if t in executed),
            "scenarios": sorted({s for t in present for s in named.get(t, ())}),
        })
    if ungrouped:
        rows.append({
            "group": "(ungrouped)", "label": "NOT IN tool_groups.json",
            "excluded": False, "exclusion_reason": None,
            "tools": len(ungrouped),
            "named": sorted(t for t in ungrouped if t in named),
            "called": sorted(t for t in ungrouped if t in called),
            "executed": sorted(t for t in ungrouped if t in executed),
            "scenarios": [],
        })

    denom = [t for t in tools if by_tool.get(t) not in excluded_keys]
    excl_tools = sorted(t for t in tools if by_tool.get(t) in excluded_keys)
    return {
        "live_tools": len(tools),
        "excluded_groups": [
            {"group": k, "label": groups["groups"][k]["label"],
             "tools": sorted(t for t in groups["groups"][k]["tools"] if t in tools),
             "reason": groups["groups"][k].get("exclusion_reason")}
            for k in excluded_keys],
        "excluded_tools": len(excl_tools),
        "denominator": len(denom),
        "named": sorted(t for t in denom if t in named),
        "called": sorted(t for t in denom if t in called),
        "executed": sorted(t for t in denom if t in executed),
        "uncovered": sorted(t for t in denom
                            if t not in named and t not in called
                            and t not in executed),
        "groups": rows,
        "ungrouped": ungrouped,
        "stale_map_entries": stale,
    }


def _pct(n: int, d: int) -> str:
    return f"{100.0 * n / d:5.1f}%" if d else "    -"


def print_coverage(cov: dict, *, sources: dict) -> None:
    print("=" * 86)
    print("TOOL-SURFACE COVERAGE")
    print("=" * 86)
    for ex in cov["excluded_groups"]:
        print(f"EXCLUDED from the denominator by name: group '{ex['group']}' "
              f"({ex['label']}), {len(ex['tools'])} tools")
        print(f"  reason: {ex['reason']}")
        print(f"  tools:  {', '.join(ex['tools'])}")
    print(f"\nlive tools {cov['live_tools']}  -  excluded {cov['excluded_tools']}"
          f"  =  denominator {cov['denominator']}")
    print(f"sources: {sources['scenarios']} scenario rubrics, "
          f"{sources['runs']} recorded runs, {sources['call_logs']} call log(s)")
    d = cov["denominator"]
    print(f"\n  graded   (named in a scenario rubric) : "
          f"{len(cov['named']):3d} / {d}  {_pct(len(cov['named']), d)}")
    print(f"  called   (tool_use in a transcript)   : "
          f"{len(cov['called']):3d} / {d}  {_pct(len(cov['called']), d)}")
    print(f"  executed (server call log)            : "
          f"{len(cov['executed']):3d} / {d}  {_pct(len(cov['executed']), d)}")
    union = sorted(set(cov["named"]) | set(cov["called"]) | set(cov["executed"]))
    print(f"  any of the three                      : "
          f"{len(union):3d} / {d}  {_pct(len(union), d)}")

    print(f"\n{'group':18s} {'tools':>5s} {'graded':>6s} {'called':>6s} "
          f"{'exec':>4s} {'uncov':>5s}  scenarios")
    print("-" * 86)
    for r in cov["groups"]:
        cov_n = len(set(r["named"]) | set(r["called"]) | set(r["executed"]))
        mark = " (EXCLUDED)" if r["excluded"] else ""
        scen = ",".join(r["scenarios"]) or "-"
        print(f"{r['group']:18s} {r['tools']:5d} {len(r['named']):6d} "
              f"{len(r['called']):6d} {len(r['executed']):4d} "
              f"{r['tools'] - cov_n:5d}  {scen}{mark}")
    print("-" * 86)
    zero = [r["group"] for r in cov["groups"]
            if not r["excluded"] and not r["scenarios"]]
    if zero:
        print(f"groups with NO scenario touching them ({len(zero)}): "
              f"{', '.join(zero)}")
    if cov["ungrouped"]:
        print(f"\nWARNING: {len(cov['ungrouped'])} live tool(s) missing from "
              f"tool_groups.json (counted, but ungrouped — add them): "
              f"{', '.join(cov['ungrouped'])}")
    if cov["stale_map_entries"]:
        print(f"WARNING: {len(cov['stale_map_entries'])} tool_groups.json "
              f"entries no longer exist on the server: "
              f"{', '.join(cov['stale_map_entries'])}")


# --- trend -------------------------------------------------------------------
def _print_infra_suspects(runs: list[dict]) -> None:
    """#117: name the runs a loaded box may have decided. The pass rate below
    still counts them; a suspect FAIL is a run to repeat, not a tool failure."""
    suspect = [r for r in runs if r.get("infra_suspect")]
    if not suspect:
        return
    failed = sum(1 for r in suspect if not r["pass"])
    print(f"{len(suspect)} infra-suspect run(s) (marked !infra), {failed} of them "
          f"FAIL — repeat those before reading them as tool failures:")
    for r in suspect:
        print(f"  {r['scenario']} {r['label']}: {'; '.join(r['infra_suspect'])}")


def print_trend(runs: list[dict]) -> None:
    print("=" * 86)
    print("TREND — every recorded run, oldest first")
    print("=" * 86)
    if not runs:
        print("(no runs found)")
        return
    layers = sorted({k for r in runs for k in r["layers"]})
    print(f"{'scenario':22s} {'model':8s} {'rev':10s} {'started':17s} "
          f"{'verdict':7s} {'turns':>5s} {'cost':>7s}  layers")
    print("-" * 86)
    for r in runs:
        cost = f"${r['cost_usd']:.2f}" if isinstance(r["cost_usd"], (int, float)) else "-"
        det = " ".join(f"{k}={'P' if r['layers'][k] == 'pass' else 'F'}"
                       for k in layers if k in r["layers"])
        src = "" if r["tracked"] else " *"
        src += " !infra" if r.get("infra_suspect") else ""
        print(f"{r['scenario']:22s} {r['model']:8s} {r['rev']:10s} "
              f"{r['started']:17s} {'PASS' if r['pass'] else 'FAIL':7s} "
              f"{str(r['turns'] or '-'):>5s} {cost:>7s}  {det}{src}")
    print("-" * 86)
    tracked = sum(1 for r in runs if r["tracked"])
    print(f"{len(runs)} run(s): {tracked} tracked under examples/, "
          f"{len(runs) - tracked} local (marked *, gitignored)")
    _print_infra_suspects(runs)
    per: dict[tuple, list[dict]] = {}
    for r in runs:
        per.setdefault((r["scenario"], r["model"]), []).append(r)
    print(f"\n{'scenario x model':34s} {'runs':>5s} {'pass':>5s} {'rate':>6s}")
    for (scenario, model), group in sorted(per.items()):
        ok = sum(1 for r in group if r["pass"])
        print(f"{scenario + ' x ' + model:34s} {len(group):5d} {ok:5d} "
              f"{_pct(ok, len(group))}")


# --- layout columns (SR-3257) --------------------------------------------------
def print_layout(runs: list[dict]) -> None:
    """The SR-2546 layout rulers per run. Recorded, never gating: a column here
    describes a board, it does not rank two (see the README)."""
    import layout_columns  # noqa: PLC0415

    print("=" * 86)
    print("LAYOUT — board placement / routing columns (recorded, gate: false)")
    print("=" * 86)
    have = [r for r in runs if r.get("layout")]
    if not have:
        print("(no run carries a layout section — graded before SR-3257, or no board)")
        return
    print(layout_columns.table(
        [(f"{r['scenario']} {r['model']} {r['started']} {'PASS' if r['pass'] else 'FAIL'}",
          r["layout"]) for r in have]))
    print("-" * 86)
    print(layout_columns.legend())
    bad = {r["label"]: r["layout"]["errors"] for r in have if r["layout"].get("errors")}
    for label, errs in bad.items():
        for ruler, why in errs.items():
            print(f"ruler error  {label}  {ruler}: {why}")
    print(f"{len(have)} of {len(runs)} run(s) carry the section")


# --- ratchet -----------------------------------------------------------------
def load_floors() -> dict:
    return json.loads(FLOORS_FILE.read_text())


def check_floors(runs: list[dict], floors: dict) -> dict:
    """Compare every run against the tracked floor for its scenario x layer.

    A run below the floor is a **regression**, reported distinctly from a plain
    failure: a fail on a layer that never passed is a known-red, while a fail on
    a layer that has passed before is new information about a change.

    Sample counting is the point of the whole design (SR-529 / program doc §7).
    One agent run is one sample of a stochastic process, so a lone sub-floor run
    is reported ``REGRESSION (1 sample)`` and left unconfirmed until a second
    run agrees. Nothing here mutates ``floors.json`` — raising the floor is a
    reviewed commit, never a side effect of a run.
    """
    findings: dict[str, dict] = {}
    raises: list[dict] = []
    fl = floors.get("floors", {})
    for r in runs:
        scen_floor = (fl.get(r["scenario"]) or {}).get("layers") or {}
        for layer, floor in scen_floor.items():
            want = floor.get("verdict", "pass")
            got = r["layers"].get(layer, "absent")
            if _RANK.get(got, 0) < _RANK.get(want, 2):
                key = f"{r['scenario']}::{layer}"
                f = findings.setdefault(key, {
                    "scenario": r["scenario"], "layer": layer,
                    "floor": want, "floor_rev": floor.get("rev"),
                    "floor_run": floor.get("run"), "samples": []})
                f["samples"].append({
                    "run": r["label"], "model": r["model"], "rev": r["rev"],
                    "verdict": got})
        # A layer the floor doesn't mention yet, passing, is a ratchet raise
        # *candidate* — surfaced, never applied.
        for layer, got in r["layers"].items():
            if got == "pass" and layer not in scen_floor:
                raises.append({"scenario": r["scenario"], "layer": layer,
                               "verdict": got, "rev": r["rev"],
                               "model": r["model"], "run": r["label"]})
    confirmed = [f for f in findings.values() if len(f["samples"]) >= 2]
    unconfirmed = [f for f in findings.values() if len(f["samples"]) == 1]
    return {"confirmed": confirmed, "unconfirmed": unconfirmed,
            "raise_candidates": raises,
            "floors_checked": sum(len((v.get("layers") or {})) for v in fl.values()),
            "scenarios_with_floors": sorted(fl)}


def print_ratchet(res: dict, runs: list[dict]) -> None:
    print("=" * 86)
    print("NEVER-REGRESS RATCHET — runs vs evals/floors.json")
    print("=" * 86)
    print(f"{res['floors_checked']} floor(s) across "
          f"{len(res['scenarios_with_floors'])} scenario(s): "
          f"{', '.join(res['scenarios_with_floors']) or '-'}")
    print(f"{len(runs)} run(s) compared\n")
    if not res["confirmed"] and not res["unconfirmed"]:
        print("OK — no run graded below its floor.")
    for f in res["confirmed"]:
        n = len(f["samples"])
        print(f"REGRESSION ({n} samples) — CONFIRMED  {f['scenario']} / "
              f"{f['layer']}: floor {f['floor']} (set at {f['floor_rev']}), "
              f"now:")
        for s in f["samples"]:
            print(f"    {s['verdict']:6s}  {s['run']}  ({s['model']} @ {s['rev']})")
    for f in res["unconfirmed"]:
        s = f["samples"][0]
        print(f"REGRESSION (1 sample) — UNCONFIRMED  {f['scenario']} / "
              f"{f['layer']}: floor {f['floor']} (set at {f['floor_rev']}), "
              f"got {s['verdict']} in {s['run']} ({s['model']} @ {s['rev']})")
        print("    One agent run is one sample of a stochastic process. This "
              "is evidence, not proof —")
        print("    re-run the scenario; two sub-floor samples make it real.")
    if res["raise_candidates"]:
        seen = {(c["scenario"], c["layer"]) for c in res["raise_candidates"]}
        print(f"\n{len(seen)} layer(s) passing with no floor recorded — "
              f"ratchet-raise candidates (review and commit deliberately, "
              f"`--propose-floors`):")
        for scenario, layer in sorted(seen):
            print(f"    {scenario} / {layer}")


def propose_floors(runs: list[dict], floors: dict) -> dict:
    """The floors.json that the observed best-ever verdicts would justify.

    Printed, never written. ``floors.json`` is a tracked, reviewed artifact:
    auto-promoting a floor from a run would let one lucky sample raise a bar
    that every later run has to clear.
    """
    out = json.loads(json.dumps(floors))
    fl = out.setdefault("floors", {})
    for r in runs:
        scen = fl.setdefault(r["scenario"], {}).setdefault("layers", {})
        for layer, verdict in r["layers"].items():
            if verdict != "pass":
                continue
            if layer in scen and _RANK.get(scen[layer].get("verdict"), 0) >= 2:
                continue
            scen[layer] = {"verdict": "pass", "rev": r["rev"],
                           "model": r["model"], "run": r["label"]}
    return out


# --- cli ---------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--coverage", action="store_true",
                    help="tool-surface coverage report (SR-527)")
    ap.add_argument("--trend", action="store_true",
                    help="per-run / per-scenario trend table (SR-529)")
    ap.add_argument("--ratchet", action="store_true",
                    help="compare runs against evals/floors.json (SR-529)")
    ap.add_argument("--layout", action="store_true",
                    help="board placement / routing columns per run (SR-3257; "
                         "recorded, never gating). Also printed with --trend")
    ap.add_argument("--runs-dir", type=Path, default=EVALS_DIR / "runs")
    ap.add_argument("--examples-dir", type=Path, default=EVALS_DIR / "examples")
    ap.add_argument("--scenarios-dir", type=Path, default=EVALS_DIR / "scenarios")
    ap.add_argument("--call-log", type=Path, action="append", default=[],
                    help="a KICAD_MCP_CALL_LOG JSONL to fold into coverage "
                         "(repeatable)")
    ap.add_argument("--tools-json", type=Path, default=None,
                    help="recorded tools/list instead of handshaking this "
                         "checkout's server in-process")
    ap.add_argument("--propose-floors", action="store_true",
                    help="print the floors.json the observed runs would "
                         "justify (never writes — raising a floor is a "
                         "reviewed commit)")
    ap.add_argument("--json", action="store_true", help="machine-readable dump")
    ap.add_argument("--check-tool-groups", action="store_true",
                    help="exit non-zero if tool_groups.json does not cover the "
                         "live tool surface exactly once (the always-run CI "
                         "canary; ~1 s, no runs needed)")
    a = ap.parse_args()

    # Standalone drift gate: deliberately BEFORE the run-loading below, because
    # it must work with no eval runs on disk — that is what lets it ride the
    # collection-sanity step on every push instead of a 67-minute affected job.
    if a.check_tool_groups:
        try:
            drift = partition_drift(live_tools(a.tools_json), load_groups())
        except Exception as exc:  # noqa: BLE001 — infra, report don't traceback
            print(f"infra: cannot read the tool surface: "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        if any(drift.values()):
            print("tool_groups.json is out of sync with the live tool surface "
                  "(see SR-719):", file=sys.stderr)
            print(format_partition_drift(drift), file=sys.stderr)
            return 1
        print(f"tool_groups.json covers all {len(live_tools(a.tools_json))} "
              f"live tools exactly once.")
        return 0

    want_cov = a.coverage
    only = a.coverage or a.ratchet or a.propose_floors or a.layout
    want_trend = a.trend or not only
    want_ratchet = a.ratchet or not (a.coverage or a.trend or a.propose_floors
                                     or a.layout)
    want_layout = a.layout or want_trend

    run_dirs = find_runs([a.examples_dir, a.runs_dir])
    runs = [load_run(p) for p in run_dirs]
    out: dict = {}
    rc = 0

    if want_cov:
        try:
            tools = live_tools(a.tools_json)
            groups = load_groups()
        except Exception as exc:  # noqa: BLE001 — infra, report don't traceback
            print(f"infra: cannot read the tool surface: "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        universe = set(tools)
        named = rubric_tools(a.scenarios_dir, universe)
        called = transcript_tools(run_dirs)
        # Runs made by run_scenario.py drop their server-side call log in the
        # run dir; fold those in automatically so the transcript/server
        # cross-check needs no extra flag.
        logs = list(a.call_log) + [p / "calls.jsonl" for p in run_dirs
                                   if (p / "calls.jsonl").is_file()]
        executed = call_log_tools(logs) if logs else {}
        cov = coverage(tools, groups, named, called, executed)
        out["coverage"] = cov
        if not a.json:
            print_coverage(cov, sources={
                "scenarios": len(list(a.scenarios_dir.glob("*.json"))),
                "runs": len(run_dirs), "call_logs": len(logs)})

    if want_trend:
        out["trend"] = [{k: v for k, v in r.items() if k != "run"} for r in runs]
        if not a.json:
            if want_cov:
                print()
            print_trend(runs)

    if want_layout and not a.json and (a.layout or any(r.get("layout") for r in runs)):
        print()
        print_layout(runs)

    if want_ratchet or a.propose_floors:
        try:
            floors = load_floors()
        except (OSError, json.JSONDecodeError) as exc:
            print(f"infra: cannot read {FLOORS_FILE}: {exc}", file=sys.stderr)
            return 2
        res = check_floors(runs, floors)
        out["ratchet"] = res
        if want_ratchet and not a.json:
            if want_cov or want_trend:
                print()
            print_ratchet(res, runs)
        if res["confirmed"]:
            rc = 1
        elif res["unconfirmed"]:
            rc = 3
        if a.propose_floors:
            proposed = propose_floors(runs, floors)
            if a.json:
                out["proposed_floors"] = proposed
            else:
                print("\n--- proposed floors.json (review, then commit) ---")
                print(json.dumps(proposed, indent=2))

    if a.json:
        print(json.dumps(out, indent=2, default=str))
    return rc


if __name__ == "__main__":
    sys.exit(main())
