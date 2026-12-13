#!/usr/bin/env python
"""Tool-selection eval (SR-3143): does each tool's description make Claude pick it?

One Messages API call per case, with the REAL ``tools/list`` of the server
started under the case's tool profile (or the flat default surface with
``--surface full``). Graded on the first ``tool_use`` block: ``pass`` when its
name is in the case's ``accept`` list, else ``wrong`` / ``no_tool`` /
``refusal`` / ``max_tokens``. Nothing is executed; this measures routing, the
cheapest of the MCP mechanics, the way AnkusDrive's ``test_tool_selection.py``
does for its server.

Cost control:

* cases run grouped by surface, with ``cache_control`` on the last tool, so the
  tool block (18K-125K tokens) is written once per surface and read from cache
  by every later case;
* every response is cached on disk under ``evals/paid/.cache/`` (gitignored),
  keyed by a hash of the exact request, so a re-run of unchanged cases bills
  nothing. The key covers the whole tool block, so a changed description
  re-asks every case on a surface that serves that tool (its profile's cases,
  or all of them with ``--surface full``) and no other;
* ``--dry-run`` prints the estimate and calls nothing; ``--max-usd`` refuses to
  start above it and stops a run that crosses it.

    kicad_mcp/.venv/bin/python evals/paid/tool_selection.py --dry-run
    ANTHROPIC_API_KEY=... kicad_mcp/.venv/bin/python evals/paid/tool_selection.py \
        --model haiku --surface profile --max-usd 2

``--split train|heldout`` runs one side of the fixed split in ``case_split.py``
(SR-3181); every report row carries its case's split and the report a
``by_split`` block either way.

Writes ``--out`` (default ``evals/paid/.cache/report.tool_selection.<surface>.json``)
for ``evals/paid/paid_report.py``. Exit 0 when the report was written, 2 when the run
could not start (no key, over budget, server refused to start).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "kicad_mcp" / "scripts"))

from case_split import SPLITS, split_cases, split_of  # noqa: E402
from claude_models import cost_of, prices_for, resolve_model, usage_dict  # noqa: E402
from tool_selection_cases import CASES  # noqa: E402

CACHE_DIR = HERE / ".cache" / "tool_selection"
MAX_TOKENS = 2048
EST_OUTPUT_TOKENS = 200          # a tool_use block plus a sentence, per case
SYSTEM = ("You are an electronics design agent with the SilkRoute KiCad tools. "
          "Do the user's request with the tools. The paths they give exist.")
FULL = "all"


# --- the surface ------------------------------------------------------------

def surface_tools(profile: str) -> list[dict]:
    """``tools/list`` of a real server started with ``profile`` (``all`` = flat)."""
    import tool_profile_sizes  # kicad_mcp/scripts; imports nothing heavy itself

    return tool_profile_sizes.surface(None if profile == FULL else profile)["tools"]


def to_anthropic(tools: list[dict]) -> list[dict]:
    """MCP tools -> Messages API tools; cache breakpoint on the last one only."""
    out = [{"name": t["name"], "description": t.get("description") or "",
            "input_schema": t.get("inputSchema") or {"type": "object"}}
           for t in sorted(tools, key=lambda t: t["name"])]
    if out:
        out[-1] = {**out[-1], "cache_control": {"type": "ephemeral"}}
    return out


def build_request(case: dict, tools: list[dict], model: str) -> dict:
    return {"model": model, "max_tokens": MAX_TOKENS, "system": SYSTEM,
            "tools": tools, "tool_choice": {"type": "auto"},
            "messages": [{"role": "user", "content": case["prompt"]}]}


def request_key(req: dict) -> str:
    blob = json.dumps(req, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()[:32]


def approx_tokens(tools: list[dict]) -> int:
    """bytes / 4, the rule of thumb ``tool_profile_sizes.py`` reports."""
    return len(json.dumps(tools, separators=(",", ":")).encode()) // 4


# --- grading ----------------------------------------------------------------

def first_tool_use(content: list[dict]) -> str | None:
    return next((b.get("name") for b in content if b.get("type") == "tool_use"), None)


def grade(case: dict, rec: dict) -> dict:
    picked = first_tool_use(rec.get("content", []))
    stop = rec.get("stop_reason")
    if picked is not None:
        outcome = "pass" if picked in case["accept"] else "wrong"
    elif stop in ("refusal", "max_tokens"):
        outcome = stop
    else:
        outcome = "no_tool"
    return {"id": case["id"], "profile": case["profile"], "split": split_of(case["id"]),
            "outcome": outcome, "picked": picked, "accept": case["accept"]}


# --- running ----------------------------------------------------------------

def serialize(resp) -> dict:
    content = [b.model_dump(mode="json") if hasattr(b, "model_dump") else dict(b)
               for b in resp.content]
    return {"content": content, "stop_reason": resp.stop_reason,
            "usage": usage_dict(resp.usage)}


class BudgetExceededError(RuntimeError):
    """The run billed past ``--max-usd``; the cases so far are still reported."""


def run_cases(client_factory, cases: list[dict], model: str, surface: str,
              tools_for, cache_dir: Path = CACHE_DIR,
              max_usd: float | None = None) -> list[dict]:
    """Ask every case once; returns graded rows with ``usage`` and ``cached``.

    ``tools_for(profile)`` returns the MCP tool list for a surface; it is called
    once per surface. ``client_factory`` is called only on the first cache miss,
    so a fully cached run needs no key and no SDK.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    by_surface: dict[str, list[dict]] = defaultdict(list)
    for c in cases:
        by_surface[FULL if surface == "full" else c["profile"]].append(c)
    client, billed, rows = None, 0.0, []
    for prof in sorted(by_surface):
        tools = to_anthropic(tools_for(prof))
        for case in by_surface[prof]:
            req = build_request(case, tools, model)
            path = cache_dir / f"{case['id']}.{request_key(req)}.json"
            cached = path.exists()
            if cached:
                rec = json.loads(path.read_text())
            else:
                if max_usd is not None and billed >= max_usd:
                    raise BudgetExceededError(rows)
                client = client or client_factory()
                rec = serialize(client.messages.create(**req))
                path.write_text(json.dumps(rec))
                billed += cost_of(rec["usage"], model)
            rows.append({**grade(case, rec), "surface": prof, "usage": rec["usage"],
                         "cached": cached, "tools_offered": len(tools)})
    return rows


