"""The circuits for the question of #1006: up to how many parts may the rule layout draw a sheet?

    python circuits.py select WORK    # writes manifest.json; WORK has corpus.py's scan and licences
    python circuits.py fetch DIR      # the locked circuits, for the registered test only

The OPEN set is the 40 circuits of ``../hybrid_backtest_719/scaleup_manifest.json``, ``big001`` on.
This file makes the LOCKED set: the same dataset, revision, shards and gates, and other owners.

1. The sheets ``corpus.py scan`` kept: KiCad 6 or later, no sub-sheets, at most 40 placed symbols.
2. An open licence, not a fork, exact netlist, a finished circuit: ``corpus.refusal``.
3. 16 to 25 or 26 to 40 parts, 40 circuits each, one per owner, no copy of a shape.
4. No owner of the #366 corpus (either half), of its excluded projects or of the open set.
5. Order: SHA-256 of ``"1006:" + text``. The first that pass are taken.

None of the rules asks whether a layout can draw the circuit. No circuit is committed.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "open_schematics_366"))
import corpus

MANIFEST = HERE / "manifest.json"
OPEN_SET = HERE.parent / "hybrid_backtest_719" / "scaleup_manifest.json"
SEED = 1006
PER_BAND = 40
BANDS = {"16-25": range(16, 26), "26-40": range(26, 41)}


def _order(text: str) -> str:
    return hashlib.sha256(f"{SEED}:{text}".encode()).hexdigest()


def owner_of(project: str) -> str:
    return project.split("/")[0].lower()


def refusal(got: dict) -> str:
    """``corpus.refusal`` for these sizes."""
    saved, corpus.BANDS = corpus.BANDS, BANDS
    try:
        why = corpus.refusal(got)
    finally:
        corpus.BANDS = saved
    return "not 16 to 40 parts" if why == "not 3 to 15 parts" else why


def owners_in_use(work: Path) -> set[str]:
    """Owners of the #366 corpus, its excluded projects and the open set (``open_projects.json``,
    ``{id: project}``, kept outside the repository as the open set's manifest names no project)."""
    said = json.loads(corpus.MANIFEST.read_text())["circuits"]
    out = json.loads((corpus.HERE / "excluded.json").read_text())["projects"]
    opened = json.loads((work / "open_projects.json").read_text())
    if len(opened) != len(json.loads(OPEN_SET.read_text())["circuits"]):
        msg = "open_projects.json does not name the project of every circuit of the open set"
        raise ValueError(msg)
    return {owner_of(p) for p in [*(c["project"] for c in said), *out, *opened.values()]}


def candidates(work: Path) -> list[dict]:
    """At most four sheets of each owner, in the fixed order."""
    known, skip = json.loads((work / "lic.json").read_text()), owners_in_use(work)
    rows = collections.defaultdict(list)
    for r in sorted(corpus._scanned(work), key=lambda r: _order(r["sha256"])):
        licence, fork = known.get(r["name"], ["?", "?"])
        if licence in corpus.OPEN and fork == "false" and owner_of(r["name"]) not in skip:
            rows[owner_of(r["name"])].append({**r, "licence": licence})
    return [r for owner in sorted(rows, key=_order) for r in rows[owner][:4]]


def select(work: Path) -> None:
    room = dict.fromkeys(BANDS, PER_BAND)
    owners, shapes, taken, why = set(), set(), [], collections.Counter()
    todo = candidates(work)

    def read(i):
        return corpus._spec_of(todo[i]["sch"], work / "read" / f"{i:05d}")
    with ThreadPoolExecutor(3) as pool:
        for start in range(0, len(todo), 24):
            if not any(room.values()):
                break
            some = range(start, min(start + 24, len(todo)))
            for r, got in zip(todo[start:start + 24], pool.map(read, some), strict=True):
                if owner_of(r["name"]) in owners:
                    continue
                if reason := refusal(got):
                    why[reason] += 1
                    continue
                parts = len({p["ref"] for p in got["spec"]["parts"]})
                shape = corpus.shape_of(got["spec"])
                band = next(b for b, size in BANDS.items() if parts in size)
                if shape in shapes or not room[band]:
                    why["a copy of one taken" if shape in shapes else f"enough of {band}"] += 1
                    continue
                room[band] -= 1
                owners.add(owner_of(r["name"]))
                shapes.add(shape)
                taken.append({"band": band, "parts": parts,
                              **{k: r[k] for k in ("licence", "shard", "row", "sha256")}})
    taken.sort(key=lambda c: (c["band"], c["sha256"]))
    MANIFEST.write_text(json.dumps(
        {"dataset": corpus.DATASET, "revision": corpus.REVISION, "seed": SEED,
         "candidates": len(todo), "refused": dict(why.most_common()),
         "circuits": [{"id": f"lock{i:03d}", **c} for i, c in enumerate(taken, 1)]},
        indent=1) + "\n")
    print(len(taken), "taken; open places", room, dict(why.most_common()))


def fetch(out: Path) -> None:
    """``out/<id>/human.kicad_sch`` and ``spec.json``."""
    print("These circuits are LOCKED: see PREREGISTRATION.md.", file=sys.stderr)
    want = collections.defaultdict(list)
    for c in json.loads(MANIFEST.read_text())["circuits"]:
        if not (out / c["id"] / "spec.json").is_file():
            want[c["shard"]].append(c)

    def one(shard):
        rows = corpus._rows(shard)
        for c in want[shard]:
            text = rows[c["row"]]["schematic"]
            if hashlib.sha256(text.encode()).hexdigest() != c["sha256"]:
                msg = f"{c['id']}: the dataset no longer holds the file that was selected"
                raise ValueError(msg)
            got = corpus._spec_of(text, out / c["id"])
            if reason := refusal(got):
                msg = f"{c['id']}: {reason}"
                raise ValueError(msg)
            (out / c["id"] / "spec.json").write_text(json.dumps(got["spec"]))
        return len(want[shard])
    with ThreadPoolExecutor(3) as pool:
        print(sum(pool.map(one, sorted(want))), "circuits written to", out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("do", choices=("select", "fetch"))
    p.add_argument("folder", type=Path)
    a = p.parse_args()
    a.folder.mkdir(parents=True, exist_ok=True)
    {"select": select, "fetch": fetch}[a.do](a.folder)


if __name__ == "__main__":
    main()
