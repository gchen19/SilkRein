"""SR-1777 — filter the carved candidates and split them DEV / TEST, deterministically.

Rule (fixed before any emit or render of a candidate exists):

1. drop a candidate whose spec is missing a symbol block;
2. drop a candidate with more than MAX_PINS connected pins (connector /
   FPGA-bank sheets — label tables, not placement problems, and the emit cost
   scales with pins);
3. dedupe repeated blocks: two candidates with the same topology signature
   (multiset of (symbol, value) + the multiset of net shapes written as sorted
   (symbol, pin) tuples) keep the lexically first name;
4. cap each source design at PER_PROJECT, chosen by a seeded shuffle, so one
   designer's style does not dominate;
5. seeded shuffle of the survivors; the first TEST_FRAC go to TEST, the rest DEV.

TEST fixtures are for pre-registered adoption tests only. DEV fixtures may be
rendered, iterated on and tuned against.

    python select_split.py candidates/ --out manifest.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path

MAX_PINS = 160
PER_PROJECT = 8
TEST_FRAC = 0.6
SEED = 1777


def signature(spec: dict) -> str:
    sym = {p["ref"]: p["symbol"] for p in spec["parts"]}
    parts = sorted((p["symbol"], p["value"], p.get("unit", 1)) for p in spec["parts"])
    nets = sorted(tuple(sorted((sym.get(r, "?"), pin) for r, pin in n["nodes"]))
                  for n in spec["nets"])
    return hashlib.sha256(json.dumps([parts, nets]).encode()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("candidates", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    rows, dropped = [], []
    seen: dict[str, str] = {}
    for d in sorted(p for p in a.candidates.iterdir() if (p / "spec.json").exists()):
        spec = json.loads((d / "spec.json").read_text())
        prov = json.loads((d / "provenance.json").read_text())
        pins = sum(len(n["nodes"]) for n in spec["nets"])
        nparts = len({p["ref"] for p in spec["parts"]})
        if prov["missing_symbols"]:
            dropped.append((d.name, "missing_symbols"))
            continue
        if pins > MAX_PINS:
            dropped.append((d.name, f"pins {pins} > {MAX_PINS}"))
            continue
        sig = signature(spec)
        if sig in seen:
            dropped.append((d.name, f"duplicate of {seen[sig]}"))
            continue
        seen[sig] = d.name
        rows.append(dict(name=d.name, project=prov["project"], parts=nparts, pins=pins,
                         nets=len(spec["nets"]), spec_sha256=prov["spec_sha256"]))
    rng = random.Random(SEED)
    by_proj = defaultdict(list)
    for r in rows:
        by_proj[r["project"]].append(r)
    kept = []
    for proj in sorted(by_proj):
        grp = sorted(by_proj[proj], key=lambda r: r["name"])
        rng.shuffle(grp)
        kept += grp[:PER_PROJECT]
        dropped += [(r["name"], f"per-project cap {PER_PROJECT}") for r in grp[PER_PROJECT:]]
    kept.sort(key=lambda r: r["name"])
    rng.shuffle(kept)
    n_test = round(TEST_FRAC * len(kept))
    for i, r in enumerate(kept):
        r["split"] = "test" if i < n_test else "dev"
    kept.sort(key=lambda r: (r["split"], r["name"]))
    manifest = {"issue": 1777, "rule": {"max_pins": MAX_PINS, "per_project": PER_PROJECT,
                                        "test_frac": TEST_FRAC, "seed": SEED},
                "fixtures": kept, "dropped": [{"name": n, "why": w} for n, w in dropped]}
    a.out.write_text(json.dumps(manifest, indent=1))
    for r in kept:
        print(f"{r['split']:4s} {r['name']:66s} parts={r['parts']:3d} pins={r['pins']:4d}")
    print(f"kept {len(kept)} (test {n_test}, dev {len(kept) - n_test}); dropped {len(dropped)}")


if __name__ == "__main__":
    main()
