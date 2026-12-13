"""Summarise scenario run trees: verdict inputs, failing layers, ungranted tools, tool calls.

usage: analyze_runs.py <runs root> [--calls]
"""
import collections
import glob
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
show_calls = "--calls" in sys.argv


def failing_checks(layer):
    out = []
    if not isinstance(layer, dict):
        return out
    for c in layer.get("checks", []) or []:
        if isinstance(c, dict) and c.get("pass") is False:
            out.append(f"{c.get('check')}: actual={json.dumps(c.get('actual'))[:160]} expected={json.dumps(c.get('expected'))[:120]}")
    for k, v in layer.items():
        if k in ("pass", "checks"):
            continue
        if isinstance(v, dict) and v.get("pass") is False:
            out.append(f"{k}: {json.dumps({kk: vv for kk, vv in v.items() if kk != 'pass'})[:300]}")
    return out


for sc in sorted(glob.glob(str(root / "**" / "scorecard.json"), recursive=True)):
    rd = Path(sc).parent
    s = json.load(open(sc))
    h = s.get("harness", {})
    print(f"=== {s.get('scenario')}  ({rd.name})")
    print(f"  harness.pass={h.get('pass')} ungranted={h.get('ungranted_tool_calls')} denied={h.get('denied_tools')}")
    for name, layer in (s.get("layers") or {}).items():
        if isinstance(layer, dict) and layer.get("pass") is False:
            print(f"  FAIL {name}")
            for line in failing_checks(layer) or [json.dumps({k: v for k, v in layer.items() if k != 'pass'})[:500]]:
                print(f"     - {line}")
    calls = []
    cl = rd / "calls.jsonl"
    if cl.exists():
        for ln in cl.read_text().splitlines():
            try:
                calls.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    cnt = collections.Counter(c["tool"] for c in calls)
    errs = [(c["tool"], (c.get("error_kind") or ""), (c.get("error") or "")[:160]) for c in calls if not c.get("ok")]
    print(f"  calls={len(calls)} {dict(cnt.most_common(12))}")
    for e in errs[:8]:
        print(f"     err {e}")
    if show_calls:
        print("  seq: " + " > ".join(c["tool"] for c in calls))
