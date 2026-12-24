"""A second, separately selected set: single sheets of 16 to 40 parts (#719 scale-up baseline).

    RULE_TREE=<#366 checkout> EXTRA_SITE=<pyarrow etc> python scaleup_select.py scan WORK
    RULE_TREE=... python scaleup_select.py licences WORK
    RULE_TREE=... python scaleup_select.py select WORK        # writes scaleup_manifest.json
    RULE_TREE=... EXTRA_SITE=... python scaleup_select.py fetch DIR

Same dataset, same pinned revision and the same gates as ``corpus.py`` (#366), fixed before any
layout was run on a selected circuit, and none of them asks whether a layout can draw it:

1. The 240 shards that ``corpus.py`` scanned, in its seeded order. Sheets of KiCad 6 or later,
   without sub-sheets, with 16 to 60 placed non-power symbols (multi-unit parts count once per
   unit here; the part count of rule 4 is the exact one).
2. The project's licence, as GitHub states it, is in ``corpus.OPEN``; not a fork.
3. ``sch_to_spec`` reads it and the spec is exactly KiCad's netlist.
4. ``corpus.refusal`` with the band 16-40: every part numbered, no shared reference, every
   symbol in the file, at least two joined nets, two thirds of the parts on one.
5. One circuit per owner, no second circuit with the same symbols and net sizes.
6. **No owner of the #366 corpus** (dev or test, 300 owners) and none of its ``excluded.json``
   projects. The test owners are read from the manifest only to be left out: they are never
   printed, and a scanned row of theirs is dropped before anything is written to disk.
7. Order: SHA-256 of ``"719:" + text``; the first 40 that pass are taken.

Nothing of the circuits is committed: ``scaleup_manifest.json`` names shard, row, SHA-256 and
licence (the project names go to ``WORK/scaleup_projects.json``, outside the repository).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import _env

TREE = _env.setup()
import corpus

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "scaleup_manifest.json"
SEED = 719
BAND = range(16, 41)
TARGET = 40
SHARDS = (0, 240)


def _order(text: str) -> str:
    return hashlib.sha256(f"{SEED}:{text}".encode()).hexdigest()


def _owner(name: str) -> str:
    return name.split("/")[0].lower()


def _taken_owners() -> set[str]:
    """Owners of the #366 corpus, both halves, and of its excluded projects. Never printed."""
    m = json.loads(corpus.MANIFEST.read_text())
    owners = {_owner(c["project"]) for c in m["circuits"]}
    ex = json.loads((corpus.HERE / "excluded.json").read_text())["projects"]
    return owners | {_owner(p) for p in ex}


def scan(work: Path) -> None:
    skip = _taken_owners()

    def read(shard):
        kept = []
        for i, row in enumerate(corpus._rows(shard)):
            if _owner(row["name"] or "") in skip:
                continue                        # rule 6, before anything is kept
            text = row["schematic"] or ""
            if (text.lstrip().startswith("(kicad_sch") and not re.search(r"\(sheet\s", text)
                    and 16 <= corpus._symbols(text) <= 60):
                kept.append({"shard": shard, "row": i, "name": row["name"], "sch": text,
                             "sha256": hashlib.sha256(text.encode()).hexdigest()})
        return kept
    with ThreadPoolExecutor(4) as pool:
        rows = [r for part in pool.map(read, corpus._shards()[SHARDS[0]:SHARDS[1]]) for r in part]
    (work / "scan.json").write_text(json.dumps(rows))
    print(f"{len(rows)} sheets of {len({r['name'] for r in rows})} projects")


def licences(work: Path) -> None:
    """Re-uses ``corpus.licences`` (it reads ``scan_*.json``)."""
    src = work / "scan.json"
    link = work / "scan_0.json"
    if not link.exists():
        link.write_text(src.read_text())
    corpus.licences(work)


