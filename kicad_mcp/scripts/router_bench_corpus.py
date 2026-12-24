#!/usr/bin/env python3
"""The real-board corpora for ``router_bench.py`` (#141, #658).

**pcbworld-d3** (``d3:<id>``, #141) is PCBWorld's D3 eval set.
PCBWorld (arXiv 2607.05915, BSD-3-Clause) benchmarks routers on 119 open-source
boards drawn from PCBench (MIT): D3-A (99 small), D3-B (10 medium), D3-C (10
hard). It is the set PCBRouteAgent (arXiv 2611.08175) reports clean-pass rates on.
This module rebuilds those boards for OUR toolchain, not theirs:

* the **board list and tiers** come from PCBWorld's ``configs/datasets/d3.json``
  (its ``test`` split per tier), frozen into the committed manifest
  ``corpora/pcbworld_d3_eval.json`` with each board's upstream source, licenses
  and the SHA-256 of the PCBench file it is built from;
* the **boards themselves are never committed**. Each keeps its upstream license,
  so they are fetched at bench time: PCBench is cloned, pinned to
  :data:`PCBENCH_COMMIT`, into a cache outside the repo
  (``$SILKREIN_PCBENCH_CACHE``, default ``~/.cache/silkroute/pcbench``);
* **conversion** is KiCad 10's own: the KiCad 5 ``processed.kicad_pcb`` is loaded
  with KiCad's ``pcbnew`` module and saved. That migrates the legacy ``(setup)`` /
  ``(net_class)`` rules into a real ``.kicad_pro`` beside the board, so DRC grades
  every board against the designer's own rules (SR-2410 refuses a board without
  one). PCBWorld's GPLv3 engine and its KiCad 9.0.8 environment are not used.

The converted board is still the HUMAN-routed one. ``router_bench`` strips its
tracks and vias the way it does for ``solar_charger`` (SR-1724), and also grades
the original routing as the ``reference`` census.

Usage (from ``kicad_mcp/``)::

    .venv/bin/python scripts/router_bench_corpus.py list --subset pr50
    .venv/bin/python scripts/router_bench_corpus.py prepare --subset pr50
    .venv/bin/python scripts/router_bench.py run --corpus pcbworld-d3 --subset pr50 \\
        --engines fr,krt_pin,ext:trouting --out rows.jsonl --work /path/to/work

Subsets: ``a`` / ``b`` / ``c`` (one tier), ``all`` (119), and ``pr50``: every
D3-B and D3-C board plus 30 D3-A boards spread evenly over the tier's size order.
``pr50`` is the per-PR set; ``all`` is for overnight runs.

**pcbench-4l** (``ml:<id>``, #658) is 15 more PCBench boards, each with 4 or more
copper layers, a poured inner layer and a fine-pitch part: what D3 lacks (1 board in
119 has more than 2 layers, none has a pour). They are built from PCBench's
``raw.kicad_pcb``, because its ``processed`` file drops the pours. Tiers are by size:
``a`` / ``b`` / ``c``, five boards each; ``all`` is the default. How they were picked:
``design/router_bench/2026-12-23-658-four-layer-corpus/``. ::

    .venv/bin/python scripts/router_bench_corpus.py prepare --corpus pcbench-4l
    .venv/bin/python scripts/router_bench.py run --corpus pcbench-4l \\
        --engines tool:freerouting,tool:krt,tool:trouting --out rows.jsonl --work /path/to/work
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "corpora" / "pcbworld_d3_eval.json"

PCBENCH_URL = "https://github.com/PCBench/PCBench.git"
#: The PCBench commit PCBWorld's ``prepare_pcbench.sh`` documents (``main`` @ dec3be75).
PCBENCH_COMMIT = "dec3be75cbdef74787625f9043c7391cd473bb64"
CORPUS = "pcbworld-d3"
PREFIX = "d3:"
FOUR_LAYER = "pcbench-4l"


class Corpus(NamedTuple):
    """One committed manifest and where its boards come from."""

    name: str
    prefix: str                 # of a bench board name
    manifest: Path
    source_file: str            # the PCBench file a board is converted from
    cache: str                  # converted boards, under the cache root
    default_subset: str


CORPORA = {c.name: c for c in (
    Corpus(CORPUS, PREFIX, MANIFEST, "processed.kicad_pcb", "kicad10", "pr50"),
    Corpus(FOUR_LAYER, "ml:", HERE / "corpora" / "pcbench_4l.json", "raw.kicad_pcb",
           "kicad10-4l", "all"),
)}
TIERS = {"easy": "A", "medium": "B", "hard": "C"}
PR50_A = 30

#: Runs inside KiCad's own Python (``find_kicad_python``), isolated (``-I``).
#: ``SaveBoard`` writes the ``.kicad_pro`` that carries the migrated rules.
_CONVERT = """
import sys, pcbnew
board = pcbnew.LoadBoard(sys.argv[1])
if not pcbnew.SaveBoard(sys.argv[2], board):
    sys.exit("SaveBoard returned False")
