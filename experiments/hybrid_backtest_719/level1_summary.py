"""Level 1 against level 0, circuit by circuit (#719 item 3).

    python level1_summary.py RAW_DIR > data/level1_summary.jsonl

RAW_DIR holds ``level0.jsonl``, ``level1.jsonl``, ``level1r2.jsonl`` and ``owner_rule_human.jsonl``.
Round 2 is a second look at the report after round 1, as an agent would take it.
``usable`` (a post-hoc definition, see README): ``clean_vs_human``, no L1 trigger, at most three
crossings and no other drawing fault.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import level1
import taxonomy

HERE = Path(__file__).resolve().parent


def usable(t: dict, r: dict) -> bool:
    f = r.get("faults") or {}
    return bool(t["clean_vs_human"] and not t["triggers"].get("L1") and f.get("crossing", 0) <= 3
                and not any(k != "crossing" for k in f))


def main() -> None:
    raw = Path(sys.argv[1])
    load = lambda n: {json.loads(x)["id"]: json.loads(x) for x in (raw / n).read_text().splitlines()}
    own, l0 = load("owner_rule_human.jsonl"), load("level0.jsonl")
    l1 = {**load("level1.jsonl"), **load("level1r2.jsonl")}
    f1 = json.loads((HERE / "data/level1_facts.json").read_text())
    f2 = json.loads((HERE / "data/level1_facts_round2.json").read_text())
    for i in sorted(f1):
        hum = (own.get(i) or {}).get("human")
        a = taxonomy.classify(l0[i], hum)
        r = l1.get(i, l0[i])
        b = taxonomy.classify(r, hum)
        f = f2.get(i, f1[i])
        keys = sorted({k for p in (f.get("parts") or {}).values() for k in p}
                      | {k for p in (f.get("nets") or {}).values() for k in p})
        print(json.dumps({
            "id": i, "facts": sum(len(v) for k, v in f.items() if k in ("parts", "nets")),
            "keys": keys, "tokens": level1.tokens(f), "gaps": len(f.get("gap") or {}),
            "rounds": 2 if i in f2 else (1 if keys else 0), "redrawn": i in l1,
            "l1_before": len(a["triggers"].get("L1", [])), "l1_after": len(b["triggers"].get("L1", [])),
            "clean_vs_human": [a["clean_vs_human"], b["clean_vs_human"]],
            "strict": [a["strict"], b["strict"]],
            "usable": [usable(a, l0[i]), usable(b, r)],
            "l2_after": sorted({":".join(t.split(":")[:2]) for t in b["triggers"].get("L2", [])}),
            "load": r.get("load")}))


if __name__ == "__main__":
    main()