def _candidates(work: Path) -> list[dict]:
    known = json.loads((work / "lic.json").read_text())
    skip = _taken_owners()
    rows = sorted((r for r in json.loads((work / "scan.json").read_text())
                   if known.get(r["name"], ["?"])[0] in corpus.OPEN
                   and known[r["name"]][1] == "false" and _owner(r["name"]) not in skip),
                  key=lambda r: _order(r["sha256"]))
    first = collections.defaultdict(list)
    for r in rows:
        first[_owner(r["name"])].append(r)
    return [{**r, "licence": known[r["name"]][0]} for o in sorted(first, key=_order)
            for r in first[o][:4]]


def refusal(got: dict) -> str:
    """``corpus.refusal`` with the band 16-40 in place of 3-15."""
    saved = corpus.BANDS
    corpus.BANDS = {"16-40": BAND}
    try:
        why = corpus.refusal(got)
    finally:
        corpus.BANDS = saved
    return "not 16 to 40 parts" if why == "not 3 to 15 parts" else why


def select(work: Path) -> None:
    owners, shapes, taken, why = set(), set(), [], collections.Counter()
    cands = _candidates(work)

    def read(i):
        return corpus._spec_of(cands[i]["sch"], work / "read" / f"{i:05d}")
    with ThreadPoolExecutor(2) as pool:
        for start in range(0, len(cands), 16):
            if len(taken) >= TARGET:
                break
            some = range(start, min(start + 16, len(cands)))
            for i, got in zip(some, pool.map(read, some), strict=True):
                r, owner = cands[i], _owner(cands[i]["name"])
                if owner in owners or len(taken) >= TARGET:
                    continue
                if reason := refusal(got):
                    why[reason] += 1
                    continue
                spec = got["spec"]
                if (shape := corpus.shape_of(spec)) in shapes:
                    why["a copy of one already taken"] += 1
                    continue
                owners.add(owner)
                shapes.add(shape)
                version = re.search(r"\(version\s+(\d+)", r["sch"])
                taken.append({"parts": len({p["ref"] for p in spec["parts"]}),
                              "project": r["name"], "licence": r["licence"],
                              "shard": r["shard"], "row": r["row"], "sha256": r["sha256"],
                              "file_version": int(version[1]) if version else None})
    taken.sort(key=lambda c: c["sha256"])
    for i, c in enumerate(taken, 1):
        c["id"] = f"big{i:03d}"
    # the project names stay in the work folder: the manifest names where a file is, not whose
    (work / "scaleup_projects.json").write_text(json.dumps({c["id"]: c.pop("project") for c in taken}))
    MANIFEST.write_text(json.dumps(
        {"dataset": corpus.DATASET, "revision": corpus.REVISION, "seed": SEED,
         "band": [BAND.start, BAND.stop - 1], "shards": list(SHARDS),
         "candidates": len(cands), "refused": dict(why.most_common()),
         "circuits": [{"id": c.pop("id"), **c} for c in taken]}, indent=1) + "\n")
    print(len(taken), "taken of", len(cands), "candidates; refused:", dict(why.most_common()))


def fetch(out: Path) -> None:
    want = collections.defaultdict(list)
    for c in json.loads(MANIFEST.read_text())["circuits"]:
        if not (out / c["id"] / "spec.json").is_file():
            want[c["shard"]].append(c)

    def one(shard):
        rows = corpus._rows(shard)
        for c in want[shard]:
            text = rows[c["row"]]["schematic"]
            if hashlib.sha256(text.encode()).hexdigest() != c["sha256"]:
                raise ValueError(f"{c['id']}: the dataset no longer holds the selected file")
            got = corpus._spec_of(text, out / c["id"])
            if reason := refusal(got):
                raise ValueError(f"{c['id']}: {reason}")
            (out / c["id"] / "spec.json").write_text(json.dumps(got["spec"]))
        return len(want[shard])
    with ThreadPoolExecutor(3) as pool:
        print(sum(pool.map(one, sorted(want))), "circuits written to", out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("do", choices=("scan", "licences", "select", "fetch"))
    p.add_argument("folder", type=Path)
    a = p.parse_args()
    a.folder.mkdir(parents=True, exist_ok=True)
    {"scan": scan, "licences": licences, "select": select, "fetch": fetch}[a.do](a.folder)


if __name__ == "__main__":
    sys.exit(main())
