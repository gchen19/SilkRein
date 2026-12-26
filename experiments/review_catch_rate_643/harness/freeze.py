"""Check every fixture rule, merge the answer key and print the hashes that fix them (#643).

    python harness/freeze.py --sealed DIR [--jobs 4] [--no-neutral]

``DIR`` holds ``fixtures/<stage>/<board>/<clean|vN>/`` and ``keys/<board>.json``. Writes
``DIR/key.json`` and ``DIR/manifest.sha256`` only if every rule holds. The two printed
SHA-256 values go into PREREGISTRATION.md before the first paid run; the files
themselves stay outside the repository until the results are published.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLAN = {"full": (8, {"calculation": 2, "reading": 2}), "pilot": (2, None)}
FAULT_FIELDS = ("half", "class", "severity", "location", "mechanism", "limit", "proof", "accept", "reject",
                "source_title", "source_url")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def check_board(root: Path, key: dict) -> list[str]:
    bad, clean = [], root / "clean"
    names = {p.name for p in clean.iterdir()}
    if {p.name for p in root.iterdir()} != {"clean", *key["defects"]}:
        bad.append("folders do not match the key")
    for d in sorted(root.iterdir()):
        files = {p.name: p.read_bytes() for p in d.iterdir()}
        if set(files) != names or not {"board.kicad_pro", "board.kicad_sch", "board.kicad_pcb", "DESIGN_NOTES.md"} <= names:
            bad.append(f"{d.name}: files {sorted(set(files) ^ names)}")
        if files["DESIGN_NOTES.md"] != (clean / "DESIGN_NOTES.md").read_bytes():
            bad.append(f"{d.name}: DESIGN_NOTES.md differs from the clean board's")
        text = b"\n".join(files.values()).decode(errors="replace").lower()
        bad += [f"{d.name}: contains leak term {t!r}" for t in key["leak_terms"] if t.lower() in text]
        if d.name != "clean" and all(files[n] == (clean / n).read_bytes() for n in names & set(files)):
            bad.append(f"{d.name}: identical to the clean board")
    for v, f in key["defects"].items():
        bad += [f"{v}: key has no {k}" for k in FAULT_FIELDS if not f.get(k)]
    want = PLAN[key["stage"]][1]
    if want and Counter(f["half"] for f in key["defects"].values()) != want:
        bad.append("halves are not 2 and 2")
    return bad


def neutral(pair: tuple[Path, Path]) -> str | None:
    r = subprocess.run([sys.executable, str(HERE / "check_neutral.py"), *map(str, pair)], capture_output=True, text=True, check=False)
    return None if r.returncode == 0 else f"{pair[1].parent.name}/{pair[1].name}: not neutral\n{r.stdout[-600:]}{r.stderr[-300:]}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sealed", type=Path, required=True)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--no-neutral", action="store_true", help="skip the kicad-cli runs and write nothing")
    a = ap.parse_args()
    keys = {p.stem: json.loads(p.read_text()) for p in sorted((a.sealed / "keys").glob("*.json"))}
    bad, pairs = [], []
    for stage, (n, _) in PLAN.items():
        have = {p.name for p in (a.sealed / "fixtures" / stage).iterdir()}
        if have != {b for b, k in keys.items() if k["stage"] == stage} or len(have) != n:
            bad.append(f"{stage}: boards {sorted(have)}")
    for b, k in keys.items():
        root = a.sealed / "fixtures" / k["stage"] / b
        bad += [f"{b}: {x}" for x in check_board(root, k)]
        pairs += [(root / "clean", root / v) for v in k["defects"]]
    if not a.no_neutral:
        with ThreadPoolExecutor(a.jobs) as pool:
            bad += [x for x in pool.map(neutral, pairs) if x]
    print("\n".join(bad) or f"{len(keys)} boards, {len(pairs)} variants: every rule holds")
    if bad or a.no_neutral:
        return int(bool(bad))
    text = json.dumps({"boards": keys}, indent=1, ensure_ascii=False, sort_keys=True).encode()
    (a.sealed / "key.json").write_bytes(text)
    files = sorted(p for p in (a.sealed / "fixtures").rglob("*") if p.is_file())
    manifest = "".join(f"{sha(p.read_bytes())}  {p.relative_to(a.sealed)}\n" for p in files).encode()
    (a.sealed / "manifest.sha256").write_bytes(manifest)
    print(f"key.json         {sha(text)}\nmanifest.sha256  {sha(manifest)}   ({len(files)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
