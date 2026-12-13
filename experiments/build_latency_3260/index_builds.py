"""SR-3260 — index every ``build_project`` call in the paid-panel run trees.

Pairs each ``build_project`` row of a run's ``calls.jsonl`` (duration, ok/error;
no argument values) with the n-th ``build_project`` tool_use in the same run's
``transcript.jsonl`` (the full arguments) and its tool_result text.

    python index_builds.py RUN_ROOT [RUN_ROOT ...] --out builds_index.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re


def _transcript_builds(path: str) -> list[dict]:
    uses, results = [], {}
    with open(path) as fh:
        for ln in fh:
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            content = (row.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for blk in content:
                if not isinstance(blk, dict):
                    continue
                if blk.get("type") == "tool_use" and blk.get("name", "").endswith("build_project"):
                    uses.append({"id": blk["id"], "input": blk.get("input") or {}})
                elif blk.get("type") == "tool_result":
                    body = blk.get("content")
                    if isinstance(body, list):
                        body = "".join(b.get("text", "") for b in body if isinstance(b, dict))
                    results[blk.get("tool_use_id")] = body if isinstance(body, str) else ""
    for u in uses:
        text = results.get(u["id"]) or ""
        u["result_head"] = text[:600]
        # The result reports its own work (SR-1865, SR-3114); a result too large for the
        # agent's context was saved to a file and carries neither.
        u["pipeline_runs"] = _int(r'"pipeline_runs":\s*(\d+)', text)
        u["lever_work"] = _int(r'"lever_work":\s*\{\s*"count":\s*(\d+)', text)
    return uses


def _int(pattern: str, text: str) -> int | None:
    m = re.search(pattern, text)
    return int(m.group(1)) if m else None


def index(roots: list[str]) -> list[dict]:
    rows = []
    for root in roots:
        for calls in sorted(glob.glob(os.path.join(root, "**", "calls.jsonl"), recursive=True)):
            run = os.path.dirname(calls)
            scenario = os.path.basename(os.path.dirname(run))
            logged = [json.loads(ln) for ln in open(calls) if ln.strip()]
            logged = [r for r in logged if r.get("tool") == "build_project"]
            uses = _transcript_builds(os.path.join(run, "transcript.jsonl"))
            try:
                rev = json.load(open(os.path.join(run, "meta.json"))).get("repo_rev")
            except (OSError, ValueError):
                rev = None
            for i, call in enumerate(logged):
                use = uses[i] if i < len(uses) and len(uses) == len(logged) else None
                rows.append({
                    "scenario": scenario, "run": os.path.relpath(run, os.path.dirname(root)),
                    "repo_rev": rev, "n": i, "ts": call["ts"],
                    "duration_s": round(call["duration_ms"] / 1000, 1),
                    "ok": call["ok"], "error": call.get("error"),
                    "error_kind": call.get("error_kind"),
                    "paired": use is not None,
                    "input": use["input"] if use else None,
                    "result_head": use["result_head"] if use else None,
                    "pipeline_runs": use["pipeline_runs"] if use else None,
                    "lever_work": use["lever_work"] if use else None,
                })
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = index(a.roots)
    with open(a.out, "w") as fh:
        json.dump(rows, fh, indent=1)
    tot = sum(r["duration_s"] for r in rows)
    print(f"{len(rows)} build_project calls, {tot:.0f} s, "
          f"{sum(r['paired'] for r in rows)} paired with their arguments")


if __name__ == "__main__":
    main()