"""


def cache_root() -> Path:
    env = (os.environ.get("SILKREIN_PCBENCH_CACHE")
           or os.environ.get("SILKROUTE_PCBENCH_CACHE"))  # legacy-name
    return Path(env) if env else Path.home() / ".cache" / "silkroute" / "pcbench"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# manifest + subsets
# --------------------------------------------------------------------------

def load_manifest(path: Path = MANIFEST) -> dict:
    return json.loads(path.read_text())


def license_names(raw) -> list[str]:
    """PCBench's ``licenses`` field comes as None, a str, a dict or a list of
    dicts (all four occur). ``[]`` means the upstream named none."""
    items = raw if isinstance(raw, list) else [raw] if raw else []
    names = {(it.get("name") or "?") if isinstance(it, dict) else str(it) for it in items}
    return sorted(names)


def build_manifest(d3: dict, pcbs: Path, *, pcbworld_commit: str) -> dict:
    """The committed manifest from PCBWorld's ``d3.json`` and a PCBench checkout.

    A board id is PCBWorld's ``<NNNN>_<pcbench folder>``; ``NNNN`` is its
    size order (pins, nets, components ascending), so it doubles as a size rank.
    """
    boards = []
    for tier, letter in TIERS.items():
        for bid in d3[tier]["test"]:
            folder = bid.split("_", 1)[1]
            meta = json.loads((pcbs / folder / "metadata.json").read_text())
            boards.append({
                "id": bid, "tier": letter, "pcbench": folder,
                "source": meta.get("source"),
                "licenses": license_names(meta.get("licenses")),
                "layers": meta.get("layers"),
                "sha256": sha256(pcbs / folder / "processed.kicad_pcb"),
            })
    return {
        "corpus": CORPUS,
        "about": ("PCBWorld D3 eval split (configs/datasets/d3.json, BSD-3-Clause, "
                  "LGAI-Research/PCBWorld) over PCBench boards (MIT). Board files are "
                  "NOT redistributed: fetch them with router_bench_corpus.py prepare."),
        "pcbworld_commit": pcbworld_commit,
        "pcbench_url": PCBENCH_URL, "pcbench_commit": PCBENCH_COMMIT,
        "boards": boards,
    }


def subset(manifest: dict, name: str) -> list[str]:
    """Board ids of ``name`` in manifest order (size order within each tier)."""
    by_tier: dict[str, list[str]] = {}
    for b in manifest["boards"]:
        by_tier.setdefault(b["tier"], []).append(b["id"])
    if manifest["corpus"] == CORPUS:            # a D3 id starts with its size rank
        for ids in by_tier.values():
            ids.sort()
    if name == "all":
        return [i for t in sorted(by_tier) for i in by_tier[t]]
    if name.upper() in by_tier and len(name) == 1:
        return by_tier[name.upper()]
    if name == "pr50" and manifest["corpus"] == CORPUS:
        a = by_tier["A"]
        step = (len(a) - 1) / (PR50_A - 1)
        picked = [a[round(k * step)] for k in range(PR50_A)]
        return picked + by_tier["B"] + by_tier["C"]
    pr50 = " | pr50" if manifest["corpus"] == CORPUS else ""
    raise ValueError(f"unknown subset {name!r}: all | a | b | c{pr50}")


def corpus_of(board_id: str) -> Corpus | None:
    """The corpus a bench board name belongs to, by its prefix."""
    return next((c for c in CORPORA.values() if board_id.startswith(c.prefix)), None)


def bench_names(corpus: Corpus, subset_name: str | None = None) -> list[str]:
    """The bench board names of a corpus subset."""
    ids = subset(load_manifest(corpus.manifest), subset_name or corpus.default_subset)
    return [corpus.prefix + i for i in ids]


def board_entry(manifest: dict, board_id: str) -> dict:
    bid = board_id.removeprefix(CORPORA[manifest["corpus"]].prefix)
    for b in manifest["boards"]:
        if b["id"] == bid:
            return b
    raise KeyError(f"{board_id!r} is not in the {manifest['corpus']} manifest")


# --------------------------------------------------------------------------
# fetch + convert
# --------------------------------------------------------------------------

def _git(*args: str, cwd: Path | None = None) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, check=False, capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f"git {args[0]} failed (rc={proc.returncode}): {proc.stderr[-400:]}")
    return proc.stdout.strip()


def _files_missing(repo: Path) -> bool:
    """Whether ``HEAD`` holds a file the work tree or the index lacks: a clone made
    with ``--no-checkout``, or a checkout that was cut off (#657)."""
    return bool(_git("diff", "--name-only", "--no-renames", "--diff-filter=D", "HEAD", cwd=repo))


def ensure_pcbench(root: Path | None = None) -> Path:
    """A PCBench checkout at :data:`PCBENCH_COMMIT`; returns its ``PCBs`` dir.
    Blobs are fetched lazily (``--filter=blob:none``).

    ``HEAD`` alone does not say the files are there: the pinned commit is the tip of
    PCBench's ``main``, so a fresh ``--no-checkout`` clone is already at it (#657)."""
    root = root or cache_root()
    repo = root / "PCBench"
    if not (repo / ".git").exists():
        root.mkdir(parents=True, exist_ok=True)
        _git("clone", "-q", "--filter=blob:none", "--no-checkout", PCBENCH_URL, str(repo))
    moved = _git("rev-parse", "HEAD", cwd=repo) != PCBENCH_COMMIT
    if moved:
        _git("fetch", "-q", "origin", PCBENCH_COMMIT, cwd=repo)
    if moved or _files_missing(repo):
        if (lock := repo / ".git" / "index.lock").exists():
            raise RuntimeError(f"another git is writing {repo}, or one was killed there: "
                               f"if none is running, delete {lock}")
        _git("checkout", "-q", "--force", "--detach", PCBENCH_COMMIT, cwd=repo)
    return repo / "PCBs"


def converted_dir(board_id: str, root: Path | None = None,
                  corpus: Corpus = CORPORA[CORPUS]) -> Path:
    return (root or cache_root()) / corpus.cache / board_id.removeprefix(corpus.prefix)


#: A zone's header, one property per line, up to an all-zero ``uuid``.
_NIL_ZONE_ID = re.compile(
    r'(\n\t\(zone\n(?:\t\t\((?!uuid)[^\n]*\n)*\t\t\(uuid ")00000000(?:-0000){3}-0{12}"')


def unique_zone_ids(text: str, seed: str) -> str:
    """``text`` (a saved board) with a distinct id on every zone that has none.

    Many KiCad 4 and 5 files have ``tstamp 0`` on their zones, which KiCad 10 keeps as an
    all-zero UUID. Its zone filler orders zones by id, and with several equal ones
    ``kicad-cli pcb drc --refill-zones`` waits forever: 16 of the 39 PCBench
    boards with 4 or more layers and two or more such zones (KiCad 10.0.9)."""
    count = 0

    def fresh(m: re.Match) -> str:
        nonlocal count
        count += 1
        return f'{m[1]}{uuid.uuid5(uuid.NAMESPACE_OID, f"{seed}:zone:{count}")}"'

    return _NIL_ZONE_ID.sub(fresh, text)


def convert(entry: dict, *, root: Path | None = None, kicad_python: str | None = None,
            force: bool = False, corpus: Corpus = CORPORA[CORPUS]) -> Path:
    """The KiCad 10 board (+ ``.kicad_pro``) for ``entry``; converts on first use.

    Refuses a PCBench file whose SHA-256 differs from the manifest's: a moved
    upstream must not silently change what the bench measures."""
    out_dir = converted_dir(entry["id"], root, corpus)
    pcb = out_dir / "board.kicad_pcb"
    if not force and pcb.exists() and pcb.with_suffix(".kicad_pro").exists():
        return pcb
    src = ensure_pcbench(root) / entry["pcbench"] / corpus.source_file
    got = sha256(src)
    if got != entry["sha256"]:
        raise RuntimeError(f"{entry['id']}: PCBench file sha256 {got[:12]} != manifest "
                           f"{entry['sha256'][:12]}")
    if kicad_python is None:
        from kicad_mcp.autorouter.dsn import find_kicad_python
        kicad_python = find_kicad_python()
    # Converted aside, then moved in: two benches may want the same board at once.
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=".converting-") as tmp:
        legacy, new = Path(tmp) / "legacy.kicad_pcb", Path(tmp) / "new" / pcb.name
        new.parent.mkdir()
        shutil.copy(src, legacy)
        proc = subprocess.run([kicad_python, "-I", "-c", _CONVERT, str(legacy), str(new)],
                              capture_output=True, text=True, timeout=300, check=False)
        if proc.returncode or not new.with_suffix(".kicad_pro").exists():
            raise RuntimeError(f"{entry['id']}: KiCad conversion failed "
                               f"(rc={proc.returncode}): {(proc.stderr or proc.stdout)[-400:]}")
        new.with_suffix(".kicad_prl").unlink(missing_ok=True)
        new.write_text(unique_zone_ids(new.read_text(), entry["id"]))
        if not force and pcb.exists() and pcb.with_suffix(".kicad_pro").exists():
            return pcb                           # another bench got there first
        try:
            if out_dir.exists():
                out_dir.rename(Path(tmp) / "old")
            new.parent.rename(out_dir)
        except OSError:
            if not pcb.exists():
                raise
    return pcb


