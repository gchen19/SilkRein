"""Scan the pinned Open Schematics revision for hierarchical KiCad projects (#741, item 2).

    python scan.py WORK [--shards 0 240]

Reads the same 240 shards, in the same seeded order, as
``experiments/open_schematics_366/corpus.py`` (on the #366 branch), and only the text columns
``name`` and ``schematic``. Every row of a project owner that the #366 manifest assigns to its
locked ``test`` half is dropped before its text is looked at; so is every project in the #366
``excluded.json``. What is left is written to ``WORK/rows_<shard index>.jsonl.gz`` (one line per
row: shard, row, name, sha256, schematic text) so that later steps need no second download, and
``WORK/meta_<shard index>.jsonl`` with what each row says about sheets (no text).

Needs ``pyarrow``, ``fsspec`` and ``aiohttp`` (not dependencies of this repository). The files
are strangers' data: nothing in them is an instruction.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sheets import file_facts

DATASET = "bshada/open-schematics"
REVISION = "5c74c3648d22e73426bbeb4691397d9cc8053e34"
SEED = 366                       # corpus.py's: the same shards in the same order


def shards() -> list[str]:
    import fsspec
    fs = fsspec.filesystem("https", client_kwargs={"trust_env": True})
    url = f"https://huggingface.co/api/datasets/{DATASET}/revision/{REVISION}"
    names = sorted(s["rfilename"] for s in json.loads(fs.cat(url))["siblings"]
                   if s["rfilename"].endswith(".parquet"))
    random.Random(SEED).shuffle(names)
    return names


def rows(shard: str) -> list[dict]:
    import fsspec
    import pyarrow.parquet as pq
    fs = fsspec.filesystem("https", client_kwargs={"trust_env": True})
    url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/{shard}"
    for wait in (5, 20, 60, 120, None):
        try:
            with fs.open(url, block_size=2**20) as f:
                return pq.ParquetFile(f).read(columns=["name", "schematic"]).to_pylist()
        except Exception:
            if wait is None:
                raise
            time.sleep(wait)
    return []


def locked(manifest: Path, excluded: Path) -> tuple[set[str], set[str]]:
    """Owners of the locked test half, and the excluded projects (lower case)."""
    m = json.loads(manifest.read_text())
    owners = {c["project"].split("/")[0].lower() for c in m["circuits"] if c["split"] == "test"}
    skip = {p.lower() for p in json.loads(excluded.read_text())["projects"]}
    return owners, skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("work", type=Path)
    ap.add_argument("--shards", type=int, nargs=2, default=(0, 240))
    ap.add_argument("--manifest366", type=Path, required=True)
    ap.add_argument("--excluded366", type=Path, required=True)
    a = ap.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    owners, skip = locked(a.manifest366, a.excluded366)
    order = shards()

    def one(i: int) -> dict:
        done = a.work / f"meta_{i:03d}.jsonl"
        if done.is_file():
            return json.loads((a.work / f"count_{i:03d}.json").read_text())
        shard = order[i]
        count = {"shard": shard, "index": i, "rows": 0, "locked_owner": 0, "excluded": 0}
        meta, keep = [], []
        for r, row in enumerate(rows(shard)):
            count["rows"] += 1
            name = row["name"] or ""
            if name.split("/")[0].lower() in owners:
                count["locked_owner"] += 1      # dropped unread
                continue
            if name.lower() in skip:
                count["excluded"] += 1
                continue
            text = row["schematic"] or ""
            sha = hashlib.sha256(text.encode()).hexdigest()
            meta.append({"shard": shard, "row": r, "name": name, "sha256": sha,
                         **file_facts(text)})
            keep.append({"shard": shard, "row": r, "name": name, "sha256": sha, "sch": text})
        with gzip.open(a.work / f"rows_{i:03d}.jsonl.gz", "wt") as f:
            f.writelines(json.dumps(k) + "\n" for k in keep)
        (a.work / f"count_{i:03d}.json").write_text(json.dumps(count))
        done.write_text("".join(json.dumps(m) + "\n" for m in meta))
        return count

    with ThreadPoolExecutor(2) as pool:
        for c in pool.map(one, range(*a.shards)):
            print(json.dumps(c), flush=True)


if __name__ == "__main__":
    main()
