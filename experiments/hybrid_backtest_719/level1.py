"""Level 1: add facts (never positions) to the DEV specs of a sample, then redraw (#719 item 3).

    python level1.py DEV_DIR data/level1_facts.json        # writes DEV_DIR/<id>/spec_l1.json
    RULE_TREE=... python level0.py DEV_DIR OUT --specs spec_l1.json --only <ids> > data/level1.jsonl

A fact is a key the branch's spec reader accepts, on a part (``type``, ``purpose``, ``pins``
``{pad: {"role"}}``, ``decouples``, ``subsystem``) or on a net (``_class``: G / P / S, the
layout's own key for a net class; there is no public one). ``gap`` lists what the fact-supplier
needed and the reader has no key for; it is not applied. Anything else is refused.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PART_KEYS = {"type", "purpose", "pins", "decouples", "subsystem"}
NET_KEYS = {"_class"}


def apply(spec: dict, facts: dict) -> dict:
    out = json.loads(json.dumps(spec))
    parts = {str(p["ref"]): p for p in out["parts"]}
    for ref, keys in (facts.get("parts") or {}).items():
        assert set(keys) <= PART_KEYS, keys
        for p in out["parts"]:
            if str(p["ref"]) == ref:
                p.update(keys)
        assert ref in parts, ref
    for name, keys in (facts.get("nets") or {}).items():
        assert set(keys) <= NET_KEYS, keys
        hit = [n for n in out["nets"] if n["name"] == name]
        assert hit, name
        for n in hit:
            n.update(keys)
    return out


def tokens(facts: dict) -> int:
    """About four characters a token, of the facts as compact JSON (gaps and notes excluded)."""
    body = {k: v for k, v in facts.items() if k in ("parts", "nets") and v}
    return round(len(json.dumps(body, separators=(",", ":"))) / 4) if body else 0


def main() -> None:
    dev, facts = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())
    for i, f in facts.items():
        assert i.startswith("dev")
        spec = json.loads((dev / i / "spec.json").read_text())
        (dev / i / "spec_l1.json").write_text(json.dumps(apply(spec, f)))
        print(i, "facts", sum(len(v) for k, v in f.items() if k in ("parts", "nets")),
              "tokens~", tokens(f), "gaps", len(f.get("gap") or {}))


if __name__ == "__main__":
    main()
