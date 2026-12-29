"""A set of 300 small circuits drawn by strangers, for testing the schematic layouts (#366).

    python corpus.py scan   WORK --shards 0 240      # read the pinned dataset, keep small sheets
    python corpus.py licences WORK                   # each project's licence, from GitHub's search
    python corpus.py select WORK                     # apply the rules below, write manifest.json
    python corpus.py fetch  DIR [--split dev]        # the sheets and their specs, checked

The rules are in README.md. They were fixed before any layout was run on a selected circuit,
and none of them asks whether a layout can draw it. ``scan`` and ``fetch`` need ``pyarrow``,
``fsspec`` and ``aiohttp`` (not dependencies of this repository); ``select`` and the specs of
``fetch`` need kicad-cli; ``licences`` needs ``gh``.

Nothing of the circuits is committed: the manifest names where each one is and its SHA-256.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "manifest.json"
DATASET = "bshada/open-schematics"
REVISION = "5c74c3648d22e73426bbeb4691397d9cc8053e34"
SEED = 366
PER_GROUP = 75                                  # circuits per split and size band
BANDS = {"3-9": range(3, 10), "10-15": range(10, 16)}
#: Licences that allow use and say so in a form GitHub recognises. No "none", no "other", and
#: no licence with a non-commercial or no-derivatives term.
OPEN = frozenset({
    "MIT", "MIT-0", "ISC", "0BSD", "Unlicense", "CC0-1.0", "WTFPL", "Zlib", "BSL-1.0",
    "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BSD-3-Clause-Clear", "MPL-2.0", "EPL-2.0",
    "CC-BY-4.0", "CC-BY-SA-4.0", "CERN-OHL-P-2.0", "CERN-OHL-W-2.0", "CERN-OHL-S-2.0",
    "GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0", "AGPL-3.0"})


def _order(text: str) -> str:
    """A fixed shuffle key."""
    return hashlib.sha256(f"{SEED}:{text}".encode()).hexdigest()


# --- the dataset ------------------------------------------------------------------------------

def _shards() -> list[str]:
    """All shards of the pinned revision, in a fixed shuffled order."""
    import fsspec
    fs = fsspec.filesystem("https", client_kwargs={"trust_env": True})
    url = f"https://huggingface.co/api/datasets/{DATASET}/revision/{REVISION}"
    found = json.loads(fs.cat(url))["siblings"]
    names = sorted(s["rfilename"] for s in found if s["rfilename"].endswith(".parquet"))
    random.Random(SEED).shuffle(names)
    return names


def _rows(shard: str) -> list[dict]:
    """``name`` and ``schematic`` of one shard; the pictures and boards are not downloaded."""
    import fsspec
    import pyarrow.parquet as pq
    fs = fsspec.filesystem("https", client_kwargs={"trust_env": True})
    url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/{shard}"
    for wait in (5, 20, 60, 120, None):          # the site answers 429 when it is asked too fast
        try:
            with fs.open(url, block_size=2**20) as f:
                return pq.ParquetFile(f).read(columns=["name", "schematic"]).to_pylist()
        except Exception:
            if wait is None:
                raise
            time.sleep(wait)
    return []


def _symbols(text: str) -> int:
    return sum(not s.lower().startswith("power:") for s in re.findall(r'\(lib_id "([^"]+)"', text))


def scan(work: Path, first: int, last: int) -> None:
    """Keep the KiCad 6+ sheets without sub-sheets and with 3 to 40 placed symbols."""
    def read(shard):
        kept = []
        for i, row in enumerate(_rows(shard)):
            text = row["schematic"] or ""
            if (text.lstrip().startswith("(kicad_sch") and not re.search(r"\(sheet\s", text)
                    and 3 <= _symbols(text) <= 40):
                kept.append({"shard": shard, "row": i, "name": row["name"], "sch": text,
                             "sha256": hashlib.sha256(text.encode()).hexdigest()})
        return kept
    with ThreadPoolExecutor(4) as pool:
        rows = [r for part in pool.map(read, _shards()[first:last]) for r in part]
    (work / f"scan_{first}.json").write_text(json.dumps(rows))
    print(f"shards {first}-{last}: {len(rows)} sheets of {len({r['name'] for r in rows})} projects")


def _scanned(work: Path) -> list[dict]:
    files = sorted(work.glob("scan_*.json"))
    return [r for f in files for r in json.loads(f.read_text())]


def licences(work: Path) -> None:
    """``lic.json``: ``{project: [licence id, is a fork]}`` as GitHub states them today."""
    path = work / "lic.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    todo = sorted({r["name"] for r in _scanned(work)} - set(known), key=_order)
    for i in range(0, len(todo), 6):
        some = todo[i:i + 6]
        done = subprocess.run(
            ["gh", "api", "-X", "GET", "search/repositories", "-f",
             "q=" + " ".join(f"repo:{n}" for n in some), "--jq",
             '.items[]|[.full_name,(.license.spdx_id//"none"),(.fork|tostring)]|@tsv'],
            capture_output=True, text=True, check=False)
        said = [line.split("\t") for line in done.stdout.splitlines()] if not done.returncode else []
        found = {a[0].lower(): a[1:] for a in said}
        known.update({n: found.get(n.lower(), ["not found", "?"]) for n in some})
        path.write_text(json.dumps(known))
        time.sleep(2)                                   # the search allows 30 requests a minute


# --- which circuits ---------------------------------------------------------------------------

def shape_of(spec: dict) -> str:
    """What two copies of one circuit share: the symbols, and how many pins each net joins."""
    symbols = sorted(str(p["symbol"]).split(":")[-1] for p in spec["parts"])
    degrees = sorted(len(n["nodes"]) for n in spec["nets"] if len(n["nodes"]) > 1)
    return hashlib.sha256(json.dumps([symbols, degrees]).encode()).hexdigest()


def refusal(got: dict) -> str:
    """Why a sheet is not a complete small circuit, or an empty text. ``got`` is what
    ``sch_to_spec`` returned."""
    if not got.get("ok"):
        return "KiCad cannot read it"
    if not got["netlist_check"].get("exact"):
        return "its spec is not exactly KiCad's netlist"
    spec = got["spec"]
    refs = {p["ref"] for p in spec["parts"]}
    if any(not re.search(r"\d$", r) for r in refs):
        return "parts without a number"
    placed = collections.Counter((p["ref"], p.get("unit")) for p in spec["parts"])
    seen = collections.Counter((ref, pad) for n in spec["nets"] for ref, pad in n["nodes"])
    if max(placed.values()) > 1 or max(seen.values(), default=0) > 1:
        return "two parts share a reference"
    if not any(len(refs) in band for band in BANDS.values()):
        return "not 3 to 15 parts"
    if spec["_meta"]["missing_symbols"]:
        return "a symbol is not in the file"
    wired = [n["nodes"] for n in spec["nets"] if len(n["nodes"]) > 1]
    if len(wired) < 2 or 3 * len({ref for nodes in wired for ref, _pad in nodes}) < 2 * len(refs):
        return "mostly unconnected parts"
    return ""


def _spec_of(text: str, folder: Path) -> dict:
    from silkrein.schematic.authoring.sch_to_spec import sch_to_spec
    folder.mkdir(parents=True, exist_ok=True)
    sheet = folder / "human.kicad_sch"
    sheet.write_text(text)
    try:
        return sch_to_spec(sheet)
    except Exception as e:                  # a stranger's file: said, and the next one is tried
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def _candidates(work: Path) -> list[dict]:
    """One sheet per project owner, all with an open licence, in the fixed order."""
    known = json.loads((work / "lic.json").read_text())
    skip = set(json.loads((HERE / "excluded.json").read_text())["projects"])
    rows = sorted((r for r in _scanned(work)
                   if known.get(r["name"], ["?"])[0] in OPEN and known[r["name"]][1] == "false"
                   and r["name"] not in skip), key=lambda r: _order(r["sha256"]))
    first = {}
    for r in rows:
        first.setdefault(r["name"].split("/")[0].lower(), []).append(r)
    return [{**r, "licence": known[r["name"]][0]} for owner in sorted(first, key=_order)
            for r in first[owner][:4]]


def select(work: Path) -> None:
    """Take candidates in order until every group is full."""
    room = {(s, b): PER_GROUP for b in BANDS for s in ("dev", "test")}
    owners, shapes, taken, why = set(), set(), [], collections.Counter()
    candidates = _candidates(work)

    def read(i):
        return _spec_of(candidates[i]["sch"], work / "read" / f"{i:05d}")
    with ThreadPoolExecutor(2) as pool:
        for start in range(0, len(candidates), 16):
            if not any(room.values()):
                break
            some = range(start, min(start + 16, len(candidates)))
            for i, got in zip(some, pool.map(read, some), strict=True):
                r, owner = candidates[i], candidates[i]["name"].split("/")[0].lower()
                if owner in owners:
                    continue
                if reason := refusal(got):
                    why[reason] += 1
                    continue
                spec = got["spec"]
                if (shape := shape_of(spec)) in shapes:
                    why["a copy of one already taken"] += 1
                    continue
                parts = len({p["ref"] for p in spec["parts"]})
                band = next(b for b, size in BANDS.items() if parts in size)
                # The split is drawn from the owner's name, not from the circuit.
                split = "test" if int(_order("split:" + owner), 16) % 2 else "dev"
                if not room[split, band]:
                    split = "dev" if split == "test" else "test"
                if not room[split, band]:
                    why[f"enough of {band} parts"] += 1
                    continue
                room[split, band] -= 1
                owners.add(owner)
                shapes.add(shape)
                version = re.search(r"\(version\s+(\d+)", r["sch"])
                taken.append({"split": split, "band": band, "parts": parts,
                              "project": r["name"], "licence": r["licence"], "shard": r["shard"],
                              "row": r["row"], "sha256": r["sha256"],
                              "file_version": int(version[1]) if version else None})
    taken.sort(key=lambda c: (c["split"], list(BANDS).index(c["band"]), c["sha256"]))
    count = collections.Counter()
    for c in taken:
        count[c["split"]] += 1
        c["id"] = f"{c['split']}{count[c['split']]:03d}"
    MANIFEST.write_text(json.dumps(
        {"dataset": DATASET, "revision": REVISION, "refused": dict(why.most_common()),
         "circuits": [{"id": c.pop("id"), **c} for c in taken]}, indent=1) + "\n")
    print(len(taken), "taken; open places", {f"{s} {b}": n for (s, b), n in room.items() if n})
    print("refused:", dict(why.most_common()))


# --- getting them back ------------------------------------------------------------------------

def fetch(out: Path, split: str) -> None:
    """``out/<id>/human.kicad_sch`` and ``spec.json`` for every circuit of ``split``."""
    if split == "test":
        print("The TEST half is for registered tests only; see README.md.", file=sys.stderr)
    want = collections.defaultdict(list)
    for c in json.loads(MANIFEST.read_text())["circuits"]:
        if c["split"] == split and not (out / c["id"] / "spec.json").is_file():
            want[c["shard"]].append(c)

    def one(shard):
        rows = _rows(shard)
        for c in want[shard]:
            text = rows[c["row"]]["schematic"]
            if hashlib.sha256(text.encode()).hexdigest() != c["sha256"]:
                msg = f"{c['id']}: the dataset no longer holds the file that was selected"
                raise ValueError(msg)
            got = _spec_of(text, out / c["id"])
            if reason := refusal(got):
                msg = f"{c['id']}: {reason}"
                raise ValueError(msg)
            (out / c["id"] / "spec.json").write_text(json.dumps(got["spec"]))
        return len(want[shard])
    with ThreadPoolExecutor(3) as pool:
        print(sum(pool.map(one, sorted(want))), "circuits written to", out)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="do", required=True)
    for name in ("scan", "licences", "select", "fetch"):
        p = sub.add_parser(name)
        p.add_argument("folder", type=Path)
        if name == "scan":
            p.add_argument("--shards", type=int, nargs=2, default=(0, 240))
        if name == "fetch":
            p.add_argument("--split", choices=("dev", "test"), default="dev")
    a = parser.parse_args(argv)
    a.folder.mkdir(parents=True, exist_ok=True)
    if a.do == "scan":
        scan(a.folder, *a.shards)
    elif a.do == "fetch":
        fetch(a.folder, a.split)
    else:
        {"licences": licences, "select": select}[a.do](a.folder)


if __name__ == "__main__":
    main()