def _rate_by(rows: list[dict], key: str) -> dict:
    """``{value: {n, passed, rate}}`` grouped on ``row[key]``."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[r[key]].append(r)
    out = {}
    for k, rs in sorted(groups.items()):
        passed = sum(r["outcome"] == "pass" for r in rs)
        out[k] = {"n": len(rs), "passed": passed, "rate": round(passed / len(rs), 4)}
    return out


def summarize(rows: list[dict], model: str, surface: str, partial: bool = False,
              split: str = "all") -> dict:
    outcomes = Counter(r["outcome"] for r in rows)
    by_profile: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        by_profile[r["profile"]][r["outcome"]] += 1
    confusions = Counter(f"{r['accept'][0]} -> {r['picked'] or r['outcome']}"
                         for r in rows if r["outcome"] != "pass")
    billed = sum(cost_of(r["usage"], model) for r in rows if not r["cached"])
    return {"suite": "tool_selection", "surface": surface, "model": model,
            "n": len(rows), "passed": outcomes.get("pass", 0),
            "rate": outcomes.get("pass", 0) / len(rows) if rows else 0.0,
            "outcomes": dict(outcomes), "partial": partial, "split": split,
            "by_split": {s: {**v, "by_profile": _rate_by(
                [r for r in rows if r["split"] == s], "profile")}
                for s, v in _rate_by(rows, "split").items()},
            "by_profile": {p: dict(c) for p, c in sorted(by_profile.items())},
            "confusions": dict(confusions.most_common()),
            "billed_this_run_usd": round(billed, 4),
            "cost_if_uncached_usd": round(sum(cost_of(r["usage"], model) for r in rows), 4),
            "results": rows}


def estimate(cases: list[dict], model: str, surface: str, tools_for) -> dict:
    """Billed-cost estimate with an empty cache: one cache write per surface,
    a cache read for every later case, ~200 output tokens each."""
    groups = Counter(FULL if surface == "full" else c["profile"] for c in cases)
    total, rows = 0.0, []
    for prof, n in sorted(groups.items()):
        tok = approx_tokens(to_anthropic(tools_for(prof))) + 300
        _, p_write, p_read, p_out = prices_for(model, tok)
        usd = (tok * p_write + (n - 1) * tok * p_read + n * EST_OUTPUT_TOKENS * p_out) / 1e6
        rows.append({"surface": prof, "cases": n, "approx_prompt_tokens": tok,
                     "usd": round(usd, 4)})
        total += usd
    return {"model": model, "surface": surface, "cases": sum(groups.values()),
            "by_surface": rows, "usd": round(total, 4)}


def select(spec: str | None) -> list[dict]:
    if not spec:
        return list(CASES)
    want = {s.strip() for s in spec.split(",") if s.strip()}
    picked = [c for c in CASES if c["id"] in want or c["profile"] in want]
    unknown = want - {c["id"] for c in picked} - {c["profile"] for c in picked}
    if unknown:
        print(f"unknown case or profile: {sorted(unknown)}")
        raise SystemExit(2)
    return picked


def _client():
    import anthropic  # the `extract` extra; setup-env installs it

    return anthropic.Anthropic(max_retries=4)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default=None, help="haiku / sonnet / opus or a full ID")
    ap.add_argument("--surface", choices=["profile", "full"], default="profile",
                    help="profile = each case's own profile; full = all tools, flat")
    ap.add_argument("--cases", default=None, help="comma list of case ids or profiles")
    ap.add_argument("--split", choices=SPLITS, default="all",
                    help="train / heldout cases only (case_split.py, SR-3181); default all")
    ap.add_argument("--dry-run", action="store_true", help="estimate only, no API call")
    ap.add_argument("--max-usd", type=float, default=None)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)

    model = resolve_model(a.model)
    cases = split_cases(select(a.cases), a.split)
    if not cases:
        print(f"no case left in split {a.split!r}")
        return 2
    surfaces: dict[str, list] = {}

    def tools_for(prof: str) -> list[dict]:
        if prof not in surfaces:
            surfaces[prof] = surface_tools(prof)
        return surfaces[prof]

    est = estimate(cases, model, a.surface, tools_for)
    print(json.dumps(est, indent=2))
    if a.dry_run:
        return 0
    if a.max_usd is not None and est["usd"] > a.max_usd:
        print(f"estimate ${est['usd']:.2f} is over --max-usd {a.max_usd}; nothing billed")
        return 2
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set; nothing billed")
        return 2
    partial = False
    try:
        rows = run_cases(_client, cases, model, a.surface, tools_for, max_usd=a.max_usd)
    except BudgetExceededError as e:
        rows, partial = e.args[0], True
        print(f"stopped at --max-usd {a.max_usd} after {len(rows)} cases")
    rep = summarize(rows, model, a.surface, partial=partial, split=a.split)
    out = a.out or HERE / ".cache" / f"report.tool_selection.{a.surface}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, indent=2))
    print(f"{rep['passed']}/{rep['n']} pass ({rep['rate']:.0%}), "
          f"billed ${rep['billed_this_run_usd']:.2f}; report: {out}")
    for s, v in rep["by_split"].items():
        print(f"  {s}: {v['passed']}/{v['n']} ({v['rate']:.0%})")
    for k, v in rep["confusions"].items():
        print(f"  {v}x {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
