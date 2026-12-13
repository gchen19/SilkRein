#!/usr/bin/env python
"""The fixed train / held-out split of the tool-selection cases (SR-3181).

The description hill-climb (``hillclimb_descriptions.py``) shows the proposer
only TRAIN misses, and a rewrite is kept only if the HELD-OUT rate does not
fall. That is only an honest check while the two sets never mix, so the split
is a pure function of the case id:

    bucket(id) = first 8 bytes of sha256(f"{SALT}:{id}") / 2**64     # [0, 1)
    split(id)  = "heldout" if bucket(id) < HELDOUT_FRACTION else "train"

Per id, independent of every other case: adding, removing or rewording a case
never moves another one between the sets, and editing a prompt or accept list
does not move its own case either.

Stratified by profile through the salt: ``SALT`` is the first ``3181-v<k>``
(``balanced_salt``) for which every profile's held-out count was exactly
``round(HELDOUT_FRACTION * n)`` on the 68 cases of SR-3143 (19 authoring ->
6 held out, 13 layout -> 4, 9 rf -> 3, 7 analysis -> 2, 10 sourcing / 10 fab ->
3 each; 21 of 68). Cases added later follow the hash, so balance is then only
approximate; re-salting would reshuffle every case and is a deliberate,
recorded act (``--record --rebalance``), never a side effect.

``split.json`` records the assignment. ``kicad_mcp/tests/test_tool_desc_hillclimb_3181.py``
fails when a recorded id no longer maps the way it was recorded (the function
changed) or when a case is not recorded yet; ``--record`` writes the file.

    python3 evals/paid/case_split.py            # per-profile table
    python3 evals/paid/case_split.py --record   # rewrite split.json after adding cases
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORD = HERE / "split.json"
SALT = "3181-v6819"
HELDOUT_FRACTION = 0.30
SPLITS = ("train", "heldout", "all")


def bucket(case_id: str, salt: str = SALT) -> float:
    digest = hashlib.sha256(f"{salt}:{case_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def split_of(case_id: str, salt: str = SALT) -> str:
    return "heldout" if bucket(case_id, salt) < HELDOUT_FRACTION else "train"


def split_cases(cases: list[dict], which: str = "all", salt: str = SALT) -> list[dict]:
    """The cases of one split, in corpus order. ``all`` returns every case."""
    if which not in SPLITS:
        msg = f"unknown split {which!r}; choose from {SPLITS}"
        raise ValueError(msg)
    if which == "all":
        return list(cases)
    return [c for c in cases if split_of(c["id"], salt) == which]


def is_balanced(cases: list[dict], salt: str) -> bool:
    """Every profile's held-out count is round(HELDOUT_FRACTION * its size)."""
    size = Counter(c["profile"] for c in cases)
    held = Counter(c["profile"] for c in cases if split_of(c["id"], salt) == "heldout")
    return all(held[p] == round(HELDOUT_FRACTION * n) for p, n in size.items())


def balanced_salt(cases: list[dict], limit: int = 1_000_000) -> str:
    """The first ``3181-v<k>`` that stratifies ``cases`` exactly by profile."""
    for k in range(limit):
        if is_balanced(cases, f"3181-v{k}"):
            return f"3181-v{k}"
    msg = f"no balanced salt in {limit} tries"
    raise RuntimeError(msg)


def make_record(cases: list[dict], salt: str = SALT) -> dict:
    return {"_doc": ("Train/held-out split of evals/paid/tool_selection_cases.py "
                     "(SR-3181). Written by case_split.py --record; a test fails when "
                     "a case is missing here or maps differently from what is "
                     "recorded."),
            "salt": salt, "heldout_fraction": HELDOUT_FRACTION,
            "cases": {c["id"]: {"profile": c["profile"], "split": split_of(c["id"], salt)}
                      for c in sorted(cases, key=lambda c: c["id"])}}


def dump_record(record: dict) -> str:
    """JSON with one line per case, so a diff of the record reads as a list."""
    head = {k: v for k, v in record.items() if k != "cases"}
    lines = [f"    {json.dumps(cid)}: {json.dumps(v)}" for cid, v in record["cases"].items()]
    body = json.dumps(head, indent=2)[:-2]
    return body + ',\n  "cases": {\n' + ",\n".join(lines) + "\n  }\n}\n"


def record_problems(cases: list[dict], record: dict) -> list[str]:
    """Why ``record`` no longer describes the split of ``cases`` (empty = fine)."""
    problems = []
    if record.get("salt") != SALT or record.get("heldout_fraction") != HELDOUT_FRACTION:
        problems.append(f"record salt/fraction {record.get('salt')}/"
                        f"{record.get('heldout_fraction')} != code {SALT}/{HELDOUT_FRACTION}")
    rec = record.get("cases", {})
    problems += [f"{cid}: recorded {v['split']}, split_of says {split_of(cid)}"
                 for cid, v in rec.items() if split_of(cid) != v["split"]]
    problems += [f"{c['id']}: not recorded (run case_split.py --record)"
                 for c in cases if c["id"] not in rec]
    return problems


def table(cases: list[dict], salt: str = SALT) -> list[dict]:
    size = Counter(c["profile"] for c in cases)
    held = Counter(c["profile"] for c in cases if split_of(c["id"], salt) == "heldout")
    return [{"profile": p, "cases": n, "heldout": held[p], "train": n - held[p]}
            for p, n in sorted(size.items())]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--record", action="store_true", help=f"write {RECORD.name}")
    ap.add_argument("--rebalance", action="store_true",
                    help="with --record: print a new balanced salt to put in SALT")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(HERE))
    from tool_selection_cases import CASES

    if a.rebalance:
        print(f"balanced salt for {len(CASES)} cases: {balanced_salt(CASES)} "
              f"(set SALT to it, then --record; this reshuffles every case)")
        return 0
    for row in table(CASES):
        print(f"{row['profile']:<10} {row['cases']:>3} cases  "
              f"{row['train']:>3} train  {row['heldout']:>3} held out")
    if a.record:
        RECORD.write_text(dump_record(make_record(CASES)))
        print(f"wrote {RECORD}")
        return 0
    problems = record_problems(CASES, json.loads(RECORD.read_text()))
    for p in problems:
        print(f"  ! {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