def resolve_board(board_id: str) -> tuple[Path, dict]:
    """``(converted board path, manifest entry)`` for a ``d3:<id>`` / ``ml:<id>``
    bench name."""
    corpus = corpus_of(board_id)
    if corpus is None:
        raise KeyError(f"{board_id!r} has no corpus prefix")
    entry = board_entry(load_manifest(corpus.manifest), board_id)
    return convert(entry, corpus=corpus), entry


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="print the bench names of a subset")
    ls.add_argument("--subset", default=None)
    pr = sub.add_parser("prepare", help="clone PCBench and convert a subset to KiCad 10")
    pr.add_argument("--subset", default=None)
    pr.add_argument("--force", action="store_true")
    for p in (ls, pr):
        p.add_argument("--corpus", choices=list(CORPORA), default=CORPUS)
    mk = sub.add_parser("manifest", help="rebuild the committed D3 manifest")
    mk.add_argument("--d3-json", type=Path, required=True)
    mk.add_argument("--pcbworld-commit", required=True)
    mk.add_argument("--out", type=Path, default=MANIFEST)
    a = ap.parse_args(argv)

    if a.cmd == "manifest":
        man = build_manifest(json.loads(a.d3_json.read_text()), ensure_pcbench(),
                             pcbworld_commit=a.pcbworld_commit)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(man, indent=1) + "\n")
        print(f"{len(man['boards'])} boards -> {a.out}")
        return 0
    corpus = CORPORA[a.corpus]
    man = load_manifest(corpus.manifest)
    names = bench_names(corpus, a.subset)
    if a.cmd == "list":
        print("\n".join(names))
        return 0
    failed = 0
    for name in names:
        try:
            pcb = convert(board_entry(man, name), force=a.force, corpus=corpus)
            print(json.dumps({"board": name, "ok": True, "pcb": str(pcb)}), flush=True)
        except Exception as exc:
            failed += 1
            print(json.dumps({"board": name, "ok": False,
                              "error": f"{type(exc).__name__}: {exc}"}), flush=True)
    print(f"converted {len(names) - failed}/{len(names)}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))
    sys.exit(main())
