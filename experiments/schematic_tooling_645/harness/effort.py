"""What each sheet cost to make: effort.py WORK -> a table per cell and medians per arm (JSON on --json FILE).

Read from the transcripts, not from what the agents say. A look is a Read of a picture. All tokens = input + output + cache.
"""
import argparse
import json
from pathlib import Path
from statistics import median

FIELDS = ("minutes", "looks", "output_tokens", "all_tokens", "usd")


def one(folder):
    rows = [json.loads(x) for x in (folder / "_headless/transcript.jsonl").read_text().splitlines()]
    end = rows[-1] if rows and rows[-1].get("type") == "result" else {}
    use = end.get("usage") or {}
    blocks = [b for r in rows if r.get("type") == "assistant" for b in r["message"].get("content", []) if b.get("type") == "tool_use"]
    looks = {b["id"] for b in blocks if b["name"] == "Read" and str(b["input"].get("file_path", "")).lower().endswith((".png", ".jpg"))}
    tokens = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    return {"minutes": round(end.get("duration_ms", 0) / 6e4, 1), "looks": len(looks), "output_tokens": use.get("output_tokens", 0),
            "all_tokens": sum(use.get(t) or 0 for t in tokens), "usd": round(end.get("total_cost_usd") or 0, 2), "ended": end.get("subtype")}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("work", type=Path)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    cells = {}
    for t in sorted(a.work.glob("arms/*/*/_headless/transcript.jsonl")):
        cells[t.parts[-4], t.parts[-3]] = one(t.parents[1])
    print("| caller | circuit | arm | " + " | ".join(FIELDS) + " | ended |\n|" + "---|" * (len(FIELDS) + 4))
    for (arm, f), r in sorted(cells.items(), key=lambda x: (x[0][0][2:], x[0][1], x[0][0][0] != "P")):
        print(f"| {arm[2:]} | {f} | {arm[0]} | " + " | ".join(f"{r[k]:,}" for k in FIELDS) + f" | {r['ended']} |")
    mid = {arm: {k: median(r[k] for (x, _), r in cells.items() if x == arm) for k in FIELDS} for arm in sorted({x for x, _ in cells})}
    print("\n" + json.dumps(mid, indent=1))
    if a.json:
        a.json.write_text(json.dumps({"cells": {f"{x}/{f}": r for (x, f), r in cells.items()}, "medians": mid}, indent=1) + "\n")


if __name__ == "__main__":
    main()
