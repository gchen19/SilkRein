"""Prove a planted variant adds no ERC, DRC or schematic-parity finding (#643).

    python harness/check_neutral.py <clean dir> <variant dir> [--out report.json]

Both projects are copied into a throwaway sandbox (the reviewers' own, so the
same missing library tables apply) and checked with kicad-cli: ERC, and DRC with
``--schematic-parity --refill-zones``, every severity. A finding is keyed by
section, type, severity and the descriptions of its items with lengths and
coordinates removed. The variant passes only if no key gained a count.
Exit 0 neutral, 1 not neutral, 2 could not run.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from sandbox import bwrap

LENGTH = re.compile(r",? (?:length:? )?-?\d+(?:\.\d+)? ?mm")


def project(d: Path) -> str:
    pros = sorted(p for p in d.glob("*.kicad_pro"))
    if len(pros) != 1:
        raise SystemExit(f"infra: {d} holds {len(pros)} .kicad_pro files")
    return pros[0].stem


def reports(d: Path) -> dict:
    stem = project(d)
    with tempfile.TemporaryDirectory(prefix="neutral_") as tmp:
        home = Path(tmp)
        shutil.copytree(d, home / "board")
        out = {}
        for name, args in {
            "erc": ["sch", "erc", "--format", "json", "--severity-all", "-o", "/home/user/erc.json",
                    f"{stem}.kicad_sch"],
            "drc": ["pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                    "--refill-zones", "-o", "/home/user/drc.json", f"{stem}.kicad_pcb"],
        }.items():
            r = subprocess.run([*bwrap(home), "kicad-cli", *args], capture_output=True, text=True,
                               timeout=600, check=False)
            f = home / f"{name}.json"
            if not f.is_file():
                raise SystemExit(f"infra: kicad-cli {name} left no report for {d}: {r.stderr[-400:]}")
            out[name] = json.loads(f.read_text())
        return out


def keys(rep: dict) -> Counter:
    c: Counter = Counter()

    def add(section: str, v: dict) -> None:
        items = tuple(sorted(LENGTH.sub("", i.get("description", "")) for i in v.get("items", [])))
        c[(section, v.get("type"), v.get("severity"), items)] += 1

    for sheet in rep["erc"].get("sheets", []):
        for v in sheet.get("violations", []):
            add("erc", v)
    for section in ("violations", "unconnected_items", "schematic_parity"):
        for v in rep["drc"].get(section, []):
            add(section, v)
    return c


def by_type(c: Counter) -> dict:
    t: Counter = Counter()
    for (section, typ, sev, _items), n in c.items():
        t[f"{section}:{typ}:{sev}"] += n
    return dict(sorted(t.items()))


def compare(clean: Path, variant: Path) -> dict:
    a, b = keys(reports(clean)), keys(reports(variant))
    added = b - a
    return {"clean": by_type(a), "variant": by_type(b),
            "added": [{"section": k[0], "type": k[1], "severity": k[2], "items": list(k[3]), "n": n}
                      for k, n in added.items()],
            "removed": sum((a - b).values()), "neutral": not added}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("clean", type=Path)
    ap.add_argument("variant", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rep = compare(a.clean, a.variant)
    text = json.dumps(rep, indent=1)
    if a.out:
        a.out.write_text(text)
    print(text)
    return 0 if rep["neutral"] else 1


if __name__ == "__main__":
    sys.exit(main())
