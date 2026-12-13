"""SR-3281 — the pair list for the schematic human-anchor ballot.

usage (repo root, kicad_mcp/.venv/bin/python):
  select_pairs.py collect --src DIR     copy each judged side PNG from the SR-3000 judge folders into the
                                        data store, check every source report matches the committed one,
                                        and write pairs.json
  select_pairs.py --check               the data store still holds the pixels pairs.json names

Pairs: every scored base-vs-head pair of the SR-3000 judge runs, rounds 2, 3 and 4 (11 + 14 + 11 = 36),
with the committed Opus verdict. The images are the exact PNGs the judge's pairs were composed from
(`<round dir>/png/{base,head}/<circuit>.png`). Each round's local `report.txt` must equal the committed
report on the SR-3000 branch byte for byte, or `collect` refuses.
Controls: 4 pixel-identical pairs, one side of a seeded draw of judged sheets shown on both sides.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PAIRS = HERE / "pairs.json"
STORE = Path.home() / "silkroute-eval-data/sch_anchor_3281"
SEED = "3281:schematic-anchor"
BRANCH = "origin/fix/3000-sch-gd-the-ufbga-81-fixture-s-single"
JUDGED = "experiments/authoring_ab_1792/judging/osc4_3000"
# round -> (local judge dir under --src, committed report path)
ROUNDS = {"r2": ("judge", f"{JUDGED}/report.txt"),
          "r3": ("judge3", f"{JUDGED}/r3/report.txt"),
          "r4": ("r4/judge", f"{JUDGED}/r4/report.txt")}
N_CONTROLS = 4
LINE = re.compile(r"^- (b1_pair_\d+) (\S+) (?:CONTROL|(base|head) vs (base|head)): panel (head|base|TIE) \[j1=(\w\w)\]")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def committed(path: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), "show", f"{BRANCH}:{path}"],
                          capture_output=True, text=True, check=True).stdout


def judged_pairs(report: str) -> list:
    out = []
    for line in report.splitlines():
        m = LINE.match(line)
        if m and m.group(3):                       # a scored pair, not a control
            out.append({"circuit": m.group(2), "judge_pair": m.group(1),
                        "judge": m.group(5), "j1_orders": m.group(6)})
    return out


def cmd_collect(a):
    src = Path(a.src)
    tip = subprocess.run(["git", "-C", str(REPO), "rev-parse", BRANCH], capture_output=True, text=True,
                         check=True).stdout.strip()
    pairs = []
    for rnd, (sub, rep) in ROUNDS.items():
        local = (src / sub / "report.txt").read_text()
        if local != committed(rep):
            raise SystemExit(f"{rnd}: {src / sub / 'report.txt'} is not the committed {rep}")
        for jp in judged_pairs(local):
            sides = {}
            for side in ("base", "head"):
                s = src / sub / "png" / side / f"{jp['circuit']}.png"
                rel = Path("sources") / rnd / side / s.name
                (STORE / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(s, STORE / rel)
                sides[side] = {"png": str(rel), "sha256": sha(s)}
            pairs.append({"id": f"{rnd}_{jp['circuit']}", "class": "judged", "round": rnd, **jp, "sides": sides})
    rng = random.Random(SEED)
    for p in rng.sample(pairs, N_CONTROLS):
        side = rng.choice(["base", "head"])
        pairs.append({"id": f"ctl_{p['id']}_{side}", "class": "control", "round": p["round"],
                      "circuit": p["circuit"], "judge": "TIE", "sides": {side: p["sides"][side]}})
    doc = {"ballot_id": "sch_anchor_3281", "seed": SEED, "source_branch": BRANCH.removeprefix("origin/"),
           "source_tip": tip, "rounds": {r: v[1] for r, v in ROUNDS.items()}, "pairs": pairs}
    PAIRS.write_text(json.dumps(doc, indent=1) + "\n")
    n = sum(p["class"] == "judged" for p in pairs)
    print(f"{n} judged + {len(pairs) - n} controls -> {PAIRS}; images under {STORE}")


def cmd_check(a):
    doc, bad = json.loads(PAIRS.read_text()), []
    for p in doc["pairs"]:
        for s in p["sides"].values():
            f = STORE / s["png"]
            if not f.exists() or sha(f) != s["sha256"]:
                bad.append(str(f))
    if bad:
        raise SystemExit("missing or changed:\n  " + "\n  ".join(bad))
    print(f"OK: {len(doc['pairs'])} pairs, every image present and unchanged")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", choices=["collect"])
    ap.add_argument("--src", default=str(Path.home() / "tmp/i3000"))
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.check or not a.cmd:
        cmd_check(a)
    else:
        cmd_collect(a)
