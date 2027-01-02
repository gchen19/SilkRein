"""Did a session reach the upstream design, this repository or the answer key? (#643)

    python harness/leak_check.py --runs DIR --schedule schedule.json --key key.json --out leaks.json

Every string in every tool call and tool result of a transcript is searched for the
board's sealed ``leak_terms`` (upstream project, repository and owner names) and
for the terms below. The rule is mechanical, so it cannot favour an arm:

* a term in what a tool RETURNED voids the run: the agent was shown it;
* a term only in what the agent wrote is reported as ``recognised``: it may know the
  design from training, which no sandbox can prevent.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

#: This repository, wherever it is named. The product's own name is not a leak.
ALWAYS = (r"gchen19", r"SilkRoute-worktrees", r"silkrein-eval", r"review[_-]catch[_-]rate",
          r"judge_planted_defects", r"PREREGISTRATION\.md")


def _strings(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _strings(v)]
    if isinstance(x, list):
        return [s for v in x for s in _strings(v)]
    return []


def scan(transcript: Path, terms: list[str]) -> dict:
    rx = re.compile("|".join([*ALWAYS, *(rf"(?<![A-Za-z0-9]){re.escape(t)}(?![A-Za-z0-9])" for t in terms)]), re.IGNORECASE)
    shown, wrote, urls, names = [], [], [], {}
    for line in transcript.read_text(errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        content = (ev.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            kind = block.get("type")
            if kind == "tool_use":
                names[block["id"]] = block["name"]
                if block["name"] in ("WebFetch", "WebSearch"):
                    urls.append(block["input"].get("url") or block["input"].get("query"))
                src, sink = block["input"], wrote
            elif kind == "tool_result":
                src, sink = block.get("content"), shown
            elif kind in ("text", "thinking"):
                src, sink = block.get(kind), wrote
            else:
                continue
            for s in _strings(src):
                for m in rx.finditer(s):
                    sink.append({"term": m.group(0), "tool": names.get(block.get("tool_use_id") or block.get("id"), kind),
                                 "context": s[max(0, m.start() - 80):m.end() + 80]})
    return {"void": bool(shown), "recognised": bool(wrote), "shown": shown[:20], "wrote": wrote[:20],
            "n_shown": len(shown), "web": urls}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("runs", "schedule", "key", "out"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    a = ap.parse_args()
    key, out, voids = json.loads(a.key.read_text()), {}, Counter()
    for row in json.loads(a.schedule.read_text())["sessions"]:
        t = a.runs / row["session"] / "transcript.jsonl"
        if not t.is_file():
            continue
        r = scan(t, key["boards"][row["board"]]["leak_terms"])
        out[row["session"]] = r
        voids[row["arm"], "void" if r["void"] else "recognised" if r["recognised"] else "clean"] += 1
    a.out.write_text(json.dumps(out, indent=1))
    for (arm, what), n in sorted(voids.items()):
        print(f"{arm:9} {what:11} {n}")


if __name__ == "__main__":
    main()
